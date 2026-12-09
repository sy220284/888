from datetime import date,datetime,timedelta
from math import sin
from zoneinfo import ZoneInfo

import polars as pl
import pytest

from app.indicators.theory_compute import packed_theory_axes,price_axis,theory_scope,bind_axis
from app.indicators.gann import gann_swing_indicator
from app.indicators.elliott_grammar import geometry,_geometry_cached
from app.services.theory_batch import analyze_market
from app.services.three_theories import analyze_three_theories,visible_sessions,_ANALYSIS_WORK,_CHART_WORK
from app.services.theory_screener import screen_row


def test_ragged_matrix_exact_features():
    charts=[[{"date":str(i),"high":20+sin(i/3)+j,"low":18+sin(i/3)+j}
             for i in range(n)] for j,n in enumerate((17,60,121))]
    expected={(j,r):price_axis(bars).pivots(r).tolist() for j,bars in enumerate(charts) for r in (1,2,4,8,16)}
    with packed_theory_axes(charts) as batch,theory_scope():
        for j,bars in enumerate(charts):
            bind_axis(bars,str(j))
            assert price_axis(bars).batch is batch
            for radius in (1,2,4,8,16):
                assert price_axis(bars).pivots(radius).tolist()==expected[j,radius]
    assert len(batch.features)==5


@pytest.mark.parametrize("reversal",[1,3])
def test_swing_checkpoint_prefix_append_revision_and_window(reversal):
    bars=[{"date":str(i),"high":20+sin(i/4)+i%3,"low":18+sin(i/4)-i%2} for i in range(120)]
    orders={"17":"high_then_low","40":"low_then_high"}
    checkpoint={}
    for n in (20,40,60,120):
        assert gann_swing_indicator(bars[:n],reversal,orders,checkpoint=checkpoint)==gann_swing_indicator(bars[:n],reversal,orders)
    bars[3]["high"]+=.2
    assert gann_swing_indicator(bars,reversal,orders,checkpoint=checkpoint)==gann_swing_indicator(bars,reversal,orders)
    assert gann_swing_indicator(bars[1:],reversal,orders,checkpoint=checkpoint)==gann_swing_indicator(bars[1:],reversal,orders)


def test_wave_geometry_reuses_translated_unchanged_interval():
    _geometry_cached.cache_clear()
    first=geometry("Z",[10,15,12,17],[1,3,5,7])
    first["status"]="mutated"
    assert geometry("Z",[10,15,12,17],[2,4,6,8])["status"]!="mutated"
    assert _geometry_cached.cache_info().hits==1


def test_batch_isolates_an_invalid_security_in_the_analysis_phase(monkeypatch):
    from types import SimpleNamespace

    from app.services import three_theories as svc
    from app.services.theory_price_basis import TheoryInputError

    symbols = ("600000.SH", "000001.SZ")
    now = datetime(2025, 1, 24, 16, tzinfo=ZoneInfo("Asia/Shanghai"))
    repo = SimpleNamespace(resolve_asset_type=lambda symbol: "stock", get_backtest_raw_daily=lambda *a, **k: pl.DataFrame())
    monkeypatch.setattr(svc, "_prepare_history", lambda *args: None)

    def calculate(repo, symbol, *args, **kwargs):
        if symbol == symbols[0]:
            raise TheoryInputError("无效行情")
        return {"symbol": symbol}

    monkeypatch.setattr(svc, "_analyze_three_theories", calculate)
    errors = {}
    actual = list(analyze_market(repo, symbols, ("day",), now, on_error=errors.__setitem__))
    assert errors == {symbols[0]: "无效行情"}
    assert actual == [(symbols[1], "day", {"symbol": symbols[1]})]
    with pytest.raises(TheoryInputError, match="无效行情"):
        list(analyze_market(repo, symbols, ("day",), now))


def test_batch_isolates_non_input_engine_errors_with_typed_records(monkeypatch):
    from types import SimpleNamespace

    from app.services import three_theories as svc
    from app.services.theory_batch import TheoryBatchError

    symbols = ("600000.SH", "000001.SZ")
    now = datetime(2025, 1, 24, 16, tzinfo=ZoneInfo("Asia/Shanghai"))
    repo = SimpleNamespace(resolve_asset_type=lambda symbol: "stock",
                           get_backtest_raw_daily=lambda *a, **k: pl.DataFrame())
    monkeypatch.setattr(svc, "_prepare_history", lambda *args: None)

    def calculate(repo, symbol, *args, **kwargs):
        if symbol == symbols[0]:
            raise RuntimeError("引擎内部故障")
        return {"symbol": symbol}

    monkeypatch.setattr(svc, "_analyze_three_theories", calculate)
    records = []
    actual = list(analyze_market(repo, symbols, ("day",), now,
                                 on_error_record=records.append))
    assert actual == [(symbols[1], "day", {"symbol": symbols[1]})]
    assert len(records) == 1 and isinstance(records[0], TheoryBatchError)
    assert records[0].as_dict() == {"symbol": symbols[0], "kind": "RuntimeError",
                                    "error": "引擎内部故障", "period": "day"}
    with pytest.raises(RuntimeError, match="引擎内部故障"):
        list(analyze_market(repo, symbols, ("day",), now))


