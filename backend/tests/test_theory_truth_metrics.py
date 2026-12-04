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
    assert f1["h5_hit"] == 0  # flat path: forward return is exactly zero
    assert f1["h5_fwd_sum"] == pytest.approx(0.0)
    # Dedupe: a second observation of the same payload adds nothing.
    evaluate_chan_points(payload, bars, metrics, seen, samples)
    assert metrics["chan_pen_all"]["h5_n"] == 1
    assert metrics["chan_f1_first_points"]["h5_n"] == 1
    rates = truth_rates(metrics)
    assert rates["chan_pen_all"]["h5_hit_rate"] == 1.0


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
