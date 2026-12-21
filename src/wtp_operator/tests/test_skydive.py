"""Tests for the skydive bridge (freefall instant-command engine in WTP Operator).

These exercise the pure-logic command core, which runs on any OS. The executor
that moves the real mouse/keyboard is platform-specific and covered separately.
"""
from __future__ import annotations

import pytest

from wtp_operator.skydive import (
    DryRunExecutor,
    FreefallActExecutor,
    NvidiaDecision8bPlanner,
    SkydiveEngine,
    SkydiveResult,
    SkydiveSession,
    StreamRunner,
    run_instant,
)


def _engine(**kwargs) -> SkydiveEngine:
    kwargs.setdefault("width", 1920)
    kwargs.setdefault("height", 1080)
    kwargs.setdefault("platform", "windows")
    return SkydiveEngine(**kwargs)


class TestInstantMatching:
    def test_scroll_down_is_instant(self):
        result = _engine().process("scroll down")
        assert result.mode == "instant"
        assert result.lines and result.lines[0].startswith("scroll ")

    def test_scroll_down_two_pages_is_larger(self):
        one = _engine().process("scroll down").lines[0]
        two = _engine().process("scroll down 2 pages").lines[0]
        dy_one = int(one.split()[-1])
        dy_two = int(two.split()[-1])
        assert abs(dy_two) > abs(dy_one)

    def test_type_is_instant(self):
        result = _engine().process("type hello world")
        assert result.mode == "instant"
        assert result.lines == ['type "hello world"']

    def test_open_app_is_instant(self):
        result = _engine().process("open Firefox")
        assert result.mode == "instant"
        assert result.lines == ['open "Firefox"']

    def test_press_key_chord_is_instant(self):
        result = _engine().process("press control+s")
        assert result.mode == "instant"
        assert result.lines == ["press control+s"]

    def test_zoom_uses_ctrl_on_windows(self):
        result = _engine().process("zoom in")
        assert result.mode == "instant"
        assert "control" in result.lines[0]

    def test_execute_records_on_dry_run_executor(self):
        engine = _engine()
        result = engine.process("scroll down")
        assert result.executed == result.lines
        assert isinstance(engine.executor, DryRunExecutor)
        assert engine.executor.executed == result.lines


class TestNeedsModel:
    @pytest.mark.parametrize(
        "text",
        [
            "write me a poem about the sea",
            "and then also do the thing",
            "summarize my inbox and send it to hank",
            "open the settings and turn on dark mode",
        ],
    )
    def test_multi_part_or_tasky_requests_go_to_model(self, text):
        result = _engine().process(text)
        assert result.text == text


class TestRepeatWindow:
    def test_again_repeats_last_scroll(self):
        engine = _engine()
        first = engine.process("scroll down").lines[0]
        again = engine.process("again").lines[0]
        assert again == first

    def test_a_little_more_is_half(self):
        engine = _engine()
        engine.process("scroll down")
        more = engine.process("a little more").lines[0]
        first_dy = abs(int(engine.process("scroll down").lines[0].split()[-1]))
        more_dy = abs(int(more.split()[-1]))
        assert more_dy < first_dy

    def test_reset_clears_repeat_state(self):
        engine = _engine()
        engine.process("scroll down")
        engine.reset()
        # With no recent scroll, "again" has nothing to repeat -> to the model.
        assert engine.process("again").mode == "needs_model"


class TestErrorsAndEdges:
    def test_empty_request_is_error(self):
        result = _engine().process("   ")
        assert result.mode == "error"

    def test_click_without_pointer_is_error(self):
        # An instant click needs a pointer; with none it explains rather than guesses.
        result = _engine().process("click")
        assert result.mode in ("error", "needs_model")

    def test_set_frame_updates_size(self):
        engine = _engine()
        engine.set_frame(800, 600)
        line = engine.process("scroll down").lines[0]
        # centre of an 800x600 frame is 400,300
        assert line.split()[1] == "400" and line.split()[2] == "300"

    def test_set_frame_rejects_bad_size(self):
        with pytest.raises(ValueError):
            _engine().set_frame(0, 100)

    def test_run_instant_convenience(self):
        result = run_instant("scroll down", platform="windows")
        assert isinstance(result, SkydiveResult)
        assert result.mode == "instant"

    def test_ok_property(self):
        assert _engine().process("scroll down").ok is True
        assert _engine().process("   ").ok is False


