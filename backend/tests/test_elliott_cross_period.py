from app.indicators.elliott_cross_period import source_endpoints, reconcile_period
from app.indicators.elliott_grammar import parse_wave_grammar


def test_period_label_is_not_extreme_day():
    bars = [
        {"date": "2025-01-06", "low": 10, "high": 12},
        {"date": "2025-01-10", "low": 11, "high": 14},
        {"date": "2025-01-13", "low": 14, "high": 20},
        {"date": "2025-01-17", "low": 15, "high": 19},
    ]
    parent = {"family": "Z", "confirmed_at": "2025-02-01",
              "endpoints": [{"date": "2025-01-10", "price": 10},
                            {"date": "2025-01-17", "price": 20}]}
    mapped = source_endpoints(parent, "week", bars)
    assert [p["date"] for p in mapped] == ["2025-01-06", "2025-01-13"]
    bars[1]["low"] = 10
    result = reconcile_period(parent, "week", bars)
    assert result["endpoints"][0]["status"] == "ambiguous_extreme"
    assert result["status"] == "unresolved"


def test_exact_interval_search_does_not_replace_required_endpoint():
    bars = [{"date": str(i), "low": p-.1, "high": p+.1}
            for i,p in enumerate([20,10,15,12,20,13,18,16,19,14,18])]
    query = ({"date": "1", "price": 9.9}, {"date": "8", "price": 19.1})
    result = parse_wave_grammar(bars, endpoint_query=query, pivot_limit=3)
    assert result["search_bounded"]
    assert result["candidates"] == []
    query = ({"date": "0", "price": 19.9}, {"date": "8", "price": 19.1})
    assert parse_wave_grammar(bars, endpoint_query=query)["candidates"] == []


def test_cross_period_ranks_all_parent_candidates(monkeypatch):
    import app.indicators.elliott_cross_period as module
    endpoints = [{"date":"2025-01-10","price":10},{"date":"2025-01-17","price":20}]
    candidates=[{"family":family,"score":score,"endpoints":endpoints,
                 "confirmed_at":"2025-01-20"} for family,score in (("I",.95),("Z",.6))]
    daily = [{"date":"2025-01-10","low":10,"high":12},
             {"date":"2025-01-17","low":18,"high":20}]
    def fake(parent,period,bars,searcher=None,*,mapped=None,shared_budget=None):
        assert [p["date"] for p in mapped] == ["2025-01-10","2025-01-17"]
        success=parent["family"]=="Z"
        return {"family":parent["family"],"status":"exact_direct_children" if success else "unresolved",
                "reason":"test","bounded":False,"legs":[{"recursive_count":int(success)}],
                "child_score":.8 if success else 0}
    monkeypatch.setattr(module,"reconcile_period",fake)
    result=module.reconcile_candidates(candidates,"week",daily)
    assert result["candidate_index"]==1
    assert len(result["alternatives"])==2
    assert result["status"]=="exact_direct_children"


def test_exact_query_preserves_confirmed_start_removed_by_global_consolidation():
    from app.indicators.elliott import confirmed_pivots

    # The earlier low and the requested low both qualify. No intervening
    # confirmed top exists: the deeper earlier low wins unconstrained counting.
    ranges = [(25, 13), (23, 8), (22, 14), (21, 10), (25, 18),
              (23, 15), (30, 20), (28, 19)]
    bars = [{"date": str(i), "high": high, "low": low} for i, (high, low) in enumerate(ranges)]
    assert not any(p.index == 3 for p in confirmed_pivots(bars, 1))
    query = ({"date": "3", "price": 10}, {"date": "6", "price": 30})
    result = parse_wave_grammar(bars, endpoint_query=query, families=("Z",))
    assert result["endpoint_status"] == "exact"
    candidate = result["candidates"][0]
    assert candidate["status"] == "leaf_grain"
    assert [p["date"] for p in candidate["endpoints"]] == ["3", "4", "5", "6"]


