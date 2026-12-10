"""
Verification Layer - Post-action state verification for WTP Operator.
Every action must verify the actual state changed as expected.
"""
from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Optional

from wtp_operator.core.models import ActionKind, ActionResult, ActionStatus, ExpectedResult


class VerificationResult(Enum):
    """Result of a verification check."""
    CONFIRMED = "confirmed"           # State matches expected exactly
    UNVERIFIABLE = "unverifiable"     # Could not verify (no read-back available)
    MISMATCH = "mismatch"             # State changed but not as expected
    NO_CHANGE = "no_change"           # State didn't change at all
    ERROR = "error"                   # Verification itself failed
    STALE = "stale"                   # Target reference is stale (window moved, element gone)


@dataclass
class VerificationCheck:
    """Single verification check definition."""
    name: str
    check_fn: Callable[[], Any]  # Returns observed state
    expected: Any
    tolerance: Optional[Callable[[Any, Any], bool]] = None  # Custom comparison


@dataclass
class VerificationReport:
    """Report of all verification checks for an action."""
    action_id: str
    action_kind: ActionKind
    target: str
    started_at: datetime = field(default_factory=datetime.utcnow)
    completed_at: Optional[datetime] = None
    checks: list[dict] = field(default_factory=list)
    overall: VerificationResult = VerificationResult.UNVERIFIABLE
    error: Optional[str] = None

    def add_check(self, name: str, result: VerificationResult, observed: Any, expected: Any, details: str = "") -> None:
        """Add a verification check result."""
        self.checks.append({
            "name": name,
            "result": result.value,
            "observed": observed,
            "expected": expected,
            "details": details,
            "timestamp": datetime.utcnow().isoformat(),
        })

    def finalize(self) -> None:
        """Determine overall result from individual checks."""
        self.completed_at = datetime.utcnow()
        if not self.checks:
            self.overall = VerificationResult.UNVERIFIABLE
            return

        # Priority: ERROR > MISMATCH > NO_CHANGE > CONFIRMED > UNVERIFIABLE
        priority = {
            VerificationResult.ERROR: 5,
            VerificationResult.MISMATCH: 4,
            VerificationResult.NO_CHANGE: 3,
            VerificationResult.CONFIRMED: 2,
            VerificationResult.UNVERIFIABLE: 1,
            VerificationResult.STALE: 4,
        }
        worst = max((c["result"] for c in self.checks), key=lambda r: priority.get(VerificationResult(r), 0))
        self.overall = VerificationResult(worst)


class StateVerifier(ABC):
    """Abstract base for state verifiers."""

    @abstractmethod
    async def verify(self, action_kind: ActionKind, expected: ExpectedResult, context: dict) -> VerificationReport:
        """Verify state after an action. Returns detailed report."""
        pass

    @abstractmethod
    def get_verification_checks(self, action_kind: ActionKind, expected: ExpectedResult) -> list[VerificationCheck]:
        """Get list of verification checks for an action kind."""
        pass


