from datetime import date, timedelta

import pandas as pd
import pytest

from app.indicators.elliott_guidelines import guideline_score, project_channels
from app.indicators.elliott_top_down import constrain_candidates, derive_context, top_down_analysis
from app.indicators.gann_angle_study import angle_holdout, gann_regime
from app.indicators.wavecycle_targets import calculate


def test_wavecycle_targets_preserve_both_directions():
    assert calculate(100, 200, "projection", (1.,), 150, "up")["values"][0]["price"] == 250
    assert calculate(200, 100, "projection", (1.,), 150, "down")["values"][0]["price"] == 50
    assert calculate(100, 200, "retracement", (.5,))["values"][0]["price"] == 150
    with pytest.raises(ValueError):
        calculate(100, 100, "retracement")


def test_nexus_guidelines_and_channels_mirror():
    prices = [100, 120, 110, 150, 140, 160]
    days = [0, 4, 8, 12, 16, 20]
    up = guideline_score("五浪推动", prices, days, [None] * 5)
    down = guideline_score("五浪推动", [300 - p for p in prices], days, [None] * 5)
    assert up == down
    assert 0 <= up["score"] <= 1
    assert set(up["components"]) == {"fib", "time", "alternation", "channel"}
    points = [{"date": (date(2025, 1, 1) + timedelta(days=d)).isoformat(), "price": p}
              for p, d in zip(prices, days, strict=True)]
    base, accel = project_channels(points)
    assert base["slope"] == 1.25
    assert accel["target_date"] == "2025-01-25"
    assert accel["target_low"] < accel["target_high"]


def test_gann_angle_confirmation_and_frozen_slope():
    lows = [12, 11, 10, 9, 8, 9, 10, 11, 12]
    frame = pd.DataFrame({"low": lows, "close": [p + 1 for p in lows]})
    reg = gann_regime(frame, win=5, slope=.5)
    assert pd.isna(reg["line"].iloc[5])
    assert reg["line"].iloc[6] == 9
    prefix = gann_regime(frame.iloc[:7], win=5, slope=.5)
    pd.testing.assert_frame_equal(prefix, reg.iloc[:7])


def test_gann_angle_holdout_does_not_fit_on_later_prices():
    bars = [{"date": (date(2025, 1, 1) + timedelta(days=i)).isoformat(),
             "low": 20 + abs(i % 30 - 15), "close": 21 + abs(i % 30 - 15)}
            for i in range(100)]
    result = angle_holdout(bars)
    changed = [dict(row) for row in bars]
    for row in changed[60:]:
        row["close"] *= 2
        row["low"] *= 2
    assert result["samples"] > 0
    assert result["slope"] == angle_holdout(changed)["slope"]
    assert result["holdout_start"] == bars[60]["date"]


def test_top_down_rejects_wrong_direction_and_penalizes_mismatch():
    def candidate(start, end, pattern, score):
        return {"points": [{"date": "2025-01-02", "price": start},
                           {"date": "2025-02-01", "price": end}],
                "pattern": pattern, "direction": "上行" if end > start else "下行",
                "status": "价格形态候选", "targets": [], "score": score}

    parent = candidate(100, 110, "推动浪进行中", 1)
    parent["points"][-1]["date"] = "2025-01-31"
    parent.update(active_leg="3", targets=[{"price": 150}], invalidation=100)
    ctx = derive_context(parent, "month")
    assert ctx["expected_class"] == "motive"
    assert ctx["direction"] == "up"
    finer = [candidate(140, 110, "五浪推动", 10),
             candidate(110, 135, "锯齿调整", 1.2),
             candidate(110, 145, "五浪推动", 1.0)]
    ranked, verdict, _ = constrain_candidates(ctx, finer)
    assert [row["index"] for row in ranked] == [2, 1]
    assert verdict == "consistent"
    result = top_down_analysis({"month": [parent], "week": finer, "day": []})
    assert result["counts"][1]["candidate_index"] == 2
    assert result["links"][0]["verdict"] == "consistent"
    assert constrain_candidates(ctx, finer[:1])[1] == "contradiction"


