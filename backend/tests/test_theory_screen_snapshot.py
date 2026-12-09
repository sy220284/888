from datetime import date, datetime
from types import SimpleNamespace

import polars as pl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.screener import router
from app.market_time import CN_TZ
from app.services import theory_screen_snapshot as storage, theory_screener as screen


DAY = date(2025, 1, 6)
NEXT = date(2025, 1, 7)
SETTINGS = {"asset_type": "stock", "period": "day", "price_basis": "qfq", "bi_standard": "81"}


def repo(path):
    return SimpleNamespace(store=SimpleNamespace(data_dir=path))


def result(day=DAY, version="source"):
    return {
        "as_of": day.isoformat(), "source_version": version, "settings": SETTINGS,
        "rows": [{"symbol": "600000.SH", "chan": None, "evaluable": True}, {"symbol": "000001.SZ", "chan": None, "evaluable": True}], "errors": {},
        "absent": [], "processed": 2, "total": 2, "done": True, "complete": True, "error": None,
    }


def test_published_http_reads_previous_or_exact_without_calculation(tmp_path, monkeypatch):
    r = repo(tmp_path)
    sealed = storage.publish(r, result(), validate=lambda: None)
    monkeypatch.setattr(screen, "cn_now", lambda: datetime(2025, 1, 7, 16, tzinfo=CN_TZ))
    monkeypatch.setattr(screen, "source_identity", lambda *a: "source")
    monkeypatch.setattr(screen, "analyze_market", lambda *a, **k: pytest.fail("read started scan"))
    app = FastAPI()
    app.state.repo = repo(tmp_path)  # New service instance and no queue state.
    app.include_router(router)
    with TestClient(app) as client:
        previous = client.get("/api/screener/theory-screen/published").json()
        assert previous["task_id"] == sealed["task_id"]
        assert previous["snapshot_state"] == "previous" and previous["requested_as_of"] == NEXT.isoformat()
        assert client.get("/api/screener/theory-screen/published?as_of=2025-01-07").json() is None
        exact = client.get("/api/screener/theory-screen/published?as_of=2025-01-06").json()
        assert exact["snapshot_state"] == "current"
        assert client.get(f"/api/screener/theory-screen/{sealed['task_id']}").json() == sealed
        monkeypatch.setattr(screen, "source_identity", lambda *a: "revision")
        assert client.get("/api/screener/theory-screen/published").json()["snapshot_state"] == "source_changed"


def test_failed_revision_cannot_replace_verifiable_close(tmp_path):
    r = repo(tmp_path)
    sealed = storage.publish(r, result(), validate=lambda: None)

    def reject():
        raise ValueError("行情已修订")

    with pytest.raises(ValueError, match="修订"):
        storage.publish(r, result(DAY, "new"), validate=reject)
    assert storage.latest(r, SETTINGS, DAY) == sealed
    revised = storage.publish(r, result(DAY, "new"), validate=lambda: None)
    assert revised["task_id"] != sealed["task_id"]
    assert storage.latest(r, SETTINGS, DAY) == revised
    assert storage.read_id(r, sealed["task_id"]) is None


def test_same_close_cache_does_not_read_the_universe_or_admit_work(tmp_path, monkeypatch):
    r = repo(tmp_path)
    sealed = storage.publish(r, result(), validate=lambda: None)
    monkeypatch.setattr(screen, "cn_now", lambda: datetime(2025, 1, 7, 16, tzinfo=CN_TZ))
    monkeypatch.setattr(screen, "source_identity", lambda *a: "source")
    assert screen.submit(r, screen.TheoryScreenRequest(as_of=DAY), lambda: pytest.fail("submitted task")) == {
        key: sealed[key] for key in ("task_id", "as_of", "total")
    }


def test_failed_or_incomplete_universe_is_never_published(tmp_path):
    r = repo(tmp_path)
    with pytest.raises(ValueError, match="完整"):
        storage.publish(r, {**result(), "total": 3}, validate=lambda: None)
    with pytest.raises(ValueError, match="完整"):
        storage.publish(r, {**result(), "errors": {"600000.SH": "duplicate"}}, validate=lambda: None)
    assert storage.latest(r, SETTINGS, DAY) is None


