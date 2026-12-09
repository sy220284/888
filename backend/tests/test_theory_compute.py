"""Exact equivalence of the shared computation path with the reference rules."""
from datetime import date, timedelta
from math import sin

import numpy as np
import pandas as pd
import polars as pl
import pytest

from app.indicators.elliott import pivot_events, Pivot
from app.indicators.theory_compute import price_axis, theory_scope, bind_axis, hilo_state
from app.indicators.chan_f1 import _structure_prefixes
from app.indicators.gann_angle_study import gann_regime, confirmed_pivot_lows
from tivelo_backtest.research.matrix import build_market_data_matrix


def bars(n):
    return [{"date": (date(2001,1,1)+timedelta(days=i)).isoformat(),
             "open": p, "close": p, "high": p+.2, "low": p-.2,
             "volume": None if i%7==0 else 100.}
            for i in range(n) for p in [20+sin(i/4)+sin(i/11)*2+i/1e9]]


def reference(rows, r):
    out=[]
    for i in range(r,len(rows)-r):
        neighbors=[rows[j] for j in range(i-r,i+r+1) if j!=i]
        top=all(rows[i]["high"]>b["high"] for b in neighbors)
        bottom=all(rows[i]["low"]<b["low"] for b in neighbors)
        if top!=bottom:
            out.append(Pivot(i,rows[i]["high" if top else "low"],top,i+r))
    return out


def test_float64_matrix_and_cached_pivots_and_ranges():
    rows=bars(420)
    rows[20]["high"]=rows[19]["high"]+1e-10
    rows[21]["low"]=rows[20]["low"]
    with theory_scope() as scope:
        bind_axis(rows,"600000.SH")
        axis=price_axis(rows)
        assert axis.market.high.dtype==np.float64
        assert axis.market.field("volume_known")[0,0]==0
        assert list(axis.high)==[r["high"] for r in rows]
        for radius in (1,2,4,8,16,420):
            expected=reference(rows,radius)
            assert list(pivot_events(rows,radius))==expected
            assert list(pivot_events(rows,radius))==expected
        for first in range(0,len(rows),13):
            for last in range(first,len(rows),17):
                assert axis.interval(first,last)==(min(r["low"] for r in rows[first:last+1]),
                                                  max(r["high"] for r in rows[first:last+1]))
        # Local repeated requests no longer touch the matrix cache. A new
        # axis over the same registered immutable matrix must still hit it.
        from app.indicators.theory_compute import PriceAxis
        other = PriceAxis(rows, scope.cache, axis.market)
        for radius in (1,2,4,8,16,420):
            assert axis.pivots(radius) is axis.pivots(radius)
            np.testing.assert_array_equal(other.pivots(radius), axis.pivots(radius))
        assert scope.cache.snapshot()["hits"]>=6
    assert list(pivot_events(rows,4))==reference(rows,4)


def test_matrix_default_stays_float32():
    df=pl.DataFrame([{"symbol":"A","date":date(2020,1,1),"open":1.00000001,
                      "high":1.00000002,"low":1.,"close":1.00000001}])
    assert build_market_data_matrix(df).high.dtype==np.float32
    assert build_market_data_matrix(df,price_dtype=np.float64).high[0,0]==1.00000002


@pytest.mark.parametrize("standard",["81","106","2007-09-18"])
def test_unchanged_prefix_elision_preserves_all_confirmed_states(standard):
    from datetime import datetime
    raw=[{**{k:r[k] for k in ("open","high","low","close")},"volume":100.,
          "dt":datetime.fromisoformat(r["date"])} for r in bars(1260)]
    every=list(_structure_prefixes(raw,standard))
    updates=dict(_structure_prefixes(raw,standard,changed_only=True))
    def visible(strokes):
        return [b.to_dict() for b in strokes[:-1]]
    prev=[]
    for i, strokes in enumerate(every):
        if i in updates:
            prev=visible(updates[i])
        assert prev==visible(strokes)
    assert 1259 in updates and len(updates)<len(every)


def test_hilo_compiled_state_against_scalar_transition():
    rng=np.random.default_rng(42)
    close=rng.uniform(1,20,400)
    hi=rng.uniform(10,20,400)
    lo=rng.uniform(1,10,400)
    hi[:10]=np.nan
    lo[22]=np.nan
    line,reg=hilo_state(close,hi,lo)
    expected=np.full(400,np.nan)
    states=np.zeros(400,dtype=int)
    s=1
    for i,(c,h,l) in enumerate(zip(close,hi,lo)):
        if np.isnan(h) or np.isnan(l):
            continue
        if s==1 and c<l:
            s=-1
        elif s==-1 and c>h:
            s=1
        expected[i]=l if s==1 else h
        states[i]=s
    np.testing.assert_array_equal(line,expected)
    np.testing.assert_array_equal(reg,states)


