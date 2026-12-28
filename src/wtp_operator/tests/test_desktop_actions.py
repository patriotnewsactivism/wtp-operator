import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from wtp_operator import desktop_actions
from wtp_operator.desktop_actions import DesktopAction, run_action


def test_desktop_launch_does_not_fall_back_to_wrong_computer(monkeypatch):
    monkeypatch.setattr(desktop_actions.platform, "system", lambda: "Windows")
    with pytest.raises(RuntimeError, match="selected computer"):
        run_action(DesktopAction(target="mac-mini", action="editor.final_cut.open"))


def test_mac_runs_final_cut_locally(monkeypatch):
    calls = []
    monkeypatch.setattr(desktop_actions.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(desktop_actions, "_open_on_mac", lambda *args: calls.append(args))
    assert run_action(DesktopAction(target="mac-mini", action="editor.final_cut.open"))["status"] == "launch_requested"
    assert calls == [("-a", "Final Cut Pro")]


def test_draft_request_has_fixed_origin_and_numeric_post_id(monkeypatch):
    opened = []
    monkeypatch.setattr(desktop_actions.platform, "system", lambda: "Windows")
    monkeypatch.setattr(desktop_actions.os, "startfile", opened.append, raising=False)
    assert run_action(DesktopAction(target="windows", action="news.draft.open", draft_id=42))["status"] == "launch_requested"
    assert opened == ["https://www.wtpnews.org/wp-admin/post.php?post=42&action=edit"]


@pytest.mark.parametrize("payload", [
    {"target": "windows", "action": "news.drafts.open", "url": "https://example.com"},
    {"target": "windows", "action": "purchase"},
    {"target": "vast-production", "action": "editor.resolve.open"},
    {"target": "mac-mini", "action": "news.draft.open", "draft_id": "42"},
])
def test_rejects_unsupported_requests(payload):
    with pytest.raises(ValidationError):
        DesktopAction.model_validate_json(json.dumps(payload))


def test_vast_health_requires_the_assigned_worker_and_gpu(monkeypatch):
    request = DesktopAction(target="vast-production", action="system.status")
    report = SimpleNamespace(returncode=0, stdout="00000000\nNVIDIA GeForce RTX 4090\n")
    monkeypatch.setattr(desktop_actions.subprocess, "run", lambda *args, **kwargs: report)
    with pytest.raises(RuntimeError, match="assigned production instance"):
        run_action(request)
    report.stdout = "61836213\nNVIDIA GeForce RTX 4090\n"
    assert run_action(request)["status"] == "reachable"


def test_hermes_status_keeps_the_configured_ssh_alias(monkeypatch):
    seen = []

    def fake_run(command, **kwargs):
        seen.append(command)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(desktop_actions.subprocess, "run", fake_run)
    result = run_action(DesktopAction(target="hermes-contabo", action="system.status"))
    assert result["status"] == "reachable"
    assert seen == [[
        "ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
        "hermes-contabo", "true",
    ]]
