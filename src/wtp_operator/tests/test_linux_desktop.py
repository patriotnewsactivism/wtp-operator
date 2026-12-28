import sys
from io import BytesIO
from subprocess import TimeoutExpired
from types import SimpleNamespace

import pytest

from wtp_operator import linux_desktop as linux
from wtp_operator.remote.live_protocol import Button, Key, Scroll

pytestmark = pytest.mark.skipif(
    sys.platform != "linux", reason="Linux desktop helpers use POSIX uid APIs"
)


def test_cinnamon_lock_checks_both_sources_and_fail_closed(monkeypatch):
    output = f"Active=yes\nRemote=no\nLockedHint=no\nType=x11\nUser={linux.os.getuid()}\nDisplay=:0"
    replies = [output, "(false,)"]
    monkeypatch.setattr(linux, "_query", lambda *_: replies.pop(0))
    assert linux._unlocked("c1", ":0.0")
    replies[:] = [output, "(true,)"]
    assert not linux._unlocked("c1", ":0")
    replies[:] = [output.replace("LockedHint=no", "LockedHint=yes")]
    assert not linux._unlocked("c1", ":0")
    replies[:] = [output.replace("Active=yes", "Active=no")]
    assert not linux._unlocked("c1", ":0")
    replies[:] = [output.replace("Remote=no", "Remote=yes")]
    assert not linux._unlocked("c1", ":0")
    replies[:] = [output.replace("Display=:0", "Display=:1")]
    assert not linux._unlocked("c1", ":0")

    def timeout(*_):
        raise TimeoutExpired("loginctl", 0.8)

    monkeypatch.setattr(linux, "_query", timeout)
    assert not linux._unlocked("c1", ":0")


@pytest.mark.parametrize("session_type,display", [("wayland", ":0"), ("x11", "otherhost:0")])
def test_unsupported_session_is_denied_at_start(monkeypatch, session_type, display):
    monkeypatch.setattr(linux.os, "getuid", lambda: 1000)
    monkeypatch.setattr(linux.os, "geteuid", lambda: 1000)
    monkeypatch.setenv("XDG_SESSION_TYPE", session_type)
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "X-Cinnamon")
    monkeypatch.setenv("XDG_SESSION_ID", "c1")
    monkeypatch.setenv("DISPLAY", display)
    with pytest.raises(RuntimeError, match="local Cinnamon X11"):
        linux.LinuxDesktop()


def test_text_uses_key_levels_without_changing_layout():
    assert linux._text_keys([(97, 65), (42, 0), (49, 33)], 30, "aA*1!") == [
        (30, False),
        (30, True),
        (31, False),
        (32, False),
        (32, True),
    ]
    for invalid in ["a\nn", "é", "a\t"]:
        with pytest.raises(RuntimeError, match="keyboard map"):
            linux._text_keys([(97, 65)], 30, invalid)


@pytest.fixture
def desktop():
    desktop = linux.LinuxDesktop.__new__(linux.LinuxDesktop)
    desktop._x = SimpleNamespace(
        KeyPress=2, KeyRelease=3, ButtonPress=4, ButtonRelease=5, MotionNotify=6
    )
    desktop.held_keys = {}
    desktop.held_buttons = set()
    desktop.require_ready = lambda: None
    desktop._keycode = lambda _name: 31
    desktop._sync = lambda: None
    desktop.root = 1
    observed = []
    desktop._fake = lambda *args, **kwargs: observed.append((args, kwargs))
    return desktop, observed


def test_button_position_and_key_release(desktop):
    target, observed = desktop
    target.key(Key(type="key", code="KeyA", down=True))
    target.key(Key(type="key", code="KeyA", down=True))
    target.pointer(
        Button(type="button", x=1, y=0, display=0, button="left", down=True),
        (20, 30, 100, 200),
    )
    target.release()
    assert observed == [
        ((2, 31), {}),
        ((6,), {"root": 1, "x": 99, "y": 30}),
        ((4, 1), {}),
        ((3, 31), {}),
        ((5, 1), {}),
    ]
    target.release()
    assert not target.held_keys and not target.held_buttons


def test_scroll_is_bounded(desktop):
    target, observed = desktop
    target.pointer(Scroll(type="scroll", x=0, y=0, display=0, vertical=-1200), (0, 0, 1, 1))
    assert len(observed) == 21
    assert observed[-2:] == [((4, 4), {}), ((5, 4), {})]


def test_frame_is_a_bounded_jpeg_and_fails_if_session_locks(desktop, monkeypatch):
    # Pillow ships with the optional desktop extra, not the core install.
    pytest.importorskip("PIL", reason="desktop extra (pillow) not installed")
    from PIL import Image, ImageGrab

    target, _ = desktop
    target.display = ":0"
    monkeypatch.setattr(ImageGrab, "grab", lambda **_: Image.new("RGB", (1700, 1250)))
    frame = target.frame((0, 0, 1700, 1250))
    assert frame.startswith(b"\xff\xd8")
    image = Image.open(BytesIO(frame))
    assert image.width <= 1440 and image.height <= 1080

    calls = iter([True, False])
    monkeypatch.setattr(target, "ready", lambda: next(calls))
    target.require_ready = linux.LinuxDesktop.require_ready.__get__(target)
    with pytest.raises(RuntimeError, match="locked"):
        target.frame((0, 0, 1700, 1250))
