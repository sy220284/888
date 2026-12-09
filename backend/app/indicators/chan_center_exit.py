"""Replay confirmed center exit attempts without changing the F2 partition."""
from collections import defaultdict

from chan.completion import _visible_units
from chan.second import _time

from app.indicators.theory_rulebook import CHAN

PROFILE = "chan-center-exit-lesson20-v1"


def observe_center_exits(units, as_of, next_level, lineage):
    """Project Chapter 20 exit/pullback facts onto the upstream center lineage.

    A center's snapshot is frozen before the outgoing unit, even if the
    engineering lineage extends the same center in that observation batch.
    This records what the pullback did; it never closes an F2 movement or
    substitutes a pen for a lower-level completed movement.
    """
    visible, time_kind = _visible_units(units, as_of, next_level)
    positions = {unit.move_id: i for i, unit in enumerate(visible)}
    snapshots = defaultdict(list)
    for center in lineage.centers:
        if center.level == next_level:
            snapshots[positions[center.unit_ids[-1]]].append(center)

    active = None
    pending = None
    events = []
    for i, unit in enumerate(visible):
        start, end = unit.start_price, unit.end_price
        direction = "up" if end > start else "down" if end < start else None
        if pending is not None:
            row, frozen = pending
            up = row["direction"] == "up"
            holds = unit.low >= frozen.zg if up else unit.high <= frozen.zd
            if direction != row["direction"]:
                if direction is None:
                    status = "indeterminate_flat_pullback" if holds else "reentered_center"
                else:
                    status = "confirmed_break" if holds else "reentered_center"
                row.update(reason=f"{CHAN.EXIT}:{status}", status=status, pull_id=unit.move_id, pull_at=str(unit.end_dt),
                           pull_confirmed_at=str(unit.confirmed_dt), pull_extreme=unit.low if up else unit.high,
                           resolved_at=str(unit.confirmed_dt))
                if status == "confirmed_break":
                    if row["center_known_at_departure_start"]:
                        row["third_point_kind"] = "buy3" if up else "sell3"
                    # Once broken, this identity cannot emit another third point.
                    active = None
                pending = None
            elif not holds:
                row.update(status="reentered_before_reverse", resolved_at=str(unit.confirmed_dt),
                           resolution_unit_id=unit.move_id, pull_extreme=unit.low if up else unit.high)
                pending = None
            else:
                row["continuation_ids"].append(unit.move_id)
        elif active is not None and active.zd < active.zg and direction is not None:
            touches = unit.low <= active.zg and unit.high >= active.zd
            outside = end > active.zg if direction == "up" else end < active.zd
            if touches and outside:
                row = {
                    "rule_id": CHAN.EXIT, "reason": f"{CHAN.EXIT}:awaiting_first_pullback",
                    "center_id": active.center_id, "center_version": active.version, "level": active.level,
                    "zd": active.zd, "zg": active.zg, "dd": active.dd, "gg": active.gg,
                    "center_confirmed_at": str(active.confirmed_dt),
                    "center_known_at_departure_start": _time(active.confirmed_dt,time_kind) <= _time(unit.start_dt,time_kind),
                    "direction": direction, "status": "awaiting_first_pullback", "leave_id": unit.move_id,
                    "leave_at": str(unit.end_dt), "leave_price": end, "leave_confirmed_at": str(unit.confirmed_dt),
                    "continuation_ids": [], "third_point_kind": None,
                    "pull_id": None, "pull_at": None, "pull_confirmed_at": None,
                    "pull_extreme": None, "resolved_at": None,
                }
                events.append(row)
                pending = (row, active)

        for snapshot in snapshots[i]:
            if snapshot.version == 0:
                if pending is not None:
                    pending[0].update(status="superseded_by_new_center", resolved_at=str(snapshot.confirmed_dt))
                    pending = None
                active = snapshot
            elif active is not None and active.center_id == snapshot.center_id:
                active = snapshot  # May extend the live center, but not the frozen pending episode.

    return {"profile": PROFILE, "events": events}


def center_transitions(lineage):
    """Join frozen event and price evidence without inferring a completed move."""
    snapshots = {(row.center_id, row.version): row for row in lineage.centers}
    rows = []
    for event in lineage.events:
        if event.kind not in ("extended", "expanded_up", "reorganized"):
            continue
        center = snapshots[event.center_id, event.version]
        rule, scope = {
            "extended": (CHAN.EXTENSION, "same_level_extension"),
            "expanded_up": (CHAN.EXPANSION, "level_price_condition_only"),
            "reorganized": (CHAN.NINE, "alternative_three_by_three_partition"),
        }[event.kind]
        rows.append({**event.to_dict(), "rule_id": rule, "reason": f"{rule}:{scope}", "scope": scope,
                     "zd": center.zd, "zg": center.zg, "dd": center.dd, "gg": center.gg,
                     "start_dt": str(center.start_dt), "end_dt": str(center.end_dt),
                     "unit_ids": list(center.unit_ids)})
    return rows
