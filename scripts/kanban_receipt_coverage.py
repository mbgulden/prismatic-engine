#!/usr/bin/env python3
"""kanban_receipt_coverage.py — fleet-completion receipt coverage checker.

Claim under test: "Receipt on every fleet completion" (dashboard Claims,
ADVISORY 91% measured Dec 14, 2026). The dashboard's 91% is a loose count:
any comment containing the word "receipt" on a done task in the last
7 days. This checker measures the strict version and names its denominator:

Eligible completion = a kanban task with status='done' whose
completed_at falls in the window and is older than the grace period
(default 15 min; receipt lag p90 measured 1.2 min on Dec 15, 2026, so
anything younger is in-flight, counted separately, never silently dropped).

Strict receipt = a comment matching the kanban adapter's VERDICT line
(``VERDICT <final> — artifact <8hex> — checks: n/m pass — receipt: ...``)
whose artifact prefix resolves to a row in review-verdicts.jsonl.
A worker merely mentioning the word "receipt" does not count.

Named exclusions (counted in every report, never folded into the rate):
- archived tasks with completed_at in the window (status superseded done)
- non-completion run outcomes in the window (crashed / timed_out /
  gave_up / blocked / reclaimed runs are triage, not completions; a task
  that crashed and later completed counts once, as done)
- in-grace completions (younger than the grace period)
Trace/QLoRA tasks are INCLUDED in the eligible denominator (they are
fleet completions; excluding 82% of the window would game the rate) and
reported as a named subset.

Why this exists: the primary route is event-driven (hermes completed
event -> muse-inbox listener -> kanban adapter). That spawn is
in-memory only, so a dropped event or a listener restart loses the
receipt and nothing noticed (180 of 2001 completions, Dec 9-13, 2026).
This script is the reconciliation backstop: read-only by default;
``--emit-missing`` runs the same adapter in-process for each missing
eligible completion (idempotent: the adapter checks its marker first).

Exit codes: 0 = 100% of eligible completions carry a strict receipt;
1 = coverage gap; 2 = tool/data error (missing DB, unreadable store) —
deliberately distinct so a broken checker never reads as "all clear".

Stdlib only in check mode. Emit mode imports the engine adapter, so run
it from an engine checkout with the engine venv.

Usage:
    python3 scripts/kanban_receipt_coverage.py [--db PATH] [--days N]
        [--grace-minutes N] [--verdicts PATH] [--json]
        [--emit-missing] [--limit N]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

STRICT_RE = re.compile(
    r"^VERDICT (CLEAN|REPAIR|REJECT|ESCALATE) — artifact ([0-9a-f]{8})"
    r" — checks: (\d+)/(\d+) pass — receipt: "
)
NON_COMPLETION_OUTCOMES = ("crashed", "timed_out", "gave_up", "blocked", "reclaimed")
EXIT_OK = 0
EXIT_GAP = 1
EXIT_TOOL_ERROR = 2


class CheckerError(Exception):
    """Missing/unreadable input — a tool error, not a coverage gap."""


def default_db_path() -> Path:
    env = os.environ.get("KANBAN_DB_PATH")
    if env:
        return Path(env)
    home = os.environ.get("HERMES_HOME", os.path.expanduser("~/.hermes"))
    return Path(home) / "kanban.db"


def default_verdicts_path() -> Path:
    audit = os.environ.get(
        "PRISMATIC_AUDIT_DIR", os.path.expanduser("~/.prismatic/audit")
    )
    return Path(audit) / "review-verdicts.jsonl"


def load_verdict_prefixes(path: Path) -> set[str]:
    if not path.exists():
        raise CheckerError(f"verdict store not found: {path}")
    prefixes: set[str] = set()
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            aid = row.get("artifact_id") if isinstance(row, dict) else None
            if isinstance(aid, str) and len(aid) >= 8:
                prefixes.add(aid[:8])
    return prefixes


def check_coverage(
    db_path: Path,
    verdicts_path: Path,
    *,
    days: float = 7,
    grace_minutes: float = 15,
    now: int | None = None,
) -> dict:
    if not db_path.exists():
        raise CheckerError(f"kanban DB not found: {db_path}")
    prefixes = load_verdict_prefixes(verdicts_path)
    now = int(time.time()) if now is None else now
    lo = now - int(days * 86400)
    grace_cutoff = now - int(grace_minutes * 60)
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        tasks = [
            dict(r)
            for r in con.execute(
                "SELECT id, title, assignee, completed_at FROM tasks "
                "WHERE status='done' AND completed_at > ? AND completed_at <= ?",
                (lo, now),
            )
        ]
        comments: dict[str, list[str]] = {}
        for r in con.execute(
            "SELECT task_id, body FROM task_comments WHERE body LIKE '%receipt%'"
        ):
            comments.setdefault(r["task_id"], []).append(r["body"] or "")
        archived = con.execute(
            "SELECT COUNT(*) FROM tasks WHERE status='archived' "
            "AND completed_at > ? AND completed_at <= ?",
            (lo, now),
        ).fetchone()[0]
        non_completion = {
            outcome: con.execute(
                "SELECT COUNT(*) FROM task_runs WHERE outcome=? "
                "AND ended_at > ? AND ended_at <= ?",
                (outcome, lo, now),
            ).fetchone()[0]
            for outcome in NON_COMPLETION_OUTCOMES
        }
    except sqlite3.Error as exc:
        raise CheckerError(f"kanban DB unreadable: {exc}") from exc
    finally:
        con.close()

    eligible, in_grace, missing, loose_only = [], 0, [], []
    strict = loose = trace_total = trace_strict = 0
    for t in tasks:
        if t["completed_at"] > grace_cutoff:
            in_grace += 1
            continue
        eligible.append(t)
        bodies = comments.get(t["id"], [])
        is_loose = bool(bodies)
        match = None
        for body in bodies:
            match = STRICT_RE.match(body)
            if match:
                break
        is_strict = bool(match and match.group(2) in prefixes)
        is_trace = "qlora" in (t["title"] or "").lower()
        loose += is_loose
        strict += is_strict
        trace_total += is_trace
        trace_strict += is_trace and is_strict
        if not is_strict:
            missing.append(t["id"])
            if is_loose:
                loose_only.append(t["id"])
    denom = len(eligible)
    return {
        "window_days": days,
        "grace_minutes": grace_minutes,
        "denominator_eligible": denom,
        "strict_receipts": strict,
        "loose_receipts": loose,
        "strict_pct": round(100 * strict / denom, 2) if denom else 100.0,
        "loose_pct": round(100 * loose / denom, 2) if denom else 100.0,
        "missing": missing,
        "loose_only": loose_only,
        "exclusions": {
            "in_grace": in_grace,
            "archived_with_completed_at": archived,
            "non_completion_run_outcomes": non_completion,
        },
        "trace_subset_included": {
            "eligible": trace_total,
            "strict": trace_strict,
            "strict_pct": round(100 * trace_strict / trace_total, 2)
            if trace_total
            else None,
        },
        "non_trace_subset": {
            "eligible": denom - trace_total,
            "strict": strict - trace_strict,
            "strict_pct": round(100 * (strict - trace_strict) / (denom - trace_total), 2)
            if denom - trace_total
            else None,
        },
    }


def emit_missing(task_ids: list[str], *, limit: int, emitter=None) -> dict:
    """Run the kanban adapter for missing completions. Idempotent upstream."""
    if emitter is None:
        # `python3 scripts/kanban_receipt_coverage.py` puts scripts/ on
        # sys.path, not the repo root; add both repo root and cwd so the
        # engine adapter imports from the checkout the operator ran in.
        for candidate in (Path(__file__).resolve().parent.parent, Path.cwd()):
            if str(candidate) not in sys.path:
                sys.path.insert(0, str(candidate))
        try:
            from prismatic.review_factory.adapters.kanban import run as emitter
            from prismatic.review_factory.adapters.kanban import register_runner
            from prismatic.review_factory.adapters.kanban import _process_runner
        except Exception as exc:  # noqa: BLE001
            raise CheckerError(
                f"emit mode needs an engine checkout on sys.path: {exc}"
            ) from exc
        register_runner(_process_runner)
    emitted, failed = [], []
    for task_id in task_ids[:limit]:
        try:
            rc = emitter(task_id)
        except Exception as exc:  # noqa: BLE001
            failed.append({"task_id": task_id, "error": str(exc)})
            continue
        (emitted if rc == 0 else failed).append(
            task_id if rc == 0 else {"task_id": task_id, "error": f"exit {rc}"}
        )
    return {"emitted": emitted, "failed": failed, "skipped_over_limit": max(0, len(task_ids) - limit)}


def format_report(r: dict) -> str:
    ex = r["exclusions"]
    lines = [
        f"eligible completions ({r['window_days']}d, grace {r['grace_minutes']}m): "
        f"{r['denominator_eligible']}",
        f"strict receipts: {r['strict_receipts']} ({r['strict_pct']}%)",
        f"loose receipts (dashboard definition): {r['loose_receipts']} ({r['loose_pct']}%)",
        f"missing strict receipt: {len(r['missing'])}"
        + (f" (loose-only: {len(r['loose_only'])})" if r["loose_only"] else ""),
        f"trace/QLoRA subset (included): {r['trace_subset_included']['strict']}/"
        f"{r['trace_subset_included']['eligible']} ({r['trace_subset_included']['strict_pct']}%)",
        f"non-trace subset: {r['non_trace_subset']['strict']}/"
        f"{r['non_trace_subset']['eligible']} ({r['non_trace_subset']['strict_pct']}%)",
        "exclusions (named, not in denominator): "
        f"in-grace={ex['in_grace']} archived={ex['archived_with_completed_at']} "
        + " ".join(f"{k}={v}" for k, v in ex["non_completion_run_outcomes"].items()),
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", default=None)
    p.add_argument("--verdicts", default=None)
    p.add_argument("--days", type=float, default=7)
    p.add_argument("--grace-minutes", type=float, default=15)
    p.add_argument("--json", action="store_true")
    p.add_argument("--emit-missing", action="store_true")
    p.add_argument("--limit", type=int, default=500)
    args = p.parse_args(argv)
    db = Path(args.db) if args.db else default_db_path()
    verdicts = Path(args.verdicts) if args.verdicts else default_verdicts_path()
    try:
        report = check_coverage(
            db, verdicts, days=args.days, grace_minutes=args.grace_minutes
        )
        emit_result = None
        if args.emit_missing and report["missing"]:
            emit_result = emit_missing(report["missing"], limit=args.limit)
            report = check_coverage(
                db, verdicts, days=args.days, grace_minutes=args.grace_minutes
            )
            report["emit"] = emit_result
    except CheckerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_TOOL_ERROR
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(format_report(report))
        if emit_result:
            print(
                f"emit-missing: emitted={len(emit_result['emitted'])} "
                f"failed={len(emit_result['failed'])} "
                f"skipped_over_limit={emit_result['skipped_over_limit']}"
            )
    return EXIT_OK if not report["missing"] else EXIT_GAP


if __name__ == "__main__":
    raise SystemExit(main())
