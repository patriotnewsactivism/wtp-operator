"""
Audit logging for WTP Operator.
Redacted local audit log - no secrets, no full state dumps.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any
from loguru import logger

from wtp_operator.core.models import AuditEntry, ActionKind, ActionStatus
from wtp_operator.core.config import get_settings


class AuditLogger:
    """Thread-safe audit logger with rotation."""

    def __init__(self, log_dir: Path | None = None, max_logs: int = 30):
        self.settings = get_settings()
        self.log_dir = log_dir or Path(self.settings.app.audit_log_dir)
        self.max_logs = max_logs
        self._lock = threading.Lock()
        self._current_file: Path | None = None
        self._file_handle = None
        self._rotate()

    def _rotate(self) -> None:
        """Rotate log file daily."""
        today = datetime.utcnow().strftime("%Y-%m-%d")
        self._current_file = self.log_dir / f"audit_{today}.jsonl"
        if self._file_handle:
            self._file_handle.close()
        self._file_handle = open(self._current_file, "a", encoding="utf-8")
        self._cleanup_old()

    def _cleanup_old(self) -> None:
        """Remove old log files beyond max_logs."""
        try:
            log_files = sorted(self.log_dir.glob("audit_*.jsonl"))
            while len(log_files) > self.max_logs:
                oldest = log_files.pop(0)
                oldest.unlink(missing_ok=True)
        except Exception as e:
            logger.warning(f"Failed to cleanup old audit logs: {e}")

    def log(self, entry: AuditEntry) -> None:
        """Write audit entry to log."""
        with self._lock:
            # Check if we need to rotate (new day)
            today = datetime.utcnow().strftime("%Y-%m-%d")
            expected_file = self.log_dir / f"audit_{today}.jsonl"
            if self._current_file != expected_file:
                self._rotate()

            line = entry.model_dump_json()
            self._file_handle.write(line + "\n")
            self._file_handle.flush()

    def log_action(
        self,
        run_id: str,
        action_id: str,
        action_kind: ActionKind,
        target: str,
        status: ActionStatus,
        preconditions_met: bool,
        result_matches: bool,
        error: str | None,
        duration_ms: int,
    ) -> None:
        """Convenience method to log an action."""
        entry = AuditEntry(
            run_id=run_id,
            action_id=action_id,
            timestamp=datetime.utcnow(),
            action_kind=action_kind,
            target=target,
            status=status,
            preconditions_met=preconditions_met,
            result_matches=result_matches,
            error=error,
            duration_ms=duration_ms,
        )
        self.log(entry)

    def close(self) -> None:
        """Close the log file."""
        with self._lock:
            if self._file_handle:
                self._file_handle.close()
                self._file_handle = None


# Global audit logger instance
_audit_logger: AuditLogger | None = None
_audit_lock = threading.Lock()


def get_audit_logger() -> AuditLogger:
    """Get or create global audit logger."""
    global _audit_logger
    with _audit_lock:
        if _audit_logger is None:
            _audit_logger = AuditLogger()
        return _audit_logger


def shutdown_audit_logger() -> None:
    """Shutdown global audit logger."""
    global _audit_logger
    with _audit_lock:
        if _audit_logger:
            _audit_logger.close()
            _audit_logger = None