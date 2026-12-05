from collections import Counter
from datetime import date, timedelta
import struct

import pytest

from app.services.theory_archive import Archive, ReplayRepo, read_bin
from app.services.theory_benchmark_metrics import extrema, match_points, direction_eval, target_eval, rates, counters
from app.services.theory_market_benchmark import observed_and_future, split, observation_dates, load_labels


def fixture_archive(tmp_path):
    (tmp_path/"calendars").mkdir()
    (tmp_path/"instruments").mkdir()
    base=tmp_path/"features/sh600519"
    base.mkdir(parents=True)
    d=date(2024,1,1)
    days=[d+timedelta(days=i) for i in range(4)]
    (tmp_path/"calendars/day.txt").write_text("\n".join(x.isoformat() for x in days))
    (tmp_path/"instruments/all.txt").write_text("SH600519\t2024-01-01\t2024-01-04\n")
    for name,values in {"open":[1,1.1,1.2,1.3],"high":[1.2,1.3,1.4,1.5],
                        "low":[.9,1.,1.1,1.2],"close":[1.1,1.2,1.3,1.4],
                        "factor":[.1,.1,.2,.2],"volume":[1000,1200,700,800]}.items():
        (base/f"{name}.day.bin").write_bytes(struct.pack("<5f",0,*values))
    return Archive(tmp_path),days


def test_decode_and_future_isolation(tmp_path):
    archive,days=fixture_archive(tmp_path)
    rows,events=archive.load("SH600519")
    assert rows[0]["open"]==pytest.approx(10)
    assert rows[0]["volume"]==pytest.approx(100)
    assert events[1]["trade_date"]==days[2]
    assert events[1]["ex_factor"]==pytest.approx(2)
    repo=ReplayRepo("600519.SH",rows,events,days[1])
    assert repo.get_backtest_raw_daily(["600519.SH"],days[0],days[1]).height==2
    assert repo.get_theory_factor_events("600519.SH",days[1],"stock").height==1
    with pytest.raises(ValueError,match="future"):
        repo.get_backtest_raw_daily(["600519.SH"],days[0],days[2])
    with pytest.raises(ValueError,match="future"):
        repo.get_theory_factor_events("600519.SH",days[2],"stock")
    future=observed_and_future(rows,events,days[1],"qfq",days,"day")
    assert future[0]["open"]==pytest.approx(12)
    assert rows[2]["open"]==pytest.approx(6)


def test_binary_rejects_bad_offset(tmp_path):
    p=tmp_path/"bad.bin"
    p.write_bytes(struct.pack("<2f",1.5,1.0))
    with pytest.raises(ValueError,match="offset"):
        read_bin(p,5)


def test_independent_extrema_and_one_to_one_matching():
    bars=[{"high":p+.2,"low":p-.2} for p in [1,2,4,2,1,2,4,2,1]]
    ref=extrema(bars,2)
    assert [p[:2] for p in ref]==[(2,"top"),(4,"bottom"),(6,"top")]
    result=match_points([(1,"top",4),(2,"top",4),(6,"top",4)],ref)
    assert len(result)==2
    assert result[0][0][0]==2


def test_prediction_and_baselines_share_outcomes():
    m=Counter()
    bars=[{"close":10,"high":11,"low":9} for _ in range(20)]
    future=[{"close":12,"high":13,"low":8}]
    direction_eval(m,1,bars,future)
    target_eval(m,12,9,1,bars,future)
    assert m["direction_correct"]==1 and m["direction_n"]==1
    assert m["target_hit"]==1 and m["target_same_bar_unknown"]==1
    assert rates(m)["direction_accuracy"]==1
    assert rates(m)["shape_accuracy"] is None


def test_missing_future_session_is_not_bridged(tmp_path):
    archive,days=fixture_archive(tmp_path)
    rows,events=archive.load("SH600519")
    assert observed_and_future([rows[0],rows[1],rows[3]],events,days[1],"qfq",days,"day")==[]


def test_labels_and_time_splits(tmp_path):
    assert split(date(2015,12,31))=="development"
    assert split(date(2020,12,31))=="validation"
    assert split(date(2021,1,1))=="retrospective_holdout"
    assert not load_labels(None)
    p=tmp_path/"labels.jsonl"
    p.write_text('{"symbol":"600519.SH","period":"day","cutoff":"2024-06-28","acceptable_elliott_patterns":["五浪推动"],"reviewer":"independent","evidence":"reviewed chart"}\n')
    assert load_labels(p)[("600519.SH","day",date(2024,6,28))]=={"elliott":{"五浪推动"}}


