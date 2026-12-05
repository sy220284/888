from app.indicators.elliott_governance import govern_scenarios


def _record(dates, rows, pattern="五浪推动"):
    prices = [100.0, 120.0, 110.0, 150.0, 135.0, 170.0]
    points = [{"date": date, "price": price} for date, price in zip(dates, prices, strict=True)]
    return {"pattern": pattern, "direction": "上行", "points": points,
            "status": "价格结构与直接细分符合", "subdivision": rows,
            "guidelines": {}, "wave_degree": {"index": 4}}


def _leg(label, pattern, components):
    return {"leg": label, "status": "细分符合", "pattern": pattern,
            "points": [{}] * components, "children": []}


def _dims(record):
    return govern_scenarios([record])["groups"][0]["ranking"][0]["alternation_dimensions"]


def test_all_three_dimensions_contrast():
    # Leg 2 lasts 10 days with a 3-point zigzag; leg 4 lasts 30 days
    # with a 5-point flat: family, time and complexity all contrast.
    dates = ["2025-01-01", "2025-01-11", "2025-01-21", "2025-02-20",
             "2025-03-22", "2025-04-21"]
    dims = _dims(_record(dates, [_leg("2", "锯齿调整", 3), _leg("4", "普通平台", 5)]))
    assert dims["family"] == {"state": "contrast", "basis": "subdivision_child_families",
                              "wave2": "sharp", "wave4": "sideways"}
    assert dims["time"] == {"state": "contrast",
                            "basis": "leg_duration_ratio_proxy_threshold_1.5",
                            "wave2_days": 10.0, "wave4_days": 30.0, "ratio": 3.0}
    assert dims["complexity"] == {"state": "contrast",
                                  "basis": "subdivision_component_count_proxy",
                                  "wave2_components": 3, "wave4_components": 5}


def test_all_three_dimensions_similar():
    dates = ["2025-01-01", "2025-01-11", "2025-01-21", "2025-02-20",
             "2025-03-02", "2025-04-01"]
    dims = _dims(_record(dates, [_leg("2", "锯齿调整", 3), _leg("4", "锯齿调整", 3)]))
    assert dims["family"]["state"] == "similar"
    assert dims["time"] == {"state": "similar",
                            "basis": "leg_duration_ratio_proxy_threshold_1.5",
                            "wave2_days": 10.0, "wave4_days": 10.0, "ratio": 1.0}
    assert dims["complexity"]["state"] == "similar"
    assert dims["complexity"]["wave2_components"] == 3
    assert dims["complexity"]["wave4_components"] == 3


def test_time_ratio_uses_longer_over_shorter_regardless_of_order():
    # Wave 2 (30 days) longer than wave 4 (10 days): still a contrast.
    dates = ["2025-01-01", "2025-01-11", "2025-02-10", "2025-03-12",
             "2025-03-22", "2025-04-21"]
    dims = _dims(_record(dates, [_leg("2", "锯齿调整", 3), _leg("4", "普通平台", 5)]))
    assert dims["time"]["wave2_days"] == 30.0 and dims["time"]["wave4_days"] == 10.0
    assert dims["time"]["ratio"] == 3.0 and dims["time"]["state"] == "contrast"


def test_unresolved_subdivision_leaves_family_and_complexity_unknown():
    dates = ["2025-01-01", "2025-01-11", "2025-01-21", "2025-02-20",
             "2025-03-22", "2025-04-21"]
    rows = [{"leg": "2", "status": "未见完整直接细分", "pattern": None, "points": [], "children": []}]
    dims = _dims(_record(dates, rows))
    assert dims["family"]["state"] == "unknown"
    assert dims["complexity"] == {"state": "unknown", "basis": "subdivision_unresolved"}
    # Time needs only endpoint dates, so it is still reported.
    assert dims["time"]["state"] == "contrast" and dims["time"]["ratio"] == 3.0


def test_dimensions_do_not_change_the_evidence_score():
    dates = ["2025-01-01", "2025-01-11", "2025-01-21", "2025-02-20",
             "2025-03-22", "2025-04-21"]
    rec = _record(dates, [_leg("2", "锯齿调整", 3), _leg("4", "普通平台", 5)])
    row = govern_scenarios([rec])["groups"][0]["ranking"][0]
    # Alternation family pass + proportion only: dimensions are pure
    # sub-evidence and must not inflate the 0-4 score.
    assert row["evidence"]["alternation"] == {"state": "pass",
                                              "basis": "subdivision_child_families"}
    assert row["evidence_score"] == 1


def test_non_motive_record_reports_not_applicable_dimensions():
    rec = _record(["2025-01-01", "2025-01-11", "2025-01-21", "2025-02-20",
                   "2025-03-22", "2025-04-21"], [], pattern="锯齿调整")
    rec["points"] = rec["points"][:4]
    dims = _dims(rec)
    assert dims == {"family": {"state": "not_applicable", "basis": "not_a_six_point_motive"},
                    "time": {"state": "not_applicable", "basis": "not_a_six_point_motive"},
                    "complexity": {"state": "not_applicable", "basis": "not_a_six_point_motive"}}
