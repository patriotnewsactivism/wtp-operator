"""Remote Desk WebSocket TLS/proxy configuration validation."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from wtp_operator.remote.hub import create_app
from wtp_operator.remote.live import (
    configured_public_origin,
    origin_allowed,
    proxy_terminates_tls,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1", True),
        ("true", False),
        ("yes", False),
        ("0", False),
        ("", False),
    ],
)
def test_trust_proxy_accepts_only_the_documented_flag(value, expected):
    assert proxy_terminates_tls({"WTP_REMOTE_TRUST_PROXY": value}) is expected
    assert proxy_terminates_tls({}) is False


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://desk.example", "https://desk.example"),
        ("https://desk.example/", "https://desk.example"),
        ("https://desk.example:8443", "https://desk.example:8443"),
        ("http://127.0.0.1:3000", "http://127.0.0.1:3000"),
        ("desk.example", ""),
        ("https://desk.example/app", ""),
        ("https://desk.example?x=1", ""),
        ("https://user:pass@desk.example", ""),
        ("ftp://desk.example", ""),
        ("", ""),
        ("   ", ""),
    ],
)
def test_public_origin_must_be_an_exact_http_origin(raw, expected):
    assert configured_public_origin({"WTP_REMOTE_PUBLIC_ORIGIN": raw}) == expected


def test_origin_allowed_requires_same_origin_or_configured_public_origin(monkeypatch):
    monkeypatch.delenv("WTP_REMOTE_PUBLIC_ORIGIN", raising=False)
    assert origin_allowed("https://desk.example", "https://desk.example")
    assert origin_allowed("https://desk.example/", "https://desk.example")
    assert not origin_allowed("", "https://desk.example")
    assert not origin_allowed("https://other.example", "https://desk.example")

    monkeypatch.setenv("WTP_REMOTE_PUBLIC_ORIGIN", "https://desk.example")
    assert origin_allowed("https://desk.example", "http://internal:3000")
    monkeypatch.setenv("WTP_REMOTE_PUBLIC_ORIGIN", "https://desk.example/not-an-origin")
    assert not origin_allowed("https://desk.example", "http://internal:3000")


def test_trusted_proxy_treats_plain_ws_origin_as_https(tmp_path, monkeypatch):
    monkeypatch.setenv("WTP_REMOTE_TRUST_PROXY", "1")
    monkeypatch.delenv("WTP_REMOTE_PUBLIC_ORIGIN", raising=False)
    with TestClient(create_app(tmp_path, desktop=True), base_url="http://testserver") as client:
        assert client.post("/api/setup", json={"pin": "900123"}).is_success
        code = client.post("/api/pairings", json={"name": "Studio PC", "target": "windows"}).json()[
            "code"
        ]
        pairing = client.post(
            "/api/agent/register",
            json={"code": code, "name": "Studio PC", "platform": "windows"},
        ).json()
        live = f"ws://testserver/api/live/{pairing['device_id']}"

        # Browser Origin is HTTPS because the proxy terminated TLS; Host still matches.
        with client.websocket_connect(live, headers={"origin": "https://testserver"}) as phone:
            assert phone.receive()["code"] == 1013
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(live, headers={"origin": "http://testserver"}),
        ):
            pytest.fail("Cleartext page origin accepted behind a TLS proxy")


def test_malformed_public_origin_does_not_open_the_socket(tmp_path, monkeypatch):
    monkeypatch.setenv("WTP_REMOTE_PUBLIC_ORIGIN", "desk.example")
    with TestClient(create_app(tmp_path, desktop=True), base_url="https://testserver") as client:
        assert client.post("/api/setup", json={"pin": "900123"}).is_success
        code = client.post("/api/pairings", json={"name": "Studio PC", "target": "windows"}).json()[
            "code"
        ]
        pairing = client.post(
            "/api/agent/register",
            json={"code": code, "name": "Studio PC", "platform": "windows"},
        ).json()
        live = f"wss://testserver/api/live/{pairing['device_id']}"
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(live, headers={"origin": "https://desk.example"}),
        ):
            pytest.fail("Malformed public origin accepted")
