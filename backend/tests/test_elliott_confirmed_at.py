"""1.4 regression: Elliott layers must respect pivot confirmation time and
cross-period endpoint matching must tolerate float dust, not exact equality.
"""
from app.indicators.elliott_active import active_projection
from app.indicators.elliott_cross_period import _price_eq, source_endpoints
from app.indicators.elliott_top_down import constrain_candidates, derive_context


def _bars(values):
    return [{"date": f"2024-01-{i + 1:02}", "open": v, "high": v, "low": v, "close": v}
            for i, v in enumerate(values)]


def test_active_projection_elapsed_runs_from_confirmation_not_pivot_bar():
    bars = _bars([10, 12, 14, 16, 18, 15, 14, 15, 15, 16, 16])
    idx = (0, 4, 6)
    points = [{"date": bars[i]["date"], "price": bars[i]["close"],
               "confirmed_at": bars[i + 2]["date"]} for i in idx]
    record = {"developing": True, "active_leg": "3", "points": points,
              "targets": [{"price": 22}], "pattern": "推动浪进行中"}
    got = active_projection(record, bars)
    assert got is not None
    assert got["known_from"] == bars[8]["date"]
    # Last pivot bar is index 6, confirmed at index 8; with 11 bars the
    # projection has existed for 2 closed bars, not 4.
    assert got["duration_reference"]["elapsed_closed_bars"] == 2


def test_top_down_context_starts_at_confirmation_date():
    candidate = {"points": [{"date": "2024-01-02", "price": 10},
                            {"date": "2024-01-10", "price": 20,
                             "confirmed_at": "2024-01-15"}],
                 "targets": [{"price": 26}], "active_leg": "3", "invalidation": 9}
    context = derive_context(candidate, "day")
    assert context["earliest_start"] == "2024-01-15"


def test_top_down_rejects_child_confirmed_before_parent_leg_knowable():
    context = {"direction": "up", "expected_class": "motive",
               "window_low": 10, "window_high": 30, "earliest_start": "2024-01-15"}
    child = {"points": [{"date": "2024-01-16", "price": 12},
                        {"date": "2024-01-20", "price": 18,
                         "confirmed_at": "2024-01-12"}],
             "score": 5, "pattern": "五浪推动", "forecast_direction": "up"}
    survivors, verdict, _ = constrain_candidates(context, [child])
    assert survivors == [] and verdict == "contradiction"
    child["points"][-1]["confirmed_at"] = "2024-01-22"
    survivors, _, _ = constrain_candidates(context, [child])
    assert len(survivors) == 1


def test_price_eq_tolerates_float_dust_only():
    assert _price_eq(10.300000000000001, 10.3)
    assert not _price_eq(10.31, 10.3)
    assert not _price_eq(10.3, 11.3)


def test_source_endpoints_maps_dust_price_to_daily_extreme():
    daily = [{"date": "2024-01-02", "high": 10.3, "low": 9.0},
             {"date": "2024-01-03", "high": 10.1, "low": 8.5}]
    parent = {"endpoints": [{"date": "2024-01-02", "price": 10.300000000000001},
                            {"date": "2024-01-03", "price": 8.5}],
              "confirmed_at": "2024-01-05"}
    mapped = source_endpoints(parent, "week", daily)
    assert mapped[0]["status"] == "mapped" and mapped[0]["date"] == "2024-01-02"



def test_active_projection_rejects_unobservable_or_reversed_confirmation():
    bars = _bars([10, 12, 14, 16, 18, 15, 14, 15, 15, 16, 16])
    points = [{"date": bars[i]["date"], "price": bars[i]["close"],
               "confirmed_at": bars[i + 2]["date"]} for i in (0, 4, 6)]
    record = {"developing": True, "active_leg": "3", "points": points,
              "targets": [{"price": 22}], "pattern": "推动浪进行中"}
    assert active_projection(record, bars) is not None
    for invalid in ("2024-01-12", "2024-01-00", bars[5]["date"], None):
        points[-1]["confirmed_at"] = invalid
        assert active_projection(record, bars) is None
    points[-1].pop("confirmed_at")
    assert active_projection(record, bars) is None
    points[-1]["confirmed_at"] = bars[8]["date"]
    points[0]["confirmed_at"] = bars[9]["date"]
    result = active_projection(record, bars)
    assert result["known_from"] == bars[9]["date"]
    assert result["duration_reference"]["elapsed_closed_bars"] == 1


def test_stock_wave_analogue_excludes_overlapping_and_future_labels():
    from app.indicators.elliott_personality import analogue_summary, feature_reader, quantile
    samples=[{"confirmed":i,"amplitude":2.,"duration":10,"scale":.02,"activity":1.}
             for i in range(1,11)]
    assert analogue_summary(samples,(.01,1.),8) is None
    summary=analogue_summary(samples,(.01,1.),9)
    assert summary["sample_count"]==8
    assert summary["amplitudes"]==[.02,.02,.02]
    assert summary["durations"]==[10,10,10]
    assert quantile([1,3],.5)==2
    bars=[{"close":10.,"high":11.,"low":9.,"volume":100.} for _ in range(21)]
    assert feature_reader(bars)(20)==(.2,1.)
    bars[-1]["volume"]=None
    assert feature_reader(bars)(20)==(.2,None)


def test_parent_period_start_is_not_confirmation_time():
    parent = derive_context({"active_leg": "C", "targets": [{"price": 15}],
                             "points": [{"date": "2026-09-30", "price": 10,
                                         "confirmed_at": "2026-10-30"}]}, "month")
    child = {"pattern": "五浪推动", "score": 1,
             "points": [{"date": "2026-10-09", "price": 11},
                        {"date": "2026-10-16", "price": 13, "confirmed_at": "2026-10-23"}]}
    assert constrain_candidates(parent, [child])[0] == []
    child["points"][-1]["confirmed_at"] = "2026-10-30"
    assert constrain_candidates(parent, [child])[1] == "consistent"
