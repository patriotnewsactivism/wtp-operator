"""Drive any paired computer with the desk's natural-language gestures."""
from __future__ import annotations

import asyncio
import io
import re
from typing import Awaitable, Callable

from wtp_operator.remote import profile as presets
from wtp_operator.remote.intents import Intent, parse_plan
from wtp_operator.remote.live_protocol import Button, Key, Move, Scroll

MODIFIERS = frozenset({
    "ControlLeft", "ControlRight", "AltLeft", "AltRight",
    "ShiftLeft", "ShiftRight", "MetaLeft", "MetaRight",
})


def read_captcha(frame: bytes) -> str | None:
    """Best-effort read of a simple text captcha; needs Pillow and Tesseract."""
    try:
        from PIL import Image
        import pytesseract
    except Exception:
        return None
    try:
        image = Image.open(io.BytesIO(frame)).convert("RGB")
    except Exception:
        return None
    candidates: list[tuple[float, str]] = []
    try:
        data = pytesseract.image_to_data(
            image, config="--psm 6", output_type=pytesseract.Output.DICT
        )
        for text, confidence in zip(data.get("text", []), data.get("conf", [])):
            token = re.sub(r"[^A-Za-z0-9]", "", text or "")
            try:
                score = float(confidence)
            except (TypeError, ValueError):
                continue
            if (
                4 <= len(token) <= 10 and score >= 60
                and re.search(r"[A-Za-z]", token) and re.search(r"\d", token)
            ):
                candidates.append((score, token))
    except Exception:
        candidates = []
    if candidates:
        return max(candidates)[1]
    try:
        width, height = image.size
        band = image.crop((
            int(width * 0.2), int(height * 0.2), int(width * 0.8), int(height * 0.8),
        ))
        text = pytesseract.image_to_string(band, config="--psm 7")
    except Exception:
        return None
    token = re.sub(r"[^A-Za-z0-9]", "", text)
    return token if 3 <= len(token) <= 12 else None