class OBSVerifier(StateVerifier):
    """Verifier for OBS actions - reads back actual state via WebSocket."""

    def __init__(self, obs_adapter):
        self.obs = obs_adapter

    def get_verification_checks(self, action_kind: ActionKind, expected: ExpectedResult) -> list[VerificationCheck]:
        checks = []

        if action_kind in (ActionKind.CMD_PREVIEW_HANK_SOLO, ActionKind.CMD_PREVIEW_MARCUS, ActionKind.OBS_SET_PREVIEW):
            expected_scene = expected.expected
            checks.append(VerificationCheck(
                name="preview_scene_changed",
                check_fn=lambda: self._get_preview_scene(),
                expected=expected_scene,
            ))
            checks.append(VerificationCheck(
                name="program_unchanged",
                check_fn=lambda: self._get_program_scene(),
                expected=None,  # Will check against pre-action state
            ))

        elif action_kind == ActionKind.CMD_RESTORE_PREVIEW:
            checks.append(VerificationCheck(
                name="preview_restored",
                check_fn=lambda: self._get_preview_scene(),
                expected=None,  # Will check against saved previous
            ))

        elif action_kind in (ActionKind.CMD_WHAT_ON_PROGRAM, ActionKind.OBS_GET_STATUS):
            checks.append(VerificationCheck(
                name="program_reported",
                check_fn=lambda: self._get_program_scene(),
                expected=None,
            ))
            checks.append(VerificationCheck(
                name="preview_reported",
                check_fn=lambda: self._get_preview_scene(),
                expected=None,
            ))
            checks.append(VerificationCheck(
                name="studio_mode_reported",
                check_fn=lambda: self._get_studio_mode(),
                expected=None,
            ))

        return checks

    async def verify(self, action_kind: ActionKind, expected: ExpectedResult, context: dict) -> VerificationReport:
        report = VerificationReport(
            action_id=context.get("action_id", "unknown"),
            action_kind=action_kind,
            target=context.get("target", ""),
        )

        # Store pre-action state for comparison
        pre_program = context.get("pre_program_scene")
        pre_preview = context.get("pre_preview_scene")
        saved_previous = context.get("saved_previous_preview")

        checks = self.get_verification_checks(action_kind, expected)

        for check in checks:
            try:
                observed = await self._safe_check(check.check_fn)
                result = self._evaluate_check(check, observed, expected, pre_program, pre_preview, saved_previous)
                report.add_check(check.name, result, observed, check.expected)
            except Exception as e:
                report.add_check(check.name, VerificationResult.ERROR, None, check.expected, str(e))

        report.finalize()
        return report

    async def _safe_check(self, check_fn: Callable) -> Any:
        """Safely execute a check function, handling sync/async."""
        result = check_fn()
        if asyncio.iscoroutine(result):
            return await result
        return result

    def _evaluate_check(self, check: VerificationCheck, observed: Any, expected: ExpectedResult,
                        pre_program: Any, pre_preview: Any, saved_previous: Any) -> VerificationResult:
        """Evaluate a single check result."""
        if observed is None:
            return VerificationResult.UNVERIFIABLE

        if check.name == "preview_scene_changed":
            if observed == check.expected:
                return VerificationResult.CONFIRMED
            elif observed == pre_preview:
                return VerificationResult.NO_CHANGE
            else:
                return VerificationResult.MISMATCH

        elif check.name == "program_unchanged":
            if observed == pre_program:
                return VerificationResult.CONFIRMED
            else:
                return VerificationResult.MISMATCH

        elif check.name == "preview_restored":
            if saved_previous and observed == saved_previous:
                return VerificationResult.CONFIRMED
            elif observed == pre_preview:
                return VerificationResult.NO_CHANGE
            else:
                return VerificationResult.MISMATCH

        elif check.name in ("program_reported", "preview_reported", "studio_mode_reported"):
            # These are read-only, just need to succeed
            return VerificationResult.CONFIRMED

        return VerificationResult.UNVERIFIABLE

    async def _get_preview_scene(self) -> Optional[str]:
        return await self.obs.get_preview_scene()

    async def _get_program_scene(self) -> Optional[str]:
        return await self.obs.get_program_scene()

    async def _get_studio_mode(self) -> bool:
        return await self.obs.get_studio_mode()


class BrowserVerifier(StateVerifier):
    """Verifier for browser actions - reads back DOM state via Playwright."""

    def __init__(self, browser_adapter):
        self.browser = browser_adapter

    def get_verification_checks(self, action_kind: ActionKind, expected: ExpectedResult) -> list[VerificationCheck]:
        checks = []

        if action_kind == ActionKind.BROWSER_NAVIGATE:
            expected_url = expected.expected
            checks.append(VerificationCheck(
                name="url_matches",
                check_fn=lambda: self._get_current_url(),
                expected=expected_url,
            ))

        elif action_kind == ActionKind.BROWSER_GET_TEXT:
            checks.append(VerificationCheck(
                name="text_found",
                check_fn=lambda: self._get_text_by_selector(expected.target or ""),
                expected=expected.expected,
            ))

        elif action_kind == ActionKind.BROWSER_CLICK:
            # For clicks, verify the element is still there and page didn't error
            checks.append(VerificationCheck(
                name="page_loaded",
                check_fn=lambda: self._get_page_state(),
                expected="loaded",
            ))

        return checks

    async def verify(self, action_kind: ActionKind, expected: ExpectedResult, context: dict) -> VerificationReport:
        report = VerificationReport(
            action_id=context.get("action_id", "unknown"),
            action_kind=action_kind,
            target=context.get("target", ""),
        )

        checks = self.get_verification_checks(action_kind, expected)

        for check in checks:
            try:
                observed = await self._safe_check(check.check_fn)
                result = self._evaluate_check(check, observed, expected)
                report.add_check(check.name, result, observed, check.expected)
            except Exception as e:
                report.add_check(check.name, VerificationResult.ERROR, None, check.expected, str(e))

        report.finalize()
        return report

    async def _safe_check(self, check_fn: Callable) -> Any:
        result = check_fn()
        if asyncio.iscoroutine(result):
            return await result
        return result

    def _evaluate_check(self, check: VerificationCheck, observed: Any, expected: ExpectedResult) -> VerificationResult:
        if observed is None:
            return VerificationResult.UNVERIFIABLE

        if check.name == "url_matches":
            if check.expected and check.expected in observed:
                return VerificationResult.CONFIRMED
            return VerificationResult.MISMATCH

        elif check.name == "text_found":
            if check.expected and check.expected in (observed or ""):
                return VerificationResult.CONFIRMED
            return VerificationResult.MISMATCH

        elif check.name == "page_loaded":
            if observed == "loaded":
                return VerificationResult.CONFIRMED
            return VerificationResult.MISMATCH

        return VerificationResult.UNVERIFIABLE

    async def _get_current_url(self) -> str:
        return self.browser.state.url if self.browser.state else ""

    async def _get_text_by_selector(self, selector: str) -> Optional[str]:
        if self.browser.page:
            try:
                element = await self.browser.page.query_selector(selector)
                if element:
                    return await element.inner_text()
            except Exception:
                pass
        return None

    async def _get_page_state(self) -> str:
        if self.browser.state and self.browser.state.loaded:
            return "loaded"
        return "unknown"


