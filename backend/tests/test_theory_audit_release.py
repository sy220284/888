from datetime import date
from types import SimpleNamespace

import pytest

from app.services import theory_checkpoints as cache
from app.services.engine_jobs.storage import JobError
from app.services.engine_jobs.theory_scan import SnapshotTheoryRepo
from app.services.engine_jobs.theory_scan_models import TheoryScan


@pytest.mark.parametrize("broken", ["sqlite", "directory"])
def test_broken_cache_does_not_break_analysis(tmp_path, broken):
    research = tmp_path / "research"
    if broken == "sqlite":
        research.mkdir()
        (research / "theory-checkpoints.sqlite3").write_bytes(b"not sqlite")
    else:
        research.write_text("not a directory")
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    assert cache.daily_f1_checkpoint(repo, "600000.SH", "raw", [], "81") == cache.chan_f1.analyze_f1([], "81")


def test_f1_checkpoint_writers_share_wal_without_disabling_other_symbols(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing
    from threading import Barrier

    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    start = Barrier(2)

    def calculate(inputs, standard, final_segments, *, checkpoint=None):
        if checkpoint is not None:
            start.wait(timeout=10)
            checkpoint.update(value=inputs[0])
        return inputs[0]

    monkeypatch.setattr(cache.chan_f1, "analyze_f1", calculate)
    with ThreadPoolExecutor(2) as pool:
        x = pool.submit(cache.daily_f1_checkpoint, repo, "600000.SH", "raw", [1], "81")
        y = pool.submit(cache.daily_f1_checkpoint, repo, "000001.SZ", "raw", [2], "81")
        assert (x.result(timeout=15), y.result(timeout=15)) == (1, 2)
    with closing(cache._open(tmp_path)) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert connection.execute("SELECT count(*) FROM checkpoints").fetchone() == (2,)


class Archive:
    def instruments(self, query):
        assert query.effective_at == query.as_of
        return [SimpleNamespace(instrument_id="sec-a", display_symbol="600000", venue_id="XSHG",
                                asset_class="equity", quote_currency="CNY", market_id="cn.equity",
                                timezone="Asia/Shanghai", calendar_id="cn.equity.xshg.regular-auction")]

    def iter_bars(self, query):
        return ()


@pytest.mark.parametrize("symbol,asset", [("000001.SZ", "stock"), ("600001.SH", "stock"), ("600000.SH", "etf")])
def test_snapshot_rejects_wrong_identity(symbol, asset):
    spec = TheoryScan.model_validate({"instruments": [{"instrument_id": "sec-a", "symbol": symbol, "asset": asset}],
                                      "cutoffs": ["2026-08-21"]})
    with pytest.raises(JobError, match="证券"):
        SnapshotTheoryRepo(Archive(), spec, date(2026, 8, 21))


def test_snapshot_accepts_authoritative_code():
    spec = TheoryScan.model_validate({"instruments": [{"instrument_id": "sec-a", "symbol": "600000.SH"}],
                                      "cutoffs": ["2026-08-21"]})
    assert SnapshotTheoryRepo(Archive(), spec, date(2026, 8, 21)).resolve_asset_type("600000.SH") == "stock"


def test_tail_preview_does_not_bridge_an_interior_gap():
    from app.services.three_theories import _complete_input, _last_complete_preview
    days = [date(2026, 8, n) for n in (17, 18, 19, 20, 21)]
    source = [{"date": d, "open": 11., "high": 12., "low": 10., "close": 11., "volume": 1.}
              for d in (days[0], days[2], days[3])]
    analysis, coverage = _complete_input(source, "day", days[-1], days)
    assert not analysis
    preview = _last_complete_preview(source, "day", days[-1], days, {}, coverage)
    assert preview["as_of"] == "2026-08-20"
    assert [bar["date"] for bar in preview["bars"]] == ["2026-08-19", "2026-08-20"]


def test_checkpoint_timestamp_is_created_once_and_legacy_rows_are_read(tmp_path):
    from datetime import datetime, timezone
    from app.services import today_research as research
    payload = {"symbol": "600000.SH", "as_of": "2026-08-21"}
    legacy = research.save(tmp_path, {**payload, "note": "old"})
    first = research.save(tmp_path, payload, created_at=datetime(2026, 8, 21, tzinfo=timezone.utc))
    second = research.save(tmp_path, payload, created_at=datetime(2026, 8, 22, tzinfo=timezone.utc))
    assert first == second
    assert research.list_items(tmp_path) == [first, legacy]
    assert "created_at" not in legacy


def test_theory_observation_verifies_identity_and_rejects_opening_auction(tmp_path, monkeypatch):
    from datetime import datetime
    from fastapi import HTTPException
    from app.api import today_research as routes
    from app.market_time import CN_TZ
    from app.services import three_theories
    from app.services.engine_jobs import theory_scan
    as_of, due = date(2026, 8, 20), date(2026, 8, 21)
    clock = datetime(2026, 8, 21, 9, 10, tzinfo=CN_TZ)
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path), resolve_asset_type=lambda s: "stock")
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(repo=repo)))
    monkeypatch.setattr(routes, "cn_now", lambda: clock)
    monkeypatch.setattr(routes.research, "snapshot_day", lambda *args: as_of)
    monkeypatch.setattr(routes.research, "expected_day", lambda *args: as_of)
    monkeypatch.setattr(routes.research, "next_session", lambda *args: due)
    monkeypatch.setattr(routes.research, "read_prices", lambda *args: {("600000.SH", as_of): 10.})
    monkeypatch.setattr(routes.watchlist, "list_symbols", lambda: [{"symbol": "600000.SH"}])
    monkeypatch.setattr(theory_scan, "algorithm_digest", lambda: "f" * 64)
    h = "a" * 64
    proof = dict(input_bars_sha256=h, raw_daily_sha256=h, visible_sessions_sha256=h)
    candidate = {"method": "active_3", "anchor_date": str(as_of), "direction": "up", "targets": [11.], "invalidation": 9.}
    monkeypatch.setattr(three_theories, "analyze_three_theories", lambda *a, **kw: {
        "provenance": proof, "forecast": {"status": "available", "selected": {"elliott": candidate}}})
    base = dict(symbol="600000.SH", as_of=as_of, direction="above", threshold=11.)
    draft = dict(theory="elliott", period="day", method="active_3", anchor_date=as_of, **proof)
    with pytest.raises(HTTPException) as stale:
        routes.create(request, routes.ObservationRequest(**base, theory_draft={**draft, "raw_daily_sha256": "b"*64}))
    assert stale.value.status_code == 409
    body = routes.ObservationRequest(**base, theory_draft=draft)
    saved = routes.create(request, body)
    assert saved["evidence"]["candidate"] == candidate
    assert saved["created_at"] == clock.isoformat()
    assert routes.create(request, body)["id"] == saved["id"]
    clock = clock.replace(minute=15)
    assert routes.create(request, body)["id"] == saved["id"]
    with pytest.raises(HTTPException) as too_late:
        routes.create(request, body.model_copy(update={"note":"new"}))
    assert too_late.value.status_code == 409
    assert routes.create(request, routes.ObservationRequest(**base))["id"] != saved["id"]


