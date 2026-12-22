"""Model planner for skydive mode — freefall's planner prompt over any provider.

The instant fast path in :mod:`wtp_operator.skydive` answers the phrases it
recognises with no model, no network and no key. Everything else is a task for
a model, and this is the concrete :class:`wtp_operator.skydive.Planner` that
completes that ``needs_model`` path: it drives one of freefall's provider
adapters with freefall's own planner prompt and returns the command lines the
model wrote, already validated by freefall's line parser.

    planner = ModelPlanner("openai-compatible:qwen3.5-4b")   # a local server
    planner = ModelPlanner("openai:gpt-5-mini")              # or a hosted one
    planner = ModelPlanner("fake:demo")                      # or offline
    lines = planner.plan("summarize my inbox")   # -> ['click 640 360', ...]

Nothing here is executed. The caller streams the lines through
:class:`wtp_operator.skydive.StreamRunner`, which is where the act backend and
its killswitch live.

API keys are never passed in code: freefall reads them from the environment
(``OPENAI_API_KEY``, ``FREEFALL_OPENAI_COMPATIBLE_KEY``, ...) when the provider
streams, exactly as its own CLI does. ``freefall.providers`` lists the vendors
(``openai``, ``anthropic``, ``gemini``, ``openrouter``, ``deepseek``, ``vercel``,
``openai-compatible``/``ollama``/``vllm``/``lmstudio`` for a local server).
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Any

# A reply longer than this is prose, not a plan.
DEFAULT_MAX_TOKENS = 600

# Which environment variable holds each freefall vendor's key.
KEY_ENV = {
    "openrouter": "OPENROUTER_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
}

# A model that wraps its lines in a markdown fence: drop the fence lines, keep
# the commands (the line parser ignores prose, but a fence line is one more
# thing to trip a stricter parser).
_FENCE = re.compile(r"^\s*```[^\n]*$", re.M)


def configured_provider(environ: Mapping[str, str] | None = None) -> str | None:
    """The provider spec the desk plans with.

    ``WTP_SKYDIVE_PROVIDER`` wins when the operator set one. Otherwise the pick
    is freefall's benchmark-safe default for the first provider whose key is in
    the environment (``openai``, then ``openrouter``, ...). With no key at all
    the desk has no model, and freefall's offline ``fake:demo`` model is never
    chosen on its own: a desk answers with real commands or says it needs a key.
    """
    env = os.environ if environ is None else environ
    spec = (env.get("WTP_SKYDIVE_PROVIDER") or "").strip()
    if spec:
        return spec
    from freefall.first_model import DEMO_SPEC, pick

    chosen = pick(
        has_key=lambda vendor: bool(env.get(KEY_ENV.get(vendor, ""), "")),
        chatgpt_signed_in=lambda: False,
        ollama_models=lambda: [],
    )
    return None if chosen == DEMO_SPEC else chosen


class ModelPlanner:
    """Plans a request into freefall command lines with a model provider.

    Parameters
    ----------
    provider_spec:
        freefall provider spec, ``vendor:model`` — e.g. ``openai:gpt-5-mini``,
        ``anthropic:claude-haiku-5.5``, ``openai-compatible:qwen3.5-4b`` for a
        local llama.cpp/vLLM server, or ``fake:demo`` for the scripted offline
        provider (no key, no network).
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
        self.provider_spec = provider_spec
        self.width = width
        self.height = height
        self.platform = platform
        self.max_tokens = max_tokens
        self.config = config
        self.last_rejected: list[str] = []
        self._provider: Any | None = None
        self._loop: Any | None = None

    @property
    def provider(self) -> Any:
        """The freefall provider, built on first use so importing this module
        needs no key and no network."""
        if self._provider is None:
            from freefall.providers import get_provider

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
