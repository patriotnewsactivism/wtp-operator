"""The command runner shared by the Windows companion and remote agent."""
from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from wtp_operator.core.models import ActionKind, ActionStatus, PlannerAction, RunContext
from wtp_operator.desktop_actions import DesktopAction, run_action
from wtp_operator.obs.adapter import OBSAdapter
from wtp_operator.windows_desktop import APPS, WindowNotFound, WindowsDesktop

EXAMPLES = (
    "I couldn't match that command. Try “free up RAM”, “open Notepad”, "
    "“open WordPress drafts”, “navigate to https://example.com”, or “OBS status”."
)
OBS_CUES = {
    "obs status": ActionKind.CMD_WHAT_ON_PROGRAM,
    "what is on program": ActionKind.CMD_WHAT_ON_PROGRAM,
    "preview hank solo": ActionKind.CMD_PREVIEW_HANK_SOLO,
    "preview hank's solo shot": ActionKind.CMD_PREVIEW_HANK_SOLO,
    "preview marcus": ActionKind.CMD_PREVIEW_MARCUS,
    "restore previous preview": ActionKind.CMD_RESTORE_PREVIEW,
}
LAUNCHES = {
    "open wordpress drafts": "news.drafts.open",
    "open drafts": "news.drafts.open",
    "open davinci resolve": "editor.resolve.open",
    "launch davinci resolve": "editor.resolve.open",
    "system status": "system.status",
}
WINDOW_STEPS = ("switch to", "minimize", "maximize")
LAUNCHED_WINDOWS = {"notepad": "Notepad", "calculator": "Calculator", "editor.resolve.open": "DaVinci Resolve"}


@dataclass(frozen=True)
class Step:
    kind: str
    value: str = ""
    expected: str = ""


def plan_steps(command: str) -> list[Step]:
    """Resolve the whole request before doing anything on the desktop."""
    if command.strip().lower().startswith("note ") and len(command) <= 2000:
        return [_parse_step(command.strip())]
    if not 1 <= len(command.strip()) <= 2000 or command.count('"') % 2:
        raise ValueError("Enter a command of up to 2,000 characters with balanced double quotes.")
    if _newsroom_command(command):
        return [Step("newsroom", command)]
    parts = re.split(r'(?i)(?:,?\s+(?:and\s+)?then\s+)(?=(?:[^"]*"[^"]*")*[^"]*$)', command)
    if len(parts) > 8:
        raise ValueError("Submit up to eight steps at a time.")
    return [_parse_step(part.strip()) for part in parts]


def _parse_step(part: str) -> Step:
    normalized = part.lower().removeprefix("please ").rstrip(".?")
    part = part[7:] if part.lower().startswith("please ") else part
    beta = re.fullmatch(
        r"(beta test|test|retest|fix|repair|show report for|report on) ([a-z0-9][a-z0-9_-]{0,63})(?:\.live)?",
        normalized,
    )
    if beta:
        actions = {
            "beta test": "live", "test": "live", "retest": "local", "fix": "repair",
            "repair": "repair", "show report for": "report", "report on": "report",
        }
        return Step("beta", beta[2], actions[beta[1]])
    if note := re.fullmatch(r"note (?:for )?([a-z0-9][a-z0-9_-]{0,63})[ :]+(.+)", part, re.I | re.S):
        return Step("note", note[1].lower(), note[2])
    if re.fullmatch(r"(?:check|show|report)(?: my)? (?:ram|memory)(?: usage)?", normalized):
        return Step("memory status")
    if re.fullmatch(
        r"(?:free|clean|clear)(?: up)?(?: some| my)? (?:ram|memory)"
        r"(?: by closing (?:any |all )?(?:unused |idle |inactive )?"
        r"(?:apps|programs|processes)(?: and (?:apps|programs|processes))?"
        r"(?: not (?:being used|used|in use))?)?"
        r"|close (?:any |all )?(?:unused|idle|inactive) (?:apps|programs|processes)",
        normalized,
    ):
        return Step("review RAM")
    if field := re.fullmatch(r'fill (?:field )?"([^"]+)" with "([^"]*)"', part, re.I):
        return Step("fill field", field[1], field[2])
    if button := re.fullmatch(r'click (?:button )?"([^"]+)" and verify "([^"]+)"', part, re.I):
        return Step("click and verify", button[1], button[2])
    if normalized in ("premiere status", "check premiere", "check premiere status"):
        return Step("premiere status")
    if normalized in OBS_CUES:
        return Step("obs", OBS_CUES[normalized].value)
    if normalized.startswith("preview scene ") and part[14:].strip('" '):
        return Step("scene", part[14:].strip('" '))
    if normalized in LAUNCHES:
        return Step("launch", LAUNCHES[normalized])
    if draft := re.fullmatch(r"open (?:wordpress )?draft (\d{1,18})", normalized):
        if int(draft[1]) > 0:
            return Step("draft", draft[1])
    for prefix in ("open ", "launch "):
        if normalized.startswith(prefix) and normalized[len(prefix):] in APPS:
            return Step("app", normalized[len(prefix):])
    if match := re.fullmatch(r"(switch to|focus|minimize|maximize)(?: window)? (.+)", part, re.I):
        operation = match[1].lower().replace("focus", "switch to")
        target = match[2].strip('" ')
        if target:
            return Step(operation, target)
    if match := re.fullmatch(r"(?:type|dictate) (.+)", part, re.I | re.S):
        return Step("text", match[1].removeprefix('"').removesuffix('"'))
    if match := re.fullmatch(r'(?:navigate to|open (?:website|web page)) "?([^"\s]+)"?', part, re.I):
        url = urlsplit(match[1])
        if url.scheme in ("https", "http") and url.hostname and not url.username and not url.password:
            return Step("browser", match[1])
    if _newsroom_command(part):
        return Step("newsroom", part)
    raise ValueError(EXAMPLES)


