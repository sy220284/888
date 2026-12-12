"""Replay the fixed one-reviewer cases; do not mint a formal dual-review receipt."""
import argparse
from datetime import date, datetime
from hashlib import file_digest, sha256
import json
from pathlib import Path

from app.indicators.chan_f1 import analyze_f1
from app.indicators.chan_strokes import analyze_chan_profile
from app.indicators.chan_center_exit import observe_center_exits
from chan import ConfirmedMove, track_center_lineage
from scripts.audit_theory_factor_evidence import plateau_evidence
from app.indicators.elliott import confirmed_pivots, pivot_events, wave_scenarios
from app.indicators.elliott_coarse import RADII, coarse_wave_interval, coarse_wave_recognition
from app.indicators.elliott_grammar import geometry, parse_wave_grammar
from app.indicators.elliott_parent_proof import audit_parent_legs, root_visit_status
from app.services.theory_archive import Archive
from app.services.theory_price_basis import project_prices
from app.services.three_theories import _chan_inputs, _serialize_axis

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"


def input_digest(rows, factors):
    return sha256(json.dumps([rows, factors], default=str, sort_keys=True, allow_nan=False).encode()).hexdigest()


def bars_for(archive, case):
    symbol = case["symbol"]
    code, venue = symbol.split(".")
    rows, factors = archive.load(venue + code)
    start = date.fromisoformat(case["start"])
    return [row for row in rows if row["date"] >= start], factors


def priced(rows, factors, case, stop):
    prefix = rows[:stop]
    return project_prices(prefix, factors, case["symbol"], prefix[-1]["date"], case["basis"])[0]


def trace_parent_recall(bars, kind, side, dates, indexes, coarse, grammar, *, displayed, in_pool):
    heads = indexes[0], indexes[-1]
    confirmable = []
    for radius in RADII:
        available = {(bars[p.index]["date"], p.high) for p in pivot_events(bars, radius)}
        if all((day, (side == "up") == (i % 2 == 1)) in available for i, day in enumerate(dates)):
            confirmable.append(radius)
    within_window = [radius for radius in confirmable
                     if (limits := coarse["lane_limits"].get(radius))
                     and heads[0] >= limits[0] and heads[1] >= limits[1]]
    if displayed:
        parent_discovery = "displayed"
    elif in_pool:
        parent_discovery = "in_pool_not_displayed"
    elif not confirmable:
        parent_discovery = "no_common_confirmed_scale"
    elif not within_window:
        parent_discovery = "outside_coarse_search_window"
    else:
        parent_discovery = "within_window_not_discovered"
    return {"common_confirmed_radii": confirmable, "eligible_coarse_radii": within_window,
            "parent_discovery": parent_discovery, "root_visit": root_visit_status(grammar, kind, side, dates),
            # Labeled coordinates are used only in this isolated diagnostic.
            "exact_parent_leg_evidence": audit_parent_legs(bars, kind, side, dates)}


