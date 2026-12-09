from datetime import date

import pytest

from app.indicators.gann_original import (
    add_months, chart_cell, hex_ring_end, historical_angle, level_events,
    point_swing, price_divisions, reverse_comparison,
    angle_observations, reverse_swing_observation, volume_observation,
)


def test_original_grid_coordinates_and_domains():
    assert (chart_cell("m402-spiral-v1", 73)["x"], chart_cell("m402-spiral-v1", 73)["y"]) == (4, -4)
    assert (chart_cell("m402-spiral-v1", 352)["x"], chart_cell("m402-spiral-v1", 352)["y"]) == (0, -9)
    assert chart_cell("m402-spiral-v1", 75)["ray"] is None
    assert chart_cell("m402-spiral-v1", 353)["ray"] is None
    assert chart_cell("m402-spiral-v1", 362)["status"] == "out_of_domain"
    assert chart_cell("m403-column9-v1", 41)["x"] == 4
    assert chart_cell("m405-column19-v1", 181)["y"] == 9
    assert chart_cell("m400-master12-v1", 151)["status"] == "out_of_domain"
    assert chart_cell("commodities-1941-first-edition", 1)["status"] == "source_unverified"
    assert [hex_ring_end(r) for r in range(7)] == [1, 7, 19, 37, 61, 91, 127]


def test_original_price_basis_and_angles_are_separate():
    result = price_divisions(48, 60)
    quarter = next(row for row in result["levels"] if row["ratio"] == "1/4")
    assert quarter["from_low"] == 51 and quarter["from_high"] == 57
    assert result["midpoint"] == 54 and result["absolute_half_high"] == 30
    assert price_divisions(1, 386.10)["absolute_half_high"] == 193.05
    with pytest.raises(ValueError):
        price_divisions(60, 60)
    assert historical_angle("m123:price_per_time=2/1", 40, 1, 4)["price"] == 48
    assert historical_angle("m125:price_per_time=1/2", 40, 1, 4)["price"] == 42
    assert historical_angle("2x1", 40, 1, 4)["status"] == "ambiguous_scale"


def test_original_anniversaries_and_reverse_comparison():
    assert add_months(date(2024, 2, 29), 12) == date(2025, 2, 28)
    assert add_months(date(2024, 2, 29), 48) == date(2028, 2, 29)
    assert reverse_comparison(10, 5, 8, 4, False)["price_exceeded"]
    assert not reverse_comparison(8, 4, 8, 4, False)["time_exceeded"]
    assert reverse_comparison(8, 4, None, None, False)["status"] == "insufficient_data"


def test_point_chart_exact_threshold():
    rows = [{"date": str(i), "price": p} for i, p in enumerate([90, 110, 101.01, 101])]
    assert point_swing(rows[:-1], 9)["turns"] == []
    assert point_swing(rows, 9)["turns"][0]["price"] == 110
    assert point_swing(rows, 9)["direction"] == "down"


def test_old_level_break_then_retest_requires_separate_bar():
    bars = [{"date": str(i), "low": lo, "high": hi, "close": c}
            for i, (lo, hi, c) in enumerate([(98, 100, 99), (99, 102, 101), (100, 102, 101), (98, 102, 99)])]
    events = level_events(bars, [100])
    assert any(e["date"] == "1" and e["kind"] == "break_up" for e in events)
    assert not any(e["date"] == "1" and e["kind"] == "retest_held" for e in events)
    assert any(e["date"] == "2" and e["kind"] == "retest_held" for e in events)
    assert any(e["date"] == "3" and e["kind"] == "break_down" for e in events)


def test_volume_and_independent_angles():
    rows = [{"volume": v} for v in (100, 90, 110, 150)]
    assert volume_observation(rows)["ratio"] == 1.5
    rows[0]["volume"] = None
    assert volume_observation(rows)["ratio"] is None
    bars = [{"date": str(i), "low": 40, "high": 50, "close": 50} for i in range(4)]
    bars.append({"date": "4", "low": 44, "high": 47, "close": 45})
    rays = [{"ratio": "fast", "price": 48, "slope": 2},
            {"ratio": "slow", "price": 42, "slope": .5}]
    result = angle_observations(bars, 0, 3, 40, rays)
    assert result[0]["events"] == [{"date": "4", "kind": "break_down", "price": 48}]
    assert result[1]["events"] == []
    assert result[1]["position"] == "above"


