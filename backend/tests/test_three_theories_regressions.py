from datetime import date, datetime, timedelta

from chan import analyze_bars

from app.indicators.elliott import Pivot, _child_path, _record, _shape
from app.indicators.gann import gann_calendar_replay, gann_swing_indicator
from app.services.three_theories import chan_auxiliary


def test_wave_search_keeps_all_interior_pivots():
    # A five-leg path with many smaller swings inside its first leg.
    prices = [10, 11, 10.5, 12, 11.5, 13, 12.5, 14, 13.5, 15, 14.5,
              16, 15.5, 17, 16.5, 18, 12, 25, 20, 30]
    pivots = [Pivot(i, price, bool(i % 2), i) for i, price in enumerate(prices)]
    path, shape, _, bounded = _child_path(pivots[0], pivots[-1], pivots[1:-1], 5)
    assert path is not None
    assert shape.name == "五浪推动"
    assert not bounded
    assert path[0] == pivots[0] and path[-1] == pivots[-1]


def test_geometry_alone_is_not_confirmed_wave():
    prices = [10, 14, 12, 22, 16, 26]
    points = [Pivot(i, price, bool(i % 2), i) for i, price in enumerate(prices)]
    bars = [{"date": str(i)} for i in range(len(points))]
    assert _record(points, _shape(points)[0], bars, 2)["status"] == "价格形态候选"


def test_chan_auxiliary_reports_as_of_gap_state_and_warmup():
    prices = [10, 12, 13, 10, 14]
    bars = [
        {"dt": datetime(2025, 1, 1) + timedelta(days=i),
         "open": p, "high": p + .2, "low": p - .2, "close": p, "volume": 0.0}
        for i, p in enumerate(prices)
    ]
    # A reverse gap alone does not cover all intervening prices.
    jumped = chan_auxiliary(bars, analyze_bars(bars))
    assert jumped["gaps"][0]["status"] == "unfilled"
    bars[3]["high"] = 12.0
    early = chan_auxiliary(bars[:2], analyze_bars(bars[:2]))
    late = chan_auxiliary(bars, analyze_bars(bars))
    assert early["gaps"][0]["status"] == "unfilled"
    assert late["gaps"][0]["status"] == "filled_new_extreme"
    assert late["gaps"][0]["fill_dt"] == bars[3]["dt"].isoformat()
    assert early["ma_strength"] is None
    assert early["ma_periods"] == [5, 10]


def test_gann_calendar_and_session_replay_use_confirmation_calendar():
    first = date(2025, 1, 1)
    sessions = [first + timedelta(days=i) for i in range(650) if (first + timedelta(days=i)).weekday() < 5]
    bars = [{"date": day.isoformat(), "high": 10 + abs(i % 16 - 8),
             "low": 9 + abs(i % 16 - 8), "close": 9.5 + abs(i % 16 - 8)}
            for i, day in enumerate(sessions[:420])]
    known = gann_calendar_replay(bars, lambda a, c: sessions)
    assert known["calendar"]["samples"] > 0
    assert known["session"]["samples"] > 0
    for result in known.values():
        matches = sum(result[k] for k in ("both_hit", "target_only_hit", "baseline_only_hit", "neither_hit"))
        assert result["samples"] == matches
        assert result["eligible_rate"] == matches / (matches + sum(result["exclusions"].values()))
        assert result["hit_rate_delta"] == (result["target_only_hit"] - result["baseline_only_hit"]) / matches
        assert result["exclusions"]["unsettled"] > 0
    positions = {day.isoformat(): i for i, day in enumerate(sessions)}
    for row in known["session"]["windows"]:
        assert positions[row["baseline"]] - positions[row["target"]] == 5
        assert positions[row["target"]] - 2 > positions[row["confirmed_at"]]
    for row in known["calendar"]["windows"]:
        assert date.fromisoformat(row["target"]) >= date.fromisoformat(row["anchor"]) + timedelta(days=row["count"])
    unknown = gann_calendar_replay(bars, lambda a, c: [d for d in sessions if a <= d <= c])
    assert all(row["samples"] == 0 and row["unavailable_pairs"] > 0 for row in unknown.values())


def test_gann_three_day_swing_confirms_only_after_three_reversal_days():
    highs = [10, 11, 12, 13, 12, 11, 10, 9, 10, 11, 12, 14]
    bars = [{"date": str(i), "high": h, "low": h - 1} for i, h in enumerate(highs)]
    result = gann_swing_indicator(bars, 3)
    assert result["turns"][0] == {"date": "3", "price": 13, "kind": "top", "confirmed_at": "6"}
    assert result["turns"][1] == {"date": "7", "price": 8, "kind": "bottom", "confirmed_at": "10"}
    assert result["structural_break_direction"] == "up"
    assert gann_swing_indicator(bars[:6], 3)["turns"] == []
    minor = gann_swing_indicator(bars, 1)
    assert minor["turns"][0]["confirmed_at"] == "4"


