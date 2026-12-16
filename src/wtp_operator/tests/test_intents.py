"""Natural-language desktop intents and the cross-OS operator."""
from __future__ import annotations

import pytest

from wtp_operator.remote import profile as presets
from wtp_operator.remote.intents import Intent, NotAnIntent, parse_plan
from wtp_operator.remote.live_protocol import Button, Key, Move, Scroll
from wtp_operator.remote.operator import DesktopOperator


class FakeDesktop:
    def __init__(self, boxes=None):
        self.events = []
        self.typed = ""
        self.boxes = boxes or [(0, 0, 1000, 500)]

    def require_ready(self):
        pass

    def monitors(self):
        return self.boxes

    def pointer(self, event, box):
        self.events.append(event)

    def key(self, event):
        self.events.append(event)

    def type_text(self, text):
        self.typed += text

    def frame(self, box):
        return b"jpeg"


def test_parse_clicks_and_pointer_targets():
    assert parse_plan("click 640 360") == [Intent("click", x=640.0, y=360.0, unit="pixels")]
    assert parse_plan("click 50% 30%") == [Intent("click", x=0.5, y=0.3)]
    assert parse_plan("double click") == [Intent("click", x=0.5, y=0.5, clicks=2)]
    assert parse_plan("right-click at 10 20") == [
        Intent("click", x=10.0, y=20.0, unit="pixels", button="right")
    ]


def test_parse_typing_keys_and_scroll():
    assert parse_plan("type hello there") == [Intent("type", value="hello there")]
    assert parse_plan("press enter") == [Intent("key", value="Enter")]
    assert parse_plan("press ctrl+s") == [Intent("hotkey", value="ControlLeft KeyS")]
    assert parse_plan("scroll down 2") == [Intent("scroll", vertical=-240)]
    assert parse_plan("scroll left") == [Intent("scroll", horizontal=-360)]


def test_parse_preset_fill_and_captcha():
    assert parse_plan("type my email") == [Intent("fill", field="email")]
    assert parse_plan("fill my e-mail") == [Intent("fill", field="email")]
    assert parse_plan("fill in my details") == [Intent("fill")]
    assert parse_plan("fill the form") == [Intent("fill")]
    assert parse_plan("solve the captcha") == [Intent("captcha")]


def test_parse_chains_steps_and_rejects_unknown():
    assert parse_plan("click 10 20 then type hello then press enter") == [
        Intent("click", x=10.0, y=20.0, unit="pixels"),
        Intent("type", value="hello"),
        Intent("key", value="Enter"),
    ]
    with pytest.raises(NotAnIntent):
        parse_plan("open notepad")


def test_profile_cleans_and_orders_saved_details():
    with pytest.raises(ValueError):
        presets.clean({"email": "me@example.com", "unknown": "x"})
    assert presets.clean({"email": "  me@example.com ", "phone": ""}) == {
        "email": "me@example.com"
    }
    assert presets.field_key("Email Address") == "email"
    assert presets.entries({"website": "x.example", "email": "me@example.com"}) == [
        ("Email", "me@example.com"), ("Website", "x.example"),
    ]


async def test_operator_clicks_and_types():
    desktop = FakeDesktop()
    operator = DesktopOperator(desktop, {})
    assert "Double-clicked" in await operator.run("double click 500 250")
    kinds = [type(event) for event in desktop.events]
    assert kinds[:3] == [Move, Button, Button]
    assert desktop.events[1].down is True and desktop.events[2].down is False
    assert desktop.events[1].x == 0.5 and desktop.events[1].y == 0.5
    assert await operator.run("type hello") == "Typed 5 characters."
    assert desktop.typed == "hello"


async def test_operator_uses_the_display_the_operator_is_watching():
    desktop = FakeDesktop([(0, 0, 1000, 500), (1000, 0, 2000, 500)])
    operator = DesktopOperator(desktop, {}, display=1)
    await operator.run("click 50% 50%")
    assert desktop.events[0].display == 1
    assert desktop.events[1].display == 1


async def test_operator_presses_a_chord():
    desktop = FakeDesktop()
    operator = DesktopOperator(desktop, {})
    await operator.run("press ctrl+s")
    keys = [(event.code, event.down) for event in desktop.events]
    assert keys == [("ControlLeft", True), ("KeyS", True), ("KeyS", False), ("ControlLeft", False)]


async def test_operator_scrolls_the_primary_display():
    desktop = FakeDesktop()
    operator = DesktopOperator(desktop, {})
    assert "down" in await operator.run("scroll down 2")
    assert isinstance(desktop.events[0], Scroll)
    assert desktop.events[0].vertical == -240


async def test_operator_fills_one_saved_field_or_all_details():
    desktop = FakeDesktop()
    profile = {"full_name": "Ada Lovelace", "email": "ada@example.com", "city": "London"}
    answers = []

    async def approve(question):
        answers.append(question)
        return True

    operator = DesktopOperator(desktop, profile, approve=approve)
    assert await operator.run("fill my email") == "Typed your saved email."
    assert desktop.typed == "ada@example.com"
    assert "email" in answers[0].lower()

    desktop.typed = ""
    await operator.run("fill my details")
    assert desktop.typed == "Ada Lovelaceada@example.comLondon"
    assert [
        event.code for event in desktop.events if isinstance(event, Key) and event.down
    ] == ["Tab", "Tab"]


async def test_operator_refuses_a_fill_without_saved_details():
    operator = DesktopOperator(FakeDesktop(), {})
    with pytest.raises(RuntimeError, match="Preset info"):
        await operator.run("fill my phone")


async def test_operator_solves_a_readable_captcha():
    desktop = FakeDesktop()
    operator = DesktopOperator(desktop, {}, solver=lambda frame: "4X7K")
    result = await operator.run("solve the captcha")
    assert "captcha" in result.lower()
    assert desktop.typed == "4X7K"
    assert any(isinstance(event, Key) and event.code == "Enter" for event in desktop.events)


async def test_operator_explains_when_a_captcha_is_unreadable():
    operator = DesktopOperator(FakeDesktop(), {}, solver=lambda frame: None)
    with pytest.raises(RuntimeError, match="Tesseract"):
        await operator.run("solve the captcha")


async def test_operator_respects_a_declined_approval():
    desktop = FakeDesktop()

    async def approve(_question):
        return False

    operator = DesktopOperator(desktop, {"email": "me@example.com"}, approve=approve)
    assert await operator.run("fill my email") == "Not approved. Nothing was typed."
    assert desktop.typed == ""
