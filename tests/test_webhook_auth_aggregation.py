"""tests/test_webhook_auth_aggregation.py — K04 aggregation of
WEBHOOK_AUTH_FAILED noise.

Flag-gated windowed aggregation of rejected webhook deliveries into
one signal-store row per (source, reason, window) with a live count,
instead of one audit-ledger row per delivery (~988/day). Fail-closed
verification is unchanged; the flag defaults off (legacy per-event
ledger rows); a signal-store failure falls back to the legacy row so
a rejection is never silently dropped.
"""

from __future__ import annotations

import json
import sqlite3

import pytest

from prismatic.gateway import webhook_auth
from prismatic.hypervisor import ledger as ledger_module
from prismatic.signals import SignalStore

# Aligned to an hour boundary so window math is deterministic.
T0 = 1_797_000_000 - (1_797_000_000 % 3600)


@pytest.fixture()
def ledger(tmp_path, monkeypatch):
    """Isolated audit ledger (the module caches a global singleton)."""
    isolated = ledger_module.HypervisorLedger(tmp_path / "ledger.db")
    monkeypatch.setattr(ledger_module, "_GLOBAL_LEDGER", isolated)
    return isolated


@pytest.fixture()
def aggregated(tmp_path, monkeypatch, ledger):
    """Aggregation flag on, signal store + ledger in tmp_path."""
    store_path = tmp_path / "signals.db"
    monkeypatch.setenv("PRISMATIC_AGGREGATE_WEBHOOK_AUTH_FAILURES", "1")
    monkeypatch.setenv("PRISMATIC_SIGNAL_STORE", str(store_path))
    monkeypatch.delenv(
        "PRISMATIC_WEBHOOK_AUTH_AGGREGATION_WINDOW_SECONDS", raising=False
    )
    return store_path


def _signal_rows(store_path):
    conn = sqlite3.connect(str(store_path))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute("SELECT * FROM signals")]
    finally:
        conn.close()


def _ledger_failures(ledger):
    return [
        event
        for event in ledger.list_events(limit=2000, producer="gateway")
        if event.action == "WEBHOOK_AUTH_FAILED"
    ]


def test_adversarial_988_synthetic_events_one_row_count_988(aggregated, ledger):
    """AC adversarial case: 988 synthetic auth failures in one window
    collapse to 1 aggregated row whose count field equals 988."""
    result = None
    for _ in range(988):
        result = webhook_auth.record_ledger_auth_failure(
            "zapier",
            "bad-signature",
            remote="203.0.113.7",
            now=T0 + 60,
            synthetic=True,
        )
    assert result["mode"] == "aggregated"
    assert result["count"] == 988
    assert result["window_start"] == T0

    rows = _signal_rows(aggregated)
    assert len(rows) == 1
    row = rows[0]
    assert row["count"] == 988
    assert row["type"] == "WEBHOOK_AUTH_FAILED"
    assert row["scope"] == "system"
    assert row["subsystem"] == "gateway.webhook_auth"
    assert row["synthetic"] == 1
    assert json.loads(row["payload_json"]) == {
        "source": "zapier",
        "reason": "bad-signature",
        "window_start": T0,
        "window_seconds": 3600,
    }
    metadata = json.loads(row["metadata_json"])
    assert metadata["first_remote"] == "203.0.113.7"
    assert metadata["last_remote"] == "203.0.113.7"
    assert metadata["first_seen_at"] == T0 + 60
    assert metadata["last_seen_at"] == T0 + 60

    # Synthetic rows never enter production counts or the ledger.
    store = SignalStore(aggregated)
    try:
        assert store.count() == 0
        assert store.count(production_only=False) == 1
    finally:
        store.close()
    assert _ledger_failures(ledger) == []


def test_remote_rotation_cannot_recreate_row_per_event(aggregated):
    """Remote is metadata, not identity: rotating remotes in one
    window still aggregate; a new reason or source is a new row."""
    for index in range(10):
        webhook_auth.record_ledger_auth_failure(
            "github",
            "bad-signature",
            remote=f"198.51.100.{index}",
            now=T0 + index,
        )
    webhook_auth.record_ledger_auth_failure(
        "github", "missing-signature", remote="198.51.100.1", now=T0
    )
    webhook_auth.record_ledger_auth_failure(
        "linear", "bad-signature", remote="198.51.100.1", now=T0
    )

    rows = _signal_rows(aggregated)
    assert len(rows) == 3
    by_identity = {
        (
            json.loads(r["payload_json"])["source"],
            json.loads(r["payload_json"])["reason"],
        ): r
        for r in rows
    }
    rotated = by_identity[("github", "bad-signature")]
    assert rotated["count"] == 10
    metadata = json.loads(rotated["metadata_json"])
    assert metadata["first_remote"] == "198.51.100.0"
    assert metadata["last_remote"] == "198.51.100.9"
    assert by_identity[("github", "missing-signature")]["count"] == 1
    assert by_identity[("linear", "bad-signature")]["count"] == 1


def test_cross_window_events_get_separate_rows(aggregated):
    webhook_auth.record_ledger_auth_failure("zapier", "stale-timestamp", now=T0 + 3599)
    result = webhook_auth.record_ledger_auth_failure(
        "zapier", "stale-timestamp", now=T0 + 3600
    )
    assert result["aggregated_created"] is True
    assert result["count"] == 1
    rows = _signal_rows(aggregated)
    assert len(rows) == 2
    assert sorted(r["count"] for r in rows) == [1, 1]
    assert sorted(json.loads(r["payload_json"])["window_start"] for r in rows) == [
        T0,
        T0 + 3600,
    ]


