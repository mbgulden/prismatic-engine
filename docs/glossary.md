# Glossary

One definition per term. Where two systems used the same word for
different things, the distinct names below are canonical and the bare
shared label is deprecated.

## risk_tier (job risk tier)

Per-job classification of how dangerous a single change is (docs,
chore, production, and so on). Set at job creation by the classifier;
read by queueing, leasing, and merge staging. A property of one job,
never of the system. Formerly colliding label: "T0" for the lowest
risk class.

## autonomy_tier (earned-autonomy tier)

System-wide earned-autonomy level (0-3) folded from the trust ledger
(`prismatic/review_factory/trust.py`). Tier 0 is PRs-only; promotion
is a named human decision, demotion is mechanical on rollback of
auto-merged work. Exposed as `autonomy_tier` in `tier_status()`
(`current_tier` is the legacy alias). Formerly colliding label:
"T0" for autonomy tier 0.

## The T0 collision, resolved

Bare "T0" is ambiguous and must not appear in new code, dashboard
labels, or docs. Write `risk_tier` for a job and `autonomy_tier`
for the earned-autonomy level. Historical records keep their
original wording.

## Promotion clock / promotion freeze

After a real demotion (`from_tier > to_tier` on a `tier_revoked`
event), promotion is frozen for 7 days. Rollback churn at
autonomy_tier 0 revokes to 0, which is not a demotion, and does
not re-freeze the clock.

## Quarantined ledger rows

Synthetic rows (artifact_id prefix `cli-test`, or judgment
`synthetic: true`) stay in the append-only trust ledger for audit
but are excluded from streaks, rollback counts, tier folds, and
the promotion clock. Quarantine never deletes.

## Trust ledger mirror

`trust-ledger.jsonl` is an append-only JSONL mirror of the SQLite
`trust_ledger_events` table. The DB is authoritative.
`reconcile_mirror()` classifies every delta (mirror-only, db-only,
duplicates, malformed lines) without writing; `rebuild_mirror()`
backs up the old mirror, then rewrites it deterministically.
