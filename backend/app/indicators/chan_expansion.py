"""Higher-level center construction and quasi third-point candidates.

Expansion wiring uses the installed chan-lun-core operators
(``zs_relation`` / ``build_expanded_zs``): consecutive same-level centers
whose relation is ``expand`` are combined with the connecting segment's
range into an explicit higher-level center. Relations that are not
``expand`` are reported, never forced.

Quasi （类） third points are CANDIDATE-only: a completed segment has left
a frozen center, but the first pullback segment has not completed, so no
third buy/sell point may be claimed yet. They are emitted under a separate
key and never merged into the strict point lists.
"""
from chan.zs import build_expanded_zs, zs_relation


def _zs_dict(center):
    return {"zd": center.zd, "zg": center.zg, "gg": center.gg, "dd": center.dd,
            "start_dt": str(center.start_dt), "end_dt": str(center.end_dt)}


def center_expansions(centers, units):
    """Classify consecutive center relations; construct expansions."""
    rows = []
    for i, (prev, curr) in enumerate(zip(centers, centers[1:]), start=1):
        relation = zs_relation(prev, curr)
        row = {"prev_index": i - 1, "index": i, "relation": relation,
               "rule_id": "CL-CENTER-20-EXPANSION",
               "status": "not_expanded", "expanded": None}
        if relation == "expand":
            connecting = [u for u in units
                          if prev.end_dt <= u.start_dt and u.end_dt <= curr.start_dt]
            if not connecting:
                connecting = [u for u in units if u.start_dt >= prev.end_dt][:1]
            if connecting:
                expanded = build_expanded_zs(
                    prev, curr,
                    min(u.low for u in connecting), max(u.high for u in connecting))
                if expanded is not None:
                    row.update(status="expanded_constructed", expanded=_zs_dict(expanded))
                else:
                    row["status"] = "expand_relation_degenerate_overlap"
        rows.append(row)
    return rows


def quasi_third_points(centers, units):
    """Candidate-only quasi third points: exit completed, pullback pending."""
    rows = []
    if not units:
        return rows
    last = units[-1]
    for i, center in enumerate(centers):
        if last.start_dt < center.end_dt:
            continue
        if last.end_value > center.zg and last.start_value <= center.zg:
            kind = "quasi_buy3"
        elif last.end_value < center.zd and last.start_value >= center.zd:
            kind = "quasi_sell3"
        else:
            continue
        rows.append({"kind": kind, "status": "candidate",
                     "scope": "candidate_only_not_a_confirmed_point",
                     "center_index": i, "center": _zs_dict(center),
                     "leave_start_dt": str(last.start_dt), "leave_end_dt": str(last.end_dt),
                     "leave_end_price": last.end_value,
                     "missing": "first_pullback_segment_not_completed"})
    return rows
