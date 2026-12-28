"""Hub stall fix: bounded tail reads must not block /health (2026-12-27)."""
import asyncio
import json
import time

from prismatic import agent_signal_stream as ass


def _write(path, n, agent="kai"):
    with path.open("w") as fh:
        for i in range(n):
            fh.write(json.dumps({"id": f"sig-{i}", "timestamp": f"2026-12-27T00:{i%60:02d}:00Z",
                                 "agent": agent, "message": "x" * 200}) + "\n")


def test_tail_returns_last_items(tmp_path):
    p = tmp_path / "s.jsonl"
    _write(p, 5000)
    items = ass._tail_jsonl(p, 10)
    assert [i["id"] for i in items] == [f"sig-{i}" for i in range(4990, 5000)]


def test_tail_partial_and_bad_lines(tmp_path):
    p = tmp_path / "s.jsonl"
    p.write_text('{"id":"a","timestamp":"t1","agent":"kai"}\nnot json\n{"id":"b","timestamp":"t2","agent":"kai"}')
    assert [i["id"] for i in ass._tail_jsonl(p, 10)] == ["a", "b"]
    assert ass._tail_jsonl(tmp_path / "missing.jsonl", 10) == []


def test_list_signals_shape_dedupe_filter(tmp_path, monkeypatch):
    p = tmp_path / "s.jsonl"
    _write(p, 100)
    with p.open("a") as fh:
        fh.write(json.dumps({"id": "sig-99", "timestamp": "2026-12-27T23:59:00Z",
                             "agent": "ned", "message": "dup"}) + "\n")
    monkeypatch.setenv("PRISMATIC_AGENT_SIGNAL_STREAM_LOG", str(p))
    monkeypatch.setenv("PRISMATIC_HOME", str(tmp_path))
    monkeypatch.setenv("PRISMATIC_STATE_DIR", str(tmp_path))
    out = ass.list_agent_signals(limit=5, include_log_tails=False)
    assert out["count"] == 5 and out["limit"] == 5
    assert out["items"][0]["id"] == "sig-99"  # newest first, deduped
    ned = ass.list_agent_signals(limit=5, agent="ned", include_log_tails=False)
    assert ned["count"] == 1 and ned["items"][0]["agent"] == "ned"


def test_rotation_default_off_and_archive(tmp_path, monkeypatch):
    p = tmp_path / "s.jsonl"
    _write(p, 100)
    monkeypatch.delenv("PRISMATIC_SIGNAL_STREAM_MAX_BYTES", raising=False)
    assert ass.maybe_rotate_signal_stream(p) is None and p.exists()
    monkeypatch.setenv("PRISMATIC_SIGNAL_STREAM_MAX_BYTES", "10")
    archive = ass.maybe_rotate_signal_stream(p)
    assert archive is not None and archive.exists() and not p.exists()
    assert archive.read_text().count("\n") == 100  # preserved, not deleted


def test_health_not_blocked_by_large_stream_poll(tmp_path, monkeypatch):
    """Known-bad: old whole-file parse blocked loop; poll must stay off-loop."""
    p = tmp_path / "s.jsonl"
    _write(p, 60000)  # ~15MB synthetic stream
    monkeypatch.setenv("PRISMATIC_AGENT_SIGNAL_STREAM_LOG", str(p))
    monkeypatch.setenv("PRISMATIC_HOME", str(tmp_path))
    monkeypatch.setenv("PRISMATIC_STATE_DIR", str(tmp_path))

    async def scenario():
        async def health():
            start = time.monotonic()
            await asyncio.sleep(0)
            return time.monotonic() - start
        poll = asyncio.create_task(asyncio.to_thread(
            ass.list_agent_signals, limit=200, include_log_tails=False))
        worst = 0.0
        while not poll.done():
            worst = max(worst, await health())
            await asyncio.sleep(0.01)
        out = await poll
        return worst, out

    worst, out = asyncio.run(scenario())
    assert out["count"] == 200
    assert worst < 1.0
