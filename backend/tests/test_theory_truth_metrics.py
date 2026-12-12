from datetime import date, timedelta
from random import Random

import pytest

from app.services.theory_truth_metrics import (
    evaluate_chan_points,
    evaluate_elliott_ranks,
    evaluate_gann_time_windows,
    forward_baseline,
    forward_excursion,
    truth_counters,
    truth_rates,
)

START = date(2025, 1, 1)


def make_bars(closes, *, spread=0.5):
    return [{"date": START + timedelta(days=i), "open": c, "close": c,
             "high": c + spread, "low": c - spread} for i, c in enumerate(closes)]


def test_forward_excursion_exact_values():
    bars = [
        {"date": START, "open": 100, "close": 100, "high": 101, "low": 99},
        {"date": START + timedelta(days=1), "open": 102, "close": 102, "high": 104, "low": 100},
        {"date": START + timedelta(days=2), "open": 105, "close": 105, "high": 106, "low": 103},
        {"date": START + timedelta(days=3), "open": 103, "close": 103, "high": 104, "low": 101},
        {"date": START + timedelta(days=4), "open": 108, "close": 108, "high": 110, "low": 107},
    ]
    up = forward_excursion(bars, 0, 1, 2)
    assert up["fwd"] == pytest.approx(0.05)
    assert up["fav"] == pytest.approx(0.06)
    assert up["adv"] == pytest.approx(0.0)
    down = forward_excursion(bars, 0, -1, 2)
    assert down["fwd"] == pytest.approx(-0.05)
    assert down["fav"] == pytest.approx(0.0)
    assert down["adv"] == pytest.approx(0.06)
    assert forward_excursion(bars, 3, 1, 2) is None


def _chan_payload(bars, cutoff_index, chan):
    payload_bars = [{**b, "date": b["date"].isoformat()} for b in bars[:cutoff_index + 1]]
    return {"cutoff": bars[cutoff_index]["date"].isoformat(), "bars": payload_bars, "chan": chan}


def test_chan_points_pen_quasi_and_f1_buckets():
    closes = [100.0] * 25 + [100.0 + (i - 24) for i in range(25, 40)]
    bars = make_bars(closes)
    def d(i):
        return bars[i]["date"].isoformat() + " 00:00:00"
    chan = {
        "buy_points": [{"type": 2, "dt": d(23), "price": 99.5}],
        "sell_points": [{"type": 1, "dt": d(10), "price": 100.5}],
        "quasi_points": [{"kind": "quasi_buy3", "center_index": 0, "leave_end_dt": d(22)}],
        "f1": {"levels": [{"level": "L1", "next_level_points": {
            "first_points": [{"kind": "buy1", "dt": d(5), "confirmed_dt": d(8), "price": 99.0}],
            "second_points": [], "third_points": []}}]},
    }
    payload = _chan_payload(bars, 24, chan)
    metrics, seen, samples = truth_counters(), set(), []
    evaluate_chan_points(payload, bars, metrics, seen, samples)
    pen = metrics["chan_pen_all"]
    assert pen["h5_n"] == 1
    assert pen["h5_hit"] == 1
    assert pen["h5_fwd_sum"] == pytest.approx(0.05)
    assert metrics["chan_pen_type2"]["h5_n"] == 1
    assert not metrics["chan_pen_type1"]  # stale pivot is never scored
    quasi = metrics["chan_quasi_buy3"]
    assert quasi["h5_n"] == 1 and quasi["h5_hit"] == 1
    f1 = metrics["chan_f1_first_points"]
    assert f1["h5_n"] == 1
    assert f1["h5_hit"] == 1  # score the close at first actual replay sighting
    assert f1["h5_fwd_sum"] == pytest.approx(0.05)
    # Dedupe: a second observation of the same payload adds nothing.
    evaluate_chan_points(payload, bars, metrics, seen, samples)
    assert metrics["chan_pen_all"]["h5_n"] == 1
    assert metrics["chan_f1_first_points"]["h5_n"] == 1
    rates = truth_rates(metrics)
    assert rates["chan_pen_all"]["h5_hit_rate"] == 1.0