def test_cross_period_exposes_leaf_geometry_separate_from_recursive_proof(monkeypatch):
    from app.indicators import elliott_cross_period as module

    points = [{"date": f"2025-01-0{i}", "price": p, "status": "mapped"}
              for i, p in enumerate((10, 20, 15, 25), start=1)]
    monkeypatch.setattr(module, "source_endpoints", lambda *_: points)
    parent = {"family": "Z", "confirmed_at": "2025-01-06"}
    def search(*args):
        families = args[2]
        return {"search_receipt": {"exhausted": False}, "search_bounded": False, "endpoint_status": "exact", "candidates": [
            {"family": families[0], "status": "leaf_grain", "confirmed_at": "2025-01-07", "score": .5},
        ]}
    result = reconcile_period(parent, "week", [], searcher=search)
    assert result["status"] == "exact_endpoints_leaf_geometry"
    assert result["confirmed_at"] == "2025-01-07"
    assert all(leg["leaf_count"] == 1 and leg["recursive_count"] == 0 for leg in result["legs"])


def test_month_week_day_uses_same_daily_extreme_and_latest_confirmation(monkeypatch):
    from app.indicators import elliott_cross_period as module

    points = [{"date": date, "price": price} for date, price in zip(
        ("2025-01-31", "2025-02-28", "2025-03-28", "2025-04-30"),
        (10, 20, 15, 25), strict=True)]
    parent = {"family": "Z", "confirmed_at": "2025-05-30", "endpoints": points, "score": .8}
    daily = [
        {"date": "2025-01-27", "low": 10, "high": 11}, {"date": "2025-02-24", "low": 18, "high": 20},
        {"date": "2025-03-24", "low": 15, "high": 16}, {"date": "2025-04-28", "low": 24, "high": 25},
    ]
    weekly = [{**bar, "date": date} for bar, date in zip(
        daily, ("2025-01-31", "2025-02-28", "2025-03-28", "2025-05-02"), strict=True)]
    observed = []

    def parser(bars, **query):
        a, b = query["endpoint_query"]
        observed.append((bars is weekly, a["date"], b["date"]))
        family = query["families"][0]
        return {"search_receipt": {"budget": query["budget"], "spent": 1, "exhausted": False, "stopped_by": [], "child_limits": {}, "sub_limited": 0}, "endpoint_status": "exact", "search_bounded": False, "partitions_examined": 1,
                "combinations_examined": 0, "candidates": [{
                    "family": family, "status": "recursive_pass", "score": .7,
                    "confirmed_at": "2025-06-04" if bars is daily else "2025-05-16",
                    "endpoints": [a, b],
                }]}

    original = module.reconcile_period

    def reconcile(parent, period, bars, *args, **kwargs):
        if period == "week":
            return {"status": "exact_direct_children", "reason": "shared_daily_endpoints_and_parent_grammar",
                    "confirmed_at": "2025-06-04", "bounded": False, "endpoints": parent["endpoints"]}
        return original(parent, period, bars, *args, **kwargs)

    monkeypatch.setattr(module, "parse_wave_grammar", parser)
    monkeypatch.setattr(module, "reconcile_period", reconcile)
    result = module.reconcile_month_through_weeks([parent], daily, weekly)
    assert result["status"] == "exact_month_week_day"
    assert result["confirmed_at"] == "2025-06-04"
    assert observed[2] == (True, "2025-03-28", "2025-05-02")
    assert result["endpoints"][-1]["source_date"] == "2025-04-28"

    # A subsequent extreme in the same weekly bar breaks its monthly link.
    weekly[-1]["high"] = 26
    mismatch = module.reconcile_month_through_weeks([parent], daily, weekly)
    assert mismatch["status"] == "unresolved"
    assert mismatch["reason"] == "weekly_extreme_mismatch"
    assert mismatch["confirmed_at"] is None


