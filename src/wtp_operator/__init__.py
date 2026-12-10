"""
WTP Operator - Local-first Windows computer-use app for We The People News studio.

A standalone Windows application for studio automation with:
- OBS WebSocket v5 integration (read-only + preview-only)
- Browser automation via Playwright (dedicated profile)
- Windows UI Automation via pywinauto
- Deterministic mock planner for testing
- OpenAI-compatible planner interface for AI integration
- Tkinter GUI with typed commands, push-to-talk, undo/stop
- Comprehensive benchmark suite (20 tasks)

Usage:
    # CLI
    wtp-operator run "what is on program"
    wtp-operator run --interactive
    wtp-operator status
    wtp-operator preview-hank
    wtp-operator preview-marcus
    wtp-operator restore

    # Demo
    wtp-demo

    # Benchmarks
    wtp-benchmark

    # GUI (Windows)
    python -m wtp_operator.gui

Architecture:
    wtp_operator/
    ├── core/           # Models, config, audit, operator coordinator
    ├── obs/            # OBS WebSocket v5 adapter (mock + real)
    ├── browser/        # Playwright adapter (mock + real + fixture)
    ├── uia/            # pywinauto adapter (mock + real + fixture)
    ├── planner/        # MockPlanner + OpenAICompatiblePlanner
    ├── benchmarks/     # 20 reproducible benchmark tasks
    └── tests/          # Unit and integration tests

Constraints (v1):
- No SetCurrentProgramScene, transitions, streaming, recording controls
- Only SetCurrentPreviewScene when Studio Mode enabled
- Fixed commands bypass planner entirely
- Mock adapters for testing without live connections
- Dry-run mode by default
- No secrets in logs or config
"""
from wtp_operator.core.models import (
    ActionKind,
    ActionStatus,
    OBSStudioMode,
    OBSScene,
    OBSState,
    Precondition,
    ExpectedResult,
    PlannerAction,
    ActionResult,
    RunContext,
    AuditEntry,
)
from wtp_operator.core.config import Settings, load_config, get_settings
from wtp_operator.core.operator import WTPOperator, wtp_operator

__version__ = "0.1.0"
__author__ = "Matthew Reardon"
__license__ = "MIT"

__all__ = [
    # Core models
    "ActionKind",
    "ActionStatus",
    "OBSStudioMode",
    "OBSScene",
    "OBSState",
    "Precondition",
    "ExpectedResult",
    "PlannerAction",
    "ActionResult",
    "RunContext",
    "AuditEntry",
    # Config
    "Settings",
    "load_config",
    "get_settings",
    # Operator
    "WTPOperator",
    "wtp_operator",
]