def test_benchmark_rejects_different_observation_grid_even_with_same_totals(tmp_path):
    import json
    from app.services.theory_market_benchmark import compare

    old, new = tmp_path / "baseline.json", tmp_path / "candidate.json"
    core = {"schema": 4, "profile": "quick", "assigned_symbols": 1, "sample_symbols": ["SH600000"],
            "coverage": {"attempted": 1}, "strata": {}, "commit": "test"}
    old.write_text(json.dumps({**core, "attempted_grid_sha256": "a"*64}))
    new.write_text(json.dumps({**core, "attempted_grid_sha256": "b"*64}))
    with pytest.raises(ValueError, match="attempted observation grid"):
        compare(SimpleNamespace(baseline=old, current=new, output=tmp_path/"delta.json"))


def test_observation_checks_clock_after_transaction_lock(tmp_path):
    from datetime import datetime
    from app.market_time import CN_TZ
    from app.services import today_research as research
    due = date(2026, 8, 21)
    before = datetime(2026, 8, 21, 9, 14, 59, tzinfo=CN_TZ)
    after = before.replace(minute=15, second=1)
    item = {"symbol":"600000.SH", "due":str(due),"kind":"theory_close_before_open_v1"}
    with pytest.raises(ValueError,match="竞价"):
        research.save(tmp_path,item,created_at=before,admission_clock=lambda:after,
                      admission_deadline=before.replace(minute=15,second=0))
    assert research.list_items(tmp_path)==[]
    first=research.save(tmp_path,item,admission_clock=lambda:before,
                        admission_deadline=before.replace(minute=15,second=0))
    assert first["created_at"]==before.isoformat()
    assert research.save(tmp_path,item,admission_clock=lambda:after,
                         admission_deadline=before.replace(minute=15,second=0))==first



def test_snapshot_rejects_wrong_calendar(monkeypatch):
    original=Archive.instruments
    def mismatch(self,query):
        records=original(self,query)
        records[0].calendar_id="different.calendar"
        return records
    monkeypatch.setattr(Archive,"instruments",mismatch)
    spec=TheoryScan.model_validate({"instruments":[{"instrument_id":"sec-a","symbol":"600000.SH"}],
                                    "cutoffs":["2026-08-21"]})
    with pytest.raises(JobError,match="交易日历"):
        SnapshotTheoryRepo(Archive(),spec,date(2026,8,21))


def test_partial_snapshot_factors_stay_research_only():
    from datetime import datetime
    from decimal import Decimal
    from app.market_time import CN_TZ
    close=datetime(2026,8,21,15,tzinfo=CN_TZ)
    inst="sec-a"
    class Partial(Archive):
        datasets=()
        def actions(self, query):
            return ()
        def factors(self, query):
            return [SimpleNamespace(instrument_id=inst,effective_at=close.replace(hour=0),
              definition_id="events",baseline_id="base",factor_kind="event_ratio",value=Decimal("1"))]
        def iter_bars(self,query):
            return [SimpleNamespace(instrument_id=inst,trading_date=close.date(),bar_end=close,
                quote_currency="CNY",quantity_unit="share",open=10,high=11,low=9,close=10,volume=10)]
    spec=TheoryScan.model_validate({"instruments":[{"instrument_id":inst,"symbol":"600000.SH"}],
                                    "cutoffs":["2026-08-21"],"price_basis":"qfq"})
    adapter=SnapshotTheoryRepo(Partial(),spec,close.date())
    assert len(adapter.events["600000.SH"])==1
    assert "factor_coverage_unverified" in adapter.proof["600000.SH"]
