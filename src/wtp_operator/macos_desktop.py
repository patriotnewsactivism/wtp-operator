"""Native, user-session-only macOS display and input for the paired relay."""
from __future__ import annotations

import os
import sys
import threading

from wtp_operator.remote.live_protocol import MAX_FRAME, Button, Key, Move, Scroll

KEYS = dict(zip(("Key" + c for c in "ASDFHGZXCVBQWERYT"), (
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15, 16, 17,
), strict=True))
KEYS.update(dict(zip(("Key" + c for c in "OUIPLJKMN"), (
    31, 32, 34, 35, 37, 38, 40, 46, 45,
), strict=True)))
KEYS.update({
    "Digit1": 18, "Digit2": 19, "Digit3": 20, "Digit4": 21, "Digit6": 22,
    "Digit5": 23, "Equal": 24, "Digit9": 25, "Digit7": 26, "Minus": 27,
    "Digit8": 28, "Digit0": 29, "BracketRight": 30, "Enter": 36, "Quote": 39,
    "Semicolon": 41, "Backslash": 42, "Comma": 43, "Slash": 44, "Period": 47,
    "Tab": 48, "Space": 49, "Backquote": 50, "Backspace": 51, "Escape": 53,
    "MetaRight": 54, "MetaLeft": 55, "ShiftLeft": 56, "CapsLock": 57,
    "AltLeft": 58, "ControlLeft": 59, "ShiftRight": 60, "AltRight": 61,
    "ControlRight": 62, "NumpadDecimal": 65, "NumpadMultiply": 67,
    "NumpadAdd": 69, "NumLock": 71, "NumpadDivide": 75, "NumpadEnter": 76,
    "NumpadSubtract": 78, "NumpadEqual": 81, "Numpad0": 82, "Numpad1": 83,
    "Numpad2": 84, "Numpad3": 85, "Numpad4": 86, "Numpad5": 87,
    "Numpad6": 88, "Numpad7": 89, "Numpad8": 91, "Numpad9": 92,
    "BracketLeft": 33, "Home": 115, "PageUp": 116, "Delete": 117, "End": 119,
    "PageDown": 121, "ArrowLeft": 123, "ArrowRight": 124, "ArrowDown": 125,
    "ArrowUp": 126, "IntlBackslash": 10,
    **{f"F{i}": v for i, v in enumerate((
        122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111,
        105, 107, 113, 106, 64, 79, 80, 90,
    ), 1)},
})
MODIFIERS = {
    "MetaLeft": "kCGEventFlagMaskCommand", "MetaRight": "kCGEventFlagMaskCommand",
    "ShiftLeft": "kCGEventFlagMaskShift", "ShiftRight": "kCGEventFlagMaskShift",
    "AltLeft": "kCGEventFlagMaskAlternate", "AltRight": "kCGEventFlagMaskAlternate",
    "ControlLeft": "kCGEventFlagMaskControl", "ControlRight": "kCGEventFlagMaskControl",
}
BUTTONS = {"left": "Left", "right": "Right", "middle": "Other"}


