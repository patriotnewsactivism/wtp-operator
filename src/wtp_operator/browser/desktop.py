"""Visible Chrome workflows started by text or local speech."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

NEWS_CUE = "open chrome search for we the people news open the site and scroll down to the latest story"
NEWS_REQUEST = re.compile(
    r"(?:please )?(?:open|launch|start) (?:google )?chrome (?:and )?"
    r"(?:search|look) for (we the people news|wtp news) (?:and )?"
    r"(?:open|visit|go to) (?:the |their )?(?:site|website) "
    r"(?:and )?(?:then )?scroll(?: down)? to (?:the )?(?:latest story|latest reporting)(?: please)?"
)
NEWS_HOSTS = {"wtpnews.org", "www.wtpnews.org"}
SEARCH = "https://html.duckduckgo.com/html/"
CURSOR_COLOR = "#8cf7fd"


def news_query(command: str) -> str | None:
    request = NEWS_REQUEST.fullmatch(" ".join(re.findall(r"[\w]+", command.casefold())))
    return request.group(1) if request else None


def news_home_result(href: str) -> str | None:
    url = urlsplit(urljoin(SEARCH, href))
    if url.hostname in {"duckduckgo.com", "html.duckduckgo.com"} and url.path == "/l/":
        url = urlsplit(parse_qs(url.query).get("uddg", [""])[0])
    if url.scheme in {"http", "https"} and url.netloc.lower() in NEWS_HOSTS and url.path in {"", "/"}:
        return f"https://{url.hostname}/"
    return None


async def point_at(locator: Any) -> None:
    """Show the current browser action target before the operator acts on it."""
    await locator.scroll_into_view_if_needed(timeout=10_000)
    await locator.evaluate(
        """(target, color) => {
            let cursor = document.getElementById('wtp-operator-pointer');
            if (!cursor) {
                cursor = document.createElement('div');
                cursor.id = 'wtp-operator-pointer';
                cursor.setAttribute('aria-hidden', 'true');
                cursor.style.cssText = `position:fixed;top:0;left:0;width:30px;height:32px;
                    pointer-events:none;z-index:2147483647;background:${color};
                    clip-path:polygon(0% 0%, 97% 57%, 57% 64%, 70% 91%, 51% 100%,
                    38% 72%, 11% 95%);filter:drop-shadow(1px 2px 3px #09304f);`;
                cursor.style.transform = 'translate(24px, 24px)';
                document.documentElement.appendChild(cursor);
            }
            const box = target.getBoundingClientRect();
            const next = `translate(${Math.max(4, box.left + Math.min(12, box.width / 2))}px,
                ${Math.max(4, box.top + Math.min(8, box.height / 2))}px)`;
            const previous = getComputedStyle(cursor).transform;
            cursor.style.transform = next;
            return cursor.animate([{transform: previous}, {transform: next}], {
                duration: 500, easing: 'ease-in-out'
            }).finished;
        }""",
        CURSOR_COLOR,
    )


class ChromeOperator:
    def __init__(self, profile_dir: Path | None = None) -> None:
        self.playwright = None
        self.context = None
        self.profile_dir = profile_dir or Path(os.environ["LOCALAPPDATA"]) / "WTP_Operator" / "Chrome"

    async def execute(self, command: str) -> str:
        query = news_query(command)
        if not query:
            raise ValueError("Try: Open Chrome, search for We The People News, open the site, and scroll down to the latest story.")

        if self.context is None or not self.context.pages:
            from playwright.async_api import async_playwright

            await self.close()
            self.playwright = await async_playwright().start()
            try:
                self.context = await self.playwright.chromium.launch_persistent_context(
                    self.profile_dir, channel="chrome", headless=False, chromium_sandbox=True, timeout=20_000,
                )
            except BaseException:
                await self.close()
                raise

        page = self.context.pages[0]
        await page.bring_to_front()
        await page.goto(f"{SEARCH}?{urlencode({'q': query})}", wait_until="domcontentloaded", timeout=15_000)
        results = page.locator("a.result__a[href]")
        await results.first.wait_for(timeout=8_000)
        match = next(
            ((index, url) for index, href in enumerate(await results.evaluate_all("links => links.map(link => link.href)"))
             if (url := news_home_result(href))),
            None,
        )
        if not match:
            raise RuntimeError("Search results did not include the official We The People News homepage.")

        index, destination = match
        await point_at(results.nth(index))
        await page.goto(destination, wait_until="domcontentloaded", timeout=15_000)
        if not news_home_result(page.url):
            raise RuntimeError("The search result did not open the official homepage.")

        latest = page.get_by_role("heading", name="Latest Reporting", exact=True)
        section = latest.locator("xpath=ancestor::section[1]")
        headline = section.get_by_role("article").first.get_by_role("heading")
        await headline.scroll_into_view_if_needed(timeout=10_000)
        await headline.evaluate("el => el.scrollIntoView({block: 'center', behavior: 'instant'})")
        await point_at(headline)
        visible = await headline.evaluate("el => {const box = el.getBoundingClientRect(); return box.top >= 0 && box.bottom <= innerHeight;}")
        if not visible:
            raise RuntimeError("Chrome could not bring the latest story into view.")
        return await headline.inner_text()

    async def close(self) -> None:
        try:
            if self.context:
                await self.context.close()
        finally:
            self.context = None
            if self.playwright:
                await self.playwright.stop()
                self.playwright = None