def test_chan_momentum_uses_the_visible_suffix_at_long_history_cutoffs():
    bars = make_bars([100.0 + i for i in range(500)])
    payload = _chan_payload(bars, 460, {
        "buy_points": [{"type": 3, "dt": bars[459]["date"].isoformat()}],
    })
    payload["bars"] = payload["bars"][-420:]
    metrics = truth_counters()
    evaluate_chan_points(payload, bars, metrics, set(), [])
    assert metrics["chan_pen_all"]["h5_paired_n"] == 1
    assert metrics["chan_pen_all"]["h5_paired_momentum_hit"] == 1

    payload["bars"] = payload["bars"][-4:]
    metrics = truth_counters()
    evaluate_chan_points(payload, bars, metrics, set(), [])
    assert metrics["chan_pen_all"]["h5_n"] == 1
    assert metrics["chan_pen_all"]["h5_paired_n"] == 0

    payload["bars"] = []
    metrics = truth_counters()
    evaluate_chan_points(payload, bars, metrics, set(), [])
    assert not metrics


def test_chan_f1_future_confirmation_rejected():
    bars = make_bars([100.0] * 40)
    def d(i):
        return bars[i]["date"].isoformat() + " 00:00:00"
    chan = {"f1": {"levels": [{"level": "L1", "next_level_points": {
        "first_points": [{"kind": "buy1", "dt": d(5), "confirmed_dt": d(30), "price": 99.0}],
        "second_points": [], "third_points": []}}]}}
    payload = _chan_payload(bars, 24, chan)
    with pytest.raises(ValueError, match="future F1 confirmation"):
        evaluate_chan_points(payload, bars, truth_counters(), set(), [])


def test_elliott_rank_outcomes_primary_vs_alternate():
    primary_points = ["2025-01-01", "2025-01-10", "2025-01-20",
                      "2025-02-01", "2025-02-10", "2025-02-20"]
    alt_points = ["2025-01-05", "2025-01-15", "2025-01-25", "2025-02-05"]
    third_points = ["2025-02-01", "2025-02-05", "2025-02-09"]
    def identity(pattern, dates):
        return {"pattern": pattern, "points": dates}
    def record(pattern, dates, **kw):
        return {"pattern": pattern, "points": [{"date": d} for d in dates], **kw}
    scenarios = {
        "active": [
            record("五浪推动", primary_points, forecast_direction="up",
                   invalidation=90.0, targets=[{"price": 120.0}]),
            record("锯齿调整", alt_points, forecast_direction="up",
                   invalidation=96.0, targets=[{"price": 130.0}]),
        ],
        "governance": {"groups": [{
            "group": {"direction": "up", "start": "2025-01-01",
                      "end": "2025-02-20", "degree_index": 3},
            "primary": identity("五浪推动", primary_points),
            "co_leaders": [],
            "ranking": [{"identity": identity("五浪推动", primary_points)},
                        {"identity": identity("锯齿调整", alt_points)},
                        {"identity": identity("普通平台", third_points)}],
        }]},
    }
    future = [
        {"high": 115, "low": 97, "close": 110},
        {"high": 118, "low": 95, "close": 100},
        {"high": 121, "low": 100, "close": 119},
    ]
    metrics, seen = truth_counters(), set()
    evaluate_elliott_ranks(scenarios, future, metrics, seen)
    primary = metrics["elliott_rank_primary"]
    assert primary["candidates"] == 1 and primary["eligible"] == 1
    assert primary["target_first"] == 1
    alternate = metrics["elliott_rank_alternate"]
    assert alternate["candidates"] == 2 and alternate["non_actionable"] == 1
    assert alternate["eligible"] == 1 and alternate["invalidation_first"] == 1
    assert metrics["elliott_family_五浪推动"]["target_first"] == 1
    assert metrics["elliott_family_锯齿调整"]["invalidation_first"] == 1
    rates = truth_rates(metrics)
    assert rates["elliott_rank_primary"]["target_first_rate"] == 1.0
    assert rates["elliott_rank_alternate"]["invalidation_first_rate"] == 1.0