def wave_case(archive, case, *, quote_tick=None, trace_parents=False):
    rows, factors = bars_for(archive, case)
    anchors = tuple(case["anchors"])
    indices = {row["date"].isoformat(): i for i, row in enumerate(rows)}
    ends = [indices[date] for date in anchors]
    reports = []
    high_first = case["side"] == "down"
    for stop in range(ends[-1] + 1, min(ends[-1] + 17, len(rows) + 1)):
        projected = priced(rows, factors, case, stop)
        bars = _serialize_axis(projected)
        prices = [bars[i]["high" if high_first != bool(j % 2) else "low"]
                  for j, i in enumerate(ends)]
        edges = [(min(r["low"] for r in bars[a:b+1]), max(r["high"] for r in bars[a:b+1]))
                 for a, b in zip(ends, ends[1:])]
        exact_shape = geometry(case["kind"], prices, [i - ends[0] for i in ends], edges)
        scenario = wave_scenarios(bars, period="day", parent_history=True)
        grammar = parse_wave_grammar(bars)
        coarse = coarse_wave_recognition(bars, period="day", diagnostic=True)
        # Supply only the requested boundaries and family. Score the held
        # internal endpoints and direction afterward, separately from auto discovery.
        scoped = coarse_wave_interval(bars, case["kind"], anchors[0], anchors[-1])
        scoped_exact = any(path["up"] == (case["side"] == "up")
                           and tuple(bars[i]["date"] for i, _ in path["at"]) == anchors
                           for path in scoped["paths"])
        family_paths = [path for kind,path in coarse["paths"] if kind == case["kind"]]
        near_paths = [path for path in family_paths if path[1:] == anchors[1:]]
        auto = [tuple(p["date"] for p in wave["points"]) for wave in scenario["recognition"]
                if wave.get("recognition_scope") != "coarse_geometry_only"]
        parent_shape = "五浪推动" if case["kind"] == "I" else "锯齿调整"
        parent_side = "上行" if case["side"] == "up" else "下行"
        exact = [wave for wave in scenario["recognition"]
                 if wave["pattern"] == parent_shape and wave["direction"] == parent_side
                 and tuple(p["date"] for p in wave["points"]) == anchors]
        automatic_parent_exact = any(wave.get("recognition_scope") == "coarse_geometry_only" for wave in exact)
        auto_exact = any(wave.get("recognition_scope") != "coarse_geometry_only" for wave in exact)
        tree = [tuple(p["date"] for p in c["endpoints"]) for c in grammar["candidates"]
                if c["family"] == case["kind"]]
        lanes = {radius: [p.index for p in confirmed_pivots(bars, radius)] for radius in (2, 4, 8, 16)}
        reports.append({
            "cutoff": bars[-1]["date"], "fixed_geometry": exact_shape["status"],
            "auto_exact": auto_exact,
            "automatic_parent_geometry_exact": automatic_parent_exact, "tree_exact": anchors in tree,
            "coarse_pool_exact": anchors in family_paths,
            "coarse_display_exact": any(tuple(p["date"] for p in row["points"]) == anchors
                                        for row in coarse["candidates"]),
            "coarse_range_exact": any(
                group["family"] == case["kind"] and tuple(bars[i]["date"] for i,_ in path["at"]) == anchors
                for group in coarse["ranges"] for path in group["paths"]),
            "scoped_interval_status": scoped["status"],
            "scoped_interval_exact": scoped_exact,
            "scoped_interval_candidate_count": scoped.get("candidate_count", 0),
            "coarse_pool_count": coarse["candidate_count"],
            "coarse_scope": coarse["scope"],
            "coarse_same_suffix_starts": sorted({path[0] for path in near_paths}),
            "coarse_search_exhausted": any(row["exhausted"] for row in coarse["lanes"]),
            "grammar_exhausted": grammar["budget_exhausted"],
            "best_auto_overlap": max((len(set(p) & set(anchors)) for p in auto), default=0),
            "retained_by_radius": {r: sum(i in pivots for i in ends) for r, pivots in lanes.items()},
            "consecutive_by_radius": {r: any(pivots[i:i+len(ends)] == ends for i in range(len(pivots)))
                                      for r, pivots in lanes.items()},
        })
        if trace_parents:
            reports[-1]["recognition_trace"] = trace_parent_recall(
                bars, case["kind"], case["side"], anchors, ends, coarse, grammar,
                displayed=automatic_parent_exact or auto_exact, in_pool=anchors in family_paths,
            )
    through = date.fromisoformat(reports[-1]["cutoff"])
    result = {"id": case["id"], "input_sha256":input_digest(rows[:stop],
              [event for event in factors if event["trade_date"] <= through]), "prefixes": reports}
    if quote_tick is not None:
        result["raw_tick_endpoint_diagnostics"] = [
            {"endpoint": day, **plateau_evidence(rows, projected, date.fromisoformat(day),
               "high" if high_first != bool(i % 2) else "low", through, tick=quote_tick,
               sessions=archive.sessions)}
            for i, day in enumerate(anchors)
        ]
    return result


