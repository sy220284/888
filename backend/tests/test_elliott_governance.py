from app.indicators.elliott_governance import govern_scenarios


def record(pattern, prices, *, degree=4, status="价格结构与直接细分符合",
           subdivision=(), guidelines=None, direction="上行"):
    points = [{"date": f"2025-01-{i + 1:02d}", "price": price}
              for i, price in enumerate(prices)]
    return {"pattern": pattern, "direction": direction, "points": points,
            "status": status, "subdivision": list(subdivision),
            "guidelines": guidelines or {},
            "wave_degree": {"index": degree} if degree is not None else None}


def leg(label, pattern, status="细分符合"):
    return {"leg": label, "status": status, "pattern": pattern, "children": []}


IMPULSE = [100.0, 120.0, 107.21, 150.0, 131.95, 170.0]  # w2 = .618 of w1, w4 = .382 of w3 (log lengths)


def test_evidence_score_counts_each_family_once():
    rec = record("五浪推动", IMPULSE,
                 subdivision=[leg("2", "锯齿调整"), leg("4", "普通平台")],
                 guidelines={"components": {"channel": 1.0}})
    key = ("五浪推动", "2025-01-01", "2025-01-06")
    out = govern_scenarios([rec], {key: {"state": "pass", "basis": "framework_volume_personality"}})
    row = out["groups"][0]["ranking"][0]
    assert row["evidence"] == {
        "alternation": {"state": "pass", "basis": "subdivision_child_families"},
        "proportion": {"state": "pass", "basis": "log_ratio_within_2pct_of_anchor"},
        "channel": {"state": "pass", "basis": "endpoint_collinearity_proxy_r2>=0.99"},
        "personality": {"state": "pass", "basis": "framework_volume_personality"},
    }
    assert row["evidence_score"] == 4
    assert out["groups"][0]["primary"] == row["identity"]


def test_ranking_rows_carry_record_invalidation_and_target_prices():
    rec = record("五浪推动", IMPULSE)
    rec["invalidation"] = 95.0
    rec["targets"] = [{"price": 180.0, "ratio": 1.0}, {"price": 210.5},
                      {"price": -3.0}, {"ratio": 0.618}, "junk"]
    row = govern_scenarios([rec])["groups"][0]["ranking"][0]
    assert row["invalidation"] == 95.0
    assert row["targets"] == [180.0, 210.5]


def test_ranking_rows_default_invalidation_none_and_targets_empty():
    row = govern_scenarios([record("五浪推动", IMPULSE)])["groups"][0]["ranking"][0]
    assert row["invalidation"] is None
    assert row["targets"] == []


def test_same_family_children_fail_alternation_and_missing_data_stays_unknown():
    rec = record("五浪推动", IMPULSE,
                 subdivision=[leg("2", "锯齿调整"), leg("4", "锯齿调整")])
    row = govern_scenarios([rec])["groups"][0]["ranking"][0]
    assert row["evidence"]["alternation"]["state"] == "fail"
    assert row["evidence"]["personality"]["state"] == "unknown"
    assert row["evidence"]["channel"]["state"] == "not_applicable"
    assert row["evidence_score"] == 1  # proportion only


def test_full_tie_yields_co_leaders_and_no_primary():
    a = record("五浪推动", IMPULSE)
    b = record("倾斜三角", IMPULSE)
    group = govern_scenarios([a, b])["groups"][0]
    assert group["primary"] is None
    assert {row["pattern"] for row in group["co_leaders"]} == {"五浪推动", "倾斜三角"}


def test_research_marks_break_ties_before_component_count():
    clean = record("五浪推动", IMPULSE)
    marked = record("锯齿调整", [100.0, 130.0, 115.0, 100.0], status="价格形态候选")
    # Different ranges -> different groups; force same group by same endpoints.
    marked["points"][0]["date"] = clean["points"][0]["date"]
    marked["points"][-1]["date"] = clean["points"][-1]["date"]
    group = govern_scenarios([marked, clean])["groups"][0]
    assert group["ranking"][0]["pattern"] == "五浪推动"
    assert group["ranking"][0]["research_marks"] < group["ranking"][1]["research_marks"]


def test_different_degrees_never_compete():
    a = record("五浪推动", IMPULSE, degree=4)
    b = record("五浪推动", IMPULSE, degree=5)
    out = govern_scenarios([a, b])
    assert len(out["groups"]) == 2
    assert all(group["primary"] is not None for group in out["groups"])


def test_zigzag_proportion_uses_ac_equality():
    rec = record("锯齿调整", [100.0, 130.0, 115.0, 88.46])  # C log length == A log length
    row = govern_scenarios([rec])["groups"][0]["ranking"][0]
    assert row["evidence"]["proportion"]["state"] == "pass"
    assert row["evidence"]["alternation"]["state"] == "not_applicable"


def test_active_group_tie_abstains_and_ignores_other_scopes():
    from app.indicators.elliott_governance import choose_active_group

    a = record("推动浪进行中", [100, 120, 110], status="价格形态候选")
    b = record("锯齿调整进行中", [100, 125, 110], status="价格形态候选")
    for row, leg in ((a, "3"), (b, "C")):
        row.update(active_leg=leg, forecast_direction="up")
    other = record("五浪推动", IMPULSE, degree=5,
                   guidelines={"components": {"channel": 1.0}})
    assert choose_active_group([a, b, other], [0, 1, 2]) == (None, "tied")
    assert choose_active_group([a, b, other], [1, 0, 2]) == (None, "tied")
    assert choose_active_group([a, a, other], [0, 1, 2]) == (0, "primary")
    b["market_guidelines"] = {"volume": {"status": "pass"}}
    assert choose_active_group([a, b, other], [0, 1, 2]) == (1, "primary")
    # A parent constraint may admit only one candidate.
    assert choose_active_group([a, b, other], [0]) == (0, "primary")
