"""Hierarchical wave paths: a structure's position inside its parent leg,
composed down the month -> week -> day chain (e.g. "III-[3]").

Paths are display/bookkeeping only.  Reconciled paths require exact
direct-child coverage; top-down paths require the child to survive the
parent-leg context constraint, which itself only starts at the parent
leg's confirmation date.
"""
from app.indicators.elliott_cross_period import reconcile_month_through_weeks, reconcile_period
from app.indicators.elliott_top_down import top_down_analysis


def _search(a, b, families, final):
    return {"search_receipt": {"exhausted": False}, "search_bounded": False, "endpoint_status": "exact", "candidates": [
        {"family": families[0], "status": "recursive_pass",
         "confirmed_at": "2025-01-20", "score": .9},
    ]}


def _points(count):
    return [{"date": f"2025-01-{i:02d}", "price": 10 + i} for i in range(1, count + 1)]


def test_reconciled_impulse_legs_carry_degree_styled_path():
    parent = {"family": "I", "confirmed_at": "2025-01-20"}
    result = reconcile_period(parent, "month", [], _search, mapped=_points(6))
    assert result["status"] == "exact_direct_children"
    # Month anchors at Cycle degree, whose motive notation is roman.
    assert [leg["wave_path"] for leg in result["legs"]] == ["I", "II", "III", "IV", "V"]
    assert all(leg["wave_path_basis"] == "reconciled" for leg in result["legs"])


def test_reconciled_corrective_and_combination_segments():
    zigzag = reconcile_period({"family": "Z", "confirmed_at": "2025-01-20"},
                              "week", [], _search, mapped=_points(4))
    assert zigzag["status"] == "exact_direct_children"
    # Week anchors at Primary degree, whose corrective notation is [A]-[C].
    assert [leg["wave_path"] for leg in zigzag["legs"]] == ["[A]", "[B]", "[C]"]

    combo = reconcile_period({"family": "MZ", "confirmed_at": "2025-01-20"},
                             "week", [], _search, mapped=_points(4))
    assert combo["status"] == "exact_direct_children"
    # Combination components are named by role, not by A/B/C positions.
    assert [leg["wave_path"] for leg in combo["legs"]] == ["W", "X", "Y"]


def test_parent_wave_path_prefix_is_extended_not_replaced():
    parent = {"family": "Z", "confirmed_at": "2025-01-20", "wave_path": "III"}
    result = reconcile_period(parent, "week", [], _search, mapped=_points(4))
    assert [leg["wave_path"] for leg in result["legs"]] == ["III-[A]", "III-[B]", "III-[C]"]


def test_unproven_reconciliation_has_no_path():
    def empty_search(a, b, families, final):
        return {"search_receipt": {"exhausted": False}, "search_bounded": False, "endpoint_status": "exact", "candidates": []}

    parent = {"family": "I", "confirmed_at": "2025-01-20"}
    result = reconcile_period(parent, "month", [], empty_search, mapped=_points(6))
    assert result["status"] != "exact_direct_children"
    assert all("wave_path" not in leg for leg in result["legs"])


def test_month_week_day_chain_composes_full_paths(monkeypatch):
    from app.indicators import elliott_cross_period as module

    # One daily bar per ISO week (Mondays) and one weekly bar (Fridays);
    # endpoint prices alternate low/high along an up impulse 10-30-20-40-30-50.
    mondays = ["2025-01-06", "2025-02-03", "2025-03-03", "2025-03-31", "2025-04-28", "2025-05-26"]
    fridays = ["2025-01-10", "2025-02-07", "2025-03-07", "2025-04-04", "2025-05-02", "2025-05-30"]
    spans = [(10, 15), (25, 30), (20, 25), (35, 40), (30, 35), (45, 50)]
    daily = [{"date": d, "low": lo, "high": hi} for d, (lo, hi) in zip(mondays, spans, strict=True)]
    weekly = [{"date": d, "low": lo, "high": hi} for d, (lo, hi) in zip(fridays, spans, strict=True)]
    month_dates = ["2025-01-31", "2025-02-28", "2025-03-31", "2025-03-31", "2025-04-30", "2025-05-31"]
    prices = [10, 30, 20, 40, 30, 50]
    parent = {"family": "I", "confirmed_at": "2025-06-06", "score": .8,
              "endpoints": [{"date": d, "price": p} for d, p in zip(month_dates, prices, strict=True)]}

    def parser(bars, **query):
        a, b = query["endpoint_query"]
        return {"search_receipt": {"budget": query["budget"], "spent": 1, "exhausted": False, "stopped_by": [], "child_limits": {}, "sub_limited": 0}, "endpoint_status": "exact", "search_bounded": False,
                "partitions_examined": 1, "combinations_examined": 0,
                "candidates": [{"family": query["families"][0], "status": "recursive_pass",
                                "score": .7, "confirmed_at": "2025-06-04", "endpoints": [a, b]}]}

    monkeypatch.setattr(module, "parse_wave_grammar", parser)

    # The day-level proof is stubbed with per-leg paths as reconcile_period
    # would have produced them (covered directly by the tests above); this
    # test covers the month-level paths and their composition into the
    # finer proof, following the pattern of the existing month/week/day
    # test in test_elliott_cross_period.py.
    original = module.reconcile_period

    def reconcile(parent_, period, bars, *args, **kwargs):
        if period == "week":
            return {"status": "exact_direct_children", "reason": "shared_daily_endpoints_and_parent_grammar",
                    "confirmed_at": "2025-06-04", "bounded": False, "endpoints": parent_["endpoints"],
                    "legs": [{"wave_path": "[1]"}, {"wave_path": "[2]"}]}
        return original(parent_, period, bars, *args, **kwargs)

    monkeypatch.setattr(module, "reconcile_period", reconcile)
    result = reconcile_month_through_weeks([parent], daily, weekly)
    assert result["status"] == "exact_month_week_day"
    # Weekly children sit in month legs at Cycle degree (roman numerals).
    assert [leg["wave_path"] for leg in result["legs"]] == ["I", "II", "III", "IV", "V"]
    assert all(leg["wave_path_basis"] == "reconciled" for leg in result["legs"])
    # Day-level paths are prefixed with the weekly leg's month-level path.
    assert result["legs"][2]["finer_proof"]["leg_wave_paths"] == ["III-[1]", "III-[2]"]
    assert result["legs"][0]["finer_proof"]["leg_wave_paths"] == ["I-[1]", "I-[2]"]