def test_gann_vector_line_exact_and_tied_pivots():
    frame=pd.DataFrame(bars(400))
    frame.loc[10:13,"low"]=1.
    low=frame["low"].to_numpy()
    for win in (1,5,10):
        h=win//2
        expected=np.zeros(len(frame),bool)
        for i in range(h,len(frame)-h):
            expected[i]=low[i]==min(low[i-h:i+h+1])
        np.testing.assert_array_equal(confirmed_pivot_lows(frame.low,win),expected)
        lines=np.full(len(frame),np.nan)
        for i in range(len(frame)):
            eligible=np.flatnonzero(expected[:max(0,i-h+1)])
            if len(eligible):
                j=eligible[-1]
                lines[i]=low[j]+.125*(i-j)
        np.testing.assert_array_equal(gann_regime(frame,win,slope=.125)["line"],lines)

def test_chart_cache_content_revision_and_reuse():
    from app.services.three_theories import _shared_chart, _CHART_WORK
    _CHART_WORK.clear()
    rows=bars(20)
    calls=[]
    def calculate():
        calls.append(1)
        return {"value":[rows[-1]["close"]]}
    first=_shared_chart(rows,"test",calculate,False)
    assert _shared_chart(rows,"test",calculate,False) is first
    assert len(calls)==1
    rows[-1]["close"]+=1e-9
    assert _shared_chart(rows,"test",calculate,False)["value"]==[rows[-1]["close"]]
    assert len(calls)==2
    _CHART_WORK.clear()


def test_full_analysis_cache_validates_new_input_and_returns_independent_values():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from app.services.three_theories import analyze_three_theories, _ANALYSIS_WORK
    from app.services.today_research import calendar_days
    _ANALYSIS_WORK.clear()
    rows=bars(260)
    # Cache verification requires a complete, officially verified session axis.
    sessions = [r.trading_date for year in (2025, 2026) for r in calendar_days("XSHG", year)
                if r.is_open and r.trading_date <= date(2026, 11, 13)][-len(rows):]
    for row, session in zip(rows, sessions, strict=True):
        row["date"] = session.isoformat()
    class Repo:
        def resolve_asset_type(self,symbol): return "stock"
        def get_backtest_raw_daily(self,symbols,start,end,**kwargs):
            return pl.DataFrame([{"date":date.fromisoformat(r["date"]),
                                  **{"raw_"+k:r[k] for k in ("open","high","low","close","volume")}}
                                 for r in rows])
    repo=Repo()
    cutoff=date.fromisoformat(rows[-1]["date"])
    now=datetime.combine(cutoff,datetime.min.time().replace(hour=16),ZoneInfo("Asia/Shanghai"))
    a=analyze_three_theories(repo,"600000.SH","day",now,cutoff)
    b=analyze_three_theories(repo,"600000.SH","day",now,cutoff)
    assert a==b and _ANALYSIS_WORK.cache_info()["entries"]==1
    a["bars"].clear()
    original_grammar = b["elliott_grammar"].copy()
    a["elliott_grammar"].clear()
    a["chan"]["tail_state"].clear()
    assert b["bars"]
    # Force a second public assembly from the shared chart cache, not the
    # same assembled response, and verify consumers cannot mutate either.
    _ANALYSIS_WORK.clear()
    fresh = analyze_three_theories(repo,"600000.SH","day",now,cutoff)
    assert fresh["elliott_grammar"] == original_grammar
    assert fresh["chan"]["tail_state"] == b["chan"]["tail_state"]
    rows[-1]["close"]+=1e-9
    c=analyze_three_theories(repo,"600000.SH","day",now,cutoff)
    assert c["provenance"]["raw_daily_sha256"]!=b["provenance"]["raw_daily_sha256"]
    assert _ANALYSIS_WORK.cache_info()["entries"]==2
    _ANALYSIS_WORK.clear()

@pytest.mark.parametrize("standard",["81","106","2007-09-18"])
@pytest.mark.parametrize("seed",[1,42,2026])
def test_compiled_chan_matches_pinned_oracle_on_every_prefix(standard,seed):
    from datetime import datetime
    from app.indicators.chan_f1 import _reference_structure_prefixes
    from app.indicators.chan_strokes import stroke_structure
    rng=np.random.default_rng(seed)
    prices=30+np.cumsum(rng.integers(-3,4,420)*.1)
    raw=[{"dt":datetime(2000,1,1)+timedelta(days=i),"open":float(p),
          "close":float(p),"high":float(p+rng.integers(0,6)*.1),
          "low":float(p-rng.integers(0,6)*.1),"volume":100.}
         for i,p in enumerate(prices)]
    def dump(strokes):
        return [(b.to_dict(),b.fx_a.to_dict(),b.fx_b.to_dict()) for b in strokes]
    for i,(actual,reference) in enumerate(zip(_structure_prefixes(raw,standard),
                                               _reference_structure_prefixes(raw,standard),strict=True)):
        assert dump(actual)==dump(reference), i
        if i%23==0 or i==len(raw)-1:
            assert dump(actual)==dump(stroke_structure(raw[:i+1],standard)[2]), i



