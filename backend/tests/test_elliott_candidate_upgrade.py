"""Independent geometric expectations for the public Elliott candidate list."""
from datetime import date, timedelta

import pytest

from app.indicators.elliott import Pivot, _shape, wave_scenarios


def _bars(prices):
    return [
        {"date": (date(2025, 1, 1) + timedelta(days=i)).isoformat(),
         "open": float(price), "close": float(price), "high": float(price) + .01,
         "low": float(price) - .01, "volume": 100.}
        for i, price in enumerate(prices)
    ]


def _connected_bars(levels):
    prices = []
    for start, end in zip(levels, levels[1:], strict=False):
        prices.extend(start + (end - start) * i / 5 for i in range(5))
    return _bars([*prices, levels[-1]])


@pytest.mark.parametrize("sign", [1, -1])
def test_recovers_impulse_containing_one_internal_counter_swing(sign):
    # The 128→125 counter-swing lives inside wave 3 at this parent degree.
    levels = [110, 100, 120, 112, 128, 125, 154, 136, 160, 150]
    bars = _connected_bars([200 + sign * (p - 100) for p in levels])
    expected = [bars[i * 5]["date"] for i in (1, 2, 3, 6, 7, 8)]

    def matches(rows):
        return [row for row in rows if row["pattern"] == "五浪推动"
                and [p["date"] for p in row["points"]] == expected]

    assert not matches(wave_scenarios(bars[:42], selection_only=True)["recognition"])
    result = wave_scenarios(bars, selection_only=True)
    found = matches(result["recognition"])
    assert found
    assert found[0]["discovery_basis"] == "nested_counter_swing"
    assert found[0]["as_of"] == max(p["confirmed_at"] for p in found[0]["points"])
    assert found[0]["as_of"] > expected[-1]
    assert found[0]["status"] != "价格结构与直接细分符合"


@pytest.mark.parametrize("sign", [1, -1])
def test_developing_wave_four_must_respect_wave_one_wick_not_only_endpoint(sign):
    bars = _bars([200 + sign * (p - 100) for p in (100, 120, 115, 110, 140, 119, 130)])
    nodes = [Pivot(i, bars[i]["high" if top else "low"], top, i)
             for step, i in enumerate((0, 1, 3, 4, 6))
             for top in [bool(step % 2) == (sign == 1)]]
    assert not _shape(nodes, bars)


def test_running_flat_is_visible_for_review_without_becoming_a_confirmed_pattern():
    bars = _connected_bars([110, 100, 130, 95, 121, 113])
    dates = [bars[5 * i]["date"] for i in (1, 2, 3, 4)]
    for selection_only in (True, False):
        evidence = wave_scenarios(bars, selection_only=selection_only)
        assert any(row["pattern"] == "顺势平台" and row["status"] == "仅供复核"
                   and [p["date"] for p in row["points"]] == dates
                   for row in evidence["recognition"])
        assert all(row["pattern"] != "顺势平台" for row in evidence["active"])


def test_review_only_cannot_be_the_top_down_count():
    from app.indicators.elliott_top_down import top_down_analysis

    bars = _connected_bars([110, 100, 130, 95, 121, 113])
    optional = next(row for row in wave_scenarios(bars)["recognition"] if row["pattern"] == "顺势平台")
    proof = top_down_analysis({"day": [optional], "week": [], "month": []})
    assert proof["counts"][-1]["candidate_index"] is None
    assert proof["counts"][-1]["status"] == "证据不足"


def test_nested_swing_cannot_hide_an_intervening_wick_outside_parent_leg():
    from app.indicators.elliott import _coarsened_completed_paths, confirmed_pivots
    from app.indicators.theory_compute import price_axis

    bars = _connected_bars([110, 100, 120, 112, 128, 125, 154, 136, 160, 150])
    pivots = confirmed_pivots(bars, 2)
    endpoints = (5, 10, 15, 30, 35, 40)
    assert endpoints in {tuple(p.index for p in path) for path in
                         _coarsened_completed_paths(pivots, len(pivots), 6, price_axis(bars))}
    # The discovery lane must still inspect every observed OHLC bar even when
    # its input scale does not expose a wick as a separate pivot.
    bad_bars = [{**bar, "low": 111.0} if i == 23 else bar for i, bar in enumerate(bars)]
    assert endpoints not in {tuple(p.index for p in path) for path in
                             _coarsened_completed_paths(pivots, len(pivots), 6, price_axis(bad_bars))}