def test_gann_time_window_hit_and_miss_with_shifted_baseline():
    bars = make_bars([100.0] * 60, spread=1.0)
    bars[30] = {**bars[30], "high": 130.0}  # unique radius-2 top at index 30
    cutoff = bars[5]["date"]
    windows = [
        {"method": "anniversary_1y", "axis": "calendar_date",
         "anchor_date": "2024-06-01", "date": bars[31]["date"].isoformat()},
        {"method": "anniversary_1y", "axis": "calendar_date",
         "anchor_date": "2024-06-01", "date": bars[10]["date"].isoformat()},
        {"method": "anniversary_1y", "axis": "calendar_date",
         "anchor_date": "2024-06-01", "date": bars[31]["date"].isoformat()},
    ]
    metrics, seen = truth_counters(), set()
    evaluate_gann_time_windows(windows, bars, cutoff, metrics, seen, Random(7))
    bucket = metrics["gann_time_anniversary"]
    assert bucket["windows"] == 2  # duplicate window deduped
    assert bucket["hits"] == 1
    assert bucket["baseline_trials"] > 0
    assert metrics["gann_time_all"]["windows"] == 2
    rates = truth_rates(metrics)
    assert rates["gann_time_anniversary"]["hit_rate"] == 0.5
    assert rates["gann_time_anniversary"]["matched_windows"] == 1
    assert rates["gann_time_anniversary"]["matched_hit_rate"] == 1
    assert "effect" in rates["gann_time_anniversary"]


def test_gann_time_window_move_event_hit():
    closes = [100.0] * 25 + [106.0] * 35
    bars = make_bars(closes, spread=1.0)
    windows = [{"method": "price_time_range", "axis": "session_date",
                "anchor_date": "2025-01-03", "date": bars[27]["date"].isoformat()}]
    metrics, seen = truth_counters(), set()
    evaluate_gann_time_windows(windows, bars, bars[5]["date"], metrics, seen, Random(3))
    bucket = metrics["gann_time_price_time_square"]
    assert bucket["windows"] == 1 and bucket["hits"] == 1


def test_forward_baseline_monotone_series():
    bars = make_bars([10.0, 11.0, 12.0, 13.0, 14.0, 15.0], spread=0.0)
    result = forward_baseline(bars, horizons=(1,))
    long_side = result[1]["long"]
    assert long_side["n"] == 5
    assert long_side["hit_rate"] == 1.0
    assert long_side["median_fwd"] == pytest.approx(1 / 12)
    assert result[1]["short"]["hit_rate"] == 0.0


def test_tolerance_selection_uses_tuning_even_if_holdout_would_reverse_the_order():
    from scripts.evaluate_truth_layer import DEFAULT_TOLERANCE, select_tolerance

    trials = [
        {"tolerance": DEFAULT_TOLERANCE, "tuning": {"discrimination": 0.1, "primary_target_first_rate": 0.5}},
        {"tolerance": 0.71, "tuning": {"discrimination": 0.3, "primary_target_first_rate": 0.5},
         "holdout": {"discrimination": -0.5}},
        {"tolerance": 0.83, "tuning": {"discrimination": 0.2, "primary_target_first_rate": 0.6},
         "holdout": {"discrimination": 0.9}},
        {"tolerance": 0.97, "tuning": {"discrimination": 0.4, "primary_target_first_rate": 0.3}},
    ]
    assert select_tolerance(trials) == 0.71


def test_tuning_baseline_excludes_outcomes_after_the_split():
    from scripts.evaluate_truth_layer import pooled_baseline

    bars = make_bars([10.0 + i for i in range(12)], spread=0.0)
    split = bars[6]["date"]
    baseline = pooled_baseline({"test": bars}, bars[0]["date"], split, outcome_through=split)
    assert baseline["h5"]["long"]["n"] == 2
    assert baseline["h10"]["long"]["n"] == 0


