"""K11: mirror reconciliation flags deltas by id; rebuild deterministic."""

import json

from prismatic.review_factory.db import ReviewFactoryDB
from prismatic.review_factory.trust import TrustLedger


def make(tmp_path):
    return TrustLedger(
        db=ReviewFactoryDB(db_path=tmp_path / "t.db"), audit_dir=tmp_path / "audit"
    )


def merge(led, aid, cls="docs"):
    return led.record_merge_outcome(artifact_id=aid, change_class=cls, merged_by="auto")


def test_mirror_only_row_flagged_by_id(tmp_path):
    led = make(tmp_path)
    merge(led, "doc-1")
    with open(tmp_path / "audit" / "trust-ledger.jsonl", "a") as fh:
        fh.write(json.dumps({"event_id": "mirror-only-42"}) + "\n")
    rep = led.reconcile_mirror()
    assert rep["mirror_only"] == ["mirror-only-42"]
    assert rep["in_sync"] is False
    assert rep["db_count"] == 1 and rep["mirror_count"] == 2


def test_db_only_and_malformed_classified(tmp_path):
    led = make(tmp_path)
    ev = merge(led, "doc-1")
    p = tmp_path / "audit" / "trust-ledger.jsonl"
    p.write_text("not json\n")
    rep = led.reconcile_mirror()
    assert rep["db_only"] == [ev["event_id"]]
    assert rep["malformed_mirror_lines"] == 1


def test_rebuild_deterministic_with_backup(tmp_path):
    led = make(tmp_path)
    merge(led, "doc-1")
    merge(led, "cli-test-9")
    p = tmp_path / "audit" / "trust-ledger.jsonl"
    p.write_text(p.read_text() + json.dumps({"event_id": "stale"}) + "\n")
    out1 = led.rebuild_mirror()
    first = p.read_bytes()
    out2 = led.rebuild_mirror()
    assert p.read_bytes() == first
    assert out1["backup"] and out2["reconcile"]["in_sync"] is True
    assert out1["reconcile"]["quarantined_db_count"] == 1