def test_gann_outside_bar_does_not_invent_intraday_order():
    bars = [{"date": str(i), "high": h, "low": lo}
            for i, (h, lo) in enumerate([(10, 9), (11, 10), (12, 8), (10, 7)])]
    result = gann_swing_indicator(bars, 1)
    assert result["ambiguous_dates"] == ["2"]
    assert result["turns"] == []
    assert result["direction"] == "down"
    assert result["active_extreme"]["date"] == "3"


def test_manual_gann_scale_is_frozen_at_anchor():
    from app.services.three_theories import _gann

    start = date(2025, 1, 1)
    bars = [{"date": (start + timedelta(days=i)).isoformat(),
             "high": 20 + abs(i % 16 - 8), "low": 19 + abs(i % 16 - 8),
             "close": 19.5 + abs(i % 16 - 8)} for i in range(100)]
    anchor = start + timedelta(days=63)
    first = _gann(bars[:64], anchor, "low", None, [], "day")
    later = _gann(bars, anchor, "low", None, [], "day")
    assert first is not None and later is not None
    assert first["scale"] == later["scale"]


def test_lesson91_chart_state_and_lesson108_frozen_fractal():
    from datetime import datetime, timedelta
    from chan import analyze_bars
    from app.indicators.chan_context import compare_chart_states, latest_fractal_formation

    state = compare_chart_states({"state":[-1,1]},{"state":[-1,0]})
    assert state["stages"]["up"] == {"stage":"sick_second","severity":2}
    assert compare_chart_states({"state":None},{"state":[-1,0]})["stages"] is None
    start = datetime(2025,1,1)
    bars = [{"dt":start+timedelta(days=i),"low":lo,"high":hi,"open":(lo+hi)/2,
             "close":(lo+hi)/2,"volume":10} for i,(lo,hi) in enumerate([(8,11),(5,9),(7,10),(10,13),(11,14)])]
    result = latest_fractal_formation(bars,analyze_bars(bars),"day")
    assert result["status"] == "observed_prefix"
    assert result["range"]["kind"] == "bottom"
    assert result["state"]["phase"] == "completed"
    prefix = bars[:3]
    assert latest_fractal_formation(prefix,analyze_bars(prefix),"day")["state"]["phase"] == "constructing"


def test_gann_outside_order_changes_which_extreme_confirms_the_turn():
    bars = [{"date": str(i), "high": high, "low": low}
            for i, (high, low) in enumerate([(10, 9), (11, 10), (12, 8)])]
    high_first = gann_swing_indicator(bars, 1, {"2": "high_then_low"})
    low_first = gann_swing_indicator(bars, 1, {"2": "low_then_high"})
    assert high_first["direction"] == "down"
    assert high_first["turns"] == [{"date": "2", "price": 12, "kind": "top", "confirmed_at": "2"}]
    assert low_first["direction"] == "up"
    assert [turn["price"] for turn in low_first["turns"]] == [11, 8]
    assert high_first["ambiguous_dates"] == []
    assert high_first["ordered_outside_dates"] == ["2"]


def test_manual_anchor_known_at_does_not_move_and_breach_cancels_window():
    from app.services.three_theories import _gann

    start = date(2025, 6, 25)
    dates = [start + timedelta(days=i) for i in range(30)]
    bars = [{"date": d.isoformat(), "open": 12., "high": 14., "low": 8. if i == 10 else 10., "close": 12.}
            for i, d in enumerate(dates)]
    first = _gann(bars[:8], dates[7], "low", 1., dates, "day")
    later = _gann(bars, dates[7], "low", 1., dates, "day")
    assert first["original_squares"][0]["known_at"] == dates[7].isoformat()
    square = later["original_squares"][0]
    assert square["known_at"] == dates[7].isoformat()
    assert square["breached_at"] == dates[10].isoformat()
    assert square["windows"][0]["axis_status"]["calendar_date"] == "cancelled"
    assert later["time_windows"][0]["session_status"] == "available"
    outside = _gann(bars, dates[7], "low", 1., dates[8:11], "day")
    assert outside["time_windows"][0]["session_status"] == "calendar_uncovered"
    limited = _gann(bars, dates[7], "low", 1., dates[7:11], "day")
    assert limited["time_windows"][0]["session_status"] == "beyond_calendar"