def test_direction_uses_actual_observation_close():
    m=Counter()
    bars=[{"close":10,"high":11,"low":9} for _ in range(20)]
    direction_eval(m,1,bars,[{"close":11,"high":12,"low":10}],origin_close=12)
    assert m["direction_correct"]==0
    direction_eval(m,0,bars,[{"close":11,"high":12,"low":10}],origin_close=12)
    assert m["direction_abstained"]==1
    assert rates(m)["direction_coverage"]==.5


def test_target_uses_daily_path_and_observation_price():
    m=Counter()
    bars=[{"close":10,"high":11,"low":9} for _ in range(20)]
    target_eval(m,12,9,1,bars,[{"close":11,"high":13,"low":10},{"close":9,"high":11,"low":8}],origin_close=11)
    assert m["target_before_invalid"]==1
    assert m["target_same_bar_unknown"]==0


def test_missing_partial_week_stops_outcome(tmp_path):
    archive,days=fixture_archive(tmp_path)
    rows,events=archive.load("SH600519")
    assert observed_and_future([rows[0],rows[1],rows[3]],events,days[1],"raw",days,"week")==[]


def test_observation_grid_year_bounds():
    sessions=[date(2014,12,31),date(2019,12,31),date(2024,6,28),date(2026,12,2)]
    assert observation_dates(sessions,"quick",2019,2024)==sessions[1:3]
    assert observation_dates(sessions,"annual",2014,2019)==sessions[:2]


def test_sample_is_balanced_reproducible_and_keeps_historical_intervals():
    from app.services.theory_market_benchmark import sample_symbols
    universe={f"{venue}{i:06d}":[(date(2010,1,1),date(2020 if i<4 else 2026,12,2))]
              for venue in ("SH","SZ","BJ") for i in range(30)}
    chosen=sample_symbols(universe)
    assert len(chosen)==len(set(chosen))==36
    assert all(sum(s.startswith(venue) for s in chosen)==12 for venue in ("SH","SZ","BJ"))
    assert all(sum(s.startswith(venue) and int(s[2:])<4 for s in chosen)>=3 for venue in ("SH","SZ","BJ"))
    assert chosen==sample_symbols(dict(reversed(list(universe.items()))))


def test_sample150_contains_original_core_and_is_qfq_profile():
    from app.services.theory_market_benchmark import sample_symbols
    universe={f"{venue}{i:06d}":[(date(2010,1,1),date(2020 if i<20 else 2026,12,2))]
              for venue in ("SH","SZ","BJ") for i in range(100)}
    small=set(sample_symbols(universe))
    large=sample_symbols(universe,50)
    assert len(large)==len(set(large))==150
    assert small.issubset(large)
    assert all(sum(s.startswith(venue) for s in large)==50 for venue in ("SH","SZ","BJ"))
    assert all(sum(s.startswith(venue) and int(s[2:])<20 for s in large)>=12 for venue in ("SH","SZ","BJ"))


def test_active_wave_targets_exclude_touched_and_structurally_invalid():
    from app.indicators.elliott_active import active_projection
    bars=[{"date":f"2024-01-{i+1:02}","open":v,"high":v,"low":v,"close":v} for i,v in enumerate([10,15,12,13,14])]
    record={"developing":True,"active_leg":"3","points":[{"date":bars[i]["date"],"price":bars[i]["close"],"confirmed_at":bars[i]["date"]} for i in range(3)],
            "targets":[{"price":13},{"price":18}],"pattern":"推动浪进行中"}
    got=active_projection(record,bars)
    assert got["forecast_direction"]=="up" and got["invalidation"]==12
    assert [r["price"] for r in got["targets"]]==[18]
    assert active_projection(record,bars,[{"date":"2024-01-06","open":11,"high":14,"low":11,"close":13}]) is None
    record["targets"]=[{"price":13}]
    assert active_projection(record,bars) is None