def test_batch_isolates_chunk_construction_failure_and_continues(monkeypatch):
    from types import SimpleNamespace

    from app.services import three_theories as svc
    from app.services.theory_batch import TheoryBatchError

    symbols = ("600000.SH", "000001.SZ")
    now = datetime(2025, 1, 24, 16, tzinfo=ZoneInfo("Asia/Shanghai"))

    def resolve(symbol):
        if symbol == symbols[0]:
            raise RuntimeError("分区损坏")
        return "stock"

    repo = SimpleNamespace(resolve_asset_type=resolve,
                           get_backtest_raw_daily=lambda *a, **k: pl.DataFrame())
    monkeypatch.setattr(svc, "_prepare_history", lambda *args: None)
    monkeypatch.setattr(svc, "_analyze_three_theories",
                        lambda repo, symbol, *a, **k: {"symbol": symbol})
    records = []
    actual = list(analyze_market(repo, symbols, ("day",), now, chunk_size=1,
                                 on_error_record=records.append))
    # The failed chunk degrades to a per-symbol record; the next chunk runs.
    assert actual == [(symbols[1], "day", {"symbol": symbols[1]})]
    assert len(records) == 1 and isinstance(records[0], TheoryBatchError)
    assert records[0].as_dict() == {"symbol": symbols[0], "kind": "RuntimeError",
                                    "error": "分区损坏"}
    # Without any error channel the construction failure still propagates.
    with pytest.raises(RuntimeError, match="分区损坏"):
        list(analyze_market(repo, symbols, ("day",), now, chunk_size=1))


def test_screen_verifies_source_before_and_after_run_not_per_chunk(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from app.services import theory_screener as screen
    from app.services.strategy_run_queue import StrategyRunManager
    from app.services import heavy_job_limiter
    import time
    manager=StrategyRunManager()
    monkeypatch.setattr(heavy_job_limiter,"_memory_admission_ok",lambda:True)
    monkeypatch.setattr(screen.strategy_run_queue,"MANAGER",manager)
    now=datetime(2025,1,24,16,tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(screen,"cn_now",lambda:now)
    calls=[]
    def identity(*args):
        calls.append(1)
        return "source"
    monkeypatch.setattr(screen,"source_identity",identity)
    monkeypatch.setattr(screen,"analyze_market",lambda repo,symbols,*args,**kwargs:((s,"day",{"symbol":s}) for s in symbols))
    monkeypatch.setattr(screen,"screen_row",lambda payload,cutoff:{"symbol":payload["symbol"], "evaluable": True})
    symbols=[f"{600000+i}.SH" for i in range(130)]  # 3 chunks of 64
    repo=SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path),
                         get_backtest_raw_daily=lambda *args,**kw:pl.DataFrame({"symbol":symbols}))
    task=screen.submit(repo,screen.TheoryScreenRequest(as_of=now.date()),lambda:None)
    for _ in range(300):
        result=screen.result(repo,task["task_id"])
        if result and result["done"]:break
        time.sleep(.01)
    assert result["complete"]
    # Submit, start and atomic release: independent of the chunk count.
    assert len(calls)==3


def test_repository_reuses_unchanged_theory_partitions_and_replaces_revisions(tmp_path, monkeypatch):
    from app.repository import DataStore, KlineRepository

    store = DataStore(tmp_path, defer_database=True)
    repo = KlineRepository(store)
    days = [date(2025, 1, day) for day in (2, 3, 6)]
    symbol = "600000.SH"

    def write(day, close, part="a"):
        directory = tmp_path / "kline_daily" / f"date={day.isoformat()}"
        directory.mkdir(exist_ok=True)
        path = directory / f"{part}.parquet"
        pl.DataFrame({"symbol": [symbol], "date": [day], "volume": [100.],
            **{name: [close] for name in ("open", "high", "low", "close")}}).write_parquet(path)
        return path

    write(days[0], 10.)
    write(days[1], 11.)
    original = repo._scan_raw_daily_files
    blocks = []

    def observe(files, *args):
        blocks.append(len(files))
        return original(files, *args)

    monkeypatch.setattr(repo, "_scan_raw_daily_files", observe)
    assert repo.get_theory_raw_daily([symbol], days[0], days[1]).height == 2
    latest = write(days[2], 12.)
    assert repo.get_theory_raw_daily([symbol], days[0], days[2]).sort("date")["raw_close"].to_list() == [10., 11., 12.]
    assert blocks == [2, 1]
    write(days[1], 9.)
    latest.unlink()
    revised = repo.get_theory_raw_daily([symbol], days[0], days[2]).sort("date")
    assert revised["raw_close"].to_list() == [10., 9.]
    assert blocks == [2, 1, 1]
    assert revised.equals(repo.get_backtest_raw_daily([symbol], days[0], days[2], include_volume=True).sort("date"))
    assert repo.get_theory_raw_daily([symbol], days[1], days[2])["raw_close"].to_list() == [9.]
    store.close()


