"""Higher-level center construction and quasi third-point candidates.

Expansion wiring uses the vendored chan-lun-core operators
(``zs_relation`` / ``track_zs``): only indexed expansion events on
continuous completed segments can construct a higher-level center.

Quasi （类） third points are CANDIDATE-only: a completed segment has left
a frozen center, but the first pullback segment has not completed, so no
third buy/sell point may be claimed yet. They are emitted under a separate
key and never merged into the strict point lists.
"""
from chan.zs import track_zs, zs_relation


def _zs_dict(center):
    return {"zd": center.zd, "zg": center.zg, "gg": center.gg, "dd": center.dd,
            "start_dt": str(center.start_dt), "end_dt": str(center.end_dt)}


def _center_key(start_dt, zd, zg):
    # The first segment and core bounds stay fixed during center extensions.
    return start_dt, zd, zg


def _continuous_runs(units):
    start = 0
    for index, (left, right) in enumerate(zip(units, units[1:]), start=1):
        if left.end_dt != right.start_dt:
            yield units[start:index]
            start = index
    if start < len(units):
        yield units[start:]


def _indexed_relations(units):
    relations = {}
    for run in _continuous_runs(units):
        _, events = track_zs(run)
        prev = None
        for event in events:
            if event.kind not in ("form", "new"):
                continue
            detail = event.detail
            key = _center_key(run[detail["first_index"]].start_dt, detail["zd"], detail["zg"])
            if event.kind == "new":
                relations[(prev, key)] = detail
            prev = key
    return relations


def center_expansions(centers, units):
    """Report display-center relations; only construct from confirmed indexed evidence."""
    if len(centers) < 2:
        return []
    indexed = _indexed_relations(units)
    rows = []
    for i, (prev, curr) in enumerate(zip(centers, centers[1:]), start=1):
        proof = indexed.get((_center_key(prev.start_dt, prev.zd, prev.zg),
                             _center_key(curr.start_dt, curr.zd, curr.zg)))
        relation = proof["relation"] if proof else zs_relation(prev, curr)
        row = {"prev_index": i - 1, "index": i, "relation": relation,
               "rule_id": "CL-CENTER-20-EXPANSION",
               "status": "not_expanded", "expanded": None}
        if relation == "expand":
            if proof is None:
                row["status"] = "expand_relation_missing_segment_evidence"
            elif proof["expand_zs"] is None:
                row["status"] = "expand_relation_degenerate_overlap"
            else:
                expanded = {k: proof["expand_zs"][k]
                            for k in ("zd", "zg", "gg", "dd", "start_dt", "end_dt")}
                row.update(status="expanded_constructed", expanded=expanded)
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