def test_rank_trials_dedupe_observations_per_symbol(monkeypatch):
    from scripts import evaluate_truth_layer as review

    monkeypatch.setattr(review.elliott_governance, "govern_scenarios", lambda *_: {})

    def count(scenarios, future, metrics, seen):
        if "same_date_and_shape" not in seen:
            metrics["elliott_rank_primary"]["eligible"] += 1
            seen.add("same_date_and_shape")

    monkeypatch.setattr(review, "evaluate_elliott_ranks", count)
    cases = [(symbol, "tuning", [], {}, [], []) for symbol in ("A", "A", "B")]
    assert review.rank_at_tolerance(cases, "tuning", review.DEFAULT_TOLERANCE)["primary_eligible"] == 2

def test_wave_first_observation_and_first_live_projection_are_distinct():
    a = {"pattern":"平台", "points":["2025-01-01","2025-01-05"]}
    scenario = {"governance":{"groups":[{"group":{"direction":"up","start":"2025-01-01",
                "end":"2025-01-05", "degree_index":1},"primary":a,"ranking":[{"identity":a}]}]}}
    m, seen = truth_counters(), set()
    evaluate_elliott_ranks(scenario, [], m, seen)
    later = {**scenario, "active":[{"pattern":"平台", "points":[{"date": d} for d in a["points"]],
                                  "forecast_direction":"up","targets":[{"price":11}],"invalidation":8}]}
    for _ in range(2):
        evaluate_elliott_ranks(later, [{"low":9, "high":12, "close":11}], m, seen)
    assert m["elliott_rank_primary"]["candidates"] == 1
    assert m["elliott_rank_primary"]["non_actionable"] == 1
    assert m["elliott_rank_primary"]["first_actionable"] == m["elliott_rank_primary"]["target_first"] == 1


def test_gann_matched_controls_never_include_preissue_or_overlapping_window(monkeypatch):
    from app.services import theory_truth_metrics as svc
    bars = make_bars([100] * 80)
    indexes=[]
    monkeypatch.setattr(svc, "_hit", lambda events, i: indexes.append(i) or False)
    windows=[{"method":"fixed_cycle", "axis":"session_date", "anchor_date":"2025-01-01",
              "date":bars[40]["date"].isoformat()}]
    svc.evaluate_gann_time_windows(windows,bars,bars[25]["date"],truth_counters(),set(),Random(4))
    assert indexes[0] == 40 and len(indexes) == 21
    assert all(i-2>25 and abs(i-40)>4 for i in indexes[1:])


def test_joint_timing_does_not_promote_proxies_and_matching_projections_require_both_prices():
    from app.indicators.theory_forecasts import _joint_price_evidence
    from app.indicators.elliott_governance import projection_coverage
    chan = {"scope":"continuation_proxy","direction":"up"}
    gann = {"method":"main_direction","direction":"up"}
    assert _joint_price_evidence("up",chan,gann,[{"price":11}]) == "partial_evidence"
    chan["scope"]="conditional_f1_L2"
    gann["method"]="main_structural_break_direction"
    assert _joint_price_evidence("up",chan,gann,[]) == "partial_evidence"
    assert _joint_price_evidence("up",chan,gann,[{"price":11}]) == "conditional_confluence"
    a = {"pattern":"主", "points":["A","B"]}
    b = {"pattern":"备", "points":["A","C"]}
    policy = {"groups":[{"primary":a, "ranking":[{"identity":a},{"identity":b}]}]}
    def project(entry, target, stop, side="up"):
        return {"pattern":entry["pattern"],"points":[{"date":dt} for dt in entry["points"]],
                "forecast_direction":side,"targets":[{"price":target}],"invalidation":stop}
    assert projection_coverage(policy,[project(a,12,8)],10)["comparable_groups"] == 0
    assert projection_coverage(policy,[project(a,12,8),project(b,13,8)],10)["comparable_groups"] == 0
    assert projection_coverage(policy,[project(a,12,8),project(b,12,8)],10)["comparable_groups"] == 1


