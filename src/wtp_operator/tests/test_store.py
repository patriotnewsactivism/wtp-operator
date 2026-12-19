from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace

from wtp_operator.remote.store import _SCHEMA_LOCK_ID, SCHEMA, Store


class RecordingTransaction:
    def __init__(self, events: list[object]):
        self.events = events

    async def __aenter__(self):
        self.events.append("transaction.begin")

    async def __aexit__(self, exc_type, exc, traceback):
        self.events.append("transaction.rollback" if exc_type else "transaction.commit")


class RecordingConnection:
    def __init__(self, events: list[object]):
        self.events = events

    def transaction(self):
        return RecordingTransaction(self.events)

    async def execute(self, query: str, *args):
        self.events.append(("execute", query, args))


class RecordingAcquire:
    def __init__(self, connection: RecordingConnection, events: list[object]):
        self.connection = connection
        self.events = events

    async def __aenter__(self):
        self.events.append("pool.acquire")
        return self.connection

    async def __aexit__(self, exc_type, exc, traceback):
        self.events.append("pool.release")


class RecordingPool:
    def __init__(self, events: list[object]):
        self.events = events
        self.connection = RecordingConnection(events)

    def acquire(self):
        return RecordingAcquire(self.connection, self.events)

    async def close(self):
        self.events.append("pool.close")


def test_postgres_schema_creation_is_serialized(monkeypatch):
    events: list[object] = []
    pool = RecordingPool(events)

    async def create_pool(**kwargs):
        assert kwargs["dsn"] == "postgresql://test"
        return pool

    monkeypatch.setitem(sys.modules, "asyncpg", SimpleNamespace(create_pool=create_pool))

    async def run():
        store = Store(database_url="postgresql://test")
        await store.init()
        await store.close()

    asyncio.run(run())

    assert events[0:2] == ["pool.acquire", "transaction.begin"]
    assert events[2] == (
        "execute",
        "SELECT pg_advisory_xact_lock($1)",
        (_SCHEMA_LOCK_ID,),
    )
    assert len(events) == len(SCHEMA) + 6
    assert all(event[0] == "execute" for event in events[2 : 3 + len(SCHEMA)])
    assert events[-3:] == ["transaction.commit", "pool.release", "pool.close"]
