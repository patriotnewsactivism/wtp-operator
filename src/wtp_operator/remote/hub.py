"""The remote desk hub: the phone UI plus the API your computers poll."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from wtp_operator.remote import actions as catalog
from wtp_operator.remote import fleet as ssh_fleet
from wtp_operator.remote import profile as presets
from wtp_operator.remote.integrations import install_integrations, integration_authorized
from wtp_operator.remote.live import LiveRelay
from wtp_operator.remote.security import (
    hash_pin,
    hash_token,
    new_pairing_code,
    new_token,
    sign,
    unsign,
    verify_pin,
)
from wtp_operator.remote.store import Store
from wtp_operator.skydive import DryRunExecutor, SkydiveEngine, SkydiveResult, run_plan
from wtp_operator.skydive_planner import configured_provider
from wtp_operator.skydive_voice import spoken_for_tier, spoken_summary

COOKIE_NAME = "wtp_remote_session"
SESSION_TTL = 60 * 60 * 24 * 30
ONLINE_WINDOW = 45  # seconds since last poll before a computer is shown offline
LOGIN_WINDOW = 300  # seconds
LOGIN_ATTEMPTS = 10

# Which freefall shortcut set a paired computer's target plans against.
SKYDIVE_PLATFORMS = {"windows": "windows", "mac-mini": "macos", "linux-mint": "linux"}

WEB_DIR = Path(__file__).parent / "web"
DEFAULT_DATA_DIR = Path(os.environ.get("WTP_REMOTE_DATA_DIR", "~/.wtp-remote")).expanduser()


# --- request bodies -----------------------------------------------------
class PinBody(BaseModel):
    pin: str = Field(min_length=6, max_length=128)


class CommandBody(BaseModel):
    device_id: str
    action: str
    draft_id: int | None = Field(default=None, gt=0)


class PairingBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    target: str


class RegisterBody(BaseModel):
    code: str = Field(min_length=4, max_length=32)
    name: str = Field(min_length=1, max_length=60)
    platform: str = Field(default="unknown", max_length=40)


class ReportBody(BaseModel):
    command_id: str
    status: str
    detail: str | None = Field(default=None, max_length=400)


class ProfileBody(BaseModel):
    fields: dict[str, str] = Field(default_factory=dict)


class SkydiveBody(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    device_id: str | None = None


class FleetNameBody(BaseModel):
    name: str = Field(min_length=1, max_length=40)


class FleetRunBody(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    command: str = Field(min_length=1, max_length=4000)
    timeout: float | None = Field(default=None, ge=1, le=120)


# --- app factory --------------------------------------------------------
def create_app(
    data_dir: Path | str | None = None,
    desktop: bool | None = None,
) -> FastAPI:
    use_database = data_dir is None
    database_url = os.environ.get("DATABASE_URL") if use_database else None
    if database_url:
        store = Store(database_url=database_url)
    else:
        if use_database and os.environ.get("VERCEL") == "1":
            raise RuntimeError("DATABASE_URL is required to persist the remote desk on Vercel")
        local_data_dir = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
        store = Store(local_data_dir / "remote-desk.sqlite3")
    if desktop is None:
        desktop = os.environ.get("WTP_REMOTE_DESKTOP") == "1"
    setup_owner = os.environ.get("WTP_REMOTE_SETUP_LOGIN")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await store.init()
        await store.init_setting("session_key", secrets.token_hex(32))
        app.state.signing_key = (await store.get_setting("session_key")).encode("utf-8")
        await store.interrupt_running_jobs()
        tasks: list[asyncio.Task] = []
        tasks.append(asyncio.create_task(app.state.expire_integrations()))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            await store.close()

    app = FastAPI(title="WTP Remote Desk", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.store = store
    app.state.attempts = {}
    app.state.skydive_engines = {}

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    # --- auth helpers ---------------------------------------------------
    def session_key() -> bytes:
        return app.state.signing_key

    async def is_configured() -> bool:
        return await store.get_setting("pin_hash") is not None

    def phone(request: Request) -> bool:
        # The cookie is only valid if it is signed with this desk's session key
        # and has not expired; the key is regenerated with the database.
        return unsign(session_key(), request.cookies.get(COOKIE_NAME), SESSION_TTL) is not None

    def controller_authorized(request):
        return integration_authorized(request) or phone(request)

    def require_phone(request: Request) -> None:
        if not phone(request):
            raise HTTPException(status_code=401, detail="Sign in again")

    def throttle(request: Request) -> None:
        key = request.client.host if request.client else "unknown"
        now = time.time()
        recent = [t for t in app.state.attempts.get(key, []) if now - t < LOGIN_WINDOW]
        if len(recent) >= LOGIN_ATTEMPTS:
            raise HTTPException(status_code=429, detail="Too many attempts. Wait a few minutes.")
        recent.append(now)
        app.state.attempts[key] = recent

    def set_session(response: Response, request: Request) -> None:
        payload = {"exp": int(time.time()) + SESSION_TTL, "id": secrets.token_hex(16)}
        secure = request.url.scheme == "https"
        response.set_cookie(
            COOKIE_NAME,
            sign(session_key(), payload),
            max_age=SESSION_TTL,
            httponly=True,
            samesite="lax",
            secure=secure,
            path="/",
        )

    async def agent_device(request: Request) -> dict:
        header = request.headers.get("authorization", "")
        if not header.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="Missing device token")
        device = await store.device_by_token(hash_token(header[7:].strip()))
        if device is None:
            raise HTTPException(status_code=401, detail="Unknown device token")
        return device

    live = LiveRelay(app, controller_authorized, agent_device, COOKIE_NAME) if desktop else None
    app.state.integrations, app.state.expire_integrations = install_integrations(app, store, live)

    # --- phone pages ----------------------------------------------------
    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/api/session")
    async def session(request: Request) -> dict:
        return {
            "configured": await is_configured(),
            "authenticated": phone(request),
        }

    @app.post("/api/setup")
    async def setup(body: PinBody, request: Request, response: Response) -> dict:
        if await is_configured():
            raise HTTPException(status_code=409, detail="This desk is already claimed")
        if setup_owner and request.headers.get("tailscale-user-login") != setup_owner:
            raise HTTPException(
                status_code=403, detail="Claim this desk from the owner's private connection"
            )
        throttle(request)
        if not await store.init_setting("pin_hash", hash_pin(body.pin)):
            raise HTTPException(status_code=409, detail="This desk is already claimed")
        set_session(response, request)
        return {"ok": True}

    @app.post("/api/login")
    async def login(body: PinBody, request: Request, response: Response) -> dict:
        stored = await store.get_setting("pin_hash")
        if stored is None:
            raise HTTPException(status_code=409, detail="Finish setup first")
        throttle(request)
        if not verify_pin(body.pin, stored):
            raise HTTPException(status_code=401, detail="Wrong PIN")
        set_session(response, request)
        return {"ok": True}

    @app.post("/api/logout")
    async def logout(request: Request, response: Response) -> dict:
        if live:
            await live.logout(request.cookies.get(COOKIE_NAME))
        response.delete_cookie(COOKIE_NAME, path="/")
        return {"ok": True}

    # --- phone API ------------------------------------------------------
    @app.get("/api/profile", dependencies=[Depends(require_phone)])
    async def get_profile() -> dict:
        return {"fields": await store.get_profile()}

    @app.put("/api/profile", dependencies=[Depends(require_phone)])
    async def put_profile(body: ProfileBody) -> dict:
        try:
            fields = presets.clean(body.fields)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await store.set_profile(fields)
        return {"ok": True, "fields": fields}

    @app.get("/api/overview", dependencies=[Depends(require_phone)])
    async def overview() -> dict:
        await store.expire_stale()
        devices = []
        for device in await store.list_devices():
            last = device.get("last_seen")
            age = _age_seconds(last)
            online = age is not None and age < ONLINE_WINDOW
            devices.append(
                {
                    "id": device["id"],
                    "name": device["name"],
                    "target": device["target"],
                    "target_label": catalog.TARGET_LABELS.get(device["target"], device["target"]),
                    "online": online,
                    "desktop": bool(live and live.available(device["id"])),
                    "last_seen": last,
                    "actions": catalog.actions_for(device["target"]),
                }
            )
        commands = [
            {
                "id": command["id"],
                "device_id": command["device_id"],
                "device_name": command.get("device_name") or "Removed computer",
                "action": command["action"],
                "label": catalog.ALL_ACTIONS.get(
                    command["action"], catalog.RemoteAction(command["action"], command["action"])
                ).label,
                "draft_id": command["draft_id"],
                "status": command["status"],
                "detail": command["detail"],
                "created_at": command["created_at"],
                "updated_at": command["updated_at"],
            }
            for command in await store.recent_commands()
        ]
        snapshot = ssh_fleet.fleet_snapshot()
        return {
            "devices": devices,
            "commands": commands,
            "desktop_relay": bool(live),
            "serverless": ssh_fleet.serverless(),
            "fleet": {
                "available": snapshot["available"],
                "reason": snapshot["reason"],
                "message": snapshot["message"],
            },
        }

    @app.post("/api/commands", dependencies=[Depends(require_phone)])
    async def send_command(body: CommandBody) -> dict:
        device = await store.get_device(body.device_id)
        if device is None:
            raise HTTPException(status_code=404, detail="That computer is not paired")
        try:
            catalog.build_request(device["target"], body.action, body.draft_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        command = await store.create_command(device["id"], body.action, body.draft_id)
        return {"ok": True, "command": command}

    def skydive_engine(device_id: str | None, platform: str | None) -> SkydiveEngine:
        # One engine per computer so "again" repeats that desk's last scroll.
        key = device_id or "desk"
        engine = app.state.skydive_engines.get(key)
        if engine is None:
            engine = SkydiveEngine(platform=platform, executor=DryRunExecutor())
            app.state.skydive_engines[key] = engine
        return engine

    async def skydive_device(device_id: str | None) -> dict | None:
        if not device_id:
            return None
        device = await store.get_device(device_id)
        if device is None:
            raise HTTPException(status_code=404, detail="That computer is not paired")
        return device

    def skydive_target(device: dict | None) -> tuple[str | None, str | None]:
        if device is None:
            return None, None
        return SKYDIVE_PLATFORMS.get(device["target"]), device["name"]

    async def plan_when_needed(
        engine: SkydiveEngine, text: str, result: SkydiveResult, provider: str | None
    ) -> SkydiveResult:
        """Send a phrase neither local tier read to the configured planner."""
        if result.mode != "needs_model" or not provider:
            return result
        try:
            from wtp_operator.skydive_planner import ModelPlanner

            planner = ModelPlanner(
                provider, width=engine.width, height=engine.height, platform=engine.platform
            )
            lines = await planner.plan_async(text)
        except Exception as exc:  # unreachable provider, missing key, bad spec
            return SkydiveResult(mode="error", text=text, error=str(exc))
        if not lines:
            return result
        return run_plan(engine, text, lines)

    def skydive_payload(
        result: SkydiveResult,
        *,
        platform: str | None,
        device_name: str | None,
        provider: str | None,
    ) -> dict:
        return {
            "mode": result.mode,
            "text": result.text,
            "lines": result.lines,
            "executed": result.executed,
            "template": result.template,
            "error": result.error,
            "platform": platform,
            "device_name": device_name,
            "provider": provider,
            "dry_run": True,
            # What the phone reads out, and what it shows as understood.
            "spoken": spoken_summary(result, provider=provider),
        }

    @app.post("/api/skydive", dependencies=[Depends(require_phone)])
    async def skydive(body: SkydiveBody) -> dict:
        """Run a typed request through the grammar, the router, then the planner.

        The desk has no act backend of its own, so this is always a dry run: the
        command lines are validated and returned, never sent to a computer.
        """
        platform, device_name = skydive_target(await skydive_device(body.device_id))
        engine = skydive_engine(body.device_id, platform)
        provider = configured_provider()
        result = await plan_when_needed(engine, body.text, engine.process(body.text), provider)
        return skydive_payload(
            result, platform=platform, device_name=device_name, provider=provider
        )

    @app.post("/api/skydive/stream", dependencies=[Depends(require_phone)])
    async def skydive_stream(body: SkydiveBody) -> StreamingResponse:
        """The same pipeline as ``/api/skydive``, sent as server-sent events.

        The desk is voice-first, so the phone hears the tier the moment the
        grammar or router reads the phrase instead of waiting for a planner:
        ``heard``, then ``tier`` (with the sentence to say now), ``lines`` and
        ``done``.
        """
        platform, device_name = skydive_target(await skydive_device(body.device_id))
        engine = skydive_engine(body.device_id, platform)
        provider = configured_provider()

        async def events():
            def frame(name: str, data: dict) -> str:
                return f"event: {name}\ndata: {json.dumps(data)}\n\n"

            yield frame("heard", {"text": body.text})
            match = engine.classify(body.text)
            # Plan and validate once without running anything, so the phone can
            # say what it understood the instant the tier is known.
            local = engine.compile_match(match, body.text, execute=False)
            spoken_now = (
                spoken_summary(local, provider=provider)
                if local.lines
                else spoken_for_tier(match.mode, provider=bool(provider))
            )
            yield frame(
                "tier",
                {"mode": match.mode, "template": match.template, "spoken": spoken_now},
            )
            result = await plan_when_needed(
                engine, body.text, engine.compile_match(match, body.text), provider
            )
            payload = skydive_payload(
                result, platform=platform, device_name=device_name, provider=provider
            )
            if payload["lines"]:
                yield frame("lines", {"lines": payload["lines"], "spoken": payload["spoken"]})
            yield frame("done", payload)

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    def _fleet_http_error(result: dict) -> None:
        if result.get("status") == "unavailable":
            return
        if result.get("missing"):
            raise HTTPException(status_code=404, detail=result.get("error") or "Unknown computer")
        if result.get("invalid"):
            raise HTTPException(status_code=400, detail=result.get("error") or "Invalid command")

    @app.get("/api/fleet", dependencies=[Depends(require_phone)])
    async def fleet_list() -> dict:
        snapshot = ssh_fleet.fleet_snapshot()
        snapshot["desktop_relay"] = bool(live)
        snapshot["serverless"] = ssh_fleet.serverless()
        return snapshot

    @app.post("/api/fleet/test", dependencies=[Depends(require_phone)])
    async def fleet_test(body: FleetNameBody) -> dict:
        result = await asyncio.to_thread(ssh_fleet.hub_test_host, body.name)
        _fleet_http_error(result)
        return result

    @app.post("/api/fleet/run", dependencies=[Depends(require_phone)])
    async def fleet_run(body: FleetRunBody) -> dict:
        result = await asyncio.to_thread(
            ssh_fleet.hub_run_command,
            body.name,
            body.command,
            timeout=body.timeout,
        )
        _fleet_http_error(result)
        return result

    @app.post("/api/pairings", dependencies=[Depends(require_phone)])
    async def create_pairing(body: PairingBody) -> dict:
        if body.target not in catalog.TARGET_LABELS:
            raise HTTPException(status_code=400, detail="Unknown computer type")
        code = new_pairing_code()
        await store.create_pairing(hash_token(code), body.name, body.target)
        return {"ok": True, "code": code, "expires_in": 900, "target": body.target}

    @app.delete("/api/devices/{device_id}", dependencies=[Depends(require_phone)])
    async def remove_device(device_id: str) -> dict:
        if await store.get_device(device_id) is None:
            raise HTTPException(status_code=404, detail="That computer is not paired")
        await store.remove_device(device_id)
        if live:
            await live.remove(device_id)
        return {"ok": True}

    # --- computer (agent) API -------------------------------------------
    @app.post("/api/agent/register")
    async def register(body: RegisterBody, request: Request) -> JSONResponse:
        throttle(request)

        def matching_platform(target):
            expected = catalog.DESKTOP_PLATFORMS.get(target)
            platform = {"win32": "windows"}.get(expected, expected)
            if target == "linux-mint":
                return body.platform == platform
            return expected is None or body.platform in {"unknown", platform}

        pairing = await store.consume_pairing(
            hash_token(body.code.strip().upper()), allow_target=matching_platform
        )
        if pairing is None:
            raise HTTPException(
                status_code=401,
                detail="Pairing code is invalid, expired, or for a different operating system",
            )
        token = new_token()
        device = await store.add_device(pairing["name"], pairing["target"], hash_token(token))
        # A desk seeded by an older build still carries its demo row: the first
        # real computer retires it.
        for existing in await store.list_devices():
            if existing["demo"]:
                await store.remove_device(existing["id"])
        return JSONResponse(
            {
                "device_id": device["id"],
                "token": token,
                "target": device["target"],
                "name": device["name"],
            }
        )

    @app.get("/api/agent/profile")
    async def agent_profile(device: dict = Depends(agent_device)) -> dict:
        if device["target"] not in catalog.DESKTOP_PLATFORMS:
            raise HTTPException(status_code=403, detail="Preset info is only for paired desktops")
        return {"fields": await store.get_profile()}

    @app.post("/api/agent/poll")
    async def poll(request: Request, device: dict = Depends(agent_device)) -> dict:
        await store.touch_device(device["id"])
        pending = await store.pending_commands(device["id"])
        for command in pending:
            await store.mark_delivered(command["id"])
        return {
            "commands": [
                {
                    "id": command["id"],
                    "action": command["action"],
                    "draft_id": command["draft_id"],
                }
                for command in pending
            ]
        }

    @app.post("/api/agent/report")
    async def report(body: ReportBody, device: dict = Depends(agent_device)) -> dict:
        command = await store.get_command(body.command_id)
        if command is None or command["device_id"] != device["id"]:
            raise HTTPException(status_code=404, detail="Unknown command")
        if body.status not in ("done", "failed"):
            raise HTTPException(status_code=400, detail="Unsupported result")
        await store.finish_command(command["id"], body.status, body.detail)
        return {"ok": True}

    return app


def _age_seconds(stamp: str | None) -> float | None:
    if not stamp:
        return None
    try:
        seen = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=UTC)
    return (datetime.now(UTC) - seen).total_seconds()


app = create_app()


def main() -> int:
    import uvicorn

    uvicorn.run(
        "wtp_operator.remote.hub:app",
        host=os.environ.get("WTP_REMOTE_HOST", "0.0.0.0"),
        port=int(os.environ.get("WTP_REMOTE_PORT", "3000")),
        proxy_headers=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
