"""Model planner for skydive mode — freefall's planner prompt over any provider.

The instant fast path in :mod:`wtp_operator.skydive` answers the phrases it
recognises with no model, no network and no key. Everything else is a task for
a model, and this is the concrete :class:`wtp_operator.skydive.Planner` that
completes that ``needs_model`` path: it drives one of freefall's provider
adapters with freefall's own planner prompt and returns the command lines the
model wrote, already validated by freefall's line parser.

    planner = ModelPlanner("openrouter:qwen/qwen2.5-vl-72b-instruct")
    planner = ModelPlanner("nvidia:meta/llama-3.2-90b-vision-instruct")
    planner = ModelPlanner("openai-compatible:qwen3.5-4b")   # a local server
    planner = ModelPlanner("fake:demo")                      # or offline
    lines = planner.plan("summarize my inbox")   # -> ['click 640 360', ...]

Nothing here is executed. The caller streams the lines through
:class:`wtp_operator.skydive.StreamRunner`, which is where the act backend and
its killswitch live.

API keys are never passed in code: freefall reads them from the environment
(``OPENROUTER_API_KEY``, ``NVIDIA_API_KEY``, ...) when the provider streams,
exactly as its own CLI does.

This desk plans with OpenRouter or NVIDIA and nothing else: a spec naming
OpenAI, Anthropic, Google Gemini or xAI (Grok) is refused, so a key in the
environment for one of those companies can never be spent here. NVIDIA NIM
speaks the same chat-completions API as OpenAI, so it runs through freefall's
``openai-compatible`` adapter pointed at NVIDIA's own address and key.
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Any

# A reply longer than this is prose, not a plan.
DEFAULT_MAX_TOKENS = 600

# NVIDIA's address: an OpenAI-compatible endpoint, so it runs through
# freefall's `openai-compatible` adapter.
NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"

# The vendors this desk plans with, in the order a key-based pick tries them:
# vendor -> (key environment variable, default model). OpenRouter first, then
# NVIDIA. Nothing else is picked on its own.
PROVIDERS = {
    "openrouter": ("OPENROUTER_API_KEY", "qwen/qwen2.5-vl-72b-instruct"),
    "nvidia": ("NVIDIA_API_KEY", "meta/llama-3.2-90b-vision-instruct"),
}

# Hosted vendors this desk refuses, whatever key is in the environment, so a
# spec naming one cannot spend that company's key.
REFUSED = {
    "openai": "OpenAI",
    "openai-responses": "OpenAI",
    "openai-realtime": "OpenAI",
    "realtime": "OpenAI",
    "chatgpt": "OpenAI",
    "codex": "OpenAI",
    "anthropic": "Anthropic",
    "claude": "Anthropic",
    "gemini": "Google Gemini",
    "google": "Google Gemini",
    "gemini-live": "Google Gemini",
    "gemini-computer-use": "Google Gemini",
    "grok": "xAI (Grok)",
    "xai": "xAI (Grok)",
}

# A model that wraps its lines in a markdown fence: drop the fence lines, keep
# the commands (the line parser ignores prose, but a fence line is one more
# thing to trip a stricter parser).
_FENCE = re.compile(r"^\s*```[^\n]*$", re.M)


def refused_vendor(spec: str) -> bool:
    """True when ``spec`` names a hosted vendor this desk refuses to plan with."""
    return spec.partition(":")[0].strip().lower() in REFUSED


def configured_provider(environ: Mapping[str, str] | None = None) -> str | None:
    """The provider spec the desk plans with: OpenRouter or NVIDIA, or none.

    ``WTP_SKYDIVE_PROVIDER`` wins when the operator set one this desk may use.
    A spec naming OpenAI, Anthropic, Gemini or Grok is ignored, so the desk
    falls back to the key-based pick below instead of spending that key.
    Otherwise the pick is the first of this desk's vendors whose key is in the
    environment (OpenRouter, then NVIDIA). With neither key the desk has no
    model, and the offline ``fake:demo`` model is never chosen on its own: a
    desk answers with real commands or says it needs a key.
    """
    env = os.environ if environ is None else environ
    spec = (env.get("WTP_SKYDIVE_PROVIDER") or "").strip()
    if spec and not refused_vendor(spec):
        return spec
    for vendor, (key_env, model) in PROVIDERS.items():
        if env.get(key_env):
            return f"{vendor}:{model}"
    return None


class ModelPlanner:
    """Plans a request into freefall command lines with a model provider.

    Parameters
    ----------
    provider_spec:
        provider spec, ``vendor:model`` — ``openrouter:qwen/qwen2.5-vl-72b-instruct``
        or ``nvidia:meta/llama-3.2-90b-vision-instruct`` on the desk's own
        vendors, ``openai-compatible:qwen3.5-4b`` for a local llama.cpp/vLLM
        server, or ``fake:demo`` for the scripted offline provider (no key, no
        network). A spec naming OpenAI, Anthropic, Gemini or Grok raises.
    width, height:
        Frame size in pixels the model is told to plan coordinates against.
    platform:
        Target OS (``windows``/``macos``/``linux``) so the prompt teaches the
        right shortcuts.
    max_tokens:
        Reply cap. A plan is a handful of short lines.
    config:
        freefall ``Config``; ``None`` builds the default, which reads keys from
        the environment at call time.
    """

    def __init__(
        self,
        provider_spec: str,
        width: int = 1920,
        height: int = 1080,
        platform: str | None = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        config: Any | None = None,
    ) -> None:
        if width <= 0 or height <= 0:
            raise ValueError("frame width and height must be positive")
        if refused_vendor(provider_spec):
            company = REFUSED[provider_spec.partition(":")[0].strip().lower()]
            raise ValueError(
                f"this desk does not plan with {company}; "
                "use openrouter:<model> or nvidia:<model>"
            )
        self.spec = provider_spec.strip()
        self.vendor = self.spec.partition(":")[0].strip().lower()
        self.provider_spec = self.freefall_spec(self.spec)
        self.width = width
        self.height = height
        self.platform = platform
        self.max_tokens = max_tokens
        self.config = config
        self.last_rejected: list[str] = []
        self._provider: Any | None = None
        self._loop: Any | None = None

    @staticmethod
    def freefall_spec(spec: str) -> str:
        """The spec freefall builds: NVIDIA runs through its openai-compatible
        adapter, every other vendor keeps its own name."""
        vendor, _, model = spec.partition(":")
        if vendor.strip().lower() == "nvidia":
            return f"openai-compatible:{model.strip()}"
        return spec

    def default_config(self) -> Any:
        """freefall's config, with NVIDIA's address and key wired in.

        freefall has no ``nvidia`` vendor: NVIDIA NIM speaks the same
        chat-completions API, so it runs through the ``openai-compatible``
        adapter with NVIDIA's base URL and ``NVIDIA_API_KEY``.
        """
        from freefall.config import Config

        config = Config()
        if self.vendor == "nvidia":
            config.base_urls["openai-compatible"] = NVIDIA_BASE_URL
            config.key_envs["openai-compatible"] = [PROVIDERS["nvidia"][0]]
        return config

    @property
    def provider(self) -> Any:
        """The freefall provider, built on first use so importing this module
        needs no key and no network."""
        if self._provider is None:
            from freefall.providers import get_provider

            if self.config is None:
                self.config = self.default_config()
            self._provider = get_provider(self.provider_spec, self.config)
        return self._provider

    async def plan_async(self, request: str, frame: Any | None = None) -> list[str]:
        """Ask the model for command lines; returns the valid ones."""
        from freefall.brain.prompt import build_context, system_prompt
        from freefall.types import Message

        frame = frame if frame is not None else self.placeholder_frame()
        messages = [
            Message("system", system_prompt(platform=self.platform)),
            Message(
                "user",
                build_context(
                    task=request,
                    frame=frame,
                    turn=1,
                    max_turns=1,
                    held="none",
                    confirmed=[],
                    feedback=[],
                    dry_run=True,
                ),
            ),
        ]
        images = [frame] if frame.jpeg else []
        chunks: list[str] = []
        async for delta in self.provider.stream(
            messages, images=images, max_tokens=self.max_tokens
        ):
            chunks.append(str(delta))
        return self.parse("".join(chunks))

    def plan(self, request: str, frame: Any | None = None) -> list[str]:
        """Synchronous :class:`wtp_operator.skydive.Planner` entry point.

        Reuses one private event loop so a provider's HTTP client stays bound to
        the loop that created it. Raises if called from inside a running loop —
        use :meth:`plan_async` there instead.
        """
        import asyncio

        try:
            asyncio.get_running_loop()
            running = True
        except RuntimeError:
            running = False
        if running:
            raise RuntimeError(
                "ModelPlanner.plan() is synchronous; await plan_async() when "
                "already inside an event loop."
            )
        if self._loop is None or self._loop.is_closed():
            self._loop = asyncio.new_event_loop()
        return self._loop.run_until_complete(self.plan_async(request, frame))

    def placeholder_frame(self) -> Any:
        """A frame-shaped stand-in for a request made before any capture, so the
        context has a screen size and no image is sent."""
        from freefall.types import DisplayGeometry, Frame

        return Frame(
            jpeg=b"",
            width=self.width,
            height=self.height,
            t=0.0,
            display=DisplayGeometry(
                display_id=0,
                x=0.0,
                y=0.0,
                width_pt=float(self.width),
                height_pt=float(self.height),
                scale=1.0,
            ),
        )

    def parse(self, text: str) -> list[str]:
        """Keep the command lines freefall accepts; record why it refused others.

        Prose the model adds around the plan is ignored by the parser, exactly
        as it is for a streamed reply.
        """
        from freefall import commands as fc

        parser = fc.LineParser(width=self.width, height=self.height)
        parsed = parser.feed(_FENCE.sub("", text) + "\n")
        parsed.extend(parser.flush())
        self.last_rejected = [p.reason for p in parsed if isinstance(p, fc.Rejected)]
        return [p.raw for p in parsed if isinstance(p, fc.Command)]

    def close(self) -> None:
        if self._loop is not None and not self._loop.is_closed():
            self._loop.close()
        self._loop = None


__all__ = ["ModelPlanner", "DEFAULT_MAX_TOKENS"]
