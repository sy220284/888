"""Frozen single-AI labels on actual 518880 daily OHLC, not a dual-review receipt."""
from hashlib import sha1
import json
from itertools import pairwise
from pathlib import Path

from app.indicators.elliott_grammar import geometry
from app.indicators.gann_original import level_events, point_swing
from chan.bi import chan_fx_bi

FIXTURES = Path(__file__).parent / "fixtures"
LABELS = json.loads((FIXTURES / "theory_manual" / "ai_etf_review.json").read_text())
SOURCE = FIXTURES / "chan_upstream_completed.json"


def inputs():
    raw = SOURCE.read_bytes()
    assert sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() == LABELS["source"]["git_blob"]
    case = next(c for c in json.loads(raw)["cases"] if c["id"] == LABELS["source"]["case_id"])
    bars = [{**r, "date": r["dt"][:10], "volume": r["vol"]} for r in case["raw_rows"]]
    return bars, {b["date"]: i for i, b in enumerate(bars)}


def test_frozen_real_elliott_price_geometry():
    bars, axis = inputs()
    for case in LABELS["wave"]:
        indexes = [axis[d] for d in case["anchors"]]
        prices = case["prices"]
        assert indexes[-1] < axis[case["cutoff"]]
        for k, i in enumerate(indexes):
            top = (k % 2 == 1) == (case["side"] == "up")
            assert bars[i]["high" if top else "low"] == prices[k]
        ranges = []
        for (i, j), (a, b) in zip(pairwise(indexes), pairwise(prices), strict=True):
            inner = bars[i+1:j]
            ranges.append((min([a, b] + [r["low"] for r in inner]),
                           max([a, b] + [r["high"] for r in inner])))
        result = geometry(case["kind"], prices, indexes, ranges)
        assert result["status"] == case["expected"], case["id"]
        if "subtype" in case:
            assert result["subtype"] == case["subtype"], case["id"]
            assert result["direction"] == case["side"]
        # A coarse price envelope is not a recursive grammar proof.
        assert "children" not in result


def test_real_chan_adjacent_raw_turns_cannot_form_three_pens():
    bars, axis = inputs()
    for case in LABELS["chan"]:
        a, b, c, d = [axis[x] for x in case["anchors"]]
        assert c == b + 1
        assert [bars[a]["high"], bars[b]["low"], bars[c]["high"], bars[d]["low"]] == case["prices"]
        # Compare raw-element provenance, not merged K-line display dates.
        for stop in range(d + 1, axis[case["cutoff"]] + 2):
            merged, _, pens = chan_fx_bi(bars[:stop], standard=case["standard"])
            assert not any(b in merged[p.start_index].elements and
                           c in merged[p.end_index].elements for p in pens)
        assert case["expected"] == "not_three_confirmed_pens"


def test_real_gann_old_level_events_obey_each_prefix():
    bars, axis = inputs()
    case = LABELS["gann"]["level"]
    assert bars[axis[case["anchor"]]]["high"] == case["price"]
    known, cutoff = axis[case["known"]], axis[case["cutoff"]]
    for stop in range(known, cutoff + 1):
        expected = [{**e, "level": case["price"]} for e in case["events"]
                    if axis[e["date"]] <= stop]
        assert level_events(bars[:stop+1], [case["price"]], known) == expected


def test_real_gann_point_swing_confirmation_is_not_backdated():
    bars, axis = inputs()
    case = LABELS["gann"]["point_swing"]
    prices = [{"date": row["date"], "price": row["close"]} for row in bars]
    for stop in range(len(prices)):
        result = point_swing(prices[:stop+1], case["points"])
        expected_initial = case["initial"] if axis[case["initial"]["confirmed_at"]] <= stop else None
        assert result["initial_turn"] == expected_initial
        expected = [r for r in case["turns"] if axis[r["confirmed_at"]] <= stop]
        assert result["turns"] == expected
    assert result["active"] == case["active"]
    assert result["direction"] == case["direction"]
