"""Separate, preregistered causal review of three Elliott research queues."""

import argparse
from collections import Counter
from pathlib import Path

from app.indicators.elliott import pivot_events
from app.indicators.elliott_adaptive import MODES, chart_input_error, discovery_queue
from app.services.theory_archive import Archive
from scripts.audit_theory_factor_evidence import ARCHIVE_SHA
from scripts.elliott_holdout import (
    MIN_NEGATIVES,
    MIN_POSITIVES,
    MIN_SPAN,
    _cases,
    _read,
    _save,
    build_holdout,
    freeze_wave_reviews,
    held_symbols,
    pack_digest,
)
from scripts.replay_elliott_parent_queue import _search, archive_sessions, chart_coverage, identity

TIMING_SCHEMA = "elliott-causal-holdout-v1"
MONITOR_BARS = 32
BUDGET = 18_000
MAX_JOBS = 48


def timing_truth(pack, first, second, decisions=None):
    if pack.get("timing_schema") != TIMING_SCHEMA or pack.get("price_basis") != "raw":
        raise ValueError("a frozen raw-price timing pack is required")
    return {"timing_schema": TIMING_SCHEMA, **freeze_wave_reviews(
        pack, first, second, decisions, monitor_bars=MONITOR_BARS)}


def evaluate_queues(bars, monitor_start):
    """Leading hypothesis is the first native proof in queue order, not a trade signal."""
    events = tuple(pivot_events(bars, 1))
    reports = {}
    for mode in MODES:
        queue, _ = discovery_queue(bars, mode, max_jobs=MAX_JOBS)
        jobs = [(family, *((bars[p.index]["date"], p.price) for p in (start, end)))
                for family, start, end in queue if bars[end.index]["date"] >= monitor_start]
        run = _search(bars, jobs, BUDGET, events, sparse=True)
        at = {(job["family"], job["start"], job["end"]): i for i, job in enumerate(run["checked"])}
        trees = sorted(map(identity, run["recursive"]), key=lambda row: at[(row[0], row[2][0], row[2][-1])])
        reports[mode] = (trees, run["spent"])
    return reports


def _summarize_cuts(cuts, axis, target, eligible):
    if target is None:
        return {"absent_leading_cuts": sum(bool(rows) for _, rows in cuts)}
    valid = [(day, rows) for day, rows in cuts if day >= eligible]
    lead = next((day for day, rows in valid if rows and rows[0] == target), None)
    any_hit = next((day for day, rows in valid if target in rows), None)
    tail = [rows for day, rows in valid if lead and day >= lead]
    return {"first_valid_leading": lead, "first_valid_any": any_hit,
            "first_valid_lead_lag": axis[lead]-axis[eligible] if lead else None,
            "premature_leading_cuts": sum(bool(rows and rows[0] == target) for day, rows in cuts if day < eligible),
            "premature_any_cuts": sum(target in rows for day, rows in cuts if day < eligible),
            "off_reference_leading_cuts": sum(bool(rows and rows[0] != target) for _, rows in cuts),
            "leading_retained_cuts": sum(bool(rows and rows[0] == target) for rows in tail),
            "leading_retention_opportunities": len(tail)}


