"""Hermes plugin: file-access reason+hash events for kanban workers (K05).

Hooks ``pre_tool_call`` / ``post_tool_call`` for the Hermes file tools
(write_file, patch, read_file) and appends one JSONL event per edit:
op, repo-relative path, stated-or-synthesized reason, pre/post SHA-256,
task/run/profile attribution. Content is never logged, only hashes;
reasons are length-capped and secret-scanned before store; absolute
paths outside the configured root are skipped, never stored.

Default-off and fail-open: without PRISMATIC_FILE_ACCESS_EVENTS=1 every
hook is a no-op, and no hook ever blocks or raises into the worker
(pre_tool_call always returns None). Sink is JSONL at
$PRISMATIC_FILE_ACCESS_LOG (default ~/.hermes/file-access/events.jsonl)
so concurrent workers never contend on the telemetry DB; the
prismatic.file_access coverage checker reads the same event shape.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

TOOL_OPS = {"read_file": "read", "write_file": "write", "patch": "patch"}
FLAG_ENV = "PRISMATIC_FILE_ACCESS_EVENTS"
LOG_ENV = "PRISMATIC_FILE_ACCESS_LOG"
ROOT_ENV = "PRISMATIC_FILE_ACCESS_ROOT"
REASON_MAX_CHARS = 300

_SECRET_PATTERNS = [
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"sk-(?:ant-)?[A-Za-z0-9_-]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{16,}"),
]

_LOCK = threading.Lock()
_PRE_HASHES: dict[str, Optional[str]] = {}


def _enabled() -> bool:
    return os.environ.get(FLAG_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def _log_path() -> Path:
    raw = os.environ.get(LOG_ENV, "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".hermes" / "file-access" / "events.jsonl"


def _root() -> Path:
    raw = os.environ.get(ROOT_ENV, "").strip()
    return Path(raw).expanduser() if raw else Path.cwd()


def _hash_file(path: Path) -> Optional[str]:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _rel_path(raw: str) -> Optional[str]:
    """Repo-relative POSIX path, or None (skip) for outside-root paths."""
    if not raw:
        return None
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = _root() / candidate
    try:
        rel = candidate.resolve().relative_to(_root().resolve())
    except (ValueError, OSError):
        return None
    text = rel.as_posix()
    return text if text not in {"", "."} else None


def _sanitize_reason(text: str) -> tuple[str, int]:
    redactions = 0
    for pattern in _SECRET_PATTERNS:
        text, count = pattern.subn("[REDACTED]", text)
        redactions += count
    return text[:REASON_MAX_CHARS], redactions


def _path_arg(args: Any) -> str:
    if isinstance(args, dict):
        for key in ("path", "file_path", "filename", "target"):
            value = args.get(key)
            if isinstance(value, str) and value:
                return value
    return ""


def _reason_arg(args: Any, tool_name: str, task_id: str) -> tuple[str, str]:
    if isinstance(args, dict):
        for key in ("reason", "why", "purpose"):
            value = args.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip(), "stated"
    # Hermes file tools carry no reason field; label the synthesis
    # honestly instead of inventing intent.
    return f"{tool_name} task={task_id or 'unknown-task'}", "synthesized"


def _append(event: dict[str, Any]) -> None:
    path = _log_path()
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, sort_keys=True) + "\n")


def on_pre_tool_call(
    tool_name: str = "",
    args: Any = None,
    session_id: str = "",
    task_id: str = "",
    **_kw: Any,
) -> None:
    """Observer only: remember the pre-edit hash. Never blocks."""
    try:
        if not _enabled() or tool_name not in TOOL_OPS:
            return None
        rel = _rel_path(_path_arg(args or _kw.get("args")))
        if rel:
            _PRE_HASHES[f"{session_id}:{rel}"] = _hash_file(_root() / rel)
    except Exception:
        pass
    return None


def on_post_tool_call(
    tool_name: str = "",
    args: Any = None,
    session_id: str = "",
    task_id: str = "",
    **_kw: Any,
) -> None:
    """Emit one reason+hash event per file-tool call. Fail-open."""
    try:
        if not _enabled() or tool_name not in TOOL_OPS:
            return None
        args = args or _kw.get("args")
        rel = _rel_path(_path_arg(args))
        if not rel:
            return None
        reason, reason_source = _reason_arg(args, tool_name, task_id)
        clean_reason, redactions = _sanitize_reason(reason)
        profile = os.environ.get("HERMES_PROFILE", "").strip()
        if not profile:
            try:
                from hermes_cli.profiles import get_active_profile_name

                profile = get_active_profile_name() or ""
            except Exception:
                profile = ""
        profile = (
            profile or Path(os.environ.get("HERMES_HOME", "")).name or "hermes-worker"
        )
        _append(
            {
                "op": TOOL_OPS[tool_name],
                "tool": tool_name,
                "path": rel,
                "path_sha256": hashlib.sha256(rel.encode("utf-8")).hexdigest(),
                "reason": clean_reason,
                "reason_source": reason_source,
                "reason_redactions": redactions,
                "pre_hash": _PRE_HASHES.pop(f"{session_id}:{rel}", None),
                "post_hash": _hash_file(_root() / rel),
                "task_id": task_id,
                "run_id": session_id,
                "profile": profile,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
    except Exception:
        pass
    return None


def register(ctx: Any) -> None:
    """Plugin entry point (required by the Hermes plugin loader)."""
    ctx.register_hook("pre_tool_call", on_pre_tool_call)
    ctx.register_hook("post_tool_call", on_post_tool_call)
