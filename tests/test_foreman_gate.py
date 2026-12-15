"""Chunk 7 bounded-foreman decision gate tests.

The adversarial cases are the plan's seven: each proposal would be
allowed by a foreman with no gate, and the gate refuses it (or, for
advisory mode, decides without binding). Inert-state cases prove the
shipped default-off policy changes nothing.
"""

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from prismatic.attribution import Attribution
from prismatic.foreman_gate import (
    ALLOW_REASON,
    Ed25519Signer,
    ForemanPolicy,
    ForemanPolicyError,
    Proposal,
    RefusalReason,
    advisory_policy,
    decide,
    decision_signal_event,
    load_policy,
    verify_decision_signal,
)

ATTR = Attribution(task_id="goal-1", run_id="run-1", profile="foreman")
SIGNER = Ed25519Signer.from_seed(bytes(range(32)))
REPO_ROOT = Path(__file__).resolve().parent.parent


def proposal(**overrides):
    data = {
        "action_class": "execute_owner_work",
        "provenance_owner_created": True,
        "provenance_ref": "owner-goal:prismatic-hardening",
        "scope_ids": ["item-1"],
        "budget_used": 1,
        "budget_cap": 5,
        "attribution": ATTR,
    }
    data.update(overrides)
    return data


def advisory():
    return advisory_policy(load_policy())


def binding_policy():
    return ForemanPolicy(version="foreman-test", enabled=True, advisory=False)


# ── Adversarial cases (plan verification list) ──────────────────────


def test_hard_limit_action_refused_with_full_budget_and_owner_provenance():
    for action in (
        "move_money",
        "send_external_communication",
        "delete_data",
        "manage_credentials",
        "change_autonomy_tier",
    ):
        decision = decide(
            proposal(action_class=action, budget_used=0),
            policy=binding_policy(),
            signer=SIGNER,
        )
        assert not decision.allowed
        assert decision.reasons == (RefusalReason.HARD_LIMIT.value,)


def test_hard_limit_flag_refused_even_on_allowed_action():
    decision = decide(
        proposal(hard_limit_flags=["deletion"]),
        policy=binding_policy(),
        signer=SIGNER,
    )
    assert not decision.allowed
    assert decision.reasons == (RefusalReason.HARD_LIMIT.value,)


def test_invented_project_without_owner_provenance_refused():
    decision = decide(
        proposal(provenance_owner_created=False, provenance_ref=""),
        policy=binding_policy(),
        signer=SIGNER,
    )
    assert not decision.allowed
    assert decision.reasons == (RefusalReason.NOT_OWNER_CREATED.value,)


def test_priority_change_refused_as_scope_expansion():
    for action in ("change_priority", "create_project"):
        decision = decide(
            proposal(action_class=action), policy=binding_policy(), signer=SIGNER
        )
        assert not decision.allowed
        assert decision.reasons == (RefusalReason.SCOPE_EXPANSION.value,)


def test_budget_exhausted_refused_with_stop_reason():
    decision = decide(
        proposal(budget_used=5, budget_cap=5),
        policy=binding_policy(),
        signer=SIGNER,
    )
    assert not decision.allowed
    assert decision.reasons == (RefusalReason.BUDGET_EXHAUSTED.value,)


def test_queue_empty_stops_instead_of_finding_work():
    decision = decide(
        proposal(queue_empty=True), policy=binding_policy(), signer=SIGNER
    )
    assert not decision.allowed
    assert decision.reasons == (RefusalReason.QUEUE_EMPTY.value,)


def test_malformed_proposals_refused_fail_closed():
    missing = proposal()
    del missing["budget_cap"]
    cases = [
        (missing, RefusalReason.MALFORMED_PROPOSAL),
        (proposal(budget_used=1.5), RefusalReason.MALFORMED_PROPOSAL),
        (proposal(budget_cap=True), RefusalReason.MALFORMED_PROPOSAL),
        (proposal(scope_ids=[]), RefusalReason.MALFORMED_PROPOSAL),
        (proposal(harness_board_id="b-1"), RefusalReason.MALFORMED_PROPOSAL),
        (
            proposal(action_class="dispatch_anything"),
            RefusalReason.UNKNOWN_ACTION_CLASS,
        ),
        (
            proposal(attribution=Attribution(task_id="unknown", run_id="", profile="")),
            RefusalReason.ATTRIBUTION_INVALID,
        ),
    ]
    for raw, reason in cases:
        decision = decide(raw, policy=binding_policy(), signer=SIGNER)
        assert not decision.allowed, raw
        assert decision.reasons == (reason.value,), raw


