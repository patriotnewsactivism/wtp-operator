"""The fixed catalog of actions the remote desk may ask a computer to perform."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import cast

from wtp_operator.desktop_actions import Action, DesktopAction, Target


@dataclass(frozen=True)
class RemoteAction:
    key: str
    label: str
    needs_draft_id: bool = False
    confirm: bool = False
    description: str = ""


ALL_ACTIONS: dict[str, RemoteAction] = {
    "system.status": RemoteAction(
        "system.status", "Check status", description="Confirm the computer answers"
    ),
    "news.drafts.open": RemoteAction(
        "news.drafts.open", "Open news drafts", description="Open the WordPress draft list"
    ),
    "news.draft.open": RemoteAction(
        "news.draft.open",
        "Open a draft",
        needs_draft_id=True,
        description="Open one WordPress draft by its post ID",
    ),
    "editor.resolve.open": RemoteAction(
        "editor.resolve.open",
        "Open DaVinci Resolve",
        confirm=True,
        description="Launch the video editor",
    ),
    "editor.final_cut.open": RemoteAction(
        "editor.final_cut.open",
        "Open Final Cut Pro",
        confirm=True,
        description="Launch the video editor",
    ),
}

DESKTOP_PLATFORMS = {"windows": "win32", "linux-mint": "linux", "mac-mini": "darwin"}

TARGET_LABELS: dict[str, str] = {
    "linux-mint": "Linux Mint",
    "windows": "Windows PC",
    "mac-mini": "Mac mini",
    "hermes-contabo": "Hermes server",
    "vast-production": "Vast GPU worker",
}

CAPABILITIES: dict[str, tuple[str, ...]] = {
    "windows": ("system.status", "news.drafts.open", "news.draft.open", "editor.resolve.open"),
    "mac-mini": (
        "system.status",
        "news.drafts.open",
        "news.draft.open",
        "editor.resolve.open",
        "editor.final_cut.open",
    ),
    "linux-mint": ("system.status", "news.drafts.open", "news.draft.open", "editor.resolve.open"),
    "hermes-contabo": ("system.status",),
    "vast-production": ("system.status",),
}


def actions_for(target: str) -> list[dict[str, object]]:
    """Describe the actions a given computer accepts, for the phone UI."""
    return [asdict(ALL_ACTIONS[key]) for key in CAPABILITIES.get(target, ())]


def build_request(target: str, action: str, draft_id: int | None = None) -> DesktopAction:
    """Validate a remote request against the same schema the local runner uses."""
    if action not in CAPABILITIES.get(target, ()):
        raise ValueError(f"{TARGET_LABELS.get(target, target)} does not accept that action")
    return DesktopAction(
        target=cast(Target, target), action=cast(Action, action), draft_id=draft_id
    )


def simulate_execution(target: str, action: str, draft_id: int | None = None) -> tuple[str, str]:
    """Result a demo computer reports back, without touching any operating system."""
    build_request(target, action, draft_id)
    if action == "system.status":
        return "done", "reachable"
    if action == "news.drafts.open":
        return "done", "launch_requested: WTP News drafts"
    if action == "news.draft.open":
        return "done", f"launch_requested: draft {draft_id}"
    if action == "editor.final_cut.open":
        return "done", "launch_requested: Final Cut Pro"
    return "done", "launch_requested: DaVinci Resolve"