@pytest.mark.parametrize("failed", [0, 1, 2])
def test_scan_only_seals_full_success_and_failed_or_partial_jobs_retry(tmp_path, monkeypatch, failed):
    r = repo(tmp_path)
    versions = ["source"]
    r.get_backtest_raw_daily = lambda *a, **k: pl.DataFrame({"symbol": ["600000.SH", "000001.SZ"]})
    monkeypatch.setattr(screen, "cn_now", lambda: datetime(2025, 1, 7, 16, tzinfo=CN_TZ))
    monkeypatch.setattr(screen, "source_identity", lambda *a: versions[-1])
    previous = storage.publish(r, result(DAY, "source"), validate=lambda: None)
    tasks = {}

    def capture(key, ids, job, **kwargs):
        assert kwargs["reuse_completed_ms"] == 0
        task_id = f"task-{len(tasks)}"
        view = {"done": False, "error": None, "results": {}}
        tasks[task_id] = view

        class Handle:
            id = task_id
            def set_progress(self, processed, total): view["progress"] = {"processed": processed, "total": total}
            def cancel_requested(self): return False
            def publish_verified(self, chunks, *, persist):
                persist()
                view["results"] = chunks
            def fail(self, message, **_):
                view["error"] = message

        handle = Handle()
        job(handle)
        view["done"] = True
        return handle

    def analyze(repo, symbols, periods, now, cutoff, *, on_error, **kwargs):
        assert storage.latest(r, SETTINGS, cutoff) == previous
        for i, symbol in enumerate(symbols):
            if i < failed:
                on_error(symbol, "缺档")
            else:
                yield symbol, "day", {"symbol": symbol, "period": "day", "evaluable": True}

    monkeypatch.setattr(screen.strategy_run_queue.MANAGER, "get_or_submit", capture)
    monkeypatch.setattr(screen, "screen_row", lambda payload, cutoff: payload)
    monkeypatch.setattr(screen, "analyze_market", analyze)
    monkeypatch.setattr(screen.strategy_run_queue.MANAGER, "scoped_snapshot", lambda task_id, _: tasks[task_id])
    req = screen.TheoryScreenRequest(as_of=NEXT)
    first = screen.submit(r, req, None)
    view = screen.result(r, first["task_id"])
    assert view["done"] and view["complete"] is (failed == 0)
    assert len(view["rows"]) == 2-failed and len(view["errors"]) == failed
    assert bool(view["error"]) is (failed == 2)
    if failed:
        assert storage.latest(r, SETTINGS, NEXT) == previous
        assert screen.submit(r, req, None)["task_id"] != first["task_id"]
    else:
        published = storage.latest(r, SETTINGS, NEXT)
        assert not published["errors"] and len(published["rows"]) == 2
        assert screen.submit(r, req, None)["task_id"] == published["task_id"]


def test_legacy_failed_publication_does_not_hide_previous_complete_close(tmp_path):
    import json
    import sqlite3
    import zlib
    from hashlib import sha256

    r = repo(tmp_path)
    previous = storage.publish(r, result(DAY), validate=lambda: None)
    raw_id = "theory-snapshot-" + "1" * 64
    invalid = {**result(NEXT), "snapshot_schema": 1, "task_id": raw_id,
               "rows": [], "errors": {"600000.SH": "失败", "000001.SZ": "失败"}}
    encoded = json.dumps(invalid).encode()
    with sqlite3.connect(storage._path(r)) as con:
        con.execute("INSERT INTO snapshots VALUES(?, ?, ?, ?, ?)",
                    ("stock/day/qfq/81", NEXT.isoformat(), raw_id, sha256(encoded).hexdigest(), zlib.compress(encoded)))
    assert storage.read_id(r, raw_id) is None
    assert storage.latest(r, SETTINGS, NEXT, exact=True) is None
    assert storage.latest(r, SETTINGS, NEXT) == previous


def test_snapshot_and_ledger_share_one_transaction(tmp_path, monkeypatch):
    from app.services import theory_forward_ledger as ledger
    r = repo(tmp_path)
    previous = storage.publish(r, result(), validate=lambda: None)
    def fail(db, *args, **kwargs):
        ledger._schema(db)
        raise ValueError("registration failed")
    monkeypatch.setattr(ledger, "register_in_transaction", fail)
    with pytest.raises(ValueError, match="registration failed"):
        storage.publish(r, result(NEXT), validate=lambda: None, ledger_observations=[], observed_on=NEXT)
    assert storage.latest(r, SETTINGS, NEXT) == previous


def test_corrupt_snapshot_reports_actionable_error(tmp_path):
    r = repo(tmp_path)
    storage._path(r).write_bytes(b"broken data")
    with pytest.raises(storage.SnapshotCorrupt, match="损坏"):
        storage.latest(r, SETTINGS, DAY)


@pytest.mark.parametrize("version", [1, 2])
def test_even_successful_legacy_snapshot_cannot_supply_current_signals(tmp_path, version):
    import json
    import sqlite3
    import zlib
    from hashlib import sha256

    r = repo(tmp_path)
    previous = storage.publish(r, result(DAY), validate=lambda: None)
    raw_id = "theory-snapshot-" + "2" * 64
    old = {**result(NEXT), "snapshot_schema": version, "task_id": raw_id,
           "rows": [{"symbol": "600000.SH", "chan": 1}, {"symbol": "000001.SZ", "chan": 1}]}
    encoded = json.dumps(old).encode()
    with sqlite3.connect(storage._path(r)) as con:
        con.execute("INSERT INTO snapshots VALUES(?, ?, ?, ?, ?)",
                    ("stock/day/qfq/81", NEXT.isoformat(), raw_id, sha256(encoded).hexdigest(), zlib.compress(encoded)))
    assert storage.read_id(r, raw_id) is None
    assert storage.latest(r, SETTINGS, NEXT, exact=True) is None
    assert storage.latest(r, SETTINGS, NEXT) == previous


@pytest.mark.parametrize("row", [{"symbol": "600000.SH", "chan": 1},
                                 {"symbol": "600000.SH", "evaluable": False, "chan": 1}])
def test_snapshot_rejects_unadmitted_direction(tmp_path, row):
    payload = result()
    payload["rows"][0] = row
    with pytest.raises(storage.SnapshotCorrupt):
        storage.publish(repo(tmp_path), payload, validate=lambda: None)
