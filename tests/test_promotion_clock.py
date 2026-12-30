"""K11: rollback without demotion does not re-freeze; demotion does."""

from prismatic.review_factory.db import ReviewFactoryDB
from prismatic.review_factory.trust import TrustLedger


def make(tmp_path):
    return TrustLedger(
        db=ReviewFactoryDB(db_path=tmp_path / "t.db"), audit_dir=tmp_path / "audit"
    )


def merge(led, aid, cls="docs"):
    return led.record_merge_outcome(artifact_id=aid, change_class=cls, merged_by="auto")


def test_rollback_at_tier0_no_refreeze(tmp_path):
    led = make(tmp_path)
    merge(led, "doc-1")
    led.record_rollback(artifact_id="doc-1", change_class="docs")
    st = led.tier_status()
    assert st["autonomy_tier"] == 0
    assert st["promotion_freeze_until"] is None
    assert st["rollback_count_30d"] == 1


def test_real_demotion_freezes(tmp_path):
    led = make(tmp_path)
    led.record_tier_promoted(to_tier=1, approver="Michael")
    merge(led, "doc-1")
    led.record_rollback(artifact_id="doc-1", change_class="docs")
    st = led.tier_status()
    assert st["autonomy_tier"] == 0
    assert st["promotion_freeze_until"] is not None


def test_repeated_tier0_churn_never_freezes(tmp_path):
    led = make(tmp_path)
    for i in range(3):
        merge(led, f"doc-{i}")
        led.record_rollback(artifact_id=f"doc-{i}", change_class="docs")
    assert led.tier_status()["promotion_freeze_until"] is None