def test_chan_funnel_distinguishes_unclosed_units_from_unconfirmed_points():
    from app.services.three_theories import point_readiness

    assert point_readiness({"levels": []})["status"] == "no_completed_base_movement"
    assert point_readiness({"levels": [{"movements": [1, 2]}]})["status"] == "insufficient_completed_units"
    level = {"movements": [1, 2, 3], "next_level_points": {
        "first_points": [], "second_points": [], "third_points": [], "unresolved_move_ids": ["m2"]}}
    result = point_readiness({"levels": [level]})
    assert result["status"] == "chain_unconfirmed" and result["unresolved_moves"] == 1
    level["next_level_points"]["first_points"] = [{"kind": "buy1"}]
    result = point_readiness({"levels": [level]})
    assert result["status"] == "confirmed_points" and result["first_points"] == 1


def test_developing_impulse_retains_projection_without_direction_or_fallback():
    from app.indicators.theory_forecasts import build_forecast

    cutoff = "2025-01-06"
    payload = {"bars": [{"date":cutoff,"close":10,"high":11,"low":9}], "period":"day", "cutoff":cutoff}
    def points(days, labels, prices):
        return [{"date": f"2025-01-{day:02}", "label": label, "price": price}
                for day, label, price in zip(days, labels, prices, strict=True)]
    active = [{"active_leg":"5","forecast_direction":"up","direction":"上行",
               "points":points([1,2,3,4,6], "01234", [3,5,4,11,8]),
               "known_from":cutoff,"targets":[{"price":12}],"invalidation":8,
               "duration_reference":None,"pattern":"推动浪进行中","radius":2,"structural_boundary":8},
              {"active_leg":"C","forecast_direction":"up","direction":"上行",
               "points":points([2,4,6], "0AB", [7,11,8]),
               "known_from":cutoff,"targets":[{"price":13}],"invalidation":8,
               "duration_reference":None,"pattern":"平台 C 浪候选","radius":2,"structural_boundary":8}]
    result=build_forecast(payload,{"day":active},None,[],include_gann=False)
    assert result["elliott"][0]["targets"] == [12]
    assert result["elliott"][0]["scope"] == "structure_watch"
    assert result["elliott_selection_status"] == "watch_only"
    assert result["selected"]["elliott"] is None
    assert "elliott" not in result["agreement"]["directions"]
    assert result["joint_paths"][0]["status"] == "partial_evidence"
    assert build_forecast(payload,{"day":active},None,[],include_gann=False,
                          screen_only=True)["selected"]["elliott"] is None
    assert build_forecast(payload,{"day":active[1:]},None,[],include_gann=False)["selected"]["elliott"]["targets"] == [13]

    # Same range, distinct internal structure: full and screen abstain.
    alternative = {**active[1], "pattern": "锯齿 C 浪候选",
                   "points": points([2,3,6], "0AB", [7,12,8]),
                   "targets": [{"price":14}]}
    for screen_only in (False, True):
        tied = build_forecast(payload, {"day":[active[1], alternative]}, None, [],
                              include_gann=False, screen_only=screen_only)
        assert tied["elliott_selection_status"] == "tied"
        assert tied["selected"]["elliott"] is None
        assert "elliott" not in tied["agreement"]["directions"]


def test_matched_market_outcomes_stop_at_the_split_and_at_price_basis_breaks(monkeypatch):
    from types import SimpleNamespace

    from scripts import evaluate_matched_market

    rows = make_bars([100.0, 102.0, 104.0, 52.0, 53.0, 54.0])
    days = [row["date"] for row in rows]
    monkeypatch.setattr(evaluate_matched_market, "archive", SimpleNamespace(sessions=days))
    daily = dict(zip(days, rows, strict=True))
    factors = {days[3]: 2.0}
    path_from = evaluate_matched_market.path_from
    assert [b["close"] for b in path_from(daily, factors, 0, 5, "qfq", through=days[2])] == [102.0, 104.0]
    assert [b["close"] for b in path_from(daily, factors, 0, 5, "qfq")][-3:] == [104.0, 106.0, 108.0]
    assert [b["close"] for b in path_from(daily, factors, 0, 5, "raw")] == [102.0, 104.0]


