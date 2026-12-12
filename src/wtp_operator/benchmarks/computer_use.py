"""Compare verified WTP workflows with Claude Computer Use on a synthetic page."""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from time import perf_counter

import httpx

from wtp_operator.browser.adapter import BrowserAdapter
from wtp_operator.desktop_control import DesktopCommands, plan_steps

TOOLSET = "computer_toolset_20260801"
WIDTH, HEIGHT = 1100, 800
DISABLED = (
    "zoom", "right_click", "middle_click", "double_click", "triple_click", "left_click_drag",
    "mouse_move", "left_mouse_down", "left_mouse_up", "cursor_position", "hold_key",
)
KEYS = {"Tab", "Return", "Escape", "BackSpace", "Delete", "ctrl+a", "Up", "Down"}
KEY_NAMES = {
    "Return": "Enter", "BackSpace": "Backspace", "ctrl+a": "Control+a",
    "Up": "ArrowUp", "Down": "ArrowDown",
}


@dataclass(frozen=True)
class Case:
    name: str
    command: str
    selector: str
    expected: str


CASES = (
    Case("enter headline", 'fill "Headline:" with "Studio rehearsal"', "#input-headline", "Studio rehearsal"),
    Case(
        "submit draft",
        'fill "Headline:" with "WTP rehearsal" then fill "Body Text:" with "Studio ready" '
        'then click "Submit Form" and verify "Submitted: Headline: WTP rehearsal Body: Studio ready"',
        "#form-output", "Submitted:\nHeadline: WTP rehearsal\nBody: Studio ready",
    ),
    Case("open dialog", 'click "Open Modal" and verify "Confirm Action"', "#modal-overlay h3", "Confirm Action"),
)


class FixtureDesktop:
    """The benchmark uses a synthetic Chromium page in place of the desktop."""

    def require_ready(self) -> None:
        pass


