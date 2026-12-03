"""Exact coarse/fine endpoint evidence on the original daily price axis."""
from datetime import date
from itertools import pairwise, product

from app.indicators.elliott import pivot_events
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


def reconcile_period(parent, period, daily_bars, searcher=None):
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
        search = (searcher(a,b,kinds,final) if searcher is not None else
                  parse_wave_grammar(daily_bars, endpoint_query=(a,b), families=kinds, final=final,
                                     pivot_limit=45, budget=4000))
        result["bounded"] |= search["search_bounded"]
        eligible = [c for c in search["candidates"] if c["status"] in ("recursive_pass", "leaf_grain")]
        recursive_count = sum(c["status"] == "recursive_pass" for c in eligible)
        choices.append(eligible)
        result["legs"].append({"start": a, "end": b, "families": list(kinds),
                               "candidate_count": len(search["candidates"]),
                               "recursive_count": recursive_count, "leaf_count": len(eligible) - recursive_count,
                               "endpoint_status": search.get("endpoint_status"), "chosen": None,
                               "available_families": [c["family"] for c in eligible]})
    if all(choices):
        legal = (children for children in product(*choices)
                 if valid_children(parent["family"], tuple(c["family"] for c in children))
                 and (parent["family"] != "I" or parent.get("subtype") not in ("short", "touch")
                      or (children[-1]["family"] == "I" and children[-1]["status"] == "recursive_pass")))
        children = max(legal, key=lambda group: (sum(c["status"] == "recursive_pass" for c in group),
                                                 sum(c["score"] for c in group)), default=None)
        if children is not None:
            for leg, child in zip(result["legs"],children,strict=True):
                leg["chosen"] = child
            result["confirmed_at"] = max([result["confirmed_at"], *[c["confirmed_at"] for c in children]])
            complete = all(c["status"] == "recursive_pass" for c in children)
            result["status"] = "exact_direct_children" if complete else "exact_endpoints_leaf_geometry"
            result["reason"] = ("shared_daily_endpoints_and_parent_grammar" if complete
                                else "direct_children_match_parent_but_finer_subdivision_unproved")
            result["child_score"] = sum(c["score"] for c in children)/len(children)
            return result
    covered = sum(bool(choices_for_leg) for choices_for_leg in choices)
    if 0 < covered < len(choices):
        result["status"] = "partial_direct_children"
    statuses = {leg["endpoint_status"] for leg in result["legs"]}
    if "endpoint_not_confirmed_on_fine_axis" in statuses:
        result["reason"] = "endpoint_not_confirmed_on_fine_axis"
    elif "anchored_extreme_overrun" in statuses:
        result["reason"] = "anchored_extreme_overrun"
    elif "insufficient_fine_pivots" in statuses:
        result["reason"] = "insufficient_fine_pivots"
    else:
        result["reason"] = "bounded_search" if result["bounded"] else "no_complete_direct_child_proof"
    return result


def reconcile_candidates(candidates,period,daily_bars,budget=24000):
    """Rank every displayed parent, using a shared lattice, cache and budget."""
    if budget<1:
        raise ValueError("跨周期搜索预算必须为正")
    if not candidates:
        return None
    events = list(pivot_events(daily_bars, 1))
    remaining=budget
    cache={}
    def search(a,b,kinds,final):
        nonlocal remaining
        key=(a["date"],a["price"],b["date"],b["price"],kinds,final)
        if key not in cache:
            if remaining<=0:
                return {"search_bounded": True, "candidates": [], "endpoint_status": "shared_budget_exhausted"}
            parsed=parse_wave_grammar(daily_bars,endpoint_query=(a,b),families=kinds,final=final,
                                      pivot_limit=45, budget=min(4000, remaining), confirmed_lattice=(), confirmed_events=events)
            remaining-=parsed["partitions_examined"]+parsed["combinations_examined"]
            cache[key]=parsed
        return cache[key]
    evaluated=[]
    for i,parent in enumerate(candidates):
        result=reconcile_period(parent,period,daily_bars,searcher=search)
        result["candidate_index"]=i
        result["parent_score"]=parent["score"]
        result["joint_score"]=.7*parent["score"]+.3*result.get("child_score",0.)
        evaluated.append(result)
    def rank(result):
        return ({"exact_direct_children": 0, "exact_endpoints_leaf_geometry": 1,
                 "partial_direct_children": 2}.get(result["status"], 3),
                -sum(leg["recursive_count"] > 0 for leg in result["legs"]),
                -sum(leg.get("leaf_count", 0) > 0 for leg in result["legs"]),
                -result["joint_score"],result["candidate_index"])
    evaluated.sort(key=rank)
    best=dict(evaluated[0])
    best["alternatives"]=[{"candidate_index":r["candidate_index"],"family":r["family"],
                           "status":r["status"],"reason":r["reason"],"joint_score":r["joint_score"],
                           "bounded":r["bounded"],"covered_legs":sum(leg["recursive_count"]>0 for leg in r["legs"])}
                          for r in evaluated]
    best["search_evaluations"]=budget-remaining
    best["search_budget"]=budget
    best["bounded"]=any(r["bounded"] for r in evaluated)
    return best