def _fdr_rates(*, chan_hits=16, chan_n=36, primary=(396, 802, 374),
               co_leader=(784, 1969, 1029), gann=None):
    """Hand-built truth_rates-shaped rows for main_table_fdr tests."""
    chan = {}
    for h in (5, 10, 20):
        chan[f"h{h}_n"] = chan_n
        chan[f"h{h}_hit"] = chan_hits
    rates = {
        "chan_pen_type3": chan,
        "elliott_rank_primary": {"eligible": primary[1], "target_first": primary[0],
                                 "invalidation_first": primary[2],
                                 "target_first_rate": primary[0] / primary[1]},
        "elliott_rank_co_leader": {"eligible": co_leader[1], "target_first": co_leader[0],
                                   "invalidation_first": co_leader[2],
                                   "target_first_rate": co_leader[0] / co_leader[1]},
        "gann_time_price_time_square": gann or {
            "windows": 16338, "hits": 15913, "matched_windows": 16000,
            "matched_hits": 15580, "baseline_hits": 293093,
            "baseline_trials": 300900,
            "baseline_rate": 293093 / 300900},
    }
    return rates


def test_main_table_fdr_cells_qvalues_and_threshold():
    from app.services.theory_truth_metrics import main_table_fdr

    out = main_table_fdr({"tuning": _fdr_rates()})
    assert out["threshold"] == 0.05
    assert "BH" in out["method"] and "tuning + holdout" in out["family"]
    by_cell = {c["cell"]: c for c in out["cells"]}
    # 3 chan horizons + 2 elliott ranks + 1 gann family + 1 discrimination.
    assert len(out["cells"]) == 7
    disc = by_cell["tuning/elliott/primary_vs_co_leader"]
    assert disc["p_value"] == pytest.approx(1.964e-06, rel=0.01)
    assert disc["passes"] is True
    assert disc["rate"] == pytest.approx(396 / 802 - 784 / 1969)
    # A null-like chan cell fails; q values never exceed 1.
    assert by_cell["tuning/chan/chan_pen_type3/h5"]["passes"] is False
    assert all(0.0 <= c["q_value"] <= 1.0 for c in out["cells"])
    # Untestable rows (n=0) add no cell and do not enter m.
    empty = main_table_fdr({"tuning": {"chan_pen_type3": {"h5_n": 0, "h5_hit": 0}}})
    assert empty["cells"] == []
    assert main_table_fdr({})["cells"] == []


def test_main_table_fdr_gann_prefers_matched_and_falls_back():
    from app.services.theory_truth_metrics import main_table_fdr

    matched = main_table_fdr({"tuning": _fdr_rates()})
    cell = next(c for c in matched["cells"] if c["table"] == "gann")
    assert cell["matched"] is True
    assert cell["n"] == 16000 and cell["k"] == 15580
    legacy = _fdr_rates(gann={"windows": 16338, "hits": 15913,
                              "baseline_hits": 293093, "baseline_trials": 300900,
                              "baseline_rate": 293093 / 300900})
    cell = next(c for c in main_table_fdr({"tuning": legacy})["cells"]
                if c["table"] == "gann")
    assert cell["matched"] is False
    assert cell["n"] == 16338 and cell["k"] == 15913


