"""K05 Phase 1 wiring tests: coverage checker, CLI emitter, Hermes plugin."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from prismatic.attribution import Attribution
from prismatic.file_access import emit_file_access
from prismatic.telemetry import TelemetryCollector

REPO = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
ATTR = Attribution(task_id="t_1", run_id="run-1", profile="muse")


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


checker = _load(
    "check_file_access_coverage", REPO / "scripts" / "check_file_access_coverage.py"
)
plugin = _load(
    "hermes_plugin_file_access",
    REPO / "prismatic" / "shipped_plugins" / "hermes-plugin-file-access" / "__init__.py",
)


# ── coverage checker ────────────────────────────────────────────────


def test_checker_partial_fixture(tmp_path):
    (tmp_path / "present.txt").write_text("EMITTER here", encoding="utf-8")
    routes = json.loads(
        (FIXTURES / "file_access_routes_partial.json").read_text(encoding="utf-8")
    )
    report = checker.check_routes(tmp_path, routes)
    assert report["wired"] == 1
    assert report["total"] == 3
    assert report["coverage_pct"] == 33.3
    assert report["gaps"] == ["missing_route", "bypass_route"]


def test_checker_marker_missing_is_gap(tmp_path):
    (tmp_path / "present.txt").write_text("no marker", encoding="utf-8")
    routes = json.loads(
        (FIXTURES / "file_access_routes_partial.json").read_text(encoding="utf-8")
    )
    report = checker.check_routes(tmp_path, routes)
    assert report["wired"] == 0
    assert "missing markers" in report["routes"][0]["evidence"]


def test_checker_malformed_registry_exit_2(tmp_path):
    rc = checker.main(
        [
            "--root",
            str(tmp_path),
            "--registry",
            str(FIXTURES / "file_access_routes_malformed.json"),
        ]
    )
    assert rc == 2


def test_checker_builtin_registry_denominator():
    report = checker.check_routes(REPO, checker.ROUTES)
    assert report["total"] == 8
    families = {r["family"] for r in report["routes"]}
    assert families == {"kanban workers", "muse subagents", "cron jobs", "scripts"}
    # Bypass routes are named gaps in Phase 1, never counted wired.
    for gap in ("kanban_shell_writes", "muse_exec_writes", "github_api_writes"):
        assert gap in report["gaps"]


# ── emit_file_access helper ─────────────────────────────────────────


@pytest.fixture()
def collector(tmp_path):
    db_path = str(tmp_path / "telemetry.db")
    c = TelemetryCollector(db_path=db_path)
    yield c, db_path
    c._running = False


def _rows(db_path, timeout=3.0):
    deadline = time.monotonic() + timeout
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        while time.monotonic() < deadline:
            rows = conn.execute("SELECT * FROM telemetry_file_access").fetchall()
            if rows:
                return [dict(r) for r in rows]
            time.sleep(0.05)
        return []
    finally:
        conn.close()


def test_emit_helper_default_off(collector, monkeypatch):
    c, db_path = collector
    monkeypatch.delenv("PRISMATIC_FILE_ACCESS_EVENTS", raising=False)
    assert not emit_file_access(
        path="docs/x.md",
        reason="t_1 edit",
        attribution=ATTR,
        post_content="v1",
        collector=c,
    )
    assert _rows(db_path, timeout=0.3) == []


def test_emit_helper_enabled_records_hash(collector):
    c, db_path = collector
    assert emit_file_access(
        path="docs/x.md",
        reason="t_1 edit",
        attribution=ATTR,
        pre_content="v0",
        post_content="v1",
        collector=c,
        enabled=True,
    )
    rows = _rows(db_path)
    assert len(rows) == 1
    assert rows[0]["post_hash"] == hashlib.sha256(b"v1").hexdigest()
    assert rows[0]["pre_hash"] == hashlib.sha256(b"v0").hexdigest()
    assert rows[0]["reason"] == "t_1 edit"


def test_emit_helper_unsafe_path_fail_open(collector):
    c, _ = collector
    assert not emit_file_access(
        path="/etc/passwd",
        reason="x",
        attribution=ATTR,
        post_content="v1",
        collector=c,
        enabled=True,
    )


# ── CLI emitter ─────────────────────────────────────────────────────


def test_cli_disabled_by_default(tmp_path):
    target = tmp_path / "note.md"
    target.write_text("hello", encoding="utf-8")
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO / "scripts" / "file_access_emit.py"),
            "--path",
            str(target),
            "--reason",
            "t_1 note",
            "--repo-root",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert proc.returncode == 0
    assert "disabled" in proc.stdout


def test_cli_enabled_emits(tmp_path):
    target = tmp_path / "note.md"
    target.write_text("hello", encoding="utf-8")
    db_path = tmp_path / "telemetry.db"
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO / "scripts" / "file_access_emit.py"),
            "--path",
            str(target),
            "--reason",
            "cron nightly report",
            "--profile",
            "cron",
            "--task",
            "nightly",
            "--repo-root",
            str(tmp_path),
            "--db",
            str(db_path),
            "--enable",
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "emitted" in proc.stdout
    rows = _rows(str(db_path))
    assert len(rows) == 1
    assert rows[0]["profile"] == "cron"
    assert rows[0]["post_hash"] == hashlib.sha256(b"hello").hexdigest()


# ── Hermes plugin hooks ─────────────────────────────────────────────


@pytest.fixture()
def plugin_env(tmp_path, monkeypatch):
    log = tmp_path / "events.jsonl"
    monkeypatch.setenv("PRISMATIC_FILE_ACCESS_EVENTS", "1")
    monkeypatch.setenv("PRISMATIC_FILE_ACCESS_LOG", str(log))
    monkeypatch.setenv("PRISMATIC_FILE_ACCESS_ROOT", str(tmp_path))
    monkeypatch.setenv("HERMES_PROFILE", "kai")
    return tmp_path, log


def test_plugin_write_event(plugin_env):
    root, log = plugin_env
    target = root / "deliverable.md"
    target.write_text("v0", encoding="utf-8")
    assert (
        plugin.on_pre_tool_call(
            tool_name="write_file",
            args={"path": str(target)},
            session_id="s1",
            task_id="t_9",
        )
        is None
    )
    target.write_text("v1", encoding="utf-8")
    plugin.on_post_tool_call(
        tool_name="write_file",
        args={"path": str(target)},
        session_id="s1",
        task_id="t_9",
    )
    events = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(events) == 1
    event = events[0]
    assert event["op"] == "write"
    assert event["path"] == "deliverable.md"
    assert event["pre_hash"] == hashlib.sha256(b"v0").hexdigest()
    assert event["post_hash"] == hashlib.sha256(b"v1").hexdigest()
    assert event["profile"] == "kai"
    assert event["reason_source"] == "synthesized"
    assert "v1" not in log.read_text()  # content never logged


def test_plugin_default_off(plugin_env, monkeypatch):
    root, log = plugin_env
    monkeypatch.delenv("PRISMATIC_FILE_ACCESS_EVENTS")
    target = root / "x.md"
    target.write_text("v1", encoding="utf-8")
    plugin.on_post_tool_call(
        tool_name="write_file",
        args={"path": str(target)},
        session_id="s1",
        task_id="t_9",
    )
    assert not log.exists()


def test_plugin_outside_root_skipped(plugin_env, tmp_path):
    _, log = plugin_env
    plugin.on_post_tool_call(
        tool_name="write_file",
        args={"path": "/etc/hostname"},
        session_id="s1",
        task_id="t_9",
    )
    assert not log.exists()


def test_plugin_secret_reason_redacted(plugin_env):
    root, log = plugin_env
    target = root / "x.md"
    target.write_text("v1", encoding="utf-8")
    plugin.on_post_tool_call(
        tool_name="patch",
        args={"path": str(target), "reason": "use ghp_" + "A" * 36},
        session_id="s1",
        task_id="t_9",
    )
    text = log.read_text()
    assert "ghp_" not in text
    event = json.loads(text.splitlines()[0])
    assert event["reason_source"] == "stated"
    assert event["reason_redactions"] >= 1


def test_plugin_register_hooks():
    registered = {}

    class Ctx:
        def register_hook(self, name, fn):
            registered[name] = fn

    plugin.register(Ctx())
    assert set(registered) == {"pre_tool_call", "post_tool_call"}
