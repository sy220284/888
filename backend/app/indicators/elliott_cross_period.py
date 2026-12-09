"""Exact coarse/fine endpoint evidence on the original daily price axis."""
from datetime import date
from itertools import pairwise

from app.indicators.elliott import endpoint_pivot_query, pivot_events
from app.indicators.elliott_degree import (
    combination_degree_accounting,
    degree_index_for,
    wave_label,
)
from app.indicators.elliott_grammar import child_templates, compound_identity, parse_wave_grammar
from app.indicators.theory_search_budget import SearchBudget


def _price_eq(a, b):
    """Endpoint price equality tolerant of float dust only.

    Prices are tick-quantized upstream; coarse aggregates and daily rows can
    still differ by binary float dust after adjustment projection. Anything
    beyond dust is a genuinely different price and must not match.
    """
    return abs(a - b) <= max(1e-9, 1e-9 * max(abs(a), abs(b)))


def bucket(day, period):
    if period == "month":
        return day.year, day.month
    iso = day.isocalendar()
    return iso.year, iso.week


def _groups(bars, period):
    groups = {}
    for row in bars:
        groups.setdefault(bucket(date.fromisoformat(row["date"]), period), []).append(row)
    return groups


def source_endpoints(parent, period, daily_bars, *, groups=None):
    if groups is None:
        groups = _groups(daily_bars, period)
    points = parent["endpoints"]
    mapped = []
    for i, point in enumerate(points):
        rows = groups.get(bucket(date.fromisoformat(point["date"]), period), [])
        neighbor = points[i+1] if i == 0 else points[i-1]
        key = "high" if point["price"] > neighbor["price"] else "low"
        matches = [row for row in rows if _price_eq(row[key], point["price"])]
        mapped.append({"period_date": point["date"], "price": point["price"], "extreme": key,
                       "period_confirmed_at": point.get("confirmed_at", parent["confirmed_at"]),
                       "date": matches[0]["date"] if len(matches)==1 else None,
                       "status": "mapped" if len(matches)==1 else "ambiguous_extreme" if matches else "missing_extreme"})
    return mapped


def _best_children(parent, templates, choices, proofs, limit):
    """Maximize additive evidence within each legal child template."""
    examined = 0
    best = None
    compound = parent["family"] == "CMB"
    truncated = parent["family"] == "I" and parent.get("subtype") in ("short", "touch")
    by_family = []
    for index, leg in enumerate(choices):
        families = {}
        for order, child in enumerate(leg):
            kind, status = child["family"], child["status"]
            if truncated and index == len(choices) - 1 and (kind, status) != ("I", "recursive_pass"):
                continue
            rank = (proofs.get(id(child), {}).get("status") == "exact_direct_children",
                    status == "recursive_pass", status == "leaf_grain", child["score"])
            incumbent = families.get(kind)
            if incumbent is None or rank > incumbent[0]:
                families[kind] = rank, -order, child
        by_family.append(families)

    for template in templates:
        states = {(0, 0): ((0, 0, 0, 0.), (), ())}
        for index, (families, allowed) in enumerate(zip(by_family, template, strict=True)):
            next_states = {}
            for (zigzags, triangles), (score, order, group) in states.items():
                for kind in allowed:
                    if kind not in families:
                        continue
                    if examined >= limit:
                        return None, examined, True
                    examined += 1
                    action = compound and index % 2 == 0
                    key = (zigzags + int(action and kind == "Z"), triangles + int(action and kind == "T"))
                    if max(key) > 1:
                        continue
                    rank, position, child = families[kind]
                    candidate = (tuple(a + b for a, b in zip(score, rank, strict=True)),
                                 (*order, position), (*group, child))
                    current = next_states.get(key)
                    if current is None or candidate[:2] > current[:2]:
                        next_states[key] = candidate
            states = next_states
        for candidate in states.values():
            if best is None or candidate[:2] > best[:2]:
                best = candidate
    return (best[2] if best else None), examined, False


