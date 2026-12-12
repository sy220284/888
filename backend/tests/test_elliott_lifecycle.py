from app.indicators.elliott_lifecycle import observe_wave_lifecycle


def case(day, items, selected=0, available=True):
    return {"cutoff": day,
            "bars": [{"date": f"2025-01-{i:02}", "low": 110, "high": 120, "close": 115}
                     for i in range(6, int(day[-2:]) + 1)], "forecast": {"status": "available" if available else "unavailable",
                                       "elliott": items, "selected": {"elliott": items[selected] if items else None}}}


def item(label, price=12):
    return {"pattern": label, "method": "active_3", "direction": "up",
            "points": [{"label": "2", "date": "2025-01-02", "price": price}],
            "targets": [18], "invalidation": price, "evidence_known_at": "2025-01-03"}


def test_wave_scenarios_preserve_identity_role_and_revisions():
    a, b = item("推动"), item("调整")
    first = observe_wave_lifecycle(case("2025-01-06", [a,b]))
    second = observe_wave_lifecycle(case("2025-01-07", [b,a]), first)
    assert {e["status"] for e in second["events"]} == {"role_changed"}
    assert [r["first_observed"] for r in second["scenarios"]] == ["2025-01-06"]*2
    assert first["scenarios"][0]["scenario_id"] == second["scenarios"][1]["scenario_id"]
    third = observe_wave_lifecycle(case("2025-01-08", [item("推动", 13)]), second)
    assert {e["status"] for e in third["events"]} == {"coordinates_revised","not_observed"}
    fourth = observe_wave_lifecycle(case("2025-01-09", [], available=False), third)
    assert fourth["events"][0]["status"] == "observation_unavailable"



def test_reappearing_wave_retains_original_observation():
    first = observe_wave_lifecycle(case("2025-01-06", [item("推动")]))
    missing = observe_wave_lifecycle(case("2025-01-07", [], available=False), first)
    again = observe_wave_lifecycle(case("2025-01-08", [item("推动")]), missing)
    assert again["events"][0]["status"] == "reobserved"
    assert again["scenarios"][0]["first_observed"] == "2025-01-06"
