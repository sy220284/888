from app.indicators.elliott_lifecycle import observe_wave_lifecycle as production_observe

def bar(day, low, high):
    return {"date": day, "low": low, "high": high, "close": (low + high) / 2}


def observe_wave_lifecycle(payload, previous=None, observed_range=None):
    low, high = observed_range or (101, 112)
    bars = [bar(payload["cutoff"], low, high)]
    if previous and previous["last_bar"]:
        day, (old_low, old_high, _) = previous["last_bar"]
        bars.insert(0, bar(day, old_low, old_high))
    return production_observe({**payload, "bars": bars}, previous)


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
    assert second["events"][0]["reason"] == "observed_bar_breached_invalidation"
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


def test_no_crossing_stays_unconfirmed():
    first = observe_wave_lifecycle(case("2025-01-06", [item("推动")]))
    second = observe_wave_lifecycle(case("2025-01-07", []), first)
    assert second["events"][0]["status"] == "not_observed"
    assert second["invalidated"] == []


def test_vanished_scenario_remains_tracked_until_later_crossing():
    first = observe_wave_lifecycle(case("2025-01-06", [item("推动")]))
    second = observe_wave_lifecycle(case("2025-01-07", []), first)
    third = observe_wave_lifecycle(case("2025-01-08", []), second, observed_range=(99, 110))
    assert second["events"][0]["status"] == "not_observed"
    assert third["invalidated"][0]["invalidated_at"] == "2025-01-08"


def test_sparse_cutoffs_record_first_crossing_even_after_price_recovers():
    first = observe_wave_lifecycle(case("2025-01-06", [item("推动")]))
    later = production_observe({**case("2025-01-09", []), "bars": [
        bar("2025-01-06", 101, 112), bar("2025-01-07", 99, 112),
        bar("2025-01-08", 98, 111), bar("2025-01-09", 101, 112)]}, first)
    (record,) = later["invalidated"]
    assert (record["invalidated_at"], record["known_at"]) == ("2025-01-07", "2025-01-09")


def test_no_claim_of_first_crossing_after_chart_gap_or_revised_scale():
    first = observe_wave_lifecycle(case("2025-01-06", [item("推动")]))
    for bars in ([bar("2025-01-09", 99, 112)],
                 [bar("2025-01-06", 103, 114), bar("2025-01-09", 99, 112)]):
        later = production_observe({**case("2025-01-09", []), "bars": bars}, first)
        assert later["events"][0]["status"] == "invalidation_coverage_unverified"
        assert later["invalidated"] == []


def test_weekly_scenario_can_be_refuted_before_next_weekly_bar_closes():
    chart = [bar("2025-01-03", 101, 115)]
    daily = [bar("2025-01-06", 102, 110), bar("2025-01-07", 101, 112)]
    first = production_observe({**case("2025-01-07", [item("推动")]), "bars": chart}, observation_bars=daily)
    later = production_observe({**case("2025-01-09", []), "bars": chart}, first,
                               observation_bars=[*daily, bar("2025-01-08", 99, 110), bar("2025-01-09", 104, 112)])
    (proof,) = later["invalidated"]
    assert (proof["invalidated_at"], proof["known_at"]) == ("2025-01-08", "2025-01-09")


def test_unchanged_last_daily_bar_does_not_hide_an_earlier_revision():
    daily = [bar("2025-01-06", 102, 110), bar("2025-01-07", 101, 112)]
    first = production_observe(case("2025-01-07", [item("推动")]), observation_bars=daily)
    later = production_observe(case("2025-01-09", []), first, observation_bars=[
        bar("2025-01-06", 103, 110), daily[-1], bar("2025-01-08", 99, 110)])
    assert later["invalidated"] == []
    assert later["events"][0]["status"] == "invalidation_coverage_unverified"


def test_targets_use_previous_observation_and_archive_first_touch_once():
    wave = item("推动")
    wave["targets"] = [130.0, 140.0]
    first = observe_wave_lifecycle(case("2025-01-06", [wave]), observed_range=(101, 135))
    later = production_observe({**case("2025-01-09", []), "bars": [
        bar("2025-01-06", 101, 135), bar("2025-01-07", 105, 130),
        bar("2025-01-08", 99, 145), bar("2025-01-09", 102, 155)]}, first)
    assert not first["target_events"]
    assert [(r["target"], r["touched_at"], r["known_at"], r["status"]) for r in later["target_events"]] == [
        (130.0, "2025-01-07", "2025-01-09", "target_touched"),
        (140.0, "2025-01-08", "2025-01-09", "same_bar_order_unknown"),
    ]
    assert later["invalidated"][0]["invalidated_at"] == "2025-01-08"
    again = observe_wave_lifecycle(case("2025-01-10", []), later, observed_range=(105, 160))
    assert not again["target_events"]
    assert again["targets_observed"] == later["target_events"]


def test_target_after_invalidation_or_across_missing_axis_is_not_counted():
    wave = item("下跌", 120.0, "down")
    wave["targets"] = [90.0]
    first = observe_wave_lifecycle(case("2025-01-06", [wave]), observed_range=(100, 115))
    broken = production_observe({**case("2025-01-09", []), "bars": [
        bar("2025-01-06", 100, 115), bar("2025-01-07", 100, 120),
        bar("2025-01-08", 88, 115)]}, first)
    gap = production_observe({**case("2025-01-09", []), "bars": [
        bar("2025-01-08", 88, 115)]}, first)
    assert broken["invalidated"] and not broken["target_events"]
    assert gap["events"][0]["status"] == "invalidation_coverage_unverified"
    assert not gap["target_events"]


def test_target_admitted_later_is_never_backdated_or_double_counted():
    wave = item("推动")
    first = observe_wave_lifecycle(case("2025-01-06", [wave]))
    supplemented = {**wave, "targets": [130.0, 140.0]}
    second = observe_wave_lifecycle(case("2025-01-07", [supplemented]), first, observed_range=(105, 141))
    assert [r["target"] for r in second["target_events"]] == [130.0]
    third = observe_wave_lifecycle(case("2025-01-08", [supplemented]), second, observed_range=(103, 142))
    assert [r["target"] for r in third["target_events"]] == [140.0]
    fourth = observe_wave_lifecycle(case("2025-01-09", []), third, observed_range=(103, 145))
    assert not fourth["target_events"]


def test_revised_prefix_splits_tracking_even_if_still_selected():
    first = observe_wave_lifecycle(case("2025-01-06", [item("推动")]))
    second = production_observe(case("2025-01-07", [item("推动")]), first,
                                observation_bars=[bar("2025-01-06", 102, 112), bar("2025-01-07", 99, 135)])
    assert second["events"][0]["status"] == "invalidation_coverage_unverified"
    assert not second["target_events"] and not second["invalidated"]
    assert second["scenarios"][0]["first_observed"] == "2025-01-07"
    third = observe_wave_lifecycle(case("2025-01-08", []), second, (99, 112))
    assert third["invalidated"][0]["first_observed"] == "2025-01-07"
