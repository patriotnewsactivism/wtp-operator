"""Turn plain speech into a short, safe sequence of desktop actions.

The operator says what they want (“click 640 360”, “type my email”, “press
enter”, “scroll down”, “fill my details”, “solve the captcha”) and the agent
drives the focused computer. Nothing here runs a shell or takes an arbitrary
program name; every step is a fixed, validated gesture.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from wtp_operator.remote import profile as presets

MAX_STEPS = 8
MAX_TEXT = 2000
EXAMPLES = (
    "Try “click 640 360”, “double click”, “type my email”, “press enter”, "
    "“scroll down”, “fill my details”, or “solve the captcha”."
)

KEYS: dict[str, str] = {
    "enter": "Enter", "return": "Enter", "tab": "Tab", "escape": "Escape", "esc": "Escape",
    "backspace": "Backspace", "delete": "Delete", "del": "Delete", "space": "Space",
    "up": "ArrowUp", "up arrow": "ArrowUp", "down": "ArrowDown", "down arrow": "ArrowDown",
    "left": "ArrowLeft", "left arrow": "ArrowLeft", "right": "ArrowRight",
    "right arrow": "ArrowRight", "home": "Home", "end": "End", "page up": "PageUp",
    "page down": "PageDown", "insert": "Insert", "caps lock": "CapsLock",
    "print screen": "PrintScreen",
}
MODIFIERS: dict[str, str] = {
    "ctrl": "ControlLeft", "control": "ControlLeft", "alt": "AltLeft",
    "shift": "ShiftLeft", "win": "MetaLeft", "meta": "MetaLeft",
    "cmd": "MetaLeft", "command": "MetaLeft",
}


class NotAnIntent(ValueError):
    """The sentence is not one of the safe desktop gestures."""


@dataclass(frozen=True)
class Intent:
    kind: str
    value: str = ""
    x: float | None = None
    y: float | None = None
    unit: str = "fraction"
    clicks: int = 1
    button: str = "left"
    vertical: int = 0
    horizontal: int = 0
    field: str = ""


def parse_plan(text: str) -> list[Intent]:
    """Parse the whole request before touching the computer."""
    if not isinstance(text, str):
        raise NotAnIntent(EXAMPLES)
    text = text.strip()
    if not 1 <= len(text) <= MAX_TEXT:
        raise NotAnIntent("Enter a command of up to 2,000 characters.")
    parts = re.split(r"(?i)\s*,?\s+and then\s+|\s*,?\s+then\s+", text)
    if len(parts) > MAX_STEPS:
        raise NotAnIntent("Say up to eight steps at a time.")
    intents = []
    for part in parts:
        intent = parse_step(part)
        if intent is None:
            raise NotAnIntent(EXAMPLES)
        intents.append(intent)
    return intents


def parse_step(part: str) -> Intent | None:
    step = part.strip().strip(".").strip()
    if not step:
        return None
    key = " ".join(step.casefold().split())

    if match := re.fullmatch(r"(?:please )?double[- ]?click(?: (?:at|on))? ?(.*)", key):
        return _click(match[1], clicks=2)
    if match := re.fullmatch(r"(?:please )?triple[- ]?click(?: (?:at|on))? ?(.*)", key):
        return _click(match[1], clicks=3)
    if match := re.fullmatch(r"(?:please )?right[- ]?click(?: (?:at|on))? ?(.*)", key):
        return _click(match[1], button="right")
    if match := re.fullmatch(r"(?:please )?click(?: (?:at|on))? ?(.*)", key):
        return _click(match[1])

    if key in ("solve captcha", "read captcha", "answer captcha", "do captcha", "captcha"):
        return Intent("captcha")
    if match := re.fullmatch(
        r"(?:please )?(?:solve|read|answer|do|type) (?:the |this )?captcha", key
    ):
        return Intent("captcha")

    if match := re.fullmatch(
        r"(?:please )?(?:fill(?: in)?|type|enter|put in|write)(?: my| the| our)? ([\w -]+?)(?: please)?",
        key,
    ):
        phrase = match[1].strip()
        if field := presets.field_key(phrase):
            return Intent("fill", field=field)
        if phrase in presets.EVERYTHING:
            return Intent("fill")

    if match := re.fullmatch(
        r"(?:please )?(?:press|hit|tap|push) (?:the )?(.+?)(?: key)?(?: please)?", key
    ):
        chord = match[1].strip()
        pieces = [piece.strip() for piece in chord.replace("+", " ").split()]
        if (
            len(pieces) == 2 and pieces[0] in MODIFIERS
            and re.fullmatch(r"[a-z0-9]{1,12}", pieces[1])
        ):
            if code := _key_code(pieces[1]):
                return Intent("hotkey", value=f"{MODIFIERS[pieces[0]]} {code}")
        if chord in KEYS:
            return Intent("key", value=KEYS[chord])
        if re.fullmatch(r"f([1-9]|1[0-2])", chord):
            return Intent("key", value=f"F{chord[1:]}")
        return None

    if match := re.fullmatch(
        r"(?:please )?scroll (up|down|left|right)(?: (?:by )?(\d{1,3}))?(?: (?:notches|lines))?", key
    ):
        amount = min(20, max(1, int(match[2] or 3))) * 120
        if match[1] == "up":
            return Intent("scroll", vertical=amount)
        if match[1] == "down":
            return Intent("scroll", vertical=-amount)
        if match[1] == "left":
            return Intent("scroll", horizontal=-amount)
        return Intent("scroll", horizontal=amount)

    if match := re.fullmatch(
        r"(?:please )?(?:type|write|enter|dictate)(?: this| the text)?[: ]+(.+)", part, re.I | re.S
    ):
        value = match[1].strip()
        if value:
            return Intent("type", value=value)
    return None


def _click(target: str, *, clicks: int = 1, button: str = "left") -> Intent | None:
    target = target.strip()
    if target in ("", "center", "middle", "the center", "the middle", "screen"):
        return Intent("click", x=0.5, y=0.5, clicks=clicks, button=button)
    if match := re.fullmatch(r"(\d{1,3})\s*%\s*[, ]\s*(\d{1,3})\s*%?", target):
        x, y = int(match[1]) / 100, int(match[2]) / 100
        if x <= 1 and y <= 1:
            return Intent("click", x=x, y=y, clicks=clicks, button=button)
        return None
    if match := re.fullmatch(r"(\d{1,5})\s*[, ]\s*(\d{1,5})", target):
        return Intent(
            "click", x=float(match[1]), y=float(match[2]), unit="pixels",
            clicks=clicks, button=button,
        )
    return None


def _key_code(token: str) -> str:
    if len(token) == 1 and token.isalpha():
        return f"Key{token.upper()}"
    if len(token) == 1 and token.isdigit():
        return f"Digit{token}"
    if re.fullmatch(r"f([1-9]|1[0-2])", token):
        return f"F{token[1:]}"
    return {
        "enter": "Enter", "return": "Enter", "tab": "Tab", "space": "Space",
        "escape": "Escape", "esc": "Escape", "backspace": "Backspace", "delete": "Delete",
        "up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft", "right": "ArrowRight",
        "home": "Home", "end": "End",
    }.get(token, "")
