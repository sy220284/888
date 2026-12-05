"""Replay single-AI local evidence from the pinned 24-chart raw quote pack."""
from collections import Counter
from hashlib import sha256
import json
from itertools import pairwise
from pathlib import Path

from app.indicators.elliott_grammar import geometry
from app.indicators.gann import gann_swing_indicator
from chan.bi import chan_fx_bi

DATA = json.loads((Path(__file__).parent / "fixtures" / "theory_manual" / "ai_market_review.json").read_text())


def chart(review):
    c = DATA["charts"][review["case_id"].rsplit(":", 1)[0]]
    assert review["input_bars_sha256"] == c["full_chart_sha256"]
    assert sha256(json.dumps(c["bars"], sort_keys=True, allow_nan=False).encode()).hexdigest() == c["tail_sha256"]
    assert c["tail_start_index"] + len(c["bars"]) == c["full_chart_count"]
    return c["bars"], c["tail_start_index"]


def test_review_covers_every_chart_and_preserves_unresolved_cases():
    assert len(DATA["charts"]) == 24
    assert DATA["coverage_complete"] is False
    assert DATA["coverage"]["BJ"]["month"] == 0
    assert len({r["case_id"] for r in DATA["reviews"]}) == 72
    assert {r["case_id"] for r in DATA["reviews"]} == {
        f"{key}:{theory}" for key in DATA["charts"] for theory in ("chan", "elliott", "gann")}
    assert Counter((r["theory"], r["status"]) for r in DATA["reviews"]) == {
        ("elliott", "labeled"): 18, ("elliott", "undetermined"): 6,
        ("chan", "labeled"): 15, ("chan", "undetermined"): 9,
        ("gann", "labeled"): 21, ("gann", "undetermined"): 3}


def endpoints(review, bars, offset):
    indices = [r["index"] - offset for r in review["endpoints"]]
    prices = [r["price"] for r in review["endpoints"]]
    for row, i in zip(review["endpoints"], indices, strict=True):
        assert bars[i]["date"] == row["date"] and bars[i][row["field"]] == row["price"]
    return indices, prices


def ranges(bars, indices, prices):
    result = []
    for (i, j), (a, b) in zip(pairwise(indices), pairwise(prices), strict=True):
        inner = bars[i+1:j]
        result.append((min([a, b] + [r["low"] for r in inner]),
                       max([a, b] + [r["high"] for r in inner])))
    return result


def test_elliott_raw_price_envelopes_and_abstentions():
    for row in DATA["reviews"]:
        if row["theory"] != "elliott":
            continue
        bars, off = chart(row)
        idx, prices = endpoints(row, bars, off)
        extrema = ranges(bars, idx, prices)
        if row["expected"] == "pending":
            assert idx[-1] == len(bars) - 1
            assert row["status"] == "undetermined"
            continue
        result = geometry(row["family"], prices, idx, extrema)
        assert result["status"] == row["expected"], row["case_id"]
        if row["expected"] == "geometry_pass":
            assert all(lo == min(a, b) and hi == max(a, b)
                       for (lo, hi), (a, b) in zip(extrema, pairwise(prices), strict=True)), row["case_id"]
        assert row["children"] is None and row["relative_degree"] is None


def test_chan_rejects_raw_intervals_too_short_to_be_independent_pens():
    for row in DATA["reviews"]:
        if row["theory"] != "chan":
            continue
        bars, off = chart(row)
        idx, prices = endpoints(row, bars, off)
        gaps = [j-i for i, j in pairwise(idx)]
        assert gaps == row["raw_gaps"]
        ext = ranges(bars, idx, prices)
        assert [max(a for a, _ in ext), min(b for _, b in ext)] == row["overlap"]
        if row["expected"] == "unproved_three_pens":
            assert min(gaps) >= 4 and row["status"] == "undetermined"
            continue
        assert min(gaps) < 4
        prepared = [{**r, "dt": r["date"]} for r in bars]
        merged, _, pens = chan_fx_bi(prepared, standard="81")
        for i, j in pairwise(idx):
            if j-i < 4:
                assert not any(i in merged[p.start_index].elements and
                               j in merged[p.end_index].elements for p in pens), row["case_id"]


def test_gann_one_and_three_day_scoped_swing_directions():
    for row in DATA["reviews"]:
        if row["theory"] != "gann":
            continue
        bars, _ = chart(row)
        # Every tail includes an outside bar which explicitly retires state.
        # Therefore the final direction is independent of the omitted earlier bars.
        assert row["raw_changes"][0]["move"] == "outside", row["case_id"]
        for count, field in ((1, "one_day_direction"), (3, "three_day_direction")):
            result = gann_swing_indicator(bars, count)
            assert result["direction"] == row[field], (row["case_id"], count)


def test_supplemental_short_history_is_diagnostic_and_preserves_all_nine_labels():
    data = json.loads((Path(__file__).parent / "fixtures" / "theory_manual" / "ai_short_market_review.json").read_text())
    assert data["scope"] == "short_history_diagnostic_only"
    assert len(data["charts"]) == 3 and len(data["reviews"]) == 9
    for row in data["reviews"]:
        assert row["scope"] == data["scope"]
        source = data["charts"][row["case_id"].rsplit(":",1)[0]]
        bars = source["bars"]
        assert len(bars) == 15 < data["formal_minimum_bars"]
        assert sha256(json.dumps(bars,sort_keys=True,allow_nan=False).encode()).hexdigest() == row["input_bars_sha256"]
        if row["theory"] == "gann":
            for n, field in ((1,"one_day_direction"),(3,"three_day_direction")):
                assert gann_swing_indicator(bars,n)["direction"] == row[field]
            continue
        idx, prices = endpoints(row,bars,0)
        ext = ranges(bars,idx,prices)
        if row["theory"] == "elliott":
            assert geometry("Z",prices,idx,ext)["status"] == row["expected"]
            assert all(lo == min(a,b) and hi == max(a,b) for (lo,hi),(a,b) in zip(ext,pairwise(prices)))
        else:
            assert min(j-i for i,j in pairwise(idx)) < 4
            assert row["expected"] == "not_three_pens"
            merged, _, pens = chan_fx_bi([{**r,"dt":r["date"]} for r in bars],standard="81")
            for i,j in pairwise(idx):
                if j-i < 4:
                    assert not any(i in merged[p.start_index].elements and j in merged[p.end_index].elements for p in pens)


def test_real_short_monthly_radius_one_adjacent_path_has_a_recognition_lane():
    from app.indicators.elliott_coarse import coarse_wave_recognition
    data = json.loads((Path(__file__).parent / "fixtures" / "theory_manual" / "ai_short_market_review.json").read_text())
    row = next(r for r in data["reviews"] if r["case_id"] == "430090.BJ:month:2025-09-30:elliott")
    bars = data["charts"]["430090.BJ:month:2025-09-30"]["bars"]
    target = ("Z", tuple(e["date"] for e in row["endpoints"]))
    terminal = row["endpoints"][-1]["index"]
    assert target not in coarse_wave_recognition(bars[:terminal+1], period="month", diagnostic=True)["paths"]
    result = coarse_wave_recognition(bars, period="month", diagnostic=True)
    assert target in result["paths"]
    displayed = next(w for w in result["candidates"]
                     if tuple(p["date"] for p in w["points"]) == target[1])
    assert displayed["skipped_pivots"] == 0
    assert displayed["status"] == "细粒度 · 细分待确认"
    assert displayed["recognition_scope"] == "coarse_geometry_only" and not displayed["targets"]