def test_frozen_beijing_daily_zigzag_is_visible_with_exact_endpoints():
    import json
    from pathlib import Path

    fixture = Path(__file__).parent / "fixtures/theory_manual/ai_market_review.json"
    frozen = json.loads(fixture.read_text())
    chart_id = "430047.BJ:day:2025-09-30"
    row = next(row for row in frozen["reviews"] if row["case_id"] == chart_id + ":elliott")
    bars = frozen["charts"][chart_id]["bars"]
    dates = [p["date"] for p in row["endpoints"]]
    found = next(item for item in wave_scenarios(bars, period="day")["recognition"]
                 if item["pattern"] == "锯齿调整" and [p["date"] for p in item["points"]] == dates)
    assert found["discovery_basis"] == "nested_counter_swing"
    assert dates[-1] < found["as_of"] <= bars[-1]["date"]
    assert not found["targets"]


def test_nested_discovery_does_not_take_the_ordinary_subdivision_slots(monkeypatch):
    from app.indicators import elliott

    bars = _bars(([100, 110, 104, 128, 118, 139] * 7))
    entries = []
    for start in (*range(24, 32), *range(24)):
        points = [Pivot(i, bars[i]["high" if j % 2 else "low"], bool(j % 2), i)
                  for j, i in enumerate(range(start, start + 6))]
        row = elliott._record(points, elliott.Shape("五浪推动", ("0", "1", "2", "3", "4", "5")), bars, 2)
        if start >= 24:
            row["discovery_basis"] = "nested_counter_swing"
        entries.append((start, row))
    inspected = []

    def inspect(pattern, points, *args, **kwargs):
        inspected.append(points[0].index)
        return []

    monkeypatch.setattr(elliott, "_subdivision", inspect)
    wave_scenarios(bars, geometry_seed=((), {}, entries), selection_only=True)
    assert inspected[:24] == list(range(24))
    assert 0 < len(inspected[24:]) <= 3


@pytest.mark.parametrize("sign", [1, -1])
def test_nested_path_checks_unmerged_legs_for_hidden_price_extremes(sign):
    from app.indicators.elliott import _coarsened_completed_paths, confirmed_pivots
    from app.indicators.theory_compute import price_axis

    levels = [110, 100, 120, 112, 128, 125, 154, 136, 160, 150]
    bars = _connected_bars([200 + sign * (p - 100) for p in levels])
    pivots = confirmed_pivots(bars, 2)
    endpoints = (5, 10, 15, 30, 35, 40)
    assert endpoints in {tuple(p.index for p in path) for path in
                         _coarsened_completed_paths(pivots, len(pivots), 6, price_axis(bars))}
    # On a leg with no skipped pivots, a finer wick can break the endpoint's
    # price envelope. Its existence does not depend on discovery resolution.
    field = "high" if sign == 1 else "low"
    bad_bars = [{**bar, field: bars[10][field] + sign * .5} if i == 8 else bar
                for i, bar in enumerate(bars)]
    assert endpoints not in {tuple(p.index for p in path) for path in
                             _coarsened_completed_paths(pivots, len(pivots), 6, price_axis(bad_bars))}


@pytest.mark.parametrize(("b", "families"), [
    (113, {"锯齿 C 浪候选"}),
    (101, {"锯齿 C 浪候选", "平台 C 浪候选"}),
    (98, {"平台 C 浪候选"}),
])
@pytest.mark.parametrize("sign", [1, -1])
def test_ab_prefix_discloses_all_eligible_families_without_promoting_a_tie(b, families, sign):
    from app.indicators.theory_forecasts import build_forecast

    levels = [110, 100, 120, b, b + 4]
    bars = _connected_bars([200 + sign * (value - 100) for value in levels])
    dates = [bars[i]["date"] for i in (5, 10, 15)]

    def observation(data):
        return [row for row in wave_scenarios(data, period="day")["active"]
                if row["active_leg"] == "C" and [p["date"] for p in row["points"]] == dates]

    assert not observation(bars[:16])
    counts = observation(bars)
    assert {row["pattern"] for row in counts} == families
    cutoff = bars[-1]["date"]
    payload = {"bars": bars, "period": "day", "cutoff": cutoff}
    forecast = build_forecast(payload, {"day": counts}, None, [], include_gann=False)
    assert {row["pattern"] for row in forecast["elliott"]} == families
    if len(families) == 2:
        assert forecast["selected"]["elliott"] is None
        assert forecast["elliott_selection_status"] == "tied"
        assert "elliott" not in forecast["agreement"]["directions"]


