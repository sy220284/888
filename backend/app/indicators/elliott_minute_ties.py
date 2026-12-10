"""Sensitivity of a child shape to equal-price minute boundary choices."""

from collections import Counter
from dataclasses import asdict
from datetime import datetime, timedelta
from itertools import groupby, pairwise, product

from app.indicators.elliott import Pivot, endpoint_pivot_query, pivot_events
from app.indicators.elliott_grammar import geometry, parse_wave_grammar
from app.indicators.elliott_minute_dag import audit_simple_children
from app.indicators.elliott_paths import leg_envelope_holds
from app.indicators.theory_compute import price_axis

PAIR_LIMIT = 16
SUPPORTED = {"recursive_pass", "leaf_grain"}


def tied_options(chart, day, field, minutes):
    """Describe all tied hits on a previously verified complete minute axis."""
    indexes = [i for i, r in enumerate(chart) if r["date"][:10] == day.isoformat()]
    extreme = (max if field == "high" else min)(chart[i][field] for i in indexes)
    hits = [i for i in indexes if chart[i][field] == extreme]
    is_high = field == "high"
    opposite = "low" if is_high else "high"
    pivots, runs = [], []
    unresolved = 0

    def past_boundary(value):
        return value < extreme if is_high else value > extreme

    for _, group in groupby(enumerate(hits), key=lambda p: p[1] - p[0]):
        indexes = [i for _, i in group]
        first, last = indexes[0], indexes[-1]
        timestamps = [datetime.fromisoformat(chart[i]["date"]) for i in indexes]
        status = "confirmed_equal_price_run"
        if first == 0 or last + 1 == len(chart):
            status = "missing_confirmation_flank"
        elif not all(past_boundary(chart[i][field]) for i in (first - 1, last + 1)):
            status = "not_a_confirmed_local_turn"
        elif any((chart[i][opposite] < min(chart[i-1][opposite], chart[i+1][opposite])) if is_high
                 else (chart[i][opposite] > max(chart[i-1][opposite], chart[i+1][opposite])) for i in indexes):
            # A minute that also supplies the opposite strict extreme has
            # no documented high/low order. Keep that whole run unresolved.
            status = "intrabar_order_unknown"
        if status == "confirmed_equal_price_run":
            pivots.extend(Pivot(i, extreme, is_high, last + 1) for i in indexes)
        else:
            unresolved += len(indexes)
        runs.append({"times": [chart[i]["date"] for i in indexes], "status": status,
                     "known_from": chart[last+1]["date"] if status == "confirmed_equal_price_run" else None,
                     "crosses_nontrading_break": any(b-a > timedelta(minutes=minutes)
                                                       for a, b in pairwise(timestamps))})
    return {"pivots": pivots, "runs": runs, "unresolved": unresolved, "hit_count": len(hits)}


def scan_simple_geometry(chart, events, start, end, families, budget, *, on_witness=None):
    """Test complete three-leg OHLC geometry without needing a recursive cell."""
    kinds = [kind for kind in families if kind in ("Z", "F")]
    spent = 0
    counts = Counter()
    witnesses = {}
    axis = price_axis(chart)
    first, last = [], []

    def receipt(bounded):
        return {"scope": "three_leg_price_geometry_only", "spent": spent, "bounded": bounded,
                "families": dict(counts), "witnesses": witnesses}

    if not kinds:
        return receipt(False)
    for point in events:
        if not start.index < point.index < end.index:
            continue
        if spent >= budget:
            return receipt(True)
        spent += 1
        if point.high != start.high and leg_envelope_holds(start, point, axis):
            first.append(point)
        elif point.high != end.high and leg_envelope_holds(point, end, axis):
            last.append(point)
    for a, b in product(first, last):
        if spent >= budget:
            return receipt(True)
        spent += 1
        if a.index >= b.index or not leg_envelope_holds(a, b, axis):
            continue
        path = (start, a, b, end)
        times = [p.index - start.index for p in path]
        for kind in kinds:
            if spent >= budget:
                return receipt(True)
            spent += 1
            result = geometry(kind, [p.price for p in path], times)
            if result["status"] == "geometry_pass":
                counts[kind] += 1
                if on_witness is not None:
                    on_witness(kind, path)
                witnesses.setdefault(kind, [chart[p.index]["date"] for p in path])
    return receipt(False)