_MOTIVE_FAMILIES = ("I", "L", "E")
_CORRECTIVE_FAMILIES = ("Z", "F", "T")


def _leg_segment(family, leg_index, degree_index, roles):
    """Path segment naming one leg of a parent structure at its degree.

    Combination components are named by role (W/X/Y...), motive legs by
    the degree's motive notation and corrective legs by its letters, all
    via elliott_degree.wave_label.  None when the leg cannot be named, so
    callers leave the path absent instead of inventing one.
    """
    if family in ("MZ", "CMB"):
        return roles[leg_index] if roles and leg_index < len(roles) else None
    if degree_index is None:
        return None
    if family in _MOTIVE_FAMILIES:
        return wave_label(degree_index, leg_index + 1)
    if family in _CORRECTIVE_FAMILIES:
        return wave_label(degree_index, leg_index + 1, corrective=True)
    return None


def reconcile_period(parent, period, daily_bars, searcher=None, *, mapped=None, finer_proof=None, final=True,
                     combination_budget=512, shared_budget=None):
    """Attempt exact direct-child coverage of one declared coarse candidate."""
    if mapped is None:
        mapped = source_endpoints(parent, period, daily_bars)
    result = {"period": period, "family": parent["family"], "endpoints": mapped,
              **compound_identity(parent["family"], len(mapped) - 1),
              "status": "unresolved", "legs": [], "bounded": False,
              "confirmed_at": parent["confirmed_at"], "combinations_examined": 0}
    if parent.get("status") == "review_only" or parent.get("subtype") == "unresolved":
        result.update(status="review_only", reason="parent_geometry_requires_review")
        return result
    if any(p["date"] is None for p in mapped):
        result["reason"] = next(p["status"] for p in mapped if p["date"] is None)
        return result
    if any(a["date"] >= b["date"] for a,b in pairwise(mapped)):
        result["reason"] = "source_endpoints_out_of_order"
        return result
    templates = child_templates(parent["family"], len(mapped)-1, final)
    if not templates:
        result["reason"] = "parent_grammar_unavailable"
        return result
    choices = []
    proofs = {}
    for i,(a,b) in enumerate(pairwise(mapped)):
        kinds = tuple(dict.fromkeys(k for template in templates for k in template[i]))
        child_final = parent["family"] not in ("MZ", "CMB") or i == len(mapped)-2
        search = (searcher(a,b,kinds,child_final) if searcher is not None else
                  parse_wave_grammar(daily_bars, endpoint_query=(a,b), families=kinds, final=child_final,
                                     pivot_limit=45, budget=4000))
        result["bounded"] |= search["search_bounded"]
        exhausted = search["search_receipt"]["exhausted"]
        eligible = [c for c in search["candidates"] if not exhausted
                    and c["status"] in ("recursive_pass", "leaf_grain", "scale_geometry")
                    and c.get("subtype") != "unresolved"]
        recursive_count = sum(c["status"] == "recursive_pass" for c in eligible)
        if finer_proof is not None:
            for candidate in eligible:
                proof = finer_proof(candidate, child_final)
                proofs[id(candidate)] = proof
                result["bounded"] |= proof["bounded"]
        choices.append(eligible)
        result["legs"].append({"start": a, "end": b, "families": list(kinds),
                               "candidate_count": len(search["candidates"]),
                               "recursive_count": recursive_count, "leaf_count": sum(c["status"]=="leaf_grain" for c in eligible),
                               "scaled_count":sum(c["status"]=="scale_geometry" for c in eligible),
                               "lattice_radius":search.get("pivot_radius",1),
                               "endpoint_status": search.get("endpoint_status") if search.get("endpoint_status") in ("shared_budget_exhausted", "endpoint_query_limit") else "endpoint_query_limit" if exhausted else search.get("endpoint_status"),
                               "search_bounded": search["search_bounded"],
                               "chosen": None,
                               "available_families": [c["family"] for c in eligible]})
    if all(choices):
        budget = min(combination_budget, shared_budget.remaining) if shared_budget is not None else combination_budget
        children, examined, exhausted = _best_children(parent, templates, choices, proofs, budget)
        if shared_budget is not None:
            child = SearchBudget(budget)
            child.record(examined)
            if exhausted:
                child.stop("limit")
            shared_budget.record_child("combinations", child, lane_bound=budget == shared_budget.remaining)
        result["combinations_examined"] = examined
        if exhausted:
            result.update(status="budget_exhausted", reason="child_combination_budget_exhausted", bounded=True)
            return result
        if children is not None:
            # The parent's own degree anchors its leg labels; a parent that
            # itself carries a proven path contributes it as the prefix, so
            # paths compose down the month -> week -> day chain.  A parent
            # with no known ancestors starts the path at its own legs.
            parent_degree = (parent.get("wave_degree") or {}).get("index")
            if parent_degree is None:
                parent_degree = degree_index_for(period)
            prefix = parent.get("wave_path") if isinstance(parent.get("wave_path"), str) else None
            roles = result.get("child_roles")
            for index, (leg, child) in enumerate(zip(result["legs"], children, strict=True)):
                leg["chosen"] = child
                segment = _leg_segment(parent["family"], index, parent_degree, roles)
                if segment is not None:
                    leg["wave_path"] = f"{prefix}-{segment}" if prefix else segment
                    leg["wave_path_basis"] = "reconciled"
                if finer_proof is not None:
                    leg["finer_proof"] = proofs[id(child)]
            result["confirmed_at"] = max([result["confirmed_at"], *[c["confirmed_at"] for c in children]])
            complete = all(c["status"] == "recursive_pass" for c in children)
            result["status"] = "exact_direct_children" if complete else "exact_endpoints_leaf_geometry"
            result["reason"] = ("shared_daily_endpoints_and_parent_grammar" if complete
                                else "adaptive_scale_children_require_finer_proof" if any(c["status"]=="scale_geometry" for c in children)
                                else "direct_children_match_parent_but_finer_subdivision_unproved")
            result["child_score"] = sum(c["score"] for c in children)/len(children)
            accounting = combination_degree_accounting(
                parent["family"], result["legs"], period, result.get("child_roles"))
            if accounting is not None:
                result["degree_accounting"] = accounting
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
    elif "pivot_limit" in statuses:
        result["reason"] = "pivot_limit"
    elif "shared_budget_exhausted" in statuses:
        result["status"] = "budget_exhausted"
        result["reason"] = "shared_budget_exhausted"
    elif "endpoint_query_limit" in statuses:
        result["status"] = "budget_exhausted"
        result["reason"] = "endpoint_query_limit"
    elif all(choices) and not result["bounded"]:
        result["reason"] = "incompatible_child_families"
    else:
        result["reason"] = "bounded_search" if result["bounded"] else "no_complete_direct_child_proof"
    return result


