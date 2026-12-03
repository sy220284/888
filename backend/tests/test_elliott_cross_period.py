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
    candidates=[{"family":"I","score":.95},{"family":"Z","score":.6}]
    def fake(parent,period,bars,searcher=None):
        success=parent["family"]=="Z"
        return {"family":parent["family"],"status":"exact_direct_children" if success else "unresolved",
                "reason":"test","bounded":False,"legs":[{"recursive_count":int(success)}],
                "child_score":.8 if success else 0}
    monkeypatch.setattr(module,"reconcile_period",fake)
    result=module.reconcile_candidates(candidates,"week",[])
    assert result["candidate_index"]==1
    assert len(result["alternatives"])==2
    assert result["status"]=="exact_direct_children"
