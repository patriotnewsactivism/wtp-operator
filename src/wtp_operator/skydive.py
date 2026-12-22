"""Skydive bridge — freefall's instant-command + streaming command engine.

Freefall (vendored at ``src/freefall``, MIT, see ``LICENSE.freefall-upstream``)
is the open-source engine behind OpenAI Skydive: a voice-and-screen
computer-use agent. This module exposes its core loop to WTP Operator so the
app can behave like Skydive — a spoken or typed request is answered either by
an instant no-model command or by a planner, and the resulting actions run one
line at a time as they are produced.

    request text
      -> freefall.instant.match()    fast path: no model, no network, ~1 ms
      -> wtp_operator.router         template + slot: one gesture, no model
      -> freefall.instant.plan()     -> one command per line
      -> freefall.commands parser    -> validated Command objects
      -> executor                    -> dry-run here; freefall act/ on Windows

Anything the grammar does not recognise gets one more model-free try at the
router tier (:mod:`wtp_operator.router`), which reads a phrase that carries a
slot — a search query, a site, an address, a page edge, a shortcut — as a
template and compiles it to the same command lines. What neither tier
recognises is returned as ``needs_model`` so the caller routes it to the
planner (WTP Operator's planner or freefall's decide layer) instead of
guessing. Multi-part or ambiguous phrasing is never force-matched; it goes to
the model.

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

from wtp_operator.router import Router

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
    - ``routed``      no grammar match, but a router template read the phrase
                      as one gesture; ``template`` names it and ``lines`` hold
                      the compiled commands.
    - ``planned``     neither the grammar nor the router matched, so a planner
                      wrote the command lines; ``lines``/``executed`` hold them.
    - ``needs_model`` no grammar or router match; the caller should send
                      ``text`` to the planner. ``text`` is returned unchanged.
    - ``error``       a matched instant command could not run here (for
                      example a click with no pointer, or a rejected line);
                      ``error`` explains why.
    """

    mode: str
    text: str
    lines: list[str] = field(default_factory=list)
    commands: list[Any] = field(default_factory=list)
    executed: list[str] = field(default_factory=list)
    template: str = ""  # routed: which router template read the phrase
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.mode in ("instant", "routed", "planned", "needs_model")


@dataclass(frozen=True)
class Match:
    """What the two model-free tiers read a phrase as, before planning.

    ``mode`` is ``instant`` (the grammar matched), ``routed`` (a router
    template matched), ``needs_model`` (neither did) or ``error``. ``intent``
    is set for the two matched modes and ``template`` names the router template
    that read a routed phrase.
    """

    mode: str
    intent: fi.Intent | None = None
    template: str = ""
    error: str = ""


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
        self.router = Router()
        # (time, dx, dy) of the last scroll that ran, for "again"/"a little more".
        self._last_scroll: tuple[float, int, int] | None = None

    # -- public API ---------------------------------------------------------

    def process(self, text: str, *, execute: bool = True) -> SkydiveResult:
        """Run one request through the grammar, then the router.

        Returns a :class:`SkydiveResult`. When ``mode`` is ``needs_model``
        neither tier read the phrase, and the caller should hand ``text`` to
        the planner instead.
        """
        return self.compile_match(self.classify(text), text, execute=execute)

    def classify(self, text: str) -> Match:
        """Read ``text`` with the grammar, then the router — no planning, no execution.

        A caller can announce the tier before the command lines exist, which is
        what the desk does to speak up while a planner is still working.
        """
        if not isinstance(text, str) or not text.strip():
            return Match(mode="error", error="empty request")

        try:
            intent = fi.match(
                text,
                last_scroll=self._last_scroll,
                now=time.time(),
                platform=self.platform,
                app=self.app,
            )
        except fi.InstantError as exc:
            return Match(mode="error", error=str(exc))
        if intent is not None:
            return Match(mode="instant", intent=intent)

        routed = self.router.route(text, platform=self.platform, app=self.app)
        if routed is None:
            return Match(mode="needs_model")
        return Match(mode="routed", intent=routed.intent, template=routed.template)

    def compile_match(self, match: Match, text: str, *, execute: bool = True) -> SkydiveResult:
        """Plan, validate and (when ``execute``) run the commands ``match`` read."""
        if match.mode in ("error", "needs_model"):
            return SkydiveResult(mode=match.mode, text=text, error=match.error)
        intent = match.intent
        if intent is None:  # instant and routed always carry one
            return SkydiveResult(mode="error", text=text, error="nothing to plan")

        try:
            lines = fi.plan(intent, self.width, self.height, self.pointer)
        except fi.InstantError as exc:
            return SkydiveResult(
                mode="error", text=text, template=match.template, error=str(exc)
            )

        parsed = self._parse_lines(lines)
        commands = [p for p in parsed if isinstance(p, fc.Command)]
        rejected = [p for p in parsed if isinstance(p, fc.Rejected)]
        if rejected:
            return SkydiveResult(
                mode="error",
                text=text,
                lines=lines,
                commands=commands,
                template=match.template,
                error=rejected[0].reason,
            )

        executed: list[str] = []
        if execute:
            for command in commands:
                self.executor.run(command)
                executed.append(command.raw)
            self._remember_scroll(commands)

        return SkydiveResult(
            mode="routed" if match.template else "instant",
            text=text,
            lines=lines,
            commands=commands,
            executed=executed,
            template=match.template,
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
    request cannot be planned. :class:`wtp_operator.skydive_planner.ModelPlanner`
    is the concrete one: it drives any freefall provider (``fake:demo`` works
    offline) with freefall's own planner prompt.
    """

    def plan(self, request: str, frame: Any) -> list[str]: ...


def run_plan(engine: SkydiveEngine, text: str, lines: list[str]) -> SkydiveResult:
    """Run planner-written command lines through ``engine``'s executor."""
    runner = StreamRunner(engine)
    runner.feed("\n".join(lines) + "\n")
    runner.flush()
    if runner.rejected is not None:
        return SkydiveResult(
            mode="error",
            text=text,
            lines=lines,
            executed=runner.executed,
            error=runner.rejected.reason,
        )
    return SkydiveResult(mode="planned", text=text, lines=lines, executed=runner.executed)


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
                return run_plan(self.engine, text, lines)
        return result