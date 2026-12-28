"""Hub stall fix 2: durable writes on emit must not block /health (2026-12-27).

Known-bad: gateway_emit_signal synchronously appended the signal and wrote
the hypervisor ledger (SQLite synchronous=FULL fsync) on the event loop.
Under IO pressure the loop stalled 2-27s (jbd2_log_wait_commit), so /health
queued behind fsyncs. The writes now run via asyncio.to_thread.
"""
import asyncio
import time

from prismatic.gateway import server


def test_slow_ledger_write_does_not_block_loop(tmp_path, monkeypatch):
    monkeypatch.setenv("PRISMATIC_AGENT_SIGNAL_STREAM_LOG", str(tmp_path / "s.jsonl"))
    monkeypatch.setenv("PRISMATIC_STATE_DIR", str(tmp_path))

    class SlowLedger:
        def record_event(self, **kwargs):
            time.sleep(1.5)  # fsync-under-IO-pressure stand-in
            return None

    monkeypatch.setattr(
        "prismatic.hypervisor.ledger.get_hypervisor_ledger", lambda: SlowLedger()
    )

    async def scenario():
        emit = asyncio.create_task(
            server.gateway_emit_signal(
                {"agent": "kai", "event_type": "test", "message": "offloop"}
            )
        )
        worst = 0.0
        while not emit.done():
            start = time.monotonic()
            await asyncio.sleep(0.01)
            worst = max(worst, time.monotonic() - start)
        return worst, await emit

    worst, out = asyncio.run(scenario())
    assert out["ok"] is True
    assert worst < 0.5, f"event loop blocked {worst:.2f}s during emit"


def test_worker_routes_offloop():
    import inspect

    from prismatic.gateway.routes import worker

    src = inspect.getsource(worker)
    assert src.count("await asyncio.to_thread(mgr.") == 9
    assert "= mgr." not in src