def test_batch_matches_cold_individual_and_one_bulk_read(monkeypatch):
    symbols=["600000.SH","000001.SZ"]
    now=datetime(2025,1,24,16,tzinfo=ZoneInfo("Asia/Shanghai"))
    cutoff=now.date()
    sessions=[d for d in visible_sessions(symbols[0],date(2024,1,1),now) if d<=cutoff]
    frame=pl.DataFrame([{"symbol":s,"date":d,"raw_open":p,"raw_high":p+1,"raw_low":p-1,"raw_close":p,"raw_volume":100.}
        for j,s in enumerate(symbols) for i,d in enumerate(sessions) for p in [20+j+sin(i/5)*2]])
    class Repo:
        reads=0
        factor_reads=0
        def resolve_asset_type(self,s): return "stock"
        def get_backtest_raw_daily(self,symbols,start,end,**kw):
            self.reads+=1
            return frame.filter(pl.col("symbol").is_in(symbols))
        def get_theory_factor_events_batch(self,symbols,end,asset):
            self.factor_reads+=1
            return pl.DataFrame([{"symbol":s,"trade_date":sessions[0],"ex_factor":1.} for s in symbols])
        def get_theory_factor_events(self,symbol,end,asset):
            return self.get_theory_factor_events_batch([symbol],end,asset)
    repo=Repo()
    periods=("day","week","month")
    _ANALYSIS_WORK.clear();_CHART_WORK.clear()
    expected={(s,p):analyze_three_theories(repo,s,p,now,cutoff,price_basis="qfq") for s in symbols for p in periods}
    _ANALYSIS_WORK.clear();_CHART_WORK.clear()
    repo.reads=repo.factor_reads=0
    from app.services import three_theories as svc
    builds = []
    original = svc._complete_input

    def counted(rows, period, *a, **kw):
        builds.append(period)
        return original(rows, period, *a, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(svc, "_complete_input", counted)
        actual={(s,p):v for s,p,v in analyze_market(
            repo,symbols,periods,now,cutoff,price_basis="qfq",wave_observations=True)}
    assert {key: {k: v for k, v in value.items() if k != "_wave_observations"}
            for key, value in actual.items()} == expected
    # Per security: short daily, weekly and monthly, plus the long daily
    # axis shared by F1, monthly/weekly proof and lifecycle invalidation.
    assert {p: builds.count(p) for p in periods} == {"day": 4, "week": 2, "month": 2}
    assert repo.reads==repo.factor_reads==1
    assert screen_row(actual[symbols[0],"day"],cutoff)["symbol"]==symbols[0]
    from app.services.three_theories import theory_response_section
    for value in expected.values():
        if not value["bars"]:
            continue
        assert value["elliott_governance"]["version"] == "wave-governance-v1"
        assert value["elliott_fib_time_windows"]["basis"] == "fibonacci_bar_counts_list_only"
        assert all(row["date"] is None for row in value["elliott_fib_time_windows"]["windows"]
                   if row["status"] == "beyond_data")
        assert theory_response_section(value,"elliott")["elliott_governance"] == value["elliott_governance"]
        assert theory_response_section(value,"summary")["elliott_governance"] is None
    _ANALYSIS_WORK.clear();_CHART_WORK.clear()
    compact={(s,p):v for s,p,v in analyze_market(repo,symbols,periods,now,cutoff,price_basis="qfq",screen_only=True)}
    assert {k:screen_row(v,cutoff) for k,v in compact.items()}=={k:screen_row(v,cutoff) for k,v in expected.items()}
    assert all(v["section"]=="screen" and "bars" not in v for v in compact.values())
    _ANALYSIS_WORK.clear();_CHART_WORK.clear()



def test_screen_queue_retries_partial_result_and_isolates_scope(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from app.services import theory_screener as screen
    from app.services.strategy_run_queue import StrategyRunManager
    from app.services import heavy_job_limiter
    import time
    manager=StrategyRunManager()
    monkeypatch.setattr(heavy_job_limiter,"_memory_admission_ok",lambda:True)
    monkeypatch.setattr(screen.strategy_run_queue,"MANAGER",manager)
    now=datetime(2025,1,24,16,tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(screen,"cn_now",lambda:now)
    monkeypatch.setattr(screen,"source_identity",lambda *args:"source")
    monkeypatch.setattr(screen,"analyze_market",lambda repo,symbols,*args,**kwargs:((s,"day",{"symbol":s}) for s in symbols))
    monkeypatch.setattr(screen,"screen_row",lambda payload,cutoff:{"symbol":payload["symbol"], "evaluable": True})
    repo=SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path),get_backtest_raw_daily=lambda *args,**kw:pl.DataFrame({"symbol":["600000.SH"]}))
    admitted=[]
    task=screen.submit(repo,screen.TheoryScreenRequest(as_of=now.date(),symbols=["600000.SH","000001.SZ"]),lambda:admitted.append(1))
    for _ in range(300):
        result=screen.result(repo,task["task_id"])
        if result["done"]:break
        time.sleep(.01)
    assert result["done"] and not result["complete"] and result["error"] is None
    assert result["rows"]==[{"symbol":"600000.SH", "evaluable": True}]
    assert result["absent"]==["000001.SZ"] and result["total"]==2
    again=screen.submit(repo,screen.TheoryScreenRequest(as_of=now.date(),symbols=["600000.SH","000001.SZ"]),lambda:admitted.append(1))
    assert again["task_id"]!=task["task_id"] and admitted==[1,1]
    assert screen.result(SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path/"other")),again["task_id"]) is None


