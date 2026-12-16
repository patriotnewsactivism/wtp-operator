"""Bounded, read-only status check for the local Premiere MCP installation."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path


def check_status() -> str:
    local = os.environ.get("LOCALAPPDATA")
    if os.name != "nt" or not local:
        return "Premiere MCP status is available only on the configured Windows computer."
    script = Path(local) / "WTP" / "PremiereMCP" / "check-premiere.cjs"
    node = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs" / "node.exe"
    if not (script.is_file() and node.is_file()):
        return "The local Premiere MCP status helper or Node.js is not installed."
    try:
        process = subprocess.run(
            [str(node), str(script)], cwd=script.parent,
            capture_output=True, encoding="utf-8", errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=90, check=True,
        )
        result = json.loads(process.stdout.strip().splitlines()[-1])
        data = result["structuredContent"]["data"]
        check = data["safeCheck"]
        if check.get("readOnly") is not True or check.get("mutatesProject") is not False:
            return "Premiere MCP did not return a verified read-only check."
        parts = {item["id"]: item for item in data["components"]}
        connector = parts["premiere_connector"]
        if connector["state"] != "ready":
            return f"Premiere MCP server responds, but the Premiere connector is not ready ({connector['code']})."
        project = parts["active_project"]
        sequence = parts["active_sequence"]
        if sequence["state"] == "ready":
            return "Premiere connector responds. An active project and sequence are ready."
        if project["state"] == "ready":
            return "Premiere connector responds. The project is open but has no active sequence."
        return "Premiere connector responds. Open a project and sequence to check timeline access."
    except subprocess.TimeoutExpired:
        return "Premiere MCP did not respond before the read-only check timed out."
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError, TypeError, IndexError):
        return "The local Premiere MCP check failed. No edit command was sent."



