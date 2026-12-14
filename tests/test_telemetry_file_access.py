"""K05 adapter tests: TelemetryCollector.record_file_access.

Follows the prismatic/test_telemetry_extension.py pattern (tmp-path DB
fixture + _wait_drain).
"""

from __future__ import annotations

import sqlite3
import time

import pytest

from prismatic.attribution import Attribution
from prismatic.file_access import build_file_access_event, hash_content
from prismatic.telemetry import TelemetryCollector

ATTR = Attribution(task_id="t_1", run_id="run-1", profile="kai")
TOKEN = "ghp_" + "B" * 36


@pytest.fixture()
def collector(tmp_path):
    db_path = str(tmp_path / "test_telemetry.db")
    c = TelemetryCollector(db_path=db_path)
    yield c, db_path
    c._running = False


def _rows(db_path, timeout=3.0):
    deadline = time.monotonic() + timeout
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        while time.monotonic() < deadline:
            rows = conn.execute("SELECT * FROM telemetry_file_access").fetchall()
            if rows:
                return [dict(r) for r in rows]
            time.sleep(0.05)
        return []
    finally:
        conn.close()


def _event(**overrides):
    kwargs = dict(
        tool_name="write_file",
        path="prismatic/example.py",
        reason="t_1 implement step",
        attribution=ATTR,
        post_hash=hash_content("content-v1"),
        enabled=True,
    )
    kwargs.update(overrides)
    return build_file_access_event(**kwargs)


def test_record_drain_row_present(collector):
    c, db_path = collector
    event = _event()
    assert c.record_file_access(event, enabled=True) is True
    rows = _rows(db_path)
    assert len(rows) == 1
    row = rows[0]
    assert row["op"] == "write"
    assert row["path"] == "prismatic/example.py"
    assert row["path_sha256"] == event["path_sha256"]
    assert row["post_hash"] == hash_content("content-v1")
    assert row["run_id"] == "run-1"
    assert row["task_id"] == "t_1"
    assert row["event_hash"] == event["event_hash"]


def test_flag_off_zero_rows_inert(collector, monkeypatch):
    c, db_path = collector
    monkeypatch.delenv("PRISMATIC_FILE_ACCESS_EVENTS", raising=False)
    assert c.record_file_access(_event()) is False
    time.sleep(0.3)
    assert _rows(db_path, timeout=0.2) == []


def test_token_reason_redacted_before_store(collector):
    c, db_path = collector
    # Hand-built event bypassing build-time scan: the adapter re-scans.
    event = _event()
    event["reason"] = f"deploy with {TOKEN}"
    assert c.record_file_access(event, enabled=True) is True
    rows = _rows(db_path)
    assert len(rows) == 1
    assert TOKEN not in rows[0]["reason"]
    assert rows[0]["reason_redactions"] >= 1


def test_absolute_path_never_stored(collector):
    c, db_path = collector
    event = _event()
    event["path"] = "/home/ubuntu/secret.py"
    assert c.record_file_access(event, enabled=True) is False
    time.sleep(0.3)
    assert _rows(db_path, timeout=0.2) == []


def test_none_event_is_noop(collector):
    c, _db_path = collector
    assert c.record_file_access(None, enabled=True) is False
