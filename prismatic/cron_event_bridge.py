"""Cron Event Bridge — Wire native crons to event bus for event-driven execution.

This module provides the bounded closure for GRO-4319 gap: native crons registry
not wired to event bus. It publishes cron schedule events to the event bus when
a cron is due, enabling event-driven execution without polling.

Architecture:
1. Read native_crons.json from registry store
2. Calculate next_schedule_bucket for each active cron
3. Publish cron_due event to event_bus when schedule_bucket matches current time
4. dispatch_consumer_v3 handles the event and triggers cron_runner

No polling added. Events are published on-demand when crons become due.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from prismatic.gateway.event_bus import SwarmEvent, get_event_bus
from prismatic.native_crons import NativeCronStore

logger = logging.getLogger(__name__)

NATIVE_CRONS_STORE_PATH = Path(
    "/home/ubuntu/work/prismatic-pe-native-crons/prismatic_state/native_crons.json"
)


def get_active_crons() -> list[dict[str, Any]]:
    """Load and return all active crons from native registry."""
    store = NativeCronStore()
    crons = store.load()
    return [
        cron.to_dict() for cron in crons
        if cron.state == "active" and cron.enabled
    ]


def calculate_next_bucket(schedule: str, tz: str = "UTC") -> str | None:
    """Calculate next schedule bucket for a cron expression.

    Uses croniter to compute the next occurrence.
    Returns ISO-8601 UTC timestamp or None if schedule is invalid.
    """
    try:
        from croniter import croniter

        # Parse cron expression
        cron_expr = croniter(schedule, datetime.now(timezone.utc))
        next_dt = cron_expr.get_next(datetime)

        # Convert to UTC ISO format
        next_utc = next_dt.astimezone(timezone.utc)
        return next_utc.isoformat().replace("+00:00", "Z")
    except Exception as exc:
        logger.error(f"Failed to calculate next bucket for {schedule}: {exc}")
        return None


def is_cron_due(schedule: str, last_run_at: str | None = None) -> bool:
    """Check if cron is due based on schedule and last execution.

    A cron is due if the next occurrence after last_run_at (or now for never-run crons)
    is <= current time. This ensures we can actually fire cron_due events instead of
    always computing future buckets.
    """
    try:
        from croniter import croniter

        now = datetime.now(timezone.utc)

        # If never run, check if first occurrence is due
        if not last_run_at:
            # Get the most recent occurrence before now
            cron_expr = croniter(schedule, now)
            prev_dt = cron_expr.get_prev(datetime)
            # Due if that occurrence is within the last 24h (not older)
            return prev_dt >= (now - timedelta(days=1)) and prev_dt <= now

        # Parse last_run_at and find next occurrence after it
        last_dt = datetime.fromisoformat(last_run_at.replace("Z", "+00:00"))
        cron_expr = croniter(schedule, last_dt)
        next_dt = cron_expr.get_next(datetime)
        return next_dt <= now
    except Exception as exc:
        logger.error(f"Failed to check if cron is due for schedule {schedule}: {exc}")
        return False


async def publish_cron_due_event(cron_id: str, schedule_bucket: str) -> None:
    """Publish a cron_due event to the event bus.
    
    This is the bounded closure: event-driven trigger instead of polling.
    """
    event_bus = get_event_bus()
    
    event = SwarmEvent(
        event_type="cron_due",
        source="cron_event_bridge",
        payload={
            "cron_id": cron_id,
            "schedule_bucket": schedule_bucket,
            "trigger_kind": "scheduled",
            "transport_kind": "internal",
        },
    )
    
    await event_bus.publish("cron_due", "cron_event_bridge", {
        "cron_id": cron_id,
        "schedule_bucket": schedule_bucket,
        "trigger_kind": "scheduled",
        "transport_kind": "internal",
    })
    
    logger.info(f"Published cron_due event for {cron_id} (bucket: {schedule_bucket})")


def check_and_publish_due_crons() -> list[str]:
    """Check all active crons and publish events for those that are due.

    This function should be called by a systemd timer or manual trigger,
    NOT by a polling loop. The event bus handles the actual execution.

    Returns:
        List of cron_ids that were published as due.
    """
    published = []
    active_crons = get_active_crons()

    for cron in active_crons:
        cron_id = cron["id"]
        schedule = cron.get("schedule")
        last_run_at = cron.get("last_run_at")

        if not schedule or schedule == "manual":
            continue

        # Check if cron is due (not calculating future bucket)
        if is_cron_due(schedule, last_run_at):
            import asyncio
            asyncio.run(publish_cron_due_event(cron_id, datetime.now(timezone.utc).isoformat()))
            published.append(cron_id)

    return published


if __name__ == "__main__":
    # CLI entry point for manual or systemd trigger
    published = check_and_publish_due_crons()
    if published:
        print(f"Published {len(published)} cron_due events: {', '.join(published)}")
    else:
        print("No crons due at this time")