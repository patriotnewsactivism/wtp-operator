from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from wtp_operator import macos_desktop
from wtp_operator.macos_desktop import MacOSDesktop
from wtp_operator.remote.live_protocol import Button, Key, Move


class TestQuartz:
    __test__ = False
    kCGWindowListOptionOnScreenOnly = 1
    kCGNullWindowID = 0
    kCGHIDEventTap = 0
    kCGEventFlagMaskShift = 2
    kCGEventMouseMoved = "move"
    kCGEventLeftMouseDown = "down"
    kCGEventLeftMouseUp = "up"
    kCGEventLeftMouseDragged = "drag"
    kCGMouseButtonLeft = "left"

    def __init__(self):
        self.screen_permission = self.input_permission = True
        self.active = {
            "kCGSSessionOnConsoleKey": True,
            "kCGSessionLoginDoneKey": True,
            "kCGSSessionUserIDKey": 100,
        }
        self.windows = []
        self.sent = []

    def CGPreflightScreenCaptureAccess(self):
        return self.screen_permission

    def CGPreflightPostEventAccess(self):
        return self.input_permission

    def CGSessionCopyCurrentDictionary(self):
        return self.active

    def CGWindowListCopyWindowInfo(self, *_):
        return self.windows

    def CGEventCreateKeyboardEvent(self, _, code, down):
        return {"key": code, "down": down}

    def CGEventCreateMouseEvent(self, _, name, p, button):
        return {"mouse": name, "p": p, "button": button}

    def CGEventSetFlags(self, event, flags):
        event["flags"] = flags

    def CGEventPost(self, _, event):
        self.sent.append(event)

    def CGEventKeyboardSetUnicodeString(self, event, length, data):
        event["text"] = (length, data)


@pytest.fixture
def desktop(monkeypatch):
    adapter = object.__new__(MacOSDesktop)
    adapter.q = TestQuartz()
    adapter.objc = SimpleNamespace(autorelease_pool=nullcontext)
    adapter.held_keys, adapter.held_buttons = set(), set()
    adapter._pointer = (0, 0)
    monkeypatch.setattr(macos_desktop.os, "getuid", lambda: 100, raising=False)
    monkeypatch.setattr(macos_desktop.os, "stat", lambda _: SimpleNamespace(st_uid=100))
    monkeypatch.setattr(adapter, "_displays", lambda: [(2, (-800, 100, 0, 700))])
    return adapter


@pytest.mark.parametrize("missing", ["screen_permission", "input_permission"])
def test_denied_permissions_never_send_input(desktop, missing):
    setattr(desktop.q, missing, False)
    assert desktop.monitors() == []
    with pytest.raises(RuntimeError):
        desktop.key(Key(type="key", code="KeyA", down=True))
    assert desktop.q.sent == []


@pytest.mark.parametrize("blocked", [
    {"CGSSessionScreenIsLocked": True}, {"kCGSSessionOnConsoleKey": False},
    {"kCGSSessionUserIDKey": 99}, {"kCGSessionLoginDoneKey": False},
])
def test_locked_or_nonconsole_session(desktop, blocked):
    desktop.q.active.update(blocked)
    assert not desktop.ready()
    assert desktop.monitors() == []


def test_lock_overlay_and_missing_window_state_fail_closed(desktop):
    desktop.q.windows = [{"kCGWindowOwnerName": "loginwindow"}]
    assert not desktop.ready()
    desktop.q.windows = None
    assert not desktop.ready()


def test_key_and_release(desktop):
    desktop.key(Key(type="key", code="ShiftLeft", down=True))
    desktop.key(Key(type="key", code="KeyA", down=True))
    desktop.key(Key(type="key", code="KeyA", down=True))
    desktop.release()
    assert [(d["key"], d["flags"]) for d in desktop.q.sent[:2]] == [(56, 2), (0, 2)]
    assert len(desktop.q.sent) == 4
    assert not desktop.held_keys
    assert all(not d["down"] for d in desktop.q.sent[2:])


def test_no_release_events_through_lock_screen(desktop):
    desktop.key(Key(type="key", code="KeyA", down=True))
    desktop.q.active["CGSSessionScreenIsLocked"] = True
    desktop.release()
    assert len(desktop.q.sent) == 1
    assert not desktop.held_keys


def test_pointer_uses_selected_screen_and_releases_drag(desktop):
    box = desktop.monitors()[0]
    desktop.pointer(Button(type="button", x=0, y=1, display=0, button="left", down=True), box)
    desktop.pointer(Move(type="move", x=1, y=0, display=0), box)
    desktop.release()
    assert [(d["mouse"], d["p"]) for d in desktop.q.sent] == [
        ("down", (-800, 699)), ("drag", (-1, 100)), ("up", (-1, 100)),
    ]
    assert not desktop.held_buttons


def test_unicode_mouse_and_display_rejects_stale_coordinates(desktop):
    desktop.pointer(Move(type="move", x=0, y=0, display=0), (0, 0, 900, 800))
    assert desktop.q.sent == []
    desktop.type_text("🎬")
    assert [(d["down"], d["text"]) for d in desktop.q.sent] == [
        (True, (2, (0xD83C, 0xDFAC))), (False, (2, (0xD83C, 0xDFAC))),
    ]


def test_capture_permission_revoked_never_leaks_frame(desktop, monkeypatch):
    def capture(*_):
        desktop.q.screen_permission = False
        return object()

    monkeypatch.setattr(desktop, "_capture", capture)
    with pytest.raises(RuntimeError, match="Screen Recording"):
        desktop.frame((-800, 100, 0, 700))


def test_capture_encodes_in_memory_without_using_clipboard(desktop, monkeypatch):
    q = desktop.q
    desktop.cf = SimpleNamespace(CFDataCreateMutable=lambda *_: bytearray())
    monkeypatch.setattr(desktop, "_capture", lambda *_: object())
    q.CGImageGetWidth = lambda _: 800
    q.CGImageGetHeight = lambda _: 600
    q.CGImageDestinationCreateWithData = lambda data, *_: data
    q.CGImageDestinationAddImage = lambda data, *_: data.extend(b"fake-jpeg")
    q.kCGImageDestinationLossyCompressionQuality = "quality"
    q.CGImageDestinationFinalize = lambda _: True
    assert desktop.frame((-800, 100, 0, 700)) == b"fake-jpeg"