def test_reverse_comparison_uses_previous_same_direction_completed_leg():
    bars = [{"date": str(i)} for i in range(16)]
    swing = {"direction": "down", "active_extreme": {"date": "15", "price": 105},
             "ambiguous_dates": [], "turns": [
                 {"date": "1", "price": 110, "kind": "top"},
                 {"date": "5", "price": 102, "kind": "bottom"},
                 {"date": "10", "price": 115, "kind": "top"}]}
    result = reverse_swing_observation(bars, swing)
    assert result["price_exceeded"] and result["time_exceeded"]
    assert not result["structure_broken"]
    swing["ambiguous_dates"] = ["8"]
    assert reverse_swing_observation(bars, swing)["status"] == "intrabar_order_unknown"


def test_square_windows_do_not_survive_early_range_break():
    from datetime import timedelta
    from app.indicators.gann import price_time_squares
    bars=[{"date":(date(2025,1,1)+timedelta(days=i)).isoformat(),
           "low":48,"high":61 if i>=8 else 60} for i in range(15)]
    anchors={"low":{"index":0,"price":48},"high":{"index":0,"price":60}}
    result=next(r for r in price_time_squares(bars,anchors,[],"day") if r["kind"]=="range")
    assert result["breached_at"]==bars[8]["date"]
    assert result["windows"][0]["axis_status"]["date"]=="cancelled"
    assert result["windows"][0]["axis_status"]["calendar_date"]=="cancelled"


def test_point_chart_first_leg_has_its_own_confirmation_without_future_leak():
    for prices, side, kind in (([100, 98, 106, 107], "up", "bottom"),
                                ([100, 102, 94, 93], "down", "top")):
        rows = [{"date": str(i), "price": price} for i, price in enumerate(prices)]
        before = point_swing(rows[:3], 9)
        assert before["direction"] is None and before["initial_turn"] is None and before["active"] is None
        result = point_swing(rows, 9)
        assert result["direction"] == side
        assert result["initial_turn"] == {
            "date": "1", "price": prices[1], "kind": kind, "confirmed_at": "3",
        }
        assert result["turns"] == []


def test_hilo_missing_latest_shifted_average_is_unknown_and_json_safe():
    import json

    from app.indicators.gann_hilo_study import hilo_holdout

    bars = [{"date": str(i), "high": 11, "low": 9, "close": 10} for i in range(30)]
    warmup = hilo_holdout(bars[:10])
    assert warmup["status"] == "insufficient_history" and warmup["direction"] is None
    bars[-2]["high"] = float("nan")
    result = hilo_holdout(bars)
    assert result["status"] == "unknown_latest"
    assert result["line"] is None and result["direction"] is None
    json.dumps(result, allow_nan=False)
    bars[-2]["high"] = 11
    bars[-1]["close"] = float("inf")
    assert hilo_holdout(bars)["direction"] is None
    json.dumps(hilo_holdout(bars), allow_nan=False)


def test_gann_angle_and_distinct_time_axis_conventions_have_provenance():
    from datetime import timedelta

    from app.indicators.gann import gann_geometry, price_time_squares

    anchor = date(2025, 1, 3)  # Friday; natural days and trading days diverge.
    sessions = [anchor + timedelta(days=offset) for offset in (0, 3, 4, 5, 6, 7, 10, 11)]
    bars = [{"date": d.isoformat(), "open": 7, "high": 7, "low": 7, "close": 7} for d in sessions]
    data = gann_geometry(bars, 0, 7, 1, 2, sessions, scale_basis="median_recent_swing_speed")
    ray = next(r for r in data["fan"] if r["ratio"] == "1×1")
    assert ray["price"] == 21
    assert data["fan_calibration"] == dict(rule_id="GANN-ANGULATION", reason="GANN-ANGULATION:median_recent_swing_speed", basis="median_recent_swing_speed",
        scope="engineering_speed_projection", unit="price_per_chart_bar")
    assert data["time_windows"][0]["calendar_date"] == "2025-01-10"
    assert data["time_windows"][0]["session_date"] == "2025-01-14"
    original = price_time_squares(bars, {"high":{"index":0,"price":7}}, sessions, "day")[0]
    assert original["time_count_modes"]["calendar"] == "anchor_included_ga29"
    assert data["time_count_modes"]["calendar"] == "anchor_excluded"
    assert original["windows"][0]["calendar_date"] == "2025-01-09"
    assert original["windows"][0]["session_date"] == "2025-01-14"
    assert original["windows"][0]["date"] == "2025-01-14"


