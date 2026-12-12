"""Port of NexusHero/ElliotWaveAnalyzer 21173af WaveContextDeriver,
WaveContextConstraint and TopDownWaveAnalyzer, MIT (licenses/nexushero-mit.txt).
Adapted to 888's developing-wave targets; no inferred exact cross-period endpoints.
"""
from datetime import date, timedelta

from app.indicators.elliott_degree import degree_index_for, describe_degree, wave_label
from app.indicators.elliott_governance import choose_active_group

MOTIVE = {"五浪推动", "失败五浪", "失败五浪候选", "倾斜三角", "推动浪进行中"}


def _context_segment(context: dict, period: str) -> str | None:
    """Path segment for the parent leg a context places children inside.

    The leg is named at the parent period's degree: numeric legs keep the
    degree's motive notation (waves 2 and 4 included), leg C is the third
    corrective position.  None when the leg cannot be named.
    """
    index = degree_index_for(period)
    leg = context.get("parent_leg")
    if index is None or leg is None:
        return None
    if leg == "C":
        return wave_label(index, 3, corrective=True)
    if leg.isdigit():
        return wave_label(index, int(leg))
    return None


def derive_context(candidate: dict, period: str) -> dict | None:
    points = candidate["points"]
    targets = [item["price"] for item in candidate["targets"] if item["price"] > 0]
    leg = candidate.get("active_leg")
    if candidate.get("forecast_status") == "structure_watch":
        return None
    if not targets or not points or leg not in ("2", "3", "4", "5", "C"):
        return None
    last = points[-1]
    # The upstream derives direction from a destination zone and class from
    # the unfolding wave. The C leg itself is motive (5 or ending diagonal).
    destination = targets[0]
    if destination == last["price"]:
        return None
    bounds = [last["price"], *targets]
    if candidate.get("invalidation") is not None:
        bounds.append(candidate["invalidation"])
    # The parent leg is only knowable at its confirmation date, not at the
    # pivot bar itself; a finer candidate confirmed earlier cannot be its child.
    begin = date.fromisoformat(last.get("confirmed_at") or last["date"])
    confirmed_at = begin.isoformat()
    if period == "month":
        begin = begin.replace(day=1)
    elif period == "week":
        begin -= timedelta(days=begin.weekday())
    return {
        "parent_leg": leg, "direction": "up" if destination > last["price"] else "down",
        "expected_class": "corrective" if leg in ("2", "4") else "motive",
        "window_low": min(bounds), "window_high": max(bounds),
        "earliest_start": begin.isoformat(), "confirmed_at": confirmed_at,
    }


def constrain_candidates(context: dict, candidates: list[dict]) -> tuple[list[dict], str, str]:
    """Direction is hard; class and range are soft penalties from upstream."""
    survivors = []
    width = context["window_high"] - context["window_low"]
    tolerance = width * .15
    for index, candidate in enumerate(candidates):
        if candidate.get("status") == "仅供复核" or candidate.get("recognition_scope") == "coarse_geometry_only":
            continue
        points = candidate["points"]
        if len(points) < 2 or points[-1]["date"] < context["earliest_start"]:
            continue
        confirmed = points[-1].get("confirmed_at") or points[-1]["date"]
        if confirmed < context.get("confirmed_at", context["earliest_start"]):
            continue
        start, end = points[0]["price"], points[-1]["price"]
        direction = candidate.get("forecast_direction") or ("up" if end > start else "down" if end < start else None)
        if direction != context["direction"]:
            continue
        kind = ("corrective" if candidate.get("active_leg") in ("2","4") else "motive") if candidate.get("forecast_direction") else ("motive" if candidate["pattern"] in MOTIVE else "corrective")
        class_matches = kind == context["expected_class"]
        prices = [point["price"] for point in points]
        inside = min(prices) >= context["window_low"] - tolerance and max(prices) <= context["window_high"] + tolerance
        starts_inside = points[0]["date"] >= context["earliest_start"]
        score = candidate["score"] + candidate.get("guidelines", {}).get("score", 0) * .5
        score *= 1 if class_matches else .6
        score *= 1 if inside else .75
        # Coarse OHLC labels are period ends, so earliest_start is the
        # enclosing period start. A span crossing it is not an exact match.
        score *= 1 if starts_inside else .75
        survivors.append({"index": index, "score": score, "class_matches": class_matches,
                          "inside": inside, "starts_inside": starts_inside})
    survivors.sort(key=lambda row: (-row["score"], row["index"]))
    if not survivors:
        return [], "contradiction", "当前细级候选无可匹配的父浪方向与观察区间"
    best = survivors[0]
    if best["class_matches"] and best["inside"] and best["starts_inside"]:
        return survivors, "consistent", "方向、浪型类别、价格窗口与时间范围一致"
    reasons = []
    if not best["class_matches"]:
        reasons.append("浪型类别不一致")
    if not best["inside"]:
        reasons.append("超出父浪价格窗口")
    if not best["starts_inside"]:
        reasons.append("起点跨越父浪所在周期")
    return survivors, "tension", "、".join(reasons)


