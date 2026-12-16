from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from wtp_operator.remote.agent import safe_hub
from wtp_operator.remote.hub import create_app
from wtp_operator.remote.live_agent import PairedDesktopCommands


@pytest.mark.parametrize(("target", "platform"), [("linux-mint", "linux"), ("mac-mini", "darwin")])
def test_wrong_os_does_not_consume_pairing(tmp_path, target, platform):
    with TestClient(create_app(tmp_path, demo=False, desktop=True), base_url="https://testserver") as c:
        assert c.post("/api/setup", json={"pin": "392474"}).is_success
        code = c.post("/api/pairings", json={"target": target, "name": "Office"}).json()["code"]
        assert c.post("/api/agent/register", json={"code": code, "name": "Office", "platform": "windows"}).status_code == 401
        assert c.post("/api/agent/register", json={"code": code, "name": "Office", "platform": platform}).is_success
        assert c.post("/api/agent/register", json={"code": code, "name": "Office", "platform": platform}).status_code == 401


def test_nonlocal_cleartext_and_credentials_in_url_rejected():
    assert safe_hub("https://desk.example.org")
    assert safe_hub("http://127.0.0.1:3000")
    assert not safe_hub("http://desk.example.org")
    assert not safe_hub("https://user:password@desk.example.org")
    assert not safe_hub("https://desk.example.org/?token=t")


@pytest.mark.asyncio
async def test_scoped_command_requires_approval_and_does_not_run_shell(monkeypatch):
    class Desktop:
        def require_ready(self):
            pass

    async def progress(_):
        pass

    async def decline(_):
        return False

    def never_run(_):
        pytest.fail("Declined or unknown action attempted to run")

    monkeypatch.setattr("wtp_operator.remote.live_agent.run_action", never_run)
    commands = PairedDesktopCommands(Desktop(), "linux-mint")
    assert await commands.run("Open DaVinci Resolve", progress, decline) == "Not approved. Nothing was opened."
    with pytest.raises(ValueError):
        await commands.run("Open DaVinci Resolve then run a shell command", progress, decline)
    with pytest.raises(ValueError):
        await commands.run("open final cut pro", progress, decline)