def chan_case(archive, case):
    if "fixture" in case:
        frozen = json.loads((FIXTURES / case["fixture"]).read_text())["cases"][0]
        rows = [{"date":date.fromisoformat(r["dt"][:10]), **{k:r[k] for k in ("open","high","low","close")},
                 "volume":r["vol"]} for r in frozen["raw_rows"]]
        first = int(frozen["foundation"]["bis_confirmed_raw_count"][0]) - 1
        reference = [(p["start_dt"],p["end_dt"]) for p in frozen["units"]]
        factors = []
        units = [ConfirmedMove(str(i), "bi", r["direction"], datetime.fromisoformat(r["start_dt"]),
                    datetime.fromisoformat(r["end_dt"]), r["start_ticks"]/1000, r["end_ticks"]/1000,
                    r["low_ticks"]/1000, r["high_ticks"]/1000, datetime.fromisoformat(r["confirmed_dt"]))
                 for i,r in enumerate(frozen["units"])]
        leave_id, pull_id = (frozen["roles"][key]["unit"] for key in ("c", "proof"))
        ready = units[pull_id].confirmed_dt
        events = observe_center_exits(units, ready, "trend", track_center_lineage(units, ready, "trend"))
        event = next(e for e in events["events"] if e["leave_id"] == str(leave_id))
        evidence = {"from_upstream":True, "reference_trend":frozen["trend"], "departure_confirmation":str(units[leave_id].confirmed_dt),
                    "pullback_confirmation":str(ready), "outcome":event["status"],
                    "third_point_kind":event["third_point_kind"]}
    else:
        rows, factors = bars_for(archive, case)
        end = date.fromisoformat(case["cutoff"])
        rows = [r for r in rows if r["date"] <= end]
        final_priced = priced(rows, factors, case, len(rows))
        reference = list(zip(case["center_anchors"], case["center_anchors"][1:]))
        by_day = {r["date"].isoformat():r for r in final_priced}
        is_up = case["expected"] == "reentered_center"
        vals = [by_day[d]["high" if bool(i % 2) == is_up else "low"]
                for i,d in enumerate(case["center_anchors"])]
        # First endpoint is a low for CATL and a high for Moutai.
        edges = [(min(a,b),max(a,b)) for a,b in zip(vals, vals[1:])]
        evidence = {"geometric_center":(max(a for a,_ in edges), min(b for _,b in edges)),
                    "reference_exit":case["first_exit"], "reference_retest":case["first_retest"],
                    "retest_price":by_day[case["first_retest"]]["low" if is_up else "high"]}
        first = next(i for i,r in enumerate(rows) if r["date"].isoformat() == case["center_anchors"][0])
    reports = []
    for i in range(first, len(rows)):
        inputs = _chan_inputs(priced(rows, factors, case, i+1) if factors else rows[:i+1])
        f1 = analyze_f1(inputs, case["standard"])
        result = analyze_chan_profile(inputs, case["standard"])
        pens = [(b.start_dt.date().isoformat(), b.end_dt.date().isoformat()) for b in result.bis[:-1]]
        levels = f1.get("levels") or []
        count = sum(len(chain.get(k, ())) for row in levels
                    if (chain := row.get("next_level_points"))
                    for k in ("first_points","second_points","third_points"))
        reports.append({"cutoff":rows[i]["date"].isoformat(),
                        "reference_pens_confirmed":sum(pair in pens for pair in reference),
                        "confirmed_segments":len(f1["segments"]),
                        "completed_base":len(levels[0]["movements"]) if levels else 0,
                        "strict_points":count})
    seen = next((r["cutoff"] for r in reports if r["reference_pens_confirmed"] == len(reference)), None)
    through = rows[-1]["date"]
    return {"id":case["id"], "input_sha256":input_digest(rows,
            [event for event in factors if event["trade_date"] <= through]),
            "evidence":evidence,"reference_pens":len(reference),"all_reference_pens_first_seen":seen,"prefixes":reports}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--archive", required=True, type=Path, help="固定归档原文件，必须匹配标注摘要")
    parser.add_argument("--quote-tick", help="已核实的原始行情报价单位，仅附加端点诊断，不改变验收")
    parser.add_argument("--trace-parents", action="store_true", help="附加固定端点证明及搜索覆盖诊断")
    args = parser.parse_args()
    raw = (FIXTURES / "theory_manual" / "cases.json").read_bytes()
    labels = json.loads(raw)
    with args.archive.open("rb") as fd:
        if file_digest(fd, "sha256").hexdigest() != labels["archive_sha256"]:
            raise ValueError("归档摘要与冻结标注不一致")
    archive = Archive(args.data)
    result = {"labels_sha256":sha256(raw).hexdigest(),"source_archive_sha256":labels["archive_sha256"],
              "scope":"single_reviewer_diagnostic", "wave":[wave_case(archive,c,quote_tick=args.quote_tick,trace_parents=args.trace_parents) for c in labels["wave"]],
              "chan":[chan_case(archive,c) for c in labels["chan"]]}
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
