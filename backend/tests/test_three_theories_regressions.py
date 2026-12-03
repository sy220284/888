from datetime import datetime, timedelta

from chan import analyze_bars

from app.indicators.elliott import Pivot, _child_path, _record, _shape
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
    early = chan_auxiliary(bars[:2], analyze_bars(bars[:2]))
    late = chan_auxiliary(bars, analyze_bars(bars))
    assert early["gaps"][0]["status"] == "unfilled"
    assert late["gaps"][0]["status"] == "filled_new_extreme"
    assert early["ma_strength"] is None
    assert early["ma_periods"] == [5, 10]