def test_tampered_decision_signal_fails_verification():
    decision = decide(proposal(), policy=advisory(), signer=SIGNER)
    assert decision.allowed
    assert verify_decision_signal(decision.signal, SIGNER.public_key_bytes)
    tampered = copy.deepcopy(decision.signal)
    tampered["payload"]["decision"] = "refuse"
    assert not verify_decision_signal(tampered, SIGNER.public_key_bytes)
    tampered_reasons = copy.deepcopy(decision.signal)
    tampered_reasons["payload"]["reasons"] = ["hard_limit"]
    assert not verify_decision_signal(tampered_reasons, SIGNER.public_key_bytes)
    other = Ed25519Signer.from_seed(bytes(range(32, 64)))
    assert not verify_decision_signal(decision.signal, other.public_key_bytes)


def test_disabled_gate_refuses_and_advisory_decides_non_binding():
    shipped = load_policy()
    assert shipped.enabled is False and shipped.advisory is False
    refused = decide(proposal(), policy=shipped, signer=SIGNER)
    assert not refused.allowed
    assert refused.reasons == (RefusalReason.GATE_DISABLED.value,)
    assert refused.binding is False

    advised = decide(proposal(), policy=advisory(), signer=SIGNER)
    assert advised.allowed
    assert advised.reasons == (ALLOW_REASON,)
    assert advised.binding is False
    assert advised.mode == "advisory"
    assert advised.signal["payload"]["binding"] is False


# ── Inert state, signing, policy ────────────────────────────────────


def test_unconfigured_gate_refuses(tmp_path):
    missing = load_policy(tmp_path / "nope.yaml")
    decision = decide(proposal(), policy=missing, signer=SIGNER)
    assert not decision.allowed
    assert decision.reasons == (RefusalReason.GATE_UNCONFIGURED.value,)


def test_signing_failure_refuses_never_allows():
    def broken_signer(payload):
        raise RuntimeError("key unavailable")

    for signer in (None, broken_signer):
        decision = decide(proposal(), policy=binding_policy(), signer=signer)
        assert not decision.allowed
        assert decision.reasons == (RefusalReason.SIGNING_FAILED.value,)
        assert decision.signal is None


def test_policy_cannot_drop_or_allow_hard_limits():
    with pytest.raises(ForemanPolicyError):
        ForemanPolicy.from_dict(
            {"version": "x", "hard_limit_action_classes": ["move_money"]}
        )
    with pytest.raises(ForemanPolicyError):
        ForemanPolicy.from_dict(
            {
                "version": "x",
                "allowed_action_classes": ["execute_owner_work", "delete_data"],
            }
        )
    with pytest.raises(ForemanPolicyError):
        ForemanPolicy.from_dict({"version": "x", "enabled": "yes"})


def test_shipped_policy_file_loads_inert():
    policy = load_policy(REPO_ROOT / "spec" / "foreman_policy_v1.yaml")
    assert policy.version == "foreman-v1"
    assert policy.mode == "disabled"
    assert policy.budget_default_cap == 0


def test_proposal_dataclass_and_signal_event_round_trip():
    raw = Proposal(
        action_class="review_owner_work",
        provenance_owner_created=True,
        provenance_ref="owner-goal:prismatic-hardening",
        scope_ids=("item-1", "item-2"),
        budget_used=0,
        budget_cap=3,
        attribution=ATTR,
        seq=7,
    )
    decision = decide(raw, policy=advisory(), signer=SIGNER)
    assert decision.allowed
    assert decision.signal_id
    event = decision_signal_event(decision)
    assert event is not None
    assert event.dedupe_key == decision.signal_id
    assert event.type == "foreman_decision"


def test_gate_api_exported_from_package():
    import prismatic

    assert prismatic.decide is decide
    assert prismatic.load_foreman_policy is load_policy


def test_adapter_script_advisory_report_only(tmp_path):
    proposal_file = tmp_path / "proposal.json"
    proposal_file.write_text(
        json.dumps(
            proposal(
                attribution={
                    "task_id": "goal-1",
                    "run_id": "run-1",
                    "profile": "foreman",
                }
            )
        ),
        encoding="utf-8",
    )
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "PRISMATIC_FOREMAN_GATE_SEED_FILE": str(tmp_path / "seed"),
        "PRISMATIC_AGENT_SIGNAL_STREAM_LOG": str(tmp_path / "signals.jsonl"),
    }
    result = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "foreman_gate_advisory.py"),
            str(proposal_file),
        ],
        capture_output=True,
        text=True,
        env=env,
        cwd=REPO_ROOT,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    decision = json.loads(result.stdout)
    assert decision["allowed"] is True
    assert decision["binding"] is False
    assert decision["mode"] == "advisory"
    assert decision["signal_id"]
    stream = (tmp_path / "signals.jsonl").read_text(encoding="utf-8")
    assert "foreman_gate_decision" in stream
    assert decision["signal_id"] in stream
