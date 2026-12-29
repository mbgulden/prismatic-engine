"""Hub stall fix 3: event-bus persist must not block the gateway loop.

Known-bad (2026-12-29): EventBus.publish() called _persist_to_sqlite()
synchronously on the event loop with sqlite timeout=5 against the shared
bus DB. When another writer (dispatch consumer, admission, curator) held
the lock, /health stalled 5-10s and nginx dropped GitHub webhooks
(643 upstream timeouts in one day). Persist now runs on a dedicated
single-thread executor with a 0.25s busy-timeout.
"""

import asyncio
import sqlite3
import time

from prismatic.gateway import event_bus


def _make_bus_db(path):
    conn = sqlite3.connect(path)
    # Production bus DB is WAL; without this the journal_mode pragma in
    # persist fails instantly instead of waiting out the busy-timeout.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE events (
            rowid INTEGER PRIMARY KEY AUTOINCREMENT,
            dedup_key TEXT UNIQUE,
            topic TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            ts REAL NOT NULL,
            processed INTEGER DEFAULT 0
        )
        """
    )
    conn.commit()
    conn.close()


def test_publish_does_not_block_loop_when_bus_db_locked(tmp_path, monkeypatch):
    db = tmp_path / "bus.sqlite"
    _make_bus_db(db)
    monkeypatch.setattr(event_bus, "_BUS_DB_PATH", db)

    # Hold the write lock from another connection, like the dispatch
    # consumer mid-transaction.
    holder = sqlite3.connect(db)
    holder.execute("BEGIN IMMEDIATE")
    holder.execute(
        "INSERT INTO events (dedup_key, topic, payload_json, ts) VALUES ('x', 't', '{}', 0)"
    )

    async def scenario():
        bus = event_bus.EventBus()
        start = time.monotonic()
        publish = asyncio.create_task(bus.publish("heartbeat", "test", {"n": 1}))
        worst = 0.0
        while not publish.done():
            tick = time.monotonic()
            await asyncio.sleep(0.01)
            worst = max(worst, time.monotonic() - tick)
        await publish
        return worst, time.monotonic() - start

    try:
        worst, elapsed = asyncio.run(scenario())
    finally:
        holder.rollback()
        holder.close()

    assert worst < 0.5, f"event loop blocked {worst:.2f}s during publish"
    assert elapsed < 2.0, f"publish took {elapsed:.2f}s against locked bus DB"


def test_publish_persists_event(tmp_path, monkeypatch):
    db = tmp_path / "bus.sqlite"
    monkeypatch.setattr(event_bus, "_BUS_DB_PATH", db)

    async def scenario():
        bus = event_bus.EventBus()
        await bus.publish("heartbeat", "test", {"n": 2})
        await bus.publish("heartbeat", "test", {"n": 3})

    asyncio.run(scenario())

    conn = sqlite3.connect(db)
    rows = conn.execute(
        "SELECT topic, payload_json FROM events ORDER BY rowid"
    ).fetchall()
    conn.close()
    assert [r[0] for r in rows] == ["heartbeat", "heartbeat"]
    assert '"n": 2' in rows[0][1]
    assert '"n": 3' in rows[1][1]
