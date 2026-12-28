"""Unsupported macOS/Linux accessibility adapters fail closed with a stable status."""

from __future__ import annotations

import pytest

from wtp_operator.core.models import ActionKind, ActionStatus, PlannerAction, RunContext
from wtp_operator.platforms import (
    LinuxATSPIAdapter,
    MacAccessibilityAdapter,
    create_desktop_adapter,
    detect_platform,
)


def _action() -> PlannerAction:
    return PlannerAction(kind=ActionKind.UIA_FIND_WINDOW, observed_target_id="Notepad")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("adapter_cls", "platform_name"),
    [
        (MacAccessibilityAdapter, "macos"),
        (LinuxATSPIAdapter, "linux"),
    ],
)
async def test_unsupported_adapter_refuses_connect_and_actions(adapter_cls, platform_name):
    adapter = adapter_cls()
    assert await adapter.connect("Notes") is False
    assert adapter.connected is False

    state = await adapter.get_state()
    assert state["supported"] is False
    assert state["status"] == "unsupported"
    assert state["platform"] == platform_name
    assert state["error"]

    result = await adapter.execute_action(_action(), RunContext())
    assert result.status == ActionStatus.FAILED
    assert result.error == adapter.reason
    assert result.observed_state["status"] == "unsupported"


def test_factory_selects_placeholder_adapters_off_windows(monkeypatch):
    monkeypatch.setattr(
        "wtp_operator.platforms.detect_platform",
        lambda: type("Info", (), {"system": "darwin", "has_display": True})(),
    )
    assert isinstance(create_desktop_adapter(), MacAccessibilityAdapter)

    monkeypatch.setattr(
        "wtp_operator.platforms.detect_platform",
        lambda: type("Info", (), {"system": "linux", "has_display": True})(),
    )
    assert isinstance(create_desktop_adapter(), LinuxATSPIAdapter)


def test_detect_platform_reports_an_accessibility_backend():
    info = detect_platform()
    assert info.system
    if info.system == "windows":
        assert info.accessibility_backend == "uia"
    elif info.system == "darwin":
        assert info.accessibility_backend == "ax"
    elif info.system == "linux":
        assert info.accessibility_backend == "at-spi"
