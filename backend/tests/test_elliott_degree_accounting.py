from app.indicators.elliott_degree import combination_degree_accounting


def _legs(*families):
    return [{"chosen": None if family is None else {"family": family}}
            for family in families]


def test_consistent_accounting_for_plain_components():
    out = combination_degree_accounting("MZ", _legs("Z", "F", "Z"), "week")
    assert out["status"] == "consistent"
    assert out["expected_offsets"] == {"components": 1, "grandchildren": 2}
    # Components proven on the week axis anchor at Intermediate (index 3);
    # their A/B/C sit one nesting deeper (Minor, index 4).
    assert out["component_degree"]["index"] == 3
    assert out["grandchild_degree"]["index"] == 4
    assert [(row["role"], row["family"], row["status"]) for row in out["components"]] == [
        ("W", "Z", "accounted"), ("X", "F", "accounted"), ("Y", "Z", "accounted")]
    assert out["basis"] == "framework_5_3_degree_accounting_review_only"


def test_combination_component_is_overdepth_review_evidence():
    out = combination_degree_accounting("CMB", _legs("Z", "F", "MZ", "T", "Z"), "day")
    assert out["status"] == "review"
    y = out["components"][2]
    assert y == {"role": "Y", "family": "MZ", "status": "overdepth",
                 "reason": "combination_component_pushes_its_abc_to_plus_3"}
    assert out["component_degree"]["index"] == 4
    assert out["grandchild_degree"]["index"] == 5


def test_unproven_component_is_reported_not_rejected():
    out = combination_degree_accounting("MZ", _legs("Z", None, "Z"), None)
    assert out["status"] == "review"
    assert out["components"][1] == {"role": "X", "family": None, "status": "unproven",
                                    "reason": "component_not_proven"}
    assert out["component_degree"] is None and out["grandchild_degree"] is None


def test_non_combination_and_bad_leg_counts_return_none():
    assert combination_degree_accounting("Z", _legs("Z", "F", "Z"), "week") is None
    assert combination_degree_accounting("MZ", _legs("Z", "F"), "week") is None


def _reconcile(monkeypatch, x_family):
    from app.indicators import elliott_cross_period as module

    points = [{"date": f"2025-01-0{i}", "price": p, "status": "mapped"}
              for i, p in enumerate((10, 20, 15, 25), start=1)]
    monkeypatch.setattr(module, "source_endpoints", lambda *_: points)
    parent = {"family": "MZ", "confirmed_at": "2025-01-06"}

    def search(a, b, kinds, final):
        # The X connector (second leg) is the one position where the
        # grammar admits a combination child inside a double zigzag.
        family = x_family if a["date"] == "2025-01-02" else "Z"
        return {"search_receipt": {"exhausted": False}, "search_bounded": False, "endpoint_status": "exact", "candidates": [
            {"family": family, "status": "recursive_pass",
             "confirmed_at": "2025-01-07", "score": .5}]}

    return module.reconcile_period(parent, "week", [], searcher=search)


def test_reconcile_attaches_consistent_accounting(monkeypatch):
    result = _reconcile(monkeypatch, "Z")
    assert result["status"] == "exact_direct_children"  # accounting never rejects
    accounting = result["degree_accounting"]
    assert accounting["status"] == "consistent"
    assert [row["role"] for row in accounting["components"]] == ["W", "X", "Y"]


def test_reconcile_flags_combination_component_for_review(monkeypatch):
    result = _reconcile(monkeypatch, "MZ")
    assert result["status"] == "exact_direct_children"  # still proven, only flagged
    accounting = result["degree_accounting"]
    assert accounting["status"] == "review"
    assert accounting["components"][1] == {
        "role": "X", "family": "MZ", "status": "overdepth",
        "reason": "combination_component_pushes_its_abc_to_plus_3"}
