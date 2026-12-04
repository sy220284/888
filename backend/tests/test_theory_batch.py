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


def test_batch_matches_cold_individual_and_one_bulk_read():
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
    actual={(s,p):v for s,p,v in analyze_market(repo,symbols,periods,now,cutoff,price_basis="qfq")}
    assert actual==expected
    assert repo.reads==repo.factor_reads==1
    assert screen_row(actual[symbols[0],"day"],cutoff)["symbol"]==symbols[0]
    _ANALYSIS_WORK.clear();_CHART_WORK.clear()
    compact={(s,p):v for s,p,v in analyze_market(repo,symbols,periods,now,cutoff,price_basis="qfq",screen_only=True)}
    assert {k:screen_row(v,cutoff) for k,v in compact.items()}=={k:screen_row(v,cutoff) for k,v in expected.items()}
    assert all(v["section"]=="screen" and "bars" not in v for v in compact.values())
    _ANALYSIS_WORK.clear();_CHART_WORK.clear()



def test_screen_queue_reuses_result_and_isolates_scope(tmp_path,monkeypatch):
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
    monkeypatch.setattr(screen,"analyze_market",lambda *args,**kwargs:iter([("600000.SH","day",{"symbol":"600000.SH"})]))
    monkeypatch.setattr(screen,"screen_row",lambda payload,cutoff:{"symbol":payload["symbol"]})
    repo=SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path),get_backtest_raw_daily=lambda *args,**kw:pl.DataFrame({"symbol":["600000.SH"]}))
    admitted=[]
    task=screen.submit(repo,screen.TheoryScreenRequest(as_of=now.date(),symbols=["600000.SH","000001.SZ"]),lambda:admitted.append(1))
    for _ in range(300):
        result=screen.result(repo,task["task_id"])
        if result["done"]:break
        time.sleep(.01)
    assert result["complete"] and result["rows"]==[{"symbol":"600000.SH"}]
    assert result["absent"]==["000001.SZ"] and result["total"]==2
    again=screen.submit(repo,screen.TheoryScreenRequest(as_of=now.date(),symbols=["600000.SH","000001.SZ"]),lambda:admitted.append(1))
    assert again==task and admitted==[1]
    assert screen.result(SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path/"other")),task["task_id"]) is None
