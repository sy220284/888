from datetime import date, datetime, timedelta

from app.indicators.elliott_minute_ties import compare_tied_child, tied_options


def candles():
    start = datetime(2021, 4, 30, 11, 27)
    times = [start + timedelta(minutes=i) for i in range(4)]
    times += [datetime(2021, 4, 30, 13, 1), datetime(2021, 4, 30, 13, 2)]
    times += [datetime(2021, 5, 6, 9, 31) + timedelta(minutes=i) for i in range(3)]
    values = [98, 99, 100, 100, 100, 99, 98, 95, 97]
    return [{"date": stamp.isoformat(), "open": v, "high": v+.01,
             "low": v-.01, "close": v} for stamp, v in zip(times, values, strict=True)]


def test_tied_plateau_does_not_confirm_until_the_next_lower_trading_bar():
    chart = candles()
    day = date(2021, 4, 30)
    observed = tied_options(chart[:5], day, "high", 1)
    assert len(observed["pivots"]) == 0
    assert observed["unresolved"] == 3
    observed = tied_options(chart, day, "high", 1)
    assert observed["pivots"] and len(observed["pivots"]) == 3
    assert len({p.confirmed_at for p in observed["pivots"]}) == 1
    assert chart[observed["pivots"][0].confirmed_at]["date"].endswith("13:02:00")
    assert observed["runs"][0]["crosses_nontrading_break"]


def test_different_outcomes_and_bounded_checks_do_not_claim_invariance():
    chart = candles()
    days = date(2021, 4, 30), date(2021, 5, 6)
    def varied(bars, *, endpoint_query, **other):
        supports = [dict(family="Z", status="leaf_grain")] if endpoint_query[0]["date"].endswith("11:29:00") else []
        return dict(candidates=supports, endpoint_status="exact", search_bounded=False,
                    partitions_examined=1, combinations_examined=0)
    report = compare_tied_child(chart, days[0], "high", days[1], ("Z",), minutes=1, budget=12, parser=varied)
    assert report["pairs_total"] == 3
    assert report["status"] == "boundary_sensitive"
    assert report["spent"] == 3
    assert report["pair_results"][0]["limit"] == 4

    def bounded(bars, **other):
        return dict(candidates=[dict(family="Z", status="recursive_pass")], endpoint_status="exact",
                    search_bounded=True, partitions_examined=1, combinations_examined=0)
    report = compare_tied_child(chart, days[0], "high", days[1], ("Z",), minutes=1, budget=12, parser=bounded)
    assert report["status"] == "search_incomplete"
    assert "invariant_family" not in report
    report = compare_tied_child(chart, days[0], "high", days[1], ("Z",), minutes=1, budget=2, parser=bounded)
    assert report["status"] == "candidate_limit"
    assert report["pair_results"] == []


def test_only_unanimous_family_evidence_is_invariant_not_unique_time():
    chart = candles()
    days = date(2021, 4, 30), date(2021, 5, 6)
    def consistent(bars, **other):
        return dict(candidates=[dict(family="Z", status="leaf_grain")], endpoint_status="exact",
                    search_bounded=False, partitions_examined=1, combinations_examined=0)
    report = compare_tied_child(chart, days[0], "high", days[1], ("Z",), minutes=1, budget=12, parser=consistent)
    assert report["status"] == "invariant_child_geometry"
    assert report["invariant_family"] == "Z"
    assert report["unique_time"] is False
    assert report["scope"] == "conditional_minute_boundary_sensitivity"


def test_a_tied_minute_that_is_also_an_opposite_extreme_stays_unresolved():
    chart = candles()
    chart[2] = {**chart[2], "low": 90.0}
    options = tied_options(chart, date(2021, 4, 30), "high", 1)
    assert options["runs"][0]["status"] == "intrabar_order_unknown"
    assert options["unresolved"] == 3
    assert not options["pivots"]


def test_plateau_admission_is_only_in_the_pair_endpoint_lookup():
    chart = candles()
    seen = []

    def examine(bars, *, confirmed_events, event_coordinates, endpoint_query, **rest):
        first = endpoint_query[0]
        anchor = event_coordinates[(first["date"], first["price"])]
        assert anchor not in confirmed_events
        assert bars[anchor.confirmed_at]["date"].endswith("13:02:00")
        seen.append(first["date"])
        return dict(candidates=[], endpoint_status="exact", search_bounded=False,
                    partitions_examined=1, combinations_examined=0)

    report = compare_tied_child(chart, date(2021, 4, 30), "high", date(2021, 5, 6),
                                ("Z",), minutes=1, budget=12, parser=examine)
    assert len(set(seen)) == 3
    assert report["status"] == "no_verified_child_across_boundaries"


def test_simple_geometry_remains_separate_when_strict_child_search_is_capped():
    from app.indicators.elliott import Pivot, pivot_events
    from app.indicators.elliott_minute_ties import scan_simple_geometry

    values = [99, 100, 94, 90, 93, 95, 85, 88]
    chart = [{"date": f"2021-04-30T10:{i:02}:00", "open": p, "low": p,
              "high": p, "close": p} for i, p in enumerate(values)]
    start, end = Pivot(1, 100, True, 2), Pivot(6, 85, False, 7)
    scope = scan_simple_geometry(chart, tuple(pivot_events(chart, 1)), start, end, ("Z", "F"), 50)
    assert scope["scope"] == "three_leg_price_geometry_only"
    assert scope["families"] == {"Z": 1}
    assert 0 < scope["spent"] <= 50 and not scope["bounded"]
    small = scan_simple_geometry(chart, tuple(pivot_events(chart, 1)), start, end, ("Z", "F"), 1)
    assert small["bounded"] and small["spent"] == 1
