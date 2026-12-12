from datetime import UTC, datetime, timedelta
from itertools import pairwise

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.stock_analysis import router
from app.indicators.chan_strict import StrictChanRequest, analyze_strict_chan
from app.indicators.elliott import Pivot, _child_path, _subdivision, pivot_events
from app.indicators.gann import gann_timing_replay

START = datetime(2025, 1, 1, tzinfo=UTC)


def movement_rows(prices, offsets, prefix):
    return [
        {"move_id": f"{prefix}-{i}", "direction": "up" if end > start else "down",
         "start_dt": START + timedelta(hours=offsets[i]), "end_dt": START + timedelta(hours=offsets[i+1]),
         "start_price": start, "end_price": end, "low": min(start, end), "high": max(start, end),
         "confirmed_dt": START + timedelta(hours=offsets[i+1], minutes=2)}
        for i, (start, end) in enumerate(pairwise(prices))
    ]


def evidence():
    # Adapted from chan-lun-core's MIT test_strict.py synthetic structure fixture.
    prices = [120, 110, 115, 108, 114, 90, 95, 88, 94, 70, 74, 68, 72, 67, 69, 65, 76, 70, 78, 75, 82, 76, 86]
    return {
        "symbol": "600000.SH", "price_basis": "raw", "source_version": "fixture-v1",
        "as_of": START + timedelta(days=30), "trend_level": "trend",
        "parent": {"level": "parent", "units": movement_rows(prices, list(range(0, 441, 20)), "p")},
        "layers": [{"level": "child",
                    "units": movement_rows([72, 70, 67.5, 69, 68, 69.5, 65],
                                           [240, 250, 255, 265, 270, 275, 300], "c")}],
    }


def test_confirmed_movement_analysis_distinguishes_structure_and_force():
    packet = evidence()
    result = analyze_strict_chan(StrictChanRequest.model_validate(packet))
    event = result["scan"]["results"][0]
    assert event["status"] == "insufficient_evidence"
    assert event["reason"] == "force_missing"
    assert event["price"] == 65
    assert result["chains"][0]["levels"][0]["status"] == "force_missing"
    with_force = analyze_strict_chan(StrictChanRequest.model_validate({**packet, "force_method": "travel"}))
    assert with_force["scan"]["results"][0]["force_method"] == "unit_travel"


def test_strict_api_refuses_discontinuity_and_checks_exact_child_coverage():
    packet = evidence()
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    path = "/api/stock-analysis/theories/chan-strict"
    payload = StrictChanRequest.model_validate(packet).model_dump(mode="json")
    assert client.post(path, json=payload).status_code == 200

    packet = evidence()
    packet["layers"][0]["units"].pop(0)
    result = analyze_strict_chan(StrictChanRequest.model_validate(packet))
    assert result["chains"][0]["levels"][0]["status"] == "not_covered"

    request = evidence()
    request["parent"]["units"][1]["start_price"] = 111
    with pytest.raises(ValueError, match="连续"):
        analyze_strict_chan(StrictChanRequest.model_validate(request))


def test_recursive_subdivision_returns_child_evidence_and_preserves_endpoints():
    prices = [10, 14, 12, 22, 16, 26]
    points = [Pivot(i * 2, price, bool(i % 2), i * 2 + 1) for i, price in enumerate(prices)]
    # Actual interval extrema must be supplied at every depth.
    values = [value for a, b in zip(prices, prices[1:]) for value in (a, (a + b) / 2)] + [26, 18, 32]
    bars = [{"date": (START + timedelta(days=i)).date().isoformat(), "high": value, "low": value}
            for i, value in enumerate(values)]
    tree = _subdivision("锯齿调整", [points[0], points[-1], Pivot(11, 18, False, 11), Pivot(12, 32, True, 12)],
                        ("0", "A", "B", "C"), bars, 2, {2: points[1:-1], 1: points[1:-1]})
    assert tree[0]["pattern"] == "五浪推动"
    assert tree[0]["points"][0]["price"] == 10
    assert tree[0]["points"][-1]["price"] == 26
    assert len(tree[0]["children"]) == 5
    assert tree[1]["status"] == "细分待确认"


def test_recursive_search_cannot_skip_disqualifying_extreme():
    first = Pivot(0, 10, False, 0)
    last = Pivot(7, 26, True, 7)
    fine = [Pivot(i, price, bool(i % 2), i) for i, price in enumerate([10, 14, 12, 30, 17, 22, 16, 26])]
    chosen, _, _, _ = _child_path(first, last, fine[1:-1], 5)
    assert chosen is None


def test_gann_holdout_never_scores_unconfirmed_forecast_or_outcome():
    history = [
        {"date": (START + timedelta(days=i)).date().isoformat(),
         "high": 10 + abs(i % 16 - 8), "low": 9 + abs(i % 16 - 8), "close": 9.5 + abs(i % 16 - 8)}
        for i in range(420)
    ]
    replay = gann_timing_replay(history)
    assert replay["samples"] > 0
    by_date = {bar["date"]: i for i, bar in enumerate(history)}
    for w in replay["windows"]:
        target, baseline = by_date[w["target"]], by_date[w["baseline"]]
        assert target - 2 > by_date[w["confirmed_at"]] >= 252
        assert baseline == target + 5
        assert baseline + 2 + 4 < len(history)
    prefix = history[:250]
    assert list(pivot_events(prefix, 4)) == [p for p in pivot_events(history, 4) if p.confirmed_at < len(prefix)]
    assert gann_timing_replay(history[:14])["samples"] == 0


