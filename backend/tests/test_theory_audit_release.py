from datetime import date, datetime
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

    def calculate(inputs, standard, final_segments, *, checkpoint=None, _source_version=None):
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
    candidate = {"origin_close": 11., "method": "active_3", "anchor_date": str(as_of), "direction": "up", "targets": [11.], "invalidation": 9.}
    payload = {"symbol": "600000.SH", "period": "day", "cutoff": str(as_of),
        "provenance": proof, "forecast": {"status": "available", "origin_close": 11., "origin_date": str(as_of), "selected": {"elliott": candidate}}}
    monkeypatch.setattr(three_theories, "analyze_three_theories", lambda *a, **kw: payload)
    base = dict(symbol="600000.SH", as_of=as_of, direction="above", threshold=11.)
    draft = dict(theory="elliott", period="day", method="active_3", anchor_date=as_of,
                 candidate_sha256=routes.research.observation_draft_digest(payload, "elliott"), **proof)
    with pytest.raises(HTTPException) as stale:
        routes.create(request, routes.ObservationRequest(**base, theory_draft={**draft, "raw_daily_sha256": "b"*64}))
    assert stale.value.status_code == 409
    body = routes.ObservationRequest(**base, theory_draft=draft)
    candidate["targets"] = [12.]
    with pytest.raises(HTTPException) as changed:
        routes.create(request, body)
    assert changed.value.status_code == 409
    assert not routes.research.list_items(tmp_path)
    candidate["targets"] = [11.]
    saved = routes.create(request, body)
    assert saved["anchor_close"] == 11.  # the separately read raw quote is stale at 10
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


def _audit_bar(day, price, *, lo=None, hi=None):
    return {"date":day,"open":price,"close":price,"low":price if lo is None else lo,
            "high":price if hi is None else hi,"volume":100.}


@pytest.mark.parametrize(("prices","target","valid"),[
    ([100,120,105,126,121],151,False),   # up: wave 3 ties wave 1 and is shorter than 5
    ([100,130,110,138,132],161,True),    # up: 5 is longer in points, shorter proportionally
    ([120,100,116,99,99.5],80,False),   # down: wave 3 is shorter than both
    ([120,100,116,96,98],86,True),     # down: wave 3 exceeds wave 1
])
def test_active_wave5_uses_completed_motive_rule(prices,target,valid):
    from app.indicators.elliott_active import active_projection
    from app.indicators.elliott_grammar import geometry

    sign = 1 if prices[1] > prices[0] else -1
    bars=[_audit_bar(f"2025-01-{i+1:02}",p) for i,p in enumerate([*prices,prices[-1]+sign])]
    record={"developing":True,"active_leg":"5",
            "points":[{"date":bar["date"],"price":bar["close"],"confirmed_at":bar["date"]} for bar in bars[:5]],
            "targets":[{"ratio":1,"price":target}]}
    assert (geometry("I",[*prices,target])["status"]!="invalid") is valid
    assert (active_projection(record,bars) is not None) is valid


@pytest.mark.parametrize("strict",[False,True])
@pytest.mark.parametrize(("side","price","selected"),[("buy",99,False),("buy",100,False),("buy",101,True),
                                                     ("sell",101,False),("sell",100,False),("sell",99,True)])
def test_minute_chan_honors_intraday_invalidation(strict,side,price,selected):
    from app.indicators.theory_forecasts import build_forecast

    values=[100,102,price,106] if side=="buy" else [100,98,price,94]
    bars=[_audit_bar(f"2025-01-06T14:{40+i*5:02}:00",p) for i,p in enumerate(values)]
    point={"dt":"2025-01-06 14:40:00","price":100,"type":3,"kind":side,
           "confirmed_dt":"2025-01-06T06:45:00+00:00"}
    chan={"f1":{"levels":[{"level":"L1","next_level_points":{"third_points":[point]}}]}} if strict else {side+"_points":[point]}
    payload={"period":"minute","cutoff":"2025-01-06","bars":bars,"chan":chan}
    forecast=build_forecast(payload,{},None,[],include_gann=False)
    assert forecast["observed_at"]=="2025-01-06T14:55:00"
    signal=forecast["selected"]["chan"]
    assert (signal is not None) is selected
    if selected:
        assert signal["evidence_known_at"]==(point["confirmed_dt"] if strict else forecast["observed_at"])
        if strict:
            point["confirmed_dt"]="2025-01-06T06:56:00+00:00"
            assert build_forecast(payload,{},None,[],include_gann=False)["selected"]["chan"] is None


def test_old_intraday_pen_candidate_outside_last_five_bars_is_not_selected():
    from app.indicators.theory_forecasts import build_forecast

    bars=[_audit_bar(f"2025-01-06T14:{i*5:02}:00",100+i) for i in range(8)]
    chan={"buy_points":[{"type":3,"dt":bars[0]["date"],"price":100}]}
    assert build_forecast({"period":"minute","cutoff":"2025-01-06","bars":bars,"chan":chan},
                          {},None,[],include_gann=False)["selected"]["chan"] is None