def test_first_in_window_writes_one_ledger_marker(aggregated, ledger):
    for _ in range(5):
        webhook_auth.record_ledger_auth_failure(
            "pwp-stripe", "missing-signature", remote="192.0.2.4", now=T0
        )
    rows = _signal_rows(aggregated)
    assert len(rows) == 1
    assert rows[0]["count"] == 5
    assert rows[0]["synthetic"] == 0

    markers = _ledger_failures(ledger)
    assert len(markers) == 1
    assert markers[0].task_id == f"webhook-auth-pwp-stripe-{T0}"
    assert markers[0].payload["aggregated"] is True
    assert markers[0].payload["window_start"] == T0
    assert markers[0].payload["window_seconds"] == 3600


def test_flag_off_keeps_legacy_row_per_event(tmp_path, monkeypatch, ledger):
    monkeypatch.delenv("PRISMATIC_AGGREGATE_WEBHOOK_AUTH_FAILURES", raising=False)
    store_path = tmp_path / "signals.db"
    monkeypatch.setenv("PRISMATIC_SIGNAL_STORE", str(store_path))
    for _ in range(3):
        result = webhook_auth.record_ledger_auth_failure(
            "zapier", "bad-signature", remote="203.0.113.7", now=T0
        )
        assert result["mode"] == "ledger"
    assert len(_ledger_failures(ledger)) == 3
    assert not store_path.exists()


def test_store_failure_falls_back_to_ledger_never_dropped(
    tmp_path, monkeypatch, ledger
):
    monkeypatch.setenv("PRISMATIC_AGGREGATE_WEBHOOK_AUTH_FAILURES", "1")
    # A directory where the DB file should be: sqlite cannot open it.
    monkeypatch.setenv("PRISMATIC_SIGNAL_STORE", str(tmp_path))
    result = webhook_auth.record_ledger_auth_failure(
        "zapier", "bad-signature", remote="203.0.113.7", now=T0
    )
    assert result["mode"] == "ledger-fallback"
    failures = _ledger_failures(ledger)
    assert len(failures) == 1
    assert failures[0].payload == {
        "source": "zapier",
        "reason": "bad-signature",
        "remote": "203.0.113.7",
    }


def test_fail_closed_verification_unchanged_with_flag_on(aggregated, monkeypatch):
    monkeypatch.delenv("PRISMATIC_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("PRISMATIC_WEBHOOK_SECRET_SECONDARY", raising=False)
    assert webhook_auth.verify_delivery(b"{}", None) == (
        False,
        "no-secret-configured",
    )
    assert webhook_auth.verify_vendor_hmac(b"{}", "ab" * 32, []) == (
        False,
        "no-secret-configured",
    )
    monkeypatch.setenv("PRISMATIC_WEBHOOK_SECRET", "test-secret")
    ok, reason = webhook_auth.verify_delivery(b"{}", None)
    assert (ok, reason) == (False, "missing-signature")


def test_invalid_window_env_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("PRISMATIC_WEBHOOK_AUTH_AGGREGATION_WINDOW_SECONDS", "0")
    assert webhook_auth.get_aggregation_window_seconds() == 3600
    monkeypatch.setenv(
        "PRISMATIC_WEBHOOK_AUTH_AGGREGATION_WINDOW_SECONDS", "not-a-number"
    )
    assert webhook_auth.get_aggregation_window_seconds() == 3600
    monkeypatch.setenv("PRISMATIC_WEBHOOK_AUTH_AGGREGATION_WINDOW_SECONDS", "60")
    assert webhook_auth.get_aggregation_window_seconds() == 60


def test_pre_aggregation_store_migrates_additively(tmp_path):
    """A signals.db created by the K03 schema (no count/metadata
    columns) opens, keeps its rows, and aggregates."""
    store_path = tmp_path / "signals.db"
    conn = sqlite3.connect(str(store_path))
    conn.executescript(
        """
        CREATE TABLE signals (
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
        CREATE UNIQUE INDEX uq_signals_dedupe_key ON signals(dedupe_key);
        INSERT INTO signals (dedupe_key, source, type, payload_hash,
                             created_at)
        VALUES ('legacy-key', 'review_factory', 'verdict', 'abc', 1);
        """
    )
    conn.commit()
    conn.close()

    from prismatic.attribution import Attribution
    from prismatic.signals import SignalEvent

    store = SignalStore(store_path)
    try:
        event = SignalEvent(
            source="gateway",
            type="WEBHOOK_AUTH_FAILED",
            attribution=Attribution(scope="system", subsystem="gateway.webhook_auth"),
            payload={
                "source": "zapier",
                "reason": "bad-signature",
                "window_start": T0,
                "window_seconds": 3600,
            },
        )
        _, first_count, created = store.emit_aggregated(event, now=T0)
        _, second_count, created_again = store.emit_aggregated(event, now=T0)
        assert (first_count, created) == (1, True)
        assert (second_count, created_again) == (2, False)
        assert store.count(production_only=False) == 2
    finally:
        store.close()

    rows = _signal_rows(store_path)
    legacy = next(r for r in rows if r["dedupe_key"] == "legacy-key")
    assert legacy["count"] == 1
    assert legacy["metadata_json"] == "{}"
