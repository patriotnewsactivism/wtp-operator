"""Regression coverage for the desktop relay and shared command runner."""
from __future__ import annotations

import array
import asyncio

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from wtp_operator.benchmarks.computer_use import compare
from wtp_operator.desktop_control import DesktopCommands, Step, plan_steps
from wtp_operator.remote.hub import create_app


@pytest.mark.parametrize(("target", "platform"), [("windows", "windows"), ("linux-mint", "linux"), ("mac-mini", "darwin")])
def test_desktop_is_paired_same_origin_and_single_controller(tmp_path, target, platform):
    origin = {"origin": "https://testserver"}
    with TestClient(create_app(tmp_path, demo=False, desktop=True), base_url="https://testserver") as client:
        assert client.post("/api/setup", json={"pin": "900123"}).is_success
        code = client.post("/api/pairings", json={"name": "Studio PC", "target": target}).json()["code"]
        pairing = client.post("/api/agent/register", json={"code": code, "name": "Studio PC", "platform": platform}).json()
        device_id = pairing["device_id"]
        agent_headers = {"authorization": f"Bearer {pairing['token']}"}
        live = f"wss://testserver/api/live/{device_id}"

        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(live, headers={"origin": "https://another.example"}):
                pytest.fail("Cross-origin controller accepted")

        with client.websocket_connect("wss://testserver/api/live/agent?v=1", headers=agent_headers) as agent:
            overview = client.get("/api/overview").json()
            assert overview["devices"][0]["desktop"]
            with client.websocket_connect(live, headers=origin) as phone:
                request = agent.receive_json()
                session = request["session"]
                assert request["type"] == "start"
                with client.websocket_connect(live, headers=origin) as duplicate:
                    assert duplicate.receive()["code"] == 1013
                agent.send_json({
                    "type": "desktop", "status": "ready", "display": 0, "displays": 1,
                    "session": session,
                })
                assert phone.receive_json()["status"] == "ready"
                frame = b"\xff\xd8test"
                agent.send_bytes(b"0" * 32 + frame)
                agent.send_bytes(session.encode() + frame)
                assert phone.receive_bytes() == frame
                sound = b"AUD1" + (16000).to_bytes(4, "little") + b"\x01\x00\x02\x00"
                agent.send_bytes(session.encode() + sound)
                assert phone.receive_bytes() == sound
                phone.send_json({"type": "text", "text": "private dictation"})
                assert agent.receive_json() == {"type": "text", "text": "private dictation", "session": session}
                assert client.get("/api/overview").json()["commands"] == []
            assert agent.receive_json() == {"type": "stop", "session": session}
            with client.websocket_connect(live, headers=origin) as phone:
                assert agent.receive_json()["type"] == "start"
                assert client.delete(f"/api/devices/{device_id}").is_success
                assert phone.receive()["code"] == 1008

    with TestClient(create_app(tmp_path, demo=False, desktop=True), base_url="https://testserver") as client:
        assert client.post("/api/login", json={"pin": "900123"}).is_success
        assert client.get("/api/overview").json()["devices"] == []


def test_public_origin_from_a_tls_proxy_can_control_the_desk(tmp_path, monkeypatch):
    monkeypatch.setenv("WTP_REMOTE_PUBLIC_ORIGIN", "https://desk.example")
    with TestClient(create_app(tmp_path, demo=False, desktop=True), base_url="https://testserver") as client:
        assert client.post("/api/setup", json={"pin": "900123"}).is_success
        code = client.post("/api/pairings", json={"name": "Studio PC", "target": "windows"}).json()["code"]
        pairing = client.post("/api/agent/register", json={"code": code, "name": "Studio PC", "platform": "windows"}).json()
        live = f"wss://testserver/api/live/{pairing['device_id']}"

        # The proxy rewrites Host, so the page's own public address is accepted...
        with client.websocket_connect(live, headers={"origin": "https://desk.example"}) as phone:
            assert phone.receive()["code"] == 1013
        # ...and every other origin is still refused.
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(live, headers={"origin": "https://another.example"}):
                pytest.fail("Cross-origin controller accepted")


