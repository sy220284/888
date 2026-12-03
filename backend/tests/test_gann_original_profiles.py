from datetime import date

import pytest

from app.indicators.gann_original import (
    add_months, chart_cell, chart_profiles, hex_ring_end, historical_angle, level_events,
    point_swing, price_divisions, reverse_comparison, risk_budget,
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
    for grid in chart_profiles():
        assert sorted(v for row in grid["rows"] for v in row) == list(range(1, grid["size"] ** 2 + 1))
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


def test_point_chart_exact_threshold_and_risk():
    rows = [{"date": str(i), "price": p} for i, p in enumerate([90, 110, 101.01, 101])]
    assert point_swing(rows[:-1], 9)["turns"] == []
    assert point_swing(rows, 9)["turns"][0]["price"] == 110
    assert point_swing(rows, 9)["direction"] == "down"
    assert risk_budget(100, 50, 48, 10, 5, 1, True)["units"] == 4
    assert risk_budget(100, 50, 48, 10, 5, 1, False)["units"] is None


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
