"""Fixed-path diagnostics: separate geometry, discovery and evidence for child legs."""

from itertools import pairwise

from app.indicators.elliott import endpoint_pivot_query, pivot_events
from app.indicators.elliott_grammar import (
    child_templates,
    geometry,
    parse_wave_grammar,
)
from app.indicators.elliott_paths import leg_envelope_holds
from app.indicators.theory_compute import price_axis

LABELS = {"I": "12345", "Z": "ABC"}


def root_visit_status(grammar, family, direction, dates):
    """Classify actual root interval visits; an interval visit is not a path enumeration."""
    def exact(row):
        return (row["family"] == family and row["direction"] == direction
                and tuple(p["date"] for p in row["endpoints"]) == tuple(dates))
    if any(map(exact, grammar["candidates"])):
        return "exact_path_retained"
    if any(map(exact, grammar.get("review_candidates", ()))):
        return "exact_path_review_only"
    start, end = dates[0], dates[-1]
    visit = next((row for row in grammar["covered_ranges"] if row["end"] == end), None)
    if visit is None:
        return "terminal_not_in_root_search_window"
    if start in visit["completed_starts"]:
        return "interval_examined_exact_path_not_retained"
    if visit["partial_start"] == start:
        return "interval_search_partial"
    return "interval_not_visited"


def audit_parent_legs(bars, family, direction, dates, *, budget=18000, pivot_limit=45):
    """Check a fixed completed path without electing it or changing the root search.

    The sum of per-leg budgets never exceeds the supplied budget. A failed
    search on this lattice is not proof that a child cannot exist elsewhere.
    """
    if family not in LABELS or direction not in ("up", "down"):
        raise ValueError("unsupported parent family or direction")
    labels = LABELS[family]
    if len(dates) != len(labels) + 1 or list(dates) != sorted(set(dates)):
        raise ValueError("invalid parent dates")
    if budget < len(labels) or pivot_limit < 4:
        raise ValueError("invalid parent proof bounds")
    result = {"scope": "fixed_parent_path_diagnostic", "family": family,
              "direction": direction, "dates": list(dates), "limit": budget,
              "spent": 0, "legs": []}
    raw = tuple(pivot_events(bars, 1))
    event = {(bars[p.index]["date"], p.high): p for p in raw}
    points = tuple(event.get((day, (direction == "up") == (i % 2 == 1))) for i, day in enumerate(dates))
    missing = [d for d, p in zip(dates, points, strict=True) if p is None]
    if missing:
        return {**result, "status": "endpoint_not_confirmed", "missing_on_fine_axis": missing}
    axis = price_axis(bars)
    if not all(leg_envelope_holds(a, b, axis) for a, b in pairwise(points)):
        return {**result, "status": "leg_envelope_failed"}
    shape = geometry(family, [p.price for p in points], [p.index - points[0].index for p in points])
    result["geometry"] = shape["status"]
    if shape["status"] != "geometry_pass" or shape["subtype"] != "regular":
        return {**result, "status": "parent_geometry_failed"}
    queries = endpoint_pivot_query(bars, raw)
    allowed = child_templates(family, len(labels))[0]
    share, remainder = divmod(budget, len(labels))
    latest_confirmation = max(bars[p.confirmed_at]["date"] for p in points)
    for i, (pair, label, families) in enumerate(zip(pairwise(points), labels, allowed, strict=True)):
        ends = [{"date": bars[p.index]["date"], "price": p.price} for p in pair]
        limit = share + int(i < remainder)
        bar_count = pair[1].index - pair[0].index + 1
        minimum = min(count + 1 for kind in families for count in (3, 5) if child_templates(kind, count))
        leg = {"role": f"{family}.{label}", "start": ends[0]["date"], "end": ends[1]["date"],
               "allowed_families": list(families), "limit": limit,
               "axis_bar_count": bar_count, "minimum_child_endpoints": minimum}
        if bar_count < minimum:
            result["legs"].append({**leg, "spent": 0, "endpoint_status": None,
                                   "search_incomplete": False, "child_family": None,
                                   "status": "time_resolution_insufficient"})
            continue
        child = parse_wave_grammar(bars, endpoint_query=ends, pivot_limit=pivot_limit,
                                   budget=limit, families=families, **queries)
        kept = [r for r in child["candidates"] if r["status"] in ("recursive_pass", "leaf_grain")]
        best = next((r for r in kept if r["status"] == "recursive_pass"), kept[0] if kept else None)
        if best is not None:
            latest_confirmation = max(latest_confirmation, best["confirmed_at"])
        cost = child["partitions_examined"] + child["combinations_examined"]
        result["spent"] += cost
        result["legs"].append({**leg, "spent": cost,
                               "endpoint_status": child["endpoint_status"], "search_incomplete": child["search_bounded"],
                               "child_family": best["family"] if best else None,
                               "status": best["status"] if best else
                                   "search_incomplete" if child["search_bounded"] else "no_verified_child"})
    statuses = {leg["status"] for leg in result["legs"]}
    if "search_incomplete" in statuses:
        status = "search_incomplete"
    elif statuses & {"no_verified_child", "time_resolution_insufficient"}:
        status = "child_evidence_missing_on_tested_axis"
    elif statuses == {"recursive_pass"}:
        status = "recursive_children_found"
    else:
        status = "child_geometry_at_leaf_grain"
    return {**result, "status": status, "known_from": latest_confirmation}