def test_incremental_pivots_append_slide_and_revisions_match_cold():
    import numpy as np
    from app.indicators.theory_compute import PivotPrefixStore, _strict_pivots
    store = PivotPrefixStore()
    high = np.array([5,7,6,9,4,8,6,7,5,8,8,10,5,6], dtype=float)
    low = high - 2
    dates = tuple(f"{i:02}" for i in range(len(high)))
    for radius in (1,2,3):
        cold_calls = []
        def run(start,end,h=high,l=low):
            a,b = h[start:end],l[start:end]
            def cold():
                cold_calls.append((start,end))
                return _strict_pivots(a,b,radius)
            got=store.evaluate(("symbol","day"),dates[start:end],a,b,radius,cold)
            assert np.array_equal(got,_strict_pivots(a,b,radius))
        run(0,10)
        run(0,12)
        run(1,14)
        assert len(cold_calls)==1
        revised=high.copy()
        revised[5]+=3
        run(1,14,revised,low)
        assert len(cold_calls)==2


@pytest.mark.parametrize("observation",[120,215,260])
def test_wave_screen_does_not_change_candidate_ranking_or_extension_targets(observation, monkeypatch):
    from app.indicators import elliott

    rows = bars(observation + 5)
    full = elliott.wave_scenarios(rows[:observation], post_bars=rows[observation:], period="day")

    def panel_only(*_a, **_kw):
        pytest.fail("a selection run should not calculate chart-only decorations")

    monkeypatch.setattr(elliott, "project_channels", panel_only)
    monkeypatch.setattr(elliott, "govern_scenarios", panel_only)
    selected = elliott.wave_scenarios(rows[:observation], post_bars=rows[observation:],
                                      period="day", selection_only=True)
    fields = ("pattern", "points", "known_from", "targets", "status",
              "forecast_direction", "invalidation", "guidelines", "extension_targets",
              "structural_boundary", "duration_reference", "radius")
    assert selected["active"]
    assert [{k: r.get(k) for k in fields} for r in selected["active"]] == [
        {k:r.get(k) for k in fields} for r in full["active"]]


@pytest.mark.parametrize("standard",["81","106","2007-09-18"])
def test_pen_only_context_matches_full_analysis(standard):
    from app.indicators.chan_context import tail_state
    from app.indicators.chan_strokes import analyze_chan_profile, chan_pen_tail
    from app.services.three_theories import _chan_inputs

    for count in (0,4,55,120,260):
        raw = _chan_inputs([{**r,"date":date.fromisoformat(r["date"])} for r in bars(count)])
        assert chan_pen_tail(raw, standard) == tail_state(analyze_chan_profile(raw, standard))


def test_pivot_axis_reuses_same_observation_without_prefix_revalidation(monkeypatch):
    from app.indicators import theory_compute as tc
    rows = bars(420)
    original = tc._PIVOT_PREFIXES.evaluate
    calls = []
    def counted(*args, **kwargs):
        calls.append(args[4])
        return original(*args, **kwargs)
    monkeypatch.setattr(tc._PIVOT_PREFIXES, "evaluate", counted)
    with tc.theory_scope():
        tc.bind_axis(rows, "600000.SH", ("pivot-reuse-test", "day"))
        axis = tc.price_axis(rows)
        for radius in (1, 2, 4, 8, 16):
            first = axis.pivots(radius)
            assert axis.pivots(radius) is first
            assert not first.flags.writeable
            np.testing.assert_array_equal(first, tc._strict_pivots(axis.high, axis.low, radius))
    assert calls == [1, 2, 4, 8, 16]


def test_axis_geometry_grid_matches_original_exact_coordinates():
    from app.indicators.elliott_grammar import axis_geometry_inputs, geometry_inputs, geometry_prepared
    rows = bars(420)
    with theory_scope():
        axis = price_axis(rows)
        for radius in (1, 2, 4, 8):
            pivots = list(pivot_events(rows, radius))
            for count, kinds in ((4, ("Z", "F")), (6, ("I", "L", "E", "T"))):
                for first in range(len(pivots)-count+1):
                    points = pivots[first:first+count]
                    prices = [p.price for p in points]
                    times = [p.index for p in points]
                    extrema = []
                    for a, b in zip(points, points[1:]):
                        lo, hi = axis.interval(a.index+1, b.index-1) if b.index-a.index>1 else (a.price,b.price)
                        extrema.append((min(a.price,b.price,lo,hi), max(a.price,b.price,lo,hi)))
                    optimized = axis_geometry_inputs(axis, prices, times, extrema)
                    reference = geometry_inputs(prices, times, extrema)
                    for kind in kinds:
                        assert geometry_prepared(kind, optimized) == geometry_prepared(kind, reference)
