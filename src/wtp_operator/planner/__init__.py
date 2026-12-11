"""
Planner implementations for WTP Operator.
Includes deterministic mock planner and OpenAI-compatible planner interface.
"""
from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import Any
from loguru import logger

from wtp_operator.core.models import (
    PlannerAction,
    ActionKind,
    Precondition,
    ExpectedResult,
    RunContext,
    OBSState,
)
from wtp_operator.core.config import get_settings


class BasePlanner(ABC):
    """Abstract base planner."""

    @abstractmethod
    async def plan(self, user_command: str, context: RunContext, obs_state: OBSState | None) -> list[PlannerAction]:
        """Plan actions for a user command."""
        pass

    @abstractmethod
    async def health_check(self) -> bool:
        """Check if planner is available."""
        pass


class MockPlanner(BasePlanner):
    """
    Deterministic mock planner for testing.
    Maps known commands to fixed action sequences.
    No AI model involved - pure rule-based.
    """

    # Command patterns -> action sequences
    COMMAND_PATTERNS = {
        # "What is on Program?" -> get status
        r"(?i)what\s+(?:is\s+)?on\s+program": [
            PlannerAction(
                kind=ActionKind.CMD_WHAT_ON_PROGRAM,
                observed_target_id="Program Scene",
                preconditions=[
                    Precondition(kind="obs_connected", description="OBS must be connected"),
                ],
                expected_result=ExpectedResult(
                    kind="success",
                    description="Program and preview scenes retrieved",
                ),
            )
        ],
        # "Preview Hank's solo shot" -> set preview to Hank
        r"(?i)preview\s+hank(?:'s)?\s+solo": [
            PlannerAction(
                kind=ActionKind.CMD_PREVIEW_HANK_SOLO,
                observed_target_id="Hank Solo Shot",
                preconditions=[
                    Precondition(kind="obs_connected", description="OBS must be connected"),
                    Precondition(kind="studio_mode_enabled", description="Studio Mode must be enabled"),
                    Precondition(kind="scene_exists", target="HANK_SOLO_SHOT", description="Hank scene must exist"),
                ],
                expected_result=ExpectedResult(
                    kind="preview_changed",
                    expected="HANK_SOLO_SHOT",
                    description="Preview should change to Hank Solo Shot",
                ),
            )
        ],
        # "Restore the previous preview" -> undo
        r"(?i)restore\s+(?:the\s+)?previous\s+preview": [
            PlannerAction(
                kind=ActionKind.CMD_RESTORE_PREVIEW,
                observed_target_id="Previous Preview",
                preconditions=[
                    Precondition(kind="obs_connected", description="OBS must be connected"),
                    Precondition(kind="studio_mode_enabled", description="Studio Mode must be enabled"),
                    Precondition(kind="preview_unchanged", description="Preview must not have been changed externally"),
                ],
                expected_result=ExpectedResult(
                    kind="preview_changed",
                    description="Preview should restore to previous scene",
                ),
            )
        ],
        # "Preview Marcus" -> set preview to Marcus
        r"(?i)preview\s+marcus": [
            PlannerAction(
                kind=ActionKind.CMD_PREVIEW_MARCUS,
                observed_target_id="Marcus Live Desk",
                preconditions=[
                    Precondition(kind="obs_connected", description="OBS must be connected"),
                    Precondition(kind="studio_mode_enabled", description="Studio Mode must be enabled"),
                    Precondition(kind="scene_exists", target="MARCUS_INTRO_LIVEDESK", description="Marcus scene must exist"),
                ],
                expected_result=ExpectedResult(
                    kind="preview_changed",
                    expected="MARCUS_INTRO_LIVEDESK",
                    description="Preview should change to Marcus Live Desk",
                ),
            )
        ],
        # "Show status" / "Get status" -> full OBS state
        r"(?i)(?:show|get)\s+status": [
            PlannerAction(
                kind=ActionKind.OBS_GET_STATUS,
                observed_target_id="OBS Status",
                preconditions=[
                    Precondition(kind="obs_connected", description="OBS must be connected"),
                ],
                expected_result=ExpectedResult(
                    kind="success",
                    description="Full OBS state retrieved",
                ),
            )
        ],
        # Browser commands
        r"(?i)navigate\s+to\s+fixture": [
            PlannerAction(
                kind=ActionKind.BROWSER_NAVIGATE,
                observed_target_id="Browser Fixture",
                arguments={"url": "file:///fixture.html"},
                preconditions=[Precondition(kind="browser_loaded", description="Browser must be loaded")],
                expected_result=ExpectedResult(kind="navigation_complete", expected="fixture", description="Fixture site loaded"),
            )
        ],
        r"(?i)get\s+headline": [
            PlannerAction(
                kind=ActionKind.BROWSER_GET_TEXT,
                observed_target_id="Headline Element",
                arguments={"selector": "#headline"},
                preconditions=[Precondition(kind="browser_loaded", description="Browser must be loaded")],
                expected_result=ExpectedResult(kind="text_found", expected="WTP News", description="Headline extracted"),
            )
        ],
        r"(?i)click\s+primary": [
            PlannerAction(
                kind=ActionKind.BROWSER_CLICK,
                observed_target_id="Primary Button",
                arguments={"selector": "#btn-primary-action"},
                preconditions=[Precondition(kind="browser_loaded", description="Browser must be loaded")],
                expected_result=ExpectedResult(kind="success", description="Button clicked"),
            )
        ],
        r"(?i)fill\s+headline.*submit": [
            PlannerAction(
                kind=ActionKind.BROWSER_TYPE,
                observed_target_id="Headline Input",
                arguments={"selector": "#input-headline", "text": "Test"},
                preconditions=[Precondition(kind="browser_loaded", description="Browser must be loaded")],
                expected_result=ExpectedResult(kind="success", description="Headline filled"),
            ),
            PlannerAction(
                kind=ActionKind.BROWSER_TYPE,
                observed_target_id="Body Input",
                arguments={"selector": "#input-body", "text": "Content"},
                preconditions=[Precondition(kind="browser_loaded", description="Browser must be loaded")],
                expected_result=ExpectedResult(kind="success", description="Body filled"),
            ),
            PlannerAction(
                kind=ActionKind.BROWSER_CLICK,
                observed_target_id="Submit Button",
                arguments={"selector": "#btn-submit-form"},
                preconditions=[Precondition(kind="browser_loaded", description="Browser must be loaded")],
                expected_result=ExpectedResult(kind="success", description="Form submitted"),
            ),
        ],
        r"(?i)open\s+modal.*confirm": [
            PlannerAction(
                kind=ActionKind.BROWSER_CLICK,
                observed_target_id="Open Modal Button",
                arguments={"selector": "#btn-open-modal"},
                preconditions=[Precondition(kind="browser_loaded", description="Browser must be loaded")],
                expected_result=ExpectedResult(kind="success", description="Modal opened"),
            ),
            PlannerAction(
                kind=ActionKind.BROWSER_CLICK,
                observed_target_id="Confirm Button",
                arguments={"selector": "#btn-modal-confirm"},
                preconditions=[Precondition(kind="browser_loaded", description="Browser must be loaded")],
                expected_result=ExpectedResult(kind="success", description="Modal confirmed"),
            ),
        ],
        # UIA commands
        r"(?i)find\s+notepad": [
            PlannerAction(
                kind=ActionKind.UIA_FIND_WINDOW,
                observed_target_id="Notepad Window",
                arguments={"title": "Notepad"},
                preconditions=[Precondition(kind="window_foreground", target="Notepad", description="Notepad must be foreground")],
                expected_result=ExpectedResult(kind="window_active", expected="Notepad", description="Notepad found"),
            )
        ],
        r"(?i)type.*notepad": [
            PlannerAction(
                kind=ActionKind.UIA_TYPE,
                observed_target_id="Notepad Edit Control",
                arguments={"control": {"control_type": "Edit"}, "text": "WTP Test"},
                preconditions=[Precondition(kind="window_foreground", target="Notepad", description="Notepad must be foreground")],
                expected_result=ExpectedResult(kind="success", description="Text typed in Notepad"),
            )
        ],
        r"(?i)click.*notepad": [
            PlannerAction(
                kind=ActionKind.UIA_CLICK,
                observed_target_id="Notepad Edit Control",
                arguments={"control": {"control_type": "Edit"}},
                preconditions=[Precondition(kind="window_foreground", target="Notepad", description="Notepad must be foreground")],
                expected_result=ExpectedResult(kind="success", description="Notepad clicked"),
            )
        ],
        r"(?i)screenshot.*notepad": [
            PlannerAction(
                kind=ActionKind.UIA_SCREENSHOT,
                observed_target_id="Notepad Window",
                arguments={"path": "notepad_screenshot.png"},
                preconditions=[Precondition(kind="window_foreground", target="Notepad", description="Notepad must be foreground")],
                expected_result=ExpectedResult(kind="success", description="Screenshot taken"),
            )
        ],
        r"(?i)find\s+notepad\s+then\s+type.*verify": [
            PlannerAction(
                kind=ActionKind.UIA_FIND_WINDOW,
                observed_target_id="Notepad Window",
                arguments={"title": "Notepad"},
                preconditions=[Precondition(kind="window_foreground", target="Notepad", description="Notepad must be foreground")],
                expected_result=ExpectedResult(kind="window_active", expected="Notepad", description="Notepad found"),
            ),
            PlannerAction(
                kind=ActionKind.UIA_TYPE,
                observed_target_id="Notepad Edit Control",
                arguments={"control": {"control_type": "Edit"}, "text": "Test"},
                preconditions=[Precondition(kind="window_foreground", target="Notepad", description="Notepad must be foreground")],
                expected_result=ExpectedResult(kind="success", description="Text typed"),
            ),
            PlannerAction(
                kind=ActionKind.UIA_GET_TEXT,
                observed_target_id="Notepad Edit Control",
                arguments={"control": {"control_type": "Edit"}},
                preconditions=[Precondition(kind="window_foreground", target="Notepad", description="Notepad must be foreground")],
                expected_result=ExpectedResult(kind="text_found", expected="Test", description="Text verified"),
            ),
        ],
    }

    def __init__(self):
        self.settings = get_settings()

    async def plan(self, user_command: str, context: RunContext, obs_state: OBSState | None) -> list[PlannerAction]:
        """Match command to known patterns and return action sequence."""
        command = user_command.strip().lower()
        logger.debug(f"Mock planner processing: '{command}'")

        for pattern, actions in self.COMMAND_PATTERNS.items():
            if re.search(pattern, command):
                logger.info(f"Matched pattern: {pattern}")
                # Clone actions with run_id
                result = []
                for action in actions:
                    action_copy = action.model_copy(deep=True)
                    action_copy.run_id = context.run_id
                    mapped_scene = self.settings.scene_mapping.mapping.get(action_copy.observed_target_id)
                    if mapped_scene and action_copy.kind in (
                        ActionKind.CMD_PREVIEW_HANK_SOLO, ActionKind.CMD_PREVIEW_MARCUS,
                    ):
                        for precondition in action_copy.preconditions:
                            if precondition.kind == "scene_exists":
                                precondition.target = mapped_scene
                        action_copy.expected_result.expected = mapped_scene
                    result.append(action_copy)
                return result

        # Unknown command - return empty (will be handled as error)
        logger.warning(f"No pattern matched for command: '{command}'")
        return []

    async def health_check(self) -> bool:
        """Mock planner always healthy."""
        return True