def _audit_simple_boundaries(chart, raw, left, right, families, budget, pivot_limit, parser, sparse, feasibility):
    feasibility_options = {"prune_infeasible_partitions": True} if feasibility else {}
    pairs = list(product(left, right))
    geometry_limit = budget // 2
    witnesses, geometries = [], []
    spent = 0
    for i, (a, b) in enumerate(pairs):
        cap = (geometry_limit - spent) // (len(pairs) - i)
        receipt = scan_simple_geometry(chart, raw, a, b, families, cap,
                                       on_witness=lambda kind, path: witnesses.append((kind, path)))
        spent += receipt["spent"]
        geometries.append({"start": chart[a.index]["date"], "end": chart[b.index]["date"], **receipt})
    extra = endpoint_pivot_query(chart, raw)
    coordinates = extra.pop("event_coordinates")

    def resolve(options, start, end, cap):
        anchors = {(chart[p.index]["date"], p.price): p for p in (start, end)}
        query = [{"date": stamp, "price": price} for stamp, price in anchors]
        search = parser(chart, families=options, endpoint_query=query, budget=cap, pivot_limit=pivot_limit,
                        event_coordinates={**coordinates, **anchors}, sparse_partitions=sparse, **extra, **feasibility_options)
        supported = sorted({c["family"] for c in search["candidates"] if c["status"] in SUPPORTED})
        complete_statuses = {"exact", "insufficient_fine_pivots", "anchored_extreme_overrun"}
        bounded = search["search_bounded"] or search["endpoint_status"] not in complete_statuses
        return {"status": "supported" if supported else "bounded" if bounded else "absent",
                "spent": search["partitions_examined"] + search["combinations_examined"],
                "endpoint_status": search["endpoint_status"], "search_bounded": bounded,
                "retryable": bool(search.get("budget_exhausted")), "supported_families": supported,
                **({"feasibility_pruned_branches": search["feasibility_pruned_branches"]} if feasibility else {}),
                "pruned_branches": search.get("pruned_branches"),
                "skipped_logical_partitions": search.get("skipped_logical_partitions")}

    proof = audit_simple_children(witnesses, resolve, budget=budget - spent, prioritize_shared=feasibility)
    for job in proof["jobs"]:
        for name in ("start", "end"):
            point = job[name]
            job[name] = {**asdict(point), "date": chart[point.index]["date"],
                         "known_from": chart[point.confirmed_at]["date"]}
    mode = "feasible_branch_checks" if feasibility else "branch_checks" if sparse else "logical_partitions"
    return {"partition_budget_mode": mode,
            "pivot_radius": 1, "pivot_limit": pivot_limit, "geometry_spent": spent,
            "spent": spent + proof["spent"], "simple_geometry": geometries, "child_job_audit": proof}


def compare_tied_child(chart, first, side, last, families, *, minutes, budget, pivot_limit=45,
                       parser=parse_wave_grammar, sparse_partitions=False, audit_child_legs=False,
                       prune_infeasible_partitions=False):
    """Compare every observed alternative without promoting it into the pivot lattice."""
    left = tied_options(chart, first, side, minutes)
    right = tied_options(chart, last, "low" if side == "high" else "high", minutes)
    total = left["hit_count"] * right["hit_count"]
    results = []
    report = {"scope": "conditional_minute_boundary_sensitivity", "unique_time": False,
              "limit": budget, "spent": 0, "pairs_total": total, "pair_results": results,
              "start_runs": left["runs"], "end_runs": right["runs"]}
    if total > PAIR_LIMIT or total > budget:
        return {**report, "status": "candidate_limit"}
    if not left["pivots"] or not right["pivots"]:
        return {**report, "status": "boundary_confirmation_unresolved"}
    raw = tuple(pivot_events(chart, 1))
    if audit_child_legs:
        audit = _audit_simple_boundaries(chart, raw, left["pivots"], right["pivots"],
                                         families, budget, pivot_limit, parser, sparse_partitions, prune_infeasible_partitions)
        status = ("boundary_confirmation_unresolved" if len(audit["simple_geometry"]) != total else
                  "conditional_child_leg_audit")
        return {**report, **audit, "status": status}
    extra = endpoint_pivot_query(chart, raw)
    # A tied time is admitted only to the exact boundary lookup for that
    # pair. It never becomes an interior pivot or part of a default scan.
    coordinates = extra.pop("event_coordinates")
    share, remainder = divmod(budget, total)
    meter_options = {"sparse_partitions": True} if sparse_partitions else {}
    for i, (a, b) in enumerate(product(left["pivots"], right["pivots"])):
        ends = [{"date": chart[p.index]["date"], "price": p.price} for p in (a, b)]
        anchors = {**coordinates, **{(e["date"], e["price"]): p for e, p in zip(ends, (a, b), strict=True)}}
        limit = share + int(i < remainder)
        search = parser(chart, endpoint_query=ends, families=families, pivot_limit=pivot_limit,
                        budget=limit, event_coordinates=anchors, **extra, **meter_options)
        supported = [row for row in search["candidates"] if row["status"] in SUPPORTED]
        spent = search["partitions_examined"] + search["combinations_examined"]
        simple = (scan_simple_geometry(chart, raw, a, b, families, limit - spent)
                  if search["endpoint_status"] == "pivot_limit" else None)
        total_spent = spent + (simple["spent"] if simple else 0)
        report["spent"] += total_spent
        results.append({"start": ends[0]["date"], "end": ends[1]["date"], "limit": limit,
                        "spent": total_spent, "recursive_search_spent": spent,
                        "simple_geometry": simple,
                        "partition_budget_mode": search.get("partition_budget_mode", "logical_partitions"),
                        "pruned_branches": search.get("pruned_branches"),
                        "skipped_logical_partitions": search.get("skipped_logical_partitions"),
                        "search_bounded": search["search_bounded"], "endpoint_status": search["endpoint_status"],
                        "families": sorted({r["family"] for r in supported}),
                        "recursive_families": sorted({r["family"] for r in supported
                                                      if r["status"] == "recursive_pass"})})
    if len(results) != total:
        return {**report, "status": "boundary_confirmation_unresolved"}
    if any(row["search_bounded"] for row in results):
        if all((simple := row["simple_geometry"]) is not None and not simple["bounded"] for row in results):
            common = set.intersection(*(set(row["simple_geometry"]["families"]) for row in results))
            report["shared_simple_geometry"] = sorted(common)
        return {**report, "status": "search_incomplete"}
    family_sets = {tuple(row["families"]) for row in results}
    if len(family_sets) > 1:
        return {**report, "status": "boundary_sensitive"}
    unique = next(iter(family_sets))
    if not unique:
        return {**report, "status": "no_verified_child_across_boundaries"}
    if len(unique) != 1:
        return {**report, "status": "supported_family_not_unique"}
    kind = unique[0]
    evidence = ("invariant_recursive_child" if all(kind in r["recursive_families"] for r in results)
                else "invariant_child_geometry")
    return {**report, "status": evidence, "invariant_family": kind}
