"""Skydive on the remote desk stays a dry run and honours planner gating."""

from __future__ import annotations

from fastapi.testclient import TestClient

from wtp_operator.remote.hub import create_app
from wtp_operator.skydive import DryRunExecutor, FreefallActExecutor
from wtp_operator.skydive_planner import PROVIDERS
from wtp_operator.tests.test_remote import claim, clear_provider, paired_computer, read_events


def test_desk_skydive_uses_a_dry_run_executor_and_never_injects_input(tmp_path):
    app = create_app(tmp_path)
    with TestClient(app) as client:
        claim(client)
        device = paired_computer(client)
        body = client.post(
            "/api/skydive", json={"text": "scroll down", "device_id": device["id"]}
        ).json()
        assert body["dry_run"] is True
        assert body["executed"] == body["lines"]
        engines = list(app.state.skydive_engines.values())
        assert engines
        for engine in engines:
            assert isinstance(engine.executor, DryRunExecutor)
            assert not isinstance(engine.executor, FreefallActExecutor)


def test_desk_stream_done_payload_is_always_a_dry_run(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        claim(client)
        events = read_events(client.post("/api/skydive/stream", json={"text": "scroll down"}))
        done = events[-1][1]
        assert events[-1][0] == "done"
        assert done["dry_run"] is True
        assert done["mode"] == "instant"


def test_desk_does_not_plan_when_no_permitted_provider_is_configured(tmp_path, monkeypatch):
    clear_provider(monkeypatch)
    with TestClient(create_app(tmp_path)) as client:
        claim(client)
        body = client.post("/api/skydive", json={"text": "summarize my inbox"}).json()
        assert body["mode"] == "needs_model"
        assert body["provider"] is None
        assert body["lines"] == []
        assert body["executed"] == []
        assert body["dry_run"] is True


def test_desk_plans_from_an_openrouter_key_when_provider_is_unset(tmp_path, monkeypatch):
    clear_provider(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    async def fake_plan(self, request, frame=None):
        return ['say "planned from the desk key"']

    monkeypatch.setattr("wtp_operator.skydive_planner.ModelPlanner.plan_async", fake_plan)
    with TestClient(create_app(tmp_path)) as client:
        claim(client)
        body = client.post("/api/skydive", json={"text": "summarize my inbox"}).json()
        assert body["provider"] == f"openrouter:{PROVIDERS['openrouter'][1]}"
        assert body["mode"] == "planned"
        assert body["dry_run"] is True
        assert body["executed"] == body["lines"]
