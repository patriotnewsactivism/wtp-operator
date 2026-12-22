"""Tests for the spoken form of a skydive result.

The desk is voice-first, so each result carries one short sentence: what it
understood and will do. These are the sentences the phone reads out, so they are
asserted exactly.
"""
from __future__ import annotations

from wtp_operator.skydive import DryRunExecutor, SkydiveEngine, SkydiveResult
from wtp_operator.skydive_voice import spoken_for_tier, spoken_summary


def say(text: str, *, platform: str = "macos", provider: str | None = None) -> str:
    engine = SkydiveEngine(platform=platform, executor=DryRunExecutor())
    return spoken_summary(engine.process(text), provider=provider)


class TestUnderstood:
    def test_a_routed_search_is_spoken_as_the_search(self):
        assert say("google best pizza in chicago") == "Searching Google for best pizza in chicago."

    def test_a_site_search_names_the_site(self):
        assert say("search youtube for lo-fi beats") == "Searching YouTube for lo-fi beats."

    def test_a_map_is_opened_rather_than_searched(self):
        assert say("google maps pizza") == "Opening the map for pizza."

    def test_an_address_is_spoken_as_the_host(self):
        assert say("go to news.ycombinator.com") == "Opening news.ycombinator.com."

    def test_a_page_edge_names_the_edge(self):
        assert say("scroll to the top") == "Scrolling to the top of the page."
        assert say("scroll to the bottom", platform="linux") == (
            "Scrolling to the bottom of the page."
        )

    def test_an_instant_scroll_is_spoken_directly(self):
        assert say("scroll down") == "Scrolling down."
        assert say("scroll up") == "Scrolling up."

    def test_a_shortcut_is_spoken_as_what_it_does(self):
        assert say("save this") == "Saving."
        assert say("copy that") == "Copying."
        assert say("select all") == "Selecting everything."

    def test_the_screenshot_chord_is_named(self):
        assert say("take a screenshot") == "Taking a screenshot."

    def test_typing_is_quoted(self):
        assert say("type hello") == 'Typing "hello".'

    def test_a_long_query_is_cut_short_for_speech(self):
        sentence = say("google " + "pizza " * 15)
        assert sentence.startswith("Searching Google for pizza")
        assert sentence.endswith("and more.")
        assert len(sentence) < 110

    def test_every_local_phrase_gets_a_sentence(self):
        phrases = [
            "google best pizza in chicago",
            "search youtube for lo-fi beats",
            "google maps pizza",
            "go to news.ycombinator.com",
            "scroll to the top",
            "select all",
            "copy that",
            "save this",
            "print",
            "open a new window",
            "take a screenshot",
        ]
        for phrase in phrases:
            engine = SkydiveEngine(platform="macos", executor=DryRunExecutor())
            result = engine.process(phrase)
            assert result.mode in ("instant", "routed"), phrase
            sentence = spoken_summary(result)
            assert sentence.endswith(".") and len(sentence) > 3, (phrase, sentence)


class TestNotUnderstood:
    def test_a_task_without_a_planner_says_so(self):
        assert say("summarize my inbox") == (
            "I don't know that one yet, and no model is set up on this desk."
        )

    def test_a_task_with_a_planner_says_the_plan_had_nothing(self):
        assert say("summarize my inbox", provider="fake:demo") == (
            "I asked the model and it had no command for that."
        )

    def test_an_empty_request_is_an_error_sentence(self):
        assert say("") == "That didn't work: empty request."

    def test_a_multi_command_plan_counts_the_rest(self):
        result = SkydiveResult(
            mode="planned",
            text="x",
            lines=['open "https://a.example"', "press cmd+s"],
        )
        assert spoken_summary(result) == "The plan has 2 commands: opening a.example."


class TestTier:
    def test_a_local_tier_stays_silent_until_the_lines_exist(self):
        assert spoken_for_tier("routed", provider=False) == ""
        assert spoken_for_tier("instant", provider=True) == ""

    def test_a_task_speaks_up_while_the_planner_works(self):
        assert spoken_for_tier("needs_model", provider=True) == "Thinking about that."

    def test_a_task_without_a_planner_is_final(self):
        assert spoken_for_tier("needs_model", provider=False) == (
            "I don't know that one yet, and no model is set up on this desk."
        )
