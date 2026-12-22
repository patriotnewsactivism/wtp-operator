from __future__ import annotations

import asyncio
import json

from fastapi.testclient import TestClient

from wtp_operator.remote import actions as catalog
from wtp_operator.remote.hub import create_app
from wtp_operator.remote.store import Store
from wtp_operator.skydive_planner import PROVIDERS


def make_client(tmp_path) -> TestClient:
    return TestClient(create_app(data_dir=tmp_path))


def claim(client: TestClient, pin: str = "hunter22") -> None:
    assert client.post("/api/setup", json={"pin": pin}).status_code == 200


def store_call(path, method: str, *args):
    async def run():
        store = Store(path)
        await store.init()
        try:
            return await getattr(store, method)(*args)
        finally:
            await store.close()

    return asyncio.run(run())


def pair_device(client: TestClient, name: str = "Studio PC", target: str = "windows") -> dict:
    pairing = client.post("/api/pairings", json={"name": name, "target": target})
    assert pairing.status_code == 200
    code = pairing.json()["code"]
    registered = client.post(
        "/api/agent/register",
        json={
            "code": code,
            "name": name,
            "platform": {"mac-mini": "darwin", "linux-mint": "linux"}.get(target, "windows"),
        },
    )
    assert registered.status_code == 200, registered.text
    return registered.json()


def paired_computer(client: TestClient, name: str = "Studio PC", target: str = "windows") -> dict:
    """The desk's overview entry for a computer that just paired."""
    pair_device(client, name, target)
    return client.get("/api/overview").json()["devices"][0]


def clear_provider(monkeypatch) -> None:
    """No provider spec and no provider key: this desk has no model."""
    monkeypatch.delenv("WTP_SKYDIVE_PROVIDER", raising=False)
    for name, _model in PROVIDERS.values():
        monkeypatch.delenv(name, raising=False)


def test_setup_login_and_pin_is_stored_hashed(tmp_path):
    with make_client(tmp_path) as client:
        assert client.get("/api/session").json() == {
            "configured": False,
            "authenticated": False,
        }
        claim(client)
        session = client.get("/api/session").json()
        assert session["configured"] is True and session["authenticated"] is True

        stored = store_call(tmp_path / "remote-desk.sqlite3", "get_setting", "pin_hash")
        assert stored and "hunter22" not in stored

        client.post("/api/logout")
        assert client.get("/api/session").json()["authenticated"] is False
        assert client.post("/api/login", json={"pin": "wrong-one"}).status_code == 401
        assert client.post("/api/login", json={"pin": "hunter22"}).status_code == 200


def test_setup_can_only_be_claimed_once(tmp_path):
    with make_client(tmp_path) as client:
        claim(client)
        assert client.post("/api/setup", json={"pin": "another-one"}).status_code == 409


def test_login_is_rate_limited(tmp_path):
    with make_client(tmp_path) as client:
        claim(client)
        client.post("/api/logout")
        codes = [
            client.post("/api/login", json={"pin": "nope-nope"}).status_code for _ in range(11)
        ]
        first_lockout = codes.index(429)
        assert first_lockout >= 5
        assert all(code == 429 for code in codes[first_lockout:])


def test_pairing_registers_a_computer_that_can_take_commands(tmp_path):
    with make_client(tmp_path) as client:
        claim(client)
        device = pair_device(client)
        headers = {"Authorization": f"Bearer {device['token']}"}

        # A pairing code works once.
        again = client.post(
            "/api/agent/register",
            json={"code": "ABCD-EFGH", "name": "Impostor", "platform": "windows"},
        )
        assert again.status_code == 401

        assert client.post("/api/agent/poll", headers=headers).json()["commands"] == []

        sent = client.post(
            "/api/commands",
            json={"device_id": device["device_id"], "action": "news.draft.open", "draft_id": 42},
        )
        assert sent.status_code == 200

        polled = client.post("/api/agent/poll", headers=headers).json()["commands"]
        assert len(polled) == 1
        assert polled[0]["action"] == "news.draft.open"
        assert polled[0]["draft_id"] == 42

        # Delivered commands are not handed out twice.
        assert client.post("/api/agent/poll", headers=headers).json()["commands"] == []

        report = client.post(
            "/api/agent/report",
            headers=headers,
            json={"command_id": polled[0]["id"], "status": "done", "detail": "launch_requested"},
        )
        assert report.status_code == 200

        overview = client.get("/api/overview").json()
        assert [d["name"] for d in overview["devices"]] == ["Studio PC"]
        assert overview["devices"][0]["online"] is True
        assert overview["commands"][0]["status"] == "done"


