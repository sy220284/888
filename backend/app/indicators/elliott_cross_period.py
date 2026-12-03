"""Exact coarse/fine endpoint evidence on the original daily price axis."""
from datetime import date
from itertools import pairwise, product

from app.indicators.elliott_grammar import child_templates, parse_wave_grammar, valid_children


def bucket(day, period):
    if period == "month":
        return day.year, day.month
    iso = day.isocalendar()
    return iso.year, iso.week


def source_endpoints(parent, period, daily_bars):
    groups = {}
    for row in daily_bars:
        groups.setdefault(bucket(date.fromisoformat(row["date"]), period), []).append(row)
    points = parent["endpoints"]
    mapped = []
    for i, point in enumerate(points):
        rows = groups.get(bucket(date.fromisoformat(point["date"]), period), [])
        neighbor = points[i+1] if i == 0 else points[i-1]
        key = "high" if point["price"] > neighbor["price"] else "low"
        matches = [row for row in rows if row[key] == point["price"]]
        mapped.append({"period_date": point["date"], "price": point["price"],
                       "date": matches[0]["date"] if len(matches)==1 else None,
                       "status": "mapped" if len(matches)==1 else "ambiguous_extreme" if matches else "missing_extreme"})
    return mapped


def reconcile_period(parent, period, daily_bars):
    """Attempt exact direct-child coverage of one declared coarse candidate."""
    mapped = source_endpoints(parent, period, daily_bars)
    result = {"period": period, "family": parent["family"], "endpoints": mapped,
              "status": "unresolved", "legs": [], "bounded": False,
              "confirmed_at": parent["confirmed_at"]}
    if any(p["date"] is None for p in mapped) or any(a["date"] >= b["date"] for a,b in pairwise(mapped)):
        result["reason"] = "source_extreme_missing_ambiguous_or_out_of_order"
        return result
    templates = child_templates(parent["family"], len(mapped)-1)
    if not templates:
        result["reason"] = "parent_grammar_unavailable"
        return result
    choices = []
    for i,(a,b) in enumerate(pairwise(mapped)):
        kinds = tuple(dict.fromkeys(k for template in templates for k in template[i]))
        final = parent["family"] not in ("MZ", "CMB") or i == len(mapped)-2
        search = parse_wave_grammar(daily_bars, endpoint_query=(a,b), families=kinds, final=final,
                                    pivot_limit=45, budget=4000)
        result["bounded"] |= search["search_bounded"]
        eligible = [c for c in search["candidates"] if c["status"] == "recursive_pass"]
        choices.append(eligible)
        result["legs"].append({"start": a, "end": b, "families": list(kinds),
                               "candidate_count": len(search["candidates"]),
                               "recursive_count": len(eligible), "chosen": None})
    if all(choices):
        for children in product(*choices):
            if valid_children(parent["family"], tuple(c["family"] for c in children)):
                for leg, child in zip(result["legs"],children,strict=True):
                    leg["chosen"] = child
                result["confirmed_at"] = max([result["confirmed_at"], *[c["confirmed_at"] for c in children]])
                result["status"] = "exact_direct_children"
                result["reason"] = "shared_daily_endpoints_and_parent_grammar"
                return result
    result["reason"] = "bounded_search" if result["bounded"] else "no_complete_direct_child_proof"
    return result
