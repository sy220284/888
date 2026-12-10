"""Compare fixed and adaptive parent-wave discovery without changing production."""

import argparse
import json
import tarfile
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from hashlib import file_digest
from pathlib import Path

from app.indicators.elliott import confirmed_pivots, endpoint_pivot_query, pivot_events
from app.indicators.elliott_adaptive import MODES, ROOT_FAMILIES, adaptive_profile, discovery_queue
from app.indicators.elliott_coarse import SHAPES, completed_parent_history
from app.indicators.elliott_grammar import parse_wave_grammar
from app.indicators.elliott_parent_preflight import preflight_jobs
from app.indicators.elliott_parent_proof import root_visit_status
from scripts.elliott_holdout import _cases, pack_digest

FAMILY = {shape.name: code for code, shape in SHAPES.items()}


def identity(row):
    return row["family"], row["direction"], tuple(p["date"] for p in row["endpoints"])


def _ordinary_trees(rows):
    return [r for r in rows if r["family"] in ROOT_FAMILIES and r["status"] == "recursive_pass"
            and r["subtype"] == "regular"]


def _search(bars, jobs, budget, events, *, sparse):
    if budget < len(jobs):
        raise ValueError("budget must permit at least one visit per queued job")
    query = endpoint_pivot_query(bars, events) if jobs else {}
    meter = dict(sparse_partitions=True, prune_infeasible_partitions=True) if sparse else {}
    spent = 0
    checked, kept = [], {}
    for i, (family, start, end) in enumerate(jobs):
        allowance = (budget-spent)//(len(jobs)-i)
        parsed = parse_wave_grammar(bars, families=(family,), endpoint_query=[dict(zip(("date","price"), p, strict=True))
                                    for p in (start,end)], budget=allowance, **query, **meter)
        cost = parsed["partitions_examined"] + parsed["combinations_examined"]
        spent += cost
        checked.append(dict(family=family, start=start[0], end=end[0], status=parsed["endpoint_status"],
                            bounded=parsed["search_bounded"], limit=allowance, spent=cost))
        kept.update((identity(row), row) for row in _ordinary_trees(parsed["candidates"]))
    return {"meter": "feasible_branch_checks" if sparse else "logical_partitions", "jobs": len(jobs),
            "spent": spent, "checked": checked, "recursive": [kept[key] for key in sorted(kept)]}


def chart_coverage(bars, sessions):
    if not bars or sessions is None:
        return {"status": "unverified_coverage"}
    dates = {row["date"] for row in bars}
    window = set(sessions[bisect_left(sessions, min(dates)):bisect_right(sessions, max(dates))])
    if dates - window:
        return {"status": "date_not_in_calendar"}
    if missing := window - dates:
        return {"status": "missing_sessions", "missing_sessions": len(missing)}
    return {"status": "verified"}


def archive_sessions(path, expected_digest):
    with path.open("rb") as fd:
        if file_digest(fd, "sha256").hexdigest() != expected_digest:
            raise ValueError("archive digest does not match the frozen pack")
    with tarfile.open(path, "r|gz") as data:
        for member in data:
            if member.name == "qlib_bin/calendars/day.txt" and member.isfile() and member.size < 1_000_000:
                with data.extractfile(member) as fd:
                    sessions = tuple(fd.read().decode("ascii").splitlines())
                if sessions and sessions == tuple(sorted(set(sessions))):
                    return sessions
                break
    raise ValueError("archive has no valid daily trading calendar")


