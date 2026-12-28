"""Approval-gated, audited execution of SSH fleet commands."""
from __future__ import annotations

import asyncio
import os
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from wtp_operator.approval import ApprovalGate
from wtp_operator.core.audit import AuditLogger
from wtp_operator.core.config import get_settings
from wtp_operator.core.models import ActionKind, ActionStatus, PlannerAction
from wtp_operator.remote.ssh import (
    FleetError,
    FleetHost,
    get_host,
    load_registry,
    registry_active_name,
    registry_path,
    run_command,
    ssh_ready,
    test_host,
)

MAX_HUB_OUTPUT = 64_000
DEFAULT_HUB_TIMEOUT = 60.0
MAX_HUB_TIMEOUT = 120.0
MIN_HUB_TIMEOUT = 1.0

PERSISTENT_HUB_MESSAGE = (
    "Live desktop and the SSH fleet need the persistent hub on a tailnet host "
    "with WTP_REMOTE_DESKTOP=1 and the shared computers.json registry. "
    "This desk cannot open those sessions."
)


def audit_log_dir() -> Path:
    settings = get_settings()
    if settings.app.audit_log_dir:
        return Path(settings.app.audit_log_dir)
    override = os.environ.get("WTP_AUDIT_LOG_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".wtp-operator" / "logs"


def _logger(log_dir: Path | None = None) -> AuditLogger:
    directory = log_dir or audit_log_dir()
    directory.mkdir(parents=True, exist_ok=True)
    return AuditLogger(log_dir=directory)


def _approve(action: PlannerAction, *, approved: bool, dry_run: bool) -> bool:
    gate = ApprovalGate(autopilot=False, dry_run=dry_run)

    def confirm(_request) -> asyncio.Future:
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        future.set_result(approved)
        return future

    gate.set_confirm_callback(confirm)
    return asyncio.run(gate.request_approval(action, {}))


def _audit(
    logger: AuditLogger,
    *,
    run_id: str,
    action: PlannerAction,
    status: ActionStatus,
    error: str | None,
    duration_ms: int,
    matched: bool,
) -> None:
    logger.log_action(
        run_id=run_id,
        action_id=action.action_id,
        action_kind=action.kind,
        target=action.observed_target_id,
        status=status,
        preconditions_met=True,
        result_matches=matched,
        error=error,
        duration_ms=duration_ms,
    )


def run_fleet_probe(
    name: str,
    *,
    dry_run: bool = False,
    log_dir: Path | None = None,
) -> dict[str, Any]:
    """Test SSH connectivity to a named host. Read-only; still audited."""
    run_id = f"fleet-{uuid.uuid4().hex[:12]}"
    action = PlannerAction(
        kind=ActionKind.FLEET_TEST,
        observed_target_id=name,
        arguments={"probe": "hostname"},
        run_id=run_id,
    )
    logger = _logger(log_dir)
    started = time.monotonic()
    try:
        host = get_host(name)
        if host is None:
            raise FleetError(f"there's no computer called {name}")
        if dry_run:
            _audit(
                logger,
                run_id=run_id,
                action=action,
                status=ActionStatus.SUCCESS,
                error=None,
                duration_ms=0,
                matched=True,
            )
            return {
                "status": "success",
                "title": f"Fleet test ({name})",
                "output": f"dry-run: would probe {host.user}@{host.address}:{host.port}",
            }
        result = test_host(host)
        duration_ms = int((time.monotonic() - started) * 1000)
        _audit(
            logger,
            run_id=run_id,
            action=action,
            status=ActionStatus.SUCCESS,
            error=None,
            duration_ms=duration_ms,
            matched=True,
        )
        hostname = result.output.splitlines()[0] if result.output else host.name
        return {
            "status": "success",
            "title": f"Fleet test ({name})",
            "output": f"{host.name} answered as {hostname}",
        }
    except FleetError as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        _audit(
            logger,
            run_id=run_id,
            action=action,
            status=ActionStatus.FAILED,
            error=str(exc),
            duration_ms=duration_ms,
            matched=False,
        )
        return {"status": "failed", "error": str(exc)}
    finally:
        logger.close()


def run_fleet_command(
    name: str,
    command: str,
    *,
    approved: bool = False,
    dry_run: bool = False,
    timeout: float = 60,
    log_dir: Path | None = None,
) -> dict[str, Any]:
    """Run one command after approval.py confirmation, then write an audit entry."""
    run_id = f"fleet-{uuid.uuid4().hex[:12]}"
    action = PlannerAction(
        kind=ActionKind.FLEET_RUN,
        observed_target_id=name,
        arguments={"command": command[:200]},
        run_id=run_id,
        timestamp=datetime.utcnow(),
    )
    logger = _logger(log_dir)
    started = time.monotonic()
    try:
        host = get_host(name)
        if host is None:
            raise FleetError(f"there's no computer called {name}")
        if not command.strip():
            raise FleetError("a command is required")

        allowed = _approve(action, approved=approved, dry_run=dry_run)
        if not allowed:
            _audit(
                logger,
                run_id=run_id,
                action=action,
                status=ActionStatus.BLOCKED,
                error="approval required",
                duration_ms=int((time.monotonic() - started) * 1000),
                matched=False,
            )
            return {
                "status": "blocked",
                "error": "approval required: pass --approve or confirm the prompt",
            }

        if dry_run:
            _audit(
                logger,
                run_id=run_id,
                action=action,
                status=ActionStatus.SUCCESS,
                error=None,
                duration_ms=0,
                matched=True,
            )
            return {
                "status": "success",
                "title": f"Fleet run ({name})",
                "output": f"dry-run: would run on {host.name}: {command}",
            }

        result = run_command(host, command, timeout=timeout)
        duration_ms = int((time.monotonic() - started) * 1000)
        ok = result.code == 0
        _audit(
            logger,
            run_id=run_id,
            action=action,
            status=ActionStatus.SUCCESS if ok else ActionStatus.FAILED,
            error=None if ok else (result.output[:200] or f"exit {result.code}"),
            duration_ms=duration_ms,
            matched=ok,
        )
        if not ok:
            return {
                "status": "failed",
                "error": f"{host.name} exited {result.code}",
                "output": result.output,
            }
        return {
            "status": "success",
            "title": f"Fleet run ({name})",
            "output": result.output or f"{host.name} finished",
        }
    except FleetError as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        _audit(
            logger,
            run_id=run_id,
            action=action,
            status=ActionStatus.FAILED,
            error=str(exc),
            duration_ms=duration_ms,
            matched=False,
        )
        return {"status": "failed", "error": str(exc)}
    finally:
        logger.close()


def serverless() -> bool:
    """True when this process cannot keep SSH sessions or a live desktop relay."""
    return (
        os.environ.get("VERCEL") == "1"
        or bool(os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))
        or os.environ.get("WTP_SERVERLESS") == "1"
    )