def test_scaled_endpoint_lattice_never_claims_fine_recursive_proof():
    from app.indicators.elliott import pivot_events
    ranges=[(25,13),(23,8),(22,14),(21,10),(25,18),(23,15),(30,20),(28,19)]
    bars=[{"date":str(i),"high":hi,"low":lo} for i,(hi,lo) in enumerate(ranges)]
    query=({"date":"3","price":10},{"date":"6","price":30})
    events=list(pivot_events(bars,1))
    # Even if the selected lattice is identical, explicitly coarse
    # queries may not promote their result to fine recursive proof.
    result=parse_wave_grammar(bars,endpoint_query=query,confirmed_events=events,
                              interior_events=events,lattice_radius=2)
    assert result["search_bounded"]
    assert result["candidates"]
    assert all(c["status"]=="scale_geometry" and c["lattice_radius"]==2 for c in result["candidates"])
    invalid=parse_wave_grammar(bars,endpoint_query=({"date":"0","price":19.9},query[1]),
                               confirmed_events=events,interior_events=events,lattice_radius=2)
    assert not invalid["candidates"]


def _flat_middle_leg_fixture(middle):
    from datetime import date, timedelta

    # Two valid fine impulses flank the disputed ABC. One bar per ISO week
    # keeps the coarse-to-daily endpoint mapping unique in this fixture.
    end=middle[-1]
    prices=[115,120,110,115,98,105,90,*middle[1:],end-10,end-5,end-22,end-15,end-30,end-25]
    bars=[{"date":(date(2025,1,6)+timedelta(weeks=i)).isoformat(),"low":p,"high":p,"close":p}
          for i,p in enumerate(prices)]
    mapped=[{"date":bars[i]["date"],"price":prices[i]} for i in (1,6,9,14)]
    parent={"family":"Z","confirmed_at":bars[-1]["date"],"endpoints":mapped,"score":.8}
    return bars,parent,mapped


def test_invalid_and_review_flats_do_not_supply_recursive_or_cross_period_evidence():
    from app.indicators.elliott import Pivot,_shape,_child_pattern
    from app.indicators.elliott_cross_period import reconcile_candidates

    for middle,subtype,expected in (
        ([90,105,99,110],None,"Z"),
        ([90,105,91,105],"unresolved",None),
        ([90,105,88,102],"running",None),
        ([90,100,89,112],None,"F"),
    ):
        bars,parent,mapped=_flat_middle_leg_fixture(middle)
        parsed=parse_wave_grammar(bars,endpoint_query=(mapped[1],mapped[2]),families=("F",))
        assert parsed["endpoint_status"]=="exact"
        assert [c["family"] for c in parsed["candidates"]]==(["F"] if expected=="F" else [])
        assert [c["subtype"] for c in parsed["review_candidates"]]==([subtype] if subtype else [])
        assert all(not c["compatible_parent_roles"] for c in parsed["review_candidates"])

        traced=reconcile_candidates([parent],"week",bars)
        assert traced["status"]==("exact_endpoints_leaf_geometry" if expected else "partial_direct_children")
        assert ("F" in traced["legs"][1]["available_families"])==(expected=="F")
        if expected:
            assert traced["legs"][1]["chosen"]["family"]==expected

        recursive=parse_wave_grammar(bars,endpoint_query=(mapped[0],mapped[-1]),families=("Z",))
        def flats(nodes):
            for node in nodes:
                if node["family"]=="F":
                    yield node
                yield from flats(node["children"])
        middle_dates=(mapped[1]["date"],mapped[2]["date"])
        assert any((n["endpoints"][0]["date"],n["endpoints"][-1]["date"])==middle_dates
                   for n in flats(recursive["candidates"]))==(expected=="F")

        points=[Pivot(i,p,bool(i%2),i) for i,p in enumerate(middle)]
        assert any("平台" in s.name for s in _shape(points))==(expected=="F")
        child=_child_pattern(points,3)
        assert (child is not None)==(expected is not None)