def test_screen_rejects_midrun_revision_without_publishing_rows(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from app.services import theory_screener as screen, heavy_job_limiter
    from app.services.strategy_run_queue import StrategyRunManager
    from threading import Event
    import time
    manager=StrategyRunManager()
    monkeypatch.setattr(heavy_job_limiter,"_memory_admission_ok",lambda:True)
    monkeypatch.setattr(screen.strategy_run_queue,"MANAGER",manager)
    now=datetime(2025,1,24,16,tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(screen,"cn_now",lambda:now)
    version=["before"]
    reached, resume=Event(),Event()
    monkeypatch.setattr(screen,"source_identity",lambda *args:version[0])
    ledger_calls = []
    monkeypatch.setattr(screen, "extract_f1_points", lambda payload: [{"kind": "buy"}])
    from app.services import theory_forward_ledger
    monkeypatch.setattr(theory_forward_ledger, "register_in_transaction", lambda *args, **kwargs: ledger_calls.append(args))
    def analyze(repo,symbols,*args,**kwargs):
        for symbol in symbols:
            if symbol=="600064.SH":
                reached.set()
                assert resume.wait(5)
            yield symbol,"day",{"symbol":symbol, "evaluable": True}
    monkeypatch.setattr(screen,"analyze_market",analyze)
    monkeypatch.setattr(screen,"screen_row",lambda payload,cutoff:payload)
    symbols=[f"{600000+i}.SH" for i in range(65)]
    repo=SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path),
                         get_backtest_raw_daily=lambda *args,**kw:pl.DataFrame({"symbol":symbols}))
    task=screen.submit(repo,screen.TheoryScreenRequest(as_of=now.date()),lambda:None)
    try:
        assert reached.wait(5)
        pending=screen.result(repo,task["task_id"])
        assert pending["processed"]==64 and not pending["rows"] and not pending["done"]
        version[0]="revised"
    finally:
        resume.set()
    for _ in range(500):
        result=screen.result(repo,task["task_id"])
        if result["done"]:break
        time.sleep(.01)
    assert result["done"] and not result["complete"] and not result["rows"]
    assert "发生更新" in result["error"] and result["source_version"] is None
    assert not ledger_calls



def test_spawned_market_shards_match_serial_and_preserve_source_reads():
    symbols = ["600000.SH", "000001.SZ"]
    now = datetime(2025, 1, 24, 16, tzinfo=ZoneInfo("Asia/Shanghai"))
    cutoff = now.date()
    sessions = [d for d in visible_sessions(symbols[0], date(2024, 9, 1), now) if d <= cutoff]
    frame = pl.DataFrame([{"symbol": s, "date": d, "raw_open": p, "raw_high": p+1,
                          "raw_low": p-1, "raw_close": p, "raw_volume": 100.}
                         for j,s in enumerate(symbols) for i,d in enumerate(sessions)
                         for p in [20+j+sin(i/5)*2]])

    class Repo:
        reads = 0

        def resolve_asset_type(self, symbol):
            return "stock"

        def get_backtest_raw_daily(self, symbols, start, end, **kwargs):
            self.reads += 1
            return frame.filter(pl.col("symbol").is_in(symbols))

    repo = Repo()
    periods = ("day", "week", "month")
    _ANALYSIS_WORK.clear()
    _CHART_WORK.clear()
    expected = list(analyze_market(repo, symbols, periods, now, cutoff, workers=1))
    assert repo.reads == 1
    repo.reads = 0
    diagnostics = {}
    actual = list(analyze_market(repo, symbols, periods, now, cutoff, workers=2, diagnostics=diagnostics))
    assert diagnostics["worker_count"] == 2 and len(diagnostics["samples"]) == 1
    assert repo.reads == 1
    assert actual == expected
    _ANALYSIS_WORK.clear()
    _CHART_WORK.clear()


