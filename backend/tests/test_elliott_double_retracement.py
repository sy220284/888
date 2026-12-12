"""Double retracement after an extended fifth wave (framework 3.1).

Elliott 1938/1946: once a subdivision-confirmed fifth-wave extension
completes, the correction may pass the extension's origin twice -- a
first retracement leg back to the origin, an intervening bounce that
re-enters the extension's price region, and a second pass -- the three
legs forming A/B/C.  The annotation is tracking evidence only; the
near-miss cases below pin down what must NOT be read as one.
"""
from datetime import date, timedelta
from itertools import pairwise

from app.indicators.elliott import (
    Pivot,
    _double_retracement_evidence,
    wave_scenarios,
)

DEGREE = {"index": 4, "name": "Intermediate", "name_zh": "中型级",
          "basis": "period_anchor_plus_nesting", "anchor_period": "day",
          "nesting": 0}


def _bars(rows):
    start = date(2025, 3, 1)
    return [{"date": (start + timedelta(days=i)).isoformat(),
             "open": o, "high": h, "low": lo, "close": c, "volume": 1000}
            for i, (o, h, lo, c) in enumerate(rows)]


def _filler(count):
    return [(100.0, 101.0, 99.0, 100.0)] * count


def _up_points():
    # Completed up impulse; wave 5 runs 112 -> 140, so the extension
    # origin (start of wave 5) is 112 and its extreme is 140.
    return [Pivot(0, 100.0, False, 0), Pivot(2, 110.0, True, 2),
            Pivot(4, 104.0, False, 4), Pivot(6, 118.0, True, 6),
            Pivot(8, 112.0, False, 8), Pivot(10, 140.0, True, 10)]


def _record(**overrides):
    record = {"pattern": "五浪推动",
              "extension": {"leg": 5, "basis": "subdivision_confirmed",
                            "status": "confirmed", "amplitude_ratio": 2.345678},
              "wave_degree": DEGREE}
    record.update(overrides)
    return record


# Post-impulse path shared by several cases: leg A falls through the
# origin 112 to 107, the bounce re-enters the region up to 122, leg C
# passes the origin again down to 105 and then closes back above it.
_FULL_POST = [
    (138.0, 139.0, 130.0, 132.0),  # 11
    (132.0, 133.0, 120.0, 124.0),  # 12
    (124.0, 125.0, 108.0, 110.0),  # 13 first reach of the origin
    (110.0, 113.0, 107.0, 109.0),  # 14 leg A extreme
    (109.0, 118.0, 109.0, 117.0),  # 15 close back above origin: bounce
    (117.0, 122.0, 116.0, 121.0),  # 16 bounce extreme
    (121.0, 121.0, 114.0, 115.0),  # 17
    (115.0, 116.0, 109.0, 110.0),  # 18 close back below origin: leg C
    (110.0, 111.0, 105.0, 106.0),  # 19 leg C extreme
    (106.0, 114.0, 105.0, 113.0),  # 20 close back above origin: C done
]


def test_double_retracement_full_sequence_exact_fields():
    bars = _bars(_filler(11) + _FULL_POST)
    out = _double_retracement_evidence(_record(), _up_points(), bars)
    assert out["extension_leg"] == 5
    assert out["degree"] == DEGREE
    assert out["extension_start"] == {"date": bars[8]["date"], "price": 112.0}
    assert out["extension_extreme"] == {"date": bars[10]["date"], "price": 140.0}
    assert out["first_pass"] == {"direction": "down", "extreme_price": 107.0,
                                 "date": bars[14]["date"]}
    assert out["bounce"] == {"direction": "up", "extreme_price": 122.0,
                             "date": bars[16]["date"], "same_bar": False}
    assert out["second_pass"] == {"direction": "down", "extreme_price": 105.0,
                                  "date": bars[19]["date"]}
    assert out["abc_formed"] is True
    assert out["status"] == "double_retracement"
    assert out["basis"] == "extended_fifth_subdivision_confirmed"


def test_first_pass_only_when_window_ends_during_bounce():
    bars = _bars(_filler(11) + _FULL_POST[:6])
    out = _double_retracement_evidence(_record(), _up_points(), bars)
    assert out["status"] == "first_pass"
    assert out["first_pass"]["extreme_price"] == 107.0
    assert out["bounce"]["extreme_price"] == 122.0
    assert out["second_pass"] is None
    assert out["abc_formed"] is False


