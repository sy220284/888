"""One primary divergence verdict from four coexisting calibres.

Primary verdict: the F1-partition MACD A/C area calibre
(chan_macd_evidence, force_method ``macd_area_lesson24``) — the strict
scan over F1-partitioned movements, read from the lowest F1 level with
scan results. The other three calibres are demoted to corroboration and
never override the primary verdict:

- ``macd_area`` (chan.bc): trend / consolidation MACD-area candidates;
- ``ma_area`` (chan.strength): MA-area and MA-average divergence
  candidates;
- ``unit_travel_proxy`` (chan.strict.travel_force): sum(high - low) over
  the same scan A/B segment ids, recomputed here from the level's
  movement ranges — no new scan, no new data.

Direction convention follows the calibre sources: ``"up"`` is a top
divergence candidate, ``"down"`` a bottom divergence candidate.

Display only. Nothing here feeds the admission gate: confirmed_movement
is still granted only to Chan conditional_f1 x F1 points.
"""

DIVERGENCE = "divergence"
NO_DIVERGENCE = "no_divergence"
INSUFFICIENT = "insufficient_evidence"

_KIND_DIRECTION = {"sell1": "up", "buy1": "down"}


def _scan_level(levels):
    """Lowest F1 level carrying strict-scan results, with its movements."""
    for level in levels or []:
        scan = level.get("next_level_scan") or {}
        results = scan.get("results") or []
        if results:
            return level.get("level"), results, level.get("movements") or []
    return None, [], []


def _travel_verdict(results, movements):
    """Travel-proxy verdict on the same A/B segments the scan compared."""
    by_id = {row.get("move_id"): row for row in movements or []}
    directions = set()
    evaluated = 0
    divergent = 0
    for row in results:
        reference = row.get("reference_ids") or []
        leave = row.get("leave_ids") or []
        try:
            ref_units = [by_id[uid] for uid in reference]
            leave_units = [by_id[uid] for uid in leave]
        except KeyError:
            continue
        if not ref_units or not leave_units:
            continue
        evaluated += 1
        ref_travel = sum(float(u["high"]) - float(u["low"]) for u in ref_units)
        leave_travel = sum(float(u["high"]) - float(u["low"]) for u in leave_units)
        if leave_travel < ref_travel:
            divergent += 1
            direction = _KIND_DIRECTION.get(row.get("kind"))
            if direction:
                directions.add(direction)
    if not evaluated:
        return INSUFFICIENT, [], 0
    return (DIVERGENCE if divergent else NO_DIVERGENCE), sorted(directions), evaluated


def _agrees(primary_verdict, primary_directions, verdict, directions):
    if primary_verdict == INSUFFICIENT or verdict == INSUFFICIENT:
        return None
    if verdict != primary_verdict:
        return False
    if primary_verdict == NO_DIVERGENCE:
        return True
    return bool(set(primary_directions) & set(directions))


from app.indicators.theory_rulebook import CHAN


def divergence_summary(chan):
    """Reconcile the four divergence calibres in a Chan payload dict."""
    chan = chan or {}
    levels = (chan.get("f1") or {}).get("levels") or []
    level, results, movements = _scan_level(levels)
    bc_results = [row for row in results if row.get("status") == "bc"]
    primary_directions = sorted({_KIND_DIRECTION[row["kind"]] for row in bc_results
                                 if row.get("kind") in _KIND_DIRECTION})
    if not results:
        primary_verdict = INSUFFICIENT
    elif bc_results:
        primary_verdict = DIVERGENCE
    elif any(row.get("status") == "rejected" for row in results):
        primary_verdict = NO_DIVERGENCE
    else:
        primary_verdict = INSUFFICIENT
    primary = {"rule_id": CHAN.DIVERGENCE, "reason": f"{CHAN.DIVERGENCE}:{primary_verdict}", "calibre": "f1_partition_macd_area", "verdict": primary_verdict,
               "level": level, "evaluated": len(results), "divergent": len(bc_results),
               "directions": primary_directions}

    macd_items = list(chan.get("trend_bc") or []) + list(chan.get("pan_bc") or [])
    macd_directions = sorted({item.get("direction") for item in macd_items
                              if item.get("direction") in ("up", "down")})
    ma_aux = chan.get("auxiliary") or {}
    ma_items = list(ma_aux.get("ma_divergence_candidates") or []) + \
        list(ma_aux.get("ma_average_divergence_candidates") or [])
    ma_directions = sorted({item.get("direction") for item in ma_items
                            if item.get("direction") in ("up", "down")})
    travel_verdict, travel_directions, travel_evaluated = _travel_verdict(results, movements)

    corroboration = [
        {"calibre": "macd_area",
         "verdict": DIVERGENCE if macd_items else NO_DIVERGENCE,
         "directions": macd_directions, "count": len(macd_items),
         "agrees": _agrees(primary_verdict, primary_directions,
                           DIVERGENCE if macd_items else NO_DIVERGENCE, macd_directions)},
        {"calibre": "ma_area",
         "verdict": DIVERGENCE if ma_items else NO_DIVERGENCE,
         "directions": ma_directions, "count": len(ma_items),
         "agrees": _agrees(primary_verdict, primary_directions,
                           DIVERGENCE if ma_items else NO_DIVERGENCE, ma_directions)},
        {"calibre": "unit_travel_proxy", "verdict": travel_verdict,
         "directions": travel_directions, "count": travel_evaluated,
         "agrees": _agrees(primary_verdict, primary_directions,
                           travel_verdict, travel_directions)},
    ]
    return {"verdict": primary_verdict, "primary": primary,
            "corroboration": corroboration,
            "corroboration_count": sum(1 for row in corroboration if row["agrees"]),
            "corroboration_total": len(corroboration)}
