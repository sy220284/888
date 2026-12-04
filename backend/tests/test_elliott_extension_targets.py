from datetime import date, timedelta
from itertools import pairwise
from math import exp, log

from app.indicators.elliott import (
    Pivot,
    _active_extension_targets,
    _wave3_extension_amplitude,
    wave_scenarios,
)

CONFIRMED = [{"leg": "3", "status": "细分符合", "pattern": "五浪推动"}]
UNPROVEN = [{"leg": "3", "status": "未见完整直接细分", "pattern": None}]


def _bars(count, tail):
    bars = [{"date": f"2025-05-{i + 1:02d}", "open": 100.0, "high": 101.0,
             "low": 99.0, "close": 100.0, "volume": 1000} for i in range(count)]
    for index, (high, low, close) in tail.items():
        bars[index].update(high=high, low=low, close=close)
    return bars


def _up_points():
    # Wave 1: 100 -> 110 (log length log 1.1); wave 3: 104 -> 140, an
    # amplitude extension candidate (ratio ~3.12 >= 1.618).
    return [Pivot(0, 100.0, False, 0), Pivot(2, 110.0, True, 2),
            Pivot(4, 104.0, False, 4), Pivot(6, 140.0, True, 6),
            Pivot(8, 128.0, False, 8)]


def test_amplitude_gate_uses_log_lengths():
    leg1, leg3 = _wave3_extension_amplitude(_up_points())
    assert leg1 == log(110.0) - log(100.0)
    assert leg3 == log(140.0) - log(104.0)
    assert round(leg3 / leg1, 6) == 3.11878


def test_amplitude_gate_rejects_short_wave3():
    points = _up_points()
    points[3] = Pivot(6, 120.0, True, 6)  # log(120/104) < 1.618 * log(1.1)
    assert _wave3_extension_amplitude(points) is None


def test_confirmed_extension_gets_labelled_wave5_targets():
    bars = _bars(11, {9: (132.0, 129.0, 131.0), 10: (133.0, 130.0, 131.0)})
    out = _active_extension_targets(_up_points(), CONFIRMED, bars)
    assert out["evidence"] == {"leg": 3, "amplitude_ratio": 3.11878,
                               "basis": "subdivision_confirmed", "status": "confirmed"}
    leg1 = log(110.0) - log(100.0)
    expected = sorted([128.0 * exp(0.618 * leg1), 128.0 * exp(leg1)],
                      key=lambda price: abs(price - 128.0))
    assert [row["price"] for row in out["targets"]] == expected
    assert [row["relation"] for row in out["targets"]] == [
        "wave5_0.618_of_wave1", "wave5_equality_with_wave1"]
    assert round(out["targets"][1]["price"], 6) == 140.8  # equality with wave 1
    assert all(row["basis"] == "extended_wave3_subdivision_confirmed"
               and row["extension_leg"] == 3 and row["scale"] == "log"
               for row in out["targets"])


def test_amplitude_only_extension_gets_no_targets():
    bars = _bars(11, {9: (132.0, 129.0, 131.0), 10: (133.0, 130.0, 131.0)})
    out = _active_extension_targets(_up_points(), UNPROVEN, bars)
    assert out["evidence"]["basis"] == "amplitude_only"
    assert out["evidence"]["status"] == "unverified_no_subdivision_evidence"
    assert out["targets"] == []


def test_targets_already_reached_are_dropped():
    # Post-pivot bars already traded to 145: both extension targets are
    # in the past and must not be reported as live forecasts.
    bars = _bars(11, {9: (145.0, 130.0, 144.0), 10: (144.0, 138.0, 142.0)})
    out = _active_extension_targets(_up_points(), CONFIRMED, bars)
    assert out["evidence"]["status"] == "confirmed"
    assert out["targets"] == []


def _linear_bars(corners):
    # Piecewise-linear daily closes through (index, price) corners;
    # OHLC all sit on the path so strict pivots land exactly on corners.
    closes = {}
    for (i0, p0), (i1, p1) in pairwise(corners):
        for i in range(i0, i1 + 1):
            closes[i] = p0 + (p1 - p0) * (i - i0) / (i1 - i0)
    start = date(2025, 1, 1)
    return [{"date": (start + timedelta(days=i)).isoformat(), "open": closes[i],
             "high": closes[i], "low": closes[i], "close": closes[i], "volume": 1000}
            for i in sorted(closes)]


