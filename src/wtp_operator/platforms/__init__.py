"""
Cross-platform adapters for WTP Operator.
Windows (UIA), macOS (Accessibility), Linux (AT-SPI/Wayland).
"""
from __future__ import annotations

import abc
import asyncio
import platform
import shutil
from dataclasses import dataclass
from typing import Any, Optional

from wtp_operator.core.models import ActionKind, ActionResult, ActionStatus, ExpectedResult, PlannerAction, RunContext
from wtp_operator.core.audit import get_audit_logger
from wtp_operator.verification import StateVerifier, create_verifier


@dataclass
class PlatformInfo:
    """Information about the current platform."""
    system: str
    release: str
    version: str
    machine: str
    python_version: str
    has_display: bool
    display_server: Optional[str] = None  # "x11", "wayland", "quartz", "win32"
    accessibility_backend: Optional[str] = None  # "uia", "ax", "at-spi"


def detect_platform() -> PlatformInfo:
    """Detect current platform and capabilities."""
    import sys
    system = platform.system().lower()

    info = PlatformInfo(
        system=system,
        release=platform.release(),
        version=platform.version(),
        machine=platform.machine(),
        python_version=sys.version.split()[0],
        has_display=False,
    )

    if system == "windows":
        info.display_server = "win32"
        info.accessibility_backend = "uia"
        info.has_display = True  # Assume interactive session
    elif system == "darwin":
        info.display_server = "quartz"
        info.accessibility_backend = "ax"
        info.has_display = True
    elif system == "linux":
        # Detect display server
        import os
        if os.environ.get("WAYLAND_DISPLAY"):
            info.display_server = "wayland"
        elif os.environ.get("DISPLAY"):
            info.display_server = "x11"
        else:
            info.display_server = "headless"
        info.accessibility_backend = "at-spi"
        info.has_display = info.display_server != "headless"

    return info


class BaseDesktopAdapter(abc.ABC):
    """Abstract base for desktop automation adapters."""

    def __init__(self):
        self.verifier: Optional[StateVerifier] = None
        self._connected = False
        self._current_app = None
        self._current_window = None

    @abc.abstractmethod
    async def connect(self, app_name: Optional[str] = None) -> bool:
        """Connect to target application."""
        pass

    @abc.abstractmethod
    async def disconnect(self) -> None:
        """Disconnect from application."""
        pass

    @abc.abstractmethod
    async def execute_action(self, action: PlannerAction, run_context: RunContext) -> ActionResult:
        """Execute an action and return result."""
        pass

    @abc.abstractmethod
    async def get_state(self) -> dict[str, Any]:
        """Get current state snapshot."""
        pass

    @abc.abstractmethod
    def set_verifier(self, verifier: StateVerifier) -> None:
        """Set the state verifier for this adapter."""
        pass

    @property
    def connected(self) -> bool:
        return self._connected


