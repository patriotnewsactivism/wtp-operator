"""SQLite persistence for the remote desk: devices, pairings and commands."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pairings (
    id TEXT PRIMARY KEY,
    code_hash TEXT NOT NULL,
    name TEXT NOT NULL,
    target TEXT NOT NULL,
    expires_at REAL NOT NULL,
    used INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    target TEXT NOT NULL,
    token_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_seen TEXT,
    demo INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS commands (
    id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    action TEXT NOT NULL,
    draft_id INTEGER,
    status TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS commands_device_status ON commands (device_id, status);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    """Thin, thread-safe SQLite wrapper. One connection per operation."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            yield conn

    def init(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, self._connect() as conn:
            conn.executescript(SCHEMA)

    # --- settings -------------------------------------------------------
    def get_setting(self, key: str) -> str | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_setting(self, key: str, value: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def init_setting(self, key: str, value: str) -> bool:
        with self._lock, self._connect() as conn:
            return bool(conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (key, value)
            ).rowcount)

    # --- preset info ----------------------------------------------------
    def get_profile(self) -> dict[str, str]:
        raw = self.get_setting("profile")
        if not raw:
            return {}
        try:
            fields = json.loads(raw)
        except ValueError:
            return {}
        return fields if isinstance(fields, dict) else {}

    def set_profile(self, fields: dict[str, str]) -> None:
        self.set_setting("profile", json.dumps(fields, sort_keys=True))

    # --- pairings -------------------------------------------------------
    def create_pairing(self, code_hash: str, name: str, target: str, ttl: int = 900) -> str:
        pairing_id = uuid.uuid4().hex
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO pairings (id, code_hash, name, target, expires_at) VALUES (?, ?, ?, ?, ?)",
                (pairing_id, code_hash, name, target, time.time() + ttl),
            )
        return pairing_id

    def consume_pairing(self, code_hash: str, allow_target=None) -> sqlite3.Row | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM pairings WHERE code_hash = ? AND used = 0", (code_hash,)
            ).fetchone()
            if row is None or row["expires_at"] < time.time() or (allow_target and not allow_target(row["target"])):
                return None
            conn.execute("UPDATE pairings SET used = 1 WHERE id = ?", (row["id"],))
        return row

    # --- devices --------------------------------------------------------
    def add_device(self, name: str, target: str, token_hash: str, demo: bool = False) -> dict:
        device_id = uuid.uuid4().hex
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO devices (id, name, target, token_hash, created_at, last_seen, demo) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (device_id, name, target, token_hash, _now(), _now(), int(demo)),
            )
        return self.get_device(device_id)  # type: ignore[return-value]

    def get_device(self, device_id: str) -> dict | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
        return dict(row) if row else None

    def device_by_token(self, token_hash: str) -> dict | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM devices WHERE token_hash = ?", (token_hash,)
            ).fetchone()
        return dict(row) if row else None

    def list_devices(self) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM devices ORDER BY demo DESC, created_at").fetchall()
        return [dict(row) for row in rows]

    def demo_device(self) -> dict | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM devices WHERE demo = 1 LIMIT 1").fetchone()
        return dict(row) if row else None

    def touch_device(self, device_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE devices SET last_seen = ? WHERE id = ?", (_now(), device_id))

    def remove_device(self, device_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM devices WHERE id = ?", (device_id,))
            conn.execute("DELETE FROM commands WHERE device_id = ?", (device_id,))

    # --- commands -------------------------------------------------------
    def create_command(self, device_id: str, action: str, draft_id: int | None) -> dict:
        command_id = uuid.uuid4().hex
        now = _now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO commands (id, device_id, action, draft_id, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'queued', ?, ?)",
                (command_id, device_id, action, draft_id, now, now),
            )
        return self.get_command(command_id)  # type: ignore[return-value]

    def get_command(self, command_id: str) -> dict | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM commands WHERE id = ?", (command_id,)).fetchone()
        return dict(row) if row else None

    def pending_commands(self, device_id: str) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM commands WHERE device_id = ? AND status = 'queued' ORDER BY created_at",
                (device_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def mark_delivered(self, command_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE commands SET status = 'delivered', updated_at = ? WHERE id = ?",
                (_now(), command_id),
            )

    def finish_command(self, command_id: str, status: str, detail: str | None) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE commands SET status = ?, detail = ?, updated_at = ? WHERE id = ?",
                (status, detail, _now(), command_id),
            )

    def expire_stale(self, seconds: int = 120) -> int:
        """A command nobody picked up (or never reported back) is not still on its way."""
        cutoff = (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "UPDATE commands SET status = 'failed', detail = ?, updated_at = ? "
                "WHERE status IN ('queued', 'delivered') AND created_at <= ?",
                ("No answer from the computer", _now(), cutoff),
            )
            return cursor.rowcount

    def recent_commands(self, limit: int = 30) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT c.*, d.name AS device_name FROM commands c "
                "LEFT JOIN devices d ON d.id = c.device_id "
                "ORDER BY c.created_at DESC, c.rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]
