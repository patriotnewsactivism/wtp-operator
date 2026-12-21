"""Authenticated control-plane access to the same paired desktop relay.

No device credentials or PIN cookies leave this hub. Only paired, non-demo
computers are exposed. A human controller and a service controller cannot share
the input lease. Jobs are never replayed after disconnect/restart.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import time

from fastapi import Depends, HTTPException, Request, Response

from wtp_operator.remote import actions as catalog
from wtp_operator.remote.live import Controller
from wtp_operator.remote.live_protocol import INPUT
from wtp_operator.remote.security import hash_token, new_pairing_code


def integration_authorized(request) -> bool:
    expected = os.environ.get("WTP_CONTROL_TOKEN", "")
    supplied = request.headers.get("authorization", "")
    return bool(len(expected) >= 32 and secrets.compare_digest(supplied, "Bearer " + expected))


class ServiceSocket:
    def __init__(self, token: str, changed, owner: str):
        self.headers = {"authorization": "Bearer " + token}
        self.frame = None
        self.frame_at = 0
        self.desktop = {"status": "connecting"}
        self.events = []
        self.changed = changed
        self.closed = False
        self.job_id = None
        self.last_job_id = None
        self.last_used = time.monotonic()
        self.owner = owner

    async def send_bytes(self, frame):
        self.frame = frame
        self.frame_at = time.time()

    async def send_text(self, payload):
        event = json.loads(payload)
        self.events = (self.events + [event])[-30:]
        if event.get("type") == "desktop":
            self.desktop = event
        if self.job_id:
            await self.changed(self.job_id, event)
            if event.get("type") in ("result", "error"):
                self.job_id = None

    async def close(self, code=1000, reason=""):
        self.closed = True
        if self.job_id:
            await self.changed(
                self.job_id,
                {
                    "type": "disconnected",
                    "message": reason or "Desktop disconnected; check its outcome before retrying.",
                },
            )


def install_integrations(app, store, live):
    sessions = {}

    async def changed(job_id, event):
        kind = event.get("type")
        status = {
            "approval": "needs_approval",
            "error": "failed",
            "result": "reported",
            "disconnected": "interrupted",
        }.get(kind, "running")
        await store.update_job(job_id, status, json.dumps(event))

    def require_service(request: Request):
        if not integration_authorized(request):
            raise HTTPException(401, "Integration credential required")

    async def device(device_id):
        d = await store.get_device(device_id)
        if not d or d.get("demo"):
            raise HTTPException(404, "Paired computer not found")
        allowed = os.environ.get("WTP_CONTROL_DEVICES", "").split(",")
        if any(allowed) and device_id not in allowed:
            raise HTTPException(403, "Computer is not enabled for this integration")
        return d

    def owner(request: Request):
        value = request.headers.get("x-wtp-session", "")
        if not re.fullmatch(r"[a-f0-9]{32}", value):
            raise HTTPException(400, "A control session is required")
        return value

    async def session(device_id, lease_owner):
        await device(device_id)
        if not live:
            raise HTTPException(503, "Live desktop relay is disabled")
        agent = live.agents.get(device_id)
        if not agent:
            raise HTTPException(409, "Computer is offline or has no desktop adapter")
        prior = sessions.get(device_id)
        if prior and not prior.closed and agent.controller and agent.controller.socket is prior:
            if prior.owner != lease_owner:
                raise HTTPException(
                    409,
                    "Another desk or voice session controls this computer; release it there first",
                )
            prior.last_used = time.monotonic()
            return prior, agent
        if agent.controller:
            raise HTTPException(409, "A person or another agent currently controls this computer")
        socket = ServiceSocket(os.environ["WTP_CONTROL_TOKEN"], changed, lease_owner)
        controller = Controller(socket=socket, cookie="control-plane")
        agent.controller = controller
        sessions[device_id] = socket
        try:
            await agent.send({"type": "start", "session": controller.session})
        except Exception:
            agent.controller = None
            raise HTTPException(503, "Could not start the desktop session") from None
        return socket, agent

    root = "/api/integrations"
    deps = [Depends(require_service)]

    @app.post(root + "/pairings", dependencies=deps)
    async def pair(request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(400, "Send a JSON object")
        name, target = body.get("name", ""), body.get("target", "")
        if (
            not isinstance(name, str)
            or not 1 <= len(name.strip()) <= 60
            or target not in catalog.TARGET_LABELS
        ):
            raise HTTPException(400, "A computer name and supported target are required")
        code = new_pairing_code()
        await store.create_pairing(hash_token(code), name.strip(), target)
        return {"code": code, "expires_in": 900, "target": target}

    @app.get(root + "/devices", dependencies=deps)
    async def devices():
        result = []
        for d in await store.list_devices():
            try:
                await device(d["id"])
            except HTTPException:
                continue
            ready = bool(live and live.available(d["id"]))
            result.append(
                {k: d[k] for k in ("id", "name", "target", "last_seen")}
                | {
                    "desktop": ready,
                    "capabilities": ["screen", "keyboard", "pointer", "commands"]
                    if ready
                    else ["catalog"],
                    "controlled": bool(ready and live.agents[d["id"]].controller),
                }
            )
        return {"devices": result}

    @app.get(root + "/devices/{device_id}/state", dependencies=deps)
    async def state(device_id: str, request: Request):
        socket, _ = await session(device_id, owner(request))
        return {
            "desktop": socket.desktop,
            "events": socket.events,
            "frame_at": socket.frame_at,
            "job_id": socket.job_id,
            "last_job_id": socket.last_job_id,
        }

    @app.get(root + "/devices/{device_id}/snapshot", dependencies=deps)
    async def snapshot(device_id: str, request: Request):
        socket, _ = await session(device_id, owner(request))
        for _ in range(25):
            if socket.frame and time.time() - socket.frame_at < 3:
                return Response(
                    socket.frame,
                    media_type="image/jpeg",
                    headers={"Cache-Control": "no-store", "X-Frame-Time": str(socket.frame_at)},
                )
            await asyncio.sleep(0.1)
        raise HTTPException(409, "No current frame; the desktop may be locked")

    @app.post(root + "/devices/{device_id}/input", dependencies=deps)
    async def send_input(device_id: str, request: Request):
        socket, agent = await session(device_id, owner(request))
        try:
            event = INPUT.validate_python(await request.json())
        except ValueError:
            raise HTTPException(400, "Invalid desktop input") from None
        if event.type == "command":
            raise HTTPException(400, "Use the durable command endpoint")
        socket.last_used = time.monotonic()
        await agent.send(event.model_dump() | {"session": agent.controller.session})
        return {
            "status": "input_sent",
            "note": "Input was delivered. Inspect a fresh screenshot to verify its effect.",
        }

    @app.post(root + "/devices/{device_id}/commands", dependencies=deps)
    async def command(device_id: str, request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(400, "Send a JSON object")
        job_id, text = body.get("request_id", ""), body.get("text", "")
        if (
            not isinstance(job_id, str)
            or not 8 <= len(job_id) <= 100
            or not all(ch.isalnum() or ch in "_-" for ch in job_id)
        ):
            raise HTTPException(400, "Unique request_id required")
        if not isinstance(text, str) or not 1 <= len(text) <= 2000:
            raise HTTPException(400, "Command must contain 1–2000 characters")
        await device(device_id)
        row = await store.get_job(job_id)
        if row:
            if row["device"] != device_id or row["command"] != text:
                raise HTTPException(409, "request_id already belongs to a different command")
            return row
        socket, agent = await session(device_id, owner(request))
        if socket.job_id:
            raise HTTPException(409, "A command is already running on this computer")
        row = await store.create_job_if_absent(job_id, device_id, text)
        if row is None:
            existing = await store.get_job(job_id)
            if not existing or existing["device"] != device_id or existing["command"] != text:
                raise HTTPException(409, "request_id already belongs to a different command")
            return existing
        socket.job_id = job_id
        socket.last_job_id = job_id
        try:
            await agent.send({"type": "command", "text": text, "session": agent.controller.session})
        except Exception:
            await changed(
                job_id,
                {
                    "type": "disconnected",
                    "message": "Command admission was interrupted; it will not be replayed.",
                },
            )
            raise HTTPException(503, "Command delivery was interrupted") from None
        return {"id": job_id, "device": device_id, "status": "running"}

    @app.get(root + "/commands/{job_id}", dependencies=deps)
    async def get_command(job_id: str):
        row = await store.get_job(job_id)
        if not row:
            raise HTTPException(404, "Command not found")
        await device(row["device"])
        return row

    @app.post(root + "/commands/{job_id}/verify", dependencies=deps)
    async def verify_command(job_id: str, request: Request):
        row = await get_command(job_id)
        if row["status"] == "completed":
            return row
        if row["status"] != "reported":
            raise HTTPException(409, "Only a reported result can be verified")
        body = await request.json()
        evidence = body.get("evidence") if isinstance(body, dict) else None
        socket, _ = await session(row["device"], owner(request))
        try:
            frame_at = float(body.get("frame_at", 0))
        except (ValueError, TypeError):
            raise HTTPException(400, "A current screenshot is required") from None
        if (
            not evidence
            or not isinstance(evidence, str)
            or len(evidence) > 2000
            or not socket.frame
            or not row["updated"] <= frame_at <= socket.frame_at
            or time.time() - frame_at > 10
        ):
            raise HTTPException(
                409, "Inspect a current screenshot taken after the result, then provide evidence"
            )
        receipt = json.dumps(
            {
                "report": row["result"],
                "evidence": evidence,
                "frame_at": frame_at,
                "verified_at": time.time(),
            }
        )
        await store.verify_job(job_id, receipt)
        return await get_command(job_id)

    @app.post(root + "/devices/{device_id}/release", dependencies=deps)
    async def release(device_id: str, request: Request):
        return await release_session(device_id, owner(request))

    async def release_session(device_id, lease_owner=None):
        await device(device_id)
        prior = sessions.get(device_id)
        if prior and lease_owner and prior.owner != lease_owner:
            raise HTTPException(409, "Control belongs to another session")
        socket = sessions.pop(device_id, None)
        agent = live.agents.get(device_id) if live else None
        if socket and agent and agent.controller and agent.controller.socket is socket:
            try:
                await agent.send({"type": "stop", "session": agent.controller.session})
            finally:
                agent.controller = None
                await socket.close(reason="Control was released")
        return {"status": "released"}

    async def expire_idle():
        try:
            while True:
                await asyncio.sleep(10)
                for device_id, socket in list(sessions.items()):
                    timeout = 600 if socket.job_id else 60
                    if socket.closed or time.monotonic() - socket.last_used > timeout:
                        try:
                            await release_session(device_id)
                        except HTTPException:
                            sessions.pop(device_id, None)
        finally:
            for device_id in list(sessions):
                try:
                    await release_session(device_id)
                except HTTPException:
                    sessions.pop(device_id, None)

    return sessions, expire_idle