def reconcile_candidates(candidates,period,daily_bars,budget=24000, *, proof_graph=None):
    """Rank every displayed parent, using a shared lattice, cache and budget."""
    if budget<1:
        raise ValueError("跨周期搜索预算必须为正")
    if not candidates:
        return None
    shared = SearchBudget(budget)
    search = _shared_search(daily_bars, shared, proof_graph=proof_graph)
    evaluated=[]
    groups = _groups(daily_bars, period)
    for i,parent in enumerate(candidates):
        result=reconcile_period(parent,period,daily_bars,searcher=search,shared_budget=shared,
                                mapped=source_endpoints(parent,period,daily_bars,groups=groups))
        result["candidate_index"]=i
        result["parent_score"]=parent["score"]
        result["joint_score"]=.7*parent["score"]+.3*result.get("child_score",0.)
        evaluated.append(result)
    def rank(result):
        return ({"exact_direct_children": 0, "exact_endpoints_leaf_geometry": 1,
                 "partial_direct_children": 2}.get(result["status"], 3),
                -sum(leg["recursive_count"] > 0 for leg in result["legs"]),
                -sum(leg.get("leaf_count", 0) > 0 for leg in result["legs"]),
                -sum(leg.get("scaled_count",0)>0 for leg in result["legs"]),
                -result["joint_score"],result["candidate_index"])
    evaluated.sort(key=rank)
    best=dict(evaluated[0])
    best["alternatives"]=[{"candidate_index":r["candidate_index"],"family":r["family"],
                           "status":r["status"],"reason":r["reason"],"joint_score":r["joint_score"],
                           "bounded":r["bounded"],"covered_legs":sum(leg["recursive_count"]>0 for leg in r["legs"])}
                          for r in evaluated]
    best["search_evaluations"] = shared.spent
    best["search_budget"]=budget
    best["budget_exhausted"] = shared.exhausted
    best["search_receipt"] = shared.snapshot()
    best["bounded"]=any(r["bounded"] for r in evaluated)
    return best