def test_failed_fifth_geometry_and_extension_are_distinct():
    from app.indicators.elliott import _extension, _shape

    def pivots(prices, up=True):
        return [Pivot(i, price, bool(i % 2) == up, i + 1) for i, price in enumerate(prices)]

    up = pivots([100, 110, 105, 135, 116, 132])
    down = pivots([150, 140, 145, 115, 134, 118], False)
    assert [shape.name for shape in _shape(up)] == ["失败五浪候选"]
    assert [shape.name for shape in _shape(down)] == ["失败五浪候选"]
    assert _extension(pivots([100, 110, 105, 150, 130, 151])) == 3
    assert _extension(pivots([100, 110, 106, 117, 113, 123])) is None


def test_diagonal_needs_an_allowed_parent_position():
    from app.indicators.elliott import _child_pattern

    path = [Pivot(i, price, bool(i % 2), i + 1) for i, price in enumerate([10, 18, 13, 19, 16, 21])]
    assert _child_pattern(path, 5) is None
    assert _child_pattern(path, 5, "领先倾斜三角").name == "领先倾斜三角"
    assert _child_pattern(path, 5, "终结倾斜三角").name == "终结倾斜三角"


def test_gann_original_three_squares_and_inclusive_dow_date():
    from datetime import date

    from app.indicators.gann import price_time_squares

    prices = [(360, 386), (350, 370), (349, 375), (351, 390)]
    days = [date(1929, 9, 3) + timedelta(days=i) for i in range(len(prices))]
    bars = [{"date": t.isoformat(), "high": h, "low": lo} for t, (lo, h) in zip(days, prices, strict=True)]
    anchors = {"high": {"index": 0, "price": 386}, "low": {"index": 1, "price": 350.25}}
    result = {row["kind"]: row for row in price_time_squares(bars, anchors, days, "day")}
    assert result["high"]["windows"][0]["calendar_date"] == "1930-09-23"
    assert result["high"]["windows"][1]["calendar_date"] == "1931-10-14"
    assert result["low"]["windows"][0]["exact_periods"] == 350.25
    assert result["low"]["windows"][0]["whole_periods"] == 351
    assert result["range"]["price_points"] == 35.75
    assert result["range"]["anchor_date"] == days[1].isoformat()
    assert result["low"]["breached_at"] == days[2].isoformat()
    assert result["range"]["breached_at"] == days[2].isoformat()
    assert price_time_squares(bars, anchors, days, "week")[0]["windows"][0]["calendar_date"] is None


def test_completion_cascade_is_separate_from_nested_divergence():
    packet = evidence()
    packet["completion_layers"] = [
        {"level": "fine", "units": movement_rows([120, 110], [0, 20], "f")},
    ]
    result = analyze_strict_chan(StrictChanRequest.model_validate(packet))
    assert result["chains"]
    assert result["completion_cascades"]
    assert not result["completion_cascades"][0]["complete"]
    assert result["completion_cascades"][0]["levels"][0]["status"] == "not_covered"


def test_strict_point_chain_requires_observed_bars():
    packet = evidence()
    result = analyze_strict_chan(StrictChanRequest.model_validate(packet))
    assert result["point_chain"] is None
    assert result["rounds"] is None
    # Real endpoint labels and as-of metadata, not inferred from supplied moves.
    packet["bars"] = [
        {"dt": START + timedelta(hours=i), "closed_dt": START + timedelta(hours=i),
         "available_dt": START + timedelta(hours=i, minutes=1),
         "open": 100, "high": 101, "low": 99, "close": 100, "volume": 1}
        for i in range(441)
    ]
    result = analyze_strict_chan(StrictChanRequest.model_validate(packet))
    assert result["point_chain"] is not None
    assert result["first_scan"] is not None
    assert result["rounds"] is not None
    assert result["point_chain"]["first_points"] == []


def test_recursive_child_rule_checks_raw_interior_extrema():
    from app.indicators.elliott import Pivot, _child_pattern

    prices = [100, 120, 110, 140, 125, 150]
    pivots = [Pivot(i * 2, price, bool(i % 2), i * 2) for i, price in enumerate(prices)]
    bars = [{"high": 115., "low": 110.} for _ in range(11)]
    for pivot in pivots:
        bars[pivot.index] = {"high": pivot.price, "low": pivot.price}
    for i in range(5):
        lo, hi = sorted(prices[i:i + 2])
        bars[i * 2 + 1] = {"high": hi, "low": lo}
    assert _child_pattern(pivots, 5, bars=bars) is not None
    bars[3] = {"high": 115., "low": 95.}
    assert _child_pattern(pivots, 5, bars=bars) is None


def test_macd_strict_missing_parent_axis_never_promotes_proxy():
    packet = evidence()
    packet["force_method"] = "macd_area"
    result = analyze_strict_chan(StrictChanRequest.model_validate(packet))
    event = result["scan"]["results"][0]
    assert event["force_method"] == "macd_area_lesson24"
    assert event["status"] == "insufficient_evidence" and event["reason"] == "force_unavailable"
    assert event["macd_evidence"]["status"] == "missing_level_bars"
    assert result["chains"] == []
