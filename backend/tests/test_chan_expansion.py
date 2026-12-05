"""Center expansion construction (upstream operators) and quasi points."""
from types import SimpleNamespace

import pytest

from chan.zs import ZS, find_zs

from app.indicators.chan_expansion import center_expansions, quasi_third_points


def _center(zd, zg, gg, dd, start, end):
    return ZS(zd, zg, gg, dd, start, end, "up", 3)


def _unit(start, end, low, high, start_value, end_value):
    return SimpleNamespace(start_dt=start, end_dt=end, low=low, high=high,
                           start_value=start_value, end_value=end_value,
                           direction="up" if end_value > start_value else "down")


def _walk(prices):
    return [_unit(i, i + 1, min(a, b), max(a, b), a, b)
            for i, (a, b) in enumerate(zip(prices, prices[1:]), start=1)]


@pytest.mark.parametrize(("tail", "second_start", "second_end", "overall_high"), [
    ([120, 113], 5, 8, 120),
    ([120, 118, 122], 6, 9, 122),
])
def test_indexed_expansion_supports_shared_exit_or_in_between_segment(
    tail, second_start, second_end, overall_high,
):
    units = _walk([110, 100, 112, 104, 116, 111, *tail])
    centers = find_zs(units)
    assert [(z.start_dt, z.end_dt) for z in centers] == [(1, 5), (second_start, second_end)]
    assert center_expansions(centers, units) == [{
        "prev_index": 0, "index": 1, "relation": "expand",
        "rule_id": "CL-CENTER-20-EXPANSION", "status": "expanded_constructed",
        "expanded": {"zd": 111, "zg": 116, "gg": overall_high, "dd": 100,
                     "start_dt": "1", "end_dt": str(second_end)},
    }]
    assert center_expansions(centers, units[:-1])[0]["expanded"] is None


@pytest.mark.parametrize("connector", [(10, 25), (31, 40)])
def test_unrelated_completed_segment_never_evidences_expansion(connector):
    prev = _center(100, 110, 115, 95, 1, 10)
    curr = _center(105, 118, 125, 100, 20, 30)
    row, = center_expansions([prev, curr], [_unit(*connector, 102, 116, 108, 112)])
    assert (row["relation"], row["status"], row["expanded"]) == (
        "expand", "expand_relation_missing_segment_evidence", None,
    )


def test_formed_centers_without_confirmed_bridge_cannot_borrow_a_later_segment():
    units = _walk([110, 100, 112, 104, 116, 111, 120, 118, 122, 113, 125])
    centers = find_zs(units)
    assert len(centers) == 2
    without_bridge = units[:4] + units[5:]
    row, = center_expansions(centers, without_bridge)
    assert row["status"] == "expand_relation_missing_segment_evidence"
    assert row["expanded"] is None


def test_later_center_extension_cannot_rewrite_frozen_expansion():
    prices = [110, 100, 112, 104, 116, 111, 120, 118, 122]
    initial, extended = _walk(prices), _walk([*prices, 113, 125])
    assert find_zs(extended)[1].gg == 125
    assert center_expansions(find_zs(initial), initial) == center_expansions(
        find_zs(extended), extended
    )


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
