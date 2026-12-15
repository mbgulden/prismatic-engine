#!/usr/bin/env python3
"""Callable file-access emitter for routes with no tool-hook API.

Muse subagents, agent cron jobs, and standalone scripts call this
after an edit so the edit carries a reason + pre/post SHA-256 event
(K05 Phase 1). Default-off: without PRISMATIC_FILE_ACCESS_EVENTS=1
(or --enable) it prints ``disabled`` and exits 0, so wiring it into a
script or cron body is additive and safe before the flag is turned on.

Examples:
  # muse subagent after muse.write / muse.edit
  python3 scripts/file_access_emit.py --path docs/x.md \
      --reason "t_123 update runbook" --profile muse --task t_123

  # cron job (profile cron) after writing its report
  python3 scripts/file_access_emit.py --path reports/daily.md \
      --reason "nightly report" --profile cron --task nightly-report
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# NOTE: prismatic imports are deferred into main() after the enabled
# check. The disabled-by-default path must stay stdlib-only so wiring
# this script into a cron/subagent body is safe in a bare environment
# (no installed prismatic dependencies) before the flag is turned on.


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", required=True, help="edited file path")
    parser.add_argument("--reason", required=True, help="why the file was touched")
    parser.add_argument(
        "--op", default="write", choices=["read", "write", "patch", "delete"]
    )
    parser.add_argument(
        "--profile", default="muse", help="muse | cron | script | <worker>"
    )
    parser.add_argument("--task", default="", help="task id attribution")
    parser.add_argument("--run", default="", help="run id attribution")
    parser.add_argument(
        "--repo-root", default=".", help="root paths are relativized against"
    )
    parser.add_argument(
        "--pre-hash", default=None, help="sha256 before the edit, if known"
    )
    parser.add_argument("--db", default=None, help="telemetry DB path override")
    parser.add_argument(
        "--enable", action="store_true", help="emit even if flag env is off"
    )
    args = parser.parse_args(argv)

    # Same flag semantics as prismatic.file_access.file_access_enabled,
    # inlined so the disabled path needs no prismatic imports.
    enabled = args.enable or os.environ.get(
        "PRISMATIC_FILE_ACCESS_EVENTS", ""
    ).strip().lower() in {"1", "true", "yes", "on"}
    if not enabled:
        print("disabled (PRISMATIC_FILE_ACCESS_EVENTS off); no event emitted")
        return 0

    from prismatic.attribution import Attribution
    from prismatic.file_access import emit_file_access

    post_hash = None
    target = Path(args.path)
    if args.op != "delete" and target.is_file():
        post_hash = hashlib.sha256(target.read_bytes()).hexdigest()

    from prismatic.telemetry import TelemetryCollector

    collector = TelemetryCollector(db_path=args.db)

    ok = emit_file_access(
        path=args.path,
        reason=args.reason,
        op=args.op,
        attribution=Attribution(
            task_id=args.task, run_id=args.run, profile=args.profile
        ),
        repo_root=args.repo_root,
        pre_hash=args.pre_hash,
        post_hash=post_hash,
        collector=collector,
        enabled=True,
    )
    if ok:
        collector.flush()  # daemon drain thread dies with this process
    print("emitted" if ok else "not emitted (unsafe path or collector error)")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