def test_first_pass_without_bounce_at_window_end():
    bars = _bars(_filler(11) + _FULL_POST[:4])
    out = _double_retracement_evidence(_record(), _up_points(), bars)
    assert out["status"] == "first_pass"
    assert out["first_pass"] == {"direction": "down", "extreme_price": 107.0,
                                 "date": bars[14]["date"]}
    assert out["bounce"] is None
    assert out["second_pass"] is None
    assert out["abc_formed"] is False


def test_running_correction_never_reaching_origin_is_no_pass():
    # A running-style correction holds entirely above the extension
    # origin: no pass at all, however the legs wiggle.
    post = [(138.0, 139.0, 130.0, 136.0), (136.0, 138.0, 128.0, 134.0),
            (134.0, 137.0, 126.0, 133.0), (133.0, 136.0, 127.0, 135.0)]
    bars = _bars(_filler(11) + post)
    out = _double_retracement_evidence(_record(), _up_points(), bars)
    assert out["status"] == "no_pass"
    assert out["first_pass"] is None and out["bounce"] is None
    assert out["second_pass"] is None and out["abc_formed"] is False


def test_expanded_flat_overshoot_then_shallow_fall_is_no_pass():
    # Expanded-flat neighbour: the counter-move first exceeds the
    # extension extreme (146 > 140) and the later fall stops short of
    # the origin -- an overshoot is not a pass.
    post = [(141.0, 146.0, 139.0, 144.0), (144.0, 145.0, 120.0, 126.0),
            (126.0, 130.0, 118.0, 124.0)]
    bars = _bars(_filler(11) + post)
    out = _double_retracement_evidence(_record(), _up_points(), bars)
    assert out["status"] == "no_pass"
    assert out["first_pass"] is None and out["abc_formed"] is False


def test_same_bar_first_pass_and_bounce_is_flagged():
    # One bar both trades through the origin and closes back above it:
    # the intrabar order is unknowable, so the bounce is flagged.
    post = [(138.0, 139.0, 108.0, 120.0),  # 11 pass + bounce, same bar
            (120.0, 121.0, 110.0, 111.0),  # 12 close below origin: leg C
            (111.0, 115.0, 109.0, 114.0)]  # 13 close back above: C done
    bars = _bars(_filler(11) + post)
    out = _double_retracement_evidence(_record(), _up_points(), bars)
    assert out["first_pass"] == {"direction": "down", "extreme_price": 108.0,
                                 "date": bars[11]["date"]}
    assert out["bounce"] == {"direction": "up", "extreme_price": 139.0,
                             "date": bars[11]["date"], "same_bar": True}
    assert out["second_pass"] == {"direction": "down", "extreme_price": 109.0,
                                  "date": bars[13]["date"]}
    assert out["status"] == "double_retracement" and out["abc_formed"] is True


def test_down_impulse_mirror_sequence():
    points = [Pivot(0, 200.0, True, 0), Pivot(2, 180.0, False, 2),
              Pivot(4, 190.0, True, 4), Pivot(6, 168.0, False, 6),
              Pivot(8, 178.0, True, 8), Pivot(10, 140.0, False, 10)]
    post = [
        (142.0, 150.0, 141.0, 148.0),  # 11
        (148.0, 160.0, 147.0, 156.0),  # 12
        (156.0, 172.0, 155.0, 170.0),  # 13 still short of origin 178
        (170.0, 183.0, 169.0, 180.0),  # 14 first reach of the origin
        (180.0, 185.0, 175.0, 176.0),  # 15 leg A extreme; bounce begins
        (176.0, 177.0, 168.0, 170.0),  # 16 bounce extreme
        (170.0, 174.0, 169.0, 172.0),  # 17
        (172.0, 179.0, 171.0, 179.0),  # 18 close back above origin: leg C
        (179.0, 186.0, 178.0, 184.0),  # 19 leg C extreme
        (184.0, 185.0, 172.0, 174.0),  # 20 close back below: C done
    ]
    bars = _bars(_filler(11) + post)
    out = _double_retracement_evidence(_record(), points, bars)
    assert out["extension_start"] == {"date": bars[8]["date"], "price": 178.0}
    assert out["extension_extreme"] == {"date": bars[10]["date"], "price": 140.0}
    assert out["first_pass"] == {"direction": "up", "extreme_price": 185.0,
                                 "date": bars[15]["date"]}
    assert out["bounce"] == {"direction": "down", "extreme_price": 168.0,
                             "date": bars[16]["date"], "same_bar": False}
    assert out["second_pass"] == {"direction": "up", "extreme_price": 186.0,
                                  "date": bars[19]["date"]}
    assert out["status"] == "double_retracement" and out["abc_formed"] is True


