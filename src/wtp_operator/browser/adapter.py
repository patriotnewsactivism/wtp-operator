"""
Browser automation using Playwright.
Uses dedicated browser profile, never touches user's main profile.
Includes fixture site for testing.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any
from contextlib import asynccontextmanager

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


class BrowserState(BaseModel):
    """Browser state snapshot."""
    url: str = ""
    title: str = ""
    loaded: bool = False


class BrowserAdapter:
    """
    Playwright-based browser automation.
    Uses dedicated profile directory.
    Fixture site for testing without external dependencies.
    """

    def __init__(self):
        self.settings = get_settings()
        self.browser_config = self.settings.browser
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._state = BrowserState()

    async def start(self) -> bool:
        """Launch browser with dedicated profile."""
        try:
            from playwright.async_api import async_playwright

            self._playwright = await async_playwright().start()

            # Expand profile directory
            profile_dir = Path(os.path.expandvars(self.browser_config.profile_dir))
            profile_dir.mkdir(parents=True, exist_ok=True)

            self._browser = await self._playwright.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                headless=self.browser_config.headless,
                slow_mo=self.browser_config.slow_mo,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-first-run",
                    "--no-default-browser-check",
                ],
            )

            self._context = self._browser
            self._page = await self._context.new_page()
            logger.info(f"Browser started with profile: {profile_dir}")
            return True

        except Exception as e:
            logger.error(f"Failed to start browser: {e}")
            return False

    async def stop(self) -> None:
        """Close browser."""
        try:
            if self._context:
                await self._context.close()
            if self._playwright:
                await self._playwright.stop()
            self._browser = None
            self._context = None
            self._page = None
            logger.info("Browser stopped")
        except Exception as e:
            logger.error(f"Error stopping browser: {e}")

    @property
    def page(self):
        """Get current page."""
        return self._page

    @property
    def state(self) -> BrowserState:
        return self._state

    async def navigate(self, url: str, wait_until: str = "domcontentloaded") -> bool:
        """Navigate to URL."""
        if not self._page:
            raise RuntimeError("Browser not started")
        try:
            response = await self._page.goto(url, wait_until=wait_until, timeout=30000)
            self._state.url = self._page.url
            self._state.title = await self._page.title()
            self._state.loaded = True
            return response is not None and response.ok
        except Exception as e:
            logger.error(f"Navigation failed: {e}")
            return False

    async def click(self, selector: str, force: bool = False) -> bool:
        """Click element by selector."""
        if not self._page:
            raise RuntimeError("Browser not started")
        try:
            await self._page.click(selector, force=force, timeout=10000)
            return True
        except Exception as e:
            logger.error(f"Click failed: {e}")
            return False

    async def type_text(self, selector: str, text: str, delay: int = 50) -> bool:
        """Type text into element."""
        if not self._page:
            raise RuntimeError("Browser not started")
        try:
            await self._page.fill(selector, "", timeout=5000)
            await self._page.type(selector, text, delay=delay)
            return True
        except Exception as e:
            logger.error(f"Type failed: {e}")
            return False

    async def get_text(self, selector: str) -> str | None:
        """Get text content of element."""
        if not self._page:
            raise RuntimeError("Browser not started")
        try:
            element = await self._page.query_selector(selector)
            if element:
                return await element.inner_text()
            return None
        except Exception as e:
            logger.error(f"Get text failed: {e}")
            return None

    async def fill_labeled_field(self, label: str, text: str) -> None:
        """Fill one editable field and read back the resulting value."""
        if not self._page:
            raise RuntimeError("Navigate to a page first.")
        field = self._page.get_by_label(label, exact=True).and_(self._page.locator(
            "textarea, input[type=text], input:not([type]), input[type=search], input[type=email], input[type=url]"
        ))
        await field.fill(text, timeout=5000)
        if await field.input_value(timeout=2000) != text:
            raise RuntimeError("The browser did not retain the requested field value.")

    async def click_and_verify(self, label: str, expected_text: str) -> None:
        """Require the expected visible result to appear after a button click."""
        if not self._page:
            raise RuntimeError("Navigate to a page first.")
        expected = self._page.get_by_text(expected_text, exact=True)
        if await expected.is_visible():
            raise RuntimeError("The expected result is already visible.")
        await self._page.get_by_role("button", name=label, exact=True).click(timeout=5000)
        await expected.wait_for(state="visible", timeout=5000)

    async def screenshot(self, path: str | Path, full_page: bool = False) -> bool:
        """Take screenshot."""
        if not self._page:
            raise RuntimeError("Browser not started")
        try:
            await self._page.screenshot(path=str(path), full_page=full_page)
            return True
        except Exception as e:
            logger.error(f"Screenshot failed: {e}")
            return False

    async def wait_for_selector(self, selector: str, timeout: int = 10000) -> bool:
        """Wait for element to appear."""
        if not self._page:
            raise RuntimeError("Browser not started")
        try:
            await self._page.wait_for_selector(selector, timeout=timeout)
            return True
        except Exception as e:
            logger.error(f"Wait for selector failed: {e}")
            return False

    # ==================== Fixture Site ====================

    async def load_fixture(self) -> bool:
        """Load local fixture site for testing."""
        fixture_url = self.browser_config.fixture_url
        if not fixture_url:
            # Default to local fixture file
            fixture_path = Path(__file__).parent.parent / "fixtures" / "browser_fixture.html"
            if fixture_path.exists():
                fixture_url = fixture_path.as_uri()
            else:
                fixture_url = "about:blank"
        return await self.navigate(fixture_url)

    # ==================== Action Execution ====================

    async def execute_action(self, action: PlannerAction, run_context: RunContext) -> ActionResult:
        """Execute browser action and verify result."""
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
                if pc.kind == "browser_loaded":
                    if not self._state.loaded:
                        result.status = ActionStatus.BLOCKED
                        result.error = "Browser not loaded"
                        return result

            observed = {}

            if action.kind == ActionKind.BROWSER_NAVIGATE:
                url = action.arguments.get("url")
                if not url:
                    raise ValueError("url argument required")
                success = await self.navigate(url)
                observed = {"url": self._state.url, "title": self._state.title, "success": success}

            elif action.kind == ActionKind.BROWSER_CLICK:
                selector = action.arguments.get("selector")
                if not selector:
                    raise ValueError("selector argument required")
                success = await self.click(selector)
                observed = {"selector": selector, "success": success}

            elif action.kind == ActionKind.BROWSER_TYPE:
                selector = action.arguments.get("selector")
                text = action.arguments.get("text")
                if not selector or text is None:
                    raise ValueError("selector and text arguments required")
                success = await self.type_text(selector, text)
                observed = {"selector": selector, "text": text, "success": success}

            elif action.kind == ActionKind.BROWSER_GET_TEXT:
                selector = action.arguments.get("selector")
                if not selector:
                    raise ValueError("selector argument required")
                text = await self.get_text(selector)
                observed = {"selector": selector, "text": text, "success": text is not None}

            elif action.kind == ActionKind.BROWSER_SCREENSHOT:
                path = action.arguments.get("path")
                if not path:
                    raise ValueError("path argument required")
                success = await self.screenshot(path)
                observed = {"path": path, "success": success}

            else:
                raise ValueError(f"Unsupported browser action: {action.kind}")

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
            logger.error(f"Browser action {action.action_id} failed: {e}")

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
        if expected.kind == "navigation_complete":
            return observed.get("success", False) and expected.expected in observed.get("url", "")
        elif expected.kind == "text_found":
            return expected.expected in (observed.get("text") or "")
        elif expected.kind == "success":
            return observed.get("success", False)
        return True


class MockBrowserAdapter(BrowserAdapter):
    """Mock browser adapter for deterministic testing."""

    def __init__(self):
        super().__init__()
        self._connected = True
        self._state = BrowserState(url="file:///fixture.html", title="WTP Fixture", loaded=True)
        self._call_log: list[dict] = []

    async def start(self) -> bool:
        self._call_log.append({"method": "start"})
        return True

    async def stop(self) -> None:
        self._call_log.append({"method": "stop"})

    async def navigate(self, url: str, wait_until: str = "domcontentloaded") -> bool:
        self._call_log.append({"method": "navigate", "url": url})
        self._state.url = url
        self._state.title = f"Page: {url}"
        return True

    async def click(self, selector: str, force: bool = False) -> bool:
        self._call_log.append({"method": "click", "selector": selector})
        return True

    async def type_text(self, selector: str, text: str, delay: int = 50) -> bool:
        self._call_log.append({"method": "type", "selector": selector, "text": text})
        return True

    async def get_text(self, selector: str) -> str | None:
        self._call_log.append({"method": "get_text", "selector": selector})
        # Return fixture content based on selector
        fixture_texts = {
            "#headline": "WTP News - Holding Power Accountable",
            "#status": "Ready",
            "#article-title": "Test Article",
            ".button-primary": "Click Me",
        }
        return fixture_texts.get(selector, f"Text from {selector}")

    async def screenshot(self, path: str | Path, full_page: bool = False) -> bool:
        self._call_log.append({"method": "screenshot", "path": str(path)})
        return True

    def get_call_log(self) -> list[dict]:
        return self._call_log.copy()

    def clear_call_log(self) -> None:
        self._call_log.clear()
