"""Shared SSH fleet registry, command wrapping, and approval/audit gating."""
from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from wtp_operator.cli import cli
from wtp_operator.core.models import ActionKind, ActionStatus
from wtp_operator.desktop_actions import DesktopAction, run_action
from wtp_operator.remote import fleet as fleet_mod
from wtp_operator.remote import ssh as ssh_mod
from wtp_operator.remote.ssh import (
    FleetError,
    FleetHost,
    load_registry,
    ssh_argv,
    wrap_command,
)

REGISTRY = {
    "active": "Studio Mac",
    "computers": [
        {
            "name": "Studio Mac",
            "system": "mac",
            "address": "mac.local",
            "user": "editor",
            "port": 22,
        },
        {
            "name": "Mint Box",
            "system": "linux",
            "address": "10.0.0.8",
            "user": "wtp",
        },
        {
            "name": "Edit PC",
            "system": "windows",
            "address": "edit-pc",
            "user": "studio",
            "port": 22,
        },
        {
            "name": "Pixel",
            "system": "termux",
            "address": "192.168.1.40",
            "user": "u0_a123",
        },
        {
            "name": "hermes-contabo",
            "system": "linux",
            "address": "hermes.example",
            "user": "root",
            "port": 22,
        },
    ],
}


def write_registry(folder: Path, payload: dict | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "computers.json"
    path.write_text(json.dumps(payload or REGISTRY), encoding="utf-8")
    return path


@pytest.fixture
def fleet_env(tmp_path, monkeypatch):
    data = tmp_path / "cua"
    write_registry(data)
    monkeypatch.setenv("CUA_DATA", str(data))
    monkeypatch.delenv("CUA_COMPUTERS_FILE", raising=False)
    monkeypatch.delenv("WTP_SSH_KEY", raising=False)
    monkeypatch.delenv("CUA_SSH_KEY", raising=False)
    return data


def test_load_registry_from_cua_data(fleet_env):
    hosts = load_registry()
    names = [host.name for host in hosts]
    assert names == ["Studio Mac", "Mint Box", "Edit PC", "Pixel", "hermes-contabo"]
    from wtp_operator.remote.ssh import registry_active_name

    assert registry_active_name() == "Studio Mac"
    pixel = next(host for host in hosts if host.name == "Pixel")
    assert pixel.system == "android"
    assert pixel.port == 8022
    mint = next(host for host in hosts if host.name == "Mint Box")
    assert mint.port == 22


def test_cua_computers_file_overrides_data_dir(tmp_path, monkeypatch):
    other = tmp_path / "elsewhere"
    path = write_registry(
        other,
        {
            "computers": [
                {
                    "name": "Only Host",
                    "system": "linux",
                    "address": "only.local",
                    "user": "ops",
                    "port": 2222,
                }
            ]
        },
    )
    monkeypatch.setenv("CUA_DATA", str(tmp_path / "unused"))
    monkeypatch.setenv("CUA_COMPUTERS_FILE", str(path))
    hosts = load_registry()
    assert len(hosts) == 1
    assert hosts[0].name == "Only Host"
    assert hosts[0].port == 2222


def test_missing_registry_is_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("CUA_DATA", str(tmp_path / "missing"))
    monkeypatch.delenv("CUA_COMPUTERS_FILE", raising=False)
    assert load_registry() == []


def test_null_registry_is_rejected(tmp_path, monkeypatch):
    path = tmp_path / "computers.json"
    path.write_text("null", encoding="utf-8")
    monkeypatch.setenv("CUA_COMPUTERS_FILE", str(path))
    with pytest.raises(FleetError, match="computers.json object"):
        load_registry()


def test_run_command_replaces_invalid_utf8_and_caps_output(monkeypatch):
    import io

    host = FleetHost("Mint Box", "linux", "10.0.0.8", "wtp", 22)

    class FakePopen:
        def __init__(self, command, **kwargs):
            self.returncode = 0
            self.stdout = io.BytesIO(b"ok\xff" + b"x" * 40)
            self.stderr = io.BytesIO(b"err\xfe")

        def wait(self, timeout=None):
            return self.returncode

        def kill(self):
            return None

    monkeypatch.setattr(ssh_mod, "sharing_supported", lambda: False)
    monkeypatch.setattr(ssh_mod, "ssh_argv", lambda host, remote: ["ssh", host.address, remote])
    monkeypatch.setattr(ssh_mod.subprocess, "Popen", FakePopen)
    result = ssh_mod.run_command(host, "printf hi", timeout=5, max_output=8)
    assert result.code == 0
    assert result.stdout == "ok\ufffdxxxxx"
    assert result.stderr == "err\ufffd"


def test_rejects_option_like_address(tmp_path, monkeypatch):
    write_registry(
        tmp_path,
        {
            "computers": [
                {
                    "name": "Bad",
                    "system": "linux",
                    "address": "-oProxyCommand=evil",
                    "user": "ops",
                }
            ]
        },
    )
    monkeypatch.setenv("CUA_COMPUTERS_FILE", str(tmp_path / "computers.json"))
    with pytest.raises(FleetError, match="address or user"):
        load_registry()


@pytest.mark.parametrize(
    ("system", "command", "expected"),
    [
        ("mac", "uname -a", "exec /bin/zsh -lc 'uname -a'"),
        ("linux", "uname -a", "exec /bin/bash -lc 'uname -a'"),
        ("android", "uname -a", "exec bash -lc 'uname -a'"),
        ("termux", "id", "exec bash -lc id"),
    ],
)
def test_wrap_posix_and_android_commands(system, command, expected):
    assert wrap_command(command, system) == expected


def test_wrap_windows_command_is_encoded_powershell():
    wrapped = wrap_command("Get-Date -Format yyyy", "windows")
    assert wrapped.startswith(
        "powershell -NoLogo -NoProfile -NonInteractive -OutputFormat Text -EncodedCommand "
    )
    encoded = wrapped.rsplit(" ", 1)[-1]
    script = base64.b64decode(encoded).decode("utf-16-le")
    assert "Get-Date -Format yyyy" in script
    assert "SilentlyContinue" in script


def test_ssh_argv_uses_batchmode_and_unix_sharing(monkeypatch):
    identity = Path("/keys/id_ed25519")
    monkeypatch.setattr(ssh_mod, "identity_file", lambda: identity)
    monkeypatch.setattr(ssh_mod, "known_hosts_file", lambda: None)
    monkeypatch.setattr(ssh_mod.shutil, "which", lambda _name: "/usr/bin/ssh")
    host = FleetHost("Pixel", "android", "192.168.1.40", "u0_a123", 8022)
    argv = ssh_argv(host, "exec bash -lc hostname", platform="linux")
    assert argv[0] == "/usr/bin/ssh"
    assert "BatchMode=yes" in argv
    assert "ControlMaster=auto" in argv
    assert "ControlPersist=15m" in argv
    assert "-p" in argv and "8022" in argv
    assert "-i" in argv and str(identity) in argv
    assert "IdentitiesOnly=yes" in argv
    assert argv[-2:] == ["192.168.1.40", "exec bash -lc hostname"]


def test_ssh_argv_windows_falls_back_without_controlmaster(monkeypatch):
    monkeypatch.setattr(ssh_mod, "identity_file", lambda: None)
    monkeypatch.setattr(ssh_mod, "known_hosts_file", lambda: None)
    monkeypatch.setattr(ssh_mod.shutil, "which", lambda _name: "ssh")
    host = FleetHost("Edit PC", "windows", "edit-pc", "studio", 22)
    argv = ssh_argv(host, platform="win32")
    joined = " ".join(argv)
    assert "BatchMode=yes" in argv
    assert "ControlMaster" not in joined
    assert "ControlPersist" not in joined
    assert "ControlPath" not in joined


def test_hardcoded_hermes_alias_is_unchanged(monkeypatch):
    seen = []

    def fake_run(command, **kwargs):
        seen.append(command)
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr("wtp_operator.desktop_actions.subprocess.run", fake_run)
    result = run_action(DesktopAction(target="hermes-contabo", action="system.status"))
    assert result == {"status": "reachable", "target": "hermes-contabo"}
    assert seen[0][:6] == ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5"]
    assert seen[0][-2:] == ["hermes-contabo", "true"]


def test_vast_alias_still_verifies_instance_and_gpu(monkeypatch):
    report = SimpleNamespace(returncode=0, stdout="61836213\nNVIDIA GeForce RTX 4090\n")
    monkeypatch.setattr(
        "wtp_operator.desktop_actions.subprocess.run", lambda *args, **kwargs: report
    )
    result = run_action(DesktopAction(target="vast-production", action="system.status"))
    assert result["status"] == "reachable"
    assert result["instance"] == "61836213"


def test_fleet_fallback_when_alias_ssh_fails(fleet_env, monkeypatch):
    import io

    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[-2:] == ["hermes-contabo", "true"]:
            return SimpleNamespace(returncode=255, stdout="", stderr="no alias")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    class FakePopen:
        def __init__(self, command, **kwargs):
            calls.append(command)
            self.returncode = 0
            self.stdout = io.BytesIO(b"")
            self.stderr = io.BytesIO(b"")

        def wait(self, timeout=None):
            return self.returncode

        def kill(self):
            return None

    monkeypatch.setattr("wtp_operator.desktop_actions.subprocess.run", fake_run)
    monkeypatch.setattr(ssh_mod.subprocess, "Popen", FakePopen)
    result = run_action(DesktopAction(target="hermes-contabo", action="system.status"))
    assert result["status"] == "reachable"
    assert any(isinstance(item, list) and "hermes.example" in item for item in calls)


def test_fleet_run_requires_approval_and_writes_audit(fleet_env, tmp_path, monkeypatch):
    ran = []

    def fake_run(host, command, timeout=60, max_output=None):
        ran.append((host.name, command, timeout))
        return ssh_mod.CommandResult(code=0, stdout="ok\n", stderr="")

    monkeypatch.setattr(fleet_mod, "run_command", fake_run)
    log_dir = tmp_path / "audit"

    blocked = fleet_mod.run_fleet_command(
        "Mint Box", "uname -a", approved=False, dry_run=False, log_dir=log_dir
    )
    assert blocked["status"] == "blocked"
    assert ran == []

    allowed = fleet_mod.run_fleet_command(
        "Mint Box", "uname -a", approved=True, dry_run=False, log_dir=log_dir
    )
    assert allowed["status"] == "success"
    assert ran == [("Mint Box", "uname -a", 60)]

    lines = list(log_dir.glob("audit_*.jsonl"))
    assert lines
    entries = [json.loads(line) for line in lines[0].read_text(encoding="utf-8").splitlines()]
    statuses = [entry["status"] for entry in entries]
    kinds = [entry["action_kind"] for entry in entries]
    assert ActionStatus.BLOCKED.value in statuses
    assert ActionStatus.SUCCESS.value in statuses
    assert ActionKind.FLEET_RUN.value in kinds
    assert all(
        "uname" not in (entry.get("error") or "") or entry["status"] != "success"
        for entry in entries
    )


def test_cli_lists_fleet_and_refuses_unapproved_run(fleet_env, tmp_path, monkeypatch):
    monkeypatch.setattr(fleet_mod, "audit_log_dir", lambda: tmp_path / "cli-audit")
    runner = CliRunner()
    listed = runner.invoke(cli, ["fleet", "list", "--json"])
    assert listed.exit_code == 0, listed.output
    payload = json.loads(listed.output)
    assert {row["name"] for row in payload} >= {"Studio Mac", "Pixel"}

    refused = runner.invoke(cli, ["fleet", "run", "Mint Box", "--", "uname", "-a"])
    assert refused.exit_code != 0
    assert "approval required" in refused.output

    probed = runner.invoke(cli, ["--dry-run", "fleet", "test", "Pixel"])
    assert probed.exit_code == 0, probed.output
    assert "dry-run" in probed.output

