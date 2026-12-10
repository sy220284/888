from collections import Counter
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.indicators.chan_macd_evidence import MacdEvidence
from app.indicators.elliott import _connector_evidence
from app.indicators.elliott_grammar import geometry
from app.indicators.elliott_guidelines import classic_channel_evidence
from app.indicators.gann import gann_swing_indicator
from app.indicators.theory_search_budget import SearchBudget
from app.services.theory_forward_metrics import evaluate_wave_duration
from app.services.theory_market_benchmark import paired_gann_update

NOW = datetime(2025, 1, 1, tzinfo=UTC)


def test_macd_windows_live_and_never_use_travel_proxy(monkeypatch):
    import app.indicators.chan_macd_evidence as module

    dates = [NOW+timedelta(days=i) for i in range(10)]
    rows = [{"dt": d, "closed_dt": d, "available_dt": dates[i+1], "low": 9, "high": 18, "open": 11, "close": 11, "volume": 1}
            for i,d in enumerate(dates[:-1])]
    hist = [0, 1, 1, -1, -2, 2, 2, 99, 100]
    lines = [0, 0, .2, 0, .2, 0, 0, 0, 0]
    monkeypatch.setattr(module, "macd_series", lambda rows: (lines[:len(rows)], lines[:len(rows)], hist[:len(rows)]))
    def unit(key, a, b, p, q):
        return SimpleNamespace(level="parent", move_id=key, start_dt=dates[a], end_dt=dates[b], start_price=p, end_price=q,
                               high=max(p,q), low=min(p,q))
    a, c = [unit("A",0,2,10,17)], [unit("C",4,6,12,15)]
    assert MacdEvidence({"parent": rows}, dates[6]).compare(a,c) is None  # endpoint bar has not arrived
    assert MacdEvidence({"other": rows}, dates[-1]).compare(a,c) is None  # another level never substitutes
    book = MacdEvidence({"parent": rows}, dates[-1])
    assert book.compare(a,c) == (2,4)  # smaller price travel, stronger MACD => reject divergence
    detail, known = book.records[book._key(a,c)]
    assert known == dates[7] and detail["zero_axis_at"] == str(dates[3])
    assert detail["windows"]["b"] == [str(dates[2]),str(dates[4])]
    assert detail["axis_scope"] == "level_specific"
    assert detail["line_comparison"]["dif"] == {
        "reference": {"directional_peak": .2, "directional_change_per_bar": .1},
        "leave": {"directional_peak": .2, "directional_change_per_bar": -.1}}
    assert detail["line_comparison"]["dea"] == detail["line_comparison"]["dif"]
    mixed = MacdEvidence({None: [], "parent": rows}, dates[-1])
    assert mixed.compare(a,c) == (2,4)
    assert mixed.records[mixed._key(a,c)][0]["axis_scope"] == "level_specific"
    shared = MacdEvidence({None: rows}, dates[-1])
    assert shared.compare(a,c) == (2,4)
    assert shared.records[shared._key(a,c)][0]["axis_scope"] == "declared_input_chart"


def test_elliott_channel_is_frozen_before_wave4_and_revises_at_wave4():
    bars = [{"date": str(i), "low": 10, "high": 20} for i in range(9)]
    bars[5] = {"date": "5", "low": 16.9, "high": 17.1}
    points = [{"label": label,"date": str(i),"price": p,"confirmed_at":str(i+1)}
              for label,i,p in (("1",0,10),("2",1,9),("3",2,14),("4",5,17),("5",7,20))]
    first, revised, alternative = classic_channel_evidence(points,bars)
    assert first["status"] == "touch" and first["known_at"] == "3" and first["line_at_endpoint"] == 17
    assert revised["known_at"] == alternative["known_at"] == "6"
    assert classic_channel_evidence(points[:3],bars[:4])[0]["status"] == "endpoint_not_confirmed"
    assert {**first, "status":"endpoint_before_channel_available"} != first
    delayed = [dict(p, confirmed_at="5") if p["label"]=="3" else p for p in points]
    assert classic_channel_evidence(delayed,bars)[0]["status"] == "endpoint_before_channel_available"


def test_wave3_ratio_arithmetic_flip_exact_and_tie():
    assert geometry("I",[100,120,105,126,121,151])["status"] == "invalid"  # point lengths 20,21,30
    assert geometry("I",[100,120,105,131.25,124,155])["status"] == "geometry_pass"  # ratios 1.2,1.25,1.25
    assert geometry("I",[100,120,105,126,121,145.2])["status"] == "invalid"  # three-way ratio tie
    assert geometry("F",[100,120,99.6,110])["status"] == "review_only"


def test_connector_never_claims_label_is_proof():
    record = {"points": [{"date": str(i), "price": p, "label": label, "confirmed_at": str(i+1)}
                         for i,(p,label) in enumerate([(10,"W"),(5,"X"),(20,"Y")])]}
    limited = SearchBudget(0)
    assert _connector_evidence(record, [], limited, {}, {})[0]["status"] == "budget_exhausted"
    bars = [{"date":str(i),"low":p,"high":p,"close":p} for i,p in enumerate([10,5,20,18])]
    assert _connector_evidence(record,bars,SearchBudget(10),{}, {})[0]["status"] == "unverified"


