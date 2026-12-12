from app.indicators.chan_genealogy import reconcile_upper_centers, point_genealogy


def test_upper_center_requires_exact_constituents_and_completed_movement():
    event = dict(event_id="e", center_id="proposed", kind="expanded_up", level="L3",
                 zd=10, zg=12, unit_ids=["a", "b", "c"], confirmed_dt="2024-01-01")
    center = dict(center_id="formed", level="L3", version=0, zd=10, zg=12,
                  unit_ids=["x", "y", "z"], confirmed_dt="2024-01-02")
    levels = [{"next_level_center_transitions": [event]},
              {"movements": [{"move_id": k, "unit_ids": [v]} for k,v in zip("xyz","abc")],
               "next_level_lineage": {"centers": [center]}},
              {"movements": []}]
    reconcile_upper_centers(levels)
    assert levels[0]["upper_center_closures"][0]["status"] == "center_proven_awaiting_movement"
    levels[2]["movements"] = [dict(move_id="m", level="L3", unit_ids=list("wxyz"),
                                    centers=[[10,12]], center_formation_unit_ids=[list("wxy")],
                                    confirmed_dt="2024-01-03")]
    reconcile_upper_centers(levels)
    assert levels[0]["upper_center_closures"][0]["status"] == "center_proven_awaiting_movement"
    levels[2]["movements"][0]["center_formation_unit_ids"] = [list("xyz")]
    reconcile_upper_centers(levels)
    proof = levels[0]["upper_center_closures"][0]
    assert (proof["status"], proof["confirmed_dt"]) == ("closed_with_confirmed_movement", "2024-01-03")
    levels[1]["movements"][0]["unit_ids"] = ["different"]
    reconcile_upper_centers(levels)
    assert levels[0]["upper_center_closures"][0]["status"] == "unresolved"


def test_point_genealogy_keeps_context_and_movement_evidence():
    first = dict(point_id="p", kind="buy1", level="L2", confirmed_dt="1", price=10,
                 trend_id="trend", reference_ids=["r"], leave_ids=["l"], center={"center_id":"z"})
    second = dict(kind="buy2", context_id="p", level="L2", confirmed_dt="2", price=11,
                  first_move_id="up", pull_move_id="down", also_third=True, center_id="z")
    third = dict(kind="buy3", context_id="p", level="L2", confirmed_dt="5", price=15,
                 leave_move_id="leave", pull_move_id="retest", center_id="new")
    context = dict(first_point=first, previous_center={"center_id": "z"}, causal_center={"center_id": "new"})
    graph = point_genealogy(dict(first_points=[first], contexts=[context], second_points=[second], third_points=[third]))
    assert graph["nodes"][1]["source_movement_ids"] == ["up","down"]
    assert [(link["from"], link["relation"]) for link in graph["links"]] == [
        ("p", "previous_center"), ("p", "causal_center"), ("p", "confirmed_context"),
        ("z", "combined_second_third"), ("p", "confirmed_context"), ("new", "first_departure_and_retest"),
    ]