def _preflight_report(bars, budget, max_jobs, events):
    jobs, pre = preflight_jobs(confirmed_pivots(bars, 1), max_jobs=max_jobs, limit=budget//4)
    prepared = [(family, *((bars[p.index]["date"], p.price) for p in (start, end)))
                for family, start, end in jobs]
    proof = _search(bars, prepared, budget-pre["spent"], events, sparse=True)
    return {**proof, "meter": "preflight_checks_plus_native_branch_checks",
            "proof_spent": proof["spent"], "spent": pre["spent"]+proof["spent"], "preflight": pre}


def chart_report(bars, period, *, budget, max_jobs=48, coverage_verified=False, preflight=False):
    profile = adaptive_profile(bars, coverage_verified=coverage_verified)
    if profile.get("reason") in ("invalid_ohlc", "invalid_dates", "unverified_coverage"):
        return {"profile": profile, "baseline_recursive": [], "coarse_candidates": [],
                "coarse_anchors": _search(bars, [], budget, (), sparse=False),
                "shadow": {mode: _search(bars, [], budget, (), sparse=True)
                           for mode in (*MODES, "preflight") if mode != "preflight" or preflight}}
    events = tuple(pivot_events(bars, 1))
    anchored = defaultdict(list)
    baseline = parse_wave_grammar(bars, budget=budget)
    for row in completed_parent_history(bars, period=period, existing=[]):
        family = FAMILY[row["pattern"]]
        direction = "up" if row["direction"] == "上行" else "down"
        points = row["points"]
        dates = [p["date"] for p in points]
        a, b = ((p["date"], p["price"]) for p in (points[0],points[-1]))
        anchored[(family, a, b)].append({"identity": (family, direction, dates),
                                        "default_status": root_visit_status(baseline, family, direction, dates)})
    report = {"baseline_recursive": _ordinary_trees(baseline["candidates"]),
              "coarse_candidates": [p for group in anchored.values() for p in group],
              "coarse_anchors": _search(bars,list(anchored),budget,events,sparse=False), "shadow": {}}
    for mode in MODES:
        queue, profile = discovery_queue(bars,mode,max_jobs=max_jobs)
        jobs = [(family, *((bars[p.index]["date"],p.price) for p in (start,end)))
                for family,start,end in queue]
        report["shadow"][mode] = _search(bars,jobs,budget,events,sparse=True)
        report["profile"] = profile
    if preflight:
        report["shadow"]["preflight"] = _preflight_report(bars, budget, max_jobs, events)
    return report


def run(pack, mapping, per_exchange, *, budget, max_jobs, sessions=None, preflight=False):
    cases = _cases(pack)
    digest = pack_digest(pack)
    if (mapping["pack_sha256"] != digest or set(mapping["identity_mapping"]) != set(cases)
            or per_exchange < 1):
        raise ValueError("invalid pack mapping or selection")
    exchanges = {name: [cid for cid in sorted(cases)
                        if mapping["identity_mapping"][cid]["symbol"].endswith("." + name)][:per_exchange]
                 for name in ("SH", "SZ", "BJ")}
    if any(len(group) != per_exchange for group in exchanges.values()):
        raise ValueError("not enough exchange cases")
    rows = []
    for exchange, group in exchanges.items():
        for cid in group:
            case = cases[cid]
            coverage = chart_coverage(case["bars"], sessions)
            row = chart_report(case["bars"],case["period"],budget=budget,max_jobs=max_jobs,
                               coverage_verified=coverage["status"] == "verified", preflight=preflight)
            rows.append({"case_id": cid,"exchange": exchange,"as_of": case["bars"][-1]["date"],
                         "coverage": coverage, **row})

    def summarize(rows):
        result = {"charts":len(rows),"coverage":Counter(r["coverage"]["status"] for r in rows),
                  "profile_status":Counter(r["profile"]["status"] for r in rows),
                  "fallback":Counter(r["profile"]["reason"] for r in rows if "reason" in r["profile"]),
                  "coarse_candidates":sum(len(r["coarse_candidates"]) for r in rows),
                  "coarse_anchors":sum(r["coarse_anchors"]["jobs"] for r in rows),
                  "baseline_recursive":sum(len(r["baseline_recursive"]) for r in rows)}
        result["arms"] = {}
        for mode in ("coarse_anchors", *MODES, *(("preflight",) if preflight else ())):
            result["arms"][mode] = Counter()
            for row in rows:
                lane = row["coarse_anchors"] if mode == "coarse_anchors" else row["shadow"][mode]
                baseline = set(map(identity,row["baseline_recursive"]))
                fixed = set(map(identity,row["shadow"]["fixed"]["recursive"]))
                found = set(map(identity,lane["recursive"]))
                result["arms"][mode].update(dict(jobs=lane["jobs"],spent=lane["spent"],recursive=len(found),
                     charts_with_tree=int(bool(found)),new_vs_default=len(found-baseline),
                     new_vs_fixed=len(found-fixed),lost_vs_fixed=len(fixed-found),
                     bounded=sum(j["bounded"] for j in lane["checked"])))
                if "preflight" in lane:
                    result["arms"][mode].update({**lane["preflight"]["rejected"],
                                                 "preflight_spent": lane["preflight"]["spent"],
                                                 "proof_spent": lane["proof_spent"]})
        return result
    return {"scope":"unlabeled_structure_and_search_coverage_only","budget_per_chart_per_arm":budget,
            "max_jobs_per_shadow_arm":max_jobs,"input_pack_sha256":digest,"selection":exchanges,
            "summary":{"all":summarize(rows),**{ex:summarize([r for r in rows if r["exchange"] == ex])
                                               for ex in exchanges}},"cases":rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("pack","mapping","output"):
        parser.add_argument("--"+key,required=True,type=Path)
    parser.add_argument("--archive", type=Path,
                        help="pinned pack archive; without its calendar, all charts are unverified")
    parser.add_argument("--preflight", action="store_true",
                        help="add the structural shortlist on development data only")
    parser.add_argument("--per-exchange",type=int,default=8)
    parser.add_argument("--budget",type=int,default=18_000)
    parser.add_argument("--max-jobs",type=int,default=48)
    args = parser.parse_args()
    pack = json.loads(args.pack.read_text())
    if args.preflight and pack.get("timing_schema"):
        parser.error("preflight development must not open a sealed timing holdout")
    sessions = archive_sessions(args.archive, pack["archive_sha256"]) if args.archive else None
    report = run(pack,json.loads(args.mapping.read_text()),args.per_exchange,
                 budget=args.budget,max_jobs=args.max_jobs,sessions=sessions,preflight=args.preflight)
    args.output.write_text(json.dumps(report,ensure_ascii=False,sort_keys=True,allow_nan=False)+"\n")
    print(json.dumps(report["summary"]["all"],ensure_ascii=False))


if __name__ == "__main__":
    main()
