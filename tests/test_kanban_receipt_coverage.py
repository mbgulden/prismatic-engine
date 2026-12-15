"""Tests for scripts/kanban_receipt_coverage.py (fleet-completion receipts).

Fail-first contract: an eligible completion with no strict receipt MUST
be flagged (exit 1); a fully receipted set MUST be clean (exit 0); a
missing DB/store MUST be a tool error (exit 2), never "all clear".
Fixtures reproduce the Dec 9-13, 2026 gap shape: completions whose
event-driven verify never landed, plus a loose-only false positive
(worker mentioned the word "receipt" — dashboard counts it, strict
does not).
"""

import json
import sqlite3
import time
from pathlib import Path

import pytest

from scripts.kanban_receipt_coverage import (
    CheckerError,
    check_coverage,
    emit_missing,
    main,
)

NOW = 1_797_000_000
HOUR = 3600
STRICT = "VERDICT CLEAN — artifact {prefix} — checks: 4/4 pass — receipt: /x/review-verdicts.jsonl"


def _fixture(tmp_path: Path, *, missing: bool = True):
    db = tmp_path / "kanban.db"
    con = sqlite3.connect(db)
    con.executescript(
        """
        CREATE TABLE tasks (id TEXT, title TEXT, assignee TEXT,
                            status TEXT, completed_at INTEGER);
        CREATE TABLE task_comments (task_id TEXT, author TEXT, body TEXT);
        CREATE TABLE task_runs (task_id TEXT, outcome TEXT, ended_at INTEGER);
        """
    )
    old = NOW - 2 * HOUR
    rows = [
        # eligible + strict receipt
        ("t_ok", "build- thing", "kai", "done", old),
        # eligible + loose-only (false positive under dashboard definition)
        ("t_loose", "build- other", "ned", "done", old),
        # eligible trace task, receipted (trace is included, not excluded)
        ("t_trace_ok", "ops- QLoRA round 2 shape 9 variant AA", "fred", "done", old),
        # in-grace completion: excluded, counted
        ("t_fresh", "build- fresh", "kai", "done", NOW - 60),
        # archived with completed_at: excluded, counted
        ("t_arch", "build- archived", "kai", "archived", old),
        # outside window
        ("t_old", "build- ancient", "kai", "done", NOW - 30 * 86400),
    ]
    if missing:
        rows.append(("t_miss", "ops- QLoRA round 2 shape 9 variant AB", "fred", "done", old))
    con.executemany("INSERT INTO tasks VALUES (?,?,?,?,?)", rows)
    con.executemany(
        "INSERT INTO task_comments VALUES (?,?,?)",
        [
            ("t_ok", "orchestrator", STRICT.format(prefix="aaaa1111")),
            ("t_loose", "ned", "done, receipt attached in the report"),
            ("t_trace_ok", "orchestrator", STRICT.format(prefix="bbbb2222")),
            # strict-looking comment whose artifact has no verdict row
            ("t_fresh", "orchestrator", STRICT.format(prefix="cccc3333")),
        ],
    )
    con.executemany(
        "INSERT INTO task_runs VALUES (?,?,?)",
        [
            ("t_ok", "completed", old),
            ("t_miss", "crashed", old - HOUR),  # crashed then completed: counts once
            ("t_miss", "completed", old),
            ("t_other", "timed_out", old),
            ("t_other", "gave_up", old),
        ],
    )
    con.commit()
    con.close()
    verdicts = tmp_path / "review-verdicts.jsonl"
    verdicts.write_text(
        "\n".join(
            json.dumps({"artifact_id": p + "0" * 56, "final": "CLEAN"})
            for p in ("aaaa1111", "bbbb2222")
        )
        + "\n"
    )
    return db, verdicts


def test_gap_flagged_with_named_denominator(tmp_path):
    db, verdicts = _fixture(tmp_path)
    r = check_coverage(db, verdicts, days=7, grace_minutes=15, now=NOW)
    assert r["denominator_eligible"] == 4  # ok, loose, trace_ok, miss
    assert r["strict_receipts"] == 2
    assert r["strict_pct"] == 50.0
    assert r["loose_receipts"] == 3  # dashboard definition overcounts
    assert sorted(r["missing"]) == ["t_loose", "t_miss"]
    assert r["loose_only"] == ["t_loose"]
    assert r["exclusions"]["in_grace"] == 1
    assert r["exclusions"]["archived_with_completed_at"] == 1
    assert r["exclusions"]["non_completion_run_outcomes"]["crashed"] == 1
    assert r["exclusions"]["non_completion_run_outcomes"]["timed_out"] == 1
    assert r["trace_subset_included"] == {
        "eligible": 2,
        "strict": 1,
        "strict_pct": 50.0,
    }


