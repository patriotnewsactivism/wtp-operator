"""Change-gated screen capture for skydive mode, built on freefall's capture stack.

Kept out of :mod:`wtp_operator.skydive` (which is pure stdlib) because capture
needs the ``skydive`` extra — pillow for image handling and mss for a real grab.
The change gate is what makes a screen-aware agent affordable: a still screen
produces no new frame, so the planner is only invoked when something on screen
actually changed.

Usage::

    capture = ScreenCapture()                 # OS backend (mss); needs a display
    frame = capture.capture_once()            # Frame if it changed, else None
    if frame is not None:
        ...                                   # hand frame to the planner

For tests, inject a ``backend`` — any object with ``.grab(display, max_edge) ->
PIL.Image`` and a ``.name`` — to run against synthetic frames with no display.
"""
from __future__ import annotations

from typing import Any, Callable


class CaptureUnavailable(RuntimeError):
    """The capture stack (skydive extra) or a usable display is not available."""


class ScreenCapture:
    """Change-gated screen capture that feeds the skydive planner.

    Wraps freefall's :class:`freefall.capture.capturer.Capturer`, which grabs the
    display on a background thread, keeps only frames that passed the change gate
    (or a heartbeat), downscales them, and JPEG-encodes them into a ring buffer.

    Parameters
    ----------
    backend:
        Screen-grab backend. ``None`` lets freefall pick the OS backend (mss).
        Inject a synthetic backend in tests.
    display:
        :class:`freefall.types.DisplayGeometry` to capture. ``None`` uses a
        default 1920x1080 @ scale 1 (Windows) placeholder; real deployments
        enumerate the actual display.
    fps, max_edge, jpeg_quality:
        Capture rate, long-edge downscale cap, and JPEG quality.
    on_frame:
        Called with each kept :class:`freefall.types.Frame`.
    """

    def __init__(
        self,
        backend: Any | None = None,
        display: Any | None = None,
        fps: float = 4.0,
        max_edge: int = 1280,
        jpeg_quality: int = 70,
        on_frame: Callable[[Any], None] | None = None,
    ) -> None:
        try:
            from freefall.capture.capturer import Capturer
            from freefall.capture.ring import FrameRing
            from freefall.clock import SessionClock
            from freefall.types import DisplayGeometry
        except ImportError as exc:  # pillow / mss not installed
            raise CaptureUnavailable(
                "screen capture needs the skydive extra: pip install -e \".[skydive]\""
            ) from exc

        if backend is None:
            try:
                from freefall.capture.backends import make_backend

                backend = make_backend()
            except Exception as exc:  # no display / no backend on this host
                raise CaptureUnavailable(f"no screen-capture backend on this host: {exc}") from exc

        if display is None:
            display = DisplayGeometry(
                display_id=0, x=0.0, y=0.0, width_pt=1920.0, height_pt=1080.0, scale=1.0
            )

        self._ring = FrameRing()
        self._capturer = Capturer(
            backend,
            display,
            SessionClock(),
            self._ring,
            fps=fps,
            max_edge=max_edge,
            jpeg_quality=jpeg_quality,
            on_frame=on_frame,
        )

    def capture_once(self) -> Any | None:
        """Grab the screen now; return a kept :class:`Frame`, or ``None`` if unchanged."""
        return self._capturer.capture_once()

    def newest(self) -> Any | None:
        """The most recent kept frame, or ``None`` if nothing has been kept yet."""
        return self._ring.newest()

    def start(self) -> "ScreenCapture":
        """Begin continuous background capture."""
        self._capturer.start()
        return self

    def stop(self) -> None:
        """Stop background capture and join the thread."""
        self._capturer.stop()

    @property
    def stats(self) -> dict[str, Any]:
        """Capture counters (grabs, kept, errors, timings) from freefall."""
        return self._capturer.stats