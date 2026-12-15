#!/usr/bin/env python3
"""Adapter one: consult the bounded-foreman gate in advisory mode.

This script is adapter tooling, not core. It reads one harness-neutral
proposal as JSON, asks ``prismatic.foreman_gate.decide`` under the
shipped policy forced to advisory (report-only, ``binding: false``),
records the decision on the dashboard agent-signal stream, and prints
the decision as JSON. It never blocks, dispatches, or schedules
anything; the calling foreman records agreement or disagreement and
carries on exactly as before.

Signing key: ``PRISMATIC_FOREMAN_GATE_SEED_FILE`` or
``~/.prismatic/keys/foreman-gate-ed25519.seed`` (32 raw bytes). The
adapter creates it with owner-only permissions on first use so signed
decision signals stay verifiable across runs; the seed never prints.

Usage:
    foreman_gate_advisory.py proposal.json
    foreman_gate_advisory.py - < proposal.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from prismatic.agent_signal_stream import record_agent_signal  # noqa: E402
from prismatic.foreman_gate import (  # noqa: E402
    Ed25519Signer,
    advisory_policy,
    decide,
    load_policy,
)


def _load_or_create_signer() -> Ed25519Signer:
    seed_file = Path(
        os.environ.get(
            "PRISMATIC_FOREMAN_GATE_SEED_FILE",
            str(Path.home() / ".prismatic" / "keys" / "foreman-gate-ed25519.seed"),
        )
    ).expanduser()
    if seed_file.exists():
        return Ed25519Signer.from_seed(seed_file.read_bytes())
    seed = os.urandom(32)
    seed_file.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(seed_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(seed)
    return Ed25519Signer.from_seed(seed)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("proposal", help="proposal JSON file, or - for stdin")
    parser.add_argument(
        "--no-dashboard",
        action="store_true",
        help="skip recording the decision on the dashboard signal stream",
    )
    args = parser.parse_args(argv)

    raw = (
        sys.stdin.read()
        if args.proposal == "-"
        else Path(args.proposal).read_text(encoding="utf-8")
    )
    proposal = json.loads(raw)
    signer = _load_or_create_signer()
    decision = decide(proposal, policy=advisory_policy(load_policy()), signer=signer)

    result = {
        "allowed": decision.allowed,
        "binding": decision.binding,
        "mode": decision.mode,
        "reasons": list(decision.reasons),
        "policy_version": decision.policy_version,
        "signal_id": decision.signal_id,
        "signal": decision.signal,
    }
    if not args.no_dashboard:
        record_agent_signal(
            agent="night-shift-foreman",
            event_type="foreman_gate_decision",
            status="allow" if decision.allowed else "refuse",
            message=(
                f"foreman gate advisory: {'allow' if decision.allowed else 'refuse'} "
                f"reasons={','.join(decision.reasons)} binding=false "
                f"signal_id={decision.signal_id}"
            ),
            source="foreman_gate",
            metadata={
                "signal_id": decision.signal_id,
                "allowed": decision.allowed,
                "binding": decision.binding,
                "mode": decision.mode,
                "reasons": list(decision.reasons),
                "policy_version": decision.policy_version,
            },
        )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
