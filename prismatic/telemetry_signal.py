"""Telemetry-side signal construction from the worker environment.

The env triple lands on the emitted signal verbatim — the actual
profile, never remapped. Missing env yields an explicit
``unattributed`` flag, never a fabricated ``SYSTEM`` identity.
"""

from __future__ import annotations

from typing import Any, Mapping

from prismatic.attribution import Attribution
from prismatic.signals import SignalEvent


def build_signal(
    source: str,
    type: str,
    *,
    seq: int = 0,
    payload: dict[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    attribution = Attribution.from_env(env)
    attributed = attribution.is_attributed
    return {
        "source": source,
        "type": type,
        "seq": seq,
        "payload": payload or {},
        "attribution": attribution.as_dict() if attributed else None,
        "unattributed": not attributed,
    }


def signal_event_from_env(
    source: str,
    type: str,
    *,
    seq: int = 0,
    payload: dict[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> SignalEvent:
    """SignalEvent carrying the env triple; strict validation at emit
    time rejects it loudly if the environment did not provide one."""
    return SignalEvent(
        source=source,
        type=type,
        attribution=Attribution.from_env(env),
        seq=seq,
        payload=payload or {},
    )