class OpenAICompatiblePlanner(BasePlanner):
    """
    OpenAI-compatible planner for real model integration.
    Reuses existing Hermes/Contabo endpoint or local llama.cpp.
    """

    def __init__(self):
        self.settings = get_settings()
        self.planner_config = self.settings.planner
        self._client = None

    async def _get_client(self):
        """Lazy-initialize HTTP client."""
        if self._client is None:
            import httpx
            self._client = httpx.AsyncClient(
                base_url=self.planner_config.endpoint,
                headers={"Authorization": f"Bearer {self.planner_config.api_key}"} if self.planner_config.api_key else {},
                timeout=60.0,
            )
        return self._client

    def _build_system_prompt(self, obs_state: OBSState | None, scene_mapping: dict[str, str]) -> str:
        """Build system prompt with current context."""
        available_scenes = list(scene_mapping.values()) if scene_mapping else []
        display_names = list(scene_mapping.keys()) if scene_mapping else []

        state_info = ""
        if obs_state:
            state_info = f"""
Current OBS State:
- Connected: {obs_state.connected}
- Studio Mode: {obs_state.studio_mode.value}
- Program Scene: {obs_state.program_scene}
- Preview Scene: {obs_state.preview_scene}
- Available Scenes: {', '.join(available_scenes)}
"""

        return f"""You are the WTP Operator planner for We The People News studio.
Your job is to propose ONE typed JSON action at a time for OBS studio control.

STRICT CONSTRAINTS:
- Only propose actions from the allowed v1 schema
- NEVER propose SetCurrentProgramScene, transitions, streaming, or recording controls
- Only use SetCurrentPreviewScene when Studio Mode is enabled
- All actions must include preconditions and expected results
- Fixed studio commands (what on program, preview Hank, restore preview, preview Marcus) bypass you entirely

AVAILABLE ACTION KINDS:
- obs.get_status: Get full OBS state
- obs.set_preview: Set preview scene (requires studio_mode_enabled, scene_exists)
- obs.undo_preview: Restore previous preview (requires preview_unchanged)
- cmd.what_on_program: Fixed - report program/preview/studio mode
- cmd.preview_hank_solo: Fixed - preview Hank Solo Shot
- cmd.restore_preview: Fixed - restore previous preview
- cmd.preview_marcus: Fixed - preview Marcus Live Desk

SCENE MAPPING (display name -> OBS scene name):
{json.dumps(scene_mapping, indent=2)}

{state_info}

RESPONSE FORMAT (single JSON action):
{{
  "schema_version": 1,
  "kind": "obs.set_preview",
  "observed_target_id": "Hank Solo Shot",
  "arguments": {{"scene_name": "HANK_SOLO_SHOT"}},
  "preconditions": [
    {{"kind": "obs_connected", "description": "OBS must be connected"}},
    {{"kind": "studio_mode_enabled", "description": "Studio Mode must be enabled"}},
    {{"kind": "scene_exists", "target": "HANK_SOLO_SHOT", "description": "Scene must exist"}}
  ],
  "expected_result": {{
    "kind": "preview_changed",
    "expected": "HANK_SOLO_SHOT",
    "description": "Preview should change to Hank Solo Shot"
  }}
}}

Only output the JSON action. No explanations."""

    async def plan(self, user_command: str, context: RunContext, obs_state: OBSState | None) -> list[PlannerAction]:
        """Get plan from OpenAI-compatible endpoint."""
        if not self.planner_config.endpoint:
            raise RuntimeError("Planner endpoint not configured")

        client = await self._get_client()
        scene_mapping = self.settings.scene_mapping.mapping

        system_prompt = self._build_system_prompt(obs_state, scene_mapping)

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_command},
        ]

        payload = {
            "model": self.planner_config.model,
            "messages": messages,
            "temperature": self.planner_config.temperature,
            "max_tokens": self.planner_config.max_tokens,
            "response_format": {"type": "json_object"},
        }

        try:
            response = await client.post("/chat/completions", json=payload)
            response.raise_for_status()
            data = response.json()

            content = data["choices"][0]["message"]["content"]
            action_dict = json.loads(content)

            # Validate and convert
            from wtp_operator.core.models import validate_action_schema
            action = validate_action_schema(action_dict)
            action.run_id = context.run_id

            logger.info(f"Planner proposed action: {action.kind.value}")
            return [action]

        except Exception as e:
            logger.error(f"Planner request failed: {e}")
            raise RuntimeError(f"Planner failed: {e}") from e

    async def health_check(self) -> bool:
        """Check if planner endpoint is reachable."""
        if not self.planner_config.endpoint:
            return False
        try:
            client = await self._get_client()
            response = await client.get("/models", timeout=5.0)
            return response.status_code == 200
        except Exception:
            return False

    async def close(self):
        """Close HTTP client."""
        if self._client:
            await self._client.aclose()
            self._client = None


def create_planner(provider: str | None = None) -> BasePlanner:
    """Factory function to create planner based on provider."""
    settings = get_settings()
    provider = provider or settings.planner.provider

    if provider == "mock":
        return MockPlanner()
    elif provider == "openai-compatible":
        return OpenAICompatiblePlanner()
    else:
        raise ValueError(f"Unknown planner provider: {provider}")
