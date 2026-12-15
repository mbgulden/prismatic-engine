"""File-access reason+hash events (K05).

Audited file-tool access only -- never a claim about all writes. A write
that bypasses the file tools (e.g. a shell redirect) shows up as an
unmatched deliverable hash in :func:`coverage_gaps`.

Invariants: content is never logged, only sha256 hashes; reasons are
length-capped and secret-scanned before store; only repo-relative paths
are emitted (absolute paths never leave this module); one attribution
triple per event (prismatic.attribution); canonical JSON hashing
(prismatic.canonical); default-off / advisory -- with the flag off,
builders return ``None`` and nothing is stored. No pollers.
"""

from __future__ import annotations

import hashlib
import os
import posixpath
import re
from pathlib import Path
from typing import Any, Iterable, Mapping

from prismatic.attribution import Attribution
from prismatic.canonical import payload_hash

OPS = frozenset({"read", "write", "patch", "delete"})

TOOL_OPS = {
    "read_file": "read",
    "write_file": "write",
    "patch": "patch",
    "delete": "delete",
}

REASON_MAX_CHARS = 300
FLAG_ENV = "PRISMATIC_FILE_ACCESS_EVENTS"
REDACTED = "[REDACTED]"

_HASH_RE = re.compile(r"^[0-9a-fA-F]{64}$")

# Token-shaped substrings, redacted (or rejected in strict mode) before
# store. Ordered most-specific first.
_SECRET_PATTERNS = [
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"sk-(?:ant-)?[A-Za-z0-9_-]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(r"\b[0-9a-fA-F]{40,}\b"),  # long hex run
    re.compile(r"\b[A-Za-z0-9+/]{40,}={0,2}\b"),  # long base64-ish run
]


class FileAccessError(ValueError):
    """Raised when a file-access event cannot be built safely."""