def test_columnar_raw_validation_preserves_suspension_and_error_order():
    from types import SimpleNamespace
    from app.services.three_theories import _read_bars
    from app.services.theory_price_basis import TheoryInputError

    days = [date(2025, 1, i) for i in range(2, 9)]
    def row(day, price=10., volume=100.):
        return {"date":day, **{f"raw_{k}":price for k in ("open","high","low","close")},
                "raw_volume":volume}
    rows = [row(days[0]), row(days[1], 0., None), row(days[2], 10., 0.),
            row(days[3], 10., 0.), row(days[4]), row(days[5])]
    repo = SimpleNamespace(resolve_asset_type=lambda _: "stock",
                           get_backtest_raw_daily=lambda *a, **k: pl.DataFrame(rows))
    evidence = {days[2]: {"source":"archive"}, days[4]: {"source":"obsolete"}}
    quarantined = set()
    result = _read_bars(repo, "600000.SH", days[0], days[-1], evidence,
                        closed_dates={days[5]}, quarantined_dates=quarantined)
    assert [r["date"] for r in result] == [days[0], days[3], days[4]]
    assert set(evidence) == {days[1], days[2]}
    assert evidence[days[2]] == {"source":"archive"}
    assert quarantined == {days[5]}
    rows.append(row(days[6], 10., -1.))
    rows[0]["raw_low"] = 20.
    with pytest.raises(TheoryInputError, match=f"{days[0]} 日 K 价格无效"):
        _read_bars(repo, "600000.SH", days[0], days[-1], evidence)
    rows[0]["raw_low"] = 10.
    with pytest.raises(TheoryInputError, match=f"{days[6]} 日 K 成交量无效"):
        _read_bars(repo, "600000.SH", days[0], days[-1], evidence)


def test_mapped_market_shard_preserves_nulls_and_exact_prices(tmp_path):
    from app.services.theory_batch import FrozenMarketChunk,mapped_market_chunk
    from types import SimpleNamespace
    symbols = ["600000.SH","000001.SZ"]
    raw = {s:pl.DataFrame({"date":[date(2025,1,2),date(2025,1,3)],
          **{f"raw_{k}":[10.12345678901234,11.1] for k in ("open","high","low","close")},
          "raw_volume":[None,-0.0]}) for s in symbols}
    factors = {symbols[0]:pl.DataFrame({"trade_date":[date(2025,1,2)],"ex_factor":[1.12345678901234]})}
    chunk=FrozenMarketChunk(dict.fromkeys(symbols,"stock"),raw,factors,{},SimpleNamespace(data_dir=tmp_path))
    with mapped_market_chunk(chunk) as shard:
        mapped=shard(symbols[:1]).open()
        assert mapped.assets=={symbols[0]:"stock"}
        assert mapped.raw[symbols[0]].equals(raw[symbols[0]])
        import math
        assert math.copysign(1,mapped.raw[symbols[0]]["raw_volume"][1])==-1
        assert mapped.factors[symbols[0]].equals(factors[symbols[0]])
        assert mapped.store.data_dir==tmp_path


def test_resident_process_pool_reuses_worker_and_closes():
    import os
    from app.services.resident_compute_pool import ResidentComputePool
    from app.services.theory_batch import _init_market_worker
    pool=ResidentComputePool()
    try:
        with pool.lease(2,_init_market_worker) as lease:
            first=lease.submit(os.getpid).result(timeout=20)
            executor=lease.executor
        with pool.lease(2,_init_market_worker) as lease:
            assert lease.executor is executor
            assert lease.submit(os.getpid).result(timeout=20)==first
    finally:
        pool.close()
    assert pool.executor is None


def test_idle_process_pool_returns_memory_without_interrupting_active_lease():
    from app.services.resident_compute_pool import ResidentComputePool

    pool = ResidentComputePool()
    try:
        with pool.lease(2, None) as lease:
            assert lease is not None
            assert not pool.release_idle()
        assert pool.release_idle()
        assert pool.executor is None
        with pool.lease(2, None) as lease:
            assert lease is not None
    finally:
        pool.close()


