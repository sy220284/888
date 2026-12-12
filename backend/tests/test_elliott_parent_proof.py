from datetime import date, timedelta
from itertools import pairwise

import pytest

from app.indicators.elliott_parent_proof import audit_parent_legs, root_visit_status


def nested_zigzag(sign):
    levels = [110, 100, 115, 108, 135, 123, 150, 130, 140, 125,
              140, 133, 159, 147, 175, 167]
    values = [200 + sign * (left + (right - left) * j / 4 - 100)
              for left, right in pairwise(levels) for j in range(4)]
    values.append(200 + sign * (levels[-1] - 100))
    dates = [(date(2024, 1, 1) + timedelta(days=i)).isoformat() for i in range(len(values))]
    bars = [{"date": day, "open": value, "close": value, "high": value+.1, "low": value-.1}
            for day, value in zip(dates, values, strict=True)]
    return bars, tuple(dates[i*4] for i in (1, 6, 9, 14))


@pytest.mark.parametrize("sign", [1, -1])
def test_fixed_parent_checks_child_roles_without_using_future_terminal(sign):
    bars, anchors = nested_zigzag(sign)
    side = "up" if sign == 1 else "down"
    early = audit_parent_legs(bars[:57], "Z", side, anchors, budget=1800)
    assert early["status"] == "endpoint_not_confirmed"
    report = audit_parent_legs(bars, "Z", side, anchors, budget=1800)
    assert report["geometry"] == "geometry_pass"
    assert [r["role"] for r in report["legs"]] == ["Z.A", "Z.B", "Z.C"]
    assert report["spent"] <= 1800
    assert all(row["spent"] <= row["limit"] == 600 for row in report["legs"])
    assert report["status"] == "child_geometry_at_leaf_grain"
    assert report["known_from"] > anchors[-1]


def test_leg_cap_is_not_reported_as_a_failed_child():
    bars, anchors = nested_zigzag(1)
    result = audit_parent_legs(bars, "Z", "up", anchors, budget=3, pivot_limit=4)
    assert result["spent"] <= 3
    assert any(leg["status"] == "search_incomplete" for leg in result["legs"])
    assert result["status"] == "search_incomplete"


def test_root_coverage_uses_actual_completed_intervals_and_exact_path():
    _, anchors = nested_zigzag(1)
    start, end = anchors[0], anchors[-1]
    root = {"covered_ranges": [{"end": end, "completed_starts": [], "partial_start": start}],
            "candidates": []}
    assert root_visit_status(root, "Z", "up", anchors) == "interval_search_partial"
    root["covered_ranges"][0].update(completed_starts=[start], partial_start=None)
    assert root_visit_status(root, "Z", "up", anchors) == "interval_examined_exact_path_not_retained"
    root["candidates"] = [{"family": "Z", "direction": "down", "status": "recursive_pass",
                           "endpoints": [{"date": day} for day in anchors]}]
    assert root_visit_status(root, "Z", "up", anchors) == "interval_examined_exact_path_not_retained"
    root["candidates"][0]["direction"] = "up"
    assert root_visit_status(root, "Z", "up", anchors) == "exact_path_retained"


def test_leg_reports_when_native_bars_cannot_show_its_minimum_endpoints():
    bars, anchors = nested_zigzag(1)
    thin = bars[:25] + bars[36:]  # B leg retains only its two known boundaries.
    result = audit_parent_legs(thin, "Z", "up", anchors)
    b = result["legs"][1]
    assert b["axis_bar_count"] == 2
    assert b["minimum_child_endpoints"] == 4
    assert b["status"] == "time_resolution_insufficient"
    assert b["spent"] == 0
    assert result["status"] == "child_evidence_missing_on_tested_axis"
