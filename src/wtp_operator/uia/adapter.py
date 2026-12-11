"""
Windows UI Automation using pywinauto.
Uses UIA backend for modern apps, Win32 for legacy.
Includes fixture app (Notepad) for testing.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any
from contextlib import contextmanager

from loguru import logger
from pydantic import BaseModel, Field

from wtp_operator.core.models import (
    PlannerAction,
    ActionKind,
    ActionResult,
    ActionStatus,
    RunContext,
    Precondition,
    ExpectedResult,
)
from wtp_operator.core.config import get_settings
from wtp_operator.core.audit import get_audit_logger


class UIAState(BaseModel):
    """UIA state snapshot."""
    foreground_window: str = ""
    target_window: str = ""
    connected: bool = False


class UIAAdapter:
    """
    Windows UI Automation adapter using pywinauto.
    Scopes to allowed processes only.
    Fixture app (Notepad) for testing.
    """

    def __init__(self):
        self.settings = get_settings()
        self.uia_config = self.settings.uia
        self._app = None
        self._main_window = None
        self._state = UIAState()
        self._backend = self.uia_config.backend

    @property
    def connected(self) -> bool:
        return self._state.connected

    def start(self, app_path: str | None = None, window_title: str | None = None) -> bool:
        """Launch or connect to application."""
        try:
            import pywinauto
            from pywinauto import Application

            app_path = app_path or self.uia_config.fixture_app
            window_title = window_title or self.uia_config.fixture_window_title

            # Check if process is allowed
            if not self._is_allowed_process(app_path):
                logger.warning(f"Process not in allowed list: {app_path}")
                # Allow for fixture testing
                if "notepad" not in app_path.lower():
                    return False

            # Launch application
            self._app = Application(backend=self._backend).start(app_path)
            time.sleep(1)  # Wait for window

            # Connect to main window
            self._main_window = self._app.window(title_re=window_title)
            self._main_window.wait("visible ready", timeout=10)

            self._state.connected = True
            self._state.target_window = window_title
            self._update_foreground()

            logger.info(f"UIA connected to: {app_path} ({window_title})")
            return True

        except Exception as e:
            logger.error(f"Failed to start UIA: {e}")
            return False

    def connect(self, process_id: int | None = None, window_title: str | None = None) -> bool:
        """Connect to existing application."""
        try:
            import pywinauto
            from pywinauto import Application

            window_title = window_title or self.uia_config.fixture_window_title

            if process_id:
                self._app = Application(backend=self._backend).connect(process=process_id)
            else:
                self._app = Application(backend=self._backend).connect(title_re=window_title)

            self._main_window = self._app.window(title_re=window_title)
            self._main_window.wait("visible ready", timeout=10)

            self._state.connected = True
            self._state.target_window = window_title
            self._update_foreground()

            logger.info(f"UIA connected to existing: {window_title}")
            return True

        except Exception as e:
            logger.error(f"Failed to connect UIA: {e}")
            return False

    def stop(self) -> None:
        """Close application."""
        try:
            if self._app:
                self._app.kill()
            self._app = None
            self._main_window = None
            self._state = UIAState()
            logger.info("UIA stopped")
        except Exception as e:
            logger.error(f"Error stopping UIA: {e}")

    def _is_allowed_process(self, app_path: str) -> bool:
        """Check if process is in allowed list."""
        allowed = self.settings.security.allowed_processes
        if not allowed:
            return True  # No restriction configured
        app_name = Path(app_path).name.lower()
        return any(app_name == a.lower() or app_name.startswith(a.lower().rstrip(".exe")) for a in allowed)

    def _update_foreground(self) -> None:
        """Update foreground window info."""
        try:
            import pywinauto
            from pywinauto import Desktop

            desktop = Desktop(backend=self._backend)
            foreground = desktop.window(active_only=True)
            if foreground.exists():
                self._state.foreground_window = foreground.window_text()
        except Exception:
            pass

    def _ensure_foreground(self) -> bool:
        """Ensure target window is foreground."""
        self._update_foreground()
        if self._state.foreground_window != self._state.target_window:
            try:
                if self._main_window:
                    self._main_window.set_focus()
                    time.sleep(0.2)
                    self._update_foreground()
                    return self._state.foreground_window == self._state.target_window
            except Exception as e:
                logger.error(f"Failed to set foreground: {e}")
        return self._state.foreground_window == self._state.target_window

    # ==================== Core Operations ====================

    def find_window(self, title_re: str) -> bool:
        """Find window by title regex."""
        try:
            import pywinauto
            from pywinauto import Desktop

            desktop = Desktop(backend=self._backend)
            window = desktop.window(title_re=title_re)
            if window.exists():
                self._main_window = window
                self._state.target_window = window.window_text()
                return True
            return False
        except Exception as e:
            logger.error(f"Find window failed: {e}")
            return False

    def click(self, control_spec: dict[str, Any], verify: bool = True) -> bool:
        """Click control by specification."""
        if not self._main_window:
            return False

        try:
            # Ensure foreground
            if not self._ensure_foreground():
                logger.warning("Target window not in foreground")

            # Find control
            control = self._main_window.child_window(**control_spec)
            if not control.exists():
                logger.error(f"Control not found: {control_spec}")
                return False

            # Click
            control.click_input()
            time.sleep(0.1)

            if verify:
                # Post-click verification could go here
                pass

            return True

        except Exception as e:
            logger.error(f"Click failed: {e}")
            return False

    def type_text(self, control_spec: dict[str, Any], text: str, verify: bool = True) -> bool:
        """Type text into control."""
        if not self._main_window:
            return False

        try:
            if not self._ensure_foreground():
                logger.warning("Target window not in foreground")

            control = self._main_window.child_window(**control_spec)
            if not control.exists():
                logger.error(f"Control not found: {control_spec}")
                return False

            control.set_edit_text(text)
            time.sleep(0.1)

            if verify:
                actual = control.window_text()
                return actual == text

            return True

        except Exception as e:
            logger.error(f"Type text failed: {e}")
            return False

    def get_text(self, control_spec: dict[str, Any]) -> str | None:
        """Get text from control."""
        if not self._main_window:
            return None

        try:
            control = self._main_window.child_window(**control_spec)
            if control.exists():
                return control.window_text()
            return None
        except Exception as e:
            logger.error(f"Get text failed: {e}")
            return None

    def screenshot(self, path: str | Path) -> bool:
        """Capture window screenshot."""
        if not self._main_window:
            return False

        try:
            from PIL import ImageGrab
            rect = self._main_window.rectangle()
            img = ImageGrab.grab(bbox=(rect.left, rect.top, rect.right, rect.bottom))
            img.save(str(path))
            return True
        except Exception as e:
            logger.error(f"Screenshot failed: {e}")
            return False

    def wait_for_control(self, control_spec: dict[str, Any], timeout: int = 10) -> bool:
        """Wait for control to appear."""
        if not self._main_window:
            return False

        try:
            control = self._main_window.child_window(**control_spec)
            control.wait("exists visible", timeout=timeout)
            return True
        except Exception as e:
            logger.error(f"Wait for control failed: {e}")
            return False

    # ==================== Fixture Operations ====================

    def load_fixture(self) -> bool:
        """Load Notepad fixture for testing."""
        return self.start()

    # ==================== Action Execution ====================

    def execute_action(self, action: PlannerAction, run_context: RunContext) -> ActionResult:
        """Execute UIA action and verify result."""
        from datetime import datetime

        start_time = datetime.utcnow()
        audit = get_audit_logger()

        result = ActionResult(
            action_id=action.action_id,
            run_id=run_context.run_id,
            status=ActionStatus.EXECUTING,
        )

        try:
            # Check preconditions
            for pc in action.preconditions:
                if pc.kind == "window_foreground":
                    if not self._ensure_foreground():
                        result.status = ActionStatus.BLOCKED
                        result.error = "Target window not in foreground"
                        return result

            observed = {}

            if action.kind == ActionKind.UIA_FIND_WINDOW:
                title = action.arguments.get("title")
                if not title:
                    raise ValueError("title argument required")
                success = self.find_window(title)
                observed = {"title": title, "found": success, "foreground": self._state.foreground_window}

            elif action.kind == ActionKind.UIA_CLICK:
                control_spec = action.arguments.get("control")
                if not control_spec:
                    raise ValueError("control argument required")
                success = self.click(control_spec)
                observed = {"control": control_spec, "success": success}

            elif action.kind == ActionKind.UIA_TYPE:
                control_spec = action.arguments.get("control")
                text = action.arguments.get("text")
                if not control_spec or text is None:
                    raise ValueError("control and text arguments required")
                success = self.type_text(control_spec, text)
                observed = {"control": control_spec, "text": text, "success": success}

            elif action.kind == ActionKind.UIA_GET_TEXT:
                control_spec = action.arguments.get("control")
                if not control_spec:
                    raise ValueError("control argument required")
                text = self.get_text(control_spec)
                observed = {"control": control_spec, "text": text, "success": text is not None}

            elif action.kind == ActionKind.UIA_SCREENSHOT:
                path = action.arguments.get("path")
                if not path:
                    raise ValueError("path argument required")
                success = self.screenshot(path)
                observed = {"path": path, "success": success}

            else:
                raise ValueError(f"Unsupported UIA action: {action.kind}")

            result.observed_state = observed
            result.status = ActionStatus.SUCCESS

            # Verify expected result
            if action.expected_result:
                result.matches_expected = self._verify_expected_result(action.expected_result, observed)
                if not result.matches_expected:
                    result.status = ActionStatus.FAILED
                    result.error = "Expected result not matched"

        except Exception as e:
            result.status = ActionStatus.FAILED
            result.error = str(e)
            logger.error(f"UIA action {action.action_id} failed: {e}")

        finally:
            result.duration_ms = int((datetime.utcnow() - start_time).total_seconds() * 1000)
            audit.log_action(
                run_context.run_id, action.action_id, action.kind,
                action.observed_target_id, result.status,
                True, result.matches_expected, result.error, result.duration_ms
            )

        return result

    def _verify_expected_result(self, expected: ExpectedResult, observed: dict[str, Any]) -> bool:
        """Verify observed state matches expected result."""
        if expected.kind == "window_active":
            return observed.get("found", False) and observed.get("foreground") == expected.expected
        elif expected.kind == "text_found":
            return expected.expected in (observed.get("text") or "")
        elif expected.kind == "success":
            return observed.get("success", False)
        return True


class MockUIAAdapter(UIAAdapter):
    """Mock UIA adapter for deterministic testing."""

    def __init__(self):
        super().__init__()
        self._connected = True
        self._state = UIAState(
            foreground_window="Untitled - Notepad",
            target_window="Untitled - Notepad",
            connected=True
        )
        self._call_log: list[dict] = []

    def start(self, app_path: str | None = None, window_title: str | None = None) -> bool:
        self._call_log.append({"method": "start", "app_path": app_path, "window_title": window_title})
        return True

    def connect(self, process_id: int | None = None, window_title: str | None = None) -> bool:
        self._call_log.append({"method": "connect", "process_id": process_id, "window_title": window_title})
        return True

    def stop(self) -> None:
        self._call_log.append({"method": "stop"})

    def find_window(self, title_re: str) -> bool:
        self._call_log.append({"method": "find_window", "title_re": title_re})
        self._state.target_window = title_re
        return True

    def click(self, control_spec: dict[str, Any], verify: bool = True) -> bool:
        self._call_log.append({"method": "click", "control_spec": control_spec})
        return True

    def type_text(self, control_spec: dict[str, Any], text: str, verify: bool = True) -> bool:
        self._call_log.append({"method": "type_text", "control_spec": control_spec, "text": text})
        return True

    def get_text(self, control_spec: dict[str, Any]) -> str | None:
        self._call_log.append({"method": "get_text", "control_spec": control_spec})
        # Return mock text based on control
        if "edit" in str(control_spec).lower():
            return "Mock text content"
        return "Mock window text"

    def screenshot(self, path: str | Path) -> bool:
        self._call_log.append({"method": "screenshot", "path": str(path)})
        return True

    def wait_for_control(self, control_spec: dict[str, Any], timeout: int = 10) -> bool:
        self._call_log.append({"method": "wait_for_control", "control_spec": control_spec, "timeout": timeout})
        return True

    def get_call_log(self) -> list[dict]:
        return self._call_log.copy()

    def clear_call_log(self) -> None:
        self._call_log.clear()
