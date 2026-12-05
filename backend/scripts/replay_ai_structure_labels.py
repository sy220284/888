"""Replay frozen single-AI evidence against full, hash-locked market charts.

This diagnostic measures exact endpoint coverage, not prediction success,
a complete recursive wave tree, or independent dual-review accuracy.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from app.indicators.elliott import pivot_events, wave_geometry_seed, wave_scenarios
from app.indicators.elliott_coarse import coarse_wave_recognition, RADII
from app.indicators.gann import gann_swing_indicator
from chan.bi import chan_fx_bi

FIXTURES = Path(__file__).resolve().parents[1] / "tests/fixtures/theory_manual"
FIXTURE = FIXTURES / "ai_market_review.json"
SHORT_FIXTURE = FIXTURES / "ai_short_market_review.json"


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def endpoint_evidence(row, bars):
    evidence = []
    for endpoint in row["endpoints"]:
        i = endpoint["index"]
        if not 0 < i < len(bars)-1:
            status = "missing_confirming_neighbor"
            adjacent = []
        else:
            left, current, right = bars[i-1:i+2]
            top = current["high"] > max(left["high"], right["high"])
            bottom = current["low"] < min(left["low"], right["low"])
            if top and bottom:
                status = "dual_extremum_order_unknown"
            elif (top if endpoint["field"] == "high" else bottom):
                status = "strict_local_extremum"
            else:
                status = "not_strict_local_extremum"
            adjacent = [{"date":b["date"], "high":b["high"], "low":b["low"]} for b in (left,right)]
        evidence.append({**endpoint, "local_confirmation_status":status, "adjacent":adjacent})
    return evidence


def match_wave(row, bars, period):
    targets = tuple(e["date"] for e in row["endpoints"])
    dates = set(targets)
    seed = wave_geometry_seed(bars)
    coarse = coarse_wave_recognition(bars, period=period, diagnostic=True)
    legacy_key = ("锯齿调整", targets)
    legacy = legacy_key in dict(seed[2])
    crossed = ("Z", targets) in coarse["paths"]
    displayed = wave_scenarios(bars, period=period, geometry_seed=seed)["recognition"]
    legacy_displayed = any(w["pattern"] == legacy_key[0] and
                           tuple(p["date"] for p in w["points"]) == targets for w in displayed)
    coarse_displayed = any(w["pattern"] == legacy_key[0] and
                           tuple(p["date"] for p in w["points"]) == targets for w in coarse["candidates"])
    same_radius = []
    for radius in RADII:
        visible = {bars[p.index]["date"] for p in pivot_events(bars, radius)}
        if dates <= visible:
            same_radius.append(radius)
    matched = legacy or crossed
    return {
        "case_id": row["case_id"], "expected": row["expected"],
        "adjacent_search_match": legacy, "cross_pivot_search_match": crossed,
        "adjacent_display_match": legacy_displayed, "cross_pivot_display_match": coarse_displayed,
        "same_radius_confirmed": same_radius,
        "endpoint_evidence": endpoint_evidence(row, bars),
        "search_lanes": coarse["lanes"],
        "disposition": ("matched" if matched else
                        "endpoint_not_confirmed_on_common_scale" if not same_radius else
                        "bounded_search_miss"),
        "unexpected_completed_shape": matched and row["expected"] != "geometry_pass",
    }


def match_chan(row, bars):
    raw = [{**b, "dt": b["date"]} for b in bars]
    if any(b["volume"] is None for b in raw):
        return {"case_id":row["case_id"], "status":"unavailable_volume", "violations":[]}
    merged, _, pens = chan_fx_bi(raw, standard="81")
    indices = [e["index"] for e in row["endpoints"]]
    violations = [[a,b] for a,b in zip(indices,indices[1:]) if b-a<4 and any(
        a in merged[p.start_index].elements and b in merged[p.end_index].elements for p in pens)]
    return {"case_id":row["case_id"],"expected":row["expected"],"violations":violations,
            "status":"pass" if row["expected"] == "not_three_pens" and not violations else
                     "violation" if violations else "undetermined"}


def match_gann(row, bars):
    results = {}
    for n, key in ((1, "one_day_direction"), (3, "three_day_direction")):
        direction = gann_swing_indicator(bars, n)["direction"]
        results[key] = {"expected":row[key], "actual":direction, "match":direction == row[key]}
    return {"case_id":row["case_id"], "directions":results}


def evaluate(pack, frozen):
    if pack["archive_sha256"] != frozen["archive_sha256"] or pack["price_basis"] != frozen["price_basis"]:
        raise ValueError("行情档案或价格口径不一致")
    by_theory = {"elliott":[], "chan":[], "gann":[]}
    for row in frozen["reviews"]:
        chart_id = row["case_id"].rsplit(":",1)[0]
        chart = pack["charts"][chart_id]
        bars = chart["bars"]
        reference = frozen["charts"][chart_id]
        if (digest(bars) != row["input_bars_sha256"] or
                chart["input_bars_sha256"] != row["input_bars_sha256"] or
                bars[reference["tail_start_index"]:] != reference["bars"]):
            raise ValueError(f"冻结案例行情不一致: {chart_id}")
        if row["theory"] == "elliott":
            result = match_wave(row, bars, chart_id.split(":")[1])
        elif row["theory"] == "chan":
            result = match_chan(row, bars)
        else:
            result = match_gann(row, bars)
        by_theory[row["theory"]].append(result)
    waves = by_theory["elliott"]
    positive = [r for r in waves if r["expected"] == "geometry_pass"]
    failures = (sum(r["unexpected_completed_shape"] for r in waves) +
                sum(r["status"] == "violation" for r in by_theory["chan"]) +
                sum(not d["match"] for r in by_theory["gann"] for d in r["directions"].values()))
    return {"scope":"single_ai_exact_endpoint_diagnostic", "archive_sha256":pack["archive_sha256"],
            "frozen_pilot_pack_sha256":frozen["pack_sha256"],
            "summary":{"cases":len(frozen["reviews"]), "elliott_positive":len(positive),
                       "elliott_search_matches":sum(r["disposition"] == "matched" for r in positive),
                       "elliott_common_scale_eligible":sum(bool(r["same_radius_confirmed"]) for r in positive),
                       "elliott_common_scale_matches":sum(bool(r["same_radius_confirmed"]) and r["disposition"] == "matched" for r in positive),
                       "elliott_display_matches":sum(r["adjacent_display_match"] or r["cross_pivot_display_match"] for r in positive),
                       "elliott_dispositions":dict(Counter(r["disposition"] for r in positive)),
                       "chan_scoped_statuses":dict(Counter(r["status"] for r in by_theory["chan"])),
                       "gann_direction_checks":sum(len(r["directions"]) for r in by_theory["gann"]),
                       "hard_or_causal_disagreements":failures},
            "cases":by_theory}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    pack = json.loads(args.pack.read_bytes())
    result = evaluate(pack, json.loads(FIXTURE.read_bytes()))
    short = json.loads(SHORT_FIXTURE.read_bytes())
    supplement = pack["supplemental_short_history"]
    short_result = evaluate({**pack, "charts":supplement["charts"]}, short)
    result["supplemental_short_history"] = short_result
    args.output.write_text(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2)+"\n")
    print(json.dumps(result["summary"], ensure_ascii=False))
    print(json.dumps({"supplemental_short_history":short_result["summary"]}, ensure_ascii=False))
    if result["summary"]["hard_or_causal_disagreements"] or short_result["summary"]["hard_or_causal_disagreements"]:
        raise SystemExit("单AI证据中的硬规则或因果检查出现分歧，须复核明细")
    # This frozen pilot already established exact search and display coverage
    # for every positive with confirmed common-radius endpoints. Prevent a
    # new recognition lane from silently crowding those candidates out.
    for group in (result, short_result):
        missing = [
            row["case_id"] for row in group["cases"]["elliott"]
            if row["expected"] == "geometry_pass" and row["same_radius_confirmed"]
            and not (row["adjacent_display_match"] or row["cross_pivot_display_match"])
        ]
        if missing:
            raise SystemExit("冻结题包同尺度候选展示回退: " + ", ".join(missing))


if __name__ == "__main__":
    main()
