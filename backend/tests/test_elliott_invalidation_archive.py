from app.indicators.elliott_lifecycle import observe_wave_lifecycle


def case(day, items, selected=0, available=True):
    return {"cutoff": day, "forecast": {"status": "available" if available else "unavailable",
                                       "elliott": items, "selected": {"elliott": items[selected] if items else None}}}


def item(label, invalidation=100.0, direction="up"):
    return {"pattern": label, "method": "active_3", "direction": direction,
            "points": [{"label": "2", "date": "2025-01-02", "price": 110.0}],
            "targets": [130.0], "invalidation": invalidation,
            "evidence_known_at": "2025-01-03"}


def test_vanished_scenario_with_breached_invalidation_is_archived():
    first = observe_wave_lifecycle(case("2025-01-06", [item("推动")]))
    second = observe_wave_lifecycle(case("2025-01-07", []), first,
                                     observed_range=(99.0, 112.0))
    assert second["events"][0]["status"] == "invalidated"
    assert second["events"][0]["reason"] == "latest_bar_breached_invalidation"
    (archived,) = second["invalidated"]
    assert archived["pattern"] == "推动"
    assert archived["invalidation"] == 100.0
    assert archived["first_observed"] == "2025-01-06"
    assert archived["invalidated_at"] == "2025-01-07"


def test_archive_persists_and_does_not_duplicate():
    first = observe_wave_lifecycle(case("2025-01-06", [item("推动")]))
    second = observe_wave_lifecycle(case("2025-01-07", []), first,
                                     observed_range=(99.0, 112.0))
    third = observe_wave_lifecycle(case("2025-01-08", []), second,
                                    observed_range=(98.0, 111.0))
    assert len(third["invalidated"]) == 1
    assert third["events"] == []


def test_disappearance_without_breach_stays_not_observed():
    first = observe_wave_lifecycle(case("2025-01-06", [item("推动")]))
    second = observe_wave_lifecycle(case("2025-01-07", []), first,
                                     observed_range=(101.0, 112.0))
    assert second["events"][0]["status"] == "not_observed"
    assert second["invalidated"] == []


def test_down_direction_breach_uses_latest_high():
    first = observe_wave_lifecycle(case("2025-01-06", [item("下跌", 120.0, "down")]))
    second = observe_wave_lifecycle(case("2025-01-07", []), first,
                                     observed_range=(100.0, 121.0))
    assert second["events"][0]["status"] == "invalidated"


def test_no_observed_range_keeps_legacy_behaviour():
    first = observe_wave_lifecycle(case("2025-01-06", [item("推动")]))
    second = observe_wave_lifecycle(case("2025-01-07", []), first)
    assert second["events"][0]["status"] == "not_observed"
    assert second["invalidated"] == []