@pytest.mark.parametrize("standard", ["81","106","2007-09-18"])
def test_chan_selection_core_matches_full_and_skips_display_only_algorithms(monkeypatch, standard):
    from app.indicators import chan_strokes
    from app.indicators.chan_context import tail_state
    from chan import analysis
    import numpy as np

    bars = [{"dt":datetime(2024,1,1)+timedelta(days=i),
             "open":p,"close":p+.1,"high":p+.8,"low":p-.8,"volume":100.}
            for i in range(420) for p in [30+5*sin(i/6)+2*sin(i/2.1)+i/90]]
    full = chan_strokes.analyze_chan_profile(bars, standard)

    def unwanted(*args, **kwargs):
        pytest.fail("selection invoked display-only analysis")

    for module in (analysis, chan_strokes):
        for name in ("find_xds", "find_pan_bc", "classify_trend"):
            monkeypatch.setattr(module, name, unwanted)
    selection = chan_strokes.analyze_chan_profile(bars, standard, selection_only=True)
    for name in ("new_bars","fxs","bis","bi_zss"):
        assert [x.to_dict() for x in getattr(selection,name)] == [x.to_dict() for x in getattr(full,name)]
    for name in ("trend_bc","buy_points","sell_points"):
        assert getattr(selection,name)==getattr(full,name)
    for name in ("dif","dea","hist"):
        np.testing.assert_array_equal(getattr(selection,name),getattr(full,name))
    assert tail_state(selection) == tail_state(full)


def test_partition_manifest_reuses_fresh_file_identity_and_preserves_screen_version(tmp_path):
    from types import SimpleNamespace
    from app.services import theory_screener as screen, daily_health
    from app.services.screener_work import digest
    from tivelo_data.legacy.repository_files import date_partition_files
    from app.services.daily_trade_status import _path as status_path

    root = tmp_path
    days = (date(2024,1,2), date(2024,1,3), date(2024,1,4))
    for day in days:
        folder = root/"kline_daily"/f"date={day.isoformat()}"
        folder.mkdir(parents=True)
        (folder/"part.parquet").write_bytes(b"source")
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=root))
    cutoff = days[1]
    files = date_partition_files(root/"kline_daily",days[0],cutoff)
    assert len(files)==2
    def old_identity(p):
        if not p.exists():
            return str(p),None
        st=p.stat()
        return str(p),st.st_size,st.st_mtime_ns,st.st_ctime_ns,st.st_dev,st.st_ino
    expected = digest((screen.code_version(),daily_health.revision(root,"stock"),
                       tuple(old_identity(p) for p in [*sorted(files),status_path(root),
                             status_path(root).with_name(status_path(root).name + "-wal")])))
    assert screen.source_identity(repo,"stock",cutoff,"raw")==expected
    wal = status_path(root).with_name(status_path(root).name + "-wal")
    wal.write_bytes(b"new transaction")
    assert screen.source_identity(repo,"stock",cutoff,"raw")!=expected
    wal.unlink()
    assert screen.source_identity(repo,"stock",cutoff,"raw")==expected
    changed=next(iter(files))
    changed.write_bytes(b"revised content")
    assert screen.source_identity(repo,"stock",cutoff,"raw")!=expected


def test_partition_manifest_rejects_symlink_partitions_and_files(tmp_path):
    from tivelo_data.legacy.repository_files import date_partition_files
    from tivelo_contracts.errors import TiveloError

    table=tmp_path/"table"
    table.mkdir()
    target=tmp_path/"other"
    target.mkdir()
    (target/"part.parquet").write_bytes(b"source")
    partition=table/"date=2024-01-02"
    try:
        partition.symlink_to(target,target_is_directory=True)
    except OSError:
        pytest.skip("symlink permission unavailable")
    day=date(2024,1,2)
    with pytest.raises(TiveloError):
        date_partition_files(table,day,day)
    partition.unlink()
    partition.mkdir()
    (partition/"part.parquet").symlink_to(target/"part.parquet")
    with pytest.raises(TiveloError):
        date_partition_files(table,day,day)