class WindowsUIAAdapter(BaseDesktopAdapter):
    """Windows UI Automation adapter using pywinauto."""

    def __init__(self):
        super().__init__()
        self._app = None
        self._main_window = None
        self._backend = "uia"

    async def connect(self, app_name: Optional[str] = None) -> bool:
        try:
            import pywinauto
            from pywinauto import Application, Desktop

            if app_name:
                # Try to connect to existing
                try:
                    self._app = Application(backend=self._backend).connect(title_re=app_name)
                except Exception:
                    # Launch new
                    self._app = Application(backend=self._backend).start(app_name)
                    await asyncio.sleep(1)
            else:
                # Default to Notepad for testing
                self._app = Application(backend=self._backend).start("notepad.exe")
                await asyncio.sleep(1)

            # Get main window
            if app_name:
                self._main_window = self._app.window(title_re=app_name)
            else:
                self._main_window = self._app.window(title_re="Notepad")

            self._main_window.wait("visible ready", timeout=10)
            self._connected = True
            self._current_app = app_name or "notepad.exe"
            return True

        except Exception as e:
            print(f"Windows UIA connect failed: {e}")
            return False

    async def disconnect(self) -> None:
        try:
            if self._app:
                self._app.kill()
        except Exception:
            pass
        self._app = None
        self._main_window = None
        self._connected = False

    def set_verifier(self, verifier: StateVerifier) -> None:
        self.verifier = verifier

    async def execute_action(self, action: PlannerAction, run_context: RunContext) -> ActionResult:
        from datetime import datetime
        start_time = datetime.utcnow()
        audit = get_audit_logger()

        result = ActionResult(
            action_id=action.action_id,
            run_id=run_context.run_id,
            status=ActionStatus.EXECUTING,
        )

        try:
            if not self._main_window:
                raise RuntimeError("Not connected to any window")

            # Ensure window is foreground
            self._main_window.set_focus()
            await asyncio.sleep(0.2)

            observed = {}

            if action.kind == ActionKind.UIA_FIND_WINDOW:
                title = action.arguments.get("title", "")
                # In real implementation, use Desktop to find
                found = self._main_window.exists()
                observed = {"title": title, "found": found}

            elif action.kind == ActionKind.UIA_CLICK:
                control_spec = action.arguments.get("control", {})
                control = self._main_window.child_window(**control_spec)
                if control.exists():
                    control.click_input()
                    observed = {"control": control_spec, "success": True}
                else:
                    observed = {"control": control_spec, "success": False, "error": "Control not found"}

            elif action.kind == ActionKind.UIA_TYPE:
                control_spec = action.arguments.get("control", {})
                text = action.arguments.get("text", "")
                control = self._main_window.child_window(**control_spec)
                if control.exists():
                    control.set_edit_text(text)
                    observed = {"control": control_spec, "text": text, "success": True}
                else:
                    observed = {"control": control_spec, "success": False, "error": "Control not found"}

            elif action.kind == ActionKind.UIA_GET_TEXT:
                control_spec = action.arguments.get("control", {})
                control = self._main_window.child_window(**control_spec)
                if control.exists():
                    observed = {"control": control_spec, "text": control.window_text(), "success": True}
                else:
                    observed = {"control": control_spec, "success": False, "error": "Control not found"}

            elif action.kind == ActionKind.UIA_SCREENSHOT:
                path = action.arguments.get("path", "screenshot.png")
                from PIL import ImageGrab
                rect = self._main_window.rectangle()
                img = ImageGrab.grab(bbox=(rect.left, rect.top, rect.right, rect.bottom))
                img.save(path)
                observed = {"path": path, "success": True}

            else:
                raise ValueError(f"Unsupported UIA action: {action.kind}")

            result.observed_state = observed
            result.status = ActionStatus.SUCCESS

            # Verify if verifier available
            if self.verifier and action.expected_result:
                verification = await self.verifier.verify(
                    action.kind, action.expected_result,
                    {"action_id": action.action_id, "target": action.observed_target_id, "arguments": action.arguments}
                )
                result.verification = verification
                if verification.overall.value in ("mismatch", "no_change", "error", "stale"):
                    result.status = ActionStatus.FAILED
                    result.error = f"Verification failed: {verification.overall.value}"

        except Exception as e:
            result.status = ActionStatus.FAILED
            result.error = str(e)

        finally:
            result.duration_ms = int((datetime.utcnow() - start_time).total_seconds() * 1000)
            audit.log_action(
                run_context.run_id, action.action_id, action.kind,
                action.observed_target_id, result.status,
                True, result.status == ActionStatus.SUCCESS, result.error, result.duration_ms
            )

        return result

    async def get_state(self) -> dict[str, Any]:
        return {
            "connected": self._connected,
            "app": self._current_app,
            "window_title": self._main_window.window_text() if self._main_window else None,
        }


class MacAccessibilityAdapter(BaseDesktopAdapter):
    """macOS Accessibility adapter - placeholder for Apple Accessibility API."""

    def __init__(self):
        super().__init__()
        self._ax_app = None

    async def connect(self, app_name: Optional[str] = None) -> bool:
        # Would use pyatom or similar for Apple Accessibility
        # For now, return False indicating not implemented
        print("macOS Accessibility adapter not yet implemented")
        return False

    async def disconnect(self) -> None:
        pass

    def set_verifier(self, verifier: StateVerifier) -> None:
        self.verifier = verifier

    async def execute_action(self, action: PlannerAction, run_context: RunContext) -> ActionResult:
        from datetime import datetime
        result = ActionResult(
            action_id=action.action_id,
            run_id=run_context.run_id,
            status=ActionStatus.FAILED,
            error="macOS adapter not implemented",
        )
        return result

    async def get_state(self) -> dict[str, Any]:
        return {"connected": False, "platform": "macos"}


