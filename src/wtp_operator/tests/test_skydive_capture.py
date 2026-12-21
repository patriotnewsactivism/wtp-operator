"""Tests for the skydive screen-capture bridge (freefall's capture stack).

A synthetic-frame backend drives the change gate, so the keep/skip behaviour is
verified with no display and no real screen grab.
"""
from __future__ import annotations

import pytest

pytest.importorskip("PIL", reason="skydive extra (pillow) not installed")
from PIL import Image  # noqa: E402

from wtp_operator.skydive_capture import CaptureUnavailable, ScreenCapture  # noqa: E402


class FakeBackend:
    """Returns a scripted sequence of frames; repeats the last one once exhausted."""

    name = "fake"

    def __init__(self, images):
        self._images = list(images)
        self._i = 0

    def grab(self, display, max_edge):
        img = self._images[min(self._i, len(self._images) - 1)]
        self._i += 1
        return img


def _blue():
    return Image.new("RGB", (64, 64), (10, 20, 200))


def _red():
    return Image.new("RGB", (64, 64), (200, 20, 20))


class TestScreenCapture:
    def test_change_gate_skips_identical_frames(self):
        cap = ScreenCapture(backend=FakeBackend([_blue(), _blue(), _red(), _blue()]))
        results = [cap.capture_once() for _ in range(4)]
        # first blue kept, second identical blue skipped, red kept, blue kept again
        assert results[0] is not None
        assert results[1] is None, "an unchanged frame must not produce a new frame"
        assert results[2] is not None
        assert results[3] is not None

    def test_newest_returns_last_kept_frame(self):
        cap = ScreenCapture(backend=FakeBackend([_blue(), _red()]))
        assert cap.newest() is None
        cap.capture_once()  # blue
        cap.capture_once()  # red
        newest = cap.newest()
        assert newest is not None
        assert newest.diff > 0

    def test_on_frame_called_only_for_kept_frames(self):
        seen = []
        cap = ScreenCapture(backend=FakeBackend([_blue(), _blue()]), on_frame=seen.append)
        cap.capture_once()  # kept
        cap.capture_once()  # unchanged -> skipped
        assert len(seen) == 1

    def test_stats_tracked(self):
        cap = ScreenCapture(backend=FakeBackend([_blue(), _blue()]))
        cap.capture_once()
        cap.capture_once()
        assert cap.stats["grabs"] == 2
        assert cap.stats["kept"] == 1

    def test_capture_unavailable_is_a_runtime_error(self):
        assert issubclass(CaptureUnavailable, RuntimeError)