def test_agent_api_rejects_missing_or_unknown_tokens(tmp_path):
    with make_client(tmp_path) as client:
        claim(client)
        pair_device(client)
        assert client.post("/api/agent/poll").status_code == 401
        assert (
            client.post("/api/agent/poll", headers={"Authorization": "Bearer nope"}).status_code
            == 401
        )


def test_phone_api_requires_a_session(tmp_path):
    with make_client(tmp_path) as client:
        assert client.get("/api/overview").status_code == 401
        assert (
            client.post("/api/pairings", json={"name": "x", "target": "windows"}).status_code == 401
        )
        assert (
            client.post(
                "/api/commands", json={"device_id": "x", "action": "system.status"}
            ).status_code
            == 401
        )


def test_a_computer_only_accepts_the_actions_it_was_paired_for(tmp_path):
    with make_client(tmp_path) as client:
        claim(client)
        windows = pair_device(client, "Studio PC", "windows")
        mac = pair_device(client, "Mac mini", "mac-mini")
        server = pair_device(client, "Hermes", "hermes-contabo")

        def send(device_id, action, draft_id=None):
            body = {"device_id": device_id, "action": action}
            if draft_id is not None:
                body["draft_id"] = draft_id
            return client.post("/api/commands", json=body)

        # Final Cut is Mac-only.
        assert send(windows["device_id"], "editor.final_cut.open").status_code == 400
        assert send(mac["device_id"], "editor.final_cut.open").status_code == 200
        # Servers only report status.
        assert send(server["device_id"], "news.drafts.open").status_code == 400
        assert send(server["device_id"], "system.status").status_code == 200
        # Opening a specific draft needs a numeric post ID.
        assert send(windows["device_id"], "news.draft.open").status_code == 400
        assert send(windows["device_id"], "news.draft.open", 0).status_code == 422
        # Unknown actions are refused outright.
        assert send(windows["device_id"], "system.shell").status_code == 400
        # Unknown computers are refused.
        assert send("not-a-device", "system.status").status_code == 404


def test_removing_a_computer_revokes_its_token(tmp_path):
    with make_client(tmp_path) as client:
        claim(client)
        device = pair_device(client)
        headers = {"Authorization": f"Bearer {device['token']}"}
        assert client.delete(f"/api/devices/{device['device_id']}").status_code == 200
        assert client.get("/api/overview").json()["devices"] == []
        assert client.post("/api/agent/poll", headers=headers).status_code == 401


def test_unanswered_command_is_reported_as_failed(tmp_path):
    with make_client(tmp_path) as client:
        claim(client)
        device = pair_device(client)
        client.post(
            "/api/commands",
            json={"device_id": device["device_id"], "action": "system.status"},
        )
        store_call(tmp_path / "remote-desk.sqlite3", "expire_stale", 0)
        command = client.get("/api/overview").json()["commands"][0]
        assert command["status"] == "failed"
        assert command["detail"] == "No answer from the computer"


def test_a_fresh_desk_has_no_computers_until_one_pairs(tmp_path):
    with make_client(tmp_path) as client:
        claim(client)
        assert client.get("/api/overview").json()["devices"] == []
        # The one computer the desk lists is the one that just paired for real.
        device = paired_computer(client)
        assert device["name"] == "Studio PC" and "demo" not in device
        assert {a["key"] for a in device["actions"]} == set(catalog.CAPABILITIES["windows"])