def _developing(points, active_leg, target, score=5.0):
    return {"points": points, "targets": [{"price": target}], "active_leg": active_leg,
            "invalidation": None, "pattern": "推动浪进行中", "direction": "上行",
            "status": "价格形态候选", "score": score}


def test_top_down_chain_paths():
    month = _developing(
        [{"date": "2024-11-01", "price": 100},
         {"date": "2025-01-15", "price": 130, "confirmed_at": "2025-01-20"}], "3", 160)
    week = _developing(
        [{"date": "2025-01-06", "price": 128},
         {"date": "2025-01-24", "price": 140, "confirmed_at": "2025-01-27"}], "3", 150)
    day = {"points": [{"date": "2025-01-27", "price": 141},
                      {"date": "2025-01-30", "price": 148, "confirmed_at": "2025-01-31"}],
           "targets": [], "active_leg": None, "pattern": "五浪推动", "direction": "上行",
           "status": "价格形态候选", "score": 5.0}
    result = top_down_analysis({"month": [month], "week": [week], "day": [day]})
    counts = {row["period"]: row for row in result["counts"]}
    # The month count is the outermost known structure: no parent, no path.
    assert "wave_path" not in counts["month"]
    # The week count unfolds inside month wave 3 (Cycle degree -> roman).
    assert counts["week"]["wave_path"] == "III"
    assert counts["week"]["wave_path_basis"] == "parent_context"
    # The day count unfolds inside week wave 3 (Primary degree -> [3]).
    assert counts["day"]["wave_path"] == "III-[3]"
    assert counts["day"]["wave_path_basis"] == "parent_context"


def test_top_down_child_confirmed_before_parent_leg_knowable_gets_no_path():
    week = _developing(
        [{"date": "2025-02-03", "price": 100},
         {"date": "2025-02-07", "price": 120, "confirmed_at": "2025-02-10"}], "3", 150)

    def day_child(confirmed_at):
        return {"points": [{"date": "2025-02-10", "price": 121},
                           {"date": "2025-02-12", "price": 130, "confirmed_at": confirmed_at}],
                "targets": [], "active_leg": None, "pattern": "五浪推动", "direction": "上行",
                "status": "价格形态候选", "score": 5.0}

    # The parent leg is only knowable on 2025-02-10 (its confirmation
    # date); a child confirmed on 2025-02-09 cannot sit inside it.
    early = top_down_analysis({"month": [], "week": [week], "day": [day_child("2025-02-09")]})
    assert early["links"][0]["verdict"] == "contradiction"
    assert "wave_path" not in {row["period"]: row for row in early["counts"]}["day"]

    later = top_down_analysis({"month": [], "week": [week], "day": [day_child("2025-02-11")]})
    day = {row["period"]: row for row in later["counts"]}["day"]
    assert day["wave_path"] == "[3]"
    assert day["wave_path_basis"] == "parent_context"


def test_tied_active_parent_does_not_impose_a_child_context():
    a = _developing(_points(3), "3", 20)
    b = _developing(_points(3), "C", 21)
    a["forecast_direction"] = b["forecast_direction"] = "up"
    b["pattern"] = "锯齿调整进行中"
    result = top_down_analysis({"month": [a, b], "week": [], "day": []})
    count = result["counts"][0]
    assert count["selection_status"] == "tied"
    assert count["candidate_index"] is None
    assert count["imposed_context"] is None
    assert result["links"] == []
