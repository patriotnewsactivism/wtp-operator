import json
import time

from fastapi.testclient import TestClient

from wtp_operator.remote.hub import create_app


def test_service_cannot_bypass_owner_auth_or_discover_tokens(tmp_path, monkeypatch):
    monkeypatch.setenv("WTP_CONTROL_TOKEN", "t" * 32)
    app = create_app(tmp_path, demo=False, desktop=True)
    with TestClient(app, base_url="https://testserver") as client:
        assert client.get("/api/integrations/devices").status_code == 401
        h = {"authorization": "Bearer " + "t" * 32, "x-wtp-session": "1" * 32}
        assert client.get("/api/overview", headers=h).status_code == 401
        code = client.post(
            "/api/integrations/pairings", headers=h, json={"name": "Test PC", "target": "windows"}
        ).json()["code"]
        paired = client.post("/api/agent/register", json={"code": code, "name": "Test PC"}).json()
        rows = client.get("/api/integrations/devices", headers=h).json()["devices"]
        assert rows[0]["id"] == paired["device_id"]
        assert "token" not in json.dumps(rows)
        assert not rows[0]["desktop"]
        assert (
            client.get(
                f"/api/integrations/devices/{paired['device_id']}/state", headers=h
            ).status_code
            == 409
        )


def test_live_service_uses_real_relay_and_persists_commands_without_replay(tmp_path, monkeypatch):
    monkeypatch.setenv("WTP_CONTROL_TOKEN", "t" * 32)
    app = create_app(tmp_path, demo=False, desktop=True)
    h = {"authorization": "Bearer " + "t" * 32, "x-wtp-session": "1" * 32}
    with TestClient(app, base_url="https://testserver") as client:
        code = client.post(
            "/api/integrations/pairings", headers=h, json={"name": "PC", "target": "windows"}
        ).json()["code"]
        paired = client.post("/api/agent/register", json={"code": code, "name": "PC"}).json()
        base = f"/api/integrations/devices/{paired['device_id']}"
        with client.websocket_connect(
            "wss://testserver/api/live/agent?v=1",
            headers={"authorization": "Bearer " + paired["token"]},
        ) as agent:
            assert client.get(base + "/state", headers=h).is_success
            other = {**h, "x-wtp-session": "2" * 32}
            assert client.get(base + "/state", headers=other).status_code == 409
            assert client.post(base + "/release", headers=other, json={}).status_code == 409
            start = agent.receive_json()
            sid = start["session"]
            agent.send_json(
                {"type": "desktop", "status": "ready", "display": 0, "displays": 1, "session": sid}
            )
            agent.send_bytes(sid.encode() + b"\xff\xd8isolated-frame")
            frame = client.get(base + "/snapshot", headers=h)
            assert frame.content == b"\xff\xd8isolated-frame"
            assert frame.headers["cache-control"] == "no-store"
            command = {"text": "system status", "request_id": "isolated-command-01"}
            assert (
                client.post(base + "/commands", headers=h, json=command).json()["status"]
                == "running"
            )
            assert agent.receive_json()["text"] == "system status"
            assert (
                client.post(base + "/commands", headers=h, json=command).json()["id"]
                == command["request_id"]
            )
            assert (
                client.post(
                    base + "/commands", headers=h, json={**command, "text": "different"}
                ).status_code
                == 409
            )
            agent.send_json(
                {"type": "approval", "id": "approve-1", "message": "Exact action?", "session": sid}
            )
            for _ in range(20):
                row = client.get("/api/integrations/commands/isolated-command-01", headers=h).json()
                if row["status"] == "needs_approval":
                    break
                time.sleep(0.01)
            assert row["status"] == "needs_approval"
            assert client.post(
                base + "/input",
                headers=h,
                json={"type": "approval", "id": "approve-1", "approved": False},
            ).is_success
            assert agent.receive_json()["approved"] is False
            agent.send_json({"type": "result", "message": "Command stopped.", "session": sid})
            time.sleep(0.03)
            assert (
                client.get("/api/integrations/commands/isolated-command-01", headers=h).json()[
                    "status"
                ]
                == "reported"
            )
            assert (
                client.post(
                    "/api/integrations/commands/isolated-command-01/verify",
                    headers=h,
                    json={"frame_at": 1, "evidence": "old frame"},
                ).status_code
                == 409
            )
            agent.send_bytes(sid.encode() + b"\xff\xd8verified-frame")
            frame = client.get(base + "/snapshot", headers=h)
            assert (
                client.post(
                    "/api/integrations/commands/isolated-command-01/verify",
                    headers=h,
                    json={
                        "frame_at": frame.headers["x-frame-time"],
                        "evidence": "The current frame shows the requested status.",
                    },
                ).json()["status"]
                == "completed"
            )
            assert client.post(base + "/release", headers=h, json={}).is_success
            assert agent.receive_json()["type"] == "stop"
    # A restart retains the result; it must not turn into another command.
    with TestClient(create_app(tmp_path, demo=False, desktop=True)) as client:
        assert (
            client.get("/api/integrations/commands/isolated-command-01", headers=h).json()["status"]
            == "completed"
        )


def test_service_scope_filters_devices(tmp_path, monkeypatch):
    monkeypatch.setenv("WTP_CONTROL_TOKEN", "t" * 32)
    monkeypatch.setenv("WTP_CONTROL_DEVICES", "not-this-computer")
    app = create_app(tmp_path, demo=False, desktop=True)
    with TestClient(app) as client:
        headers = {"authorization": "Bearer " + "t" * 32}
        code = client.post(
            "/api/integrations/pairings",
            headers=headers,
            json={"name": "PC", "target": "windows"},
        ).json()["code"]
        client.post("/api/agent/register", json={"code": code, "name": "PC"})
        assert client.get("/api/integrations/devices", headers=headers).json()["devices"] == []