class DesktopOperator:
    """Execute a parsed plan against a desktop adapter.

    Works with the Windows, Linux and macOS adapters because all three expose
    the same screen, pointer and keyboard surface.
    """

    def __init__(
        self,
        desktop,
        profile: dict[str, str] | None = None,
        *,
        approve: Callable[[str], Awaitable[bool]] | None = None,
        progress: Callable[[str], Awaitable[None]] | None = None,
        solver: Callable[[bytes], str | None] | None = None,
        display: int = 0,
    ):
        self.desktop = desktop
        self.profile = profile or {}
        self.approve = approve
        self.progress = progress
        self.solver = solver or read_captcha
        self.display = display

    async def run(self, text: str) -> str:
        intents = parse_plan(text)  # raises NotAnIntent before touching the screen
        result = "Done."
        for index, intent in enumerate(intents, 1):
            self.desktop.require_ready()
            if self.progress:
                await self.progress(
                    f"Step {index} of {len(intents)} · {intent.kind.replace('_', ' ').capitalize()}"
                )
            result = await self.execute(intent)
        return result

    async def execute(self, intent: Intent) -> str:
        if intent.kind == "click":
            return await self._click(intent)
        if intent.kind == "type":
            self.desktop.type_text(intent.value)
            return f"Typed {len(intent.value)} characters."
        if intent.kind == "key":
            await self._tap(intent.value)
            return f"Pressed {intent.value}."
        if intent.kind == "hotkey":
            await self._chord(intent.value.split())
            return "Pressed " + " + ".join(intent.value.split()) + "."
        if intent.kind == "scroll":
            return self._scroll(intent)
        if intent.kind == "fill":
            return await self._fill(intent.field or None)
        if intent.kind == "captcha":
            return await self._captcha()
        raise RuntimeError("That desktop gesture is not available.")

    # --- gestures -------------------------------------------------------
    def _display(self) -> tuple[int, tuple[int, int, int, int]]:
        boxes = self.desktop.monitors()
        if not boxes:
            raise RuntimeError("No display is available on this computer.")
        index = min(max(0, self.display), len(boxes) - 1)
        return index, boxes[index]

    def _point(self, intent: Intent, box) -> tuple[float, float]:
        left, top, right, bottom = box
        if intent.unit == "pixels":
            width, height = max(1, right - left), max(1, bottom - top)
            return (
                min(1.0, max(0.0, ((intent.x or 0) - left) / width)),
                min(1.0, max(0.0, ((intent.y or 0) - top) / height)),
            )
        return (
            min(1.0, max(0.0, intent.x if intent.x is not None else 0.5)),
            min(1.0, max(0.0, intent.y if intent.y is not None else 0.5)),
        )

    async def _click(self, intent: Intent) -> str:
        display, box = self._display()
        x, y = self._point(intent, box)
        self.desktop.pointer(Move(type="move", x=x, y=y, display=display), box)
        for index in range(intent.clicks):
            self.desktop.pointer(
                Button(type="button", x=x, y=y, display=display, button=intent.button, down=True), box
            )
            self.desktop.pointer(
                Button(type="button", x=x, y=y, display=display, button=intent.button, down=False), box
            )
            if index + 1 < intent.clicks:
                await asyncio.sleep(0.08)
        label = {1: "Clicked", 2: "Double-clicked", 3: "Triple-clicked"}.get(
            intent.clicks, f"Clicked {intent.clicks} times"
        )
        where = "the center" if (x, y) == (0.5, 0.5) else f"{x:.0%}, {y:.0%}"
        return f"{label} {intent.button} at {where}."

    async def _tap(self, code: str) -> None:
        self.desktop.key(Key(type="key", code=code, down=True))
        self.desktop.key(Key(type="key", code=code, down=False))

    async def _chord(self, codes: list[str]) -> None:
        held = [code for code in codes[:-1] if code in MODIFIERS]
        for code in held:
            self.desktop.key(Key(type="key", code=code, down=True))
        try:
            await self._tap(codes[-1])
        finally:
            for code in reversed(held):
                self.desktop.key(Key(type="key", code=code, down=False))

    def _scroll(self, intent: Intent) -> str:
        display, box = self._display()
        self.desktop.pointer(
            Scroll(
                type="scroll", x=0.5, y=0.5, display=display,
                vertical=intent.vertical, horizontal=intent.horizontal,
            ),
            box,
        )
        if intent.vertical:
            direction = "up" if intent.vertical > 0 else "down"
            return f"Scrolled {direction} {abs(intent.vertical) // 120} notch(es)."
        direction = "right" if intent.horizontal > 0 else "left"
        return f"Scrolled {direction} {abs(intent.horizontal) // 120} notch(es)."

    async def _fill(self, field: str | None) -> str:
        entries = presets.entries(self.profile, field)
        if not entries:
            label = presets.LABELS.get(field or "", "preset info")
            raise RuntimeError(f"No saved {label.lower()} yet. Add it under Preset info on the phone.")
        question = (
            f"Type your saved {entries[0][0].lower()} into the focused field?"
            if field
            else f"Fill {len(entries)} saved detail(s) into the focused form?"
        )
        if self.approve and not await self.approve(question):
            return "Not approved. Nothing was typed."
        for index, (_label, value) in enumerate(entries):
            self.desktop.type_text(value)
            if index + 1 < len(entries):
                await self._tap("Tab")
                await asyncio.sleep(0.05)
        return (
            f"Typed your saved {entries[0][0].lower()}."
            if field
            else f"Filled {len(entries)} saved detail(s); check the form."
        )

    async def _captcha(self) -> str:
        _display, box = self._display()
        frame = await asyncio.to_thread(self.desktop.frame, box)
        answer = await asyncio.to_thread(self.solver, frame)
        if not answer:
            raise RuntimeError(
                "I could not read this captcha automatically. Say “type” and the characters, "
                "then “press enter”, or install Tesseract OCR on the computer."
            )
        if self.approve and not await self.approve(f"Type captcha “{answer}” and press Enter?"):
            return "Not approved. Nothing was typed."
        self.desktop.type_text(answer)
        await self._tap("Enter")
        return f"Typed the captcha ({len(answer)} characters) and pressed Enter."
