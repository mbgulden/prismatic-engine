"""prismatic/gateway/webhook_auth.py — HMAC webhook authentication (fail-closed).

Two schemes live here:

1. **Vendor schemes** (GitHub ``X-Hub-Signature-256``, Linear ``linear-signature``):
   the vendor signs the raw request body with a shared secret. Use
   :func:`verify_vendor_hmac` — it fails closed (missing secret, missing
   signature, or bad signature all reject).

2. **Prismatic generic scheme** for first-party ``/webhooks/*`` integrations
   (Zapier, PWP Stripe listener, future senders):

   - Header: ``X-Prismatic-Signature: t=<unix_timestamp>,v1=<hex>``
   - Signed bytes: ``b"<timestamp>.<raw_body>"`` (HMAC-SHA256)
   - Secrets: ``PRISMATIC_WEBHOOK_SECRET`` (+ ``_SECONDARY`` for rotation)
   - Freshness: ``PRISMATIC_WEBHOOK_MAX_AGE_SECONDS`` (default 300)

   Every rejection path returns a short machine-readable reason code so the
   caller can log it to the audit ledger without leaking secret material.

Rejection recording (:func:`record_ledger_auth_failure`) is one ledger
row per delivery by default, or -- with
``PRISMATIC_AGGREGATE_WEBHOOK_AUTH_FAILURES=1`` -- one aggregated
signal row per (source, reason, window) with a count (K04).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import threading
import time
import uuid
from typing import Any

logger = logging.getLogger(__name__)

SIGNATURE_HEADER = "X-Prismatic-Signature"
DEFAULT_MAX_AGE_SECONDS = 300
DEFAULT_AGGREGATION_WINDOW_SECONDS = 3600


# ── Configuration ────────────────────────────────────────────────────


def get_webhook_secrets() -> list[str]:
    """Read PRIMARY + SECONDARY Prismatic webhook signing secrets.

    Supports 2-slot rotation: PRIMARY is current, SECONDARY is the previous
    or next secret during rotation. Both are accepted for verification.
    Secrets come from the environment only — never committed, never logged.
    """
    seen: set[str] = set()
    out: list[str] = []
    for key in (
        "PRISMATIC_WEBHOOK_SECRET",
        "PRISMATIC_WEBHOOK_SECRET_SECONDARY",
    ):
        value = os.environ.get(key, "")
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return out


def get_max_age_seconds() -> int:
    """Freshness window for signed deliveries (seconds)."""
    raw = os.environ.get("PRISMATIC_WEBHOOK_MAX_AGE_SECONDS", "")
    try:
        window = int(raw)
    except (TypeError, ValueError):
        window = DEFAULT_MAX_AGE_SECONDS
    if window < 1:
        logger.warning(
            "PRISMATIC_WEBHOOK_MAX_AGE_SECONDS=%r invalid; using default %d",
            raw,
            DEFAULT_MAX_AGE_SECONDS,
        )
        return DEFAULT_MAX_AGE_SECONDS
    return window


# ── Prismatic generic scheme ─────────────────────────────────────────


def sign_delivery(secret: str, body: bytes, timestamp: int | None = None) -> str:
    """Build an ``X-Prismatic-Signature`` header value for a delivery.

    Operator/test helper — this is how a sender signs a webhook delivery.
    """
    ts = timestamp if timestamp is not None else int(time.time())
    mac = hmac.new(
        secret.encode("utf-8"), f"{ts}.".encode("utf-8") + body, hashlib.sha256
    ).hexdigest()
    return f"t={ts},v1={mac}"


def _parse_signature_header(value: str) -> tuple[int, str] | None:
    """Parse ``t=<ts>,v1=<hex>``. Returns ``(timestamp, hex)`` or None."""
    try:
        parts = dict(item.split("=", 1) for item in value.split(",") if "=" in item)
        ts = int(parts["t"].strip())
        presented = parts["v1"].strip().lower()
    except (KeyError, ValueError, AttributeError):
        return None
    if len(presented) != 64 or any(c not in "0123456789abcdef" for c in presented):
        return None
    return ts, presented


def verify_delivery(
    body: bytes,
    signature_header: str | None,
    *,
    now: float | None = None,
) -> tuple[bool, str]:
    """Verify a Prismatic-scheme webhook delivery. Fail-closed.

    Returns ``(True, "ok")`` or ``(False, reason)`` where reason is one of:
    ``no-secret-configured``, ``missing-signature``, ``malformed-signature``,
    ``stale-timestamp``, ``bad-signature``.
    """
    secrets = get_webhook_secrets()
    if not secrets:
        return False, "no-secret-configured"
    if not signature_header:
        return False, "missing-signature"
    parsed = _parse_signature_header(signature_header)
    if parsed is None:
        return False, "malformed-signature"
    ts, presented = parsed
    current = now if now is not None else time.time()
    if abs(current - ts) > get_max_age_seconds():
        return False, "stale-timestamp"
    signed = f"{ts}.".encode("utf-8") + body
    for secret in secrets:
        expected = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected, presented):
            return True, "ok"
    return False, "bad-signature"


# ── Vendor schemes (GitHub / Linear) ─────────────────────────────────


def verify_vendor_hmac(
    body: bytes, presented_hex: str | None, secrets: list[str]
) -> tuple[bool, str]:
    """Verify a vendor HMAC (raw-body) signature. Fail-closed.

    ``presented_hex`` is the hex digest from the vendor header
    (``sha256=`` prefix already stripped). Returns ``(ok, reason)`` with
    reason in ``no-secret-configured`` / ``missing-signature`` /
    ``bad-signature`` / ``ok``. Comparison is constant-time across every
    configured secret so timing does not reveal which slot matched.
    """
    if not secrets:
        return False, "no-secret-configured"
    if not presented_hex:
        return False, "missing-signature"
    presented = presented_hex.strip().lower()
    match = False
    for secret in secrets:
        expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        # compare_digest across every secret: no early exit, no slot oracle.
        if hmac.compare_digest(expected, presented):
            match = True
    return (True, "ok") if match else (False, "bad-signature")


# ── Audit logging (best-effort, never raises) ────────────────────────
#
# Default (flag off): one hypervisor audit-ledger row per rejected
# delivery -- the legacy behavior that produced ~988
# WEBHOOK_AUTH_FAILED rows/day from a steady stream of deliveries that
# never authenticate (each row carried a fresh uuid task_id, so the
# rows were structurally undedupable).
#
# With PRISMATIC_AGGREGATE_WEBHOOK_AUTH_FAILURES=1 (K04, plan item 1):
# failures aggregate into ONE signal-store row per
# (source, reason, window) with a live ``count`` field, routed through
# the K03 dedupe store with explicit system attribution
# (scope="system", subsystem="gateway.webhook_auth"). The remote
# address is deliberately NOT part of the aggregate identity --
# rotating remotes must not be able to recreate one row per delivery;
# first/last remote are kept in the row metadata instead. The first
# failure in a window also writes one ledger marker row so the
# hash-chained audit ledger still traces every window; subsequent
# failures in the window only increment the count. Nothing is
# silently dropped: if the signal store is unavailable, the failure
# falls back to the legacy per-event ledger row. Fail-closed
# verification above is untouched either way.


def aggregation_enabled() -> bool:
    """Whether auth-failure aggregation is on (default off, advisory)."""
    return os.environ.get("PRISMATIC_AGGREGATE_WEBHOOK_AUTH_FAILURES") == "1"


def get_aggregation_window_seconds() -> int:
    """Aggregation window length in seconds (default one hour)."""
    raw = os.environ.get("PRISMATIC_WEBHOOK_AUTH_AGGREGATION_WINDOW_SECONDS", "")
    try:
        window = int(raw)
    except (TypeError, ValueError):
        window = DEFAULT_AGGREGATION_WINDOW_SECONDS
    if window < 1:
        logger.warning(
            "PRISMATIC_WEBHOOK_AUTH_AGGREGATION_WINDOW_SECONDS=%r invalid;"
            " using default %d",
            raw,
            DEFAULT_AGGREGATION_WINDOW_SECONDS,
        )
        return DEFAULT_AGGREGATION_WINDOW_SECONDS
    return window


def _record_ledger_row(
    source: str,
    reason: str,
    remote: str | None,
    *,
    window_start: int | None = None,
    window_seconds: int | None = None,
) -> bool:
    """Write one WEBHOOK_AUTH_FAILED ledger row; return success.

    Without a window this is the legacy per-event row (fresh uuid
    task_id). With a window it is the once-per-window aggregate
    marker, keyed deterministically by source + window start.
    """
    payload: dict[str, Any] = {"source": source, "reason": reason}
    if remote:
        payload["remote"] = remote
    if window_start is not None:
        payload["aggregated"] = True
        payload["window_start"] = window_start
        payload["window_seconds"] = window_seconds
        task_id = f"webhook-auth-{source}-{window_start}"
    else:
        task_id = f"webhook-auth-{source}-{uuid.uuid4().hex[:12]}"
    try:
        from prismatic.hypervisor.ledger import get_hypervisor_ledger

        get_hypervisor_ledger().record_event(
            task_id=task_id,
            producer="gateway",
            action="WEBHOOK_AUTH_FAILED",
            payload=payload,
        )
        return True
    except Exception as exc:  # noqa: BLE001 — logging is best-effort
        logger.warning("webhook auth-failure ledger write failed: %s", exc)
        return False


# One cached store connection per resolved path: reopening (and
# re-running schema checks) per rejected delivery would put SQLite
# setup on the request path for a stream that arrives ~3x/minute.
_aggregate_store: Any = None
_aggregate_store_path: str | None = None
_aggregate_store_lock = threading.Lock()


def _get_aggregate_store() -> Any:
    global _aggregate_store, _aggregate_store_path
    path = os.environ.get("PRISMATIC_SIGNAL_STORE", "prismatic_state/signals.db")
    with _aggregate_store_lock:
        if _aggregate_store is None or _aggregate_store_path != path:
            if _aggregate_store is not None:
                try:
                    _aggregate_store.close()
                except Exception:  # noqa: BLE001 — replacing a stale handle
                    pass
            from prismatic.signals import SignalStore

            _aggregate_store = SignalStore(path)
            _aggregate_store_path = path
        return _aggregate_store


def _drop_aggregate_store() -> None:
    global _aggregate_store, _aggregate_store_path
    with _aggregate_store_lock:
        if _aggregate_store is not None:
            try:
                _aggregate_store.close()
            except Exception:  # noqa: BLE001 — already failing over
                pass
        _aggregate_store = None
        _aggregate_store_path = None


def record_ledger_auth_failure(
    source: str,
    reason: str,
    *,
    remote: str | None = None,
    now: float | None = None,
    synthetic: bool = False,
) -> dict[str, Any]:
    """Record a rejected webhook delivery. Best-effort, never raises.

    Default: one audit-ledger row per delivery (legacy). With
    aggregation enabled: one aggregated signal row per
    (source, reason, window) carrying a ``count``, plus one ledger
    marker row for the first failure in each window; a signal-store
    failure falls back to the legacy ledger row so a rejection is
    never silently dropped. ``synthetic`` events (drills/replays)
    never write ledger rows and carry ``synthetic=1`` in the store.

    Returns a summary dict: ``mode`` is ``"ledger"``,
    ``"aggregated"``, ``"ledger-fallback"``, or
    ``"synthetic-skipped"``; ``count`` is the aggregate count after
    this event (None outside aggregated mode); ``window_start`` and
    ``aggregated_created`` describe the aggregate row when relevant.
    Callers pair this with the redacted event-bus notification.
    """
    if not aggregation_enabled():
        if synthetic:
            return {
                "mode": "synthetic-skipped",
                "count": None,
                "window_start": None,
                "aggregated_created": None,
            }
        _record_ledger_row(source, reason, remote)
        return {
            "mode": "ledger",
            "count": None,
            "window_start": None,
            "aggregated_created": None,
        }

    window_seconds = get_aggregation_window_seconds()
    seen_at = now if now is not None else time.time()
    window_start = int(seen_at // window_seconds) * window_seconds
    metadata: dict[str, Any] = {}
    if remote:
        metadata["first_remote"] = remote
        metadata["last_remote"] = remote
    try:
        from prismatic.attribution import Attribution
        from prismatic.signals import SignalEvent

        store = _get_aggregate_store()
        _, count, created = store.emit_aggregated(
            SignalEvent(
                source="gateway",
                type="WEBHOOK_AUTH_FAILED",
                attribution=Attribution(
                    scope="system", subsystem="gateway.webhook_auth"
                ),
                payload={
                    "source": source,
                    "reason": reason,
                    "window_start": window_start,
                    "window_seconds": window_seconds,
                },
                synthetic=synthetic,
            ),
            now=seen_at,
            metadata=metadata,
        )
    except Exception as exc:  # noqa: BLE001 — never drop a rejection
        logger.warning(
            "webhook auth-failure aggregation failed (%s);"
            " falling back to per-event ledger row",
            exc,
        )
        _drop_aggregate_store()
        if synthetic:
            return {
                "mode": "synthetic-skipped",
                "count": None,
                "window_start": window_start,
                "aggregated_created": None,
            }
        _record_ledger_row(source, reason, remote)
        return {
            "mode": "ledger-fallback",
            "count": None,
            "window_start": window_start,
            "aggregated_created": None,
        }

    if created and not synthetic:
        # Once-per-window hash-chained marker. If this write fails the
        # count is already recorded in the signal store, so the
        # rejection is still not dropped; the helper logs the failure.
        _record_ledger_row(
            source,
            reason,
            remote,
            window_start=window_start,
            window_seconds=window_seconds,
        )
    return {
        "mode": "aggregated",
        "count": count,
        "window_start": window_start,
        "aggregated_created": created,
    }
