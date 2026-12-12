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
        "rows": [{"symbol": "600000.SH", "chan": None}, {"symbol": "000001.SZ", "chan": None}], "errors": {},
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
                yield symbol, "day", {"symbol": symbol, "period": "day"}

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


def test_universe_separates_absence_suspension_future_listing_and_historical_scope(tmp_path, monkeypatch):
    r = repo(tmp_path)
    monkeypatch.setattr(screen, "cn_now", lambda: datetime(2025, 1, 7, 16, tzinfo=CN_TZ))
    r.get_instruments_asset = lambda asset: pl.DataFrame({
        "symbol": ["600000.SH", "000001.SZ", "000002.SZ", "000003.SZ"],
        "listing_date": [DAY, DAY, date(2025, 1, 8), DAY]})
    r.get_daily_nontrading_evidence_batch = lambda *args: {"000001.SZ": {NEXT: {"reason": "zero"}}}
    assert screen._audit_universe(r, "stock", NEXT, ["600000.SH"]) == (
        ["000003.SZ"], {"listed": 3, "nontrading": ["000001.SZ"]})
    assert screen._audit_universe(r, "stock", DAY, ["600000.SH"]) == (
        [], {"listed": None, "nontrading": []})
    storage.publish(r, result(NEXT), validate=lambda: None)
    monkeypatch.setattr(screen, "source_identity", lambda *args: "source")
    assert screen.published(r, screen.TheoryScreenRequest(as_of=NEXT))["snapshot_state"] == "source_changed"


def test_full_and_explicit_universe_never_share_a_publication_handle(tmp_path, monkeypatch):
    r = repo(tmp_path)
    keys = []
    r.get_backtest_raw_daily = lambda *a, **k: pl.DataFrame({"symbol": ["600000.SH"]})
    monkeypatch.setattr(screen, "source_identity", lambda *args: "source")
    def capture(key, *args, **kwargs):
        keys.append(key)
        return SimpleNamespace(id=str(len(keys)))
    monkeypatch.setattr(screen.strategy_run_queue.MANAGER, "get_or_submit", capture)
    for symbols in (None, ["600000.SH"], None):
        screen.submit(r, screen.TheoryScreenRequest(as_of=NEXT, symbols=symbols), None)
    assert keys[0] == keys[2] != keys[1]


def test_overview_replaces_and_validates_projection_without_full_payload(tmp_path, monkeypatch):
    import sqlite3
    r = repo(tmp_path)
    for version in ("a", "b"):
        data = result(version=version)
        data["rows"][0].update(latest_bar=DAY.isoformat(), chan=1, chart_proof={"large": ["x"]*500})
        storage.publish(r, data, validate=lambda: None)
    monkeypatch.setattr(screen, "source_identity", lambda *a: "b")
    req = screen.TheoryScreenRequest(as_of=DAY, symbols=["600000.SH"])
    view = screen.published(r, req)
    assert view["source_version"] == "b" and len(view["rows"]) == 1
    assert view["rows"][0]["chan"] == 1 and "chart_proof" not in view["rows"][0]
    with sqlite3.connect(storage._path(r)) as db:
        assert db.execute("SELECT count(*) FROM screen_overview").fetchone()[0] == 1
        db.execute("UPDATE screen_overview SET checksum='invalid'")
    with pytest.raises(storage.SnapshotCorrupt):
        screen.published(r, req)
    assert storage.latest(r, SETTINGS, DAY)["rows"][0]["chart_proof"]


def test_published_cache_verifies_real_bytes_and_keeps_nested_evidence_immutable(tmp_path):
    import sqlite3

    r = repo(tmp_path)
    data = result()
    data["rows"][0]["target"] = {"prices": [1., 2.]}
    storage.publish(r, data, validate=lambda: None)
    view = storage.latest(r, SETTINGS, DAY)
    with pytest.raises(TypeError):
        view["rows"][0]["target"]["prices"].append(3.)
    data["rows"][0]["target"]["prices"] = [4.]
    storage.publish(r, data, validate=lambda: None)
    revised = storage.latest(r, SETTINGS, DAY)
    assert revised["task_id"] == view["task_id"]
    assert revised["rows"][0]["target"]["prices"] == [4.]
    with sqlite3.connect(storage._path(r)) as db:
        db.execute("UPDATE snapshots SET packed = ?", (b"broken",))
    with pytest.raises(storage.SnapshotCorrupt):
        storage.latest(r, SETTINGS, DAY)
