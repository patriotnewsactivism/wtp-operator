"""Capture and operate the current Windows user's interactive desktop."""
from __future__ import annotations

import ctypes as ct
import os
import subprocess
import sys
from ctypes import wintypes as wt
from io import BytesIO

from wtp_operator.remote.live_protocol import MAX_FRAME, Button, Key, Move, Scroll

KEYS = {
    **{f"Key{key}": ord(key) for key in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"},
    **{f"Digit{digit}": ord(digit) for digit in "0123456789"},
    **{f"Numpad{digit}": 0x60 + int(digit) for digit in "0123456789"},
    **{f"F{index}": 0x6F + index for index in range(1, 25)},
    "Backspace": 8, "Tab": 9, "Enter": 13, "Escape": 27, "Space": 32,
    "PageUp": 33, "PageDown": 34, "End": 35, "Home": 36, "ArrowLeft": 37,
    "ArrowUp": 38, "ArrowRight": 39, "ArrowDown": 40, "Insert": 45, "Delete": 46,
    "MetaLeft": 91, "MetaRight": 92, "ShiftLeft": 160, "ShiftRight": 161,
    "ControlLeft": 162, "ControlRight": 163, "AltLeft": 164, "AltRight": 165,
    "CapsLock": 20, "Pause": 19, "PrintScreen": 44, "ContextMenu": 93,
    "NumpadMultiply": 106, "NumpadAdd": 107, "NumpadSubtract": 109,
    "NumpadDecimal": 110, "NumpadDivide": 111, "NumLock": 144, "ScrollLock": 145,
    "Semicolon": 186, "Equal": 187, "Comma": 188, "Minus": 189, "Period": 190,
    "Slash": 191, "Backquote": 192, "BracketLeft": 219, "Backslash": 220,
    "BracketRight": 221, "Quote": 222, "IntlBackslash": 226, "NumpadEnter": 13,
}
EXTENDED = {
    "PageUp", "PageDown", "End", "Home", "ArrowLeft", "ArrowUp", "ArrowRight",
    "ArrowDown", "Insert", "Delete", "MetaLeft", "MetaRight", "ControlRight",
    "AltRight", "NumpadDivide", "NumpadEnter", "NumLock", "PrintScreen",
}
BUTTONS = {"left": (0x02, 0x04), "right": (0x08, 0x10), "middle": (0x20, 0x40)}
APPS = {"notepad": r"System32\notepad.exe", "calculator": r"System32\calc.exe", "file explorer": "explorer.exe"}


class WindowNotFound(LookupError):
    pass


class MouseInput(ct.Structure):
    _fields_ = [
        ("dx", wt.LONG), ("dy", wt.LONG), ("data", wt.DWORD), ("flags", wt.DWORD),
        ("time", wt.DWORD), ("extra", ct.c_size_t),
    ]


class KeyboardInput(ct.Structure):
    _fields_ = [
        ("vk", wt.WORD), ("scan", wt.WORD), ("flags", wt.DWORD),
        ("time", wt.DWORD), ("extra", ct.c_size_t),
    ]


class InputData(ct.Union):
    _fields_ = [("mouse", MouseInput), ("keyboard", KeyboardInput)]


class Input(ct.Structure):
    _fields_ = [("kind", wt.DWORD), ("data", InputData)]


class WindowsDesktop:
    def __init__(self):
        if sys.platform != "win32":
            raise RuntimeError("Windows desktop control requires the Windows agent.")
        self.api = ct.WinDLL("user32", use_last_error=True)
        self.api.OpenInputDesktop.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        self.api.OpenInputDesktop.restype = wt.HANDLE
        self.api.CloseDesktop.argtypes = [wt.HANDLE]
        self.api.GetUserObjectInformationW.argtypes = [
            wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD, ct.POINTER(wt.DWORD),
        ]
        self.api.SetThreadDpiAwarenessContext.argtypes = [ct.c_void_p]
        self.api.SetThreadDpiAwarenessContext.restype = ct.c_void_p
        self.api.GetForegroundWindow.restype = wt.HWND
        for name in ("IsWindowVisible", "IsIconic", "IsZoomed", "SetForegroundWindow"):
            getattr(self.api, name).argtypes = [wt.HWND]
        self.api.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ct.c_int]
        self.api.ShowWindowAsync.argtypes = [wt.HWND, ct.c_int]
        self.api.SendInput.argtypes = [wt.UINT, ct.POINTER(Input), ct.c_int]
        self.api.SendInput.restype = wt.UINT
        self.held_keys: set[str] = set()
        self.held_buttons: set[str] = set()

    def ready(self) -> bool:
        desk = self.api.OpenInputDesktop(0, False, 1)
        if not desk:
            return False
        try:
            name = ct.create_unicode_buffer(256)
            size = wt.DWORD()
            return bool(self.api.GetUserObjectInformationW(
                desk, 2, name, ct.sizeof(name), ct.byref(size)
            )) and name.value.casefold() == "default"
        finally:
            self.api.CloseDesktop(desk)

    def require_ready(self) -> None:
        if not self.ready():
            raise RuntimeError("Windows is locked or the interactive desktop is unavailable.")

    def monitors(self) -> list[tuple[int, int, int, int]]:
        rectangles = []
        callback_type = ct.WINFUNCTYPE(wt.BOOL, wt.HANDLE, wt.HDC, ct.POINTER(wt.RECT), wt.LPARAM)

        @callback_type
        def collect(_monitor, _dc, rect, _data):
            box = rect.contents
            rectangles.append((box.left, box.top, box.right, box.bottom))
            return True

        old = self.api.SetThreadDpiAwarenessContext(ct.c_void_p(-4))
        try:
            self.api.EnumDisplayMonitors(None, None, collect, 0)
        finally:
            if old:
                self.api.SetThreadDpiAwarenessContext(old)
        return sorted(rectangles, key=lambda box: (box[:2] != (0, 0), box))[:64]

    def frame(self, box: tuple[int, int, int, int]) -> bytes:
        from PIL import ImageGrab

        self.require_ready()
        old = self.api.SetThreadDpiAwarenessContext(ct.c_void_p(-4))
        try:
            image = ImageGrab.grab(bbox=box, all_screens=True)
        finally:
            if old:
                self.api.SetThreadDpiAwarenessContext(old)
        self.require_ready()
        image.thumbnail((1440, 1080))
        for quality in (65, 40):
            output = BytesIO()
            image.save(output, "JPEG", quality=quality)
            if output.tell() <= MAX_FRAME:
                return output.getvalue()
        raise RuntimeError("Windows produced an oversized desktop frame.")

    def _send(self, events: list[Input]) -> None:
        if events and self.api.SendInput(len(events), (Input * len(events))(*events), ct.sizeof(Input)) != len(events):
            raise RuntimeError("Windows rejected input to the active app.")

    def _key(self, code: str, down: bool) -> Input:
        flags = (0 if down else 2) | (1 if code in EXTENDED else 0)
        return Input(1, InputData(keyboard=KeyboardInput(KEYS[code], 0, flags)))

    def _mouse(self, flags: int, data: int = 0) -> Input:
        return Input(0, InputData(mouse=MouseInput(0, 0, data, flags)))

    def key(self, event: Key) -> None:
        self.require_ready()
        if event.code not in KEYS:
            return
        if event.down:
            first = event.code not in self.held_keys
            self.held_keys.add(event.code)
            if first or event.repeat:
                self._send([self._key(event.code, True)])
        elif event.code in self.held_keys:
            self._send([self._key(event.code, False)])
            self.held_keys.remove(event.code)

    def pointer(self, event: Move | Button | Scroll, box: tuple[int, int, int, int]) -> None:
        self.require_ready()
        left, top, right, bottom = box
        x = left + round(event.x * (right - left - 1))
        y = top + round(event.y * (bottom - top - 1))
        if not self.api.SetPhysicalCursorPos(x, y):
            raise RuntimeError("Windows rejected the pointer position.")
        if isinstance(event, Button):
            down, up = BUTTONS[event.button]
            if event.down:
                self.held_buttons.add(event.button)
                self._send([self._mouse(down)])
            elif event.button in self.held_buttons:
                self._send([self._mouse(up)])
                self.held_buttons.remove(event.button)
        if isinstance(event, Scroll):
            self._send([self._mouse(flag, amount) for flag, amount in (
                (0x0800, event.vertical), (0x1000, event.horizontal),
            ) if amount])

    def release(self) -> None:
        # Try to release even if the input desktop changed since the key went down.
        events = [self._key(code, False) for code in self.held_keys]
        events.extend(self._mouse(BUTTONS[button][1]) for button in self.held_buttons)
        self._send(events)
        self.held_keys.clear()
        self.held_buttons.clear()

    def type_text(self, text: str) -> None:
        self.require_ready()
        data = text.encode("utf-16-le")
        units = [int.from_bytes(data[index:index + 2], "little") for index in range(0, len(data), 2)]
        self._send([
            Input(1, InputData(keyboard=KeyboardInput(0, unit, flag)))
            for unit in units for flag in (4, 6)
        ])

    def title(self, window: int | None) -> str:
        name = ct.create_unicode_buffer(512)
        if window:
            self.api.GetWindowTextW(window, name, len(name))
        return name.value

    def foreground(self) -> int | None:
        self.require_ready()
        return self.api.GetForegroundWindow()

    def find_window(self, name: str) -> int:
        self.require_ready()
        matches = []
        callback_type = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        @callback_type
        def collect(window, _):
            if self.api.IsWindowVisible(window) and name.casefold() in self.title(window).casefold():
                matches.append(window)
            return True

        self.api.EnumWindows(collect, 0)
        if not matches:
            raise WindowNotFound("The requested window is unavailable.")
        if len(matches) != 1:
            raise RuntimeError("Window title is ambiguous. Use a more specific title.")
        return matches[0]

    def change_window(self, operation: str, window: int) -> None:
        self.require_ready()
        if operation == "switch to":
            if self.api.IsIconic(window):
                self.api.ShowWindowAsync(window, 9)
            self.api.SetForegroundWindow(window)
        else:
            self.api.ShowWindowAsync(window, {"minimize": 6, "maximize": 3}[operation])

    def window_changed(self, operation: str, window: int) -> bool:
        return bool({
            "switch to": lambda: self.foreground() == window,
            "minimize": lambda: self.api.IsIconic(window),
            "maximize": lambda: self.api.IsZoomed(window),
        }[operation]())

    def open_app(self, app: str) -> None:
        self.require_ready()
        subprocess.Popen([os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), APPS[app])])
