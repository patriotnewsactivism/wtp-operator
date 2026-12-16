"""Connect the paired desktop agent to the desk's interactive relay."""
from __future__ import annotations

import asyncio
import contextlib
import json
import re
import struct
import sys
import threading
import uuid
from urllib.parse import urlsplit, urlunsplit

import httpx
from websockets.exceptions import WebSocketException
from websockets.legacy.client import connect

from wtp_operator.desktop_actions import run_action
from wtp_operator.remote import actions as catalog
from wtp_operator.remote.audio import SystemAudio
from wtp_operator.remote.intents import NotAnIntent
from wtp_operator.remote.live_protocol import (
    AUDIO_TAG, INPUT, MAX_CONTROL, VERSION, Approval, Button, Display, Key, Move, Note, Reset,
    Scroll, Text,
)
from wtp_operator.remote.operator import DesktopOperator


class PairedDesktopCommands:
    """Exact, fixed desktop requests. No shell and no generic automation."""
    fixed = {
        "check status": "system.status",
        "system status": "system.status",
        "open news drafts": "news.drafts.open",
        "open wordpress drafts": "news.drafts.open",
        "open davinci resolve": "editor.resolve.open",
        "open final cut pro": "editor.final_cut.open",
    }

    def __init__(self, desktop, target: str):
        self.desktop = desktop
        self.target = target

    async def run(self, text, progress, approve):
        key = " ".join(text.casefold().strip().rstrip(".?!").removeprefix("please ").split())
        draft = re.fullmatch(r"open (?:wordpress )?draft ([1-9]\d{0,17})", key)
        action = "news.draft.open" if draft else self.fixed.get(key)
        if action is None:
            raise ValueError("Try check status, open WordPress drafts, or open DaVinci Resolve. Use the desktop for other actions.")
        request = catalog.build_request(self.target, action, int(draft[1]) if draft else None)
        self.desktop.require_ready()
        if catalog.ALL_ACTIONS[action].confirm and not await approve(f"{catalog.ALL_ACTIONS[action].label} on this computer?"):
            return "Not approved. Nothing was opened."
        self.desktop.require_ready()
        result = await asyncio.to_thread(run_action, request)
        if action == "system.status":
            return f"{catalog.TARGET_LABELS[self.target]} desktop is responsive."
        return f"Sent an open request for {result.get('target', 'the app')}; check the desktop to verify it opened."

    async def close(self):
        pass


def desktop_and_commands(target):
    if catalog.DESKTOP_PLATFORMS.get(target) != sys.platform:
        raise RuntimeError("The paired target does not match this computer.")
    if target == "windows":
        from wtp_operator.desktop_control import DesktopCommands
        from wtp_operator.windows_desktop import WindowsDesktop

        desktop = WindowsDesktop()
        return desktop, DesktopCommands(desktop, remote=True)
    if target == "linux-mint":
        from wtp_operator.linux_desktop import LinuxDesktop

        desktop = LinuxDesktop()
    elif target == "mac-mini":
        from wtp_operator.macos_desktop import MacOSDesktop

        desktop = MacOSDesktop()
    else:
        raise RuntimeError("This target has no desktop adapter.")
    return desktop, PairedDesktopCommands(desktop, target)


def fetch_profile(hub: str, token: str) -> dict[str, str]:
    """Read the desk's saved preset info before a session starts."""
    try:
        with httpx.Client(timeout=10) as client:
            response = client.get(
                f"{hub}/api/agent/profile", headers={"Authorization": f"Bearer {token}"}
            )
        if response.status_code == 200:
            fields = response.json().get("fields")
            if isinstance(fields, dict):
                return {key: str(value) for key, value in fields.items()}
    except (httpx.HTTPError, ValueError, TypeError):
        pass
    return {}