def test_gates_reject_unconfirmed_or_wrong_leg_extensions():
    bars = _bars(_filler(11) + _FULL_POST)
    leg3 = _record(extension={"leg": 3, "basis": "subdivision_confirmed",
                              "status": "confirmed", "amplitude_ratio": 3.7})
    assert _double_retracement_evidence(leg3, _up_points(), bars) is None
    amplitude_only = _record(extension={
        "leg": 5, "basis": "amplitude_only",
        "status": "unverified_no_subdivision_evidence", "amplitude_ratio": 2.3})
    assert _double_retracement_evidence(amplitude_only, _up_points(), bars) is None
    other_pattern = _record(pattern="锯齿调整")
    assert _double_retracement_evidence(other_pattern, _up_points(), bars) is None
    no_followup = _bars(_filler(11))
    assert _double_retracement_evidence(_record(), _up_points(), no_followup) is None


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


def _impulse_record(result, prices):
    for record in result["recognition"] + result["active"]:
        if (record["pattern"] == "五浪推动"
                and [point["price"] for point in record["points"]] == prices):
            return record
    raise AssertionError("completed impulse record not found")


def test_wave_scenarios_double_retracement_end_to_end():
    # Wave 5 (112 -> 140) is an amplitude extension candidate whose own
    # five-wave subdivision (112 -> 124 -> 120 -> 133 -> 129 -> 140) is
    # visible at the finer pivot radius; after it completes, price falls
    # through the origin 112 to 108, bounces to 122, and passes 112 a
    # second time on the way to 105.  The lead-in leg (120 -> 100) puts
    # the impulse origin on a confirmable pivot.
    bars = _linear_bars([(0, 120.0), (10, 100.0), (20, 110.0), (28, 104.0),
                         (40, 118.0), (48, 112.0), (56, 124.0), (60, 120.0),
                         (68, 133.0), (72, 129.0), (82, 140.0), (92, 108.0),
                         (98, 122.0), (108, 105.0), (112, 115.0)])
    result = wave_scenarios(bars, period="day")
    record = _impulse_record(result, [100.0, 110.0, 104.0, 118.0, 112.0, 140.0])
    assert record["extension"]["leg"] == 5
    assert record["extension"]["basis"] == "subdivision_confirmed"
    out = record["double_retracement"]
    assert out["extension_start"] == {"date": bars[48]["date"], "price": 112.0}
    assert out["extension_extreme"] == {"date": bars[82]["date"], "price": 140.0}
    assert out["first_pass"] == {"direction": "down", "extreme_price": 108.0,
                                 "date": bars[92]["date"]}
    assert out["bounce"] == {"direction": "up", "extreme_price": 122.0,
                             "date": bars[98]["date"], "same_bar": False}
    assert out["second_pass"] == {"direction": "down", "extreme_price": 105.0,
                                  "date": bars[108]["date"]}
    assert out["abc_formed"] is True
    assert out["status"] == "double_retracement"


def test_wave_scenarios_extended_wave3_gets_no_double_retracement():
    # Same post-impulse two-pass price action, but the confirmed
    # extension is in wave 3: the canonical double retracement follows
    # a final-wave extension only, so no annotation may appear.
    bars = _linear_bars([(0, 120.0), (10, 100.0), (20, 110.0), (28, 105.0),
                         (34, 125.0), (37, 121.0), (43, 140.0), (46, 136.0),
                         (52, 150.0), (62, 135.0), (72, 158.0), (82, 120.0),
                         (88, 130.0), (96, 118.0)])
    result = wave_scenarios(bars, period="day")
    record = _impulse_record(result, [100.0, 110.0, 105.0, 150.0, 135.0, 158.0])
    assert record["extension"]["leg"] == 3
    assert record["extension"]["basis"] == "subdivision_confirmed"
    assert "double_retracement" not in record


def test_wave_scenarios_amplitude_only_fifth_gets_no_double_retracement():
    # Wave 5 is one straight long leg (amplitude candidate, no possible
    # subdivision proof) and price does pass its origin twice -- but an
    # unconfirmed extension earns no double-retracement tracking.
    bars = _linear_bars([(0, 120.0), (10, 100.0), (20, 110.0), (28, 104.0),
                         (40, 118.0), (48, 112.0), (68, 140.0), (78, 108.0),
                         (84, 122.0), (94, 105.0), (98, 115.0)])
    result = wave_scenarios(bars, period="day")
    record = _impulse_record(result, [100.0, 110.0, 104.0, 118.0, 112.0, 140.0])
    assert record["extension"]["leg"] == 5
    assert record["extension"]["basis"] == "amplitude_only"
    assert "double_retracement" not in record
