"""The agent that runs on each computer and carries out the phone's requests."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

import httpx

from wtp_operator.desktop_actions import run_action
from wtp_operator.remote import actions as catalog

DEFAULT_CONFIG = Path(os.environ.get("WTP_REMOTE_AGENT_CONFIG", "~/.wtp-remote/agent.json")).expanduser()


def load_config(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_config(path: Path, config: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    with contextlib.suppress(OSError):
        path.chmod(0o600)


def register(client: httpx.Client, hub: str, code: str, name: str) -> dict:
    response = client.post(
        f"{hub}/api/agent/register",
        json={"code": code, "name": name, "platform": platform.system().lower()},
    )
    if response.status_code != 200:
        raise SystemExit(f"Pairing failed: {_error(response)}")
    return response.json()


def execute(command: dict, target: str) -> tuple[str, str]:
    """Run one requested action locally, using the same validated runner as the CLI."""
    try:
        request = catalog.build_request(target, command["action"], command.get("draft_id"))
        result = run_action(request)
    except ValueError as exc:
        return "failed", str(exc)
    except RuntimeError as exc:
        return "failed", str(exc)
    except (OSError, subprocess.SubprocessError):
        return "failed", "The operating system could not launch the target"
    return "done", result.get("target") or result.get("status", "ok")


def _error(response: httpx.Response) -> str:
    try:
        return str(response.json().get("detail", response.text))
    except ValueError:
        return response.text


def serve(config: dict, once: bool, interval: float) -> int:
    hub = config["hub"].rstrip("/")
    headers = {"Authorization": f"Bearer {config['token']}"}
    target = config["target"]
    print(f"Remote agent for {config['name']} ({target}) -> {hub}")
    if target == "windows" and sys.platform == "win32" and not once:
        from wtp_operator.remote.live_agent import start

        start(config)
    with httpx.Client(headers=headers, timeout=30) as client:
        while True:
            try:
                poll = client.post(f"{hub}/api/agent/poll")
                if poll.status_code == 401:
                    print("The desk no longer recognises this computer. Pair it again.")
                    return 1
                poll.raise_for_status()
                for command in poll.json().get("commands", []):
                    status, detail = execute(command, target)
                    print(f"  {command['action']}: {status} ({detail})")
                    client.post(
                        f"{hub}/api/agent/report",
                        json={"command_id": command["id"], "status": status, "detail": detail},
                    )
            except httpx.HTTPError as exc:
                print(f"Hub unreachable: {exc}", file=sys.stderr)
            if once:
                return 0
            time.sleep(interval)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="wtp-remote-agent",
        description="Let the WTP Remote Desk on your phone control this computer.",
    )
    parser.add_argument("--hub", help="Public URL of your remote desk, e.g. https://desk.example.com")
    parser.add_argument("--code", help="Pairing code shown on the phone")
    parser.add_argument("--name", default=platform.node() or "Studio computer")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--once", action="store_true", help="Run one poll cycle and exit")
    parser.add_argument("--interval", type=float, default=3.0, help="Seconds between polls")
    args = parser.parse_args(argv)

    config_path = Path(args.config).expanduser()
    config = load_config(config_path)
    if config is None:
        if not args.hub or not args.code:
            parser.error("First run needs --hub and --code from the pairing screen")
        with httpx.Client(timeout=30) as client:
            registered = register(client, args.hub.rstrip("/"), args.code, args.name)
        config = {
            "hub": args.hub.rstrip("/"),
            "token": registered["token"],
            "device_id": registered["device_id"],
            "name": registered["name"],
            "target": registered["target"],
        }
        save_config(config_path, config)
        print(f"Paired as {config['name']} ({config['target']}). Saved to {config_path}")

    return serve(config, args.once, args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