def test_gann_break_evidence_is_timestamped_at_break_not_earlier_turn():
    from datetime import date
    from app.indicators.gann import gann_swing_indicator
    from app.indicators.theory_forecasts import build_forecast
    from app.services.engine_jobs.theory_index import structure_row
    from types import SimpleNamespace

    hs_ls=((10,8),(12,10),(11,9),(10,8),(11,9),(13,10))
    bars=[_audit_bar(f"2025-01-{i+1:02}",(hi+lo)/2,lo=lo,hi=hi) for i,(hi,lo) in enumerate(hs_ls)]
    checkpoint={}
    gann_swing_indicator(bars[:-1],1,checkpoint=checkpoint)
    state=gann_swing_indicator(bars,1,checkpoint=checkpoint)
    assert state==gann_swing_indicator(bars,1)
    assert state["direction_known_at"]=="2025-01-05"
    assert state["breaks"][-1]["date"]=="2025-01-06"
    for n in (5,6):
        cutoff=bars[n-1]["date"]
        payload={"period":"day","cutoff":cutoff,"bars":bars[:n],"latest_bar":cutoff,
                 "daily_coverage":{"status":"checked"},"provenance":{"input_bars_sha256":"a"*64}}
        forecast=build_forecast(payload,{},None,[])
        found=[row for row in forecast["gann"] if row["method"]=="minor_structural_break_direction"]
        if n==5:
            assert not found
        else:
            assert found[0]["anchor_date"]=="2025-01-04"
            assert found[0]["evidence_known_at"]=="2025-01-06"
            payload["forecast"]=forecast
            indexed=structure_row(payload,SimpleNamespace(symbol="600000.SH",asset="stock",instrument_id="A"),
                                  date.fromisoformat(cutoff),"day",{},"evidence/000000.json","b"*64)
            assert indexed["gann_method"]=="minor_structural_break_direction"
            assert indexed["gann_known_at"]=="2025-01-06"


class _CalendarAuditRepo:
    def __init__(self, observations, nontrading=()):
        self.rows={datetime.fromisoformat(day).date():price for day,price in observations}
        self.nontrading={datetime.fromisoformat(day).date():{"reason":"exchange_suspension"} for day in nontrading}

    def resolve_asset_type(self,symbol):
        return "stock"

    def get_daily_nontrading_evidence(self,symbol,start,end):
        return {d:value for d,value in self.nontrading.items() if start<=d<=end}

    def get_backtest_raw_daily(self,symbols,start,end,**kwargs):
        import polars as pl
        return pl.DataFrame([{"symbol":symbols[0],"date":day,"raw_open":p,"raw_high":p+.5,"raw_low":p-.5,
                              "raw_close":p,"raw_volume":100.}
                             for day,p in self.rows.items() if start<=day<=end])


def test_closed_exchange_day_is_quarantined_before_chart_and_batch():
    from app.market_time import CN_TZ
    from app.services.three_theories import analyze_three_theories
    from app.services.theory_batch import analyze_market
    from app.services.theory_screener import screen_row

    clean=[("2025-01-02",10.),("2025-01-03",11.),("2025-01-06",10.),("2025-01-07",12.),("2025-01-08",13.)]
    repo=_CalendarAuditRepo([*clean[:2],("2025-01-04",999.),*clean[2:]])
    now=datetime(2025,1,8,16,tzinfo=CN_TZ)
    periods=("day","week","month")
    batch=dict((period,payload) for _,period,payload in analyze_market(repo,("600000.SH",),periods,now,now.date()))
    for period in periods:
        public=analyze_three_theories(repo,"600000.SH",period,now,now.date())
        reference=analyze_three_theories(_CalendarAuditRepo(clean),"600000.SH",period,now,now.date())
        assert public==batch[period]
        assert public["bars"]==reference["bars"]
        assert public["daily_coverage"]["quarantined_closed_dates"]==["2025-01-04"]
        assert screen_row(public,now.date())["quarantined_closed_day_count"]==1
        assert public.get("forecast")==reference.get("forecast")


