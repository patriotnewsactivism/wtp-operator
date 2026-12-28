"""Run one Atlas desktop action on the computer selected by the caller."""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


Action = Literal[
    "news.drafts.open", "news.draft.open", "editor.resolve.open", "editor.final_cut.open", "system.status",
]
Target = Literal["windows", "linux-mint", "mac-mini", "hermes-contabo", "vast-production"]
WORDPRESS_ADMIN = "https://www.wtpnews.org/wp-admin"
VAST_INSTANCE = "61836213"


class DesktopAction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    target: Target
    action: Action
    draft_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def check_draft_id(self) -> DesktopAction:
        if (self.action == "news.draft.open") != (self.draft_id is not None):
            raise ValueError("Only opening a specific draft requires a draft ID")
        if self.target in ("hermes-contabo", "vast-production") and self.action != "system.status":
            raise ValueError("This remote target currently accepts status checks only")
        if self.action == "editor.final_cut.open" and self.target != "mac-mini":
            raise ValueError("Final Cut Pro belongs to the Mac target")
        return self


def run_action(request: DesktopAction) -> dict[str, str]:
    system = platform.system()
    if request.target in ("hermes-contabo", "vast-production"):
        return _remote_status(request.target)

    expected = {"windows": "Windows", "linux-mint": "Linux", "mac-mini": "Darwin"}[request.target]
    if system != expected:
        raise RuntimeError("Send this action to the selected computer's local operator")
    if request.action == "system.status":
        return {"status": "reachable", "target": request.target}

    if request.action.startswith("news."):
        page = (
            f"post.php?post={request.draft_id}&action=edit"
            if request.action == "news.draft.open"
            else "edit.php?post_status=draft&post_type=post"
        )
        target = f"{WORDPRESS_ADMIN}/{page}"
        if system == "Windows":
            os.startfile(target)
        elif system == "Linux":
            subprocess.Popen(["xdg-open", target], start_new_session=True)
        else:
            _open_on_mac(target)
        return {"status": "launch_requested", "target": "WTP News drafts"}

    if request.action == "editor.final_cut.open":
        _open_on_mac("-a", "Final Cut Pro")
        return {"status": "launch_requested", "target": "Final Cut Pro"}

    if system == "Windows":
        install = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        resolve = install / "Blackmagic Design" / "DaVinci Resolve" / "Resolve.exe"
        if not resolve.is_file():
            raise RuntimeError("DaVinci Resolve was not found on this computer")
        subprocess.Popen([str(resolve)], cwd=resolve.parent)
    elif system == "Linux":
        resolve = Path("/opt/resolve/bin/resolve")
        if not resolve.is_file():
            raise RuntimeError("DaVinci Resolve was not found on this computer")
        subprocess.Popen([str(resolve)], cwd=resolve.parent, start_new_session=True)
    else:
        _open_on_mac("-a", "DaVinci Resolve")
    return {"status": "launch_requested", "target": "DaVinci Resolve"}


def _remote_status(target: Target) -> dict[str, str]:
    try:
        stdout = _alias_remote_stdout(target)
    except (RuntimeError, OSError, subprocess.SubprocessError):
        fleet = _fleet_remote_status(target)
        if fleet is not None:
            return fleet
        raise RuntimeError(
            f"Could not reach {target} over its configured SSH connection"
        ) from None
    return _status_from_report(target, stdout)


def _alias_remote_stdout(target: Target) -> str:
    ssh = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5"]
    if target == "hermes-contabo":
        command = [*ssh, "hermes-contabo", "true"]
    else:
        command = [
            *ssh, "vast-production",
            'printf "%s\\n" "$CONTAINER_ID"; nvidia-smi --query-gpu=name --format=csv,noheader',
        ]
    report = subprocess.run(command, capture_output=True, text=True, timeout=15)
    if report.returncode:
        raise RuntimeError(f"Could not reach {target} over its configured SSH connection")
    return report.stdout


def _fleet_remote_status(target: Target) -> dict[str, str] | None:
    """Retry a hardcoded remote target through the shared computers.json fleet."""
    from wtp_operator.remote.ssh import FleetError, get_host, run_command

    try:
        host = get_host(target)
    except FleetError:
        return None
    if host is None:
        return None
    command = (
        "true"
        if target == "hermes-contabo"
        else 'printf "%s\\n" "$CONTAINER_ID"; nvidia-smi --query-gpu=name --format=csv,noheader'
    )
    try:
        result = run_command(host, command, timeout=15)
    except FleetError as exc:
        raise RuntimeError(f"Could not reach {target} over its configured SSH connection") from exc
    if result.code:
        raise RuntimeError(f"Could not reach {target} over its configured SSH connection")
    return _status_from_report(target, result.stdout)


def _status_from_report(target: Target, stdout: str) -> dict[str, str]:
    if target == "hermes-contabo":
        return {"status": "reachable", "target": target}

    lines = stdout.splitlines()
    if not lines or lines[0].strip() != VAST_INSTANCE or not any("RTX 4090" in line for line in lines[1:]):
        raise RuntimeError("Vast SSH answered but did not verify the assigned production instance and GPU")
    return {"status": "reachable", "target": target, "instance": VAST_INSTANCE, "gpu": "RTX 4090"}


def _open_on_mac(*args: str) -> None:
    result = subprocess.run(["/usr/bin/open", *args], capture_output=True, timeout=15)
    if result.returncode:
        raise RuntimeError("macOS could not open the requested app or page")


def main() -> int:
    """Accept a single JSON action from a trusted local launcher over stdin."""
    data = sys.stdin.buffer.read(4097)
    if len(data) > 4096:
        print(json.dumps({"status": "rejected", "error": "Request is too large"}))
        return 2
    try:
        request = DesktopAction.model_validate_json(data)
    except ValidationError:
        print(json.dumps({"status": "rejected", "error": "Unsupported or invalid desktop action"}))
        return 2
    try:
        result = run_action(request)
    except RuntimeError as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}))
        return 1
    except (OSError, subprocess.SubprocessError):
        print(json.dumps({"status": "failed", "error": "The operating system could not launch the target"}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