def test_cross_period_dense_children_have_bounded_work_and_partial_is_not_proof():
    points = [{"date": f"2025-01-{i:02d}"} for i in range(1, 7)]
    parent = {"family": "I", "confirmed_at": "2025-01-20"}

    def search(a, b, families, final):
        return {"search_receipt": {"exhausted": False}, "search_bounded": False, "endpoint_status": "exact", "candidates": [
            {"family": families[0], "status": "recursive_pass", "confirmed_at": "2025-01-20", "score": i / 12}
            for i in range(12)
        ]}

    exhausted = reconcile_period(parent, "week", [], search, mapped=points, combination_budget=4)
    assert exhausted["status"] == "budget_exhausted"
    assert exhausted["combinations_examined"] == 4
    assert all(leg["chosen"] is None for leg in exhausted["legs"])
    result = reconcile_period(parent, "week", [], search, mapped=points)
    assert result["status"] == "exact_direct_children"
    assert result["combinations_examined"] < 100
    assert all(leg["chosen"]["score"] == 11 / 12 for leg in result["legs"])


def test_empty_month_candidate_set():
    from app.indicators.elliott_cross_period import reconcile_month_through_weeks

    assert reconcile_month_through_weeks([], [], []) is None


def test_legacy_subdivision_shares_hard_work_cap_across_display_candidates():
    from datetime import date, timedelta
    from math import sin
    from app.indicators.elliott import wave_scenarios

    bars = [{"date": (date(2025,1,1)+timedelta(days=i)).isoformat(),
             "high": p+.1, "low": p-.1, "close": p, "volume": 100.}
            for i in range(190) for p in [100+5*sin(i/3)+2*sin(i/15)+i/20]]
    limited = wave_scenarios(bars, subdivision_budget=2)
    complete = wave_scenarios(bars, subdivision_budget=400)
    assert limited["subdivision_search"]["budget"] == limited["subdivision_search"]["spent"] == 2
    assert limited["subdivision_search"]["exhausted"] and "limit" in limited["subdivision_search"]["stopped_by"]
    assert 2 < complete["subdivision_search"]["spent"] <= 400
    assert not complete["subdivision_search"]["exhausted"]
    legs = [leg for wave in limited["recognition"] for leg in wave["subdivision"]]
    assert sum(leg["status"] == "细分搜索预算耗尽" for leg in legs) > 1
    assert all(not leg["points"] for leg in legs if leg["search_bounded"])


def test_adaptive_endpoint_receipt_covers_all_trials_and_local_limit(monkeypatch):
    from app.indicators import elliott_cross_period as module
    from app.indicators.theory_search_budget import SearchBudget

    attempts = []
    def parse(bars, *, budget, **kwargs):
        receipt = SearchBudget(budget)
        attempts.append(budget)
        if len(attempts) == 1:
            receipt.record(100)
            receipt.stop("pivot_cap")
            status = "pivot_limit"
        else:
            receipt.record(budget)
            receipt.stop("limit")
            status = "exact"
        return {"search_receipt": receipt.snapshot(), "endpoint_status": status,
                "search_bounded": True, "candidates": []}
    monkeypatch.setattr(module, "parse_wave_grammar", parse)
    lane = SearchBudget(24000)
    search = module._shared_search([], lane)
    result = search({"date": "a", "price": 1}, {"date": "b", "price": 2}, ("Z",), True)
    assert attempts == [4000, 3900]
    assert result["search_receipt"]["spent"] == 4000
    assert result["search_receipt"]["exhausted"] and result["budget_exhausted"]
    assert result["endpoint_status"] == "endpoint_query_limit"
    assert lane.spent == 4000 and not lane.exhausted
    assert lane.snapshot()["child_limits"]["endpoint:limit"] == 1
