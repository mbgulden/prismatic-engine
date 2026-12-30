#!/usr/bin/env python3
"""File-access emitter coverage checker (K05 Phase 1).

Enumerates every fleet edit route, probes each route's wiring artifact
in the repo tree, and reports coverage with an explicit denominator.
A route counts as wired only when its emitter artifact exists and
carries the required markers. Shell/API bypass routes are named gaps:
they are detected after the fact by ``coverage_gaps`` (unmatched
deliverable hashes), never claimed as emitted.

Usage: python3 scripts/check_file_access_coverage.py [--root DIR] [--json]
Exit 0 always (report-only); exit 2 on a malformed registry fixture.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# route_id, family, description, probe file, required markers, gap note
ROUTES = [
    {
        "id": "kanban_file_tools",
        "family": "kanban workers",
        "description": "Hermes worker file tools (write_file/patch/read_file)",
        "probe": "prismatic/shipped_plugins/hermes-plugin-file-access/__init__.py",
        "markers": ["register_hook", "post_tool_call", "PRISMATIC_FILE_ACCESS_EVENTS"],
        "gap": "plugin not shipped/installed",
    },
    {
        "id": "kanban_shell_writes",
        "family": "kanban workers",
        "description": "Hermes worker terminal/shell writes (redirects, sed, python)",
        "probe": None,
        "markers": [],
        "gap": "bypasses file tools; detected only as unmatched deliverable hash via coverage_gaps",
    },
    {
        "id": "muse_file_tools",
        "family": "muse subagents",
        "description": "Muse subagent file tools (write/edit/read on muse-1)",
        "probe": "scripts/file_access_emit.py",
        "markers": ["emit_file_access", "--reason"],
        "gap": "no callable emitter for muse agents (no hook API)",
    },
    {
        "id": "muse_exec_writes",
        "family": "muse subagents",
        "description": "Muse exec shell writes (redirects, heredocs, python)",
        "probe": None,
        "markers": [],
        "gap": "bypasses file tools; detected only as unmatched deliverable hash via coverage_gaps",
    },
    {
        "id": "cron_agent_jobs",
        "family": "cron jobs",
        "description": "Agent cron jobs editing files (muse crons, foreman)",
        "probe": "scripts/file_access_emit.py",
        "markers": ["--profile", "cron"],
        "gap": "cron agents have no emitter to call",
    },
    {
        "id": "cron_script_jobs",
        "family": "cron jobs",
        "description": "Script cron/systemd jobs writing files on the box",
        "probe": "prismatic/file_access.py",
        "markers": ["def emit_file_access", "PRISMATIC_FILE_ACCESS_EVENTS"],
        "gap": "scripts cannot import an emitter helper",
    },
    {
        "id": "standalone_scripts",
        "family": "scripts",
        "description": "Standalone scripts (repo scripts/, workspace/bin)",
        "probe": "prismatic/file_access.py",
        "markers": ["def emit_file_access", "coverage_gaps"],
        "gap": "no importable emitter helper on main",
    },
    {
        "id": "github_api_writes",
        "family": "scripts",
        "description": "GitHub Contents/Git-Data API writes (no local file)",
        "probe": None,
        "markers": [],
        "gap": "hash known at call site but gh-push-commit/ghpush carry no emitter hook",
    },
]


def check_routes(root: Path, routes: list[dict]) -> dict:
    results = []
    for route in routes:
        wired = False
        evidence = ""
        probe = route.get("probe")
        if probe:
            path = root / probe
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace")
                missing = [m for m in route.get("markers", []) if m not in text]
                wired = not missing
                evidence = (
                    f"{probe} markers ok"
                    if wired
                    else f"{probe} missing markers {missing}"
                )
            else:
                evidence = f"{probe} absent"
        else:
            evidence = "no emitter artifact by design (bypass route)"
        results.append(
            {
                "id": route["id"],
                "family": route["family"],
                "description": route["description"],
                "wired": wired,
                "evidence": evidence,
                "gap": None if wired else route.get("gap", ""),
            }
        )
    wired_n = sum(1 for r in results if r["wired"])
    total = len(results)
    return {
        "wired": wired_n,
        "total": total,
        "coverage_pct": round(100.0 * wired_n / total, 1) if total else 0.0,
        "routes": results,
        "gaps": [r["id"] for r in results if not r["wired"]],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="repo root to probe")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.add_argument(
        "--registry",
        help="JSON file with a routes list (fixtures); default: built-in registry",
    )
    args = parser.parse_args(argv)
    routes = ROUTES
    if args.registry:
        try:
            routes = json.loads(Path(args.registry).read_text(encoding="utf-8"))
            assert isinstance(routes, list) and all(
                isinstance(r, dict) and "id" in r for r in routes
            )
        except Exception as exc:
            print(f"malformed registry: {exc}", file=sys.stderr)
            return 2
    report = check_routes(Path(args.root), routes)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for r in report["routes"]:
            mark = "WIRED" if r["wired"] else "GAP  "
            print(f"{mark} {r['id']:<22} [{r['family']}] {r['evidence']}")
            if not r["wired"]:
                print(f"      gap: {r['gap']}")
        print(
            f"coverage: {report['wired']}/{report['total']} routes wired "
            f"= {report['coverage_pct']}%"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
