"""Manual desktop control for the user's local Cinnamon X11 session only."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from io import BytesIO

from wtp_operator.remote.live_protocol import MAX_FRAME, Button, Key, Move, Scroll

KEYS = {
    **{f"Key{letter}": letter.lower() for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"},
    **{f"Digit{digit}": digit for digit in "0123456789"},
    **{f"Numpad{digit}": f"KP_{digit}" for digit in "0123456789"},
    **{f"F{index}": f"F{index}" for index in range(1, 25)},
    "Backspace": "BackSpace", "Tab": "Tab", "Enter": "Return", "Escape": "Escape",
    "Space": "space", "PageUp": "Page_Up", "PageDown": "Page_Down",
    "End": "End", "Home": "Home", "ArrowLeft": "Left", "ArrowUp": "Up",
    "ArrowRight": "Right", "ArrowDown": "Down", "Insert": "Insert", "Delete": "Delete",
    "MetaLeft": "Super_L", "MetaRight": "Super_R", "ShiftLeft": "Shift_L",
    "ShiftRight": "Shift_R", "ControlLeft": "Control_L", "ControlRight": "Control_R",
    "AltLeft": "Alt_L", "AltRight": "Alt_R", "CapsLock": "Caps_Lock", "Pause": "Pause",
    "PrintScreen": "Print", "ContextMenu": "Menu", "NumLock": "Num_Lock",
    "ScrollLock": "Scroll_Lock", "NumpadMultiply": "KP_Multiply",
    "NumpadAdd": "KP_Add", "NumpadSubtract": "KP_Subtract",
    "NumpadDecimal": "KP_Decimal", "NumpadDivide": "KP_Divide",
    "NumpadEnter": "KP_Enter", "Semicolon": "semicolon", "Equal": "equal",
    "Comma": "comma", "Minus": "minus", "Period": "period", "Slash": "slash",
    "Backquote": "grave", "BracketLeft": "bracketleft", "Backslash": "backslash",
    "BracketRight": "bracketright", "Quote": "apostrophe",
    "IntlBackslash": "less",
}
BUTTONS = {"left": 1, "middle": 2, "right": 3}
_UNAVAILABLE = "Mint is locked or its active Cinnamon X11 desktop is unavailable."


def _query(executable: str, *args: str) -> str:
    # No shell or caller-supplied command/endpoint. A timeout or non-zero status
    # must deny access, not fall through to screen capture.
    result = subprocess.run(
        [executable, *args], check=True, capture_output=True, text=True, timeout=0.8,
    )
    return result.stdout.strip()


def _unlocked(session: str, display: str) -> bool:
    try:
        output = _query(
            "/usr/bin/loginctl", "show-session", session,
            "-p", "Active", "-p", "Remote", "-p", "LockedHint",
            "-p", "Type", "-p", "User", "-p", "Display",
        )
        props = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
        if any(props.get(k) != v for k, v in {
            "Active": "yes", "Remote": "no", "LockedHint": "no",
            "Type": "x11", "User": str(os.getuid()), "Display": display.split(".")[0],
        }.items()):
            return False
        return _query(
            "/usr/bin/gdbus", "call", "--session", "--dest", "org.cinnamon.ScreenSaver",
            "--object-path", "/org/cinnamon/ScreenSaver",
            "--method", "org.cinnamon.ScreenSaver.GetActive",
        ) == "(false,)"
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return False


def _text_keys(mapping, first: int, text: str) -> list[tuple[int, bool]]:
    lookup = {}
    for number, pair in enumerate(mapping, first):
        # Only the active conventional map's first two levels. No global
        # keyboard map edits, clipboard replacement, or best-guess fallback.
        for level, symbol in enumerate(pair[:2]):
            if 32 <= symbol <= 126:
                lookup.setdefault(chr(symbol), (number, bool(level)))
    try:
        return [lookup[symbol] for symbol in text]
    except KeyError as exc:
        raise RuntimeError("That text cannot be typed safely in the current X11 keyboard map.") from exc


class LinuxDesktop:
    def __init__(self):
        display = os.environ.get("DISPLAY", "")
        session = os.environ.get("XDG_SESSION_ID", "")
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower().split(":")
        if (
            sys.platform != "linux" or os.geteuid() == 0 or os.getuid() != os.geteuid()
            or os.environ.get("XDG_SESSION_TYPE") != "x11"
            or ("x-cinnamon" not in desktop and "cinnamon" not in desktop)
            or not re.fullmatch(r":[0-9]{1,3}(?:\.0)?", display)
            or not re.fullmatch(r"[A-Za-z0-9]{1,32}", session)
        ):
            raise RuntimeError("Start the adapter as your user in the local Cinnamon X11 session.")
        try:
            from PIL import features
            from Xlib import X, XK, display as xdisplay
            from Xlib.ext import xtest

            if not features.check_feature("xcb"):
                raise RuntimeError("Pillow is missing its X11 screenshot backend.")
            self.connection = xdisplay.Display(display)
            self.root = self.connection.screen().root
            if not self.connection.has_extension("XTEST"):
                self.connection.close()
                raise RuntimeError("The local X server does not allow XTEST input.")
        except ImportError as exc:
            raise RuntimeError("Install the Linux desktop adapter dependencies.") from exc
        except Exception as exc:
            if isinstance(exc, RuntimeError):
                raise
            raise RuntimeError("Could not open the authorized local X11 session.") from exc
        self._x, self._xk, self._xtest = X, XK, xtest
        self.display, self.session = display, session
        self.held_keys: dict[str, int] = {}
        self.held_buttons: set[str] = set()

    def ready(self) -> bool:
        return _unlocked(self.session, self.display)

    def require_ready(self) -> None:
        if not self.ready():
            raise RuntimeError(_UNAVAILABLE)

    def monitors(self) -> list[tuple[int, int, int, int]]:
        try:
            geometry = self.root.get_geometry()
            width, height = geometry.width, geometry.height
            if width < 1 or height < 1:
                return []
            if hasattr(self.root, "xrandr_get_monitors"):
                try:
                    monitors = self.root.xrandr_get_monitors(True).monitors
                except Exception:
                    monitors = []
                boxes = {
                    (m.x, m.y, m.x + m.width_in_pixels, m.y + m.height_in_pixels)
                    for m in monitors
                    if m.width_in_pixels > 0 and m.height_in_pixels > 0
                    and 0 <= m.x < m.x + m.width_in_pixels <= width
                    and 0 <= m.y < m.y + m.height_in_pixels <= height
                }
                if boxes:
                    return sorted(boxes, key=lambda box: (box[:2] != (0, 0), box))[:64]
            return [(0, 0, width, height)]
        except Exception:
            return []

    def frame(self, box: tuple[int, int, int, int]) -> bytes:
        from PIL import ImageGrab

        self.require_ready()
        # Explicit xdisplay disallows desktop-tool fallbacks; never capture a
        # second display or a compositor session via an external screen grabber.
        image = ImageGrab.grab(bbox=box, xdisplay=self.display)
        self.require_ready()
        image.thumbnail((1440, 1080))
        if image.mode != "RGB":
            image = image.convert("RGB")
        for quality in (65, 40):
            output = BytesIO()
            image.save(output, "JPEG", quality=quality)
            if output.tell() <= MAX_FRAME:
                return output.getvalue()
        raise RuntimeError("Mint produced an oversized desktop frame.")

    def _fake(self, event: int, detail: int = 0, **kwargs) -> None:
        try:
            self._xtest.fake_input(self.connection, event, detail, **kwargs)
        except Exception as exc:
            raise RuntimeError("Mint did not accept desktop input.") from exc

    def _sync(self) -> None:
        try:
            self.connection.sync()
        except Exception as exc:
            raise RuntimeError("Mint did not accept desktop input.") from exc

    def _keycode(self, name: str) -> int:
        return self.connection.keysym_to_keycode(self._xk.string_to_keysym(name))

    def key(self, event: Key) -> None:
        self.require_ready()
        if event.down and event.code in KEYS:
            code = self.held_keys.get(event.code) or self._keycode(KEYS[event.code])
            if code and (event.code not in self.held_keys or event.repeat):
                self.held_keys[event.code] = code
                self._fake(self._x.KeyPress, code)
                self._sync()
        elif not event.down and event.code in self.held_keys:
            self._fake(self._x.KeyRelease, self.held_keys[event.code])
            self._sync()
            self.held_keys.pop(event.code)

    def pointer(self, event: Move | Button | Scroll, box: tuple[int, int, int, int]) -> None:
        self.require_ready()
        left, top, right, bottom = box
        x = left + round(event.x * (right - left - 1))
        y = top + round(event.y * (bottom - top - 1))
        self._fake(self._x.MotionNotify, root=self.root, x=x, y=y)
        if isinstance(event, Button):
            button = BUTTONS[event.button]
            if event.down and event.button not in self.held_buttons:
                self.held_buttons.add(event.button)
                self._fake(self._x.ButtonPress, button)
            elif not event.down and event.button in self.held_buttons:
                self._fake(self._x.ButtonRelease, button)
                self._sync()
                self.held_buttons.remove(event.button)
                return
        elif isinstance(event, Scroll):
            for delta, negative, positive in (
                (event.vertical, 4, 5), (event.horizontal, 6, 7),
            ):
                if delta:
                    button = negative if delta < 0 else positive
                    for _ in range(min(10, max(1, round(abs(delta) / 120)))):
                        self._fake(self._x.ButtonPress, button)
                        self._fake(self._x.ButtonRelease, button)
        self._sync()

    def release(self) -> None:
        # Only release this adapter's own held input, including on disconnect.
        # Never rearm capture or send a press when the desktop is locked.
        for code in self.held_keys.values():
            self._fake(self._x.KeyRelease, code)
        for button in self.held_buttons:
            self._fake(self._x.ButtonRelease, BUTTONS[button])
        if self.held_keys or self.held_buttons:
            self._sync()
        self.held_keys.clear()
        self.held_buttons.clear()

    def type_text(self, text: str) -> None:
        self.require_ready()
        self.release()
        info = self.connection.display.info
        first, count = info.min_keycode, info.max_keycode - info.min_keycode + 1
        presses = _text_keys(self.connection.get_keyboard_mapping(first, count), first, text)
        shift = self._keycode("Shift_L")
        if not shift and any(needs_shift for _, needs_shift in presses):
            raise RuntimeError("Mint cannot find a Shift key in this keyboard map.")
        for start in range(0, len(presses), 16):
            self.require_ready()
            for keycode, needs_shift in presses[start:start + 16]:
                if needs_shift:
                    self._fake(self._x.KeyPress, shift)
                self._fake(self._x.KeyPress, keycode)
                self._fake(self._x.KeyRelease, keycode)
                if needs_shift:
                    self._fake(self._x.KeyRelease, shift)
            self._sync()
