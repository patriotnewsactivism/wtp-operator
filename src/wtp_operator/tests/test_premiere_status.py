import asyncio
import pytest
from wtp_operator.desktop_control import DesktopCommands, plan_steps
from wtp_operator import premiere_status

class Ready:
    def require_ready(self):
        return None

async def ignore(_message):
    pass

async def reject_if_called(_message):
    raise AssertionError("a read-only check must not request a mutation")

def test_premiere_status_command_is_local_read_only(monkeypatch):
    hits = []
    monkeypatch.setattr(premiere_status, "check_status", lambda: hits.append("check") or "reachable")
    assert plan_steps("Please check Premiere status.")[0].kind == "premiere status"
    assert asyncio.run(DesktopCommands(Ready()).run("premiere status", ignore, reject_if_called)) == "reachable"
    assert "local" in asyncio.run(DesktopCommands(Ready(), remote=True).run("premiere status", ignore, reject_if_called))
    assert hits == ["check"]
    with pytest.raises(ValueError):
        plan_steps("premiere ripple delete")
