#!/usr/bin/env python3
"""Ruff drift ratchet gate.

Enforce a non-increasing baseline for ruff lint and format drift counts.
Fails the build if drift increases relative to the current baseline.

Usage:
    python scripts/check_ruff_ratchet.py               # compare mode
    python scripts/check_ruff_ratchet.py --update-baseline  # write baseline
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


SCOPES = ("prismatic/", "scripts/", "tests/")
DEFAULT_BASELINE = ".ruff-baseline.json"
REQUIRED_RUFF = "0.16.9"


def run_ruff_check() -> int:
    """Run ``ruff check --output-format=json`` over the scope dirs."""
    try:
        result = subprocess.run(
            ["ruff", "check", "--output-format=json"] + list(SCOPES),
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        print("ruff check failed: 'ruff' binary not found on PATH", file=sys.stderr)
        sys.exit(2)
    if result.returncode not in (0, 1):
        # ruff 0.16: 0 = no issues, 1 = issues found. Anything else is
        # a tooling error (e.g. missing binary, missing argument).
        err = result.stderr.strip() if result.stderr else "(no stderr)"
        print(f"ruff check failed (rc={result.returncode}): {err}", file=sys.stderr)
        sys.exit(2)
    errors = json.loads(result.stdout) if result.stdout else []
    return len(errors)


def run_ruff_format() -> int:
    """Run ``ruff format --check`` and count files needing reformat."""
    try:
        result = subprocess.run(
            ["ruff", "format", "--check"] + list(SCOPES),
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        print("ruff format --check failed: 'ruff' binary not found on PATH", file=sys.stderr)
        sys.exit(2)
    # ruff format --check returns 0 if clean, 1 if files would change.
    # Any other return code is a tooling error (missing ruff, etc.)
    if result.returncode not in (0, 1):
        err = result.stderr.strip() if result.stderr else "(no stderr)"
        print(
            f"ruff format --check failed (rc={result.returncode}): {err}",
            file=sys.stderr,
        )
        sys.exit(2)

    # ruff 0.16 format --check summary line patterns:
    #   "X files already formatted, Y would be reformatted"
    #   "X files would be reformatted"  (if none already formatted)
    #   "All files formatted"          (when everything is clean)
    # Also per-file lines: "Would reformat: path/to/file.py"
    drift = 0
    for line in result.stdout.splitlines():
        stripped = line.strip()
        # Summary line: "... N would be reformatted"
        # or "..., N files already formatted, M would be reformatted"
        # Extract the number before "would be reformatted"
        # Pattern A: "N would be reformatted" — number precedes "would"
        # Pattern B: "N files ... would be reformatted" — number precedes "files"
        # We look for the last numeric token before "would be reformatted"
        idx = stripped.find("would be reformatted")
        if idx >= 0:
            # Look backward from the start of "would" for a number
            prefix = stripped[:idx]
            tokens = prefix.split()
            for t in reversed(tokens):
                clean = t.rstrip(",")
                if clean.isdigit():
                    drift += int(clean)
                    break
        # Per-file line: "Would reformat: path/to/file.py"
        elif stripped.startswith("Would reformat:"):
            drift += 1

    return drift


def load_baseline(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        with open(path) as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError) as exc:
        print(f"ERROR: cannot read baseline {path}: {exc}", file=sys.stderr)
        sys.exit(2)


def write_baseline(path: Path, lint: int, fmt: int) -> None:
    data = {"lint_errors": lint, "format_drift_files": fmt}
    path.write_text(json.dumps(data, indent=2) + "\n")
    print(f"Baseline written: {path}  lint={lint}  fmt={fmt}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Ruff drift ratchet gate"
    )
    parser.add_argument(
        "--baseline",
        type=str,
        default=DEFAULT_BASELINE,
        help="Path to the baseline JSON file (default: .ruff-baseline.json)",
    )
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="Write current counts as the baseline instead of comparing",
    )
    args = parser.parse_args()

    baseline_path = Path(args.baseline)
    lint_errors = run_ruff_check()
    fmt_drift = run_ruff_format()

    print(f"Current counts — lint_errors={lint_errors}  format_drift={fmt_drift}")

    if args.update_baseline:
        write_baseline(baseline_path, lint_errors, fmt_drift)
        sys.exit(0)

    baseline = load_baseline(baseline_path)

    if baseline is None:
        # First run — create baseline and pass.
        write_baseline(baseline_path, lint_errors, fmt_drift)
        print("Baseline initialized (first run). Pass.")
        sys.exit(0)

    old_lint = baseline.get("lint_errors", 0)
    old_fmt = baseline.get("format_drift_files", 0)

    print(f"Baseline       — lint_errors={old_lint}  format_drift={old_fmt}")

    failed = False
    if lint_errors > old_lint:
        print(
            f"FAIL: lint errors increased {lint_errors} > {old_lint} "
            f"(+{lint_errors - old_lint})"
        )
        failed = True
    if fmt_drift > old_fmt:
        print(
            f"FAIL: format drift increased {fmt_drift} > {old_fmt} "
            f"(+{fmt_drift - old_fmt})"
        )
        failed = True

    if failed:
        print("\nRatchet gate FAILED — drift exceeds baseline.")
        sys.exit(1)

    print("Ratchet gate PASSED — drift within baseline.")
    sys.exit(0)


if __name__ == "__main__":
    main()