def _shared_search(bars, budget, *, proof_graph=None):
    fine_query = endpoint_pivot_query(bars, list(pivot_events(bars, 1)))
    if proof_graph is not None:
        fine_query["proof_graph"] = proof_graph
    scales = {}
    cache = {}

    def search(a, b, kinds, final):
        key = (a["date"], a["price"], b["date"], b["price"], kinds, final)
        if key not in cache:
            if budget.remaining <= 0:
                budget.stop("limit")
                empty = SearchBudget(0)
                empty.stop("limit")
                return {"search_receipt": empty.snapshot(), "budget_exhausted": True,
                        "search_bounded": True, "candidates": [], "endpoint_status": "shared_budget_exhausted"}
            query_budget=min(4000,budget.remaining)
            child = SearchBudget(query_budget)
            lane_bound = query_budget == budget.remaining
            def query(radius, lattice=None):
                nonlocal query_budget
                parsed=parse_wave_grammar(
                    bars,endpoint_query=(a,b),families=kinds,final=final,
                    pivot_limit=45,budget=min(query_budget,budget.remaining),**fine_query,
                    **({"interior_events":lattice,"lattice_radius":radius} if radius>1 else {}),
                )
                spent=parsed["search_receipt"]["spent"]
                child.absorb(parsed["search_receipt"])
                query_budget-=spent
                return parsed
            parsed=query(1)
            # A fixed 45-pivot refusal cannot resolve multi-year legs. Search
            # a coarser lattice without changing endpoints or full-OHLC hard
            # rules. Keep these as conditional geometry, never fine proof.
            if parsed.get("endpoint_status")=="pivot_limit":
                for radius in (2,4,8,16,32):
                    if child.exhausted or query_budget<=0:
                        child.stop("limit")
                        break
                    if radius not in scales:
                        scales[radius]=list(pivot_events(bars,radius))
                    trial=query(radius,scales[radius])
                    if trial["candidates"]:
                        parsed=trial
                        break
                    if trial.get("endpoint_status") not in ("pivot_limit","insufficient_fine_pivots","exact"):
                        break
            budget.record_child("endpoint", child, lane_bound=lane_bound)
            parsed = {**parsed, "search_receipt": child.snapshot(),
                      "budget_exhausted": child.exhausted,
                      "search_bounded": bool(child.receipt().stopped_by)}
            if not child.exhausted:
                cache[key] = parsed
            else:
                parsed = {**parsed,
                          "endpoint_status": "shared_budget_exhausted" if lane_bound else "endpoint_query_limit"}
            return parsed
        return cache[key]

    return search


