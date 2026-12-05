from fractions import Fraction
from app.indicators.gann_original import fit_chart_grid, calibrated_chart_cell
from app.indicators.gann import gann_swing_indicator


def test_grid_fit_exact_tick_and_minimum_step():
    fit = fit_chart_grid("m403-column9-v1", "10.003", "19.999", "0.01")
    assert fit["origin_price"] == "10"
    assert Fraction(fit["price_per_cell"]) == Fraction("0.13")
    assert Fraction(fit["covered_high"]) >= Fraction("19.999")
    assert calibrated_chart_cell("m403-column9-v1", "10.13", origin_price=fit["origin_price"],
                                 price_per_cell=fit["price_per_cell"])["value"] == 2


def test_wide_two_day_isolated_and_causal():
    bars = [dict(date=f"{i:02}", high=100+i, low=99+i) for i in range(10)]
    bars.extend([dict(date="10", high=105, low=104), dict(date="11", high=101, low=100)])
    strict = gann_swing_indicator(bars, 3)
    alternative = gann_swing_indicator(bars, 3, wide_policy=(5, 3.0, 0.1))
    assert strict["direction"] == "up"
    assert alternative["direction"] == "down"
    assert alternative["exception_events"][0]["date"] == "11"
    assert not gann_swing_indicator(bars[:-1], 3, wide_policy=(5, 3.0, 0.1))["exception_events"]


def test_frozen_swing_band_and_evidence_family_names():
    from datetime import date, timedelta
    from app.indicators.gann import frozen_swing_iqr, gann_geometry

    first = date(2025, 1, 1)
    dates = [first + timedelta(days=i) for i in range(46)]
    bars = [{"date":day.isoformat(), "high":106., "low":101., "close":105.0625} for day in dates]
    band = frozen_swing_iqr([1.,2.,3.,4.], known_at=bars[4]["date"])
    projection = gann_geometry(bars,0,100.,-1,2.5,dates,
                               scale_basis="median_recent_swing_speed",swing_iqr=band)
    ray = next(r for r in projection["fan"] if r["ratio"]=="1×1")
    assert ray["slope_low"] == -3.25 and ray["slope_high"] == -1.75
    assert projection["fan_calibration"]["swing_iqr"] == band
    confluence = projection["confluence"]
    assert len(confluence["time_hits"]) > 1
    assert confluence["families"] == ["fixed_cycle", "modern_square_of_nine"]
    assert confluence["family_count"] == 2


def test_shared_speed_calibration_matches_independent_formula_and_frozen_anchor():
    from itertools import pairwise
    from statistics import median, quantiles
    from app.indicators.gann import calibrate_swing_speed, gann_geometry
    from datetime import date, timedelta

    points = [(0,10.),(2,14.),(5,11.),(9,19.),(12,19.),(16,25.),(21,15.),(23,27.)]
    slopes = [abs(b[1]-a[1])/(b[0]-a[0]) for a,b in pairwise(points[-7:]) if a[1]!=b[1]]
    unit, band = calibrate_swing_speed(points,known_at="2025-01-25")
    assert unit == median(slopes)
    q1,_,q3=quantiles(slopes,n=4,method="inclusive")
    assert (band["low"],band["high"],band["sample_size"]) == (q1,q3,len(slopes))
    assert calibrate_swing_speed([(1,2.),(2,2.)],known_at="x") is None
    assert calibrate_swing_speed([(1,2.),(2,3.)],known_at="x")[1]["status"]=="insufficient_anchors"
    bars=[{"date":(date(2025,1,1)+timedelta(days=i)).isoformat(),"close":20.,"high":21.,"low":19.}
          for i in range(50)]
    short=gann_geometry(bars[:25],23,27.,-1,unit,scale_basis="median_recent_swing_speed",swing_iqr=band)
    extended=gann_geometry(bars,23,27.,-1,unit,scale_basis="median_recent_swing_speed",swing_iqr=band)
    assert short["fan_calibration"] == extended["fan_calibration"]
    assert [(r["slope_low"],r["slope_high"]) for r in short["fan"]] == [(r["slope_low"],r["slope_high"]) for r in extended["fan"]]
