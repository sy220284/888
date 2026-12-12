"""Durable shared theory states: roundtrip, capacity and exact resume."""
import json
import sqlite3
import zlib
from contextlib import closing
from datetime import date, timedelta
from hashlib import sha256
from math import sin
from types import SimpleNamespace

import pytest

from app.indicators import gann
from app.services import theory_checkpoints as store


def test_checkpoint_codec_exact_and_bounded(monkeypatch):
    state = {"signature": [[str(i), i, i - 1, None] for i in range(200)], "result": {"turns": [1, 2]}}
    raw = json.dumps(state).encode()
    blob = zlib.compress(raw)
    assert store._decode_checkpoint(blob, sha256(raw).hexdigest()) == state
    with pytest.raises(ValueError, match="checksum"):
        store._decode_checkpoint(blob, "0" * 64)
    with pytest.raises(ValueError, match="stream"):
        store._decode_checkpoint(blob + b"junk", sha256(raw).hexdigest())
    monkeypatch.setattr(store, "_MAX_RAW", 50)
    with pytest.raises(ValueError, match="stream"):
        store._decode_checkpoint(blob, sha256(raw).hexdigest())


def test_checkpoint_store_counts_compressed_bytes_and_evicts(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "_MAX_COUNT", 2)
    state = {"values": [100] * 1000}
    for key in ("a", "b", "c"):
        store._write_checkpoint(tmp_path, key, state)
    assert store._read_checkpoint(tmp_path, "a") == {}
    assert store._read_checkpoint(tmp_path, "b") == state
    with closing(store._open(tmp_path)) as conn:
        assert conn.execute("SELECT count(*) FROM checkpoints").fetchone() == (2,)
        assert conn.execute("SELECT sum(length(data)) FROM checkpoints").fetchone()[0] == conn.execute(
            "SELECT bytes FROM theory_cache_budget WHERE name='checkpoints'").fetchone()[0]
        assert conn.execute("SELECT typeof(data) FROM checkpoints LIMIT 1").fetchone() == ("blob",)


@pytest.mark.parametrize("reversal", [1, 3])
def test_gann_persistent_resume_revision_and_result_isolation(tmp_path, monkeypatch, reversal):
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    bars = [{"date": (date(2025, 1, 1) + timedelta(days=i)).isoformat(),
             "high": 20 + sin(i / 4) + i % 3, "low": 18 + sin(i / 4) - i % 2}
            for i in range(100)]
    identity = ("600000.SH", "day", "raw", False)
    original = gann.gann_swing_indicator
    orders = {bars[17]["date"]: "high_then_low"}
    initial = store.cached_gann_swing(bars[:80], reversal, identity, orders, repo=repo)
    assert initial == original(bars[:80], reversal, orders)
    initial["turns"].clear()
    with store._SWING_LOCK:
        store._SWINGS.clear()
    resumed = []
    def spy(*args, **kwargs):
        state = kwargs.get("checkpoint")
        resumed.append(bool(state and state.get("signature")))
        return original(*args, **kwargs)
    monkeypatch.setattr(gann, "gann_swing_indicator", spy)
    assert store.cached_gann_swing(bars, reversal, identity, orders, repo=repo) == original(bars, reversal, orders)
    assert resumed == [True]
    revised = [dict(row) for row in bars]
    revised[5]["high"] += 1
    assert store.cached_gann_swing(revised, reversal, identity, orders, repo=repo) == original(revised, reversal, orders)
    assert store.cached_gann_swing(revised[1:], reversal, identity, orders, repo=repo) == original(revised[1:], reversal, orders)


def test_shared_batch_commits_structure_and_state_in_one_transaction(tmp_path, monkeypatch):
    from app.services import theory_structure_store as structures

    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(structures, "code_version", lambda: "batch-writes")
    original = store._persist_cache_rows
    batches = []
    def counted(root, pending, limits, touches):
        batches.append((len(pending), set(limits)))
        return original(root, pending, limits, touches)
    monkeypatch.setattr(store, "_persist_cache_rows", counted)
    with structures.structure_cache_session(repo), store.cache_write_batch(repo):
        for i in range(6):
            key = f"state-{i}"
            store._write_checkpoint(tmp_path, key, {"i": i})
            assert store._read_checkpoint(tmp_path, key) == {"i": i}
            assert structures.cached_structure(repo, key, lambda: {"i": i}) == {"i": i}
            assert structures.read_structure(repo, key) == {"i": i}
        assert not batches
        with closing(store._open(tmp_path)) as conn:
            assert conn.execute("SELECT count(*) FROM checkpoints").fetchone() == (0,)
            assert conn.execute("SELECT count(*) FROM structures").fetchone() == (0,)
    assert batches == [(12, {"checkpoints", "structures"})]
    for i in range(6):
        assert store._read_checkpoint(tmp_path, f"state-{i}") == {"i": i}
        assert structures.read_structure(repo, f"state-{i}") == {"i": i}