def test_simulated_results_cover_every_action():
    for target, keys in catalog.CAPABILITIES.items():
        for key in keys:
            draft = 7 if key == "news.draft.open" else None
            status, detail = catalog.simulate_execution(target, key, draft)
            assert status == "done" and detail


def test_profile_is_saved_for_the_phone_and_delivered_to_the_agent(tmp_path):
    with make_client(tmp_path) as client:
        claim(client)
        assert client.get("/api/profile").json() == {"fields": {}}
        saved = client.put(
            "/api/profile",
            json={"fields": {"email": " me@example.com ", "phone": "555-0100"}},
        )
        assert saved.status_code == 200
        assert saved.json()["fields"] == {"email": "me@example.com", "phone": "555-0100"}
        assert client.get("/api/profile").json()["fields"]["phone"] == "555-0100"

        device = pair_device(client)
        headers = {"Authorization": f"Bearer {device['token']}"}
        agent = client.get("/api/agent/profile", headers=headers)
        assert agent.status_code == 200
        assert agent.json()["fields"]["email"] == "me@example.com"

        server = pair_device(client, name="Hermes", target="hermes-contabo")
        server_headers = {"Authorization": f"Bearer {server['token']}"}
        assert client.get("/api/agent/profile", headers=server_headers).status_code == 403


def test_skydive_runs_an_instant_command_without_a_model(tmp_path):
    with make_client(tmp_path) as client:
        claim(client)
        device = paired_computer(client)
        result = client.post(
            "/api/skydive", json={"text": "scroll down", "device_id": device["id"]}
        )
        assert result.status_code == 200
        body = result.json()
        assert body["mode"] == "instant"
        assert body["platform"] == "windows"
        assert body["device_name"] == "Studio PC"
        assert body["dry_run"] is True
        assert body["lines"] and body["executed"] == body["lines"]

        # The desk keeps one engine per computer, so "again" repeats that scroll.
        again = client.post(
            "/api/skydive", json={"text": "again", "device_id": device["id"]}
        ).json()
        assert again["mode"] == "instant"
        assert again["lines"] == body["lines"]


def test_skydive_routes_a_phrase_with_a_slot_without_a_model(tmp_path):
    with make_client(tmp_path) as client:
        claim(client)
        device = paired_computer(client)
        body = client.post(
            "/api/skydive",
            json={"text": "google best pizza in chicago", "device_id": device["id"]},
        ).json()
        assert body["mode"] == "routed"
        assert body["template"] == "web_search"
        assert body["lines"] == ['open "https://www.google.com/search?q=best+pizza+in+chicago"']
        assert body["executed"] == body["lines"]


def test_skydive_plans_against_the_computers_shortcuts(tmp_path):
    with make_client(tmp_path) as client:
        claim(client)
        mac = pair_device(client, "Mac mini", "mac-mini")
        body = client.post(
            "/api/skydive", json={"text": "zoom in", "device_id": mac["device_id"]}
        ).json()
        assert body["mode"] == "instant"
        assert body["platform"] == "macos"
        assert body["lines"] == ["press cmd+="]


def test_skydive_reports_that_a_task_needs_a_model(tmp_path, monkeypatch):
    clear_provider(monkeypatch)
    with make_client(tmp_path) as client:
        claim(client)
        body = client.post("/api/skydive", json={"text": "summarize my inbox"}).json()
        assert body["mode"] == "needs_model"
        assert body["provider"] is None
        assert body["lines"] == []


def test_skydive_plans_with_a_configured_provider(tmp_path, monkeypatch):
    monkeypatch.setenv("WTP_SKYDIVE_PROVIDER", "fake:demo")
    with make_client(tmp_path) as client:
        claim(client)
        body = client.post("/api/skydive", json={"text": "summarize my inbox"}).json()
        assert body["mode"] == "planned"
        assert body["provider"] == "fake:demo"
        assert body["executed"] and body["executed"] == body["lines"]


