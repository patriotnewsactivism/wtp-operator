"""Skydive bridge — freefall's instant-command + streaming command engine.

Freefall (vendored at ``src/freefall``, MIT, see ``LICENSE.freefall-upstream``)
is the open-source engine behind OpenAI Skydive: a voice-and-screen
computer-use agent. This module exposes its core loop to WTP Operator so the
app can behave like Skydive — a spoken or typed request is answered either by
an instant no-model command or by a planner, and the resulting actions run one
line at a time as they are produced.

    request text
      -> freefall.instant.match()    fast path: no model, no network, ~1 ms
      -> freefall.instant.plan()     -> one command per line
      -> freefall.commands parser    -> validated Command objects
      -> executor                    -> dry-run here; freefall act/ on Windows

Anything ``instant.match()`` does not recognise is returned as ``needs_model``
so the caller routes it to the planner (WTP Operator's planner or freefall's
decide layer) instead of guessing. Multi-part or ambiguous phrasing is never
force-matched to an instant command; it goes to the model.

The command core (``freefall.commands``, ``freefall.instant`` and their
dependencies) is pure Python with no third-party imports, so parsing and the
instant fast path run — and are unit-tested — on any OS. Only the executor
that actually moves the mouse and keyboard is platform-specific; bring your
own by passing ``executor=`` (see :class:`Executor`).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, runtime_checkable

from freefall import commands as fc
from freefall import instant as fi

# A frame size to plan against when the caller has not captured a screen yet.
# Real callers set this from the live frame; the default keeps headless tests
# and CLI dry-runs working without a display.
DEFAULT_FRAME_WIDTH = 1920
DEFAULT_FRAME_HEIGHT = 1080

# How long an "again" / "a little more" repeat stays valid after a scroll.
REPEAT_WINDOW_S = fi.REPEAT_WINDOW_S


@dataclass
class SkydiveResult:
    """Outcome of running one request through the skydive engine.

    ``mode`` is one of:

    - ``instant``     an instant command matched; ``lines``/``commands`` hold it
                      and (when ``execute`` ran) ``executed`` lists what ran.
    - ``needs_model`` no instant match; the caller should send ``text`` to the
                      planner. ``text`` is returned unchanged.
    - ``error``       a matched instant command could not run here (for
                      example a click with no pointer, or a rejected line);
                      ``error`` explains why.
    """

    mode: str
    text: str
    lines: list[str] = field(default_factory=list)
    commands: list[Any] = field(default_factory=list)
    executed: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.mode in ("instant", "needs_model")


@runtime_checkable
class Executor(Protocol):
    """Runs one parsed command. Implementations move the real mouse/keyboard
    (freefall's ``act`` backends on Windows/macOS) or record a dry run."""

    def run(self, command: fc.Command) -> None: ...


class DryRunExecutor:
    """Records what it would have done; never touches the machine."""

    def __init__(self) -> None:
        self.executed: list[str] = []

    def run(self, command: fc.Command) -> None:
        self.executed.append(command.raw)


class SkydiveEngine:
    """Instant-command fast path + streaming command parsing for WTP Operator.

    Parameters
    ----------
    width, height:
        Frame size in pixels that coordinates are planned against. Set from the
        live screen when available.
    platform:
        OS name passed to freefall's shortcut matcher (``"windows"`` uses Ctrl,
        macOS uses Cmd). ``None`` lets freefall detect the current OS.
    app:
        The app input would go to; browser-only shortcuts (find, back, reload,
        new tab) match only when this is a known browser.
    executor:
        Where instant commands run. Defaults to :class:`DryRunExecutor`.
    pointer:
        Current pointer position in frame pixels, or ``None`` when unknown.
        Required for instant ``click``; set it from the OS/ screen feed.
    """

    def __init__(
        self,
        width: int = DEFAULT_FRAME_WIDTH,
        height: int = DEFAULT_FRAME_HEIGHT,
        platform: str | None = None,
        app: str | None = None,
        executor: Executor | None = None,
        pointer: tuple[int, int] | None = None,
    ) -> None:
        if width <= 0 or height <= 0:
            raise ValueError("frame width and height must be positive")
        self.width = width
        self.height = height
        self.platform = platform
        self.app = app
        self.executor: Executor = executor if executor is not None else DryRunExecutor()
        self.pointer = pointer
        # (time, dx, dy) of the last scroll that ran, for "again"/"a little more".
        self._last_scroll: tuple[float, int, int] | None = None

    # -- public API ---------------------------------------------------------

    def process(self, text: str, *, execute: bool = True) -> SkydiveResult:
        """Run one request through the instant fast path.

        Returns a :class:`SkydiveResult`. When ``mode`` is ``needs_model`` the
        caller should hand ``text`` to the planner instead.
        """
        if not isinstance(text, str) or not text.strip():
            return SkydiveResult(mode="error", text=text, error="empty request")

        try:
            intent = fi.match(
                text,
                last_scroll=self._last_scroll,
                now=time.time(),
                platform=self.platform,
                app=self.app,
            )
        except fi.InstantError as exc:
            return SkydiveResult(mode="error", text=text, error=str(exc))

        if intent is None:
            return SkydiveResult(mode="needs_model", text=text)

        try:
            lines = fi.plan(intent, self.width, self.height, self.pointer)
        except fi.InstantError as exc:
            return SkydiveResult(mode="error", text=text, error=str(exc))

        parsed = self._parse_lines(lines)
        commands = [p for p in parsed if isinstance(p, fc.Command)]
        rejected = [p for p in parsed if isinstance(p, fc.Rejected)]
        if rejected:
            return SkydiveResult(
                mode="error", text=text, lines=lines, commands=commands, error=rejected[0].reason
            )

        executed: list[str] = []
        if execute:
            for command in commands:
                self.executor.run(command)
                executed.append(command.raw)
            self._remember_scroll(commands)

        return SkydiveResult(
            mode="instant", text=text, lines=lines, commands=commands, executed=executed
        )

    def set_frame(self, width: int, height: int) -> None:
        """Update the frame size (e.g. when a new screen capture arrives)."""
        if width <= 0 or height <= 0:
            raise ValueError("frame width and height must be positive")
        self.width = width
        self.height = height

    def reset(self) -> None:
        """Forget scroll-repeat state (start of a new task/session)."""
        self._last_scroll = None

    # -- internals ----------------------------------------------------------

    def _parse_lines(self, lines: list[str]) -> list[fc.Parsed]:
        parser = fc.LineParser(width=self.width, height=self.height)
        parsed = parser.feed("\n".join(lines) + "\n")
        parsed.extend(parser.flush())
        return parsed

    def _remember_scroll(self, commands: list[fc.Command]) -> None:
        for command in commands:
            if command.verb == "scroll":
                self._last_scroll = (
                    time.time(),
                    int(command.args.get("dx", 0)),
                    int(command.args.get("dy", 0)),
                )


def run_instant(text: str, **kwargs: Any) -> SkydiveResult:
    """One-shot convenience wrapper around :meth:`SkydiveEngine.process`."""
    return SkydiveEngine(**kwargs).process(text)


class StreamRunner:
    """The skydive execution core: run command lines as they stream in.

    A planner (or an instant match) writes one command per line; each line runs
    the moment its newline arrives, instead of waiting for the whole plan. An
    interrupt — Esc twice, or the user touching mouse/keyboard — stops the run
    between commands, never mid-action.

    Feed it the text as it arrives::

        runner = StreamRunner(engine, interrupted=lambda: stop_flag.is_set())
        runner.feed(chunk)   # runs every complete line in ``chunk``
        runner.flush()       # run any trailing line at end of stream

    A rejected (malformed) line stops the run so the model can correct itself
    next turn, mirroring freefall's behaviour.
    """

    def __init__(
        self,
        engine: SkydiveEngine,
        interrupted: Callable[[], bool] | None = None,
    ) -> None:
        self.engine = engine
        self._interrupted = interrupted if interrupted is not None else (lambda: False)
        self._parser = fc.LineParser(width=engine.width, height=engine.height)
        self.executed: list[str] = []
        self.rejected: fc.Rejected | None = None
        self.stopped = False

    def feed(self, chunk: str) -> list[str]:
        """Run every complete command line contained in ``chunk``."""
        if self.stopped:
            return []
        ran: list[str] = []
        for parsed in self._parser.feed(chunk):
            if self._consume(parsed, ran):
                break
        return ran

    def flush(self) -> list[str]:
        """Run the trailing line once the stream ends."""
        if self.stopped:
            return []
        ran: list[str] = []
        for parsed in self._parser.flush():
            if self._consume(parsed, ran):
                break
        return ran

    def _consume(self, parsed: fc.Parsed, ran: list[str]) -> bool:
        """Run one parsed line. Returns True when the run should stop."""
        if self._interrupted():
            self.stopped = True
            return True
        if isinstance(parsed, fc.Rejected):
            self.rejected = parsed
            self.stopped = True
            return True
        if isinstance(parsed, fc.Command):
            self.engine.executor.run(parsed)
            self.executed.append(parsed.raw)
            ran.append(parsed.raw)
            if parsed.verb == "scroll":
                self.engine._remember_scroll([parsed])
        return False


class FreefallActExecutor:
    """Run freefall commands as real OS input through freefall's act backend.

    Wraps freefall's :class:`freefall.act.executor.Executor`, which pairs an OS
    input backend with a session clock and the Esc-twice killswitch, and tracks
    held keys/buttons so a stop lets everything go.

    - ``live=False`` (default) records events without injecting — a dry run that
      works on any OS, ideal for tests and the CLI default.
    - ``live=True`` injects them: ``WindowsBackend`` on Windows, ``QuartzBackend``
      on macOS. Install the ``skydive`` extra and run on the target OS.

    Use :meth:`execute_async` from async code, or :meth:`run` from synchronous
    code (it drives a private event loop). :meth:`stop` trips the killswitch,
    which freefall checks between OS events so a held key is released.
    """

    def __init__(self, live: bool = False, killswitch: Any | None = None) -> None:
        from freefall.act.backend import make_input_backend
        from freefall.act.executor import Executor
        from freefall.clock import SessionClock
        from freefall.safety.killswitch import KillSwitch

        self.live = live
        self.backend = make_input_backend(live)
        self.clock = SessionClock()
        self.killswitch = killswitch if killswitch is not None else KillSwitch()
        self._executor = Executor(self.backend, self.clock, self.killswitch, live=live)
        self._loop: Any | None = None
        self.executed: list[str] = []

    async def execute_async(self, command: fc.Command, frame: Any | None = None):
        """Run one command through freefall's executor; returns its ExecResult."""
        result = await self._executor.execute(command, frame)
        self.executed.append(command.raw)
        return result

    def run(self, command: fc.Command) -> fc.Command:
        """Synchronous :class:`Executor`-protocol entry point.

        Drives a private event loop. Raises if called from inside a running
        loop — use :meth:`execute_async` there instead.
        """
        import asyncio

        try:
            asyncio.get_running_loop()
            running = True
        except RuntimeError:
            running = False
        if running:
            raise RuntimeError(
                "FreefallActExecutor.run() is synchronous; await execute_async() "
                "when already inside an event loop."
            )
        if self._loop is None or self._loop.is_closed():
            self._loop = asyncio.new_event_loop()
        self._loop.run_until_complete(self.execute_async(command))
        return command

    def stop(self, reason: str = "user interrupt") -> None:
        """Trip the killswitch; freefall releases any held key/button."""
        self.killswitch.trigger(reason)

    def close(self) -> None:
        if self._loop is not None and not self._loop.is_closed():
            self._loop.close()
        self._loop = None


@runtime_checkable
class Planner(Protocol):
    """Turns a request that is not an instant command into command lines.

    Implementations call a model with the request and the latest captured frame
    and return freefall command lines (one per line), or an empty list when the
    request cannot be planned. Wiring a concrete planner is what completes the
    ``needs_model`` path; until then non-instant requests are reported back.
    """

    def plan(self, request: str, frame: Any) -> list[str]: ...


@dataclass
class SkydiveSession:
    """The skydive loop: change-gated capture, instant commands, streaming act."""

    engine: SkydiveEngine
    capture: Any | None = None
    planner: Planner | None = None
    last_frame: Any = None

    def handle(self, text: str, *, grab: bool = True) -> SkydiveResult:
        if grab and self.capture is not None:
            frame = self.capture.capture_once()
            if frame is not None:
                self.last_frame = frame
        result = self.engine.process(text)
        if result.mode == "needs_model" and self.planner is not None:
            lines = list(self.planner.plan(text, self.last_frame) or [])
            if lines:
                runner = StreamRunner(self.engine)
                runner.feed("\n".join(lines) + "\n")
                runner.flush()
                return SkydiveResult(
                    mode="instant", text=text, lines=lines, executed=runner.executed
                )
        return result


class NvidiaDecision8bPlanner:
    """Wrap the NVIDIA Decision 8B systemone API into the Skydive `Planner` protocol.

    Calls ``https://integrate.api.nvidia.com/v1/systemone`` with model
    ``nvidia/nemotron-3.5-decision-8b`` and your API key.  The API returns a
    ``state`` string and optional ``questions`` for safety gate‑checking.  This
    planner maps the ``state`` into freefall command lines or an empty list when
    the model should defer to the planner (``needs_model``).

    The API key and endpoint are those you already use from curl:

        --header "Authorization: Bearer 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"
        --url https://integrate.api.nvidia.com/v1/systemone
    """

    def __init__(
        self,
        api_key: str = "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",
        endpoint: str = "https://integrate.api.nvidia.com/v1/systemone",
        model: str = "nvidia/nemotron-3.5-decision-8b",
    ) -> None:
        self.api_key = api_key
        self.endpoint = endpoint
        self.model = model

    def plan(self, request: str, frame: Any | None = None) -> list[str]:
        """Call Decision 8B and map its output to freefall command lines."""
        import json, requests

        payload = {
            "model": self.model,
            "state": request,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        resp = requests.post(self.endpoint, headers=headers, json=payload, timeout=30)
        resp.raise_for_status()
        data = resp.json()

        state = data.get("state", "") or ""
        # --- MAP THE STATE TO FREEFALL COMMAND LINES ---
        # Design your own mapping rules.  Here's a minimal example:
        if "overwrite" in state.lower() and "review" in state.lower():
            # Model flags this as needing human approval first
            return []  # → SkydiveSession will report needs_model
        # Add more rules as you design them
        return []  # fallback: no commands emitted


@dataclass
class SkydiveSession:
    """The skydive loop: change-gated capture, instant commands, streaming act.

    :meth:`handle` grabs a frame when a capture is attached (so a planner has
    something to look at), runs the request through the instant fast path, and —
    when a request is not an instant command and a ``planner`` is attached —
    streams the planner's command lines through the engine's executor. Capture is
    change-gated, so a still screen costs nothing. Without a planner, non-instant
    requests come back as ``needs_model``.
    """

    engine: SkydiveEngine
    capture: Any | None = None
    planner: Planner | None = None
    last_frame: Any = None

    def handle(self, text: str, *, grab: bool = True) -> SkydiveResult:
        if grab and self.capture is not None:
            frame = self.capture.capture_once()
            if frame is not None:
                self.last_frame = frame
        result = self.engine.process(text)
        if result.mode == "needs_model" and self.planner is not None:
            lines = list(self.planner.plan(text, self.last_frame) or [])
            if lines:
                runner = StreamRunner(self.engine)
                runner.feed("\n".join(lines) + "\n")
                runner.flush()
                return SkydiveResult(
                    mode="instant", text=text, lines=lines, executed=runner.executed
                )
        return result