def test_batch_write_bounds_and_failed_scope_discard_uncommitted_rows(tmp_path, monkeypatch):
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(store, "_BATCH_MAX_ROWS", 2)
    with pytest.raises(RuntimeError, match="abort"):
        with store.cache_write_batch(repo):
            store._write_checkpoint(tmp_path, "a", {"i":1})
            store._write_checkpoint(tmp_path, "b", {"i":2})
            store._write_checkpoint(tmp_path, "c", {"i":3})
            raise RuntimeError("abort")
    assert store._read_checkpoint(tmp_path, "a") == {"i":1}
    assert store._read_checkpoint(tmp_path, "b") == {"i":2}
    assert store._read_checkpoint(tmp_path, "c") == {}


def test_worker_reuses_reader_and_observes_committed_state(tmp_path, monkeypatch):
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    store._write_checkpoint(tmp_path, "first", {"value": 1})
    store._write_checkpoint(tmp_path, "second", {"value": 2})
    original = store._open
    opened = []

    def counted(root):
        conn = original(root)
        opened.append(conn)
        return conn

    monkeypatch.setattr(store, "_open", counted)
    with store.cache_write_batch(repo):
        assert store._read_checkpoint(tmp_path, "first") == {"value": 1}
        assert store._read_checkpoint(tmp_path, "second") == {"value": 2}
        assert len(opened) == 1
        with closing(original(tmp_path)) as conn, conn:
            conn.execute("DELETE FROM checkpoints WHERE key='second'")
        assert store._read_checkpoint(tmp_path, "second") == {}
    with pytest.raises(sqlite3.ProgrammingError):
        opened[0].execute("SELECT 1")


def test_market_working_set_fits_checkpoint_budget(tmp_path):
    # Simulate measured 50 KiB compressed states for 6,000 securities,
    # three periods and three families without allocating gigabytes to test.
    import time

    size = 50 * 1024
    rows = {("checkpoints", str(i)): (str(i), b"", "", time.time_ns(), size)
            for i in range(6000 * 3 * 3)}
    store._persist_cache_rows(tmp_path, rows,
                              {"checkpoints": (store._MAX_COUNT, store._MAX_BYTES)}, ())
    with closing(store._open(tmp_path)) as conn:
        assert conn.execute("SELECT count(*) FROM checkpoints").fetchone() == (len(rows),)
        assert conn.execute("SELECT entries,bytes FROM theory_cache_budget WHERE name='checkpoints'").fetchone() == (
            len(rows), len(rows) * size)


def test_panel_waits_for_concurrent_writer_without_losing_batch(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    entered = Event()
    def write():
        with store.cache_write_batch(SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))):
            store._write_checkpoint(tmp_path, "contended", {"ok": True})
            entered.set()

    with ThreadPoolExecutor(max_workers=1) as pool, closing(store._open(tmp_path)) as other:
        other.execute("BEGIN IMMEDIATE")
        future = pool.submit(write)
        assert entered.wait(5)
        # Previously the batch was discarded after the 500 ms reader timeout.
        from time import sleep
        sleep(0.65)
        other.commit()
        future.result(timeout=5)
    assert store._read_checkpoint(tmp_path, "contended") == {"ok": True}


@pytest.mark.parametrize("screen_only", [True, False])
def test_single_chart_groups_its_writes_and_only_detail_persists_search_cells(tmp_path, monkeypatch, screen_only):
    from app.services import three_theories as service
    from tests.test_three_theories import NOW, Repo

    repo = Repo()
    repo.store = SimpleNamespace(data_dir=tmp_path)
    writes = []
    persist = store._persist_cache_rows

    def counted(root, pending, *args, **kwargs):
        writes.append(list(pending))
        return persist(root, pending, *args, **kwargs)

    monkeypatch.setattr(store, "_persist_cache_rows", counted)
    service._ANALYSIS_WORK.clear()
    service._CHART_WORK.clear()
    service._F1_WORK.clear()
    try:
        service._analyze_three_theories(repo, "600000.SH", "day", NOW, screen_only=screen_only)
        assert len(writes) == 1
        assert {name for name, key in writes[0]} == {"structures", "checkpoints"}
        assert any("elliott-proof-v1" in key for name, key in writes[0]) == (not screen_only)
    finally:
        service._ANALYSIS_WORK.clear()
        service._CHART_WORK.clear()
        service._F1_WORK.clear()