def test_fully_receipted_is_clean(tmp_path):
    db, verdicts = _fixture(tmp_path, missing=False)
    con = sqlite3.connect(db)
    con.execute(
        "INSERT INTO task_comments VALUES ('t_loose','orchestrator',?)",
        (STRICT.format(prefix="aaaa1111"),),
    )
    con.commit()
    con.close()
    r = check_coverage(db, verdicts, days=7, grace_minutes=15, now=NOW)
    assert r["missing"] == []
    assert r["strict_pct"] == 100.0


def test_main_exit_codes(tmp_path, capsys):
    db, verdicts = _fixture(tmp_path)
    argv = ["--db", str(db), "--verdicts", str(verdicts), "--json"]
    # fixture completions are old relative to real now only if NOW is past;
    # use a wide window so the gap shape holds regardless of run date
    assert main(argv + ["--days", "3650", "--grace-minutes", "0"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["missing"]
    assert main(["--db", str(tmp_path / "nope.db"), "--verdicts", str(verdicts)]) == 2
    assert main(["--db", str(db), "--verdicts", str(tmp_path / "nope.jsonl")]) == 2


def test_missing_store_is_tool_error(tmp_path):
    db, _ = _fixture(tmp_path)
    with pytest.raises(CheckerError):
        check_coverage(db, tmp_path / "absent.jsonl", now=NOW)


def test_emit_missing_uses_emitter_and_reports_failures():
    seen = []

    def fake_emitter(task_id):
        seen.append(task_id)
        return 0 if task_id != "t_bad" else 1

    r = emit_missing(["t_a", "t_bad", "t_c"], limit=2, emitter=fake_emitter)
    assert seen == ["t_a", "t_bad"]
    assert r["emitted"] == ["t_a"]
    assert r["failed"] == [{"task_id": "t_bad", "error": "exit 1"}]
    assert r["skipped_over_limit"] == 1


def test_adapter_post_failure_is_not_silent_success(monkeypatch):
    """A failed VERDICT comment post must exit nonzero so the event
    listener retries and the sweep reports it — exit 0 with only a
    stderr warning is how receipts went missing unnoticed."""
    from prismatic.review_factory.adapters import kanban as kb

    monkeypatch.setattr(kb, "load_task", lambda task_id: object())
    monkeypatch.setattr(kb, "build_and_store", lambda task: object())
    monkeypatch.setattr(kb, "format_verdict_line", lambda kv: "VERDICT CLEAN — x")
    monkeypatch.setattr(kb, "already_posted", lambda task, kv: False)

    def boom(task_id, line):
        raise RuntimeError("hermes CLI unavailable")

    monkeypatch.setattr(kb, "post_comment", boom)
    assert kb.run("t_x") == 1

    monkeypatch.setattr(kb, "post_comment", lambda task_id, line: None)
    assert kb.run("t_x") == 0


def test_adapter_marker_quoted_in_review_does_not_block_post(monkeypatch):
    """t_d949398b: a review comment quoting the marker (because the
    adapter's own post had failed) permanently blocked the real receipt
    comment under substring matching."""
    from types import SimpleNamespace

    from prismatic.review_factory.adapters import kanban as kb

    kv = SimpleNamespace(
        verdict=SimpleNamespace(final="CLEAN"),
        artifact=SimpleNamespace(artifact_id="b7a33e85" + "0" * 56),
    )
    quoted = SimpleNamespace(
        comments=[
            "VERDICT: PASS — ok.\n\nAdvisory adapter: VERDICT CLEAN — "
            "artifact b7a33e85 — checks: 4/4 pass. Agree."
        ]
    )
    assert kb.already_posted(quoted, kv) is False
    posted = SimpleNamespace(
        comments=["VERDICT CLEAN — artifact b7a33e85 — checks: 4/4 pass — receipt: /x"]
    )
    assert kb.already_posted(posted, kv) is True
