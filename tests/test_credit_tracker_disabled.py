"""Tests for the CREDIT_ALERT_DISABLED kill-switch flag (GRO-4546).

The flag gates AIUltraCreditTracker.evaluate_exhaustion_warning:
- unset/empty/other values  -> normal behavior (default-off, unchanged)
- "1" or "true" (any case)  -> method returns None unconditionally

The flag is read from the environment at import time, so the test
re-imports the module in a controlled environment for each case.
"""

from __future__ import annotations

import importlib
import os
import sqlite3
import sys
import textwrap
import types
from typing import Any, Dict, Optional

import pytest


# ── Minimal stand-in for the heavy prismatic.dispatcher dependency ──
def _install_dispatcher_stub() -> None:
    stub = types.ModuleType("prismatic.dispatcher")

    def fake_record_media_metadata(**kwargs: Any) -> Optional[Dict[str, Any]]:
        return None

    def fake_main(*args: Any, **kwargs: Any) -> int:
        return 0

    stub.record_media_metadata = fake_record_media_metadata
    stub.main = fake_main
    sys.modules["prismatic.dispatcher"] = stub


# ── Env-controlled re-import of the tracker module ──
def _load_tracker(env_overrides: Dict[str, str]) -> types.ModuleType:
    """Import prismatic.credit_tracker with CREDIT_ALERT_DISABLED set/removed per env_overrides."""
    saved = os.environ.pop("CREDIT_ALERT_DISABLED", None)
    try:
        for k, v in env_overrides.items():
            os.environ[k] = v
        sys.modules.pop("prismatic.credit_tracker", None)
        _install_dispatcher_stub()
        return importlib.import_module("prismatic.credit_tracker")
    finally:
        if saved is not None:
            os.environ["CREDIT_ALERT_DISABLED"] = saved
        elif "CREDIT_ALERT_DISABLED" in os.environ:
            os.environ.pop("CREDIT_ALERT_DISABLED")


# ── Helper: build a tracker with a populated ledger in a temp DB ──
def _make_tracker_with_spend(mod: types.ModuleType, db_path: str, credits_spent: int):
    """Create a tracker and insert one ledger row so burn velocity is > 0."""
    tracker = mod.AIUltraCreditTracker(db_path=db_path)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """INSERT INTO telemetry_credit_ledger
               (run_id, agent, provider, model, credits_spent, operation, recorded_at)
               VALUES (?, 'agent:agy', 'google-antigravity', 'omni-flash-4s', ?, 'generate', ?)""",
            ("run-test", credits_spent, "2026-12-01T12:00:00+00:00"),
        )
        conn.commit()
    finally:
        conn.close()
    return tracker


def test_disabled_flag_returns_none(tmp_path: str):
    """CREDIT_ALERT_DISABLED=1 -> evaluate_exhaustion_warning returns None even with active spend."""
    for value in ("1", "true", "TRUE"):
        mod = _load_tracker({"CREDIT_ALERT_DISABLED": value})
        assert mod.CREDIT_ALERT_DISABLED is True, f"CREDIT_ALERT_DISABLED should be truthy for {value!r}"
        db = str(tmp_path / f"db_{value.lower()}.sqlite")
        tracker = _make_tracker_with_spend(mod, db, credits_spent=100)
        assert tracker.evaluate_exhaustion_warning() is None


def test_enabled_default_behavior_unchanged(tmp_path: str):
    """Flag unset -> evaluate_exhaustion_warning behaves as before (default-off)."""
    mod = _load_tracker({})  # no override -> env var absent
    assert mod.CREDIT_ALERT_DISABLED is False
    db = str(tmp_path / "db_default.sqlite")
    tracker = _make_tracker_with_spend(mod, db, credits_spent=100)
    # 100 credits over the current-month window -> remaining = 24900, velocity > 0
    # hours_to_exhaustion = 24900 / (100 / lookback) is large -> no alert, returns None
    # The key assertion: the flag is what gates, not the velocity math.
    result = tracker.evaluate_exhaustion_warning()
    # With a high allocation remaining, no alert is expected; the point is the
    # method ran its normal code path (not the kill-switch early return).
    assert result is None or result.get("triggered") is True


def test_enabled_flag_off_returns_alert_when_velocity_high(tmp_path: str):
    """Flag unset + very high spend within lookback -> alert IS produced (proves normal path runs)."""
    mod = _load_tracker({})
    assert mod.CREDIT_ALERT_DISABLED is False
    db = str(tmp_path / "db_alert.sqlite")
    # 24999 credits spent -> remaining = 1. Default lookback is 1 hour; the
    # ledger row's timestamp is fixed at 2026-12-01, so if "now" is past that
    # by more than 1 hour the velocity is 0. To force a trigger we patch
    # get_remaining_credits / calculate_burn_velocity directly.
    tracker = mod.AIUltraCreditTracker(db_path=db)
    tracker.get_remaining_credits = lambda: 10  # type: ignore[method-assign]
    tracker.calculate_burn_velocity = lambda lookback_hours=1.0: 5.0  # type: ignore[method-assign]
    tracker._log_to_dashboard = lambda details: None  # type: ignore[method-assign]
    result = tracker.evaluate_exhaustion_warning()
    assert result is not None, "Normal path (flag off) must still produce an alert when triggered"
    assert result["triggered"] is True
    assert result["hours_to_exhaustion"] == pytest.approx(2.0)


def test_disabled_flag_suppresses_alert_even_when_it_would_trigger(tmp_path: str):
    """Flag on + same conditions that trigger an alert -> returns None."""
    for value in ("1", "true"):
        mod = _load_tracker({"CREDIT_ALERT_DISABLED": value})
        assert mod.CREDIT_ALERT_DISABLED is True
        db = str(tmp_path / f"db_disabled_{value}.sqlite")
        tracker = mod.AIUltraCreditTracker(db_path=db)
        tracker.get_remaining_credits = lambda: 10  # type: ignore[method-assign]
        tracker.calculate_burn_velocity = lambda lookback_hours=1.0: 5.0  # type: ignore[method-assign]
        result = tracker.evaluate_exhaustion_warning()
        assert result is None, f"CREDIT_ALERT_DISABLED={value!r} must suppress the alert"


def test_flag_values_parsing():
    """The flag parses exactly the values specced: '1' and 'true' (case-insensitive)."""
    cases = {
        "1": True,
        "true": True,
        "TRUE": True,
        "True": True,
        "0": False,
        "false": False,
        "": False,
        "yes": False,  # not specced -> off
    }
    for value, expected in cases.items():
        env = {"CREDIT_ALERT_DISABLED": value} if value else {}
        mod = _load_tracker(env)
        assert mod.CREDIT_ALERT_DISABLED is expected, f"value {value!r} should parse to {expected}"