def test_skydive_rejects_unknown_computers_and_requires_sign_in(tmp_path):
    with make_client(tmp_path) as client:
        assert client.post("/api/skydive", json={"text": "scroll down"}).status_code == 401
        claim(client)
        assert (
            client.post(
                "/api/skydive", json={"text": "scroll down", "device_id": "not-a-device"}
            ).status_code
            == 404
        )


def read_events(response) -> list[tuple[str, dict]]:
    """The server-sent events of a streamed response, in order."""
    events = []
    for frame in response.text.split("\n\n"):
        name = ""
        data = ""
        for line in frame.split("\n"):
            if line.startswith("event:"):
                name = line[len("event:"):].strip()
            elif line.startswith("data:"):
                data += line[len("data:"):].strip()
        if name and data:
            events.append((name, json.loads(data)))
    return events


def test_skydive_answers_with_a_spoken_sentence(tmp_path):
    with make_client(tmp_path) as client:
        claim(client)
        device = paired_computer(client)
        body = client.post(
            "/api/skydive", json={"text": "scroll down", "device_id": device["id"]}
        ).json()
        assert body["spoken"] == "Scrolling down."


def test_skydive_stream_reports_the_tier_before_the_done_result(tmp_path):
    with make_client(tmp_path) as client:
        claim(client)
        device = paired_computer(client)
        response = client.post(
            "/api/skydive/stream",
            json={"text": "google best pizza in chicago", "device_id": device["id"]},
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        events = read_events(response)
        assert [name for name, _ in events] == ["heard", "tier", "lines", "done"]
        assert events[0][1] == {"text": "google best pizza in chicago"}
        tier = events[1][1]
        assert tier["mode"] == "routed"
        assert tier["template"] == "web_search"
        # The sentence to say arrives with the tier, before the lines are run.
        assert tier["spoken"] == "Searching Google for best pizza in chicago."
        lines = events[2][1]["lines"]
        assert lines == ['open "https://www.google.com/search?q=best+pizza+in+chicago"']
        done = events[3][1]
        assert done["mode"] == "routed"
        assert done["lines"] == lines
        assert done["executed"] == lines
        assert done["spoken"] == "Searching Google for best pizza in chicago."


def test_skydive_stream_speaks_up_before_a_planner_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("WTP_SKYDIVE_PROVIDER", "fake:demo")
    with make_client(tmp_path) as client:
        claim(client)
        events = read_events(
            client.post("/api/skydive/stream", json={"text": "summarize my inbox"})
        )
        assert [name for name, _ in events] == ["heard", "tier", "lines", "done"]
        assert events[1][1]["mode"] == "needs_model"
        assert events[1][1]["spoken"] == "Thinking about that."
        done = events[3][1]
        assert done["mode"] == "planned"
        assert done["spoken"].startswith("The plan has")


def test_skydive_stream_needs_a_model_without_a_planner(tmp_path, monkeypatch):
    clear_provider(monkeypatch)
    with make_client(tmp_path) as client:
        claim(client)
        events = read_events(
            client.post("/api/skydive/stream", json={"text": "summarize my inbox"})
        )
        # Nothing to run, so no lines event: heard, tier, done.
        assert [name for name, _ in events] == ["heard", "tier", "done"]
        expected = "I don't know that one yet, and no model is set up on this desk."
        assert events[1][1]["spoken"] == expected
        assert events[2][1]["mode"] == "needs_model"
        assert events[2][1]["spoken"] == expected


def test_skydive_stream_requires_sign_in(tmp_path):
    with make_client(tmp_path) as client:
        assert client.post("/api/skydive/stream", json={"text": "scroll down"}).status_code == 401


def test_profile_rejects_unknown_fields_and_requires_sign_in(tmp_path):
    with make_client(tmp_path) as client:
        assert client.get("/api/profile").status_code == 401
        claim(client)
        assert client.put("/api/profile", json={"fields": {"nope": "x"}}).status_code == 400
        assert client.put("/api/profile", json={"fields": {"email": "x" * 201}}).status_code == 400
