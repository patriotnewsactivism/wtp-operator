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
from wtp_operator.remote.ssh import FleetError, get_host, run_command, test_host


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