def _developing_record(result, prices):
    for record in result["recognition"] + result["active"]:
        if (record["pattern"] == "推动浪进行中" and record.get("active_leg") == "5"
                and [point["price"] for point in record["points"]] == prices):
            return record
    raise AssertionError("developing impulse record not found")


def test_wave_scenarios_confirmed_extension_targets_end_to_end():
    # Wave 3 (105 -> 150) is an amplitude extension candidate whose own
    # five-wave subdivision (105 -> 125 -> 121 -> 140 -> 136 -> 150) is
    # genuinely visible at the finer pivot radius, so the production
    # wave_scenarios path must confirm it and attach the targets.
    bars = _linear_bars([(0, 120.0), (10, 100.0), (20, 110.0), (28, 105.0),
                         (34, 125.0), (37, 121.0), (43, 140.0), (46, 136.0),
                         (52, 150.0), (62, 135.0), (72, 142.0)])
    result = wave_scenarios(bars, period="day")
    record = _developing_record(result, [100.0, 110.0, 105.0, 150.0, 135.0])
    leg1 = log(110.0) - log(100.0)
    leg3 = log(150.0) - log(105.0)
    assert record["active_extension_evidence"] == {
        "leg": 3, "amplitude_ratio": round(leg3 / leg1, 6),
        "basis": "subdivision_confirmed", "status": "confirmed"}
    expected = sorted([135.0 * exp(0.618 * leg1), 135.0 * exp(leg1)],
                      key=lambda price: abs(price - 135.0))
    assert [row["price"] for row in record["extension_targets"]] == expected
    assert [row["relation"] for row in record["extension_targets"]] == [
        "wave5_0.618_of_wave1", "wave5_equality_with_wave1"]
    assert round(record["extension_targets"][1]["price"], 6) == 148.5
    assert all(row["basis"] == "extended_wave3_subdivision_confirmed"
               and row["extension_leg"] == 3 and row["scale"] == "log"
               for row in record["extension_targets"])


def test_wave_scenarios_unproven_extension_no_crash_no_targets():
    # Same amplitude profile but wave 3 is one straight leg: nothing can
    # prove its subdivision.  The developing record must survive with
    # the amplitude-only evidence row and no targets (regression: this
    # input used to crash wave_scenarios in the subdivision recheck).
    bars = _linear_bars([(0, 120.0), (10, 100.0), (20, 110.0), (30, 105.0),
                         (45, 150.0), (55, 135.0), (65, 142.0)])
    result = wave_scenarios(bars, period="day")
    record = _developing_record(result, [100.0, 110.0, 105.0, 150.0, 135.0])
    assert record["active_extension_evidence"]["basis"] == "amplitude_only"
    assert record["active_extension_evidence"]["status"] == "unverified_no_subdivision_evidence"
    assert record["extension_targets"] == []


def test_down_impulse_targets_project_below_wave4_endpoint():
    points = [Pivot(0, 200.0, True, 0), Pivot(2, 180.0, False, 2),
              Pivot(4, 190.0, True, 4), Pivot(6, 130.0, False, 6),
              Pivot(8, 145.0, True, 8)]
    bars = _bars(11, {9: (146.0, 138.0, 140.0), 10: (144.0, 139.0, 141.0)})
    out = _active_extension_targets(points, CONFIRMED, bars)
    assert out["evidence"]["basis"] == "subdivision_confirmed"
    equality = next(row for row in out["targets"]
                    if row["relation"] == "wave5_equality_with_wave1")
    assert round(equality["price"], 6) == 130.5  # 145 * (180/200), log-space equality
    assert all(row["price"] < 145.0 for row in out["targets"])


def test_developing_impulse_prefix_does_not_weaken_completed_pattern():
    import pytest
    from app.indicators.elliott import _subdivision
    points = _up_points()
    bars = _bars(11, {})
    labels = ("0", "1", "2", "3", "4")
    rows = _subdivision("五浪推动", points, labels, bars, 1, {1:points},
                        observed_prefix=True)
    assert [row["leg"] for row in rows] == ["1", "2", "3", "4"]
    assert [row["expected"] for row in rows] == [5, 3, 5, 3]
    with pytest.raises(ValueError, match="端点数"):
        _subdivision("五浪推动", points, labels, bars, 1, {1:points})
    with pytest.raises(ValueError, match="0至4"):
        _subdivision("五浪推动", points[:-1], labels[:-1], bars, 1, {1:points},
                     observed_prefix=True)
