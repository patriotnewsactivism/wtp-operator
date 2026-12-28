"""Tests for the router tier: one phrase with a slot, compiled without a model.

The router sits between freefall's instant grammar and the model planner, so
every case here also proves the line it emits survives the same parser the
grammar's commands go through.
"""
from __future__ import annotations

import pytest

from freefall import commands as fc
from wtp_operator import router as rt
from wtp_operator.skydive import DryRunExecutor, SkydiveEngine

GOOGLE = 'open "https://www.google.com/search?q={q}"'
MAPS = 'open "https://www.google.com/maps/search/?api=1&query={q}"'

# phrase, template, the lines it compiles to on macOS, app input goes to
CASES = [
    ("google best pizza in chicago", "web_search", [GOOGLE.format(q="best+pizza+in+chicago")], None),
    ("Google Best Pizza", "web_search", [GOOGLE.format(q="best+pizza")], None),
    ('google "best pizza"', "web_search", [GOOGLE.format(q="best+pizza")], None),
    ("search the web for best pizza", "web_search", [GOOGLE.format(q="best+pizza")], None),
    ("search for cats", "web_search", [GOOGLE.format(q="cats")], None),
    (
        "search youtube for lo-fi beats",
        "site_search",
        ['open "https://www.youtube.com/results?search_query=lo-fi+beats"'],
        None,
    ),
    (
        "find cats on reddit",
        "site_search",
        ['open "https://www.reddit.com/search/?q=cats"'],
        None,
    ),
    ("search for cats on google", "site_search", [GOOGLE.format(q="cats")], None),
    (
        "search wikipedia for alan turing",
        "site_search",
        ['open "https://en.wikipedia.org/w/index.php?search=alan+turing"'],
        None,
    ),
    ("google maps pizza", "maps", [MAPS.format(q="pizza")], None),
    ("directions to the nearest coffee", "maps", [MAPS.format(q="the+nearest+coffee")], None),
    ("map of reykjavik", "maps", [MAPS.format(q="reykjavik")], None),
    (
        "go to news.ycombinator.com",
        "navigate",
        ['open "https://news.ycombinator.com"'],
        None,
    ),
    ("scroll to the top", "page_edge", ["press cmd+up"], None),
    ("go to the bottom of the page", "page_edge", ["press cmd+down"], None),
    ("back to the top", "page_edge", ["press cmd+up"], None),
    ("select all", "select_all", ["press cmd+a"], None),
    ("copy that", "clipboard", ["press cmd+c"], None),
    ("cut it", "clipboard", ["press cmd+x"], None),
    ("paste", "clipboard", ["press cmd+v"], None),
    ("save this", "save", ["press cmd+s"], None),
    ("print", "print", ["press cmd+p"], None),
    ("open a new window", "new_window", ["press cmd+n"], None),
    ("take a screenshot", "screenshot", ["press cmd+shift+3"], None),
    ("close this tab", "close_tab", ["press cmd+w"], "Google Chrome"),
    ("focus the address bar", "address_bar", ["press cmd+l"], "Safari"),
]

# Phrases that must go to the planner: ambiguous, multi-part, or unusable.
REFUSED = [
    "summarize my inbox",
    "google my boss and tell him I quit",
    "email anna and tell her I'm late",
    "open the settings and turn on dark mode",
    "go to the settings",
    "search for " + "word " * 40,
    "what is the capital of france",
    "",
    "   ",
    "scroll down",
]


class TestTemplates:
    @pytest.mark.parametrize("text, template, lines, app", CASES)
    def test_phrase_compiles_to_accepted_lines(self, text, template, lines, app):
        route = rt.route(text, platform="macos", app=app)
        assert route is not None, text
        assert route.template == template
        compiled = rt.fi.plan(route.intent, 1920, 1080)
        assert compiled == lines
        # The same parser the grammar's commands go through accepts it.
        parser = fc.LineParser(width=1920, height=1080)
        parsed = parser.feed("\n".join(compiled) + "\n")
        assert not [p for p in parsed if isinstance(p, fc.Rejected)]

    @pytest.mark.parametrize("text, template, lines, app", CASES)
    def test_template_output_never_exceeds_an_open_line(self, text, template, lines, app):
        for line in lines:
            assert len(line) <= fc.MAX_OPEN_CHARS + len('open ""')

    def test_windows_and_linux_use_control(self):
        assert rt.route("select all", platform="windows").intent.keys == ("control", "a")
        assert rt.route("scroll to the top", platform="linux").intent.keys == ("control", "home")
        assert rt.route("scroll to the bottom", platform="linux").intent.keys == ("control", "end")
        assert rt.route("save", platform="windows").intent.keys == ("control", "s")

    def test_browser_only_templates_need_a_known_browser(self):
        assert rt.route("close this tab") is None
        assert rt.route("focus the address bar") is None
        # Pin the OS: freefall treats a missing platform as macOS off Windows,
        # so a host-default assertion would fail on a Windows runner.
        assert rt.route("close this tab", platform="macos", app="Safari").intent.keys == (
            "cmd",
            "w",
        )
        assert rt.route("close this tab", platform="windows", app="Safari").intent.keys == (
            "control",
            "w",
        )

    def test_screenshot_has_no_shortcut_off_macos(self):
        assert rt.route("take a screenshot", platform="windows") is None
        assert rt.route("take a screenshot", platform="macos") is not None


class TestNeverGuesses:
    @pytest.mark.parametrize("text", REFUSED)
    def test_refused_phrases_have_no_route(self, text):
        assert rt.route(text, platform="macos", app="Google Chrome") is None

    def test_a_slot_that_is_not_a_host_is_refused(self):
        assert rt.route("go to the settings") is None
        assert rt.route("visit my notes") is None


class TestEngine:
    def _engine(self, **kwargs):
        kwargs.setdefault("platform", "macos")
        return SkydiveEngine(executor=DryRunExecutor(), **kwargs)

    def test_routed_phrase_runs_without_a_model(self):
        engine = self._engine()
        result = engine.process("google best pizza in chicago")
        assert result.mode == "routed"
        assert result.template == "web_search"
        assert result.lines == [GOOGLE.format(q="best+pizza+in+chicago")]
        assert result.executed == result.lines
        assert result.ok

    def test_grammar_keeps_precedence(self):
        result = self._engine().process("scroll down")
        assert result.mode == "instant"
        assert result.template == ""

    def test_unknown_phrase_still_needs_a_model(self):
        result = self._engine().process("summarize my inbox")
        assert result.mode == "needs_model"
        assert result.lines == []

    def test_a_query_too_long_for_open_falls_through(self):
        result = self._engine().process("search for " + "word " * 40)
        assert result.mode == "needs_model"
        assert result.error == ""

    def test_router_sees_the_engines_platform_and_app(self):
        assert self._engine(platform="windows").process("select all").lines == ["press control+a"]
        assert self._engine(app="Google Chrome").process("close this tab").mode == "routed"
        assert self._engine().process("close this tab").mode == "needs_model"