def test_plain_socket_needs_the_proxy_to_terminate_tls(tmp_path, monkeypatch):
    monkeypatch.setenv("WTP_REMOTE_PUBLIC_ORIGIN", "https://desk.example")
    monkeypatch.delenv("WTP_REMOTE_TRUST_PROXY", raising=False)
    with TestClient(create_app(tmp_path, demo=False, desktop=True), base_url="http://testserver") as client:
        assert client.post("/api/setup", json={"pin": "900123"}).is_success
        code = client.post("/api/pairings", json={"name": "Studio PC", "target": "windows"}).json()["code"]
        pairing = client.post("/api/agent/register", json={"code": code, "name": "Studio PC", "platform": "windows"}).json()
        live = f"ws://testserver/api/live/{pairing['device_id']}"

        # Plain ws is refused until the desk is told a TLS proxy sits in front of it.
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(live, headers={"origin": "https://desk.example"}):
                pytest.fail("Plain socket accepted")
        monkeypatch.setenv("WTP_REMOTE_TRUST_PROXY", "1")
        with client.websocket_connect(live, headers={"origin": "https://desk.example"}) as phone:
            assert phone.receive()["code"] == 1013


def test_plan_validates_all_steps_and_preserves_quoted_dictation():
    assert plan_steps('switch to Notepad then type "Now then, hello"') == [
        Step("switch to", "Notepad"), Step("text", "Now then, hello"),
    ]
    with pytest.raises(ValueError):
        plan_steps("open Notepad then unknown")
    assert plan_steps('fill "Headline" with "Fixture" then click "Save" and verify "Saved"') == [
        Step("fill field", "Headline", "Fixture"), Step("click and verify", "Save", "Saved"),
    ]


class FakeDesktop:
    def __init__(self):
        self.actions = []

    def require_ready(self):
        pass

    def foreground(self):
        return 1

    def title(self, window):
        return "Test app"

    def type_text(self, text):
        self.actions.append(text)

    def open_app(self, name):
        self.actions.append(name)


async def test_execute_stops_at_declined_approval():
    desktop = FakeDesktop()
    runner = DesktopCommands(desktop)
    progress = []

    async def report(message):
        progress.append(message)

    async def decline(question):
        return False

    with pytest.raises(RuntimeError, match="approval"):
        await runner.run("open Calculator then type hello then open Notepad", report, decline)
    assert desktop.actions == ["calculator"]
    assert progress[-1].startswith("Step 2 of 3")


async def test_cancel_during_approval_prevents_later_input():
    desktop = FakeDesktop()
    runner = DesktopCommands(desktop)
    waiting = asyncio.Event()

    async def report(message):
        pass

    async def approve(question):
        waiting.set()
        await asyncio.Future()

    task = asyncio.create_task(runner.run("type hello then open Notepad", report, approve))
    await waiting.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert desktop.actions == []


def test_comparison_requires_verified_success_and_working_reference():
    fast = {"verified": True, "seconds": 0.8, "error": None}
    slow = {"verified": True, "seconds": 1.0, "error": None}
    miss = {"verified": False, "seconds": 0.1, "error": None}
    unavailable = miss | {"error": "Claude API returned HTTP 401"}
    assert compare([(fast, slow)])["fixture_gate_passed"]
    assert not compare([(fast, slow), (miss, slow)])["fixture_gate_passed"]
    assert not compare([(fast, unavailable)])["comparison_valid"]


def test_studio_audio_downmixes_and_resamples_to_16k_mono():
    from wtp_operator.remote.audio import _loopback_device, _mono

    stereo = array.array("h", [100, 200, 300, 400, 500, 600, 700, 800, 900, 1000, 1100, 1200])
    samples = array.array("h")
    samples.frombytes(_mono(stereo.tobytes(), channels=2, step=3))
    assert samples == array.array("h", [350, 950])

    class NoLoopback:
        default = type("Defaults", (), {"device": [0, 0]})()

        def query_devices(self):
            return [{
                "name": "Speakers", "index": 0, "max_input_channels": 0,
                "max_output_channels": 2, "default_samplerate": 48000,
            }]

    with pytest.raises(RuntimeError, match="loopback"):
        _loopback_device(NoLoopback())