def test_fourth_wave_direction_and_overlap_guard():
    from app.indicators.elliott_active import active_projection
    bars=[{"date":f"2024-01-{i+1:02}","open":v,"high":v,"low":v,"close":v} for i,v in enumerate([10,15,12,22,20])]
    record={"developing":True,"active_leg":"4","points":[{"date":bars[i]["date"],"price":bars[i]["close"],"confirmed_at":bars[i]["date"]} for i in range(4)],
            "targets":[{"price":18},{"price":14}],"pattern":"推动浪进行中"}
    got=active_projection(record,bars)
    assert got["forecast_direction"]=="down" and got["invalidation"]==22
    assert got["structural_boundary"]==15 and [r["price"] for r in got["targets"]]==[18]
    assert active_projection(record,bars,[{"date":"2024-01-06","open":16,"high":18,"low":14,"close":16}]) is None


def test_forecast_missing_cutoff_does_not_vote():
    from app.indicators.theory_forecasts import build_forecast
    p={"period":"day","cutoff":"2024-01-02","bars":[{"date":"2024-01-01","close":10}]}
    assert build_forecast(p,{},None,[])["status"]=="unavailable"
    assert all(v is None for v in build_forecast(p,{},None,[])["selected"].values())


def test_manual_label_gate_uses_evaluated_holdout_by_theory_not_file_rows():
    from app.services.theory_market_benchmark import manual_label_coverage

    counts={"labeled_qfq_holdout_chan":2,"labeled_qfq_holdout_elliott":3,"labeled_qfq_holdout_gann":1}
    assert manual_label_coverage(counts,2)=={
        "status":"insufficient_independent_labels","minimum_per_theory":2,
        "observations":{"chan":2,"elliott":3,"gann":1},
    }
    counts["labeled_qfq_holdout_gann"]+=1
    assert manual_label_coverage(counts,2)["status"]=="minimum_met"
    assert manual_label_coverage({})["status"]=="insufficient_independent_labels"



@pytest.mark.parametrize("direction,history,future,expected", [
    ("up", [8, 9], [15, 12, 10, 9], 1),
    ("up", [8, 9], [10, 15, 12, 9], 2),
    ("down", [15, 14], [8, 10, 12, 13], 1),
    ("down", [15, 14], [12, 8, 10, 13], 2),
])
def test_wave_duration_includes_first_two_future_bars(direction, history, future, expected):
    from app.services.theory_forward_metrics import evaluate_wave_duration
    def bars(values):
        return [{"high": v, "low": v} for v in values]
    item = {"direction": direction, "duration_reference": {
        "min_remaining_bars": expected, "max_remaining_bars": expected}}
    metric = Counter()
    evaluate_wave_duration(item, bars(future), metric, history=bars(history))
    assert metric["window_eligible"] == metric["window_hit"] == metric["window_reference"] == 1
    assert metric["window_baseline_hit"] == int(expected == 1)
    missing = Counter()
    evaluate_wave_duration(item, bars(future), missing, history=[])
    assert missing["window_outcome_unavailable"] == 1
    assert missing["window_eligible"] == 0


def test_recognition_phase_control_matches_dp_and_preserves_counts():
    from app.services.theory_recognition_diagnostics import circular_control, match_count
    from app.services.theory_benchmark_metrics import match_points
    p=[(9,"top",10,1),(13,"top",11,1),(16,"bottom",5,1)]
    r=[(10,"top",10),(14,"top",11),(17,"bottom",5)]
    got=circular_control(p,r,8,20)
    assert got["control_trials"] == 11
    assert got["control_predicted"] == 33
    assert got["control_observed_matches"] == len(match_points(p,r)) == 3
    assert got["control_matches"] == sum(len(match_points(
        [(8+(i-8+s)%12,k,v,d) for i,k,v,d in p],r)) for s in range(1,12))
    assert match_count([1,3,5],[3,4,6]) == 3
    assert 0 < got["control_tail_sum"] <= 1


def test_adaptive_radius_and_local_regime_are_scale_invariant():
    from app.services.theory_recognition_diagnostics import adaptive_radius, local_regime, instrument_group
    bars=[{"close":100+i,"high":101+i,"low":99+i} for i in range(121)]
    volatile=[*bars[:-20], *[{**b,"high":b["close"]+10,"low":b["close"]-10} for b in bars[-20:]]]
    scaled=[{k:v*5 for k,v in b.items()} for b in volatile]
    assert adaptive_radius(volatile) < adaptive_radius(bars)
    assert adaptive_radius(volatile) == adaptive_radius(scaled)
    assert local_regime(bars) == "up"
    assert local_regime(bars[:20]) == "unknown"
    assert instrument_group("SH000300") == "known_index"
    assert instrument_group("BJ920002") == "bj_archive"
