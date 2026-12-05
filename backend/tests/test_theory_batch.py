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
    monkeypatch.setattr(screen,"screen_row",lambda payload,cutoff:{"symbol":payload["symbol"]})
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
    monkeypatch.setattr(screen,"screen_row",lambda payload,cutoff:{"symbol":payload["symbol"]})
    repo=SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path),get_backtest_raw_daily=lambda *args,**kw:pl.DataFrame({"symbol":["600000.SH"]}))
    admitted=[]
    task=screen.submit(repo,screen.TheoryScreenRequest(as_of=now.date(),symbols=["600000.SH","000001.SZ"]),lambda:admitted.append(1))
    for _ in range(300):
        result=screen.result(repo,task["task_id"])
        if result["done"]:break
        time.sleep(.01)
    assert result["done"] and not result["complete"] and result["error"] is None
    assert result["rows"]==[{"symbol":"600000.SH"}]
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
    def analyze(repo,symbols,*args,**kwargs):
        for symbol in symbols:
            if symbol=="600064.SH":
                reached.set()
                assert resume.wait(5)
            yield symbol,"day",{"symbol":symbol}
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
    actual = list(analyze_market(repo, symbols, periods, now, cutoff, workers=2))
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
                       tuple(old_identity(p) for p in [*sorted(files),status_path(root)])))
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