class FixtureInput:
    """Implement screen and input tools against one network-isolated browser page."""

    def __init__(self, page):
        self.page = page
        self.cursor = (WIDTH // 2, HEIGHT // 2)

    async def action(self, name: str, arguments: dict):
        if name == "screenshot":
            png = await self.page.screenshot()
            return [{"type": "image", "source": {
                "type": "base64", "media_type": "image/png", "data": base64.b64encode(png).decode(),
            }}]
        if name in ("scroll", "left_click"):
            x, y = arguments.get("coordinate", self.cursor)
            if not 0 <= x < WIDTH or not 0 <= y < HEIGHT or arguments.get("text"):
                raise ValueError("Input must stay inside the fixture viewport without modifiers.")
            self.cursor = x, y
            if name == "left_click":
                await self.page.mouse.click(x, y)
            else:
                delta = max(1, min(10, int(arguments["scroll_amount"]))) * 120
                directions = {"up": (0, -delta), "down": (0, delta), "left": (-delta, 0), "right": (delta, 0)}
                await self.page.mouse.move(x, y)
                await self.page.mouse.wheel(*directions[arguments["scroll_direction"]])
        elif name == "type":
            await self.page.keyboard.insert_text(arguments["text"][:2000])
        elif name == "key" and arguments.get("text") in KEYS:
            key = arguments["text"]
            for _ in range(max(1, min(10, int(arguments.get("repeat", 1))))):
                await self.page.keyboard.press(KEY_NAMES.get(key, key))
        elif name == "wait":
            await asyncio.sleep(max(0, min(2, float(arguments["duration"]))))
        else:
            raise ValueError("This input is unavailable in the fixture.")
        return "OK"


async def run_claude(api, model: str, case: Case, page, counts: dict) -> None:
    fixtures = FixtureInput(page)
    messages = [{"role": "user", "content": case.command}]
    tools = [{"type": TOOLSET, "configs": {name: {"enabled": False} for name in DISABLED}}]
    for _ in range(16):
        response = await api.post("/v1/messages", json={
            "model": model, "max_tokens": 2048, "tools": tools, "messages": messages,
            "system": "Use the computer tools to operate the synthetic browser fixture. Start with a screenshot.",
        })
        response.raise_for_status()
        body = response.json()
        usage = body["usage"]
        for key in ("input_tokens", "output_tokens"):
            counts[key] += usage[key]
        messages.append({"role": "assistant", "content": body["content"]})
        results = []
        failed = False
        for action in body["content"]:
            if action["type"] != "tool_use" or action.get("toolset_name") != "computer":
                continue
            counts["actions"] += 1
            answer = {"type": "tool_result", "tool_use_id": action["id"], "toolset_name": "computer"}
            if failed:
                answer.update(is_error=True, content="Not executed: an earlier computer action in this turn failed.")
            else:
                try:
                    answer["content"] = await fixtures.action(action["name"], action["input"])
                except (RuntimeError, ValueError, KeyError, TypeError):
                    answer.update(is_error=True, content="The input could not be applied to the fixture.")
                    failed = True
            results.append(answer)
        if not results:
            return
        messages.append({"role": "user", "content": results})
    raise RuntimeError("Claude reached the benchmark turn limit.")


async def run_wtp(case: Case, page, counts: dict) -> None:
    commands = DesktopCommands(FixtureDesktop())
    commands.browser = BrowserAdapter()
    commands.browser._page = page

    async def progress(_message):
        pass

    async def approve(_question):
        counts["approvals"] += 1
        return True

    counts["actions"] = len(plan_steps(case.command))
    await commands.run(case.command, progress, approve)


async def benchmark(browser, name: str, case: Case, api=None, model: str | None = None) -> dict:
    context = await browser.new_context(viewport={"width": WIDTH, "height": HEIGHT}, service_workers="block")
    try:
        await context.route("**/*", lambda route: route.abort())
        page = await context.new_page()
        fixture = Path(__file__).resolve().parents[1] / "fixtures" / "browser_fixture.html"
        await page.set_content(fixture.read_text(encoding="utf-8"))
        counts = {"actions": 0, "approvals": 0, "input_tokens": 0, "output_tokens": 0}
        start = perf_counter()
        error = None
        try:
            async with asyncio.timeout(120):
                if api:
                    await run_claude(api, model, case, page, counts)
                else:
                    await run_wtp(case, page, counts)
        except httpx.HTTPStatusError as exc:
            error = f"Claude API returned HTTP {exc.response.status_code}"
        except httpx.RequestError:
            error = "Claude API connection failed"
        except (RuntimeError, TimeoutError) as exc:
            error = type(exc).__name__
        target = page.locator(case.selector)
        observed = await target.evaluate("(node) => 'value' in node ? node.value : node.textContent")
        verified = await target.is_visible() and observed == case.expected and error is None
        return {
            "agent": name, "task": case.name, "verified": verified,
            "seconds": round(perf_counter() - start, 3), "error": error, **counts,
        }
    finally:
        await context.close()


def compare(pairs: list[tuple[dict, dict]]) -> dict:
    infrastructure_error = any(
        reference["error"] and reference["error"].startswith("Claude API")
        for _, reference in pairs
    )
    wtp_verified = sum(wtp["verified"] for wtp, _ in pairs)
    claude_verified = sum(reference["verified"] for _, reference in pairs)
    common = [(wtp, reference) for wtp, reference in pairs if wtp["verified"] and reference["verified"]]
    wtp_median = median(wtp["seconds"] for wtp, _ in common) if common else None
    claude_median = median(reference["seconds"] for _, reference in common) if common else None
    regression = any(reference["verified"] and not wtp["verified"] for wtp, reference in pairs)
    faster = bool(common and wtp_median < claude_median * 0.9)
    return {
        "fixture_runs": len(pairs), "wtp_verified": wtp_verified, "claude_verified": claude_verified,
        "wtp_paired_median_seconds": wtp_median, "claude_paired_median_seconds": claude_median,
        "comparison_valid": not infrastructure_error,
        "fixture_gate_passed": not infrastructure_error and not regression and (
            wtp_verified > claude_verified or faster
        ),
    }


async def main(claude_model: str | None, iterations: int, channel: str | None, key: str | None) -> int:
    from playwright.async_api import async_playwright

    pairs = []
    baseline_ok = True
    async with async_playwright() as playwright, httpx.AsyncClient(
        base_url="https://api.anthropic.com", timeout=45,
        headers={"x-api-key": key or "", "anthropic-version": "2023-06-01"},
    ) as api:
        browser = await playwright.chromium.launch(channel=channel)
        try:
            for iteration in range(1, iterations + 1):
                for case in CASES:
                    wtp = await benchmark(browser, "WTP", case)
                    baseline_ok &= wtp["verified"]
                    print(json.dumps({"run": iteration, **wtp}), flush=True)
                    if claude_model:
                        result = await benchmark(browser, claude_model, case, api, claude_model)
                        print(json.dumps({"run": iteration, **result}), flush=True)
                        pairs.append((wtp, result))
                        if result["error"] in ("Claude API returned HTTP 401", "Claude API returned HTTP 403"):
                            return 2
        finally:
            await browser.close()
    if not pairs:
        return int(not baseline_ok)
    comparison = compare(pairs)
    print(json.dumps(comparison), flush=True)
    return int(not comparison["fixture_gate_passed"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--claude-model", help="Claude model ID that supports the current Computer Use API.")
    parser.add_argument("--iterations", type=int, choices=range(1, 11), default=1)
    parser.add_argument("--channel", choices=("chrome", "msedge"))
    args = parser.parse_args()
    key = os.environ.get("ANTHROPIC_API_KEY")
    if args.claude_model and not key:
        parser.error("Set ANTHROPIC_API_KEY to run the Claude comparison.")
    raise SystemExit(asyncio.run(main(args.claude_model, args.iterations, args.channel, key)))
