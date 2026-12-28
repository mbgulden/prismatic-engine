"""Durable assigned-agent signal stream for dashboard/operator visibility.

This module is intentionally small and dependency-light. It records compact
wake/execute/result breadcrumbs plus short transcript/log excerpts so the
Prismatic dashboard can show the same operational "cockpit" stream that Michael
sees in Telegram while Linear remains the durable source of truth.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_TEXT_CHARS = 6000
TOKEN_ASSIGNMENT = re.compile(
    r"(?i)(api[_-]?key|token|secret|password|authorization|bearer|cookie|session[_-]?key)\s*[:=]\s*([^\s`'\"]+)"
)


def utc_now() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _state_dir() -> Path:
    return Path(os.environ.get("PRISMATIC_STATE_DIR", "./prismatic_state"))


def signal_stream_path() -> Path:
    return Path(
        os.environ.get(
            "PRISMATIC_AGENT_SIGNAL_STREAM_LOG",
            _state_dir() / "agent_signal_stream.jsonl",
        )
    )


def _redact(value: Any) -> str:
    text = str(value or "")
    text = TOKEN_ASSIGNMENT.sub(lambda m: f"{m.group(1)}=[REDACTED]", text)
    return text[-MAX_TEXT_CHARS:]


def record_agent_signal(
    *,
    agent: str,
    event_type: str,
    issue_id: str = "",
    status: str = "",
    message: str = "",
    run_id: str = "",
    source: str = "assigned-agent",
    severity: str = "info",
    log_path: str = "",
    transcript: str = "",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    item = {
        "id": f"sig-{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}",
        "timestamp": utc_now(),
        "agent": str(agent or "unknown").lower(),
        "event_type": str(event_type or status or "event"),
        "status": str(status or event_type or "event"),
        "issue_id": str(issue_id or ""),
        "run_id": str(run_id or ""),
        "source": str(source or "assigned-agent"),
        "severity": str(severity or "info"),
        "message": _redact(message),
        "log_path": _redact(log_path),
        "transcript": _redact(transcript),
        "metadata": metadata or {},
    }
    path = signal_stream_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    maybe_rotate_signal_stream(path)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(item, sort_keys=True, default=str) + "\n")
    return item


# Bounded tail reads: the stream file grows unbounded (671MB on 2026-12-27);
# reading/parsing all of it per dashboard poll blocked the gateway event loop
# long enough for /health to time out and the watchdog to false-restart.
TAIL_CHUNK_BYTES = 256 * 1024
TAIL_MAX_SCAN_BYTES = 32 * 1024 * 1024


def _parse_jsonl_lines(lines: list[bytes]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            raw = json.loads(line.decode("utf-8", errors="replace"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(raw, dict):
            items.append(raw)
    return items


def _tail_jsonl(
    path: Path,
    max_items: int,
    *,
    max_scan_bytes: int = TAIL_MAX_SCAN_BYTES,
) -> list[dict[str, Any]]:
    """Return at most the last ``max_items`` JSON objects in ``path``.

    Reads backwards in chunks and never loads the whole file. Scan is capped
    at ``max_scan_bytes``; semantics are therefore "recent window" rather
    than full history (documented change, 2026-12-27 hub stall fix).
    """
    if max_items <= 0:
        return []
    try:
        size = path.stat().st_size
    except OSError:
        return []
    if size == 0:
        return []
    chunks: list[bytes] = []
    scanned = 0
    pos = size
    newlines = 0
    try:
        with path.open("rb") as handle:
            while pos > 0 and scanned < max_scan_bytes:
                step = min(TAIL_CHUNK_BYTES, pos, max_scan_bytes - scanned)
                pos -= step
                handle.seek(pos)
                chunk = handle.read(step)
                chunks.append(chunk)
                scanned += len(chunk)
                newlines += chunk.count(b"\n")
                # +1: first line in window may be partial / no trailing NL.
                if newlines > max_items:
                    break
    except OSError:
        return []
    data = b"".join(reversed(chunks))
    lines = data.splitlines()
    if pos > 0 and lines:
        lines = lines[1:]  # drop partial first line
    return _parse_jsonl_lines(lines)[-max_items:]


def _read_jsonl(path: Path, max_items: int = 1000) -> list[dict[str, Any]]:
    """Backward-compatible bounded read (was: whole-file read_text)."""
    return _tail_jsonl(path, max_items)


def maybe_rotate_signal_stream(path: Path) -> Path | None:
    """Archive-rename the stream when it exceeds the configured cap.

    Default OFF: only acts when PRISMATIC_SIGNAL_STREAM_MAX_BYTES is set to a
    positive integer. Never deletes: the old file is renamed to a timestamped
    ``.archive-<ts>`` sibling. Retention/deletion policy is Michael's call.
    """
    raw = os.environ.get("PRISMATIC_SIGNAL_STREAM_MAX_BYTES", "")
    try:
        cap = int(raw)
    except ValueError:
        return None
    if cap <= 0:
        return None
    try:
        if path.stat().st_size < cap:
            return None
    except OSError:
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive = path.with_name(f"{path.name}.archive-{stamp}")
    try:
        path.rename(archive)
    except OSError:
        return None
    return archive


def _tail_file(path_text: str, *, max_chars: int = 2400) -> str:
    if not path_text:
        return ""
    path = Path(path_text)
    if not path.exists() or not path.is_file():
        return ""
    allowed = [Path("/tmp"), _state_dir(), Path.cwd()]
    try:
        resolved = path.resolve()
        if not any(
            str(resolved).startswith(str(base.resolve()))
            for base in allowed
            if base.exists()
        ):
            return ""
    except OSError:
        return ""
    try:
        size = path.stat().st_size
        window = max_chars * 4  # bytes; covers multibyte for max_chars chars
        with path.open("rb") as handle:
            handle.seek(max(0, size - window))
            data = handle.read(window)
        return _redact(data.decode("utf-8", errors="replace")[-max_chars:])
    except OSError:
        return ""


def _candidate_signal_paths() -> list[Path]:
    home = Path(os.environ.get("PRISMATIC_HOME", os.path.expanduser("~")))
    paths = [
        signal_stream_path(),
        home / ".prismatic" / "db" / "agent_signal_stream.jsonl",
        home / ".prismatic" / "prismatic_state" / "agent_signal_stream.jsonl",
        home / ".prismatic" / "state" / "agent_signal_stream.jsonl",
        home / ".antigravity" / "signals" / "signals.jsonl",
        _state_dir() / "agent_signal_stream.jsonl",
    ]
    seen: set[str] = set()
    result: list[Path] = []
    for p in paths:
        norm = str(p.resolve()) if p.exists() else str(p)
        if norm not in seen:
            seen.add(norm)
            result.append(p)
    return result


def _synthesize_swarmlock_signals(max_items: int = 1000) -> list[dict[str, Any]]:
    """Synthesize live agent signals from SwarmLock audit stream."""
    home = Path(os.environ.get("PRISMATIC_HOME", os.path.expanduser("~")))
    candidates = [
        home / ".antigravity" / "audit" / "swarmlock_audit.jsonl",
        home / ".prismatic" / ".antigravity" / "audit" / "swarmlock_audit.jsonl",
        _state_dir() / ".antigravity" / "audit" / "swarmlock_audit.jsonl",
    ]
    signals: list[dict[str, Any]] = []
    for candidate in candidates:
        if candidate.exists():
            for rec in _tail_jsonl(candidate, max_items):
                evt_id = rec.get("id") or f"sig-lock-{rec.get('timestamp')}"
                ts = rec.get("iso_timestamp")
                if not ts and rec.get("timestamp"):
                    try:
                        ts = datetime.fromtimestamp(float(rec["timestamp"]), tz=timezone.utc).isoformat()
                    except Exception:
                        ts = utc_now()
                evt_type = rec.get("event_type", "lease")
                res = rec.get("resource", "resource")
                agent = str(rec.get("agent_id") or rec.get("holder") or "swarmlock").lower()
                intention = rec.get("intention") or rec.get("reason") or ""
                dur = rec.get("duration_seconds")
                
                msg = f"{evt_type.capitalize()} lease on {res}"
                if intention:
                    msg += f" — {intention}"
                if dur:
                    msg += f" ({dur}s)"

                signals.append({
                    "id": f"swl-{evt_id}",
                    "timestamp": ts or utc_now(),
                    "agent": agent,
                    "event_type": f"lock_{evt_type}",
                    "status": evt_type,
                    "issue_id": rec.get("task_id") or "",
                    "run_id": rec.get("lease_id") or "",
                    "source": "swarmlock",
                    "severity": "lease" if evt_type in {"acquired", "released"} else "warning",
                    "message": _redact(msg),
                    "log_path": "",
                    "transcript": "",
                    "metadata": rec,
                })
    return signals


def list_agent_signals(
    *, limit: int = 200, agent: str | None = None, include_log_tails: bool = True
) -> dict[str, Any]:
    safe_limit = max(1, min(int(limit or 200), 1000))
    agent_filter = (agent or "").strip().lower()
    
    # Collect recent items from all known signal stream files. Bounded tail
    # read per path (recent-window semantics); a filtered query scans a wider
    # but still bounded window so matches are not starved by other agents.
    per_path = min(safe_limit * 3, 3000) if not agent_filter or agent_filter == "all" else min(safe_limit * 20, 5000)  # overscan for cross-path dedupe
    items_by_id: dict[str, dict[str, Any]] = {}
    for path in _candidate_signal_paths():
        for item in _tail_jsonl(path, per_path):
            item_id = item.get("id") or f"sig-{item.get('timestamp')}-{item.get('agent')}"
            items_by_id[item_id] = item

    # Synthesize SwarmLock lease lifecycle events
    for syn in _synthesize_swarmlock_signals(per_path):
        if syn["id"] not in items_by_id:
            items_by_id[syn["id"]] = syn

    items = list(items_by_id.values())

    if agent_filter and agent_filter != "all":
        items = [
            item
            for item in items
            if str(item.get("agent") or "").lower() == agent_filter
        ]
    # Secondary key = file position so equal timestamps keep newest last-in-file first.
    items = [item for _, item in sorted(
        enumerate(items),
        key=lambda pair: (str(pair[1].get("timestamp") or ""), pair[0]),
        reverse=True,
    )]
    items = items[:safe_limit]
    if include_log_tails:
        for item in items:
            if item.get("log_path") and not item.get("transcript"):
                item["transcript"] = _tail_file(str(item.get("log_path") or ""))
    by_agent: dict[str, list[dict[str, Any]]] = {}
    counts: dict[str, int] = {}
    for item in items:
        a = str(item.get("agent") or "unknown").lower()
        by_agent.setdefault(a, []).append(item)
        counts[a] = counts.get(a, 0) + 1
    return {
        "source": "prismatic.agent_signal_stream",
        "generated_at": utc_now(),
        "count": len(items),
        "limit": safe_limit,
        "agents": sorted(by_agent),
        "counts": counts,
        "items": items,
        "by_agent": by_agent,
    }
