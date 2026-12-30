"""Signal events with derived, unique-indexed dedupe keys.

Dedupe keys are derived, never trusted:
``sha256(canonical({source, type, task_id, run_id, seq, payload_hash}))``.
Re-emission of the same event returns the existing row instead of
duplicating it (kills duplicate verdict emission). The store migration
is additive: a new ``signals`` table; pre-existing tables are untouched.
Synthetic rows carry ``synthetic=1`` and are excluded from production
counts.

Aggregated events (K04) reuse the same identity: the payload is the
stable identity of the aggregate (for example source + reason + time
window), while the mutable state lives outside the hashed payload --
``count`` is a column incremented on every re-emission and
``metadata_json`` carries first/last-seen bookkeeping. That keeps the
dedupe key and ``payload_hash`` stable while the row still answers
"how many, since when, most recently when".
"""

from __future__ import annotations

import json
import sqlite3
import threading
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
    created_at INTEGER NOT NULL,
    count INTEGER NOT NULL DEFAULT 1,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_signals_dedupe_key ON signals(dedupe_key);
"""

# Additive columns for stores created before aggregation existed.
_ADDITIVE_COLUMNS = {
    "count": "INTEGER NOT NULL DEFAULT 1",
    "metadata_json": "TEXT NOT NULL DEFAULT '{}'",
}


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
        self._lock = threading.Lock()
        self._db = sqlite3.connect(
            str(self.path), timeout=30.0, check_same_thread=False
        )
        self._db.execute("PRAGMA busy_timeout = 30000")
        # Advisory store, not the audit ledger: WAL + NORMAL keeps
        # per-event aggregate increments off the fsync path while
        # still serializing writers across processes.
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute("PRAGMA synchronous = NORMAL")
        self._db.executescript(SCHEMA)
        self._migrate_additive_columns()
        self._db.commit()

    def _migrate_additive_columns(self) -> None:
        existing = {row[1] for row in self._db.execute("PRAGMA table_info(signals)")}
        for column, declaration in _ADDITIVE_COLUMNS.items():
            if column not in existing:
                self._db.execute(
                    f"ALTER TABLE signals ADD COLUMN {column} {declaration}"
                )

    def _insert_params(self, event: SignalEvent, created_at: int) -> tuple[Any, ...]:
        attr = event.attribution
        return (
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
            created_at,
        )

    def emit(self, event: SignalEvent, *, strict: bool = True) -> tuple[int, bool]:
        """Insert ``event``; return (row_id, created).

        A re-emission returns the existing row id with created=False.
        Strict mode raises AttributionError for placeholder triples on
        task-scoped events — rejected loudly, never stored as SYSTEM.
        """
        event.attribution.validate(strict=strict)
        with self._lock:
            cursor = self._db.execute(
                "INSERT INTO signals (dedupe_key, source, type, task_id, run_id,"
                " profile, scope, subsystem, seq, payload_json, payload_hash,"
                " synthetic, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(dedupe_key) DO NOTHING",
                self._insert_params(event, int(time.time())),
            )
            self._db.commit()
            row = self._db.execute(
                "SELECT id FROM signals WHERE dedupe_key = ?",
                (event.dedupe_key,),
            ).fetchone()
            return int(row[0]), cursor.rowcount == 1

    def emit_aggregated(
        self,
        event: SignalEvent,
        *,
        strict: bool = True,
        now: float | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[int, int, bool]:
        """Upsert ``event`` as an aggregate; return (row_id, count, created).

        The first emission creates the row with ``count = 1``; every
        re-emission of the same derived dedupe key increments ``count``
        on that same row instead of adding a row. ``metadata`` is merged
        into ``metadata_json`` on each emission, except ``first_*`` keys,
        which keep their first-seen value. ``first_seen_at`` /
        ``last_seen_at`` are maintained automatically. The identity
        payload (and therefore the dedupe key and payload hash) never
        changes after creation.

        The read-modify-write runs under ``BEGIN IMMEDIATE`` so
        concurrent processes sharing the store file serialize instead
        of losing increments.
        """
        event.attribution.validate(strict=strict)
        seen_at = int(now if now is not None else time.time())
        incoming: dict[str, Any] = dict(metadata or {})
        incoming.setdefault("first_seen_at", seen_at)
        incoming["last_seen_at"] = seen_at
        # Validate metadata through the canonicalizer before opening a
        # transaction, so a bad value cannot leave a partial write.
        canonical_json(incoming)
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                cursor = self._db.execute(
                    "INSERT INTO signals (dedupe_key, source, type, task_id,"
                    " run_id, profile, scope, subsystem, seq, payload_json,"
                    " payload_hash, synthetic, created_at, count,"
                    " metadata_json)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)"
                    " ON CONFLICT(dedupe_key) DO NOTHING",
                    (
                        *self._insert_params(event, seen_at),
                        canonical_json(incoming),
                    ),
                )
                created = cursor.rowcount == 1
                if not created:
                    row = self._db.execute(
                        "SELECT metadata_json FROM signals WHERE dedupe_key = ?",
                        (event.dedupe_key,),
                    ).fetchone()
                    merged: dict[str, Any] = {}
                    if row and row[0]:
                        try:
                            parsed = json.loads(row[0])
                        except (TypeError, ValueError):
                            parsed = {}
                        if isinstance(parsed, dict):
                            merged = parsed
                    for key, value in incoming.items():
                        if key.startswith("first_") and key in merged:
                            continue
                        merged[key] = value
                    self._db.execute(
                        "UPDATE signals SET count = count + 1,"
                        " metadata_json = ? WHERE dedupe_key = ?",
                        (canonical_json(merged), event.dedupe_key),
                    )
                row = self._db.execute(
                    "SELECT id, count FROM signals WHERE dedupe_key = ?",
                    (event.dedupe_key,),
                ).fetchone()
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise
            return int(row[0]), int(row[1]), created

    def count(self, *, production_only: bool = True) -> int:
        sql = "SELECT COUNT(*) FROM signals"
        if production_only:
            sql += " WHERE synthetic = 0"
        with self._lock:
            return int(self._db.execute(sql).fetchone()[0])

    def close(self) -> None:
        with self._lock:
            self._db.close()