def top_down_analysis(period_counts: dict[str, list[dict]]) -> dict:
    """Coarse-to-fine hypothesis chain; contradictions start a local context."""
    parent = None
    parent_period = None
    path_prefix = None
    counts, links = [], []
    for period in ("month", "week", "day"):
        candidates = period_counts[period]
        eligible = [i for i, c in enumerate(candidates) if c.get("status") != "仅供复核" and c.get("recognition_scope") != "coarse_geometry_only"]
        fallback = eligible[0] if eligible else None
        ranked = []
        if parent is not None:
            ranked, verdict, reason = constrain_candidates(parent, candidates)
            links.append({"parent": parent_period, "child": period, "verdict": verdict, "reason": reason,
                          "context": parent, "survivors": len(ranked)})
            index = ranked[0]["index"] if ranked else fallback
        else:
            # Preserve a watch-only leader without promoting an alternate.
            # It supplies no directional constraint to the finer period.
            index = next((i for i in eligible
                          if candidates[i].get("forecast_status") == "structure_watch"
                          or derive_context(candidates[i], period) is not None), fallback)
        selection_status = None
        if index is not None and candidates[index].get("forecast_direction"):
            ordered = [row["index"] for row in ranked] if ranked else eligible
            # A local context may restart after a contradiction, but no
            # candidate rejected by an existing parent may win its group.
            ordered = [i for i in ordered if candidates[i].get("forecast_direction")]
            if index in ordered:
                ordered = [index, *(i for i in ordered if i != index)]
            index, selection_status = choose_active_group(candidates, ordered)
        candidate = candidates[index] if index is not None else None
        imposed = derive_context(candidate, period) if candidate is not None else None
        count = {"period": period, "candidate_index": index,
                 "wave_degree": describe_degree(period),
                 "pattern": candidate["pattern"] if candidate else None,
                 "direction": candidate.get("forecast_direction",candidate["direction"]) if candidate else None,
                 "status": candidate["status"] if candidate else "证据不足",
                 "points": candidate["points"] if candidate else [],
                 "imposed_context": imposed}
        if selection_status is not None:
            count["selection_status"] = selection_status
        # A count placed inside a parent leg by the constraint pass carries
        # the chain of legs containing it (basis "parent_context": the
        # parent leg is confirmed context, not proven child coverage).
        # A root count, or one a contradiction restarted as a local
        # context, has no known parent and gets no path; it also resets
        # the prefix so its own children start a fresh chain.
        wave_path = None
        if candidate is not None and parent is not None and ranked:
            segment = _context_segment(parent, parent_period)
            if segment is not None:
                wave_path = f"{path_prefix}-{segment}" if path_prefix else segment
        if wave_path is not None:
            count["wave_path"] = wave_path
            count["wave_path_basis"] = "parent_context"
        counts.append(count)
        path_prefix = wave_path
        parent, parent_period = imposed, period
    return {"counts": counts, "links": links, "scope": "coarse_to_fine_hypothesis_consistency"}