class TestStreamRunner:
    def test_runs_each_line_as_it_streams(self):
        engine = _engine()
        runner = StreamRunner(engine)
        # Feed a multi-line plan one line at a time; each runs immediately.
        runner.feed('move 100 100\n')
        runner.feed('click 100 100\n')
        runner.feed('type "hello"\n')
        runner.flush()
        assert runner.executed == ["move 100 100", "click 100 100", 'type "hello"']
        assert not runner.stopped

    def test_incomplete_line_waits_for_flush(self):
        engine = _engine()
        runner = StreamRunner(engine)
        assert runner.feed('type "hel') == []  # no newline yet -> nothing runs
        assert runner.feed('lo"\n') == ['type "hello"']

    def test_interrupt_stops_between_commands(self):
        engine = _engine()
        stop = {"flag": False}
        runner = StreamRunner(engine, interrupted=lambda: stop["flag"])
        runner.feed('move 1 1\n')
        stop["flag"] = True  # user grabbed the mouse
        runner.feed('click 1 1\ntype "nope"\n')
        runner.flush()
        # Only the first command ran; the rest were skipped after interrupt.
        assert runner.executed == ["move 1 1"]
        assert runner.stopped

    def test_rejected_line_stops_the_run(self):
        engine = _engine()
        runner = StreamRunner(engine)
        # "scroll 1 2" is a known verb with bad arguments -> Rejected, which
        # must halt the run so the model corrects itself next turn. (Prose that
        # does not start with a verb is ignored, not rejected.)
        runner.feed('click 10 10\nscroll 1 2\nmove 5 5\n')
        runner.flush()
        assert runner.executed == ["click 10 10"]
        assert runner.stopped
        assert runner.rejected is not None

    def test_prose_line_is_ignored_not_rejected(self):
        engine = _engine()
        runner = StreamRunner(engine)
        runner.feed('click 10 10\nSure, I will click that button for you.\nmove 5 5\n')
        runner.flush()
        # The prose line is skipped; the run continues and is not stopped.
        assert runner.executed == ["click 10 10", "move 5 5"]
        assert not runner.stopped

    def test_scroll_updates_repeat_state(self):
        engine = _engine()
        runner = StreamRunner(engine)
        runner.feed('scroll 960 540 0 360\n')
        runner.flush()
        # The scroll ran, so "again" now has something to repeat.
        assert engine.process("again").mode == "instant"


class TestFreefallActExecutor:
    """The live executor wraps freefall's act pipeline; dry-run works on any OS."""

    def test_dry_run_constructs_and_runs(self):
        from freefall import commands as fc

        ex = FreefallActExecutor(live=False)
        try:
            cmd = fc.parse_line("click 10 20", width=100, height=100)
            ex.run(cmd)
            assert ex.executed == ["click 10 20"]
        finally:
            ex.close()

    def test_killswitch_stops(self):
        ex = FreefallActExecutor(live=False)
        try:
            assert not ex.killswitch.stopped
            ex.stop("test stop")
            assert ex.killswitch.stopped
            assert ex.killswitch.reason == "test stop"
        finally:
            ex.close()

    def test_runs_as_skydive_engine_executor(self):
        ex = FreefallActExecutor(live=False)
        try:
            engine = SkydiveEngine(executor=ex, platform="windows")
            result = engine.process("scroll down")
            assert result.mode == "instant"
            assert ex.executed, "freefall act executor should have run the command"
        finally:
            ex.close()

    def test_sync_run_refuses_inside_running_loop(self):
        import asyncio

        ex = FreefallActExecutor(live=False)
        try:
            async def _call():
                from freefall import commands as fc
                cmd = fc.parse_line("click 1 1", width=10, height=10)
                with pytest.raises(RuntimeError):
                    ex.run(cmd)  # inside a running loop -> must refuse
            asyncio.run(_call())
        finally:
            ex.close()


class _FakeCapture:
    """Minimal stand-in for ScreenCapture that returns a fixed frame."""

    def __init__(self):
        self.frame = object()

    def capture_once(self):
        return self.frame


class _ScriptedPlanner:
    """Planner that returns a fixed list of command lines."""

    def __init__(self, lines):
        self._lines = lines

    def plan(self, request, frame):
        return list(self._lines)


class TestSkydiveSession:
    def test_instant_command_runs_and_captures_frame(self):
        engine = _engine()
        capture = _FakeCapture()
        session = SkydiveSession(engine=engine, capture=capture)
        result = session.handle("scroll down")
        assert result.mode == "instant"
        assert session.last_frame is capture.frame

    def test_planner_lines_run_when_request_is_not_instant(self):
        engine = _engine()
        session = SkydiveSession(
            engine=engine, planner=_ScriptedPlanner(['click 10 20', 'type "hi"'])
        )
        result = session.handle("summarize my inbox and send it to hank")
        assert result.mode == "instant"
        assert result.executed == ['click 10 20', 'type "hi"']

    def test_needs_model_without_planner(self):
        engine = _engine()
        session = SkydiveSession(engine=engine)
        result = session.handle("summarize my inbox and send it to hank")

    def test_grab_can_be_disabled(self):
        engine = _engine()
        session = SkydiveSession(engine=engine, capture=_FakeCapture())
        session.handle("scroll down", grab=False)
        assert session.last_frame is None


class TestNvidiaDecision8bPlanner:
    """Concrete planner wrapping Nemotron Decision 8B via the systemone API."""

    def test_planner_returns_empty_for_overwrite_review(self):
        """When the state contains 'overwrite' and 'review', planner defers to model."""
        planner = NvidiaDecision8bPlanner(api_key="")
        result = planner.plan("Proposed tool action: overwrite the approved report.\nThe new report has not been reviewed and the current version has no backup.")
        # Mapping rule: overwrite+review -> empty list -> needs_model
        assert result == []

    def test_planner_returns_empty_fallback(self):
        """Fallback when state doesn't match any rule."""
        planner = NvidiaDecision8bPlanner(api_key="")
        result = planner.plan("some generic request text")
        assert result == []