class LinuxATSPIAdapter(BaseDesktopAdapter):
    """Linux AT-SPI adapter for Wayland/X11 - placeholder."""

    def __init__(self):
        super().__init__()
        self._atspi_app = None

    async def connect(self, app_name: Optional[str] = None) -> bool:
        # Would use dogtail or AT-SPI directly
        # For now, return False indicating not implemented
        print("Linux AT-SPI adapter not yet implemented")
        return False

    async def disconnect(self) -> None:
        pass

    def set_verifier(self, verifier: StateVerifier) -> None:
        self.verifier = verifier

    async def execute_action(self, action: PlannerAction, run_context: RunContext) -> ActionResult:
        from datetime import datetime
        result = ActionResult(
            action_id=action.action_id,
            run_id=run_context.run_id,
            status=ActionStatus.FAILED,
            error="Linux AT-SPI adapter not implemented",
        )
        return result

    async def get_state(self) -> dict[str, Any]:
        return {"connected": False, "platform": "linux"}


class HeadlessAdapter(BaseDesktopAdapter):
    """Headless adapter for server environments - uses APIs only."""

    def __init__(self):
        super().__init__()

    async def connect(self, app_name: Optional[str] = None) -> bool:
        self._connected = True
        return True

    async def disconnect(self) -> None:
        self._connected = False

    def set_verifier(self, verifier: StateVerifier) -> None:
        self.verifier = verifier

    async def execute_action(self, action: PlannerAction, run_context: RunContext) -> ActionResult:
        from datetime import datetime
        result = ActionResult(
            action_id=action.action_id,
            run_id=run_context.run_id,
            status=ActionStatus.FAILED,
            error="Headless adapter only supports API actions",
        )
        return result

    async def get_state(self) -> dict[str, Any]:
        return {"connected": True, "platform": "headless"}


def create_desktop_adapter() -> BaseDesktopAdapter:
    """Factory to create the appropriate desktop adapter for the current platform."""
    info = detect_platform()

    if info.system == "windows":
        return WindowsUIAAdapter()
    elif info.system == "darwin":
        return MacAccessibilityAdapter()
    elif info.system == "linux":
        if info.has_display:
            return LinuxATSPIAdapter()
        else:
            return HeadlessAdapter()
    else:
        return HeadlessAdapter()


# Platform detection for diagnostics
def get_platform_diagnostics() -> dict[str, Any]:
    """Get detailed platform diagnostics for doctor command."""
    info = detect_platform()

    diagnostics = {
        "platform": {
            "system": info.system,
            "release": info.release,
            "version": info.version,
            "machine": info.machine,
            "python_version": info.python_version,
        },
        "display": {
            "has_display": info.has_display,
            "display_server": info.display_server,
        },
        "accessibility": {
            "backend": info.accessibility_backend,
        },
        "dependencies": {},
    }

    # Check key dependencies
    deps = {
        "pywinauto": "Windows UIA",
        "playwright": "Browser automation",
        "obs-websocket-py": "OBS WebSocket",
        "dogtail": "Linux AT-SPI",
        "pyatom": "macOS Accessibility",
        "atspi": "Linux AT-SPI (system)",
    }

    for dep, desc in deps.items():
        try:
            __import__(dep.replace("-", "_"))
            diagnostics["dependencies"][dep] = {"available": True, "description": desc}
        except ImportError:
            diagnostics["dependencies"][dep] = {"available": False, "description": desc}

    # Platform-specific checks
    if info.system == "windows":
        diagnostics["windows"] = _check_windows_permissions()
    elif info.system == "darwin":
        diagnostics["macos"] = _check_macos_permissions()
    elif info.system == "linux":
        diagnostics["linux"] = _check_linux_permissions(info.display_server)

    return diagnostics


def _check_windows_permissions() -> dict[str, Any]:
    """Check Windows-specific permissions and capabilities."""
    checks = {}
    try:
        import pywinauto
        checks["pywinauto"] = {"ok": True, "version": pywinauto.__version__}
    except Exception as e:
        checks["pywinauto"] = {"ok": False, "error": str(e)}

    # Check if running in interactive session
    import os
    checks["interactive_session"] = {"ok": "USERPROFILE" in os.environ}

    return checks


def _check_macos_permissions() -> dict[str, Any]:
    """Check macOS Accessibility permissions."""
    checks = {}
    # Would check TCC database for accessibility permissions
    checks["accessibility_permission"] = {"ok": False, "note": "Check System Settings > Privacy & Security > Accessibility"}
    checks["screen_recording_permission"] = {"ok": False, "note": "Needed for visual fallback only"}
    return checks


def _check_linux_permissions(display_server: Optional[str]) -> dict[str, Any]:
    """Check Linux AT-SPI/Wayland permissions."""
    checks = {}
    checks["display_server"] = {"value": display_server}
    checks["at_spi_bus"] = {"ok": False, "note": "Check AT-SPI registry and dbus"}
    checks["wayland_portal"] = {"ok": False, "note": "Check xdg-desktop-portal for Wayland"}
    return checks