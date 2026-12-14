"""Signal events with derived, unique-indexed dedupe keys.

Dedupe keys are derived, never trusted:
``sha256(canonical({source, type, task_id, run_id, seq, payload_hash}))``.
Re-emission of the same event returns the existing row instead of
duplicating it (kills duplicate verdict emission). The store migration
is additive: a new ``signals`` table; pre-existing tables are untouched.
Synthetic rows carry ``synthetic=1`` and are excluded from production
counts.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from prismatic.attribution import Attribution
from prismatic.canonical import canonical_json, payload_hash

SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY,
    dedupe_key TEXT NOT NULL,
    source TEXT NOT NULL,
    type TEXT NOT NULL,
    task_id TEXT NOT NULL DEFAULT '',
    run_id TEXT NOT NULL DEFAULT '',
    profile TEXT NOT NULL DEFAULT '',
    scope TEXT NOT NULL DEFAULT 'task',
    subsystem TEXT NOT NULL DEFAULT '',
    seq INTEGER NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL DEFAULT '{}',
    payload_hash TEXT NOT NULL,
    synthetic INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_signals_dedupe_key ON signals(dedupe_key);
"""


@dataclass(frozen=True)
class SignalEvent:
    source: str
    type: str
    attribution: Attribution
    seq: int = 0
    payload: dict[str, Any] = field(default_factory=dict)
    synthetic: bool = False

    @property
    def dedupe_key(self) -> str:
        return payload_hash(
            {
                "source": self.source,
                "type": self.type,
                "task_id": self.attribution.task_id,
                "run_id": self.attribution.run_id,
                "seq": self.seq,
                "payload_hash": payload_hash(self.payload),
            }
        )


class SignalStore:
    """SQLite-backed idempotent signal store (advisory by default:
    callers decide whether a rejection blocks anything)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(self.path))
        self._db.executescript(SCHEMA)
        self._db.commit()

    def emit(self, event: SignalEvent, *, strict: bool = True) -> tuple[int, bool]:
        """Insert ``event``; return (row_id, created).

        A re-emission returns the existing row id with created=False.
        Strict mode raises AttributionError for placeholder triples on
        task-scoped events — rejected loudly, never stored as SYSTEM.
        """
        event.attribution.validate(strict=strict)
        attr = event.attribution
        cursor = self._db.execute(
            "INSERT INTO signals (dedupe_key, source, type, task_id, run_id,"
            " profile, scope, subsystem, seq, payload_json, payload_hash,"
            " synthetic, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(dedupe_key) DO NOTHING",
            (
                event.dedupe_key,
                event.source,
                event.type,
                attr.task_id,
                attr.run_id,
                attr.profile,
                attr.scope,
                attr.subsystem,
                event.seq,
                canonical_json(event.payload),
                payload_hash(event.payload),
                1 if event.synthetic else 0,
                int(time.time()),
            ),
        )
        self._db.commit()
        row = self._db.execute(
            "SELECT id FROM signals WHERE dedupe_key = ?", (event.dedupe_key,)
        ).fetchone()
        return int(row[0]), cursor.rowcount == 1

    def count(self, *, production_only: bool = True) -> int:
        sql = "SELECT COUNT(*) FROM signals"
        if production_only:
            sql += " WHERE synthetic = 0"
        return int(self._db.execute(sql).fetchone()[0])

    def close(self) -> None:
        self._db.close()