def _raw_validation_reference(df,start,end,asset,nontrading,closed_dates,quarantined_dates):
    from app.services.theory_price_basis import TheoryInputError
    OHLC = ("open","high","low","close")
    rows = df.select("date", *OHLC, "volume").filter((df["date"] >= start) & (df["date"] <= end)).sort("date")
    rejected = closed_dates.intersection(rows["date"]) if closed_dates else ()
    if rejected:
        if quarantined_dates is not None:
            quarantined_dates.update(rejected)
        rows = rows.filter(~pl.col("date").is_in(sorted(rejected)))
    if rows["date"].is_duplicated().any():
        raise TheoryInputError("本地日 K 含重复交易日，请先修复数据")
    # Validate on the existing columnar panel. Python only materializes the
    # admitted rows and sparse nontrading evidence, not every intermediate.
    if asset in ("stock", "etf"):
        volume = pl.col("volume")
        explicit = (pl.col("open") == 0) & (pl.col("high") == 0)
        recorded = pl.col("date").is_in(sorted(nontrading)) if nontrading else pl.lit(False)
        stopped = (((volume.is_null() | (volume == 0)) & explicit)
                   | ((volume == 0) & recorded)).fill_null(False)
        if nontrading is not None:
            for day in rows.filter(stopped)["date"]:
                nontrading.setdefault(day, {"source": "raw_daily_partition",
                                            "reason": "explicit_zero_trade_observation"})
        rows = rows.filter(~stopped)
    if nontrading:
        for day in set(nontrading).intersection(rows["date"]):
            nontrading.pop(day)
    price_valid = (pl.all_horizontal(*(pl.col(col).is_finite() & (pl.col(col) > 0) for col in OHLC))
                   & (pl.col("low") <= pl.min_horizontal("open", "close"))
                   & (pl.max_horizontal("open", "close") <= pl.col("high"))).fill_null(False)
    volume_valid = (pl.col("volume").is_null() |
                    (pl.col("volume").is_finite() & (pl.col("volume") >= 0))).fill_null(False)
    invalid = rows.filter(~(price_valid & volume_valid)).head(1)
    if not invalid.is_empty():
        day = invalid["date"][0]
        if not invalid.select(price_valid).item():
            raise TheoryInputError(f"{day} 日 K 价格无效，请先修复数据")
        raise TheoryInputError(f"{day} 日 K 成交量无效，请先修复数据")
    return rows.to_dicts()

@pytest.mark.parametrize("asset",["stock","etf","index"])
def test_fused_raw_validation_matches_independent_previous_path(asset):
    from random import Random
    from types import SimpleNamespace
    from app.services.three_theories import _read_bars
    from app.services.theory_price_basis import TheoryInputError

    rng=Random(888)
    start=date(2025,1,1)
    end=start+timedelta(days=40)
    for case in range(40):
        rows=[]
        for i in range(35):
            d=start+timedelta(days=i)
            p=rng.uniform(10,50)
            row={"date":d,"raw_open":p,"raw_high":p+1,"raw_low":p-1,"raw_close":p,
                 "raw_volume":rng.choice([None,0.,100.])}
            if i in (5,10) and case%3==0:
                row.update(raw_open=0.,raw_high=0.,raw_low=0.,raw_close=0.,raw_volume=0.)
            if i==15 and case%4==0:
                row["raw_high"]=float("nan")
            if i==14 and case%7==0:
                row["raw_volume"]=-1.
            rows.append(row)
            if i==20 and case%5==0:
                rows.append(dict(row))
        rng.shuffle(rows)
        frame=pl.DataFrame(rows)
        source=SimpleNamespace(resolve_asset_type=lambda symbol:asset,
                               get_backtest_raw_daily=lambda *a,**k:frame)
        evidence={start+timedelta(days=i):{"source":"archive"} for i in (5,8,10,14)}
        closed={start+timedelta(days=i) for i in (2,5,20)}
        def capture(fn):
            from copy import deepcopy
            current=deepcopy(evidence)
            rejected=set()
            try:
                result=fn(current,rejected)
            except TheoryInputError as exc:
                result=str(exc)
            return result,current,rejected
        assert capture(lambda e,q:_read_bars(source,"600000.SH",start,end,e,
                    closed_dates=closed,quarantined_dates=q)) == capture(
            lambda e,q:_raw_validation_reference(frame.rename({f"raw_{k}":k for k in
                  ("open","high","low","close","volume")}),start,end,asset,e,closed,q))


def test_repository_reuses_verified_batch_for_detail_and_new_partition(tmp_path, monkeypatch):
    from app.repository import DataStore, KlineRepository
    store=DataStore(tmp_path,defer_database=True)
    repo=KlineRepository(store)
    symbols=["600000.SH","600001.SH"]
    days=[date(2025,1,2),date(2025,1,3)]
    def write(day,value):
        folder=tmp_path/"kline_daily"/f"date={day.isoformat()}"
        folder.mkdir(exist_ok=True)
        pl.DataFrame({"symbol":symbols,"date":[day,day],"volume":[100.,100.],
            **{name:[value,value+1] for name in ("open","high","low","close")}}).write_parquet(folder/"part.parquet")
    write(days[0],10.)
    original=repo._scan_raw_daily_files
    calls=[]
    def scan(files,*args):
        calls.append(len(files))
        return original(files,*args)
    monkeypatch.setattr(repo,"_scan_raw_daily_files",scan)
    try:
        assert repo.get_theory_raw_daily(symbols,days[0],days[0]).height==2
        assert repo.get_theory_raw_daily(symbols[:1],days[0],days[0])["raw_close"].to_list()==[10.]
        write(days[1],12.)
        assert repo.get_theory_raw_daily(symbols[:1],days[0],days[1]).sort("date")["raw_close"].to_list()==[10.,12.]
        assert calls==[1,1]
        write(days[0],9.)
        assert repo.get_theory_raw_daily(symbols[:1],days[0],days[1]).sort("date")["raw_close"].to_list()==[9.,12.]
        assert calls==[1,1,1]
    finally:
        store.close()


