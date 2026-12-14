import pytest

from prismatic.attribution import Attribution, AttributionError
from prismatic.signals import SignalEvent, SignalStore

ATTR = Attribution(task_id="t_1", run_id="42", profile="kai")


def _event(seq=0, payload=None):
    return SignalEvent(
        source="review_factory",
        type="verdict",
        attribution=ATTR,
        seq=seq,
        payload=payload or {"pr": 1, "verdict": "watching"},
    )


def test_same_event_twice_one_row_same_id(tmp_path):
    store = SignalStore(tmp_path / "signals.db")
    first_id, created = store.emit(_event())
    second_id, created_again = store.emit(_event())
    assert created and not created_again
    assert first_id == second_id
    assert store.count() == 1


def test_different_seq_two_rows(tmp_path):
    store = SignalStore(tmp_path / "signals.db")
    store.emit(_event(seq=1))
    store.emit(_event(seq=2))
    assert store.count() == 2


def test_strict_rejects_unattributed_loudly(tmp_path):
    store = SignalStore(tmp_path / "signals.db")
    bad = SignalEvent(
        source="telemetry",
        type="tool_call",
        attribution=Attribution(task_id="SYSTEM", run_id="", profile="unknown"),
    )
    with pytest.raises(AttributionError):
        store.emit(bad)
    assert store.count() == 0


def test_synthetic_excluded_from_production_count(tmp_path):
    store = SignalStore(tmp_path / "signals.db")
    store.emit(
        SignalEvent(source="drill", type="verdict", attribution=ATTR, synthetic=True)
    )
    assert store.count() == 0
    assert store.count(production_only=False) == 1


def _verdict(verdict_id="v1"):
    from prismatic.review_factory.verdict import Verdict

    return Verdict(
        schema_version="verdict-v1",
        verdict_id=verdict_id,
        artifact_id="a1",
        policy_versions={},
        deterministic_verdict="CLEAN",
        deterministic_receipt_ids=["r1"],
        judgment=None,
        final="CLEAN",
        evidence_pointers={"artifacts": ["a1"], "receipts": ["r1"], "audit_rows": []},
        decided_at="2026-12-13T00:00:00+00:00",
        judgment_skipped=None,
        supersedes=None,
    )


def test_verdict_dedupe_flag_gated(tmp_path, monkeypatch):
    from prismatic.review_factory.verdict import route_verdict_through_dedupe

    # Default off: legacy behavior, every emission is "new".
    assert route_verdict_through_dedupe(_verdict("v1"))
    assert route_verdict_through_dedupe(_verdict("v2"))
    # Flag on: same artifact+outcome re-emission collapses, even with a
    # freshly minted verdict_id.
    monkeypatch.setenv("PRISMATIC_DEDUPE_VERDICTS", "1")
    monkeypatch.setenv("PRISMATIC_SIGNAL_STORE", str(tmp_path / "signals.db"))
    assert route_verdict_through_dedupe(_verdict("v3"))
    assert not route_verdict_through_dedupe(_verdict("v4"))
