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
        planner = ModelPlanner("openrouter:qwen/qwen2.5-vl-72b-instruct")
        assert planner.provider_spec == "openrouter:qwen/qwen2.5-vl-72b-instruct"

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
    """Which provider the desk plans with — OpenRouter, NVIDIA, or none at all."""

    def test_an_explicit_spec_wins_over_any_key(self):
        env = {
            "WTP_SKYDIVE_PROVIDER": "openrouter:qwen/qwen2.5-vl-72b-instruct",
            "NVIDIA_API_KEY": "k",
        }
        assert configured_provider(env) == "openrouter:qwen/qwen2.5-vl-72b-instruct"

    def test_an_openrouter_key_picks_its_default_model(self):
        assert (
            configured_provider({"OPENROUTER_API_KEY": "k"})
            == "openrouter:qwen/qwen2.5-vl-72b-instruct"
        )

    def test_an_nvidia_key_picks_nvidia_when_openrouter_is_absent(self):
        assert (
            configured_provider({"NVIDIA_API_KEY": "k"})
            == "nvidia:meta/llama-3.2-90b-vision-instruct"
        )

    def test_openrouter_wins_when_both_keys_are_present(self):
        env = {"OPENROUTER_API_KEY": "k", "NVIDIA_API_KEY": "k"}
        assert configured_provider(env).startswith("openrouter:")

    def test_refused_vendor_keys_are_never_picked(self):
        env = {
            "OPENAI_API_KEY": "k",
            "ANTHROPIC_API_KEY": "k",
            "GEMINI_API_KEY": "k",
            "XAI_API_KEY": "k",
        }
        assert configured_provider(env) is None

    def test_a_refused_spec_falls_back_to_a_permitted_key(self):
        env = {"WTP_SKYDIVE_PROVIDER": "openai:gpt-6-luna", "OPENROUTER_API_KEY": "k"}
        assert configured_provider(env) == "openrouter:qwen/qwen2.5-vl-72b-instruct"

    def test_a_refused_spec_alone_means_no_model(self):
        env = {
            "WTP_SKYDIVE_PROVIDER": "anthropic:claude-haiku-5.5",
            "ANTHROPIC_API_KEY": "k",
        }
        assert configured_provider(env) is None

    def test_no_key_and_no_spec_means_no_model(self):
        assert configured_provider({}) is None
        assert configured_provider({"WTP_SKYDIVE_PROVIDER": "   "}) is None

    def test_the_offline_demo_model_is_never_chosen(self):
        # An unrelated key is not a provider: freefall's fake:demo is not a desk model.
        assert configured_provider({"SOME_OTHER_KEY": "k"}) is None


class TestRefusedVendors:
    """OpenAI, Anthropic, Gemini and Grok are not providers this desk builds."""

    @pytest.mark.parametrize(
        "spec",
        [
            "openai:gpt-6-luna",
            "anthropic:claude-haiku-5.5",
            "gemini:gemini-3.1-flash-lite",
            "grok:grok-4",
        ],
    )
    def test_a_refused_spec_never_builds_a_provider(self, spec):
        with pytest.raises(ValueError, match="does not plan with"):
            ModelPlanner(spec)

    def test_nvidia_runs_through_the_compatible_adapter(self):
        planner = ModelPlanner("nvidia:meta/llama-3.2-90b-vision-instruct")
        assert planner.provider_spec == "openai-compatible:meta/llama-3.2-90b-vision-instruct"
        assert planner.provider.base_url == "https://integrate.api.nvidia.com/v1"
