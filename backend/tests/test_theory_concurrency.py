"""5e concurrency: Barrier-aligned races for SharedWork coalescing, the
ContextVar matrix scope, and the strategy run queue (mirrors the checkpoint
WAL concurrency test's alignment style)."""
import threading
from math import sin

from app.indicators.theory_compute import bind_axis, packed_theory_axes, price_axis, theory_scope
from app.services.shared_work import SharedWork
from app.services.strategy_run_queue import StrategyRunManager


def _run_threads(workers):
    barrier = threading.Barrier(len(workers))
    errors = []

    def wrap(fn):
        def run():
            try:
                barrier.wait(timeout=30)
                fn()
            except Exception as exc:  # collected, asserted below
                errors.append(exc)
        return run

    threads = [threading.Thread(target=wrap(w)) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors
    assert all(not t.is_alive() for t in threads)


def test_shared_work_coalesces_concurrent_identical_keys():
    work = SharedWork("test.coalesce", max_pending=64, max_entries=64)
    calls = []
    results = [None] * 8

    def make(i):
        def fn():
            def compute():
                calls.append(1)
                threading.Event().wait(0.2)  # hold the unit open for joiners
                return {"value": 42}
            results[i] = work.run("same-key", compute, ttl_s=60)
        return fn

    _run_threads([make(i) for i in range(8)])
    assert len(calls) == 1
    assert all(r == {"value": 42} for r in results)


def test_contextvar_matrix_scopes_do_not_leak_across_threads():
    def chart(seed):
        return [{"date": str(i), "high": 20 + sin(i / 3) + seed, "low": 18 + sin(i / 3) + seed}
                for i in range(40)]

    charts = [chart(0.0), chart(10.0)]
    seen = [None, None]

    def make(i):
        def fn():
            bars = charts[i]
            with packed_theory_axes([bars]) as batch, theory_scope():
                bind_axis(bars, f"S{i}")
                axis = price_axis(bars)
                assert axis.batch is batch
                seen[i] = axis.pivots(2).tolist()
            # Independent (non-packed) computation must agree.
            from app.indicators.theory_compute import PriceAxis
            assert seen[i] == PriceAxis(bars).pivots(2).tolist()
        return fn

    _run_threads([make(0), make(1)])


def test_run_queue_concurrent_same_key_submits_once(monkeypatch):
    # The run queue's execution gate includes a memory admission check with
    # a 1 GiB floor; disable that floor for this process so the coalescing
    # behaviour is what is measured, not the sandbox's free memory.
    import app.services.heavy_job_limiter as limiter
    monkeypatch.setattr(limiter, "_HEAVY_MIN_AVAILABLE_BYTES", 0)
    manager = StrategyRunManager()
    executions = []
    handles = [None] * 6

    def job(handle):
        executions.append(1)
        handle.complete("0", {"ok": True})

    def make(i):
        def fn():
            handles[i] = manager.get_or_submit(("family", "root", "v1"), ["0"], job,
                                                reuse_completed_ms=60_000)
        return fn

    _run_threads([make(i) for i in range(6)])
    assert len({h.id for h in handles}) == 1
    import time
    deadline = time.monotonic() + 30
    snapshot = handles[0].snapshot()
    while not snapshot["done"] and time.monotonic() < deadline:
        time.sleep(0.02)
        snapshot = handles[0].snapshot()
    assert snapshot["done"] and snapshot["results"]["0"] == {"ok": True}
    assert len(executions) == 1
