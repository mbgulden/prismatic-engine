"""K11: cli-test quarantine excluded from tier math; append-only."""

from prismatic.review_factory.db import ReviewFactoryDB
from prismatic.review_factory.trust import TrustLedger, is_quarantined


def make(tmp_path):
    return TrustLedger(
        db=ReviewFactoryDB(db_path=tmp_path / "t.db"), audit_dir=tmp_path / "audit"
    )


def merge(led, aid, cls="docs"):
    return led.record_merge_outcome(artifact_id=aid, change_class=cls, merged_by="auto")


def test_cli_test_pair_ignored_by_tier_math(tmp_path):
    led = make(tmp_path)
    for i in range(5):
        merge(led, f"doc-{i}")
    merge(led, "cli-test-1")
    led.record_rollback(artifact_id="cli-test-1", change_class="docs")
    st = led.tier_status()
    assert st["consecutive_clean_by_class"]["docs"] == 5
    assert st["rollback_count_30d"] == 0
    assert st["promotion_freeze_until"] is None
    assert st["quarantined_event_count"] >= 2
    assert st["autonomy_tier"] == st["current_tier"] == 0


def test_quarantine_never_deletes(tmp_path):
    led = make(tmp_path)
    merge(led, "cli-test-keep")
    assert any(is_quarantined(e) for e in led.events())
    assert len(led.events()) == 1


def test_synthetic_judgment_quarantined(tmp_path):
    led = make(tmp_path)
    led.record_event(
        "merge_completed",
        artifact_id="x1",
        change_class="docs",
        merged_by="auto",
        judgment={"synthetic": True},
    )
    assert led.tier_status()["consecutive_clean_by_class"]["docs"] == 0


def test_cli_test_approver_pair_quarantined(tmp_path):
    led = make(tmp_path)
    led.record_event("t1_disarmed", tier_at_event=0, judgment={"approver": "cli-test"})
    assert led.tier_status()["quarantined_event_count"] == 1
