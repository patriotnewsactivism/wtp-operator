"""
Doctor Command - Diagnostics and first-launch verification for WTP Operator.
Reports exactly what works, what's missing, and how to fix it.
"""
from __future__ import annotations

import asyncio
import json
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from wtp_operator.core.config import get_settings, load_config
from wtp_operator.platforms import get_platform_diagnostics, detect_platform
from wtp_operator.obs.adapter import MockOBSAdapter
from wtp_operator.browser.adapter import MockBrowserAdapter
from wtp_operator.uia.adapter import MockUIAAdapter


@dataclass
class HealthCheck:
    """Single health check result."""
    name: str
    category: str  # "core", "obs", "browser", "uia", "platform", "permissions", "config"
    status: str  # "ok", "warning", "error", "skip"
    message: str
    fix_hint: Optional[str] = None
    details: dict = field(default_factory=dict)


class Doctor:
    """Comprehensive diagnostics for WTP Operator."""

    def __init__(self):
        self.settings = get_settings()
        self.checks: list[HealthCheck] = []

    def add_check(self, name: str, category: str, status: str, message: str,
                  fix_hint: Optional[str] = None, details: dict = None) -> None:
        """Add a health check result."""
        self.checks.append(HealthCheck(
            name=name,
            category=category,
            status=status,
            message=message,
            fix_hint=fix_hint,
            details=details or {},
        ))

    async def run_all_checks(self, verbose: bool = False) -> dict[str, Any]:
        """Run all diagnostic checks."""
        self.checks = []

        # Core environment
        await self._check_python()
        await self._check_venv()
        await self._check_dependencies()

        # Platform
        await self._check_platform()

        # Configuration
        await self._check_config()

        # Adapters (mock mode)
        await self._check_mock_adapters()

        # Real adapters (if not demo mode)
        if not self.settings.app.demo_mode:
            await self._check_real_obs()
            await self._check_real_browser()
            await self._check_real_uia()

        # Permissions
        await self._check_permissions()

        # Workspace
        await self._check_workspace()

        # Summary
        return self._generate_report(verbose)

    async def _check_python(self) -> None:
        """Check Python version."""
        version = sys.version_info
        if version.major >= 3 and version.minor >= 12:
            self.add_check("python_version", "core", "ok",
                          f"Python {version.major}.{version.minor}.{version.micro} (>=3.12 required)")
        else:
            self.add_check("python_version", "core", "error",
                          f"Python {version.major}.{version.minor}.{version.micro} - need 3.12+",
                          fix_hint="Install Python 3.12+ from python.org")

    async def _check_venv(self) -> None:
        """Check virtual environment."""
        in_venv = hasattr(sys, 'real_prefix') or (hasattr(sys, 'base_prefix') and sys.base_prefix != sys.prefix)
        if in_venv:
            self.add_check("virtual_env", "core", "ok",
                          f"Running in virtual environment: {sys.prefix}")
        else:
            self.add_check("virtual_env", "core", "warning",
                          "Not in a virtual environment",
                          fix_hint="Run: python -m venv .venv && source .venv/bin/activate")

    async def _check_dependencies(self) -> None:
        """Check core dependencies."""
        required = {
            "obswebsocket": "obs-websocket-py",
            "pydantic": "pydantic",
            "pydantic_settings": "pydantic-settings",
            "click": "click",
            "rich": "rich",
            "loguru": "loguru",
            "httpx": "httpx",
            "yaml": "pyyaml",
            "dotenv": "python-dotenv",
        }
        if sys.platform == "win32":
            required["playwright"] = "playwright"
            required["pywinauto"] = "pywinauto"

        for module, package in required.items():
            try:
                __import__(module)
                self.add_check(f"dep_{module}", "core", "ok", f"{package} installed")
            except ImportError:
                self.add_check(f"dep_{module}", "core", "error",
                              f"{package} not installed",
                              fix_hint=f"pip install {package}")

        # Optional dependencies
        optional = {
            "whisper_cpp_python": "whisper-cpp-python",
            "sounddevice": "sounddevice",
            "numpy": "numpy",
            "dogtail": "dogtail (Linux AT-SPI)",
            "atspi": "atspi (Linux AT-SPI system)",
        }

        for module, package in optional.items():
            try:
                __import__(module)
                self.add_check(f"dep_{module}", "core", "ok", f"{package} installed (optional)")
            except ImportError:
                self.add_check(f"dep_{module}", "core", "skip", f"{package} not installed (optional)")

    async def _check_platform(self) -> None:
        """Check platform capabilities."""
        diag = get_platform_diagnostics()

        self.add_check("platform", "platform", "ok",
                      f"Running on {diag['platform']['system']} {diag['platform']['release']} ({diag['platform']['machine']})")

        self.add_check("display_server", "platform", "ok" if diag['display']['has_display'] else "warning",
                      f"Display server: {diag['display']['display_server']}",
                      fix_hint="Ensure running in interactive desktop session" if not diag['display']['has_display'] else None)

        self.add_check("accessibility_backend", "platform", "ok",
                      f"Accessibility backend: {diag['accessibility']['backend']}")

        # Check platform-specific dependencies
        for dep, info in diag.get('dependencies', {}).items():
            status = "ok" if info['available'] else "warning"
            self.add_check(f"platform_dep_{dep}", "platform", status,
                          f"{info['description']}: {'available' if info['available'] else 'missing'}")

    async def _check_config(self) -> None:
        """Check configuration."""
        config_path = os.environ.get("WTP_CONFIG_PATH")
        if config_path and Path(config_path).exists():
            self.add_check("config_file", "config", "ok", f"Config loaded from {config_path}")
        else:
            self.add_check("config_file", "config", "warning",
                          "No config file found, using defaults",
                          fix_hint="Copy config/config.yaml.example to config/config.yaml and adjust")

        # Check scene mapping
        mapping = self.settings.scene_mapping.mapping
        if mapping:
            self.add_check("scene_mapping", "config", "ok",
                          f"Scene mapping configured: {len(mapping)} entries")
        else:
            self.add_check("scene_mapping", "config", "warning",
                          "No scene mapping configured",
                          fix_hint="Add scene_mapping.mapping entries in config.yaml")

        # Check planner config
        if self.settings.planner.provider == "openai-compatible":
            if self.settings.planner.endpoint:
                self.add_check("planner_endpoint", "config", "ok",
                              f"Planner endpoint: {self.settings.planner.endpoint}")
            else:
                self.add_check("planner_endpoint", "config", "error",
                              "OpenAI-compatible planner selected but no endpoint configured",
                              fix_hint="Set planner.endpoint in config or WTP_PLANNER_ENDPOINT env var")
            if self.settings.planner.api_key or os.environ.get("WTP_PLANNER_API_KEY"):
                self.add_check("planner_api_key", "config", "ok", "API key configured")
            else:
                self.add_check("planner_api_key", "config", "warning",
                              "No API key for planner",
                              fix_hint="Set WTP_PLANNER_API_KEY env var")

    async def _check_mock_adapters(self) -> None:
        """Verify mock adapters work (always available)."""
        # Mock OBS
        try:
            obs = MockOBSAdapter()
            await obs.connect()
            scenes = await obs.get_scene_list()
            await obs.disconnect()
            self.add_check("mock_obs", "obs", "ok", f"Mock OBS working: {len(scenes)} scenes")
        except Exception as e:
            self.add_check("mock_obs", "obs", "error", f"Mock OBS failed: {e}")

        # Mock Browser
        try:
            browser = MockBrowserAdapter()
            await browser.start()
            text = await browser.get_text("#headline")
            await browser.stop()
            self.add_check("mock_browser", "browser", "ok", f"Mock Browser working: extracted '{text[:30]}...'")
        except Exception as e:
            self.add_check("mock_browser", "browser", "error", f"Mock Browser failed: {e}")

        # Mock UIA
        try:
            uia = MockUIAAdapter()
            uia.start()
            text = uia.get_text({"control_type": "Edit"})
            uia.stop()
            self.add_check("mock_uia", "uia", "ok", f"Mock UIA working: extracted '{text[:30]}...'")
        except Exception as e:
            self.add_check("mock_uia", "uia", "error", f"Mock UIA failed: {e}")

    async def _check_real_obs(self) -> None:
        """Check real OBS connection."""
        from wtp_operator.obs.adapter import OBSAdapter

        try:
            obs = OBSAdapter(
                host=self.settings.obs.host,
                port=self.settings.obs.port,
                password=self.settings.obs.password or os.environ.get("WTP_OBS_PASSWORD", "")
            )
            connected = await obs.connect()
            if connected:
                scenes = await obs.get_scene_list()
                studio_mode = await obs.get_studio_mode()
                await obs.disconnect()
                self.add_check("real_obs", "obs", "ok",
                              f"OBS connected: {len(scenes)} scenes, Studio Mode: {studio_mode}")
            else:
                self.add_check("real_obs", "obs", "error",
                              f"Cannot connect to OBS at {self.settings.obs.host}:{self.settings.obs.port}",
                              fix_hint="Ensure OBS is running with WebSocket server enabled on correct port")
        except Exception as e:
            self.add_check("real_obs", "obs", "error", f"OBS connection failed: {e}")

    async def _check_real_browser(self) -> None:
        """Check real browser (Playwright)."""
        from wtp_operator.browser.adapter import BrowserAdapter

        try:
            browser = BrowserAdapter()
            started = await browser.start()
            if started:
                await browser.load_fixture()
                text = await browser.get_text("#headline")
                await browser.stop()
                self.add_check("real_browser", "browser", "ok",
                              f"Playwright working: extracted '{text[:30]}...'")
            else:
                self.add_check("real_browser", "browser", "error", "Playwright failed to start",
                              fix_hint="Run: playwright install chromium")
        except Exception as e:
            self.add_check("real_browser", "browser", "error", f"Browser failed: {e}")

    async def _check_real_uia(self) -> None:
        """Check real UIA (platform-specific)."""
        from wtp_operator.platforms import create_desktop_adapter

        adapter = create_desktop_adapter()
        info = detect_platform()

        if info.system == "windows":
            try:
                connected = await adapter.connect("notepad")
                if connected:
                    state = await adapter.get_state()
                    await adapter.disconnect()
                    self.add_check("real_uia", "uia", "ok",
                                  f"Windows UIA working: connected to {state.get('app')}")
                else:
                    self.add_check("real_uia", "uia", "error", "Windows UIA failed to connect")
            except Exception as e:
                self.add_check("real_uia", "uia", "error", f"Windows UIA error: {e}")
        elif info.system == "darwin":
            self.add_check("real_uia", "uia", "skip", "macOS Accessibility adapter not implemented")
        elif info.system == "linux":
            self.add_check("real_uia", "uia", "skip", "Linux AT-SPI adapter not implemented")
        else:
            self.add_check("real_uia", "uia", "skip", "Headless environment")

    async def _check_permissions(self) -> None:
        """Check platform-specific permissions."""
        info = detect_platform()

        if info.system == "windows":
            # Check if running as admin (not recommended)
            try:
                import ctypes
                is_admin = ctypes.windll.shell32.IsUserAnAdmin()
                if is_admin:
                    self.add_check("windows_admin", "permissions", "warning",
                                  "Running as Administrator (not recommended)",
                                  fix_hint="Run as standard user in interactive session")
                else:
                    self.add_check("windows_admin", "permissions", "ok",
                                  "Running as standard user")
            except Exception:
                self.add_check("windows_admin", "permissions", "skip", "Could not check admin status")

        elif info.system == "darwin":
            # Check TCC accessibility permissions
            self.add_check("macos_accessibility", "permissions", "warning",
                          "Check System Settings > Privacy & Security > Accessibility",
                          fix_hint="Add Terminal/your app to Accessibility list")

        elif info.system == "linux":
            if info.display_server == "wayland":
                # Check for xdg-desktop-portal
                portal = shutil.which("xdg-desktop-portal")
                if portal:
                    self.add_check("wayland_portal", "permissions", "ok",
                                  f"xdg-desktop-portal found: {portal}")
                else:
                    self.add_check("wayland_portal", "permissions", "error",
                                  "xdg-desktop-portal not found (needed for Wayland)",
                                  fix_hint="Install xdg-desktop-portal and xdg-desktop-portal-gtk/kde")
            elif info.display_server == "x11":
                self.add_check("x11_display", "permissions", "ok", "X11 display available")

    async def _check_workspace(self) -> None:
        """Check workspace directories and files."""
        dirs = [
            (self.settings.app.audit_log_dir, "Audit logs"),
            (self.settings.browser.profile_dir, "Browser profile"),
            (self.settings.security.project_root, "Project root"),
            (self.settings.benchmarks.results_dir, "Benchmarks"),
        ]

        for path, desc in dirs:
            if path:
                p = Path(path)
                if p.exists():
                    self.add_check(f"workspace_{p.name}", "workspace", "ok",
                                  f"{desc}: {path}")
                else:
                    self.add_check(f"workspace_{p.name}", "workspace", "warning",
                                  f"{desc} directory missing: {path}",
                                  fix_hint=f"mkdir -p {path}")

        # Check fixture files
        fixture_path = Path(__file__).parent.parent / "fixtures" / "browser_fixture.html"
        if fixture_path.exists():
            self.add_check("browser_fixture", "workspace", "ok",
                          f"Browser fixture: {fixture_path}")
        else:
            self.add_check("browser_fixture", "workspace", "warning",
                          "Browser fixture not found",
                          fix_hint="Run from project root or check src/wtp_operator/fixtures/")

    def _generate_report(self, verbose: bool) -> dict[str, Any]:
        """Generate final diagnostic report."""
        categories = {}
        for check in self.checks:
            if check.category not in categories:
                categories[check.category] = {"ok": 0, "warning": 0, "error": 0, "skip": 0}
            categories[check.category][check.status] += 1

        # Overall status
        total_errors = sum(c.get("error", 0) for c in categories.values())
        total_warnings = sum(c.get("warning", 0) for c in categories.values())
        total_ok = sum(c.get("ok", 0) for c in categories.values())

        if total_errors > 0:
            overall = "error"
        elif total_warnings > 0:
            overall = "warning"
        else:
            overall = "ok"

        report = {
            "timestamp": datetime.utcnow().isoformat(),
            "overall": overall,
            "summary": {
                "ok": total_ok,
                "warning": total_warnings,
                "error": total_errors,
                "total": len(self.checks),
            },
            "categories": categories,
            "checks": [
                {
                    "name": c.name,
                    "category": c.category,
                    "status": c.status,
                    "message": c.message,
                    "fix_hint": c.fix_hint,
                    "details": c.details,
                }
                for c in self.checks
            ],
        }

        return report

    def print_report(self, report: dict[str, Any], verbose: bool = False) -> None:
        """Print human-readable report."""
        print("\n" + "=" * 60)
        print("WTP Operator Doctor Report")
        print("=" * 60)
        print(f"Overall: {report['overall'].upper()}")
        print(f"Checks: {report['summary']['ok']} OK, {report['summary']['warning']} Warning, {report['summary']['error']} Error")
        print()

        for check in report["checks"]:
            status_icon = {"ok": "✓", "warning": "⚠", "error": "✗", "skip": "○"}.get(check["status"], "?")
            print(f"  {status_icon} [{check['category']}] {check['name']}: {check['message']}")
            if check["fix_hint"] and (verbose or check["status"] in ("error", "warning")):
                print(f"       Fix: {check['fix_hint']}")

        print()
        if report["overall"] == "ok":
            print("All checks passed! WTP Operator is ready to use.")
        elif report["overall"] == "warning":
            print("Some warnings - core functionality should work but some features may be limited.")
        else:
            print("Errors found - fix the issues above before using WTP Operator.")


async def run_doctor(verbose: bool = False, json_output: bool = False) -> int:
    """Main entry point for doctor command."""
    # Load config
    load_config()

    doctor = Doctor()
    report = await doctor.run_all_checks(verbose)

    if json_output:
        print(json.dumps(report, indent=2))
    else:
        doctor.print_report(report, verbose)

    # Exit code based on overall status
    if report["overall"] == "error":
        return 1
    elif report["overall"] == "warning":
        return 0  # Warnings don't block usage
    return 0


if __name__ == "__main__":
    import sys
    verbose = "--verbose" in sys.argv or "-v" in sys.argv
    json_output = "--json" in sys.argv
    sys.exit(asyncio.run(run_doctor(verbose, json_output)))