class UIAVerifier(StateVerifier):
    """Verifier for Windows UIA actions - reads back actual control state."""

    def __init__(self, uia_adapter):
        self.uia = uia_adapter

    def get_verification_checks(self, action_kind: ActionKind, expected: ExpectedResult) -> list[VerificationCheck]:
        checks = []

        if action_kind == ActionKind.UIA_FIND_WINDOW:
            checks.append(VerificationCheck(
                name="window_found",
                check_fn=lambda: self._check_window_exists(expected.target or ""),
                expected=True,
            ))

        elif action_kind == ActionKind.UIA_TYPE:
            checks.append(VerificationCheck(
                name="text_entered",
                check_fn=lambda: self._get_text_by_spec(expected.arguments.get("control", {})),
                expected=expected.arguments.get("text"),
            ))

        elif action_kind == ActionKind.UIA_CLICK:
            checks.append(VerificationCheck(
                name="control_exists",
                check_fn=lambda: self._check_control_exists(expected.arguments.get("control", {})),
                expected=True,
            ))

        return checks

    async def verify(self, action_kind: ActionKind, expected: ExpectedResult, context: dict) -> VerificationReport:
        report = VerificationReport(
            action_id=context.get("action_id", "unknown"),
            action_kind=action_kind,
            target=context.get("target", ""),
        )

        checks = self.get_verification_checks(action_kind, expected)

        for check in checks:
            try:
                observed = await self._safe_check(check.check_fn)
                result = self._evaluate_check(check, observed, expected)
                report.add_check(check.name, result, observed, check.expected)
            except Exception as e:
                report.add_check(check.name, VerificationResult.ERROR, None, check.expected, str(e))

        report.finalize()
        return report

    async def _safe_check(self, check_fn: Callable) -> Any:
        result = check_fn()
        if asyncio.iscoroutine(result):
            return await result
        return result

    def _evaluate_check(self, check: VerificationCheck, observed: Any, expected: ExpectedResult) -> VerificationResult:
        if observed is None:
            return VerificationResult.UNVERIFIABLE

        if check.name in ("window_found", "control_exists"):
            if observed == check.expected:
                return VerificationResult.CONFIRMED
            return VerificationResult.NO_CHANGE

        elif check.name == "text_entered":
            if check.expected and check.expected in (observed or ""):
                return VerificationResult.CONFIRMED
            return VerificationResult.MISMATCH

        return VerificationResult.UNVERIFIABLE

    def _check_window_exists(self, title_re: str) -> bool:
        try:
            return self.uia.find_window(title_re)
        except Exception:
            return False

    def _check_control_exists(self, control_spec: dict) -> bool:
        if not self.uia._main_window:
            return False
        try:
            control = self.uia._main_window.child_window(**control_spec)
            return control.exists()
        except Exception:
            return False

    def _get_text_by_spec(self, control_spec: dict) -> Optional[str]:
        if not self.uia._main_window:
            return None
        try:
            control = self.uia._main_window.child_window(**control_spec)
            if control.exists():
                return control.window_text()
        except Exception:
            pass
        return None


# Factory function
def create_verifier(adapter, adapter_type: str) -> StateVerifier:
    """Create appropriate verifier for adapter type."""
    if adapter_type == "obs":
        return OBSVerifier(adapter)
    elif adapter_type == "browser":
        return BrowserVerifier(adapter)
    elif adapter_type == "uia":
        return UIAVerifier(adapter)
    else:
        raise ValueError(f"Unknown adapter type: {adapter_type}")