def test_main_table_fdr_archived_real_data_verdicts():
    """Pin the UI-facing verdicts from the archived real-data run.

    Counts copied from ~/workspace/code-review/truth-real.json
    (sample150, 2025-06 -> 2026-09, archive sha c8f8a21d...):
    governance discrimination passes FDR in both segments, while the
    Gann time-window rows do not — the UI keeps the governance sentence
    and must carry the Gann caveat.  A fresh rerun that changes these
    counts must update this test and the UI copy together.
    """
    from app.services.theory_truth_metrics import main_table_fdr

    tuning = _fdr_rates(
        chan_hits=16, chan_n=36,
        primary=(396, 802, 374), co_leader=(784, 1969, 1029),
        gann={"windows": 16338, "hits": 15913,
              "baseline_hits": 293093, "baseline_trials": 300900,
              "baseline_rate": 293093 / 300900})
    holdout = _fdr_rates(
        chan_hits=7, chan_n=16,
        primary=(281, 488, 187), co_leader=(480, 1055, 463),
        gann={"windows": 8310, "hits": 8185,
              "baseline_hits": 121370, "baseline_trials": 123605,
              "baseline_rate": 121370 / 123605})
    out = main_table_fdr({"tuning": tuning, "holdout": holdout})
    by_cell = {c["cell"]: c for c in out["cells"]}
    assert by_cell["tuning/elliott/primary_vs_co_leader"]["passes"] is True
    assert by_cell["holdout/elliott/primary_vs_co_leader"]["passes"] is True
    assert by_cell["tuning/gann_time_price_time_square"]["passes"] is False
    assert by_cell["holdout/gann_time_price_time_square"]["passes"] is False
    assert by_cell["tuning/chan/chan_pen_type3/h5"]["passes"] is False


def test_early_observations_have_separate_causal_matched_denominators():
    from app.services.theory_truth_metrics import evaluate_early_observations, main_table_fdr
    bars = make_bars([100. + i for i in range(40)])
    cutoff = bars[19]["date"].isoformat()
    anchor = bars[15]["date"].isoformat()
    def item(**extra):
        return {"anchor_date": anchor, "observed_at": cutoff, "direction": "up", **extra}
    payload = _chan_payload(bars, 19, {"early_warning": item(status="watch")})
    payload["forecast"] = {"status": "available", "elliott": [
        item(scope="structure_watch", evidence_known_at=cutoff, pattern="推动浪进行中", points=[]),
        item(scope="active_conditional", evidence_known_at=cutoff),
    ], "gann": [item(method="main_direction", evidence_known_at=cutoff),
                 item(method="main_structural_break_direction", evidence_known_at=cutoff)]}
    metrics, seen, samples = truth_counters(), set(), []
    evaluate_early_observations(payload, bars, metrics, seen, samples)
    evaluate_early_observations(payload, bars, metrics, seen, samples)
    assert set(metrics) == {"early_chan_watch", "early_elliott_structure_watch", "early_gann_main_direction"}
    for row in metrics.values():
        assert row["observations"] == row["h5_n"] == row["h5_hit"] == row["h5_paired_n"] == 1
    assert {cell["table"] for cell in main_table_fdr({"holdout": truth_rates(metrics)})["cells"]} == {"early"}
    payload["chan"]["early_warning"]["observed_at"] = bars[20]["date"].isoformat()
    with pytest.raises(ValueError, match="未来"):
        evaluate_early_observations(payload, bars, truth_counters(), set(), [])


def test_published_wave_keeps_abstentions_and_short_unresolved_paths_separate():
    from app.services.theory_truth_metrics import evaluate_published_wave
    metrics = truth_counters()
    selected = {"direction": "up", "targets": [12], "invalidation": 8,
                "observed_at": START.isoformat(), "evidence_known_at": START.isoformat()}
    forecast = {"selected": {"elliott": selected}}
    evaluate_published_wave({}, START, [], metrics)
    evaluate_published_wave(forecast, START, [{"high": 11, "low": 9}], metrics)
    evaluate_published_wave(forecast, START, [{"high": 12, "low": 8}], metrics)
    bucket = metrics["elliott_published"]
    assert (bucket["observations"], bucket["selected"], bucket["abstained"]) == (3, 2, 1)
    assert (bucket["eligible"], bucket["same_bar_unknown"], bucket["outcome_unavailable"]) == (1, 1, 1)