def score_timing(pack, truth, sessions, *, evaluate=evaluate_queues):
    if (pack.get("timing_schema") != TIMING_SCHEMA or pack.get("price_basis") != "raw"
            or truth.get("timing_schema") != TIMING_SCHEMA or truth["pack_sha256"] != pack_digest(pack)):
        raise ValueError("timing label digest mismatch")
    cases = _cases(pack)
    if cases.keys() != truth["labels"].keys():
        raise ValueError("timing labels must cover the full pack")
    eligible_counts, excluded = Counter(), Counter()
    reports, totals = [], {mode: Counter() for mode in MODES}
    for key, case in cases.items():
        label, bars = truth["labels"][key], case["bars"]
        issue = chart_input_error(bars) if case["period"] == "day" else "unsupported_period"
        coverage = chart_coverage(bars, sessions)["status"]
        if issue or coverage != "verified":
            excluded[issue or coverage] += 1
            continue
        if label["state"] == "uncertain":
            excluded["uncertain_label"] += 1
            continue
        eligible_counts[label["state"]] += 1
        axis = {b["date"]: i for i, b in enumerate(bars)}
        count = max(0, len(bars)-MONITOR_BARS)
        monitor_start = bars[max(0, count-1)]["date"]
        calls, costs = {mode: [] for mode in MODES}, Counter()
        for cutoff in range(count, len(bars)):
            output = evaluate(bars[:cutoff+1], monitor_start)
            for mode in MODES:
                rows, cost = output[mode]
                valid = [(f, d, ends) for f, d, ends in rows
                         if ends and all(day in axis and axis[day] <= cutoff for day in ends)
                         and monitor_start <= ends[-1] and axis[ends[-1]]-axis[ends[0]] >= MIN_SPAN]
                calls[mode].append((bars[cutoff]["date"], valid))
                costs[mode] += cost
        target = None if label["state"] == "absent" else (label["family"], label["direction"], tuple(label["endpoints"]))
        scores = {}
        for mode in MODES:
            result = _summarize_cuts(calls[mode], axis, target, label.get("eligible_from"))
            result.update(spent=costs[mode], observed_cuts=len(calls[mode]))
            totals[mode].update({key: num for key, num in result.items() if key.endswith("_cuts")})
            if target is not None:
                lag = result["first_valid_lead_lag"]
                totals[mode]["missed_leading_cases" if lag is None else
                             "late_leading_cases" if lag else "on_time_leading_cases"] += 1
            totals[mode]["spent"] += costs[mode]
            scores[mode] = result
        reports.append({"case_id": key, "label_state": label["state"], "arms": scores})
    enough = eligible_counts["confirmed"] >= MIN_POSITIVES and eligible_counts["absent"] >= MIN_NEGATIVES
    return {"scope": "independent_timing_research_not_release_acceptance", "pack_sha256": truth["pack_sha256"],
            "monitor_bars": MONITOR_BARS, "budget_per_arm_per_cut": BUDGET, "max_jobs_per_arm_per_cut": MAX_JOBS,
            "eligible_counts": dict(eligible_counts), "excluded": dict(excluded), "totals": totals, "cases": reports,
            "evidence_status": "independent_timing_scores_only" if enough else "sample_insufficient"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="command", required=True)
    build = modes.add_parser("build")
    score = modes.add_parser("score")
    for command, names in ((build, ("archive", "data", "pack", "mapping", "template", "development-mapping")),
                           (score, ("archive", "pack", "first", "second", "output"))):
        for key in names:
            command.add_argument("--" + key, type=Path, required=True)
    build.add_argument("--per-venue", type=int, default=60)
    score.add_argument("--decisions", type=Path)
    args = parser.parse_args()
    if args.command == "score":
        pack = _read(args.pack)
        sessions = archive_sessions(args.archive, pack["archive_sha256"])
        truth = timing_truth(pack, _read(args.first), _read(args.second), _read(args.decisions) if args.decisions else None)
        _save(args.output, {"freeze": truth, "report": score_timing(pack, truth, sessions)})
        return
    sessions = archive_sessions(args.archive, ARCHIVE_SHA)
    excluded = held_symbols(Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "theory_manual")
    development = _read(args.development_mapping)["identity_mapping"]
    excluded.update(row["symbol"] for row in development.values())
    pack, mapping = build_holdout(Archive(args.data), ARCHIVE_SHA, excluded, args.per_venue, price_basis="raw",
                                  chart_eligible=lambda bars: chart_coverage(bars, sessions)["status"] == "verified"
                                  and chart_input_error(bars) is None)
    pack.update(timing_schema=TIMING_SCHEMA)
    digest = pack_digest(pack)
    _save(args.pack, pack)
    _save(args.mapping, {"pack_sha256": digest, "identity_mapping": mapping})
    _save(args.template, {"pack_sha256": digest, "reviewer": None, "monitor_bars": MONITOR_BARS,
                          "reviews": [{"case_id": row["case_id"], "state": None, "evidence": None,
                                       "family": None, "direction": None, "endpoints": None, "eligible_from": None}
                                      for row in pack["cases"]]})


if __name__ == "__main__":
    main()
