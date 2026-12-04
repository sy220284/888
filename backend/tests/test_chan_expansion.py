"""Center expansion construction (upstream operators) and quasi points."""
from types import SimpleNamespace

from chan.zs import ZS

from app.indicators.chan_expansion import center_expansions, quasi_third_points


def _center(zd, zg, gg, dd, start, end):
    return ZS(zd, zg, gg, dd, start, end, "up", 3)


def _unit(start, end, low, high, start_value, end_value):
    return SimpleNamespace(start_dt=start, end_dt=end, low=low, high=high,
                           start_value=start_value, end_value=end_value)


def test_expanding_centers_are_constructed_with_connecting_range():
    prev = _center(100, 110, 115, 95, 1, 10)
    curr = _center(105, 118, 125, 100, 20, 30)
    connecting = _unit(10, 20, 102, 116, 108, 112)
    rows = center_expansions([prev, curr], [connecting])
    assert rows[0]["relation"] == "expand"
    assert rows[0]["status"] == "expanded_constructed"
    expanded = rows[0]["expanded"]
    # Three-unit overlap of [DD,GG] ranges and the connecting range.
    assert expanded["zd"] == max(prev.dd, connecting.low, curr.dd)
    assert expanded["zg"] == min(prev.gg, connecting.high, curr.gg)
    assert expanded["zd"] < expanded["zg"]


def test_continuation_centers_are_reported_not_expanded():
    prev = _center(100, 110, 115, 95, 1, 10)
    curr = _center(120, 130, 135, 118, 20, 30)  # curr.dd > prev.gg: up_continue
    rows = center_expansions([prev, curr], [])
    assert rows[0]["relation"] == "up_continue"
    assert rows[0]["status"] == "not_expanded"
    assert rows[0]["expanded"] is None


def test_quasi_third_point_is_candidate_only_until_pullback_completes():
    center = _center(100, 110, 115, 95, 1, 10)
    leave = _unit(10, 14, 104, 122, 106, 120)
    rows = quasi_third_points([center], [leave])
    assert len(rows) == 1
    assert rows[0]["kind"] == "quasi_buy3"
    assert rows[0]["status"] == "candidate"
    assert rows[0]["missing"] == "first_pullback_segment_not_completed"
    # Once a pullback segment exists after the exit, the last segment is the
    # pullback itself, not an exit: no quasi candidate is emitted.
    pullback = _unit(14, 18, 111, 121, 120, 113)
    assert quasi_third_points([center], [leave, pullback]) == []