def _clip(text: str, limit: int = MAX_HUB_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n… truncated …"


def clamp_timeout(value: float | None, default: float = DEFAULT_HUB_TIMEOUT) -> float:
    if value is None:
        return default
    try:
        timeout = float(value)
    except (TypeError, ValueError) as exc:
        raise FleetError("timeout must be a number of seconds") from exc
    if timeout < MIN_HUB_TIMEOUT or timeout > MAX_HUB_TIMEOUT:
        raise FleetError(
            f"timeout must be between {MIN_HUB_TIMEOUT:g} and {MAX_HUB_TIMEOUT:g} seconds"
        )
    return timeout


def describe_host(host: FleetHost, *, active: str | None = None) -> dict[str, Any]:
    marked = bool(active) and host.name.lower() == active.lower()
    return {
        "name": host.name,
        "system": host.system,
        "address": host.address,
        "user": host.user,
        "port": host.port,
        "active": marked,
    }


def _unavailable(
    reason: str,
    message: str,
    *,
    computers: list[dict[str, Any]] | None = None,
    active: str | None = None,
    ssh: bool | None = None,
) -> dict[str, Any]:
    ready = ssh_ready() if ssh is None else ssh
    return {
        "available": False,
        "reason": reason,
        "message": message,
        "ssh": ready,
        "registry": str(registry_path()),
        "active": active,
        "computers": computers or [],
    }


def fleet_snapshot() -> dict[str, Any]:
    """Availability plus the shared registry, never raising for a missing fleet."""
    ssh = ssh_ready()
    computers: list[dict[str, Any]] = []
    active: str | None = None
    registry_error: str | None = None
    registry_present = False

    try:
        registry_present = registry_path().is_file()
        hosts = load_registry()
        active = registry_active_name()
        computers = [describe_host(host, active=active) for host in hosts]
    except FleetError as exc:
        registry_error = str(exc)
    except OSError as exc:
        registry_error = f"could not read the fleet registry at {registry_path()}: {exc}"

    if serverless():
        return _unavailable(
            "serverless",
            PERSISTENT_HUB_MESSAGE,
            computers=computers,
            active=active,
            ssh=ssh,
        )
    if registry_error:
        return _unavailable(
            "registry_error",
            registry_error,
            computers=[],
            active=None,
            ssh=ssh,
        )
    if not registry_present:
        return _unavailable(
            "no_registry",
            "No computers.json registry is mounted on this hub. "
            "Set CUA_COMPUTERS_FILE or CUA_DATA to the shared fleet registry.",
            ssh=ssh,
        )
    if not ssh:
        return _unavailable(
            "no_ssh",
            "The OpenSSH client (ssh) is not installed on this hub.",
            computers=computers,
            active=active,
            ssh=False,
        )
    try:
        from wtp_operator.remote.ssh import identity_file

        identity_file()
    except FleetError as exc:
        return _unavailable(
            "ssh_key",
            str(exc),
            computers=computers,
            active=active,
            ssh=ssh,
        )

    return {
        "available": True,
        "reason": None,
        "message": None,
        "ssh": True,
        "registry": str(registry_path()),
        "active": active,
        "computers": computers,
    }


def _require_available() -> dict[str, Any] | None:
    snapshot = fleet_snapshot()
    if snapshot["available"]:
        return None
    return {
        "available": False,
        "status": "unavailable",
        "reason": snapshot["reason"],
        "message": snapshot["message"],
        "error": snapshot["message"],
    }


def hub_test_host(name: str, *, log_dir: Path | None = None) -> dict[str, Any]:
    """Probe one fleet computer for the web desk. Session auth is the approval."""
    blocked = _require_available()
    if blocked:
        return blocked

    run_id = f"fleet-{uuid.uuid4().hex[:12]}"
    action = PlannerAction(
        kind=ActionKind.FLEET_TEST,
        observed_target_id=name,
        arguments={"probe": "hostname", "source": "hub"},
        run_id=run_id,
    )
    logger = _logger(log_dir)
    started = time.monotonic()
    try:
        host = get_host(name)
        if host is None:
            raise FleetError(f"there's no computer called {name}")
        result = test_host(host, max_output=MAX_HUB_OUTPUT)
        duration_ms = int((time.monotonic() - started) * 1000)
        _audit(
            logger,
            run_id=run_id,
            action=action,
            status=ActionStatus.SUCCESS,
            error=None,
            duration_ms=duration_ms,
            matched=True,
        )
        hostname = result.output.splitlines()[0] if result.output else host.name
        return {
            "available": True,
            "status": "success",
            "name": host.name,
            "hostname": hostname,
            "stdout": _clip(result.stdout),
            "stderr": _clip(result.stderr),
            "code": result.code,
            "seconds": round(result.seconds or (duration_ms / 1000), 3),
            "output": f"{host.name} answered as {hostname}",
        }
    except FleetError as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        _audit(
            logger,
            run_id=run_id,
            action=action,
            status=ActionStatus.FAILED,
            error=str(exc),
            duration_ms=duration_ms,
            matched=False,
        )
        missing = str(exc).startswith("there's no computer called")
        return {
            "available": True,
            "status": "failed",
            "name": name,
            "error": str(exc),
            "missing": missing,
            "seconds": round(duration_ms / 1000, 3),
        }
    finally:
        logger.close()


def hub_run_command(
    name: str,
    command: str,
    *,
    timeout: float | None = None,
    log_dir: Path | None = None,
) -> dict[str, Any]:
    """Run one command from the signed-in web desk and return full SSH output."""
    blocked = _require_available()
    if blocked:
        return blocked

    run_id = f"fleet-{uuid.uuid4().hex[:12]}"
    action = PlannerAction(
        kind=ActionKind.FLEET_RUN,
        observed_target_id=name,
        arguments={"command": command[:200], "source": "hub"},
        run_id=run_id,
        timestamp=datetime.utcnow(),
    )
    logger = _logger(log_dir)
    started = time.monotonic()
    try:
        host = get_host(name)
        if host is None:
            raise FleetError(f"there's no computer called {name}")
        if not command.strip():
            raise FleetError("a command is required")
        wait = clamp_timeout(timeout)
        result = run_command(host, command, timeout=wait, max_output=MAX_HUB_OUTPUT)
        duration_ms = int((time.monotonic() - started) * 1000)
        ok = result.code == 0
        _audit(
            logger,
            run_id=run_id,
            action=action,
            status=ActionStatus.SUCCESS if ok else ActionStatus.FAILED,
            error=None if ok else (result.output[:200] or f"exit {result.code}"),
            duration_ms=duration_ms,
            matched=ok,
        )
        return {
            "available": True,
            "status": "success" if ok else "failed",
            "name": host.name,
            "system": host.system,
            "command": command,
            "stdout": _clip(result.stdout),
            "stderr": _clip(result.stderr),
            "code": result.code,
            "seconds": round(result.seconds or (duration_ms / 1000), 3),
            "error": None if ok else f"{host.name} exited {result.code}",
        }
    except FleetError as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        _audit(
            logger,
            run_id=run_id,
            action=action,
            status=ActionStatus.FAILED,
            error=str(exc),
            duration_ms=duration_ms,
            matched=False,
        )
        message = str(exc)
        missing = message.startswith("there's no computer called")
        invalid = (not missing) and (
            message
            in {
                "a command is required",
                "timeout must be a number of seconds",
            }
            or message.startswith("timeout must be between")
            or "too long" in message
            or "cannot be sent" in message
        )
        return {
            "available": True,
            "status": "failed",
            "name": name,
            "error": message,
            "missing": missing,
            "invalid": invalid,
            "seconds": round(duration_ms / 1000, 3),
        }
    finally:
        logger.close()
