"""
prismatic/telemetry.py — Non-blocking Telemetry Collector

Zero-dependency observability layer. All writes go through a queue.Queue
and are processed by a single daemon thread. Telemetry NEVER blocks the
dispatch loop.

Database: SQLite tables in the existing event_router.db.
"""

from __future__ import annotations

import json
import os
import queue
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any

# ── Default paths ──────────────────────────────────────────
DEFAULT_DB_PATH = os.path.join(
    os.environ.get("PRISMATIC_STATE_DIR", "./prismatic_state"),
    "event_router.db",
)

# ── Circuit breaker thresholds (env-overridable) ──────────
BREAKER_MICRO_MAX = int(os.environ.get("PRISMATIC_BREAKER_MICRO_MAX", "5"))
BREAKER_MACRO_MAX = int(os.environ.get("PRISMATIC_BREAKER_MACRO_MAX", "3"))

# ── Alerting thresholds (env-overridable) ─────────────────
ALERT_CREDIT_BURN_RATE = int(os.environ.get("PRISMATIC_ALERT_CREDIT_BURN", "1000"))
"""Credits/hour. Alert when credit burn rate exceeds this."""

ALERT_LOOP_COUNT = int(os.environ.get("PRISMATIC_ALERT_LOOP_COUNT", "5"))
"""Max loop events in 1 hour before alerting."""

ALERT_FAILURE_RATE = float(os.environ.get("PRISMATIC_ALERT_FAILURE_RATE", "0.20"))
"""Fraction (0.0-1.0). Alert when agent run failure rate exceeds this."""

ALERT_WINDOW_HOURS = int(os.environ.get("PRISMATIC_ALERT_WINDOW_HOURS", "1"))
"""Lookback window in hours for alert evaluation."""

# ── Retention periods (env-overridable, in days) ──────────
RETENTION_AGENT_RUNS = int(os.environ.get("PRISMATIC_RETENTION_AGENT_RUNS", "30"))
RETENTION_TOOL_CALLS = int(os.environ.get("PRISMATIC_RETENTION_TOOL_CALLS", "7"))
RETENTION_LOOP_EVENTS = int(os.environ.get("PRISMATIC_RETENTION_LOOP_EVENTS", "90"))
RETENTION_RESOURCE_SNAPSHOTS = int(
    os.environ.get("PRISMATIC_RETENTION_RESOURCE_SNAPSHOTS", "1")
)
RETENTION_CREDIT_LEDGER = int(os.environ.get("PRISMATIC_RETENTION_CREDIT_LEDGER", "90"))
RETENTION_MEDIA_ARTIFACTS = int(
    os.environ.get("PRISMATIC_RETENTION_MEDIA_ARTIFACTS", "30")
)
RETENTION_LABEL_SNAPSHOTS = int(
    os.environ.get("PRISMATIC_RETENTION_LABEL_SNAPSHOTS", "14")
)
RETENTION_DEDUP_LOG = int(os.environ.get("PRISMATIC_RETENTION_DEDUP_LOG", "14"))
RETENTION_DURABLE_EVENTS = int(
    os.environ.get("PRISMATIC_RETENTION_DURABLE_EVENTS", "30")
)
RETENTION_FILE_ACCESS = int(os.environ.get("PRISMATIC_RETENTION_FILE_ACCESS", "90"))