def test_volume_momentum_and_fib_clusters():
    from app.indicators.elliott_market_guidelines import fib_zones, market_guidelines, momentum_series

    points = [{"date":str(i),"price":p} for i,p in enumerate([100,120,109,144,130,150])]
    bars = [{"date":str(i),"volume":v} for i,v in enumerate([100,10,20,50,20,30])]
    idx = {b["date"]:i for i,b in enumerate(bars)}
    evidence = market_guidelines("五浪推动",points,bars,[None,None,None,80,None,60],idx)
    assert evidence["volume"]["status"] == "pass"
    assert evidence["momentum"]["status"] == "pass"
    bars[5]["volume"] = None
    assert market_guidelines("五浪推动",points,bars,[None]*6,idx)["volume"]["status"] == "indeterminate"
    points[-1]["price"] = 140
    assert market_guidelines("失败五浪",points,bars,[None,None,None,80,None,60],idx)["momentum"]["status"] == "indeterminate"
    assert momentum_series(list(range(20)))[14] == 100
    zones = fib_zones([{"start":100,"end":120,"weight":1,"label":"a"},
                       {"start":100,"end":120,"weight":2,"label":"b"}],"entry")
    assert zones[0]["score"] == 3
    assert len(zones[0]["contributions"]) == 2


def test_placebo_is_seeded_and_handles_degenerate_regimes():
    from app.indicators.gann_angle_study import holdout_placebo
    n = 20
    positions = pd.Series([0,1,1,0]*5)
    returns = pd.Series([.01,-.01]*10)
    bt = {"pos":positions,"ret":returns,"spread":(positions-1)*returns,"cost_bps":2}
    valid = pd.Series([False]*10+[True]*10)
    first = holdout_placebo(bt,valid,n_draws=100)
    assert first == holdout_placebo(bt,valid,n_draws=100)
    assert 0 < first["p_value"] <= 1
    bt["pos"] = pd.Series([0]*n)
    assert holdout_placebo(bt,valid)["p_value"] is None


def test_hilo_shifted_and_lagged_holdout():
    from app.indicators.gann_hilo_study import hilo_activator,hilo_holdout
    values=[100+abs(i%20-10)*3 for i in range(160)]
    bars=[{"date":(date(2025,1,1)+timedelta(days=i)).isoformat(),
           "high":v+1,"low":v-1,"close":v} for i,v in enumerate(values)]
    frame=pd.DataFrame(bars)
    act,reg=hilo_activator(frame,period=10)
    prefix,states=hilo_activator(frame.iloc[:40],period=10)
    pd.testing.assert_series_equal(prefix,act.iloc[:40])
    pd.testing.assert_series_equal(states,reg.iloc[:40])
    assert pd.isna(act.iloc[9])
    result=hilo_holdout(bars,n_draws=20)
    assert result==hilo_holdout(bars,n_draws=20)
    assert result["scope"]=="krausz_derived_daily"
    assert any(row["samples"] for row in result["horizons"])
    assert all(row["p_value"] is None or 0<row["p_value"]<=1 for row in result["horizons"])


def test_upstream_frozen_real_etf_annotation():
    # Pinned chan-lun-core real_strict_trend_completed.json, independent manual labels.
    import json
    from pathlib import Path
    from datetime import datetime
    from chan import analyze_bars
    from app.indicators.chan_f1 import analyze_f1
    data=json.loads((Path(__file__).parent/"fixtures"/"chan_upstream_completed.json").read_text())
    case=data["cases"][0]
    bars=[{"dt":datetime.fromisoformat(row["dt"]),"open":row["open"],"high":row["high"],
           "low":row["low"],"close":row["close"],"volume":row["vol"]} for row in case["raw_rows"]]
    result=analyze_bars(bars,bi_standard=case["standard"])
    records=[[bi.direction,bi.start_index,bi.end_index,round(bi.start_value*1000),round(bi.end_value*1000)]
             for bi in result.bis]
    assert records==case["foundation"]["bis"]
    for i,count in enumerate(case["foundation"]["bis_confirmed_raw_count"]):
        prefix=analyze_bars(bars[:count],bi_standard=case["standard"])
        assert len(prefix.bis[:-1])>=i+1
        item=prefix.bis[i]
        assert [item.direction,item.start_index,item.end_index,round(item.start_value*1000),
                round(item.end_value*1000)]==records[i]
    assert "status" in analyze_f1(bars,case["standard"])


def test_next_open_replay_separates_overnight_and_entry_day_return():
    import pandas as pd
    import pytest

    from app.indicators.gann_angle_study import next_open_replay

    bars = pd.DataFrame({
        "open": [100., 200., 220., 250.], "close": [100., 220., 220., 200.],
        "high": [101., 224., 220., 253.], "low": [98., 198., 220., 194.],
    })
    desired = pd.Series([1, 0, 1, 0])
    result = next_open_replay(bars, desired, 1, 0.)
    assert result["strategy_return"] == pytest.approx(1.1 * .8 - 1)
    assert result["benchmark_return"] == pytest.approx(0.)
    assert result["turnover_events"] == 3
    assert result["one_price_assumed_fills"] == 1
    assert result["fill_assumption"] == "observed_open_ignores_order_availability"
    with pytest.raises(ValueError, match="前收盘信号"):
        next_open_replay(bars, desired, 0, 0.)