@pytest.mark.parametrize("period,history,closed",[
    ("week",["2025-01-02","2025-01-03","2025-01-07"],"2025-01-06"),
    ("month",["2025-01-27","2025-02-06"],"2025-02-05"),
])
def test_coarse_forecast_distinguishes_verified_suspension_from_unknown_gap(period,history,closed):
    from app.market_time import CN_TZ
    from app.services.three_theories import analyze_three_theories
    end=datetime.fromisoformat(history[-1]).replace(hour=16,tzinfo=CN_TZ)
    rows=list(zip(history,range(10,10+len(history))))
    known=analyze_three_theories(_CalendarAuditRepo(rows,[closed]),"600000.SH",period,end,end.date())
    unknown=analyze_three_theories(_CalendarAuditRepo(rows),"600000.SH",period,end,end.date())
    # Current coarse candle is still open in both cases.
    assert known["bars"]==unknown["bars"]
    assert known["forecast"]["origin_date"]==end.date().isoformat()
    assert known["forecast"]["status"]=="available"
    assert unknown["forecast"]["status"]=="unavailable"


def test_f1_checkpoint_wal_bootstrap_retries_only_transient_busy(tmp_path, monkeypatch):
    from contextlib import closing
    import sqlite3

    class LockedFirstTransition(sqlite3.Connection):
        def execute(self, sql, *args):
            if sql == "PRAGMA journal_mode=WAL" and not raised:
                raised.append(sql)
                error = sqlite3.OperationalError("database is locked")
                error.sqlite_errorcode = sqlite3.SQLITE_BUSY
                raise error
            return super().execute(sql,*args)

    raised=[]
    connect = sqlite3.connect
    monkeypatch.setattr(cache.sqlite3,"connect",lambda *args,**kwargs: connect(
        *args,**kwargs,factory=LockedFirstTransition))
    with closing(cache._open(tmp_path)) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()==("wal",)
        assert connection.execute("PRAGMA user_version").fetchone()==(cache._SCHEMA_VERSION,)
    assert raised==["PRAGMA journal_mode=WAL"]

    class HotReadsSkipInitialization(sqlite3.Connection):
        def execute(self, sql, *args):
            if sql.startswith("CREATE TABLE") or sql=="PRAGMA journal_mode=WAL":
                raise AssertionError("hot checkpoint query attempted schema setup")
            return super().execute(sql,*args)

    monkeypatch.setattr(cache.sqlite3,"connect",lambda *args,**kwargs: connect(
        *args,**kwargs,factory=HotReadsSkipInitialization))
    with closing(cache._open(tmp_path)) as connection:
        assert connection.execute("SELECT count(*) FROM checkpoints").fetchone()==(0,)


def test_interior_unknown_daily_gap_can_draw_but_not_emit_current_direction():
    from app.market_time import CN_TZ
    from app.services.theory_screener import screen_row
    from app.services.three_theories import analyze_three_theories

    rows = [("2025-01-02", 10.), ("2025-01-03", 11.), ("2025-01-07", 12.), ("2025-01-08", 13.)]
    now = datetime(2025, 1, 8, 16, tzinfo=CN_TZ)
    unknown = analyze_three_theories(_CalendarAuditRepo(rows), "600000.SH", "day", now, now.date())
    assert unknown["latest_bar"] == "2025-01-08"
    assert [row["date"] for row in unknown["bars"]] == ["2025-01-07", "2025-01-08"]
    assert unknown["daily_coverage"]["status"] == "truncated_at_missing_session"
    assert unknown["forecast"]["status"] == "unavailable"
    assert not screen_row(unknown, now.date())["signal_evidence"]

    verified = analyze_three_theories(_CalendarAuditRepo(rows, ["2025-01-06"]), "600000.SH", "day", now, now.date())
    assert verified["daily_coverage"]["status"] == "checked"
    assert len(verified["bars"]) == 4
    assert verified["forecast"]["status"] == "available"


def test_strategy_index_rejects_previously_materialized_direction_with_unknown_gaps():
    from app.services.engine_jobs.theory_index import direction_value

    cutoff = datetime(2025, 1, 8).date()
    day = cutoff.isoformat()
    payload = {
        "daily_coverage": {"status": "truncated_at_missing_session"},
        "forecast": {"status": "available", "origin_date": day, "observed_at": day,
                     "selected": {"chan": {"direction": "up", "evidence_known_at": day, "observed_at": day}}},
    }
    assert direction_value(payload, "chan", cutoff) is None
    payload["daily_coverage"]["status"] = "checked"
    assert direction_value(payload, "chan", cutoff) == 1


def test_observation_downgrade_keeps_two_column_writes_and_existing_timestamp(tmp_path):
    from contextlib import closing
    from app.services import today_research as research

    with closing(research._connect(tmp_path)) as db, db:
        db.execute("ALTER TABLE observations ADD COLUMN created_at TEXT")
        db.execute("INSERT INTO observations VALUES ('old','{}','2026-01-02')")
    research.save(tmp_path, {"note": "new"})
    with closing(research._connect(tmp_path)) as db, db:
        db.execute("INSERT INTO observations VALUES ('rollback',?)", ('{"note":"manual"}',))
    items = research.list_items(tmp_path)
    assert items[0]["note"] == "manual"
    assert items[-1]["created_at"] == "2026-01-02"