class TelemetryCollector:
    """Non-blocking telemetry collector.

    All record_* methods push events onto a queue. A single daemon
    thread drains the queue and writes to SQLite. If the queue is
    full (10,000 items), writes are silently dropped.
    """

    def __init__(self, db_path: str | None = None):
        self._db_path = db_path or DEFAULT_DB_PATH
        self._queue: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue(
            maxsize=10000
        )
        self._running = True
        self._writer = threading.Thread(target=self._drain, daemon=True)
        self._writer.start()
        self._ensure_tables()

    # ── Public API ──────────────────────────────────────────

    def record_loop(
        self,
        run_id: str,
        issue_id: str,
        agent: str,
        loop_type: str,
        trigger: str | None = None,
        resolved: bool = False,
        depth: int = 0,
        parent_id: str | None = None,
    ) -> None:
        """Record a loop event (micro-review, macro-handoff, circuit-breaker)."""
        event = {
            "run_id": run_id,
            "issue_id": issue_id,
            "agent": agent,
            "loop_type": loop_type,
            "trigger": trigger,
            "resolved": 1 if resolved else 0,
            "depth": depth,
            "parent_id": parent_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self._push("loop", event)

    def record_tokens(
        self,
        run_id: str,
        agent: str,
        provider: str,
        model: str | None = None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        ttft_ms: float = 0.0,
        tps: float = 0.0,
        context_pct: float = 0.0,
        vram_mb: int = 0,
    ) -> None:
        """Record token metrics for an agent run."""
        event = {
            "run_id": run_id,
            "agent": agent,
            "provider": provider,
            "model": model,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "ttft_ms": ttft_ms,
            "tps": tps,
            "context_pct": context_pct,
            "vram_mb": vram_mb,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        self._push("tokens", event)

    def record_wakeup_empty(
        self,
        agent: str,
        cycle_id: str,
        duration_sec: float = 0.0,
        reason: str = "queue_empty",
    ) -> None:
        """Record a wakeup cycle that produced no work (the dispatcher
        fired its event loop but found nothing to dispatch).

        Backed by the ``telemetry_wakeup_empty`` table — one row per
        empty wakeup. Queryable via :meth:`get_dashboard_data` under the
        ``wakeup_empty`` block so the factory digest aggregator can
        surface it. See GRO-3121.
        """
        event = {
            "agent": agent,
            "cycle_id": cycle_id,
            "duration_sec": float(duration_sec),
            "reason": reason,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self._push("wakeup_empty", event)

    def record_validation(
        self,
        run_id: str,
        agent: str,
        event_type: str,
        total: int = 0,
        passed: int = 0,
        failed: int = 0,
        sandbox_id: str | None = None,
        rollback: bool = False,
        watch_sec: float = 0.0,
    ) -> None:
        """Record a validation event (test run, compile, lint, rollback)."""
        event = {
            "run_id": run_id,
            "agent": agent,
            "event_type": event_type,
            "total_tests": total,
            "passed": passed,
            "failed": failed,
            "sandbox_id": sandbox_id,
            "rollback": 1 if rollback else 0,
            "watch_sec": watch_sec,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self._push("validation", event)

    def check_circuit(
        self, issue_id: str, agent: str, micro_count: int, macro_count: int = 0
    ) -> bool:
        """Check and update circuit breaker. Returns True if tripped.

        Call this from recover_stalled_agy() or any stall detection loop.
        When the breaker trips, the caller should pause dispatch and alert.
        """
        conn = sqlite3.connect(self._db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                "SELECT micro_count, macro_count, tripped "
                "FROM telemetry_circuit_breakers WHERE issue_id = ?",
                (issue_id,),
            )
            row = cursor.fetchone()

            prev_micro = row[0] if row else 0
            prev_macro = row[1] if row else 0
            already_tripped = bool(row[2]) if row else False

            total_micro = prev_micro + micro_count
            total_macro = prev_macro + macro_count

            now = datetime.now(timezone.utc).isoformat()
            tripped = not already_tripped and (
                total_micro >= BREAKER_MICRO_MAX or total_macro >= BREAKER_MACRO_MAX
            )

            conn.execute(
                """INSERT OR REPLACE INTO telemetry_circuit_breakers
                   (issue_id, agent, micro_count, macro_count, last_seen, tripped, tripped_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    issue_id,
                    agent,
                    total_micro,
                    total_macro,
                    now,
                    1 if (already_tripped or tripped) else 0,
                    now if tripped else (row[5] if row and row[5] else None),
                ),
            )
            conn.commit()

            if tripped:
                self._push(
                    "loop",
                    {
                        "run_id": f"breaker-{issue_id}",
                        "issue_id": issue_id,
                        "agent": agent,
                        "loop_type": "circuit_breaker",
                        "trigger": f"micro={total_micro} macro={total_macro}",
                        "resolved": 0,
                        "depth": 0,
                        "parent_id": None,
                        "created_at": now,
                    },
                )

            return tripped
        finally:
            conn.close()

    def reset_breaker(self, issue_id: str) -> None:
        """Reset the circuit breaker for an issue (called after human intervention)."""
        conn = sqlite3.connect(self._db_path)
        try:
            conn.execute(
                "DELETE FROM telemetry_circuit_breakers WHERE issue_id = ?",
                (issue_id,),
            )
            conn.commit()
        finally:
            conn.close()

    def record_agent_run(
        self,
        run_id: str,
        agent: str,
        issue_id: str,
        provider: str = "",
        model: str | None = None,
        status: str = "dispatched",
        credits_spent: int = 0,
    ) -> None:
        """Record an agent dispatch event.

        Called at dispatch time with status='dispatched'.
        Update later with status='completed'/'failed' when the run finishes.
        """
        event = {
            "run_id": run_id,
            "agent": agent,
            "provider": provider,
            "model": model,
            "issue_id": issue_id,
            "status": status,
            "start_time": datetime.now(timezone.utc).isoformat(),
            "end_time": None,
            "exit_code": None,
            "credits_spent": credits_spent,
            "error_message": None,
        }
        self._push("agent_run", event)

    def update_agent_run(
        self,
        run_id: str,
        status: str,
        exit_code: int | None = None,
        credits_spent: int = 0,
        error_message: str | None = None,
    ) -> None:
        """Update an agent run record (completion/failure)."""
        event = {
            "run_id": run_id,
            "status": status,
            "end_time": datetime.now(timezone.utc).isoformat(),
            "exit_code": exit_code,
            "credits_spent": credits_spent,
            "error_message": error_message,
        }
        self._push("agent_run_update", event)

    def record_credit(
        self,
        run_id: str,
        agent: str,
        provider: str,
        credits_spent: int,
        model: str | None = None,
        operation: str = "",
        client_id: str | None = None,
        project_id: str | None = None,
    ) -> None:
        """Record a credit expenditure in the ledger.

        Args:
            client_id: Optional client billing dimension (Phase 4.4).
            project_id: Optional project billing dimension (Phase 4.4).
        """
        event = {
            "run_id": run_id,
            "agent": agent,
            "provider": provider,
            "model": model,
            "credits_spent": credits_spent,
            "operation": operation,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "client_id": client_id,
            "project_id": project_id,
        }
        self._push("credit", event)

    def record_vertex_spend(
        self,
        project_id: str,
        model: str,
        region: str,
        credits: float,
        operation: str,
        recorded_at: str | None = None,
        tpm_used: int = 0,
        rpm_used: int = 0,
        context_pct: float = 0.0,
        estimated_cost: float | None = None,
    ) -> None:
        """Record a GCP Vertex AI spend event.

        The event is written asynchronously into the canonical Vertex ledger
        tables in the engine telemetry database. The collector inserts a
        ``gcp_vertex_billing_ledger`` row first, then writes
        ``gcp_vertex_spend_events.ledger_id`` with that generated ID so the
        schema stays compatible with ``VertexBillingLedger`` in the shared
        default ``event_router.db``.
        """
        if estimated_cost is None:
            estimated_cost = float(credits)
        event = {
            "project_id": project_id,
            "model": model,
            "region": region,
            "credits": float(credits),
            "operation": operation,
            "tpm_used": int(tpm_used),
            "rpm_used": int(rpm_used),
            "context_pct": float(context_pct),
            "estimated_cost": float(estimated_cost),
            "recorded_at": recorded_at or datetime.now(timezone.utc).isoformat(),
        }
        self._push("vertex_spend", event)

    def record_agy_live_state(
        self,
        run_id: str,
        active_model: str | None = None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        context_usage_pct: float = 0.0,
        rate_limits: dict[str, Any] | None = None,
        raw_payload: str | None = None,
    ) -> None:
        """Record a snapshot of AGY's live runtime state.

        Called by the AGY status line hook parser whenever AGY emits
        a status line JSON payload. All writes go through the queue.
        """
        event = {
            "run_id": run_id,
            "active_model": active_model,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "context_usage_pct": context_usage_pct,
            "rate_limits": json.dumps(rate_limits) if rate_limits else None,
            "raw_payload": raw_payload,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        self._push("agy_live_state", event)

    # ── Gap 12: Review-pipeline observability ───────────────

    def record_review_completed(
        self,
        run_id: str,
        issue_id: str,
        reviewer: str,
        verdict: str,
        impact: str,
        rework_attempt: int = 0,
        duration_sec: float = 0.0,
    ) -> None:
        """Push a review.completed event to telemetry_review_completed table."""
        event = {
            "run_id": run_id,
            "issue_id": issue_id,
            "reviewer": reviewer,
            "verdict": verdict,
            "impact": impact,
            "rework_attempt": rework_attempt,
            "duration_sec": duration_sec,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self._push("review_completed", event)

    def record_plugin_registered(
        self,
        plugin_name: str,
        plugin_version: str = "",
        source: str = "",
        success: bool = True,
        error: str | None = None,
    ) -> None:
        """Push a plugin.registered/plugin.register_failed event."""
        event = {
            "plugin_name": plugin_name,
            "plugin_version": plugin_version,
            "source": source,
            "success": 1 if success else 0,
            "error": error,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self._push("plugin_registered", event)

    def record_hook_fired(
        self,
        hook_name: str,
        event_type: str,
        run_id: str | None = None,
        issue_id: str | None = None,
        success: bool = True,
        error: str | None = None,
        duration_ms: float = 0.0,
    ) -> None:
        """Push a hook.fired/hook.failed event."""
        event = {
            "hook_name": hook_name,
            "event_type": event_type,
            "run_id": run_id,
            "issue_id": issue_id,
            "success": 1 if success else 0,
            "error": error,
            "duration_ms": duration_ms,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self._push("hook_fired", event)

    def record_pipeline_action(
        self,
        action: str,
        run_id: str,
        issue_id: str,
        actor: str = "review-orchestrator",
        details: str | None = None,
    ) -> None:
        """Push a pipeline.action event (ACTION_ADVANCE/HOLD/REWORK/GIVE_UP)."""
        event = {
            "action": action,
            "run_id": run_id,
            "issue_id": issue_id,
            "actor": actor,
            "details": details,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self._push("pipeline_action", event)

    def record_file_access(
        self, event: dict[str, Any] | None, *, enabled: bool | None = None
    ) -> bool:
        """Push a file-access reason+hash event (K05, default-off).

        Returns True when queued. Flag off (the default) or an unsafe
        event (absolute path) queues nothing and returns False. The
        reason is re-scanned here so a token-shaped value is redacted
        before store even if the caller skipped the build-time scan.
        Content is never accepted -- hashes only.
        """
        from prismatic.file_access import file_access_enabled, sanitize_reason

        if event is None:
            return False
        if enabled is None:
            enabled = file_access_enabled()
        if not enabled:
            return False
        path = str(event.get("path", ""))
        if not path or path.startswith("/") or ".." in path.split("/"):
            return False
        reason, redactions = sanitize_reason(str(event.get("reason", "")))
        queued = {
            "task_id": event.get("task_id", ""),
            "run_id": event.get("run_id", ""),
            "profile": event.get("profile", ""),
            "op": event.get("op", ""),
            "tool": event.get("tool", ""),
            "path": path,
            "path_sha256": event.get("path_sha256", ""),
            "reason": reason,
            "reason_redactions": redactions
            + int(event.get("reason_redactions", 0) or 0),
            "pre_hash": event.get("pre_hash"),
            "post_hash": event.get("post_hash"),
            "event_hash": event.get("event_hash", ""),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self._push("file_access", queued)
        return True

    def flush(self, timeout: float = 5.0) -> bool:
        """Wait until queued events are written (short-lived callers).

        The drain thread is a daemon, so a CLI emitter that exits
        right after record_* would lose its event. Returns True when
        the queue drained within ``timeout`` seconds.
        """
        import threading as _threading

        done = _threading.Event()

        def _wait() -> None:
            self._queue.join()
            done.set()

        _threading.Thread(target=_wait, daemon=True).start()
        return done.wait(timeout)

    def get_dashboard_data(self, hours: int = 24) -> dict[str, Any]:
        """Query recent telemetry for dashboard display.

        Returns a dict with loops, tokens, validation, breakers_tripped,
        credit_burn_rate, failure_rate, total_agent_runs, review, hooks,
        and plugins blocks.
        """
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        cutoff = datetime.now(timezone.utc).timestamp() - hours * 3600
        cutoff_str = datetime.fromtimestamp(cutoff, tz=timezone.utc).isoformat()
        try:
            # Loop stats
            loops = conn.execute(
                "SELECT loop_type, COUNT(*) as cnt FROM telemetry_loop_events "
                "WHERE created_at >= ? GROUP BY loop_type",
                (cutoff_str,),
            ).fetchall()

            # Token stats
            tokens = conn.execute(
                "SELECT agent, SUM(prompt_tokens + completion_tokens) as total_tokens, "
                "AVG(tps) as avg_tps, AVG(context_pct) as avg_context "
                "FROM telemetry_token_metrics WHERE recorded_at >= ? "
                "GROUP BY agent",
                (cutoff_str,),
            ).fetchall()

            # Validation stats
            validation = conn.execute(
                "SELECT SUM(total_tests) as total, SUM(passed) as passed, "
                "SUM(failed) as failed, SUM(rollback) as rollbacks "
                "FROM telemetry_validation_events WHERE created_at >= ?",
                (cutoff_str,),
            ).fetchone()

            # Tripped breakers
            breakers = conn.execute(
                "SELECT COUNT(*) as cnt FROM telemetry_circuit_breakers "
                "WHERE tripped = 1"
            ).fetchone()

            # Credit burn rate (credits spent in window)
            credit = conn.execute(
                "SELECT COALESCE(SUM(credits_spent), 0) as total_credits "
                "FROM telemetry_credit_ledger WHERE recorded_at >= ?",
                (cutoff_str,),
            ).fetchone()
            total_credits = credit["total_credits"] if credit else 0
            credit_burn_rate = total_credits / max(hours, 1)

            # Agent run stats for failure rate
            agent_runs = conn.execute(
                "SELECT COUNT(*) as total, "
                "SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) as failed "
                "FROM telemetry_agent_runs WHERE start_time >= ?",
                (cutoff_str,),
            ).fetchone()
            total_runs = agent_runs["total"] if agent_runs else 0
            failed_runs = agent_runs["failed"] if agent_runs else 0
            failure_rate = (failed_runs / total_runs) if total_runs > 0 else 0.0

            # ── Gap 12: Review block ────────────────────────────
            review_rows = conn.execute(
                "SELECT verdict, COUNT(*) as cnt "
                "FROM telemetry_review_completed "
                "WHERE created_at >= ? GROUP BY verdict",
                (cutoff_str,),
            ).fetchall()

            # ── GRO-3121: Wakeup-empty block ──────────────
            # Total + per-agent counts for cycles where the dispatcher
            # fired but found nothing to dispatch. Surfaced in the
            # factory digest so Michael can quantify polling cost.
            wakeup_empty_total = conn.execute(
                "SELECT COUNT(*) as cnt FROM telemetry_wakeup_empty "
                "WHERE created_at >= ?",
                (cutoff_str,),
            ).fetchone()
            wakeup_empty_by_agent = conn.execute(
                "SELECT agent, COUNT(*) as cnt FROM telemetry_wakeup_empty "
                "WHERE created_at >= ? GROUP BY agent "
                "ORDER BY cnt DESC",
                (cutoff_str,),
            ).fetchall()
            wakeup_empty_total_count = (
                wakeup_empty_total["cnt"] if wakeup_empty_total else 0
            )
            wakeup_empty_per_hour = round(wakeup_empty_total_count / max(hours, 1), 3)

            # ── Gap 12: Hooks block ─────────────────────────────
            hooks_row = conn.execute(
                "SELECT "
                "  SUM(CASE WHEN success = 1 THEN 1 ELSE 0 END) as succeeded, "
                "  SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END) as failed "
                "FROM telemetry_hook_fired WHERE created_at >= ?",
                (cutoff_str,),
            ).fetchone()

            # ── Gap 12: Plugins block ───────────────────────────
            plugins_row = conn.execute(
                "SELECT "
                "  SUM(CASE WHEN success = 1 THEN 1 ELSE 0 END) as registered, "
                "  SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END) as register_failed "
                "FROM telemetry_plugin_registered WHERE created_at >= ?",
                (cutoff_str,),
            ).fetchone()

            return {
                "loops": [dict(r) for r in loops],
                "tokens": [dict(r) for r in tokens],
                "validation": dict(validation) if validation else {},
                "breakers_tripped": breakers["cnt"] if breakers else 0,
                "hours": hours,
                "credit_burn_rate": round(credit_burn_rate, 1),
                "total_credits": total_credits,
                "failure_rate": round(failure_rate, 4),
                "total_agent_runs": total_runs,
                "failed_agent_runs": failed_runs,
                # Gap 12 blocks
                "review": [dict(r) for r in review_rows],
                "hooks": {
                    "succeeded": (hooks_row["succeeded"] or 0) if hooks_row else 0,
                    "failed": (hooks_row["failed"] or 0) if hooks_row else 0,
                },
                "plugins": {
                    "registered": (plugins_row["registered"] or 0)
                    if plugins_row
                    else 0,
                    "register_failed": (plugins_row["register_failed"] or 0)
                    if plugins_row
                    else 0,
                },
                # GRO-3121: factory-digest surface
                "wakeup_empty": {
                    "count": wakeup_empty_total_count,
                    "per_hour": wakeup_empty_per_hour,
                    "by_agent": [dict(r) for r in wakeup_empty_by_agent],
                },
            }
        finally:
            conn.close()

    # ── Alert Engine ────────────────────────────────────────

    def check_alerts(
        self,
        hours: int | None = None,
        linear_api_key: str | None = None,
    ) -> list[dict[str, Any]]:
        """Evaluate all alert rules against recent telemetry.

        Returns a list of triggered alerts as dicts with:
          rule, current_value, threshold, message, severity

        If linear_api_key is provided, also posts alert comments
        to the affected Linear issues via the dispatcher's event DB.
        """
        window = hours if hours is not None else ALERT_WINDOW_HOURS
        data = self.get_dashboard_data(hours=window)
        alerts: list[dict[str, Any]] = []

        # ── Rule 1: Credit burn rate ────────────────────────
        burn_rate = data.get("credit_burn_rate", 0)
        if burn_rate > ALERT_CREDIT_BURN_RATE:
            alerts.append(
                {
                    "rule": "credit_burn",
                    "current_value": burn_rate,
                    "threshold": ALERT_CREDIT_BURN_RATE,
                    "message": (
                        f"Credit burn rate {burn_rate:.0f}/hr exceeds "
                        f"threshold {ALERT_CREDIT_BURN_RATE}/hr "
                        f"(total: {data.get('total_credits', 0)} credits "
                        f"in {window}h)"
                    ),
                    "severity": "high",
                }
            )

        # ── Rule 2: Loop count ──────────────────────────────
        total_loops = sum(r.get("cnt", 0) for r in data.get("loops", []))
        if total_loops > ALERT_LOOP_COUNT:
            loop_detail = ", ".join(
                f"{r.get('loop_type', '?')}={r.get('cnt', 0)}"
                for r in data.get("loops", [])
            )
            alerts.append(
                {
                    "rule": "loop_count",
                    "current_value": total_loops,
                    "threshold": ALERT_LOOP_COUNT,
                    "message": (
                        f"Loop count {total_loops} in {window}h exceeds "
                        f"threshold {ALERT_LOOP_COUNT} "
                        f"({loop_detail})"
                    ),
                    "severity": "high",
                }
            )

        # ── Rule 3: Failure rate ────────────────────────────
        failure_rate = data.get("failure_rate", 0)
        total_runs = data.get("total_agent_runs", 0)
        if total_runs > 0 and failure_rate > ALERT_FAILURE_RATE:
            alerts.append(
                {
                    "rule": "failure_rate",
                    "current_value": failure_rate,
                    "threshold": ALERT_FAILURE_RATE,
                    "message": (
                        f"Agent failure rate {failure_rate:.1%} exceeds "
                        f"threshold {ALERT_FAILURE_RATE:.0%} "
                        f"({data.get('failed_agent_runs', 0)}/{total_runs} runs)"
                    ),
                    "severity": "high",
                }
            )

        # ── Post alerts to Linear if credentials available ──
        if alerts and linear_api_key:
            self._post_alert_comments(alerts, linear_api_key)

        return alerts

    def _post_alert_comments(self, alerts: list[dict[str, Any]], api_key: str) -> None:
        """Post alert comments to the most-recently-affected Linear issues.

        For each alert, finds the issue that generated the most related
        events and posts a structured comment. Falls back to posting on
        the first active issue found.
        """
        import subprocess as _sp

        conn = sqlite3.connect(self._db_path)
        try:
            for alert in alerts:
                # Find the most active issue for this alert type
                issue_id = None
                if alert["rule"] == "credit_burn":
                    row = conn.execute(
                        "SELECT run_id FROM telemetry_credit_ledger "
                        "ORDER BY recorded_at DESC LIMIT 1"
                    ).fetchone()
                elif alert["rule"] == "loop_count":
                    row = conn.execute(
                        "SELECT issue_id FROM telemetry_loop_events "
                        "ORDER BY created_at DESC LIMIT 1"
                    ).fetchone()
                elif alert["rule"] == "failure_rate":
                    row = conn.execute(
                        "SELECT issue_id FROM telemetry_agent_runs "
                        "WHERE status = 'failed' "
                        "ORDER BY start_time DESC LIMIT 1"
                    ).fetchone()
                else:
                    row = None

                issue_id = row[0] if row else None
                if not issue_id:
                    continue

                # Build alert comment
                body = (
                    f"## 🚨 Prismatic Alert: {alert['rule']}\n\n"
                    f"{alert['message']}\n\n"
                    f"| Metric | Value |\n|--------|-------|\n"
                    f"| Rule | `{alert['rule']}` |\n"
                    f"| Severity | **{alert['severity']}** |\n"
                    f"| Current | {alert['current_value']} |\n"
                    f"| Threshold | {alert['threshold']} |\n"
                )

                # Post via Linear API (curl subprocess for reliability)
                payload = json.dumps(
                    {
                        "query": (
                            "mutation { commentCreate(input: "
                            f'{{ issueId: "{issue_id}", body: "{body}" }}'
                            ") { success } }"
                        ),
                    }
                )
                try:
                    result = _sp.run(
                        [
                            "curl",
                            "-s",
                            "-X",
                            "POST",
                            "https://api.linear.app/graphql",
                            "-H",
                            f"Authorization: {api_key}",
                            "-H",
                            "Content-Type: application/json",
                            "-d",
                            payload,
                        ],
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                    resp = json.loads(result.stdout)
                    ok = resp.get("data", {}).get("commentCreate", {}).get("success")
                    if not ok:
                        print(
                            f"prismatic.telemetry: alert comment failed for "
                            f"{issue_id}: {result.stderr[:200]}",
                            file=__import__("sys").stderr,
                        )
                except Exception as exc:
                    print(
                        f"prismatic.telemetry: alert comment error: {exc}",
                        file=__import__("sys").stderr,
                    )
        finally:
            conn.close()

    def cleanup_expired(self, dry_run: bool = False) -> dict[str, int]:
        """Purge telemetry rows past their retention periods.

        Returns a dict of {table_name: rows_deleted}.

        Retention periods (env-overridable):
          - agent_runs > RETENTION_AGENT_RUNS days (default 30)
          - loop_events > RETENTION_LOOP_EVENTS days (default 90)
          - credit_ledger > RETENTION_CREDIT_LEDGER days (default 90)
          - token_metrics > RETENTION_LOOP_EVENTS days (default 90)
          - validation_events > RETENTION_LOOP_EVENTS days (default 90)
          - media_artifacts > RETENTION_MEDIA_ARTIFACTS days (default 30)
          - label_snapshots > RETENTION_LABEL_SNAPSHOTS days (default 14)
          - dedup_log > RETENTION_DEDUP_LOG days (default 14)
          - durable_events > RETENTION_DURABLE_EVENTS days (default 30)
        """
        conn = sqlite3.connect(self._db_path)
        deleted: dict[str, int] = {}

        # Map table → (column, retention_days). Some tables are created by
        # dispatcher/billing subsystems rather than TelemetryCollector itself;
        # skip absent tables so cleanup works against both live and test DBs.
        tables = {
            "telemetry_agent_runs": ("start_time", RETENTION_AGENT_RUNS),
            "telemetry_loop_events": ("created_at", RETENTION_LOOP_EVENTS),
            "telemetry_credit_ledger": ("recorded_at", RETENTION_CREDIT_LEDGER),
            "telemetry_token_metrics": ("recorded_at", RETENTION_LOOP_EVENTS),
            "telemetry_validation_events": ("created_at", RETENTION_LOOP_EVENTS),
            # Gap 12 tables
            "telemetry_review_completed": ("created_at", RETENTION_LOOP_EVENTS),
            "telemetry_plugin_registered": ("created_at", RETENTION_LOOP_EVENTS),
            "telemetry_hook_fired": ("created_at", RETENTION_LOOP_EVENTS),
            "telemetry_pipeline_action": ("created_at", RETENTION_LOOP_EVENTS),
            # State/retention tables created outside TelemetryCollector
            "telemetry_media_artifacts": ("detected_at", RETENTION_MEDIA_ARTIFACTS),
            "label_snapshots": ("seen_at", RETENTION_LABEL_SNAPSHOTS),
            "dedup_log": ("processed_at", RETENTION_DEDUP_LOG),
            "durable_events": ("timestamp", RETENTION_DURABLE_EVENTS),
            # GRO-3121: wakeup-empty cycle metric
            "telemetry_wakeup_empty": ("created_at", RETENTION_LOOP_EVENTS),
            "telemetry_file_access": ("created_at", RETENTION_FILE_ACCESS),
        }

        try:
            existing_tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            existing_columns = {
                table: {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
                for table in existing_tables
            }
            for table, (col, days) in tables.items():
                if table not in existing_tables or col not in existing_columns[table]:
                    continue

                cutoff = datetime.now(timezone.utc).timestamp() - (days * 86400)
                cutoff_str = datetime.fromtimestamp(cutoff, tz=timezone.utc).isoformat()

                if dry_run:
                    cursor = conn.execute(
                        f"SELECT COUNT(*) as cnt FROM {table} WHERE {col} < ?",
                        (cutoff_str,),
                    )
                    row = cursor.fetchone()
                    deleted[table] = row[0] if row else 0
                else:
                    cursor = conn.execute(
                        f"DELETE FROM {table} WHERE {col} < ?",
                        (cutoff_str,),
                    )
                    deleted[table] = cursor.rowcount

            if not dry_run:
                conn.commit()
                conn.execute("VACUUM")
        except Exception as exc:
            print(
                f"prismatic.telemetry: cleanup failed: {exc}",
                file=__import__("sys").stderr,
            )
            if not dry_run:
                conn.rollback()
        finally:
            conn.close()

        return deleted

    # ── Internal ────────────────────────────────────────────

    def _push(self, event_type: str, data: dict[str, Any]) -> None:
        """Push an event onto the queue. Silently drops if full."""
        try:
            self._queue.put_nowait((event_type, data))
        except queue.Full:
            pass  # Telemetry is best-effort

    def _drain(self) -> None:
        """Daemon thread: drain the queue and write to SQLite."""
        conn = sqlite3.connect(self._db_path)
        while self._running:
            try:
                event_type, data = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue

            try:
                if event_type == "loop":
                    conn.execute(
                        """INSERT INTO telemetry_loop_events
                           (run_id, issue_id, agent, loop_type, trigger,
                            resolved, depth, parent_id, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            data["run_id"],
                            data["issue_id"],
                            data["agent"],
                            data["loop_type"],
                            data.get("trigger"),
                            data.get("resolved", 0),
                            data.get("depth", 0),
                            data.get("parent_id"),
                            data["created_at"],
                        ),
                    )
                elif event_type == "tokens":
                    conn.execute(
                        """INSERT INTO telemetry_token_metrics
                           (run_id, agent, provider, model, prompt_tokens,
                            completion_tokens, ttft_ms, tps, context_pct,
                            vram_mb, recorded_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            data["run_id"],
                            data["agent"],
                            data["provider"],
                            data.get("model"),
                            data.get("prompt_tokens", 0),
                            data.get("completion_tokens", 0),
                            data.get("ttft_ms", 0.0),
                            data.get("tps", 0.0),
                            data.get("context_pct", 0.0),
                            data.get("vram_mb", 0),
                            data["recorded_at"],
                        ),
                    )
                elif event_type == "validation":
                    conn.execute(
                        """INSERT INTO telemetry_validation_events
                           (run_id, agent, event_type, total_tests,
                            passed, failed, sandbox_id, rollback,
                            watch_sec, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            data["run_id"],
                            data["agent"],
                            data["event_type"],
                            data.get("total_tests", 0),
                            data.get("passed", 0),
                            data.get("failed", 0),
                            data.get("sandbox_id"),
                            data.get("rollback", 0),
                            data.get("watch_sec", 0.0),
                            data["created_at"],
                        ),
                    )
                elif event_type == "agent_run":
                    conn.execute(
                        """INSERT OR REPLACE INTO telemetry_agent_runs
                           (run_id, agent, provider, model, issue_id,
                            status, start_time, end_time, exit_code,
                            credits_spent, error_message)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            data["run_id"],
                            data["agent"],
                            data.get("provider", ""),
                            data.get("model"),
                            data.get("issue_id", ""),
                            data.get("status", "dispatched"),
                            data["start_time"],
                            data.get("end_time"),
                            data.get("exit_code"),
                            data.get("credits_spent", 0),
                            data.get("error_message"),
                        ),
                    )
                elif event_type == "agent_run_update":
                    conn.execute(
                        """UPDATE telemetry_agent_runs
                           SET status = ?, end_time = ?, exit_code = ?,
                               credits_spent = credits_spent + ?,
                               error_message = ?
                           WHERE run_id = ?""",
                        (
                            data["status"],
                            data["end_time"],
                            data.get("exit_code"),
                            data.get("credits_spent", 0),
                            data.get("error_message"),
                            data["run_id"],
                        ),
                    )
                elif event_type == "credit":
                    conn.execute(
                        """INSERT INTO telemetry_credit_ledger
                           (run_id, agent, provider, model, credits_spent,
                            operation, recorded_at, client_id, project_id)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            data["run_id"],
                            data["agent"],
                            data["provider"],
                            data.get("model"),
                            data["credits_spent"],
                            data.get("operation", ""),
                            data["recorded_at"],
                            data.get("client_id"),
                            data.get("project_id"),
                        ),
                    )
                elif event_type == "vertex_spend":
                    cur = conn.execute(
                        """INSERT INTO gcp_vertex_billing_ledger
                           (recorded_at, project, credits)
                           VALUES (?, ?, ?)""",
                        (
                            data.get("recorded_at", ""),
                            data.get("project_id", ""),
                            data.get("credits", 0.0),
                        ),
                    )
                    conn.execute(
                        """INSERT INTO gcp_vertex_spend_events
                           (ledger_id, model, region, tpm_used, rpm_used,
                            context_pct, estimated_cost, operation,
                            recorded_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            cur.lastrowid,
                            data.get("model", ""),
                            data.get("region", ""),
                            data.get("tpm_used", 0),
                            data.get("rpm_used", 0),
                            data.get("context_pct", 0.0),
                            data.get("estimated_cost", 0.0),
                            data.get("operation", ""),
                            data.get("recorded_at", ""),
                        ),
                    )
                elif event_type == "agy_live_state":
                    conn.execute(
                        """INSERT INTO agy_live_state
                           (run_id, active_model, prompt_tokens,
                            completion_tokens, context_usage_pct,
                            rate_limits, raw_payload, recorded_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            data["run_id"],
                            data.get("active_model"),
                            data.get("prompt_tokens", 0),
                            data.get("completion_tokens", 0),
                            data.get("context_usage_pct", 0.0),
                            data.get("rate_limits"),
                            data.get("raw_payload"),
                            data["recorded_at"],
                        ),
                    )
                # ── Gap 12: Review-pipeline event branches ──────
                elif event_type == "review_completed":
                    conn.execute(
                        """INSERT INTO telemetry_review_completed
                           (run_id, issue_id, reviewer, verdict, impact,
                            rework_attempt, duration_sec, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            data.get("run_id", ""),
                            data.get("issue_id", ""),
                            data.get("reviewer", ""),
                            data.get("verdict", ""),
                            data.get("impact", ""),
                            data.get("rework_attempt", 0),
                            data.get("duration_sec", 0.0),
                            data.get("created_at", ""),
                        ),
                    )
                elif event_type == "plugin_registered":
                    conn.execute(
                        """INSERT INTO telemetry_plugin_registered
                           (plugin_name, plugin_version, source, success,
                            error, created_at)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        (
                            data.get("plugin_name", ""),
                            data.get("plugin_version", ""),
                            data.get("source", ""),
                            data.get("success", 1),
                            data.get("error"),
                            data.get("created_at", ""),
                        ),
                    )
                elif event_type == "hook_fired":
                    conn.execute(
                        """INSERT INTO telemetry_hook_fired
                           (hook_name, event_type, run_id, issue_id,
                            success, error, duration_ms, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            data.get("hook_name", ""),
                            data.get("event_type", ""),
                            data.get("run_id"),
                            data.get("issue_id"),
                            data.get("success", 1),
                            data.get("error"),
                            data.get("duration_ms", 0.0),
                            data.get("created_at", ""),
                        ),
                    )
                elif event_type == "pipeline_action":
                    conn.execute(
                        """INSERT INTO telemetry_pipeline_action
                           (action, run_id, issue_id, actor, details,
                            created_at)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        (
                            data.get("action", ""),
                            data.get("run_id", ""),
                            data.get("issue_id", ""),
                            data.get("actor", "review-orchestrator"),
                            data.get("details"),
                            data.get("created_at", ""),
                        ),
                    )
                elif event_type == "wakeup_empty":
                    conn.execute(
                        """INSERT INTO telemetry_wakeup_empty
                           (agent, cycle_id, duration_sec, reason,
                            created_at)
                           VALUES (?, ?, ?, ?, ?)""",
                        (
                            data.get("agent", ""),
                            data.get("cycle_id", ""),
                            data.get("duration_sec", 0.0),
                            data.get("reason", "queue_empty"),
                            data.get("created_at", ""),
                        ),
                    )

                elif event_type == "file_access":
                    conn.execute(
                        """INSERT INTO telemetry_file_access
                           (task_id, run_id, profile, op, tool, path,
                            path_sha256, reason, reason_redactions,
                            pre_hash, post_hash, event_hash, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            data.get("task_id", ""),
                            data.get("run_id", ""),
                            data.get("profile", ""),
                            data.get("op", ""),
                            data.get("tool", ""),
                            data.get("path", ""),
                            data.get("path_sha256", ""),
                            data.get("reason", ""),
                            data.get("reason_redactions", 0),
                            data.get("pre_hash"),
                            data.get("post_hash"),
                            data.get("event_hash", ""),
                            data.get("created_at", ""),
                        ),
                    )

                conn.commit()
            except Exception:
                pass  # Telemetry failures must never crash the dispatcher
            finally:
                self._queue.task_done()

    def _ensure_tables(self) -> None:
        """Idempotent schema migration."""
        conn = sqlite3.connect(self._db_path)
        try:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS telemetry_loop_events (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id      TEXT NOT NULL,
                    issue_id    TEXT NOT NULL,
                    agent       TEXT NOT NULL,
                    loop_type   TEXT NOT NULL,
                    trigger     TEXT,
                    resolved    INTEGER DEFAULT 0,
                    depth       INTEGER DEFAULT 0,
                    parent_id   TEXT,
                    created_at  TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_loop_run
                    ON telemetry_loop_events(run_id);
                CREATE INDEX IF NOT EXISTS idx_loop_agent
                    ON telemetry_loop_events(agent, created_at);

                CREATE TABLE IF NOT EXISTS telemetry_circuit_breakers (
                    issue_id    TEXT PRIMARY KEY,
                    agent       TEXT NOT NULL,
                    micro_count INTEGER DEFAULT 0,
                    macro_count INTEGER DEFAULT 0,
                    last_seen   TEXT NOT NULL,
                    tripped     INTEGER DEFAULT 0,
                    tripped_at  TEXT
                );

                CREATE TABLE IF NOT EXISTS telemetry_token_metrics (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id          TEXT NOT NULL,
                    agent           TEXT NOT NULL,
                    provider        TEXT NOT NULL,
                    model           TEXT,
                    prompt_tokens   INTEGER DEFAULT 0,
                    completion_tokens INTEGER DEFAULT 0,
                    ttft_ms         REAL,
                    tps             REAL,
                    context_pct     REAL,
                    vram_mb         INTEGER,
                    recorded_at     TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_token_run
                    ON telemetry_token_metrics(run_id);
                CREATE INDEX IF NOT EXISTS idx_token_agent
                    ON telemetry_token_metrics(agent, recorded_at);

                CREATE TABLE IF NOT EXISTS telemetry_validation_events (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id          TEXT NOT NULL,
                    agent           TEXT NOT NULL,
                    event_type      TEXT NOT NULL,
                    total_tests     INTEGER DEFAULT 0,
                    passed          INTEGER DEFAULT 0,
                    failed          INTEGER DEFAULT 0,
                    sandbox_id      TEXT,
                    rollback        INTEGER DEFAULT 0,
                    watch_sec       REAL,
                    created_at      TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_validation_run
                    ON telemetry_validation_events(run_id);

                CREATE TABLE IF NOT EXISTS telemetry_agent_runs (
                    run_id          TEXT PRIMARY KEY,
                    agent           TEXT NOT NULL,
                    provider        TEXT,
                    model           TEXT,
                    issue_id        TEXT,
                    status          TEXT DEFAULT 'dispatched',
                    start_time      TEXT NOT NULL,
                    end_time        TEXT,
                    exit_code       INTEGER,
                    credits_spent   INTEGER DEFAULT 0,
                    error_message   TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_agent_runs_agent
                    ON telemetry_agent_runs(agent, start_time);

                CREATE TABLE IF NOT EXISTS telemetry_credit_ledger (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id          TEXT NOT NULL,
                    agent           TEXT NOT NULL,
                    provider        TEXT NOT NULL,
                    model           TEXT,
                    credits_spent   INTEGER NOT NULL,
                    operation       TEXT,
                    recorded_at     TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_credit_ledger_run
                    ON telemetry_credit_ledger(run_id);

                CREATE TABLE IF NOT EXISTS gcp_vertex_billing_ledger (
                    id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    recorded_at      TEXT NOT NULL,
                    project          TEXT NOT NULL DEFAULT '',
                    total_cost       REAL DEFAULT 0.0,
                    credits          REAL DEFAULT 0.0,
                    currency         TEXT DEFAULT 'USD',
                    quota_data       TEXT,
                    service_breakdown TEXT,
                    error_info       TEXT,
                    raw_payload      TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_vertex_billing_time
                    ON gcp_vertex_billing_ledger(recorded_at);

                CREATE TABLE IF NOT EXISTS gcp_vertex_spend_events (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    ledger_id       INTEGER NOT NULL REFERENCES gcp_vertex_billing_ledger(id),
                    model           TEXT,
                    region          TEXT,
                    tpm_used        INTEGER DEFAULT 0,
                    rpm_used        INTEGER DEFAULT 0,
                    context_pct     REAL DEFAULT 0.0,
                    estimated_cost  REAL DEFAULT 0.0,
                    operation       TEXT,
                    recorded_at     TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_vertex_spend_model
                    ON gcp_vertex_spend_events(model, recorded_at);

                CREATE TABLE IF NOT EXISTS agy_live_state (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id          TEXT NOT NULL,
                    active_model    TEXT,
                    prompt_tokens   INTEGER DEFAULT 0,
                    completion_tokens INTEGER DEFAULT 0,
                    context_usage_pct REAL,
                    rate_limits     TEXT,
                    raw_payload     TEXT,
                    recorded_at     TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_agy_live_run
                    ON agy_live_state(run_id);
                CREATE INDEX IF NOT EXISTS idx_agy_live_time
                    ON agy_live_state(recorded_at);

                CREATE TABLE IF NOT EXISTS telemetry_review_completed (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id          TEXT NOT NULL,
                    issue_id        TEXT NOT NULL,
                    reviewer        TEXT NOT NULL,
                    verdict         TEXT NOT NULL,
                    impact          TEXT NOT NULL,
                    rework_attempt  INTEGER DEFAULT 0,
                    duration_sec    REAL DEFAULT 0.0,
                    created_at      TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_review_completed_issue
                    ON telemetry_review_completed(issue_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_review_completed_verdict
                    ON telemetry_review_completed(verdict, created_at);

                CREATE TABLE IF NOT EXISTS telemetry_plugin_registered (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    plugin_name     TEXT NOT NULL,
                    plugin_version  TEXT,
                    source          TEXT,
                    success         INTEGER DEFAULT 0,
                    error           TEXT,
                    created_at      TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_plugin_name
                    ON telemetry_plugin_registered(plugin_name, created_at);

                CREATE TABLE IF NOT EXISTS telemetry_hook_fired (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    hook_name       TEXT NOT NULL,
                    event_type      TEXT NOT NULL,
                    run_id          TEXT,
                    issue_id        TEXT,
                    success         INTEGER DEFAULT 0,
                    error           TEXT,
                    duration_ms     REAL DEFAULT 0.0,
                    created_at      TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_hook_name
                    ON telemetry_hook_fired(hook_name, created_at);
                CREATE INDEX IF NOT EXISTS idx_hook_issue
                    ON telemetry_hook_fired(issue_id, created_at);

                CREATE TABLE IF NOT EXISTS telemetry_pipeline_action (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    action          TEXT NOT NULL,
                    run_id          TEXT NOT NULL,
                    issue_id        TEXT NOT NULL,
                    actor           TEXT,
                    details         TEXT,
                    created_at      TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_pipeline_action_issue
                    ON telemetry_pipeline_action(issue_id, created_at);

                CREATE TABLE IF NOT EXISTS telemetry_wakeup_empty (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    agent           TEXT NOT NULL,
                    cycle_id        TEXT NOT NULL,
                    duration_sec    REAL DEFAULT 0.0,
                    reason          TEXT DEFAULT 'queue_empty',
                    created_at      TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_wakeup_empty_agent
                    ON telemetry_wakeup_empty(agent, created_at);
                CREATE INDEX IF NOT EXISTS idx_wakeup_empty_time
                    ON telemetry_wakeup_empty(created_at);

                CREATE TABLE IF NOT EXISTS telemetry_file_access (
                    id                INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id           TEXT,
                    run_id            TEXT,
                    profile           TEXT,
                    op                TEXT NOT NULL,
                    tool              TEXT,
                    path              TEXT NOT NULL,
                    path_sha256       TEXT NOT NULL,
                    reason            TEXT,
                    reason_redactions INTEGER DEFAULT 0,
                    pre_hash          TEXT,
                    post_hash         TEXT,
                    event_hash        TEXT,
                    created_at        TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_file_access_path_sha
                    ON telemetry_file_access(path_sha256, created_at);
                CREATE INDEX IF NOT EXISTS idx_file_access_run
                    ON telemetry_file_access(run_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_file_access_post_hash
                    ON telemetry_file_access(post_hash);
            """)
            # ── Phase 4.4 migration: add client_id/project_id to credit_ledger ──
            try:
                cursor = conn.execute("PRAGMA table_info(telemetry_credit_ledger)")
                existing_cols = {row[1] for row in cursor.fetchall()}
                if "client_id" not in existing_cols:
                    conn.execute(
                        "ALTER TABLE telemetry_credit_ledger ADD COLUMN client_id TEXT"
                    )
                if "project_id" not in existing_cols:
                    conn.execute(
                        "ALTER TABLE telemetry_credit_ledger ADD COLUMN project_id TEXT"
                    )
            except Exception:
                pass  # Migration is best-effort
            conn.commit()
        finally:
            conn.close()


# ── Singleton ───────────────────────────────────────────────
_collector: TelemetryCollector | None = None


def get_collector() -> TelemetryCollector:
    """Get or create the global telemetry collector."""
    global _collector
    if _collector is None:
        _collector = TelemetryCollector()
    return _collector
