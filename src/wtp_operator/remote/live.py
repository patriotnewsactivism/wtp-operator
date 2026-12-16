"""In-memory relay for authenticated paired desktop sessions."""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from wtp_operator.remote.actions import DESKTOP_PLATFORMS
from wtp_operator.remote.live_protocol import (
    AUDIO_TAG,
    INPUT,
    MAX_CONTROL,
    MAX_FRAME,
    OUTPUT,
    VERSION,
)


def secure_socket(socket: WebSocket) -> bool:
    loopback = ("127.0.0.1", "::1")
    return socket.url.scheme == "wss" or (
        socket.url.hostname in ("localhost", *loopback)
        and socket.client is not None
        and socket.client.host in loopback
    )


async def close(socket: WebSocket, code: int = 1000, reason: str = "") -> None:
    with contextlib.suppress(RuntimeError, OSError, WebSocketDisconnect, TimeoutError):
        await asyncio.wait_for(socket.close(code, reason), 2)


@dataclass
class Controller:
    socket: WebSocket
    cookie: str
    session: str = field(default_factory=lambda: uuid.uuid4().hex)


@dataclass
class Agent:
    socket: WebSocket
    controller: Controller | None = None
    sending: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def send(self, event: dict) -> None:
        async with self.sending:
            await asyncio.wait_for(self.socket.send_json(event), 2)


class LiveRelay:
    def __init__(self, app: FastAPI, authorize_phone, authorize_agent, cookie_name: str):
        self.agents: dict[str, Agent] = {}
        self.authorize_phone = authorize_phone
        self.authorize_agent = authorize_agent
        self.cookie_name = cookie_name
        app.add_api_websocket_route("/api/live/agent", self.agent)
        app.add_api_websocket_route("/api/live/{device_id}", self.controller)

    def available(self, device_id: str) -> bool:
        return device_id in self.agents

    async def remove(self, device_id: str) -> None:
        agent = self.agents.pop(device_id, None)
        if agent:
            await close(agent.socket, 1008, "Computer removed")
            if agent.controller:
                await close(agent.controller.socket, 1008, "Computer removed")

    async def logout(self, cookie: str | None) -> None:
        for agent in list(self.agents.values()):
            controller = agent.controller
            if controller and controller.cookie == cookie:
                await close(controller.socket, 1008, "Signed out")

    async def agent(self, socket: WebSocket) -> None:
        if not secure_socket(socket) or socket.query_params.get("v") != str(VERSION):
            await close(socket, 1008)
            return
        try:
            device = await self.authorize_agent(socket)
        except HTTPException:
            await close(socket, 1008)
            return
        device_id = device["id"]
        if device["target"] not in DESKTOP_PLATFORMS or device["demo"] or self.available(device_id):
            await close(socket, 1008)
            return
        agent = Agent(socket)
        self.agents[device_id] = agent
        try:
            await socket.accept()
            while True:
                raw = await socket.receive()
                if raw["type"] == "websocket.disconnect":
                    break
                controller = agent.controller
                if not controller:
                    continue
                try:
                    if not self.authorize_phone(controller.socket):
                        await close(controller.socket, 1008, "Session expired")
                        continue
                    if (frame := raw.get("bytes")) is not None:
                        prefix = controller.session.encode()
                        picture = frame.startswith(prefix + b"\xff\xd8")
                        sound = frame.startswith(prefix + AUDIO_TAG)
                        if 32 < len(frame) <= MAX_FRAME + 32 and (picture or sound):
                            await asyncio.wait_for(controller.socket.send_bytes(frame[32:]), 2)
                    elif (payload := raw.get("text")) and len(payload) <= MAX_CONTROL:
                        message = json.loads(payload)
                        if (
                            isinstance(message, dict)
                            and message.pop("session", None) == controller.session
                        ):
                            event = OUTPUT.validate_python(message)
                            await asyncio.wait_for(
                                controller.socket.send_text(event.model_dump_json()), 2
                            )
                except (ValidationError, ValueError):
                    continue
                except (RuntimeError, OSError, WebSocketDisconnect, TimeoutError):
                    await close(controller.socket, 1011, "Desktop connection interrupted")
        finally:
            if self.agents.get(device_id) is agent:
                self.agents.pop(device_id)
            if agent.controller:
                await close(agent.controller.socket, 1011, "Desktop agent disconnected")

    async def controller(self, socket: WebSocket, device_id: str) -> None:
        origin = socket.headers.get("origin", "")
        host = socket.headers.get("host", "")
        scheme = "https" if socket.url.scheme == "wss" else "http"
        if (
            not secure_socket(socket)
            or origin != f"{scheme}://{host}"
            or urlsplit(origin).netloc != host
            or not self.authorize_phone(socket)
        ):
            await close(socket, 1008)
            return
        agent = self.agents.get(device_id)
        if not agent or agent.controller:
            await socket.accept()
            await close(socket, 1013, "Computer unavailable or already controlled")
            return
        controller = Controller(socket, socket.cookies[self.cookie_name])
        agent.controller = controller
        try:
            await socket.accept()
            await agent.send({"type": "start", "session": controller.session})
            while self.authorize_phone(socket):
                try:
                    payload = await asyncio.wait_for(socket.receive_text(), 3)
                except TimeoutError:
                    continue
                if len(payload) > MAX_CONTROL:
                    await close(socket, 1009, "Input is too large")
                    return
                try:
                    event = INPUT.validate_json(payload)
                except ValidationError:
                    await close(socket, 1008, "Unsupported desktop input")
                    return
                await agent.send(event.model_dump() | {"session": controller.session})
            await close(socket, 1008, "Session expired")
        except (RuntimeError, OSError, WebSocketDisconnect, TimeoutError):
            await close(socket, 1011, "Desktop connection interrupted")
        finally:
            try:
                await agent.send({"type": "stop", "session": controller.session})
            except (RuntimeError, OSError, WebSocketDisconnect, TimeoutError):
                await close(agent.socket, 1011, "Could not end desktop session")
            finally:
                agent.controller = None
