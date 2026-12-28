"""Hub API and web desk support for the shared SSH fleet."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from wtp_operator.remote import fleet as fleet_mod
from wtp_operator.remote.hub import create_app
from wtp_operator.remote.ssh import CommandResult, FleetHost, ssh_argv

TAILNET = {
    "active": "contabo",
    "computers": [
        {
            "name": "macbook",
            "system": "mac",
            "address": "gmz-admins-macbook-pro.tail343457.ts.net",
            "user": "donmatthews",
            "port": 22,
        },
        {
            "name": "contabo",
            "system": "linux",
            "address": "vmi3632978.tail343457.ts.net",
            "user": "hermes",
            "port": 22,
        },
        {
            "name": "wtpnews",
            "system": "windows",
            "address": "wtpnews.tail343457.ts.net",
            "user": "matthew reardon",
            "port": 22,
        },
        {
            "name": "motog",
            "system": "android",
            "address": "moto-g---2026.tail343457.ts.net",
            "user": "u0_a678",
            "port": 8022,
        },
    ],
}


def write_registry(folder: Path, payload: dict | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "computers.json"
    path.write_text(json.dumps(payload or TAILNET), encoding="utf-8")
    return path


def make_client(tmp_path) -> TestClient:
    return TestClient(create_app(data_dir=tmp_path / "desk"))


def claim(client: TestClient, pin: str = "hunter22") -> None:
    assert client.post("/api/setup", json={"pin": pin}).status_code == 200


def test_web_desk_loads_fleet_and_terminal_ui(tmp_path):
    with make_client(tmp_path) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert "Remote Desk" in page.text
        script = client.get("/static/app.js")
        assert script.status_code == 200
        assert "SSH Fleet" in script.text
        assert "SSH / Terminal" in script.text
        assert "/api/fleet" in script.text
        styles = client.get("/static/styles.css")
        assert styles.status_code == 200
        assert "terminal-output" in styles.text
        desktop = client.get("/static/desktop.js")
        assert desktop.status_code == 200


def test_fleet_api_requires_a_session(tmp_path):
    with make_client(tmp_path) as client:
        assert client.get("/api/fleet").status_code == 401
        assert client.post("/api/fleet/test", json={"name": "contabo"}).status_code == 401
        ran = client.post("/api/fleet/run", json={"name": "contabo", "command": "uname -a"})
        assert ran.status_code == 401


def test_fleet_lists_tailnet_registry(tmp_path, monkeypatch):
    data = tmp_path / "cua"
    write_registry(data)
    monkeypatch.setenv("CUA_DATA", str(data))
    monkeypatch.delenv("CUA_COMPUTERS_FILE", raising=False)
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("WTP_SERVERLESS", raising=False)
    monkeypatch.setattr(fleet_mod, "ssh_ready", lambda: True)
    monkeypatch.setattr(fleet_mod, "audit_log_dir", lambda: tmp_path / "audit")

    with make_client(tmp_path) as client:
        claim(client)
        payload = client.get("/api/fleet").json()
        assert payload["available"] is True
        names = [row["name"] for row in payload["computers"]]
        assert names == ["macbook", "contabo", "wtpnews", "motog"]
        windows = next(row for row in payload["computers"] if row["name"] == "wtpnews")
        assert windows["user"] == "matthew reardon"
        assert windows["system"] == "windows"
        phone = next(row for row in payload["computers"] if row["name"] == "motog")
        assert phone["port"] == 8022
        assert phone["system"] == "android"
        active = next(row for row in payload["computers"] if row["name"] == "contabo")
        assert active["active"] is True
        overview = client.get("/api/overview").json()
        assert "desktop_relay" in overview
        assert overview["fleet"]["available"] is True


def test_fleet_test_and_run_return_ssh_output(tmp_path, monkeypatch):
    data = tmp_path / "cua"
    write_registry(data)
    monkeypatch.setenv("CUA_DATA", str(data))
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.setattr(fleet_mod, "ssh_ready", lambda: True)
    monkeypatch.setattr(fleet_mod, "audit_log_dir", lambda: tmp_path / "audit")

    def fake_test(host, timeout=15, max_output=None):
        return CommandResult(code=0, stdout=f"{host.name}-host\n", stderr="", seconds=0.12)

    def fake_run(host, command, timeout=60, max_output=None):
        if host.system == "windows":
            assert "Get-Date" in command
        if host.name == "motog":
            assert host.port == 8022
        return CommandResult(
            code=0,
            stdout=f"ran {command} on {host.name}\n",
            stderr="",
            seconds=0.34,
        )

    monkeypatch.setattr(fleet_mod, "test_host", fake_test)
    monkeypatch.setattr(fleet_mod, "run_command", fake_run)

    with make_client(tmp_path) as client:
        claim(client)
        probed = client.post("/api/fleet/test", json={"name": "macbook"})
        assert probed.status_code == 200
        body = probed.json()
        assert body["status"] == "success"
        assert body["hostname"] == "macbook-host"
        assert body["code"] == 0

        ran = client.post(
            "/api/fleet/run",
            json={"name": "wtpnews", "command": "Get-Date -Format yyyy"},
        )
        assert ran.status_code == 200
        result = ran.json()
        assert result["status"] == "success"
        assert result["stdout"].startswith("ran Get-Date")
        assert result["code"] == 0
        assert result["seconds"] == 0.34

        termux = client.post(
            "/api/fleet/run",
            json={"name": "motog", "command": "id"},
        )
        assert termux.status_code == 200
        assert termux.json()["name"] == "motog"

        missing = client.post("/api/fleet/test", json={"name": "no-such-host"})
        assert missing.status_code == 404


def test_fleet_run_reports_nonzero_exit(tmp_path, monkeypatch):
    data = tmp_path / "cua"
    write_registry(data)
    monkeypatch.setenv("CUA_DATA", str(data))
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.setattr(fleet_mod, "ssh_ready", lambda: True)
    monkeypatch.setattr(fleet_mod, "audit_log_dir", lambda: tmp_path / "audit")
    monkeypatch.setattr(
        fleet_mod,
        "run_command",
        lambda host, command, timeout=60, max_output=None: CommandResult(
            code=2, stdout="", stderr="nope\n", seconds=0.05
        ),
    )

    with make_client(tmp_path) as client:
        claim(client)
        ran = client.post("/api/fleet/run", json={"name": "contabo", "command": "false"})
        assert ran.status_code == 200
        body = ran.json()
        assert body["status"] == "failed"
        assert body["code"] == 2
        assert body["stderr"] == "nope\n"


def test_serverless_fleet_is_unavailable_not_500(tmp_path, monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("CUA_DATA", str(tmp_path / "missing-cua"))
    monkeypatch.delenv("CUA_COMPUTERS_FILE", raising=False)

    with make_client(tmp_path) as client:
        claim(client)
        listed = client.get("/api/fleet")
        assert listed.status_code == 200
        payload = listed.json()
        assert payload["available"] is False
        assert payload["reason"] == "serverless"
        assert "persistent hub" in payload["message"]
        assert payload["computers"] == []

        overview = client.get("/api/overview").json()
        assert overview["serverless"] is True
        assert overview["fleet"]["available"] is False

        probed = client.post("/api/fleet/test", json={"name": "contabo"})
        assert probed.status_code == 200
        assert probed.json()["status"] == "unavailable"

        ran = client.post("/api/fleet/run", json={"name": "contabo", "command": "uname -a"})
        assert ran.status_code == 200
        assert ran.json()["status"] == "unavailable"


def test_missing_registry_is_unavailable(tmp_path, monkeypatch):
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("WTP_SERVERLESS", raising=False)
    monkeypatch.setenv("CUA_DATA", str(tmp_path / "no-registry"))
    monkeypatch.delenv("CUA_COMPUTERS_FILE", raising=False)
    monkeypatch.setattr(fleet_mod, "ssh_ready", lambda: True)

    with make_client(tmp_path) as client:
        claim(client)
        payload = client.get("/api/fleet").json()
        assert payload["available"] is False
        assert payload["reason"] == "no_registry"
        ran = client.post("/api/fleet/run", json={"name": "contabo", "command": "id"})
        assert ran.status_code == 200
        assert ran.json()["reason"] == "no_registry"


def test_missing_ssh_binary_is_unavailable(tmp_path, monkeypatch):
    data = tmp_path / "cua"
    write_registry(data)
    monkeypatch.setenv("CUA_DATA", str(data))
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.setattr(fleet_mod, "ssh_ready", lambda: False)

    with make_client(tmp_path) as client:
        claim(client)
        payload = client.get("/api/fleet").json()
        assert payload["available"] is False
        assert payload["reason"] == "no_ssh"
        assert [row["name"] for row in payload["computers"]] == [
            "macbook",
            "contabo",
            "wtpnews",
            "motog",
        ]


def test_null_registry_is_unavailable(tmp_path, monkeypatch):
    data = tmp_path / "cua"
    data.mkdir()
    (data / "computers.json").write_text("null", encoding="utf-8")
    monkeypatch.setenv("CUA_DATA", str(data))
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.setattr(fleet_mod, "ssh_ready", lambda: True)

    with make_client(tmp_path) as client:
        claim(client)
        payload = client.get("/api/fleet").json()
        assert payload["available"] is False
        assert payload["reason"] == "registry_error"
        assert "computers.json object" in payload["message"]


def test_registry_stat_error_is_unavailable(tmp_path, monkeypatch):
    class Unreadable:
        def is_file(self):
            raise PermissionError("denied")

        def __str__(self):
            return str(tmp_path / "secret" / "computers.json")

    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.setattr(fleet_mod, "registry_path", lambda: Unreadable())
    monkeypatch.setattr(fleet_mod, "ssh_ready", lambda: True)

    with make_client(tmp_path) as client:
        claim(client)
        listed = client.get("/api/fleet")
        assert listed.status_code == 200
        payload = listed.json()
        assert payload["available"] is False
        assert payload["reason"] == "registry_error"
        overview = client.get("/api/overview")
        assert overview.status_code == 200
        assert overview.json()["fleet"]["available"] is False


def test_ssh_argv_keeps_windows_user_with_space(monkeypatch):
    from wtp_operator.remote import ssh as ssh_mod

    monkeypatch.setattr(ssh_mod, "identity_file", lambda: None)
    monkeypatch.setattr(ssh_mod, "known_hosts_file", lambda: None)
    monkeypatch.setattr(ssh_mod.shutil, "which", lambda _name: "ssh")
    host = FleetHost("wtpnews", "windows", "wtpnews.tail343457.ts.net", "matthew reardon", 22)
    argv = ssh_argv(host, platform="linux")
    assert "-l" in argv
    assert argv[argv.index("-l") + 1] == "matthew reardon"
    assert argv[-1] == "wtpnews.tail343457.ts.net"
