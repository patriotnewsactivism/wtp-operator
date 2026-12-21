"""Async persistence for the remote desk and its control-plane jobs."""

from __future__ import annotations

import json
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

TABLES = {
    "settings": "wtp_remote_settings",
    "pairings": "wtp_remote_pairings",
    "devices": "wtp_remote_devices",
    "commands": "wtp_remote_commands",
    "jobs": "wtp_remote_jobs",
}

SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pairings (
        id TEXT PRIMARY KEY,
        code_hash TEXT NOT NULL,
        name TEXT NOT NULL,
        target TEXT NOT NULL,
        expires_at DOUBLE PRECISION NOT NULL,
        used SMALLINT NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS devices (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        target TEXT NOT NULL,
        token_hash TEXT NOT NULL,
        created_at TEXT NOT NULL,
        last_seen TEXT,
        demo SMALLINT NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS commands (
        id TEXT PRIMARY KEY,
        device_id TEXT NOT NULL,
        action TEXT NOT NULL,
        draft_id INTEGER,
        status TEXT NOT NULL,
        detail TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY,
        device TEXT NOT NULL,
        command TEXT NOT NULL,
        status TEXT NOT NULL,
        result TEXT,
        updated DOUBLE PRECISION NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS wtp_remote_commands_device_status ON commands (device_id, status)",
)

_SCHEMA_LOCK_ID = 0x5754504F505F5631


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    """Async Postgres store in production, with an async SQLite adapter for local use."""

    def __init__(self, path: Path | None = None, database_url: str | None = None):
        self.path = Path(path) if path is not None else None
        self.database_url = database_url
        self._pool: Any = None
        self._sqlite: Any = None
        self._lock: Any = None

    def _sql(self, query: str) -> str:
        if not self.database_url:
            return query
        for local, remote in TABLES.items():
            query = re.sub(rf"\b{local}\b", remote, query)
        index = 0

        def placeholder(_match: re.Match[str]) -> str:
            nonlocal index
            index += 1
            return f"${index}"

        return re.sub(r"\?", placeholder, query)

    async def init(self) -> None:
        import asyncio

        if self.database_url:
            import asyncpg

            self._pool = await asyncpg.create_pool(
                dsn=self.database_url,
                min_size=1,
                max_size=5,
                command_timeout=15,
            )
            async with self._pool.acquire() as connection, connection.transaction():
                await connection.execute("SELECT pg_advisory_xact_lock($1)", _SCHEMA_LOCK_ID)
                for statement in SCHEMA:
                    await connection.execute(self._sql(statement))
            return

        import aiosqlite

        if self.path is None:
            raise RuntimeError("A local SQLite path or DATABASE_URL is required")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()
        self._sqlite = await aiosqlite.connect(self.path, timeout=10)
        self._sqlite.row_factory = aiosqlite.Row
        await self._sqlite.execute("PRAGMA journal_mode=WAL")
        for statement in SCHEMA:
            await self._sqlite.execute(statement)
        await self._sqlite.commit()

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
        if self._sqlite is not None:
            await self._sqlite.close()
            self._sqlite = None

    async def _fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        query = self._sql(query)
        if self._pool is not None:
            return [dict(row) for row in await self._pool.fetch(query, *args)]
        if self._sqlite is None:
            raise RuntimeError("The remote desk store has not been initialized")
        async with self._lock:
            cursor = await self._sqlite.execute(query, args)
            rows = [dict(row) for row in await cursor.fetchall()]
            await self._sqlite.commit()
            return rows

    async def _fetchrow(self, query: str, *args: Any) -> dict[str, Any] | None:
        rows = await self._fetch(query, *args)
        return rows[0] if rows else None

    async def _execute(self, query: str, *args: Any) -> str | int:
        query = self._sql(query)
        if self._pool is not None:
            return await self._pool.execute(query, *args)
        if self._sqlite is None:
            raise RuntimeError("The remote desk store has not been initialized")
        async with self._lock:
            cursor = await self._sqlite.execute(query, args)
            await self._sqlite.commit()
            return cursor.rowcount

    # --- settings -------------------------------------------------------
    async def get_setting(self, key: str) -> str | None:
        row = await self._fetchrow("SELECT value FROM settings WHERE key = ?", key)
        return row["value"] if row else None

    async def set_setting(self, key: str, value: str) -> None:
        await self._execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            key,
            value,
        )

    async def init_setting(self, key: str, value: str) -> bool:
        row = await self._fetchrow(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO NOTHING RETURNING key",
            key,
            value,
        )
        return row is not None

    async def get_profile(self) -> dict[str, str]:
        raw = await self.get_setting("profile")
        if not raw:
            return {}
        try:
            fields = json.loads(raw)
        except ValueError:
            return {}
        return fields if isinstance(fields, dict) else {}

    async def set_profile(self, fields: dict[str, str]) -> None:
        await self.set_setting("profile", json.dumps(fields, sort_keys=True))

    # --- pairings -------------------------------------------------------
    async def create_pairing(self, code_hash: str, name: str, target: str, ttl: int = 900) -> str:
        pairing_id = uuid.uuid4().hex
        await self._execute(
            "INSERT INTO pairings (id, code_hash, name, target, expires_at) VALUES (?, ?, ?, ?, ?)",
            pairing_id,
            code_hash,
            name,
            target,
            time.time() + ttl,
        )
        return pairing_id

    async def consume_pairing(self, code_hash: str, allow_target=None) -> dict[str, Any] | None:
        row = await self._fetchrow(
            "SELECT * FROM pairings WHERE code_hash = ? AND used = 0",
            code_hash,
        )
        if (
            row is None
            or row["expires_at"] < time.time()
            or (allow_target and not allow_target(row["target"]))
        ):
            return None
        consumed = await self._fetchrow(
            "UPDATE pairings SET used = 1 WHERE id = ? AND used = 0 "
            "AND expires_at >= ? RETURNING id",
            row["id"],
            time.time(),
        )
        return row if consumed else None

    # --- devices --------------------------------------------------------
    async def add_device(
        self, name: str, target: str, token_hash: str, demo: bool = False
    ) -> dict[str, Any]:
        device_id = uuid.uuid4().hex
        now = _now()
        await self._execute(
            "INSERT INTO devices (id, name, target, token_hash, created_at, last_seen, demo) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            device_id,
            name,
            target,
            token_hash,
            now,
            now,
            int(demo),
        )
        row = await self.get_device(device_id)
        if row is None:
            raise RuntimeError("The new device was not persisted")
        return row

    async def get_device(self, device_id: str) -> dict[str, Any] | None:
        return await self._fetchrow("SELECT * FROM devices WHERE id = ?", device_id)

    async def device_by_token(self, token_hash: str) -> dict[str, Any] | None:
        return await self._fetchrow("SELECT * FROM devices WHERE token_hash = ?", token_hash)

    async def list_devices(self) -> list[dict[str, Any]]:
        return await self._fetch("SELECT * FROM devices ORDER BY demo DESC, created_at")

    async def demo_device(self) -> dict[str, Any] | None:
        return await self._fetchrow("SELECT * FROM devices WHERE demo = 1 LIMIT 1")

    async def touch_device(self, device_id: str) -> None:
        await self._execute("UPDATE devices SET last_seen = ? WHERE id = ?", _now(), device_id)

    async def remove_device(self, device_id: str) -> None:
        await self._execute("DELETE FROM devices WHERE id = ?", device_id)
        await self._execute("DELETE FROM commands WHERE device_id = ?", device_id)

    # --- desk commands --------------------------------------------------
    async def create_command(
        self, device_id: str, action: str, draft_id: int | None
    ) -> dict[str, Any]:
        command_id = uuid.uuid4().hex
        now = _now()
        await self._execute(
            "INSERT INTO commands (id, device_id, action, draft_id, "
            "status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'queued', ?, ?)",
            command_id,
            device_id,
            action,
            draft_id,
            now,
            now,
        )
        row = await self.get_command(command_id)
        if row is None:
            raise RuntimeError("The new command was not persisted")
        return row

    async def get_command(self, command_id: str) -> dict[str, Any] | None:
        return await self._fetchrow("SELECT * FROM commands WHERE id = ?", command_id)

    async def pending_commands(self, device_id: str) -> list[dict[str, Any]]:
        return await self._fetch(
            "SELECT * FROM commands WHERE device_id = ? AND status = 'queued' ORDER BY created_at",
            device_id,
        )

    async def mark_delivered(self, command_id: str) -> None:
        await self._execute(
            "UPDATE commands SET status = 'delivered', updated_at = ? WHERE id = ?",
            _now(),
            command_id,
        )

    async def finish_command(self, command_id: str, status: str, detail: str | None) -> None:
        await self._execute(
            "UPDATE commands SET status = ?, detail = ?, updated_at = ? WHERE id = ?",
            status,
            detail,
            _now(),
            command_id,
        )

    async def expire_stale(self, seconds: int = 120) -> int:
        cutoff = (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat(timespec="seconds")
        result = await self._execute(
            "UPDATE commands SET status = 'failed', detail = ?, updated_at = ? "
            "WHERE status IN ('queued', 'delivered') AND created_at <= ?",
            "No answer from the computer",
            _now(),
            cutoff,
        )
        if isinstance(result, int):
            return result
        match = re.search(r"\d+$", result)
        return int(match.group()) if match else 0

    async def recent_commands(self, limit: int = 30) -> list[dict[str, Any]]:
        return await self._fetch(
            "SELECT c.*, d.name AS device_name FROM commands c "
            "LEFT JOIN devices d ON d.id = c.device_id "
            "ORDER BY c.created_at DESC, c.id DESC LIMIT ?",
            limit,
        )

    # --- control-plane jobs --------------------------------------------
    async def get_job(self, job_id: str) -> dict[str, Any] | None:
        return await self._fetchrow("SELECT * FROM jobs WHERE id = ?", job_id)

    async def create_job_if_absent(
        self, job_id: str, device: str, command: str
    ) -> dict[str, Any] | None:
        return await self._fetchrow(
            "INSERT INTO jobs (id, device, command, status, result, updated) "
            "VALUES (?, ?, ?, 'running', NULL, ?) ON CONFLICT(id) DO NOTHING RETURNING *",
            job_id,
            device,
            command,
            time.time(),
        )

    async def update_job(self, job_id: str, status: str, result: str | None) -> None:
        await self._execute(
            "UPDATE jobs SET status = ?, result = ?, updated = ? WHERE id = ?",
            status,
            result,
            time.time(),
            job_id,
        )

    async def verify_job(self, job_id: str, result: str) -> None:
        await self._execute(
            "UPDATE jobs SET status = 'completed', result = ?, updated = ? "
            "WHERE id = ? AND status = 'reported'",
            result,
            time.time(),
            job_id,
        )

    async def interrupt_running_jobs(self) -> None:
        await self._execute(
            "UPDATE jobs SET status = 'interrupted', "
            "result = 'Hub restarted; verify the outcome before retrying.', updated = ? "
            "WHERE status IN ('running', 'needs_approval')",
            time.time(),
        )