def test_one_source_panel_supplies_three_compute_chunks(monkeypatch):
    from types import SimpleNamespace

    from app.services import memory_budget, theory_batch

    symbols = tuple(f"{600000+i}.SH" for i in range(150))
    now = datetime(2025, 1, 24, 16, tzinfo=ZoneInfo("Asia/Shanghai"))
    reads, computes = [], []
    monkeypatch.setattr(memory_budget, "memory_budget", lambda: memory_budget.MemoryBudget(8*1024**3, 4*1024**3))

    def read(members, *args, **kwargs):
        reads.append(tuple(members))
        return pl.DataFrame()

    def calculate(chunk, members, *args):
        computes.append(tuple(members))
        assert tuple(chunk.assets) == tuple(members)
        yield from ((symbol, "day", {"symbol": symbol}, None) for symbol in members)

    repo = SimpleNamespace(resolve_asset_type=lambda _: "stock", get_backtest_raw_daily=read)
    monkeypatch.setattr(theory_batch, "_calculate_chunk", calculate)
    actual = list(analyze_market(repo, symbols, ("day",), now, workers=1))
    assert reads == [symbols]
    assert list(map(len, computes)) == [64, 64, 22]
    assert [s for s, _, _ in actual] == list(symbols)

    reads.clear()
    computes.clear()
    monkeypatch.setattr(memory_budget, "memory_budget", lambda: memory_budget.MemoryBudget(1024**3, 512*1024**2))
    assert list(analyze_market(repo, symbols, ("day",), now, workers=1)) == actual
    assert list(map(len, reads)) == [64, 64, 22]

@pytest.mark.parametrize("reversal", [1, 3])
def test_swing_checkpoint_reuses_converged_rolling_window_and_corrected_prefix(reversal):
    from random import Random
    from json import dumps, loads

    rng = Random(781)
    start = date(2024, 1, 1)
    bars = [{"date": (start+timedelta(days=i)).isoformat(),
             "high": 100+sin(i/6)*12+rng.random(),
             "low": 96+sin(i/6)*12-rng.random()} for i in range(460)]
    orders = {bars[i]["date"]: "high_then_low" for i in range(10, 430, 17)}
    checkpoint = {}
    assert gann_swing_indicator(bars[:420], reversal, orders, checkpoint=checkpoint) == gann_swing_indicator(bars[:420], reversal, orders)
    checkpoint = loads(dumps(checkpoint))
    # A genuine rolling window must drop origin-dependent events and reuse
    # only the suffix after every state variable matches.
    rolled = bars[1:421]
    assert gann_swing_indicator(rolled, reversal, orders, checkpoint=checkpoint) == gann_swing_indicator(rolled, reversal, orders)
    assert checkpoint["reused_bars"] > 300
    corrected = [dict(row) for row in rolled]
    corrected[350]["high"] += 2
    assert gann_swing_indicator(corrected, reversal, orders, checkpoint=checkpoint) == gann_swing_indicator(corrected, reversal, orders)
    assert checkpoint["reused_bars"] == 349
    shortened = corrected[:120]
    assert gann_swing_indicator(shortened, reversal, orders, checkpoint=checkpoint) == gann_swing_indicator(shortened, reversal, orders)
    assert checkpoint["reused_bars"] == 119


def test_market_profile_covers_prepare_and_numerical_stages_without_changing_rows():
    from app.services import theory_batch

    calls = {"count": 0}
    def numerical_rows():
        calls["count"] += 1
        return [("600000.SH", "day", {"latest": "2025-01-01"}, None)]

    plain, ordinary = theory_batch.profile_market_call(numerical_rows, enabled=False)
    sampled, profile = theory_batch.profile_market_call(numerical_rows, enabled=True)
    assert plain == sampled and not ordinary and calls["count"] == 2
    assert profile["shard_wall_ms"] >= 0
    assert {"prepare", "chan", "wave_grammar", "wave_cross_period", "gann", "checkpoint_read", "checkpoint_commit"} <= set(profile["stages"])