def test_completed_coarse_parent_in_automatic_history_without_affecting_selection():
    # Four local reactions sit inside the parent legs. Their confirmed daily
    # extrema stay within each leg and do not form adjacent parent nodes.
    levels = [103, 100, 120, 115, 118, 111, 134, 128, 155, 149, 152, 131, 149, 143, 165, 159]
    bars = _connected_bars(levels)
    anchors = [bars[i * 5]["date"] for i in (1, 2, 5, 8, 11, 14)]

    def find(rows):
        return next((row for row in rows if row["pattern"] == "五浪推动"
                     and [p["date"] for p in row["points"]] == anchors), None)

    from app.indicators.elliott_top_down import top_down_analysis

    baseline = wave_scenarios(bars, period="day", parent_history=False)
    screen = wave_scenarios(bars, period="day", selection_only=True, parent_history=True)
    earlier = wave_scenarios(bars[:71], period="day", parent_history=True)
    full = wave_scenarios(bars, period="day", parent_history=True)
    assert find(earlier["recognition"]) is None
    match = find(full["recognition"])
    assert match is not None
    assert match["recognition_scope"] == "coarse_geometry_only"
    assert match["as_of"] > anchors[-1] and not match["targets"]
    assert find(baseline["recognition"]) is None
    assert find(screen["recognition"]) is None
    assert baseline["recognition"] == full["recognition"][:len(baseline["recognition"])]
    assert {k: v for k, v in full.items() if k != "recognition"} == {
        k: v for k, v in baseline.items() if k != "recognition"
    }
    counts = {"day": [match], "week": [], "month": []}
    assert top_down_analysis(counts)["counts"][-1]["candidate_index"] is None
    invalid = [{**bar, "low": 109.} if i == 30 else bar for i, bar in enumerate(bars)]
    assert find(wave_scenarios(invalid, period="day", parent_history=True)["recognition"]) is None


@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize("b,watch", [(77, True), (89, False)])
def test_flat_projection_needs_a_destination_beyond_a_to_vote(sign, b, watch):
    from app.indicators.elliott_top_down import derive_context
    from app.indicators.theory_forecasts import build_forecast

    bars = _connected_bars([200 + sign * (v - 100) for v in (110, 100, 120, b, b + 4)])
    dates = [bars[i]["date"] for i in (5, 10, 15)]
    record, = [row for row in wave_scenarios(bars, period="day")["active"]
               if row["pattern"] == "平台 C 浪候选" and [p["date"] for p in row["points"]] == dates]
    assert (derive_context(record, "day") is None) == watch
    assert all((sign * (target["price"] - record["points"][1]["price"]) <= 0) == watch
               for target in record["targets"])
    forecast = build_forecast({"bars": bars, "period": "day", "cutoff": bars[-1]["date"]},
                              {"day": [record]}, None, [], include_gann=False)
    assert (forecast["selected"]["elliott"] is None) == watch
    assert ("elliott" not in forecast["agreement"]["directions"]) == watch
    assert forecast["elliott"][0]["scope"] == ("structure_watch" if watch else "active_conditional")


def test_watch_leader_neither_promotes_an_alternate_nor_constrains_children():
    from app.indicators.elliott_top_down import top_down_analysis

    def projection(b, prefix):
        bars = _connected_bars([*prefix, 110, 100, 120, b, b + 4])
        return next(row for row in wave_scenarios(bars, period="week")["active"]
                    if row["pattern"] == "平台 C 浪候选")

    leader, alternative = projection(77, []), projection(89, [115])
    result = top_down_analysis({"month": [], "week": [leader, alternative], "day": [alternative]})
    assert result["counts"][1]["candidate_index"] == 0
    assert result["counts"][1]["imposed_context"] is None
    assert result["links"] == []
    assert result["counts"][2]["imposed_context"] is not None