def file_access_enabled(env: Mapping[str, str] | None = None) -> bool:
    """Default-off feature flag; only an explicit truthy value enables."""
    source = os.environ if env is None else env
    return source.get(FLAG_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def hash_content(content: bytes | str) -> str:
    """sha256 hex of content. The content itself is never stored."""
    data = content.encode("utf-8") if isinstance(content, str) else content
    return hashlib.sha256(data).hexdigest()


def sanitize_reason(reason: str | None, *, strict: bool = False) -> tuple[str, int]:
    """Cap + secret-scan a reason. Returns (clean_reason, redactions).

    Strict mode rejects a token-shaped reason outright instead of
    redacting it, and requires a non-empty reason.
    """
    text = (reason or "").strip()
    if strict and not text:
        raise FileAccessError("reason is required in strict mode")
    redactions = 0
    for pattern in _SECRET_PATTERNS:
        text, count = pattern.subn(REDACTED, text)
        redactions += count
    if strict and redactions:
        raise FileAccessError(
            f"reason contains {redactions} token-shaped value(s); rejected"
        )
    return text[:REASON_MAX_CHARS], redactions


def normalize_repo_path(
    path: str, repo_root: str | os.PathLike[str] | None = None
) -> str:
    """Return a repo-relative POSIX path, or raise FileAccessError.

    Absolute inputs are relativized against ``repo_root`` when they fall
    inside it and rejected otherwise -- an absolute path is never
    returned, emitted, or stored.
    """
    if not path or "\x00" in path:
        raise FileAccessError("path is empty or invalid")
    candidate = Path(path)
    if candidate.is_absolute():
        if repo_root is None:
            raise FileAccessError("absolute path without repo_root rejected")
        try:
            candidate = candidate.resolve().relative_to(Path(repo_root).resolve())
        except ValueError:
            raise FileAccessError("absolute path outside repo_root rejected") from None
    rel = posixpath.normpath(candidate.as_posix())
    if rel in {"", "."} or rel == ".." or rel.startswith("../"):
        raise FileAccessError(f"path escapes the repo: {path!r}")
    if posixpath.isabs(rel):
        raise FileAccessError("absolute path rejected")
    return rel


def _clean_hash(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    if not _HASH_RE.match(value):
        raise FileAccessError(f"{field} must be a sha256 hex digest")
    return value.lower()


def build_file_access_event(
    *,
    tool_name: str | None = None,
    op: str | None = None,
    path: str,
    reason: str | None = None,
    attribution: Attribution | None = None,
    repo_root: str | os.PathLike[str] | None = None,
    pre_hash: str | None = None,
    post_hash: str | None = None,
    strict: bool = False,
    enabled: bool | None = None,
) -> dict[str, Any] | None:
    """Build one file-access event, or ``None`` when the flag is off.

    Exactly one of ``tool_name`` (mapped via TOOL_OPS; unknown tools are
    rejected, not guessed) or ``op`` identifies the operation.
    """
    if enabled is None:
        enabled = file_access_enabled()
    if not enabled:
        return None
    if tool_name is not None:
        if tool_name not in TOOL_OPS:
            raise FileAccessError(f"unknown file tool: {tool_name!r}")
        resolved_op = TOOL_OPS[tool_name]
        if op is not None and op != resolved_op:
            raise FileAccessError(f"op {op!r} conflicts with tool {tool_name!r}")
    elif op in OPS:
        resolved_op = op
    else:
        raise FileAccessError(f"unknown op: {op!r}")

    rel_path = normalize_repo_path(path, repo_root)
    clean_reason, redactions = sanitize_reason(reason, strict=strict)
    attr = attribution or Attribution()
    if strict:
        attr.validate(strict=True)

    event: dict[str, Any] = {
        "op": resolved_op,
        "tool": tool_name or "",
        "path": rel_path,
        "path_sha256": hashlib.sha256(rel_path.encode("utf-8")).hexdigest(),
        "reason": clean_reason,
        "reason_redactions": redactions,
        "pre_hash": _clean_hash(pre_hash, "pre_hash"),
        "post_hash": _clean_hash(post_hash, "post_hash"),
        "task_id": attr.task_id,
        "run_id": attr.run_id,
        "profile": attr.profile,
        "attribution": attr.as_dict(),
    }
    event["event_hash"] = payload_hash(
        {k: v for k, v in event.items() if k != "attribution"}
    )
    return event


def pre_tool_call(**kwargs: Any) -> dict[str, Any] | None:
    """Pre-hook entry point the Hermes fork plugin calls (intent event)."""
    kwargs.pop("post_hash", None)
    return build_file_access_event(**kwargs)


def post_tool_call(**kwargs: Any) -> dict[str, Any] | None:
    """Post-hook entry point; carries the post-write content hash."""
    return build_file_access_event(**kwargs)


def coverage_gaps(
    run_receipts: Iterable[Mapping[str, Any] | str],
    stored_post_hashes: Iterable[str],
) -> dict[str, Any]:
    """Flag deliverables no stored file-access post-hash accounts for.

    A shell-redirect write bypasses the file tools, so its deliverable
    hash matches nothing stored and lands in ``unmatched_hashes``.
    """
    stored = {h.lower() for h in stored_post_hashes if h}
    total = 0
    unmatched: list[str] = []
    for receipt in run_receipts:
        if isinstance(receipt, str):
            digest = receipt
        else:
            digest = (
                receipt.get("deliverable_hash")
                or receipt.get("post_hash")
                or receipt.get("hash")
                or ""
            )
        if not digest:
            continue
        total += 1
        if str(digest).lower() not in stored:
            unmatched.append(str(digest).lower())
    return {
        "total": total,
        "matched": total - len(unmatched),
        "unmatched": len(unmatched),
        "unmatched_hashes": unmatched,
    }


def emit_file_access(
    *,
    path: str,
    reason: str | None = None,
    tool_name: str | None = None,
    op: str | None = None,
    attribution: Attribution | None = None,
    repo_root: str | os.PathLike[str] | None = None,
    pre_content: bytes | str | None = None,
    post_content: bytes | str | None = None,
    pre_hash: str | None = None,
    post_hash: str | None = None,
    collector: Any | None = None,
    enabled: bool | None = None,
) -> bool:
    """Build + record one event. Fail-open, default-off (Phase 1 wiring).

    The callable route for scripts, cron jobs, and muse subagents
    (which have no tool-hook API): call after an edit with the reason
    and either the post content or its hash. Returns True only when an
    event was queued; flag off, unsafe path, or any error returns
    False and never raises into the caller.
    """
    try:
        if pre_hash is None and pre_content is not None:
            pre_hash = hash_content(pre_content)
        if post_hash is None and post_content is not None:
            post_hash = hash_content(post_content)
        event = build_file_access_event(
            tool_name=tool_name,
            op=op or ("write" if tool_name is None else None),
            path=path,
            reason=reason,
            attribution=attribution,
            repo_root=repo_root,
            pre_hash=pre_hash,
            post_hash=post_hash,
            enabled=enabled,
        )
        if event is None:
            return False
        if collector is None:
            from prismatic.telemetry import TelemetryCollector

            collector = TelemetryCollector()
        return bool(collector.record_file_access(event, enabled=True))
    except Exception:
        return False
