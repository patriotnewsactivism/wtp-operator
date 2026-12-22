"""Tests for the skydive model planner (freefall's prompt over a provider).

The offline ``fake:`` provider stands in for a model, so the whole
``needs_model`` path — prompt, streamed reply, line validation, execution — runs
with no key and no network.
"""
from __future__ import annotations

import pytest

from wtp_operator.skydive import DryRunExecutor, SkydiveEngine, SkydiveSession
from wtp_operator.skydive_planner import ModelPlanner, configured_provider

DEMO_LINES = [
    'say "This is a dry run. I plan every click and key, and post nothing."',
    "move 640 360",
    "click 640 360",
    'type "hello from Freefall"',
    'done "dry run finished, nothing was sent to your apps"',
]


def _planner(**kwargs) -> ModelPlanner:
    kwargs.setdefault("platform", "windows")
    return ModelPlanner("fake:demo", **kwargs)


class TestModelPlanner:
    def test_plans_a_task_into_command_lines(self):
        planner = _planner()
        try:
            assert planner.plan("summarize my inbox") == DEMO_LINES
        finally:
            planner.close()

    def test_prompt_is_freefall_own(self):
        planner = _planner()
        try:
            planner.plan("summarize my inbox")
            messages = planner.provider.calls[-1]["messages"]
        finally:
            planner.close()
        system, user = messages
        assert system.role == "system"
        assert "command lines" in system.content
        assert user.content.startswith("Task: summarize my inbox")

    def test_parse_drops_prose_and_fences_but_records_rejections(self):
        planner = _planner()
        try:
            lines = planner.parse('```\nclick 10 10\nHere is the plan.\nscroll 1 2\n```')
        finally:
            planner.close()
        assert lines == ["click 10 10"]
        assert planner.last_rejected, "a malformed command must be reported, not silently dropped"

    def test_unknown_provider_fails_loudly(self):
        from freefall.config import ConfigError

        planner = ModelPlanner("nope:model")
        try:
            with pytest.raises(ConfigError):
                planner.plan("summarize my inbox")
        finally:
            planner.close()

    def test_no_key_needed_to_construct(self):
        planner = ModelPlanner("openai:gpt-5-mini")
        assert planner.provider_spec == "openai:gpt-5-mini"

    def test_plan_refuses_inside_running_loop(self):
        import asyncio

        planner = _planner()
        try:

            async def _call():
                with pytest.raises(RuntimeError):
                    planner.plan("summarize my inbox")

            asyncio.run(_call())
        finally:
            planner.close()


class TestSessionWithPlanner:
    def test_non_instant_request_is_planned_then_executed(self):
        engine = SkydiveEngine(platform="windows")
        planner = _planner()
        session = SkydiveSession(engine=engine, planner=planner)
        try:
            result = session.handle("summarize my inbox")
        finally:
            planner.close()
        assert result.mode == "planned"
        assert result.executed == DEMO_LINES
        assert engine.executor.executed == DEMO_LINES
        assert isinstance(engine.executor, DryRunExecutor)

    def test_instant_commands_never_reach_the_model(self):
        engine = SkydiveEngine(platform="windows")
        planner = _planner()
        session = SkydiveSession(engine=engine, planner=planner)
        try:
            result = session.handle("scroll down")
        finally:
            planner.close()
        assert result.mode == "instant"
        assert planner.provider.calls == []


class TestConfiguredProvider:
    """Which provider the desk plans with — a real model, or none at all."""

    def test_an_explicit_spec_wins_over_any_key(self):
        env = {"WTP_SKYDIVE_PROVIDER": "anthropic:claude-haiku-5.5", "OPENAI_API_KEY": "k"}
        assert configured_provider(env) == "anthropic:claude-haiku-5.5"

    def test_a_present_key_picks_that_vendors_default_model(self):
        assert configured_provider({"OPENAI_API_KEY": "k"}) == "openai:gpt-6-luna"

    def test_no_key_and_no_spec_means_no_model(self):
        assert configured_provider({}) is None
        assert configured_provider({"WTP_SKYDIVE_PROVIDER": "   "}) is None

    def test_the_offline_demo_model_is_never_chosen(self):
        # An unrelated key is not a provider: freefall's fake:demo is not a desk model.
        assert configured_provider({"SOME_OTHER_KEY": "k"}) is None
