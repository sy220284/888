"""Forecast candidates carry an explicit trigger leg (date + price).

Trigger sources are existing engine data only: Chan F1 / pen point
confirmation, the Elliott active leg's last point, the Gann structural
break event (or the direction state's last turn). Geometry-only
projections have no trigger.
"""
from app.indicators.theory_forecasts import build_forecast


def _bars():
    closes = [10, 9.5, 10, 10.5, 11, 10.5, 10.5, 11, 11.5, 12]
    return [{"date": f"2025-01-{i + 1:02}", "open": c, "close": c,
             "high": c + 0.5, "low": c - 0.5} for i, c in enumerate(closes)]


def _payload():
    return {
        "bars": _bars(), "period": "day", "cutoff": "2025-01-10",
        "chan": {"f1": {"levels": [{"level": "L1", "next_level_points": {
            "first_points": [{"kind": "buy1", "dt": "2025-01-06 00:00:00",
                              "confirmed_dt": "2025-01-08 00:00:00", "price": 9.0}],
            "second_points": [], "third_points": []}}]}},
        "gann_trend_indicators": {"main": {
            "direction": "up", "structural_break_direction": "up",
            "direction_known_at": "2025-01-07",
            "turns": [
                {"kind": "bottom", "date": "2025-01-02", "price": 9.5, "confirmed_at": "2025-01-03"},
                {"kind": "top", "date": "2025-01-05", "price": 11, "confirmed_at": "2025-01-06"},
                {"kind": "bottom", "date": "2025-01-08", "price": 10, "confirmed_at": "2025-01-09"}],
            "breaks": [{"date": "2025-01-09", "direction": "up", "level": 10.8, "price": 11}]}},
    }


def _active_c():
    points = [{"date": f"2025-01-{day:02}", "label": label, "price": price}
              for day, label, price in zip((2, 4, 6), "0AB", (7, 11, 8), strict=True)]
    return {"active_leg": "C", "forecast_direction": "up", "direction": "上行",
            "points": points, "known_from": "2025-01-06",
            "targets": [{"price": 13}], "invalidation": 8,
            "duration_reference": None, "pattern": "平台 C 浪候选",
            "radius": 2, "structural_boundary": 8}


def test_trigger_leg_for_chan_elliott_and_gann():
    result = build_forecast(_payload(), {"day": [_active_c()]}, None, [])
    assert result["chan"][0]["trigger"] == {"date": "2025-01-08 00:00:00", "price": 9.0}
    assert result["selected"]["elliott"]["trigger"] == {"date": "2025-01-06", "price": 8}
    assert result["gann"][0]["method"] == "main_structural_break_direction"
    assert result["gann"][0]["trigger"] == {"date": "2025-01-09", "price": 10.8}
    # The quadruplet survives the screen-only projection.
    screen = build_forecast(_payload(), {"day": [_active_c()]}, None, [], screen_only=True)
    assert screen["selected"]["chan"]["trigger"] == {"date": "2025-01-08 00:00:00", "price": 9.0}
    assert screen["selected"]["elliott"]["trigger"] == {"date": "2025-01-06", "price": 8}
    assert screen["selected"]["gann"]["trigger"] == {"date": "2025-01-09", "price": 10.8}


def test_structural_primary_without_valid_projection_does_not_claim_forecast():
    invalid = {**_active_c(), "targets": [{"price": 11}]}
    alternate = {**_active_c(), "points": _active_c()["points"][1:], "targets": [{"price": 14}]}
    for screen_only in (False, True):
        result = build_forecast(_payload(), {"day": [invalid, alternate]}, None, [],
                                screen_only=screen_only)
        assert result["elliott_selection_status"] == "no_valid_projection"
        assert result["selected"]["elliott"] is None
        assert "elliott" not in result["agreement"]["directions"]
