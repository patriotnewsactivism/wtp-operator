"""
Core models and schemas for WTP Operator.
Strict versioned schemas for all planner actions and OBS state.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from enum import Enum
from typing import Any, Literal
from pydantic import BaseModel, Field, ConfigDict, field_validator


class ActionKind(str, Enum):
    """Supported action kinds - v1 schema."""
    # OBS Studio Mode actions (read-only + preview only)
    OBS_GET_STATUS = "obs.get_status"
    OBS_SET_PREVIEW = "obs.set_preview"
    OBS_UNDO_PREVIEW = "obs.undo_preview"
    # Fixed studio commands (bypass planner)
    CMD_WHAT_ON_PROGRAM = "cmd.what_on_program"
    CMD_PREVIEW_HANK_SOLO = "cmd.preview_hank_solo"
    CMD_RESTORE_PREVIEW = "cmd.restore_preview"
    CMD_PREVIEW_MARCUS = "cmd.preview_marcus"
    # Browser actions (Playwright)
    BROWSER_NAVIGATE = "browser.navigate"
    BROWSER_CLICK = "browser.click"
    BROWSER_TYPE = "browser.type"
    BROWSER_SCREENSHOT = "browser.screenshot"
    BROWSER_GET_TEXT = "browser.get_text"
    # Windows UIA actions (pywinauto)
    UIA_FIND_WINDOW = "uia.find_window"
    UIA_CLICK = "uia.click"
    UIA_TYPE = "uia.type"
    UIA_GET_TEXT = "uia.get_text"
    UIA_SCREENSHOT = "uia.screenshot"
    # Shared SSH fleet (computers.json)
    FLEET_LIST = "fleet.list"
    FLEET_TEST = "fleet.test"
    FLEET_RUN = "fleet.run"


class ActionStatus(str, Enum):
    """Action execution status."""
    PENDING = "pending"
    VALIDATED = "validated"
    EXECUTING = "executing"
    SUCCESS = "success"
    FAILED = "failed"
    UNDONE = "undone"
    BLOCKED = "blocked"


class OBSStudioMode(str, Enum):
    """OBS Studio Mode state."""
    ENABLED = "enabled"
    DISABLED = "disabled"
    UNKNOWN = "unknown"


class OBSScene(BaseModel):
    """OBS Scene representation."""
    model_config = ConfigDict(extra="forbid")

    name: str
    is_program: bool = False
    is_preview: bool = False


class OBSState(BaseModel):
    """Complete OBS state snapshot."""
    model_config = ConfigDict(extra="forbid")

    run_id: str
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    studio_mode: OBSStudioMode = OBSStudioMode.UNKNOWN
    program_scene: str | None = None
    preview_scene: str | None = None
    scenes: list[OBSScene] = Field(default_factory=list)
    connected: bool = False
    error: str | None = None


class Precondition(BaseModel):
    """Precondition that must be true before action execution."""
    model_config = ConfigDict(extra="forbid")

    kind: Literal["obs_connected", "studio_mode_enabled", "scene_exists", "preview_unchanged", "window_foreground", "browser_loaded"]
    target: str | None = None  # Scene name, window title, URL, etc.
    expected: Any = None  # Expected value
    description: str = ""


class ExpectedResult(BaseModel):
    """Expected result after action execution."""
    model_config = ConfigDict(extra="forbid")

    kind: Literal["preview_changed", "program_unchanged", "text_found", "window_active", "navigation_complete", "success"]
    target: str | None = None
    expected: Any = None
    description: str = ""


class PlannerAction(BaseModel):
    """Single typed action proposed by planner - v1 schema."""
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    # Schema version for forward compatibility
    schema_version: Literal[1] = 1

    # Unique action identifier
    action_id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])

    # Action type
    kind: ActionKind

    # Human-readable target description
    observed_target_id: str = ""

    # Action arguments (validated per action kind)
    arguments: dict[str, Any] = Field(default_factory=dict)

    # Preconditions that must be met
    preconditions: list[Precondition] = Field(default_factory=list)

    # Expected outcome for verification
    expected_result: ExpectedResult | None = None

    # Metadata
    run_id: str = ""
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    status: ActionStatus = ActionStatus.PENDING
    error: str | None = None
    result: dict[str, Any] | None = None

    @field_validator("arguments")
    @classmethod
    def validate_arguments(cls, v: dict[str, Any], info) -> dict[str, Any]:
        """Validate arguments based on action kind."""
        # We can't access kind here easily, so we'll validate in the executor
        return v

    def to_json(self) -> str:
        """Serialize to JSON for logging/audit."""
        return self.model_dump_json()

    @classmethod
    def from_json(cls, json_str: str) -> PlannerAction:
        """Deserialize from JSON."""
        return cls.model_validate_json(json_str)


class ActionResult(BaseModel):
    """Result of action execution."""
    model_config = ConfigDict(extra="forbid")

    action_id: str
    run_id: str
    status: ActionStatus
    observed_state: dict[str, Any] = Field(default_factory=dict)
    expected_result: ExpectedResult | None = None
    matches_expected: bool = False
    error: str | None = None
    duration_ms: int = 0
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    undo_available: bool = False
    undo_action: PlannerAction | None = None


class RunContext(BaseModel):
    """Context for a single run/job."""
    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(default_factory=lambda: f"wtp-{uuid.uuid4().hex[:12]}")
    started_at: datetime = Field(default_factory=datetime.utcnow)
    user_command: str = ""
    actions: list[PlannerAction] = Field(default_factory=list)
    current_action_index: int = -1
    cancelled: bool = False
    obs_state: OBSState | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class AuditEntry(BaseModel):
    """Redacted audit log entry."""
    model_config = ConfigDict(extra="forbid")

    run_id: str
    action_id: str
    timestamp: datetime
    action_kind: ActionKind
    target: str
    status: ActionStatus
    preconditions_met: bool
    result_matches: bool
    error: str | None
    duration_ms: int
    # No secrets, no full state dumps


# Schema version constant for compatibility checks
SCHEMA_VERSION = 1
SUPPORTED_SCHEMA_VERSIONS = [1]


def validate_action_schema(action: dict[str, Any]) -> PlannerAction:
    """Validate a raw action dict against the current schema."""
    schema_version = action.get("schema_version", 1)
    if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(f"Unsupported schema version: {schema_version}. Supported: {SUPPORTED_SCHEMA_VERSIONS}")
    return PlannerAction.model_validate(action)