def test_gann_three_day_confirmation_is_not_rolling_breakout():
    hs = [(10,8),(11,9),(12,10),(13,11),(12,7),(11,6),(10,5)]
    bars = [{"date":str(i),"high":h,"low":l,"close":(h+l)/2} for i,(h,l) in enumerate(hs)]
    assert gann_swing_indicator(bars[:5],3)["direction"] == "up"
    result = gann_swing_indicator(bars,3)
    assert result["direction"] == "down" and result["direction_known_at"] == "6"
    assert result["rule_profile"] == "wall_street_1949_ch7_three_consecutive"


def test_raw_pair_keeps_corp_exclusions_and_direction_denominators():
    a = {"forecast_gann": {"direction_n":1,"direction_correct":1}}
    b = {"forecast_gann": {"direction_n":1,"direction_correct":0}}
    tally = Counter()
    paired_gann_update(tally,a,b,False,False)
    paired_gann_update(tally,a,b,True,False)
    paired_gann_update(tally,a,{},False,False)
    assert tally["common_observations"] == 3 and tally["action_free_common"] == 2
    assert tally["excluded_corporate_action"] == 1
    assert tally["forecast_gann|direction_correct|paired_events_each"] == 1
    assert tally["forecast_gann|direction_correct|qfq_eligible"] == 2
    assert tally["forecast_gann|direction_correct|raw_eligible"] == 1
    assert tally["forecast_gann|direction_correct|qfq_hit"] == 1
    assert tally["forecast_gann|direction_correct|raw_hit"] == 0


def test_elliott_duration_uses_future_only_for_evaluation():
    future = [{"high":p,"low":p-1} for p in (1,2,3,6,4,3,2,1)]
    metric = Counter()
    item = {"direction":"up","duration_reference":{"min_remaining_bars":3,"max_remaining_bars":5}}
    history = [{"high":p,"low":p-1} for p in (1,1)]
    evaluate_wave_duration(item,future[:5],metric,history=history)
    evaluate_wave_duration(item,future,metric,history=history)
    assert metric == {"window_outcome_unavailable":1,"window_eligible":1,"window_reference":1,"window_hit":1,"window_baseline_hit":0}


def test_wave_invalidation_preserves_same_bar_order_ambiguity():
    from app.services.theory_forward_metrics import evaluate_wave_invalidation
    metric = Counter()
    item = {"direction":"up","targets":[12],"invalidation":8}
    evaluate_wave_invalidation(item,[{"high":13,"low":7}],metric)
    evaluate_wave_invalidation(item,[{"high":12,"low":9},{"high":11,"low":7}],metric)
    assert metric == {"eligible":2,"triggered":2,"same_bar_unknown":1,"target_first":1}


def test_paired_archive_runs_real_service_and_merge_keeps_raw_gann_only(tmp_path, monkeypatch):
    import json
    from datetime import date
    import math
    from app.services import theory_market_benchmark as benchmark
    from app.services.today_research import calendar_days

    sessions = [r.trading_date for r in calendar_days("XSHG", 2025) if r.is_open]
    active_days = sessions[:175]
    rows = [{"date": day, "low": p-.3, "high": p+.3, "open": p, "close": p, "volume": 100.}
            for i,day in enumerate(active_days) for p in [15+math.sin(i/4)]]
    assert len(rows) == 175
    class FixtureArchive:
        instruments = {"SH600519":[(sessions[0], sessions[-1])]}
        last_diagnostics = {}
        def __init__(self, _):
            self.sessions = sessions
        def load(self, key):
            assert key == "SH600519"
            return rows, [{"trade_date": active_days[0], "ex_factor": 1.0}]
    monkeypatch.setattr(benchmark,"Archive",FixtureArchive)
    monkeypatch.setattr(benchmark,"sample_symbols",lambda *a:["SH600519"])
    monkeypatch.setattr(benchmark,"observation_dates",lambda *a:[active_days[145]])
    report = tmp_path/"shard-0.json"
    benchmark.run(SimpleNamespace(data="unused",profile="sample150",shards=1,shard=0,archive_sha="1"*64,commit="abc",
                                 start_year=2025,end_year=2025,output=report,labels=None))
    summary = tmp_path/"summary.json"
    benchmark.merge(SimpleNamespace(reports=tmp_path, output=summary))
    data = json.loads(summary.read_text())
    assert data["coverage"]["successful_raw"] == data["coverage"]["successful_qfq"]
    assert data["attempted_grid_sha256_by_basis"].keys() == {"qfq","raw"}
    assert data["gann_raw_qfq_paired"]["retrospective_holdout|day|5"]["action_free_common"] == 1
    assert all(benchmark.gann_only_metric(name) for key, group in data["strata"].items()
               if key.split("|")[2] == "raw" for name in group)


def test_connector_search_counts_work_without_misreporting_private_cap_as_lane_exhaustion(monkeypatch):
    from app.indicators import elliott

    points = [{"date": "2025-01-02", "price": 10., "label": "W"},
              {"date": "2025-01-03", "price": 8., "label": "X"}]
    monkeypatch.setattr(elliott, "parse_wave_grammar", lambda bars, *, budget, **kw: {
        "partitions_examined": budget, "combinations_examined": 0,
        "budget_exhausted": True, "candidates": [],
    })
    lane = SearchBudget(60000)
    item = _connector_evidence({"points": points}, [], lane, {}, {})[0]
    assert lane.spent == 512
    assert not lane.exhausted
    assert item["status"] == "subquery_cap"

    tight = SearchBudget(40)
    item = _connector_evidence({"points": points}, [], tight, {}, {})[0]
    assert tight.spent == 40
    assert tight.exhausted
    assert item["status"] == "budget_exhausted"