def _newsroom_command(command: str) -> bool:
    if "latest story" in command.casefold() or "latest reporting" in command.casefold():
        from wtp_operator.browser.desktop import news_query

        return bool(news_query(command))
    return False


class DesktopCommands:
    def __init__(self, desktop: WindowsDesktop | None = None, *, remote: bool = False):
        self.desktop = desktop or WindowsDesktop()
        self.remote = remote
        self.obs = None
        self.browser = None
        self.chrome = None

    async def close(self) -> None:
        for adapter, close in ((self.obs, "disconnect"), (self.browser, "stop"), (self.chrome, "close")):
            if adapter is not None:
                await getattr(adapter, close)()

    async def run(self, command, progress, approve, restore_focus=None) -> str:
        steps = plan_steps(command)
        previous = None
        for index, step in enumerate(steps, 1):
            if step.kind in WINDOW_STEPS and step.value.casefold() == "it" and previous:
                if previous.kind in ("app", "launch", "draft"):
                    hint = LAUNCHED_WINDOWS.get(previous.value)
                    if not hint:
                        raise RuntimeError("Name the window to operate after this launch.")
                    step = Step(step.kind, hint)
                elif previous.kind in WINDOW_STEPS:
                    step = Step(step.kind, previous.value)
            self.desktop.require_ready()
            await progress(f"Step {index} of {len(steps)} · {step.kind.capitalize()}")
            result = await self._step(step, progress, approve, restore_focus)
            await progress(result)
            previous = step
        return result

    async def _window(self, title: str) -> int | None:
        if title.casefold() in ("it", "current", "current window"):
            return self.desktop.foreground()
        for _ in range(24):
            try:
                return self.desktop.find_window(title)
            except WindowNotFound:
                await asyncio.sleep(0.125)
        raise RuntimeError("The requested window is unavailable.")

    async def _step(self, step: Step, progress, approve, restore_focus) -> str:
        kind, value = step.kind, step.value
        if kind == "premiere status":
            if self.remote:
                return "Check Premiere status from the local WTP Operator desktop."
            from wtp_operator.premiere_status import check_status
            return await asyncio.to_thread(check_status)
        if kind in ("beta", "note"):
            from wtp_operator import beta

            if kind == "note":
                return beta.add_note(value, step.expected)
            return await beta.run(value, step.expected, progress, approve)
        if kind in ("memory status", "review RAM"):
            from wtp_operator import memory_cleanup

            if kind == "memory status":
                return memory_cleanup.describe(memory_cleanup.available())
            return await memory_cleanup.cleanup(self.desktop, progress, approve)
        if kind in ("launch", "draft"):
            request = DesktopAction(
                target="windows", action="news.draft.open" if kind == "draft" else value,
                draft_id=int(value) if kind == "draft" else None,
            )
            if request.action.startswith("news.") and not await approve("Open the WordPress admin page?"):
                raise RuntimeError("Command stopped at the approval prompt.")
            self.desktop.require_ready()
            outcome = run_action(request)
            if outcome["status"] == "reachable":
                return "Windows agent is responding."
            return f"Launch requested for {outcome['target']}. Check the live desktop for readiness."
        if kind == "app":
            self.desktop.open_app(value)
            return f"Launch requested for {value}."
        if kind in WINDOW_STEPS:
            window = await self._window(value)
            if not window:
                raise RuntimeError("There is no active window.")
            title = self.desktop.title(window)
            self.desktop.change_window(kind, window)
            for _ in range(15):
                if self.desktop.window_changed(kind, window):
                    return f"Verified {kind} → {title or 'window'}."
                await asyncio.sleep(0.1)
            raise RuntimeError("Windows did not confirm the requested window state.")
        if kind == "text":
            window = self.desktop.foreground()
            if not window or not await approve(f"Type into {self.desktop.title(window) or 'the active window'}?"):
                raise RuntimeError("Command stopped at the approval prompt.")
            if restore_focus and self.desktop.foreground() != window:
                await restore_focus(window)
            if self.desktop.foreground() != window:
                raise RuntimeError("The active window changed during approval.")
            self.desktop.type_text(value)
            return "Text input sent. Check the active app for the result."
        if kind == "browser":
            if not await approve(f"Navigate to {urlsplit(value).hostname}?"):
                raise RuntimeError("Command stopped at the approval prompt.")
            self.desktop.require_ready()
            if self.browser is None:
                from wtp_operator.browser.adapter import BrowserAdapter

                browser = BrowserAdapter()
                root = Path(os.environ["LOCALAPPDATA"]) / "WTP_Operator"
                profile = root / ("RemoteChromium" if self.remote else "Chromium")
                browser.browser_config = browser.browser_config.model_copy(update={
                    "profile_dir": str(profile), "headless": False,
                })
                if not await browser.start():
                    await browser.stop()
                    raise RuntimeError("Install the Playwright Chromium browser to use web navigation.")
                self.browser = browser
            if not await self.browser.navigate(value):
                raise RuntimeError("The browser could not verify that the page loaded.")
            return "Browser verified that the page loaded."
        if kind in ("fill field", "click and verify"):
            if not self.browser or not self.browser.page:
                raise RuntimeError("Navigate to a page first.")
            page = self.browser.page
            location = page.url
            if kind == "click and verify":
                if not await approve(f"Click “{value}” on {urlsplit(location).hostname}?"):
                    raise RuntimeError("Command stopped at the approval prompt.")
                if page.url != location:
                    raise RuntimeError("The browser page changed during approval.")
            self.desktop.require_ready()
            try:
                if kind == "fill field":
                    await self.browser.fill_labeled_field(value, step.expected)
                    return f"Verified the new value for “{value}”."
                await self.browser.click_and_verify(value, step.expected)
            except RuntimeError:
                raise
            except Exception as exc:
                raise RuntimeError("The browser could not verify the requested change.") from exc
            return f"Verified “{step.expected}” appeared."
        if kind == "newsroom":
            if not await approve("Open the WTP News website and find the latest story?"):
                raise RuntimeError("Command stopped at the approval prompt.")
            self.desktop.require_ready()
            if self.chrome is None:
                from wtp_operator.browser.desktop import ChromeOperator

                profile = Path(os.environ["LOCALAPPDATA"]) / "WTP_Operator" / "RemoteChrome"
                self.chrome = ChromeOperator(profile if self.remote else None)
            return f"In view: {await self.chrome.execute(value)}"
        self.desktop.require_ready()
        if self.obs is None:
            self.obs = OBSAdapter()
        if not self.obs.connected and not await self.obs.connect():
            raise RuntimeError("Could not connect to OBS on the Studio PC.")
        if kind == "scene":
            if not await self.obs.set_preview_scene(value):
                raise RuntimeError("OBS did not verify the preview change.")
            return f"OBS preview verified: {value}."
        result = await self.obs.execute_action(PlannerAction(kind=ActionKind(value)), RunContext())
        observed = result.observed_state
        if result.status != ActionStatus.SUCCESS or not observed.get("success"):
            raise RuntimeError(result.error or "OBS did not verify the requested state.")
        if "program_scene" in observed:
            return f"OBS program: {observed['program_scene'] or 'unknown'} · Preview: {observed['preview_scene'] or 'off'}"
        return f"OBS preview verified: {observed['preview_scene']}."
