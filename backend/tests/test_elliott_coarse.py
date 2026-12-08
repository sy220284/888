from datetime import date, timedelta

from app.indicators.elliott import wave_geometry_seed, wave_scenarios
from app.indicators.elliott_coarse import PATH_BUDGET, coarse_wave_recognition


P = [101,102,100,106,104,117,120,115,111,109,122,119,126,124,132,129,137,136,143,
     137,133,131,129,137,134,142,138,147,143,152,150,158,155,153,152]
ANCHORS = (2,6,9,18,22,31)


def candles(prices):
    return [{"date":(date(2024,1,1)+timedelta(days=i)).isoformat(),
             "open":v, "close":v, "high":v+.1, "low":v-.1, "volume": 100.}
            for i,v in enumerate(prices)]


def keys(bars):
    return {key for key in coarse_wave_recognition(bars, diagnostic=True)["paths"]}


def test_coarse_impulse_can_skip_minor_reversals_without_preconfirmation():
    bars = candles(P)
    expected = ("I", tuple(bars[i]["date"] for i in ANCHORS))
    assert expected in keys(bars)
    assert expected not in keys(bars[:ANCHORS[-1]+1])
    assert all(not wave["targets"] and wave["recognition_scope"] == "coarse_geometry_only"
               for wave in coarse_wave_recognition(bars)["candidates"])


def test_real_ohlc_overrun_cannot_be_hidden_by_skipping_an_interior_turn():
    bars = candles(P)
    expected = ("I", tuple(bars[i]["date"] for i in ANCHORS))
    malformed = [{**x} for x in bars]
    malformed[13]["low"] = malformed[9]["low"] - .5
    assert expected in keys(bars)
    assert expected not in keys(malformed)


def test_path_budget_is_bounded_and_repeatable():
    bars = candles([20 + i / 20 + ((i * 19) % 9) for i in range(420)])
    first = coarse_wave_recognition(bars, diagnostic=True)
    assert first == coarse_wave_recognition(bars, diagnostic=True)
    assert all(lane["examined"] <= PATH_BUDGET for lane in first["lanes"])
    assert len(first["candidates"]) <= 8


def test_closed_wave_geometry_can_be_reused_across_suffix_and_is_not_mutated():
    bars = candles((P * 4)[:115])
    fixed, suffix = bars[:-8], bars[-8:]
    seed = wave_geometry_seed(fixed)
    for end in (0, 3, 8):
        for screen in (False, True):
            params = {"post_bars":suffix[:end], "period":"week", "selection_only":screen}
            full = wave_scenarios(fixed, **params)
            shared = wave_scenarios(fixed, geometry_seed=seed, **params)
            assert full == shared
            if shared["recognition"]:
                shared["recognition"][0]["points"].clear()
                assert wave_scenarios(fixed, geometry_seed=seed, **params) == full


def test_neighbor_diagnostics_do_not_change_coarse_candidates_or_ranks():
    from app.indicators.elliott_coarse import coarse_wave_stability
    bars = candles(P)
    ordinary = coarse_wave_recognition(bars)
    study = coarse_wave_stability(bars)
    assert study["candidates"]
    assert [{k:v for k,v in row.items() if k!="radius_stability"} for row in study["candidates"]] == ordinary["candidates"]
    assert study["ranges"] == ordinary["ranges"]
    for row in study["candidates"]:
        proof = row["radius_stability"]
        assert proof["neighbors"].keys() == {str(r) for r in (row["radius"]-1,row["radius"]+1) if r>0}
        if any(s in ("search_incomplete","pending_confirmation") for s in proof["neighbors"].values()):
            assert proof["status"] == "untested"


def test_dense_latest_wave_endpoint_does_not_hide_other_observed_endpoints():
    from app.indicators.elliott_coarse import _bounded_range_keys

    dense = {("I", start, 100) for start in range(90)}
    alternatives = {("I", 2, 88), ("Z", 10, 88), ("I", 3, 71)}
    selected = _bounded_range_keys(dense | alternatives, 5)
    assert len(selected) == 5
    assert alternatives <= set(selected)
    assert ("I", 0, 100) in selected
    assert selected == _bounded_range_keys(reversed(sorted(dense | alternatives)), 5)


def test_fixed_neighbor_geometry_is_not_rejected_by_discovery_window():
    import json
    from pathlib import Path

    from app.indicators.elliott_coarse import coarse_wave_stability

    fixture = Path(__file__).parent / "fixtures/theory_manual/ai_market_review.json"
    bars = json.loads(fixture.read_text())["charts"]["000001.SZ:month:2026-09-30"]["bars"]
    endpoints = ("2024-09-30", "2024-10-31", "2025-04-30", "2025-07-31")
    result = coarse_wave_stability(bars, period="month")
    row = next(row for row in result["candidates"] if tuple(p["date"] for p in row["points"]) == endpoints)
    # At radius 3 these four extrema are all confirmed. They form an adjacent
    # path there, which is omitted from the additional-candidate discovery list.
    assert row["radius_stability"]["neighbors"]["3"] == "matched"