class MacOSDesktop:
    def __init__(self):
        if sys.platform != "darwin":
            raise RuntimeError("The macOS desktop adapter requires a Mac.")
        try:
            import CoreFoundation
            import Quartz
            import objc
        except ImportError as exc:
            raise RuntimeError("Install the macOS desktop adapter dependencies.") from exc
        self.q, self.cf, self.objc = Quartz, CoreFoundation, objc
        self.held_keys: set[str] = set()
        self.held_buttons: set[str] = set()
        self._pointer = (0, 0)

    def _console_available(self) -> bool:
        try:
            uid = os.getuid()
            if not uid or os.stat("/dev/console").st_uid != uid:
                return False
            session = self.q.CGSessionCopyCurrentDictionary()
            if (
                not session
                or not session.get(getattr(self.q, "kCGSessionOnConsoleKey", "kCGSSessionOnConsoleKey"))
                or not session.get(getattr(self.q, "kCGSessionLoginDoneKey", "kCGSessionLoginDoneKey"))
                or session.get(getattr(self.q, "kCGSessionUserIDKey", "kCGSSessionUserIDKey")) != uid
                or session.get("CGSSessionScreenIsLocked")
            ):
                return False
            windows = self.q.CGWindowListCopyWindowInfo(
                self.q.kCGWindowListOptionOnScreenOnly, self.q.kCGNullWindowID
            )
            if windows is None:
                return False
            return not any(
                str(window.get("kCGWindowOwnerName", "")).casefold()
                in {"loginwindow", "screensaverengine", "legacyscreensaver", "screensaver"}
                for window in windows
            )
        except (AttributeError, OSError, TypeError, ValueError):
            return False

    def ready(self) -> bool:
        try:
            with self.objc.autorelease_pool():
                return bool(
                    self.q.CGPreflightScreenCaptureAccess()
                    and self.q.CGPreflightPostEventAccess()
                    and self._console_available()
                )
        except (AttributeError, OSError, TypeError, ValueError):
            return False

    def require_ready(self) -> None:
        if not self.ready():
            raise RuntimeError(
                "macOS needs an unlocked local desktop and native Screen Recording and "
                "Accessibility permission for this agent."
            )

    def _displays(self):
        q = self.q
        error, displays, _count = q.CGGetActiveDisplayList(64, None, None)
        if error:
            return []
        result = []
        for display in displays:
            rect = q.CGDisplayBounds(display)
            x, y = round(rect.origin.x), round(rect.origin.y)
            width, height = round(rect.size.width), round(rect.size.height)
            if width > 0 and height > 0:
                result.append((display, (x, y, x + width, y + height)))
        return sorted(result, key=lambda entry: (entry[0] != q.CGMainDisplayID(), entry[1]))

    def monitors(self) -> list[tuple[int, int, int, int]]:
        return [box for _display, box in self._displays()] if self.ready() else []

    @staticmethod
    def _size(width, height):
        ratio = min(1, 1440 / width, 1080 / height)
        return max(1, round(width * ratio)), max(1, round(height * ratio))

    def _capture(self, display, box):
        # Latest macOS uses Apple's single-frame ScreenCaptureKit API. The
        # older CoreGraphics API is used only on versions without that API.
        try:
            import ScreenCaptureKit as sc
            manager = sc.SCScreenshotManager
        except (ImportError, AttributeError):
            legacy = getattr(self.q, "CGDisplayCreateImage", None)
            if legacy is None:
                raise RuntimeError("This macOS version has no supported screen capture interface.")
            return legacy(display)

        def wait(invoke):
            finished = threading.Event()
            result = []

            def complete(value, error):
                result.append((value, error))
                finished.set()

            invoke(complete)
            if not finished.wait(3) or result[0][1] is not None:
                raise RuntimeError("macOS did not complete the screen capture.")
            return result[0][0]

        content = wait(lambda callback: (
            sc.SCShareableContent
            .getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
                False, True, callback
            )
        ))
        if content is None:
            raise RuntimeError("macOS did not make the desktop available to capture.")
        screen = next((item for item in content.displays() if item.displayID() == display), None)
        if screen is None:
            raise RuntimeError("The selected macOS display is no longer available.")
        config = sc.SCStreamConfiguration.alloc().init()
        width, height = self._size(box[2] - box[0], box[3] - box[1])
        config.setWidth_(width)
        config.setHeight_(height)
        config.setShowsCursor_(True)
        filters = sc.SCContentFilter.alloc().initWithDisplay_excludingWindows_(screen, [])
        self.require_ready()
        return wait(lambda callback: (
            manager.captureImageWithFilter_configuration_completionHandler_(filters, config, callback)
        ))

    def frame(self, box: tuple[int, int, int, int]) -> bytes:
        q = self.q
        with self.objc.autorelease_pool():
            self.require_ready()
            display = next((d for d, b in self._displays() if b == box), None)
            if display is None:
                raise RuntimeError("The selected macOS display is no longer available.")
            image = self._capture(display, box)
            self.require_ready()
            if image is None:
                raise RuntimeError("macOS did not return a desktop frame.")
            original = (q.CGImageGetWidth(image), q.CGImageGetHeight(image))
            width, height = self._size(*original)
            if (width, height) != original:
                context = q.CGBitmapContextCreate(
                    None, width, height, 8, width * 4, q.CGColorSpaceCreateDeviceRGB(),
                    q.kCGImageAlphaPremultipliedLast,
                )
                if context is None:
                    raise RuntimeError("Could not scale the macOS frame.")
                q.CGContextDrawImage(context, q.CGRectMake(0, 0, width, height), image)
                image = q.CGBitmapContextCreateImage(context)
            for quality in (0.65, 0.40):
                data = self.cf.CFDataCreateMutable(None, 0)
                destination = q.CGImageDestinationCreateWithData(data, "public.jpeg", 1, None)
                if destination is not None:
                    q.CGImageDestinationAddImage(destination, image, {
                        q.kCGImageDestinationLossyCompressionQuality: quality
                    })
                    if q.CGImageDestinationFinalize(destination) and len(data) <= MAX_FRAME:
                        self.require_ready()
                        return bytes(data)
            raise RuntimeError("macOS did not encode a usable desktop frame.")

    def _flags(self, held):
        flags = 0
        for code in held:
            if code in MODIFIERS:
                flags |= getattr(self.q, MODIFIERS[code])
        return flags

    def _post(self, event, flags=None):
        if event is None:
            raise RuntimeError("macOS rejected the desktop event.")
        q = self.q
        if flags is not None:
            q.CGEventSetFlags(event, flags)
        q.CGEventPost(q.kCGHIDEventTap, event)

    def key(self, event: Key) -> None:
        self.require_ready()
        code = event.code
        if code not in KEYS or (not event.down and code not in self.held_keys):
            return
        if event.down and code in self.held_keys and not event.repeat:
            return
        run = self.held_keys | {code} if event.down else self.held_keys - {code}
        source = self.q.CGEventCreateKeyboardEvent(None, KEYS[code], event.down)
        self._post(source, self._flags(run))
        self.held_keys = run

    def _mouse(self, name, button, point):
        q = self.q
        key = {"left": "Left", "right": "Right", "middle": "Center"}[button]
        self._post(q.CGEventCreateMouseEvent(
            None, getattr(q, "kCGEvent" + name), point, getattr(q, "kCGMouseButton" + key)
        ), self._flags(self.held_keys))

    def pointer(self, event: Move | Button | Scroll, box: tuple[int, int, int, int]) -> None:
        self.require_ready()
        if box not in [b for _d, b in self._displays()]:
            return
        left, top, right, bottom = box
        point = (
            left + round(event.x * (right - left - 1)),
            top + round(event.y * (bottom - top - 1)),
        )
        self._pointer = point
        if isinstance(event, Button):
            button = event.button
            if event.down != (button in self.held_buttons):
                self._mouse(BUTTONS[button] + ("MouseDown" if event.down else "MouseUp"),
                            button, point)
                if event.down:
                    self.held_buttons.add(button)
                else:
                    self.held_buttons.discard(button)
            return
        if self.held_buttons:
            button = next(button for button in BUTTONS if button in self.held_buttons)
            self._mouse(BUTTONS[button] + "MouseDragged", button, point)
        else:
            self._mouse("MouseMoved", "left", point)
        if isinstance(event, Scroll) and (event.vertical or event.horizontal):
            q = self.q
            wheel = q.CGEventCreateScrollWheelEvent2(
                None, q.kCGScrollEventUnitPixel, 2, event.vertical, event.horizontal, 0
            )
            if wheel is not None:
                q.CGEventSetLocation(wheel, point)
            self._post(wheel, self._flags(self.held_keys))

    def release(self) -> None:
        """Drop only this controller's held keys and buttons; never send a new press."""
        held_keys, self.held_keys = self.held_keys, set()
        held_buttons, self.held_buttons = self.held_buttons, set()
        try:
            can_post = self.q.CGPreflightPostEventAccess() and self._console_available()
        except (AttributeError, OSError):
            can_post = False
        if not can_post:
            return
        q = self.q
        for code in held_keys:
            try:
                self._post(q.CGEventCreateKeyboardEvent(None, KEYS[code], False), 0)
            except RuntimeError:
                continue
        for button in held_buttons:
            try:
                self._mouse(BUTTONS[button] + "MouseUp", button, self._pointer)
            except RuntimeError:
                continue

    def type_text(self, text: str) -> None:
        """Insert Unicode via Quartz without accessing the owner's clipboard."""
        self.require_ready()
        q = self.q
        for index, char in enumerate(text):
            if index % 16 == 0:
                self.require_ready()
            if char in "\r\n\t":
                code = KEYS["Tab" if char == "\t" else "Enter"]
                for down in (True, False):
                    self._post(q.CGEventCreateKeyboardEvent(None, code, down), 0)
                continue
            if not char.isprintable():
                continue
            binary = char.encode("utf-16-le")
            units = tuple(int.from_bytes(binary[i:i + 2], "little")
                          for i in range(0, len(binary), 2))
            for down in (True, False):
                event = q.CGEventCreateKeyboardEvent(None, 0, down)
                if event is None:
                    raise RuntimeError("macOS rejected text entry.")
                q.CGEventKeyboardSetUnicodeString(event, len(units), units)
                self._post(event, 0)