def test_next_open_replay_unknown_never_opens_a_position_and_indices_are_checked():
    import pandas as pd

    from app.indicators.gann_angle_study import next_open_replay

    frame = pd.DataFrame({"open":[100., 110., 130., 150.], "close":[101., 111., 131., 151.],
                          "high":[102., 112., 132., 152.], "low":[99., 109., 129., 149.]})
    signals = pd.Series([float("nan"), 1., float("nan"), 0.])
    output = next_open_replay(frame,signals,1,0.)
    assert output["unknown_signal_sessions"] == 2
    assert output["turnover_events"] == 1
    assert output["strategy_return"] == pytest.approx(151/130 - 1)
    with pytest.raises(ValueError, match="索引对齐"):
        next_open_replay(frame, signals.shift(1).set_axis(range(10,14)),1,0)
    frame.loc[2,"open"] = 0
    with pytest.raises(ValueError, match="有限正数"):
        next_open_replay(frame,signals,1,0)


def test_adapted_point_threshold_does_not_backdate_evidence_before_calibration():
    from app.indicators.gann import gann_geometry
    from app.indicators.gann_original import original_analysis

    bars = [{"date":f"2025-01-0{i+1}","high":p,"low":p,"close":p,"volume":100.}
            for i,p in enumerate((10.,20.,21.,22.))]
    geometry = gann_geometry(bars,0,10,1,1)
    geometry["anchor"]["confirmed_at"] = bars[-1]["date"]
    chart = original_analysis(bars,geometry)["point_swing"]
    assert chart["initial_turn"]["threshold_reached_at"] == "2025-01-02"
    assert chart["initial_turn"]["confirmed_at"] == chart["threshold_known_at"] == "2025-01-04"


def test_next_open_array_replay_matches_scalar_reference_exactly():
    import numpy as np
    import pandas as pd
    from app.indicators.gann_angle_study import next_open_replay

    rng = np.random.default_rng(20261204)
    for n in (2, 10, 420):
        opens = rng.uniform(1, 200, n)
        closes = rng.uniform(1, 200, n)
        frame = pd.DataFrame({"open": opens, "close": closes,
                              "high": np.maximum(opens, closes), "low": np.minimum(opens, closes)})
        frame.loc[::7, ["high", "low"]] = 10.
        desired = pd.Series(rng.choice([0., 1., np.nan], n))
        for start in sorted({1, n//2, n-1}):
            for cost in (0., 2., 19.3):
                position = False
                portfolio = benchmark = 1.
                trades = one_price = unknown = 0
                for i in range(start, n):
                    row, prior = frame.iloc[i], frame.iloc[i-1]
                    overnight = float(row["open"]/prior["close"])
                    intraday = float(row["close"]/row["open"])
                    portfolio *= overnight if position else 1.
                    benchmark *= intraday*(overnight if i>start else 1.)
                    signal = desired.iloc[i-1]
                    if pd.isna(signal):
                        unknown += 1
                        target = position
                    else:
                        target = bool(signal)
                    if target != position:
                        trades += 1
                        one_price += int(row["high"] == row["low"])
                        portfolio *= 1.-cost/10000
                        position = target
                    portfolio *= intraday if position else 1.
                result = next_open_replay(frame, desired, start, cost)
                assert (result["strategy_return"], result["benchmark_return"],
                        result["turnover_events"], result["one_price_assumed_fills"],
                        result["unknown_signal_sessions"], result["end_position_open"]) == (
                        portfolio-1., benchmark-1., trades, one_price, unknown, position)


def test_hilo_placebo_sampling_preserves_every_draw_and_rng_sequence():
    import numpy as np
    from app.indicators.gann_hilo_study import _sampling_plan, _placebo_means

    values = np.random.default_rng(124)
    for draws, shapes in ((1000, ((100, 3), (98, 4), (89, 2))),
                          (37, ((800, 700), (20, 20))), (1000, ((400, 70),))):
        plan = _sampling_plan(486, draws, shapes)
        assert _sampling_plan(486, draws, shapes) is plan
        reference = np.random.default_rng(486)
        streamed = np.random.default_rng(486)
        for (population, count), indices in zip(shapes, plan, strict=True):
            returns = values.normal(size=population)
            expected = np.array([reference.choice(returns, size=count, replace=False).mean() for _ in range(draws)])
            np.testing.assert_array_equal(_placebo_means(returns, count, draws, streamed, indices), expected)
            np.testing.assert_array_equal(_placebo_means(returns, count, draws, streamed), expected)
            assert not indices.flags.writeable
        assert streamed.bit_generator.state == reference.bit_generator.state
    _sampling_plan.cache_clear()
