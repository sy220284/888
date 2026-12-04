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
