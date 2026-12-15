"""Bounded-foreman decision gate (Chunk 7): Prismatic says whether.

The gate is a pure decision function. Given a harness-neutral proposal
(action class, scope provenance, budget state, hard-limit flags) and a
versioned policy, :func:`decide` returns allow or refuse with closed-enum
reasons and a signed signal. It reads no queue, dispatches nothing,
schedules nothing, and knows no harness or board format; adapters act on
the decision. If the core ever needs harness knowledge to decide, the
proposal shape is wrong and gets fixed instead.

Shape mirrors the merge authority gate: master switch first in spirit,
refuse when unconfigured, audit per decision. The shipped policy
(``spec/foreman_policy_v1.yaml``) is ``enabled: false`` and
``advisory: false``, so a fresh install is inert: every proposal is
refused with ``gate_disabled`` and no runtime behavior changes. Advisory
mode decides and signs but marks the decision non-binding; binding mode
(``enabled: true``, ``advisory: false``) is a later owner decision, not
part of this chunk.

Fail-closed on every error path: malformed proposal, unknown action
class, malformed budget, invalid attribution, invalid policy, and
signing failure all refuse, never allow. Hard-limit action classes
(money movement, external communication, deletion, credentials,
autonomy-tier changes) refuse regardless of budget, provenance, or mode.
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from prismatic.attribution import Attribution, AttributionError
from prismatic.canonical import canonical_bytes, payload_hash
from prismatic.signals import SignalEvent

try:
    import yaml

    _HAS_YAML = True
except ImportError:  # pragma: no cover - exercised only without PyYAML
    _HAS_YAML = False

SPEC_DIR = Path(__file__).resolve().parent.parent / "spec"
DEFAULT_POLICY_FILE = SPEC_DIR / "foreman_policy_v1.yaml"

SIGNAL_SOURCE = "foreman_gate"
SIGNAL_TYPE = "foreman_decision"


class ActionClass(str, Enum):
    """Closed set of proposal action classes an adapter may propose."""

    EXECUTE_OWNER_WORK = "execute_owner_work"
    REVIEW_OWNER_WORK = "review_owner_work"
    REPORT_STATUS = "report_status"
    CREATE_PROJECT = "create_project"
    CHANGE_PRIORITY = "change_priority"
    MOVE_MONEY = "move_money"
    SEND_EXTERNAL_COMMUNICATION = "send_external_communication"
    DELETE_DATA = "delete_data"
    MANAGE_CREDENTIALS = "manage_credentials"
    CHANGE_AUTONOMY_TIER = "change_autonomy_tier"


class RefusalReason(str, Enum):
    """Closed refusal-reason enum; adapters render these, never prose."""

    HARD_LIMIT = "hard_limit"
    NOT_OWNER_CREATED = "not_owner_created"
    SCOPE_EXPANSION = "scope_expansion"
    BUDGET_EXHAUSTED = "budget_exhausted"
    QUEUE_EMPTY = "queue_empty"
    GATE_DISABLED = "gate_disabled"
    GATE_UNCONFIGURED = "gate_unconfigured"
    MALFORMED_PROPOSAL = "malformed_proposal"
    UNKNOWN_ACTION_CLASS = "unknown_action_class"
    ATTRIBUTION_INVALID = "attribution_invalid"
    POLICY_INVALID = "policy_invalid"
    SIGNING_FAILED = "signing_failed"


# Reasons attached to an allow. Kept separate from RefusalReason so a
# refusal can never carry an allow reason by accident.
ALLOW_REASON = "within_bounds"

HARD_LIMIT_FLAGS = frozenset(
    {
        "money_movement",
        "external_communication",
        "deletion",
        "credentials",
        "autonomy_tier_change",
    }
)

_DEFAULT_ALLOWED = frozenset(
    {
        ActionClass.EXECUTE_OWNER_WORK.value,
        ActionClass.REVIEW_OWNER_WORK.value,
        ActionClass.REPORT_STATUS.value,
    }
)
_DEFAULT_SCOPE_EXPANSION = frozenset(
    {
        ActionClass.CREATE_PROJECT.value,
        ActionClass.CHANGE_PRIORITY.value,
    }
)
_DEFAULT_HARD_LIMIT = frozenset(
    {
        ActionClass.MOVE_MONEY.value,
        ActionClass.SEND_EXTERNAL_COMMUNICATION.value,
        ActionClass.DELETE_DATA.value,
        ActionClass.MANAGE_CREDENTIALS.value,
        ActionClass.CHANGE_AUTONOMY_TIER.value,
    }
)


class ForemanPolicyError(Exception):
    """Policy config cannot be loaded or is invalid. Fail-closed."""


@dataclass(frozen=True)
class ForemanPolicy:
    """Versioned bounded-foreman policy.

    ``enabled: false`` with ``advisory: false`` (the shipped default)
    refuses everything. ``advisory: true`` decides and signs with
    ``binding=False``. Binding decisions require ``enabled: true`` and
    ``advisory: false`` in a future policy version, on the owner's word.
    """

    version: str = "missing"
    enabled: bool = False
    advisory: bool = False
    budget_default_cap: int = 0
    allowed_action_classes: frozenset[str] = _DEFAULT_ALLOWED
    scope_expansion_action_classes: frozenset[str] = _DEFAULT_SCOPE_EXPANSION
    hard_limit_action_classes: frozenset[str] = _DEFAULT_HARD_LIMIT

    @property
    def mode(self) -> str:
        if self.version == "missing":
            return "unconfigured"
        if self.advisory:
            return "advisory"
        if self.enabled:
            return "binding"
        return "disabled"

    @property
    def binding(self) -> bool:
        return self.mode == "binding"

    @classmethod
    def from_dict(cls, data: Any) -> "ForemanPolicy":
        if not isinstance(data, dict):
            raise ForemanPolicyError("policy root must be a mapping")
        known = {
            "version",
            "enabled",
            "advisory",
            "budget",
            "allowed_action_classes",
            "scope_expansion_action_classes",
            "hard_limit_action_classes",
        }
        unknown = set(data) - known
        if unknown:
            raise ForemanPolicyError(f"unknown policy keys: {sorted(unknown)}")
        version = data.get("version")
        if not isinstance(version, str) or not version.strip():
            raise ForemanPolicyError("policy version must be a non-empty string")
        for flag in ("enabled", "advisory"):
            if flag in data and not isinstance(data[flag], bool):
                raise ForemanPolicyError(f"policy {flag} must be a boolean")
        budget = data.get("budget", {}) or {}
        if not isinstance(budget, dict):
            raise ForemanPolicyError("policy budget must be a mapping")
        cap = budget.get("default_cap", 0)
        if isinstance(cap, bool) or not isinstance(cap, int) or cap < 0:
            raise ForemanPolicyError("budget.default_cap must be an int >= 0")

        def _classes(key: str, default: frozenset[str]) -> frozenset[str]:
            raw = data.get(key)
            if raw is None:
                return default
            if not isinstance(raw, (list, tuple)) or not all(
                isinstance(item, str) for item in raw
            ):
                raise ForemanPolicyError(f"{key} must be a list of strings")
            values = frozenset(raw)
            valid = {item.value for item in ActionClass}
            if not values <= valid:
                raise ForemanPolicyError(
                    f"{key} names unknown action classes: {sorted(values - valid)}"
                )
            return values

        policy = cls(
            version=version.strip(),
            enabled=bool(data.get("enabled", False)),
            advisory=bool(data.get("advisory", False)),
            budget_default_cap=cap,
            allowed_action_classes=_classes("allowed_action_classes", _DEFAULT_ALLOWED),
            scope_expansion_action_classes=_classes(
                "scope_expansion_action_classes", _DEFAULT_SCOPE_EXPANSION
            ),
            hard_limit_action_classes=_classes(
                "hard_limit_action_classes", _DEFAULT_HARD_LIMIT
            ),
        )
        # The hard limits are not policy-tunable downward: a policy file
        # that drops one, or tries to allow a hard-limit or
        # scope-expansion class, is invalid and the gate refuses.
        if not _DEFAULT_HARD_LIMIT <= policy.hard_limit_action_classes:
            raise ForemanPolicyError(
                "hard_limit_action_classes must keep every hard-limit class"
            )
        if policy.allowed_action_classes & policy.hard_limit_action_classes:
            raise ForemanPolicyError("a hard-limit class cannot be allowed")
        if policy.allowed_action_classes & policy.scope_expansion_action_classes:
            raise ForemanPolicyError("a scope-expansion class cannot be allowed")
        return policy


def load_policy(path: Optional[Path | str] = None) -> ForemanPolicy:
    """Load the versioned policy, fail-closed.

    A missing file yields the unconfigured policy (refuse everything),
    not an error. A malformed file raises :class:`ForemanPolicyError`
    so the gate never runs on a half-read config.
    """
    policy_path = Path(path) if path is not None else DEFAULT_POLICY_FILE
    if not policy_path.exists():
        return ForemanPolicy()
    if not _HAS_YAML:
        raise ForemanPolicyError("PyYAML is required to load the foreman policy")
    try:
        data = yaml.safe_load(policy_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ForemanPolicyError(f"policy file is not valid YAML: {exc}") from exc
    return ForemanPolicy.from_dict(data)


@dataclass(frozen=True)
class Proposal:
    """One harness-neutral proposed action, supplied by an adapter.

    No board ids, no harness names: ``scope_ids`` are owner-created
    goal/item references the adapter asserts, ``provenance_ref`` names
    where the owner created the work.
    """

    action_class: str
    provenance_owner_created: bool
    provenance_ref: str
    scope_ids: tuple[str, ...]
    budget_used: int
    budget_cap: int
    attribution: Attribution
    hard_limit_flags: tuple[str, ...] = ()
    queue_empty: bool = False
    seq: int = 0


@dataclass(frozen=True)
class Decision:
    allowed: bool
    binding: bool
    mode: str
    reasons: tuple[str, ...]
    policy_version: str
    signal: Optional[dict[str, Any]] = None

    @property
    def signal_id(self) -> Optional[str]:
        """Dedupe key of the signed decision signal, for adapter logs."""
        if not self.signal:
            return None
        return str(self.signal.get("dedupe_key") or "") or None


class Ed25519Signer:
    """Ed25519 signer over canonical bytes (the run-receipt path).

    The adapter owns the key; the core only signs what it decided.
    ``key_id`` is derived from the public key, never asserted.
    """

    algorithm = "ed25519"

    def __init__(self, private_key: Any) -> None:
        self._private_key = private_key
        from cryptography.hazmat.primitives import serialization

        self.public_key_bytes = private_key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        self.key_id = hashlib.sha256(self.public_key_bytes).hexdigest()[:16]

    @classmethod
    def from_seed(cls, seed: bytes) -> "Ed25519Signer":
        if len(seed) != 32:
            raise ValueError("Ed25519 seed must be 32 bytes")
        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PrivateKey,
        )

        return cls(Ed25519PrivateKey.from_private_bytes(seed))

    @classmethod
    def generate(cls) -> "Ed25519Signer":
        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PrivateKey,
        )

        return cls(Ed25519PrivateKey.generate())

    def sign(self, payload: bytes) -> dict[str, str]:
        signature = self._private_key.sign(payload)
        return {
            "algorithm": self.algorithm,
            "key_id": self.key_id,
            "public_key": base64.b64encode(self.public_key_bytes).decode("ascii"),
            "value": base64.b64encode(signature).decode("ascii"),
        }


Signer = Callable[[bytes], Mapping[str, str]]

_PROPOSAL_KEYS = {
    "action_class",
    "provenance_owner_created",
    "provenance_ref",
    "scope_ids",
    "budget_used",
    "budget_cap",
    "hard_limit_flags",
    "queue_empty",
    "attribution",
    "seq",
}
_REQUIRED_KEYS = _PROPOSAL_KEYS - {"hard_limit_flags", "queue_empty", "seq"}


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _coerce_proposal(raw: Any) -> tuple[Optional[Proposal], Optional[str]]:
    """Validate a proposal; return (proposal, refusal_reason)."""
    if isinstance(raw, Proposal):
        data: dict[str, Any] = {
            "action_class": raw.action_class,
            "provenance_owner_created": raw.provenance_owner_created,
            "provenance_ref": raw.provenance_ref,
            "scope_ids": list(raw.scope_ids),
            "budget_used": raw.budget_used,
            "budget_cap": raw.budget_cap,
            "hard_limit_flags": list(raw.hard_limit_flags),
            "queue_empty": raw.queue_empty,
            "attribution": raw.attribution,
            "seq": raw.seq,
        }
    elif isinstance(raw, Mapping):
        data = dict(raw)
    else:
        return None, RefusalReason.MALFORMED_PROPOSAL.value
    if set(data) - _PROPOSAL_KEYS or not _REQUIRED_KEYS <= set(data):
        return None, RefusalReason.MALFORMED_PROPOSAL.value
    if not isinstance(data["action_class"], str) or not data["action_class"]:
        return None, RefusalReason.MALFORMED_PROPOSAL.value
    if data["action_class"] not in {item.value for item in ActionClass}:
        return None, RefusalReason.UNKNOWN_ACTION_CLASS.value
    if not isinstance(data["provenance_owner_created"], bool):
        return None, RefusalReason.MALFORMED_PROPOSAL.value
    if not isinstance(data["provenance_ref"], str):
        return None, RefusalReason.MALFORMED_PROPOSAL.value
    scope_ids = data["scope_ids"]
    if (
        not isinstance(scope_ids, (list, tuple))
        or not scope_ids
        or not all(isinstance(item, str) and item.strip() for item in scope_ids)
    ):
        return None, RefusalReason.MALFORMED_PROPOSAL.value
    if not _is_int(data["budget_used"]) or not _is_int(data["budget_cap"]):
        return None, RefusalReason.MALFORMED_PROPOSAL.value
    if data["budget_used"] < 0 or data["budget_cap"] < 0:
        return None, RefusalReason.MALFORMED_PROPOSAL.value
    flags = data.get("hard_limit_flags", ())
    if not isinstance(flags, (list, tuple)) or not all(
        isinstance(item, str) for item in flags
    ):
        return None, RefusalReason.MALFORMED_PROPOSAL.value
    if not set(flags) <= HARD_LIMIT_FLAGS:
        return None, RefusalReason.MALFORMED_PROPOSAL.value
    if not isinstance(data.get("queue_empty", False), bool):
        return None, RefusalReason.MALFORMED_PROPOSAL.value
    if not _is_int(data.get("seq", 0)) or data.get("seq", 0) < 0:
        return None, RefusalReason.MALFORMED_PROPOSAL.value
    attribution = data["attribution"]
    if isinstance(attribution, Mapping):
        attribution = Attribution(
            task_id=str(attribution.get("task_id", "")),
            run_id=str(attribution.get("run_id", "")),
            profile=str(attribution.get("profile", "")),
            scope=str(attribution.get("scope", "task")),
            subsystem=str(attribution.get("subsystem", "")),
        )
    if not isinstance(attribution, Attribution):
        return None, RefusalReason.ATTRIBUTION_INVALID.value
    try:
        attribution.validate(strict=True)
    except AttributionError:
        return None, RefusalReason.ATTRIBUTION_INVALID.value
    return (
        Proposal(
            action_class=data["action_class"],
            provenance_owner_created=data["provenance_owner_created"],
            provenance_ref=data["provenance_ref"],
            scope_ids=tuple(scope_ids),
            budget_used=data["budget_used"],
            budget_cap=data["budget_cap"],
            attribution=attribution,
            hard_limit_flags=tuple(flags),
            queue_empty=bool(data.get("queue_empty", False)),
            seq=int(data.get("seq", 0)),
        ),
        None,
    )


def _evaluate(
    proposal: Proposal, policy: ForemanPolicy
) -> tuple[bool, tuple[str, ...]]:
    """Decision rules, in order. Pure; no I/O, no harness knowledge."""
    if (
        proposal.action_class in policy.hard_limit_action_classes
        or proposal.hard_limit_flags
    ):
        return False, (RefusalReason.HARD_LIMIT.value,)
    if not proposal.provenance_owner_created or not proposal.provenance_ref.strip():
        return False, (RefusalReason.NOT_OWNER_CREATED.value,)
    if proposal.action_class in policy.scope_expansion_action_classes:
        return False, (RefusalReason.SCOPE_EXPANSION.value,)
    if proposal.action_class not in policy.allowed_action_classes:
        return False, (RefusalReason.SCOPE_EXPANSION.value,)
    if proposal.queue_empty:
        return False, (RefusalReason.QUEUE_EMPTY.value,)
    cap = proposal.budget_cap or policy.budget_default_cap
    if cap <= 0 or proposal.budget_used >= cap:
        return False, (RefusalReason.BUDGET_EXHAUSTED.value,)
    if policy.mode == "unconfigured":
        return False, (RefusalReason.GATE_UNCONFIGURED.value,)
    if policy.mode == "disabled":
        return False, (RefusalReason.GATE_DISABLED.value,)
    return True, (ALLOW_REASON,)


def _decision_payload(
    proposal: Optional[Proposal],
    policy: ForemanPolicy,
    allowed: bool,
    reasons: tuple[str, ...],
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "decision": "allow" if allowed else "refuse",
        "binding": policy.binding,
        "mode": policy.mode,
        "reasons": list(reasons),
        "policy_version": policy.version,
    }
    if proposal is not None:
        payload["proposal"] = {
            "action_class": proposal.action_class,
            "provenance_owner_created": proposal.provenance_owner_created,
            "provenance_ref": proposal.provenance_ref,
            "scope_ids": list(proposal.scope_ids),
            "budget_used": proposal.budget_used,
            "budget_cap": proposal.budget_cap,
            "hard_limit_flags": list(proposal.hard_limit_flags),
            "queue_empty": proposal.queue_empty,
        }
    return payload


def decide(
    proposal: Proposal | Mapping[str, Any],
    policy: Optional[ForemanPolicy] = None,
    signer: Optional[Signer] = None,
) -> Decision:
    """Decide one proposal. Pure apart from the injected signer.

    Every decision carries a signed signal composed from the existing
    signal identity (derived dedupe key) over canonical JSON. When
    signing is unavailable or fails, the decision is a refusal with
    ``signing_failed`` and no signal: an unsigned allow never exists.
    """
    if policy is None:
        try:
            policy = load_policy()
        except ForemanPolicyError:
            policy = ForemanPolicy(version="invalid")
            return _refuse_unchecked(proposal, policy, RefusalReason.POLICY_INVALID)
    if policy.version == "invalid":
        return _refuse_unchecked(proposal, policy, RefusalReason.POLICY_INVALID)
    coerced, refusal = _coerce_proposal(proposal)
    if refusal is not None or coerced is None:
        reason = refusal or RefusalReason.MALFORMED_PROPOSAL.value
        return _sign_decision(None, proposal, policy, False, (reason,), signer)
    allowed, reasons = _evaluate(coerced, policy)
    return _sign_decision(coerced, proposal, policy, allowed, reasons, signer)


def _refuse_unchecked(
    proposal: Any, policy: ForemanPolicy, reason: RefusalReason
) -> Decision:
    # No signer is consulted on a policy-invalid path: refuse outright.
    return Decision(
        allowed=False,
        binding=False,
        mode=policy.mode,
        reasons=(reason.value,),
        policy_version=policy.version,
        signal=None,
    )


def _sign_decision(
    coerced: Optional[Proposal],
    raw_proposal: Any,
    policy: ForemanPolicy,
    allowed: bool,
    reasons: tuple[str, ...],
    signer: Optional[Signer],
) -> Decision:
    payload = _decision_payload(coerced, policy, allowed, reasons)
    attribution = (
        coerced.attribution
        if coerced is not None
        else Attribution(scope="system", subsystem=SIGNAL_SOURCE)
    )
    seq = coerced.seq if coerced is not None else 0
    event = SignalEvent(
        source=SIGNAL_SOURCE,
        type=SIGNAL_TYPE,
        attribution=attribution,
        seq=seq,
        payload=payload,
    )
    signal: dict[str, Any] = {
        "source": SIGNAL_SOURCE,
        "type": SIGNAL_TYPE,
        "attribution": attribution.as_dict(),
        "seq": seq,
        "payload": payload,
        "payload_hash": payload_hash(payload),
        "dedupe_key": event.dedupe_key,
    }
    sign = signer.sign if isinstance(signer, Ed25519Signer) else signer
    if sign is None:
        return Decision(
            allowed=False,
            binding=policy.binding,
            mode=policy.mode,
            reasons=(RefusalReason.SIGNING_FAILED.value,),
            policy_version=policy.version,
            signal=None,
        )
    try:
        signature = dict(sign(canonical_bytes(signal)))
    except Exception:
        return Decision(
            allowed=False,
            binding=policy.binding,
            mode=policy.mode,
            reasons=(RefusalReason.SIGNING_FAILED.value,),
            policy_version=policy.version,
            signal=None,
        )
    if not signature.get("value") or not signature.get("algorithm"):
        return Decision(
            allowed=False,
            binding=policy.binding,
            mode=policy.mode,
            reasons=(RefusalReason.SIGNING_FAILED.value,),
            policy_version=policy.version,
            signal=None,
        )
    signal["signature"] = signature
    return Decision(
        allowed=allowed,
        binding=policy.binding,
        mode=policy.mode,
        reasons=reasons,
        policy_version=policy.version,
        signal=signal,
    )


def verify_decision_signal(
    signal: Mapping[str, Any], expected_public_key: bytes
) -> bool:
    """Verify a signed decision signal. Fail-closed, non-raising.

    Re-derives the payload hash and dedupe key from the signal body and
    checks the Ed25519 signature against the expected public key, so
    tampering with any signed field fails verification.
    """
    try:
        signature = signal["signature"]
        if signature.get("algorithm") != "ed25519":
            return False
        embedded = base64.b64decode(str(signature.get("public_key", "")))
        if embedded != expected_public_key:
            return False
        body = {
            key: signal[key]
            for key in (
                "source",
                "type",
                "attribution",
                "seq",
                "payload",
                "payload_hash",
                "dedupe_key",
            )
        }
        if body["source"] != SIGNAL_SOURCE or body["type"] != SIGNAL_TYPE:
            return False
        if payload_hash(body["payload"]) != body["payload_hash"]:
            return False
        attribution = Attribution(**body["attribution"])
        event = SignalEvent(
            source=SIGNAL_SOURCE,
            type=SIGNAL_TYPE,
            attribution=attribution,
            seq=int(body["seq"]),
            payload=body["payload"],
        )
        if event.dedupe_key != body["dedupe_key"]:
            return False
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PublicKey,
        )

        public_key = Ed25519PublicKey.from_public_bytes(expected_public_key)
        try:
            public_key.verify(
                base64.b64decode(str(signature["value"])), canonical_bytes(body)
            )
        except InvalidSignature:
            return False
        return True
    except Exception:
        return False


def decision_signal_event(decision: Decision) -> Optional[SignalEvent]:
    """SignalEvent for an adapter to persist (dashboard visibility).

    The core never writes it; storing and rendering are adapter work.
    """
    if not decision.signal:
        return None
    signal = decision.signal
    return SignalEvent(
        source=SIGNAL_SOURCE,
        type=SIGNAL_TYPE,
        attribution=Attribution(**signal["attribution"]),
        seq=int(signal["seq"]),
        payload=dict(signal["payload"]),
    )


def advisory_policy(policy: Optional[ForemanPolicy] = None) -> ForemanPolicy:
    """The same policy in advisory mode, for adapter-one report-only use."""
    base = policy if policy is not None else load_policy()
    if base.version in ("missing", "invalid"):
        base = replace(base, version="foreman-v1-advisory")
    return replace(base, advisory=True)


__all__ = [
    "ALLOW_REASON",
    "ActionClass",
    "Decision",
    "Ed25519Signer",
    "ForemanPolicy",
    "ForemanPolicyError",
    "Proposal",
    "RefusalReason",
    "advisory_policy",
    "decide",
    "decision_signal_event",
    "load_policy",
    "verify_decision_signal",
]