class LiveSession:
    def __init__(
        self, desktop, commands, socket, session: str, *,
        audio_enabled: bool = True, profile: dict[str, str] | None = None,
    ):
        self.desktop = desktop
        self.commands = commands
        self.profile = profile or {}
        self.socket = socket
        self.id = session
        self.display = 0
        self.boxes = []
        self.approval: tuple[str, asyncio.Future] | None = None
        self.command: asyncio.Task | None = None
        self.audio = SystemAudio(asyncio.get_running_loop()) if audio_enabled else None
        self.frames = asyncio.create_task(self.capture())
        self.sound = asyncio.create_task(self.stream_audio()) if self.audio else None

    async def emit(self, kind: str, message: str, request_id: str = "") -> None:
        await self.socket.send(json.dumps({
            "session": self.id, "type": kind, "message": message[:2000], "id": request_id,
        }))

    async def capture(self) -> None:
        previous = None
        while True:
            frame = None
            try:
                ready = self.desktop.ready()
                self.boxes = self.desktop.monitors() if ready else []
            except (RuntimeError, OSError):
                ready = False
            if ready:
                self.display = min(self.display, max(0, len(self.boxes) - 1))
                display = self.display
                if self.boxes:
                    try:
                        frame = await asyncio.to_thread(self.desktop.frame, self.boxes[display])
                    except (RuntimeError, OSError):
                        pass
                    if display != self.display:
                        continue
                status = "ready" if frame else "unavailable"
                if status != "ready":
                    self.boxes = []
            else:
                self.boxes = []
                status = "locked"
            current = (status, len(self.boxes), self.display)
            if status != "ready":
                self.stop_command()
                self.release()
            if current != previous:
                self.release()
                await self.socket.send(json.dumps({
                    "session": self.id, "type": "desktop", "status": status,
                    "displays": len(self.boxes), "display": self.display,
                }))
                previous = current
            if frame:
                await self.socket.send(self.id.encode() + frame)
            await asyncio.sleep(0.18)

    async def stream_audio(self) -> None:
        """Send the studio's own sound alongside the screen frames."""
        try:
            await asyncio.to_thread(self.audio.start)
        except (RuntimeError, OSError) as exc:
            await self.emit("progress", f"Studio audio is unavailable: {exc}")
            return
        try:
            while True:
                pcm = await self.audio.read()
                await self.socket.send(
                    self.id.encode() + AUDIO_TAG + struct.pack("<I", self.audio.rate) + pcm
                )
        except (OSError, RuntimeError, WebSocketException):
            pass
        finally:
            await asyncio.to_thread(self.audio.stop)

    def release(self) -> None:
        with contextlib.suppress(RuntimeError):
            self.desktop.release()

    def stop_command(self) -> None:
        if self.command and not self.command.done() and not self.command.cancelling():
            self.command.cancel()

    async def approve(self, question: str) -> bool:
        request_id = uuid.uuid4().hex
        answer = asyncio.get_running_loop().create_future()
        self.approval = request_id, answer
        try:
            await self.emit("approval", question, request_id)
            return await asyncio.wait_for(answer, 60)
        except TimeoutError:
            return False
        finally:
            self.approval = None

    async def run_command(self, text: str) -> None:
        try:
            async def progress(message):
                await self.emit("progress", message)

            operator = DesktopOperator(
                self.desktop, self.profile, approve=self.approve, progress=progress,
                display=self.display,
            )
            try:
                result = await operator.run(text)
            except NotAnIntent:
                result = await self.commands.run(text, progress, self.approve)
        except asyncio.CancelledError:
            await self.emit("result", "Command stopped.")
            raise
        except (RuntimeError, ValueError, OSError) as exc:
            await self.emit("error", str(exc))
        except Exception:
            await self.emit("error", "The desktop adapter could not complete the command.")
        else:
            await self.emit("result", result)

    async def input(self, event) -> None:
        running = bool(self.command and not self.command.done())
        try:
            if isinstance(event, Note):
                from wtp_operator.beta import add_note

                try:
                    saved = add_note(event.project, event.text)
                except (OSError, ValueError) as exc:
                    await self.emit("note_error", str(exc))
                else:
                    await self.emit("note_saved", saved)
            elif isinstance(event, Reset):
                if event.type == "cancel":
                    self.stop_command()
                self.release()
            elif isinstance(event, Approval):
                if self.approval and event.id == self.approval[0] and not self.approval[1].done():
                    self.approval[1].set_result(event.approved)
            elif isinstance(event, Display) and event.display < len(self.boxes):
                self.release()
                self.display = event.display
            elif isinstance(event, Text) and event.type == "command":
                if running:
                    await self.emit("progress", "A command is running. Press Stop to cancel it.")
                    return
                self.desktop.require_ready()
                self.release()
                self.command = asyncio.create_task(self.run_command(event.text))
            elif not running:
                if isinstance(event, Text):
                    self.release()
                    self.desktop.type_text(event.text)
                    await self.emit("result", "Sent keystrokes to the focused field. Use Run command for tasks.")
                elif isinstance(event, Key):
                    self.desktop.key(event)
                elif (
                    isinstance(event, (Move, Button, Scroll))
                    and event.display == self.display
                    and event.display < len(self.boxes)
                    and self.boxes == self.desktop.monitors()
                ):
                    self.desktop.pointer(event, self.boxes[event.display])
        except (RuntimeError, OSError, UnicodeError) as exc:
            await self.emit("error", str(exc))

    async def close(self) -> None:
        self.release()
        self.stop_command()
        self.frames.cancel()
        pending = [self.frames]
        if self.sound:
            self.sound.cancel()
            pending.append(self.sound)
        if self.audio:
            with contextlib.suppress(Exception):
                self.audio.stop()
        if self.command:
            pending.append(self.command)
        await asyncio.gather(*pending, return_exceptions=True)


async def serve(config: dict) -> None:
    url = urlsplit(config["hub"])
    if url.scheme != "https" and url.hostname not in ("localhost", "127.0.0.1", "::1"):
        return
    endpoint = urlunsplit((
        "wss" if url.scheme == "https" else "ws", url.netloc,
        url.path.rstrip("/") + "/api/live/agent", f"v={VERSION}", "",
    ))
    target = config["target"]
    desktop, commands = desktop_and_commands(target)
    try:
        while True:
            active = None
            try:
                async with connect(
                    endpoint, extra_headers={"Authorization": f"Bearer {config['token']}"},
                    open_timeout=8, close_timeout=2, ping_interval=4, ping_timeout=4,
                    max_size=MAX_CONTROL, max_queue=16, compression=None,
                ) as socket:
                    try:
                        async for raw in socket:
                            if not isinstance(raw, str):
                                continue
                            message = json.loads(raw)
                            session = message.pop("session")
                            if message == {"type": "start"} and re.fullmatch(r"[a-f0-9]{32}", session):
                                if active:
                                    await active.close()
                                profile = await asyncio.to_thread(
                                    fetch_profile, config["hub"], config["token"]
                                )
                                active = LiveSession(
                                    desktop, commands, socket, session,
                                    audio_enabled=(target == "windows"), profile=profile,
                                )
                            elif active and active.id == session:
                                if message == {"type": "stop"}:
                                    await active.close()
                                    active = None
                                else:
                                    await active.input(INPUT.validate_python(message))
                    finally:
                        if active:
                            await active.close()
            except (OSError, ValueError, KeyError, TypeError, WebSocketException, TimeoutError):
                await asyncio.sleep(3)
    finally:
        await commands.close()


def start(config: dict) -> None:
    threading.Thread(target=lambda: asyncio.run(serve(config)), name="WTP desktop relay", daemon=True).start()