def reconcile_month_through_weeks(candidates, daily_bars, weekly_bars, budget=24000, *, day_graph=None, week_graph=None):
    """Test adjacent-period grammar, requiring each week extreme to share its daily source."""
    if budget < 1:
        raise ValueError("跨周期搜索预算必须为正")
    if not candidates:
        return None
    weekly = {bucket(date.fromisoformat(row["date"]), "week"): row for row in weekly_bars}
    daily_by_week = _groups(daily_bars, "week")
    daily_by_month = _groups(daily_bars, "month")
    week_budget = SearchBudget(budget // 2)
    day_budget = SearchBudget(budget - budget // 2)
    week_search = _shared_search(weekly_bars, week_budget, proof_graph=week_graph)
    day_search = _shared_search(daily_bars, day_budget, proof_graph=day_graph)

    def finer_proof(candidate, final):
        proof = reconcile_period(candidate, "week", daily_bars, searcher=day_search, final=final, shared_budget=day_budget,
                                 mapped=source_endpoints(candidate,"week",daily_bars,groups=daily_by_week))
        kept = {key: proof[key] for key in ("status", "reason", "confirmed_at", "bounded", "endpoints")}
        # Day-leg paths are relative to this weekly child here; the caller
        # prefixes them with the weekly leg's own month-level path once the
        # winning weekly child is known.
        kept["leg_wave_paths"] = [leg.get("wave_path") for leg in proof.get("legs", [])]
        return kept

    evaluated = []
    for index, parent in enumerate(candidates):
        mapped = source_endpoints(parent, "month", daily_bars, groups=daily_by_month)
        for point in mapped:
            source = point["date"]
            point["source_date"] = source
            if source is None:
                continue
            key = bucket(date.fromisoformat(source), "week")
            group = weekly.get(key)
            points = [row["date"] for row in daily_by_week[key] if _price_eq(row[point["extreme"]], point["price"])]
            if group is None:
                point.update(date=None, status="weekly_history_unavailable")
            elif not _price_eq(group[point["extreme"]], point["price"]):
                point.update(date=None, status="weekly_extreme_mismatch")
            elif len(points) != 1:
                point.update(date=None, status="ambiguous_weekly_extreme")
            else:
                point["date"] = group["date"]
        evidence = reconcile_period(parent, "month", weekly_bars, searcher=week_search,
                                    mapped=mapped, finer_proof=finer_proof, shared_budget=week_budget)
        for leg in evidence["legs"]:
            proof = leg.get("finer_proof")
            if proof and leg.get("wave_path") and proof.get("leg_wave_paths"):
                proof["leg_wave_paths"] = [
                    f"{leg['wave_path']}-{sub}" if sub else None for sub in proof["leg_wave_paths"]]
        proofs = [leg["finer_proof"] for leg in evidence["legs"] if leg.get("finer_proof")]
        verified = sum(proof["status"] == "exact_direct_children" for proof in proofs)
        complete = bool(proofs) and verified == len(evidence["legs"])
        status = ("exact_month_week_day" if complete else "weekly_children_daily_unproved" if proofs
                  else "budget_exhausted" if evidence["status"] == "budget_exhausted" else "unresolved")
        confirmed_at = max([evidence["confirmed_at"], *(proof["confirmed_at"] for proof in proofs)]) if complete else None
        evaluated.append({**evidence, "status": status, "weekly_status": evidence["status"],
                          "candidate_index": index, "family": parent["family"], "verified_legs": verified,
                          "parent_score": parent["score"], "confirmed_at": confirmed_at})
    best = max(evaluated, key=lambda row: (row["status"] == "exact_month_week_day", row["verified_legs"],
                                          row["status"] == "weekly_children_daily_unproved", row["parent_score"]))
    return {**best, "search_evaluations": week_budget.spent + day_budget.spent, "search_budget": budget,
            "bounded": any(row["bounded"] for row in evaluated), "tested_parents": len(evaluated),
            "budget_exhausted": week_budget.exhausted or day_budget.exhausted,
            "search_receipt": _combined_receipt(week_budget, day_budget)}


def _combined_receipt(*lanes):
    combined = SearchBudget(sum(lane.limit for lane in lanes))
    for lane in lanes:
        combined.absorb(lane.snapshot())
    return combined.snapshot()
