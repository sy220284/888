"""Lesson 84: construct the lowest *complete movement* from confirmed segments.

Uses chan-lun-core 1.2.6's traced recursive partition, never promotes an
individual stroke/segment. Confirmation is the first observed complete prefix.
The window's initial segment premise is conditional on supplied history.
"""
import json
from collections.abc import Iterable
from hashlib import sha256

from app.indicators.chan_center_exit import center_transitions, observe_center_exits
from app.indicators.chan_compiled import compiled_prefixes
from app.indicators.chan_genealogy import point_genealogy, reconcile_upper_centers
from app.indicators.chan_macd_evidence import (
    MacdEvidence,
    consolidation_macd,
    macd_scan_payload,
    nested_macd,
    scan_macd,
)
from app.indicators.chan_strokes import advance_stroke
from chan import (
    BAR_KEYS,
    ConfirmedMoveType,
    analyze_point_chain,
    confirm_level_up,
    find_fxs,
    find_xds,
    remove_includes,
    sma_series,
    strict_completion_cascade,
    strict_nested_chain,
    track_center_lineage,
    travel_force,
    validate_bars,
)
from chan.completion import prepared_causal_partition
from chan.recurse import CausalPartitionCursor, _unit_dir
from chan.xd import XD


def _segment_id(segment):
    return json.dumps(["XD", str(segment.start_dt), str(segment.end_dt),
                       segment.start_value, segment.end_value], ensure_ascii=False, separators=(",", ":"))


def _snapshot(segment):
    return (_segment_id(segment), segment.direction, segment.low, segment.high,
            segment.mode, str(segment.evidence_dt))


def _peripheral_separated(segments, spans, kind):
    """Lesson 20: core separation alone cannot establish a same-level trend."""
    ranges = []
    for start, _, end in spans:
        group = segments[start:end + 1]
        direction = _unit_dir(group[0])
        same = [unit for unit in group if direction is None or _unit_dir(unit) == direction]
        ranges.append((min(unit.low for unit in same), max(unit.high for unit in same)))
    if kind == "up":
        return all(left[1] < right[0] for left, right in zip(ranges, ranges[1:]))
    if kind == "down":
        return all(right[1] < left[0] for left, right in zip(ranges, ranges[1:]))
    return True


def freeze_f1(batches: Iterable, level="L1", *, state=None):
    """Consume cumulative confirmed-segment snapshots, optionally resuming a verified prefix."""
    previous = tuple(_snapshot(s) for s in state["segments"]) if state else ()
    frozen = list(state["moves"]) if state else []
    segment_times = dict(state["times"]) if state else {}
    last_observed = state["observed"] if state else None
    last_segments = list(state["segments"]) if state else []
    boundary = sum(len(move.unit_ids) for move in frozen)
    cursor = CausalPartitionCursor(boundary, state.get("partition") if state else None)
    restarts = state.get("partition_restarts", 0) if state else 0
    if state is not None:
        state.clear()
    for observed, segments in batches:
        if last_observed is not None and observed <= last_observed:
            raise ValueError("F1 观察时间必须严格递增")
        last_observed = observed
        segments = list(segments)
        signatures = tuple(_snapshot(s) for s in segments)
        if signatures[:len(previous)] != previous:
            return [], [], "confirmed_segment_revision"
        if any(not s.complete or s.evidence_dt is None
               or not s.start_dt < s.end_dt <= s.evidence_dt <= observed for s in segments):
            raise ValueError("F1 输入必须是已完成且当前可见的线段")
        if any(a.end_dt != b.start_dt or a.end_value != b.start_value
               for a, b in zip(segments, segments[1:])):
            return [], [], "segment_discontinuity"
        for s in segments:
            segment_times.setdefault(_segment_id(s), observed)
        last_segments = segments
        if signatures == previous:
            continue
        previous = signatures
        # The checked, append-only segment prefix cannot revise a previously
        # completed partition: all of its closing evidence was already visible.
        # Preserve its original confirmation timestamp and replay the open suffix.
        completed = cursor.advance(segments)
        current = []
        evidence_ids = tuple(_segment_id(s) for s in segments)
        for move, spans, _ in completed:
            if not _peripheral_separated(segments, spans, move.kind):
                # A higher-level expansion needs its own construction. Do not
                # call the affected interval a strict same-level trend.
                # Restart an independent ancestry after the rejected interval.
                restarts += 1
                frozen.clear()
                current.clear()
                continue
            group = segments[move.seg_start:move.seg_end + 1]
            identity = json.dumps([level, _segment_id(group[0])], ensure_ascii=False)
            current.append(ConfirmedMoveType(
                identity, level, move.kind, move.direction, move.start_dt, move.end_dt,
                group[0].start_value, group[-1].end_value, move.low, move.high, observed,
                evidence_ids[move.seg_start:move.seg_end + 1], evidence_ids,
                tuple(move.centers),
            ))
        frozen.extend(current)
    if state is not None:
        state.update(moves=frozen, times=segment_times, observed=last_observed, segments=last_segments,
                     partition=cursor.checkpoint(), partition_restarts=restarts)
    evidence = [{**s.to_dict(), "id": _segment_id(s), "confirmed_dt": str(segment_times[_segment_id(s)])}
                for s in last_segments]
    return frozen, evidence, "conditional_on_window_origin" if frozen else "insufficient_complete_structure"


def automatic_chains(scan, units, lower_levels, as_of, macd=None):
    """Reuse the exact F2 ancestry. Nested comparison uses a clipped interval;
    completion cascade uses the full visible finer prefix, including confirmation.
    """
    if not lower_levels:
        return []
    force = {"force_fn": lambda a,b: (travel_force(a),travel_force(b)),
             "force_method": "unit_travel"}
    rows = []
    parent = {u.move_id: u for u in units}
    for item in scan.results:
        if not item.leave_ids or item.status == "rejected":
            continue
        leave = [parent[key] for key in item.leave_ids]
        start,end = leave[0].start_dt,leave[-1].end_dt
        clipped = []
        nested = None
        for name,finer in lower_levels:
            window = [u for u in finer if u.start_dt>=start and u.end_dt<=end]
            clipped.append((name,window))
            if macd:
                nested = nested_macd(item, units, clipped, as_of, macd)
                last = nested["levels"][-1] if nested and nested["levels"] else None
                if not last or last["status"] != "bc" or not last["leave_ids"]:
                    break
                ids = last["leave_ids"]
            else:
                legacy = strict_nested_chain(item,units,clipped,as_of,**force)
                nested = legacy.to_dict()
                last = legacy.levels[-1] if legacy.levels else None
                if last is None or last.status not in ("bc","force_missing","force_unavailable") or not last.leave_ids:
                    break
                ids = last.leave_ids
            index = {u.move_id:u for u in window}
            start,end = index[ids[0]].start_dt,index[ids[-1]].end_dt
        cascade = strict_completion_cascade(item,units,lower_levels,as_of)
        rows.append({"divergence_id":item.divergence_id,
                     "nested":nested,
                     "completion":cascade.to_dict(),
                     "scope":"conditional_f1_ancestry_macd" if macd else "conditional_f1_ancestry_unit_travel"})
    return rows


def analyze_movement_levels(base, inputs, max_levels=8, *, checkpoint=None):
    """Apply upstream f2, lineage and conditional point chain on the same prefix.

    Bar close labels are model observation times, not vendor arrival metadata.
    MACD candidates inherit the declared F1 origin and source-coordinate limits.
    """
    if not base or not inputs:
        if checkpoint is not None:
            checkpoint.clear()
        return []
    updated = {}
    as_of = inputs[-1]["dt"]
    observed = None
    macd = None
    levels = []
    units = base
    formations = {}
    lower_levels = []
    for i in range(1, max_levels + 1):
        if not units:
            break
        level = f"L{i}"
        row = {"level": level, "movements": [u.to_dict() for u in units],
               "next_level_scan": None, "next_level_lineage": None, "next_level_exit_evidence": None,
               "next_level_points": None, "next_level_center_transitions": [],
               "automatic_chains": [], "consolidation_macd": []}
        for movement in row["movements"]:
            if movement["move_id"] in formations:
                movement["center_formation_unit_ids"] = [list(ids) for ids in formations[movement["move_id"]]]
        levels.append(row)
        if len(units) < 3 or i == max_levels:
            break
        if observed is None:
            observed = [{**bar, "closed_dt": bar["dt"], "available_dt": bar["dt"]} for bar in inputs]
            macd = MacdEvidence({None: observed}, as_of)
        next_level = f"L{i+1}"
        state = None
        if checkpoint is not None:
            state = checkpoint.get(level, {"partition":{},"lineage":{}})
            updated[level] = state
        with prepared_causal_partition(units, as_of, next_level, state["partition"] if state is not None else None):
            scan = scan_macd(units, as_of, next_level, macd)
            row["next_level_scan"] = macd_scan_payload(scan, units, macd)
            row["automatic_chains"] = automatic_chains(scan, units, list(reversed(lower_levels)), as_of, macd)
            lineage = track_center_lineage(units, as_of, next_level, f"L{i+2}",
                                           checkpoint=state["lineage"] if state is not None else None)
            row["next_level_lineage"] = lineage.to_dict()
            row["next_level_center_transitions"] = center_transitions(lineage)
            row["next_level_exit_evidence"] = observe_center_exits(units, as_of, next_level, lineage)
            row["next_level_exit_evidence"]["scope"] = "conditional_on_f1_window_origin"
            # Upstream MACD requires endpoints that exist on the original bar axis.
            # F1 endpoints retain their original K-line label; do not approximate.
            row["next_level_points"] = analyze_point_chain(
                units, observed, as_of, next_level,
            ).to_dict()
            lower_levels.append((level, units))
            formations = {}
            completed = confirm_level_up(units, as_of, next_level, center_formations=formations)
            row["consolidation_macd"] = consolidation_macd(units, completed, macd)
            row["point_genealogy"] = point_genealogy(row["next_level_points"])
        units = completed
    reconcile_upper_centers(levels)
    if checkpoint is not None:
        checkpoint.clear()
        checkpoint.update(updated)
    return levels


def _reference_structure_prefixes(raw, standard, *, changed_only=False):
    """Independent Python reference for tests of compiled prefix transitions.

    Keep this oracle independent of the production compiled implementation.
    """
    groups, fractals, aligned_ma = [], [], []
    strokes = []
    checkpoints = [(None, 0, None)]
    averages = sma_series([bar["close"] for bar in raw], 5) if standard == "106" else None
    for index, bar in enumerate(raw):
        # Only the last group may merge. Its preceding group supplies direction.
        suffix = groups[-2:]
        tail = remove_includes([*(group.to_dict() for group in suffix), bar])
        sources = [*(group.elements for group in suffix), [index]]
        for group in tail:
            group.elements = [source for pos in group.elements for source in sources[pos]]
        changed_from = len(groups) - len(suffix)
        groups[changed_from:] = tail
        # The penultimate group is the only previously visible fractal
        # centre whose right-hand K-line may have changed.
        unstable_from = max(1, len(groups) - (3 if len(tail) > len(suffix) else 2))
        while fractals and fractals[-1].bar_index >= unstable_from:
            fractals.pop()
        # The stable fractal prefix retains its exact stroke state. Roll back
        # the tentative tail before advancing only the changed fractals.
        stable = len(fractals)
        old_visible = max(0, len(strokes)-1)
        last, count, final = checkpoints[stable]
        del checkpoints[stable + 1:]
        del strokes[count:]
        if count:
            strokes[-1] = final
        if averages is not None:
            aligned_ma[changed_from:] = [averages[group.elements[-1]] for group in tail]
        offset = unstable_from - 1
        for fx in find_fxs(groups[offset:]):
            fx.bar_index += offset
            fractals.append(fx)
            last = advance_stroke(raw, standard, groups, aligned_ma, strokes, last, fx)
            checkpoints.append((last, len(strokes), strokes[-1] if strokes else None))
        if not changed_only:
            yield list(strokes)
        elif (index == len(raw)-1 or max(0, len(strokes)-1) != old_visible
              or max(0,count-1) < old_visible):
            # Checkpoint rollback can only replace the last retained stroke
            # or later strokes. Skip an unchanged confirmed prefix entirely.
            yield index, list(strokes)


def _structure_prefixes(raw, standard, *, changed_only=False, first=0, checkpoint=None, save_at=None):
    yield from compiled_prefixes(raw, standard, changed_only=changed_only, first=first,
                                 checkpoint=checkpoint, save_at=save_at)


def _prefix_digest(inputs):
    return sha256(json.dumps(inputs, default=str, sort_keys=True).encode()).hexdigest()


def _encode_xd(s, index):
    return [s.direction, [index[s.start_dt], s.start_value, s.start_index],
            [index[s.end_dt], s.end_value, s.end_index], s.mode, s.high, s.low,
            s.evidence_end_index, index[s.evidence_dt]]


def _decode_xd(row, raw):
    direction, start, end, mode, high, low, evidence_index, evidence_dt = row
    return XD(direction, (raw[start[0]]["dt"], *start[1:]), (raw[end[0]]["dt"], *end[1:]),
              mode, gg=high, dd=low, complete=True, evidence_end_index=evidence_index,
              evidence_dt=raw[evidence_dt]["dt"])


def _encode_segment_replay(state, index):
    return {"signatures": [[*s[:3], index[s[3]], index[s[4]], *s[5:]]
                           for s in state["signatures"]],
            "boundaries": state["boundaries"],
            "segments": [_encode_xd(s, index) for s in state["segments"]]}


def _restore_segment_replay(encoded, raw):
    return {"signatures": tuple((*s[:3], raw[s[3]]["dt"], raw[s[4]]["dt"], *s[5:])
                                for s in encoded["signatures"]),
            "boundaries": tuple(tuple(b) for b in encoded["boundaries"]),
            "segments": tuple(_decode_xd(s, raw) for s in encoded["segments"])}


def _encode_frozen_state(state):
    return {"moves": [[u.move_id, u.level, u.kind, u.direction, str(u.start_dt), str(u.end_dt),
                       u.start_price, u.end_price, u.low, u.high, str(u.confirmed_dt),
                       list(u.unit_ids), list(u.evidence_ids), list(u.centers)] for u in state["moves"]],
            "times": {key: str(value) for key, value in state["times"].items()},
            "observed": str(state["observed"]) if state["observed"] is not None else None,
            "partition": state["partition"], "partition_restarts": state["partition_restarts"]}


def _restore_frozen_state(encoded, raw, saved):
    coordinates = {str(row["dt"]): row["dt"] for row in raw}
    moves = [ConfirmedMoveType(*row[:4], coordinates[row[4]], coordinates[row[5]], *row[6:10],
                               coordinates[row[10]], tuple(row[11]), tuple(row[12]),
                               tuple(tuple(center) for center in row[13])) for row in encoded["moves"]]
    return {"moves": moves, "times": {k: coordinates[v] for k, v in encoded["times"].items()},
            "observed": coordinates[encoded["observed"]] if encoded["observed"] is not None else None,
            "segments": [_decode_xd(record, raw) for record in saved[-1][1]] if saved else [],
            "partition": encoded.get("partition"), "partition_restarts": encoded.get("partition_restarts", 0)}


def analyze_f1(inputs, bi_standard="81", final_segments=None, *, checkpoint=None, _source_version=None):
    """Use only the identical closed input prefix for a persisted checkpoint.

    Revisions, shortened/sliding windows or changed rules rebuild from zero.
    Only confirmed-segment observations are persisted, never future segments.
    """
    if not inputs:
        return {"status": "insufficient_complete_structure", "levels": [], "segments": []}
    validate_bars(inputs)
    # The checkpoint layer hashes this same, unmodified input before admission.
    source_version = _source_version if _source_version is not None else _prefix_digest(inputs)
    raw = [{key: (bar[key] if key == "dt" else float(bar[key])) for key in BAR_KEYS} for bar in inputs]
    count = 0
    saved = []
    state = {}
    resumed = False
    stroke_state = {} if checkpoint is not None else None
    segment_replay = {}
    previous_levels = None
    movement_state = {} if checkpoint is not None else None
    if checkpoint is not None:
        old = checkpoint.get("count", 0)
        # An externally supplied terminal result is valid only at its own
        # observation. Reuse preceding canonical prefixes, never that override.
        if final_segments is not None and old >= len(raw):
            old = 0
        if (0 < old <= len(raw) and checkpoint.get("standard") == bi_standard
                and checkpoint.get("prefix") == (source_version if old == len(inputs) else _prefix_digest(inputs[:old]))):
            count = old
            previous_levels = checkpoint.get("movement_levels")
            movement_state = checkpoint.get("movement_state", {})
            saved = list(checkpoint["batches"])
            stroke_state = dict(checkpoint.get("stroke_state", {}))
            if "segment_replay" in checkpoint:
                segment_replay = _restore_segment_replay(checkpoint["segment_replay"], raw)
            if final_segments is None and "frozen_state" in checkpoint:
                state = _restore_frozen_state(checkpoint["frozen_state"], raw, saved)
                resumed = True
        checkpoint.clear()
    index = {b["dt"]: i for i,b in enumerate(raw)}
    finished = False

    def batches():
        nonlocal finished
        segments = []
        encoded = None
        if resumed:
            segments = list(state["segments"]) if state else (
                [_decode_xd(record, raw) for record in saved[-1][1]] if saved else [])
            encoded = saved[-1][1] if saved else None
        else:
            for i, records in saved:
                segments = [_decode_xd(record, raw) for record in records]
                encoded = records
                yield inputs[i]["dt"], segments
        if count < len(raw):
            for i, strokes in _structure_prefixes(
                raw, bi_standard, changed_only=True, first=count, checkpoint=stroke_state,
                save_at=len(raw)-int(final_segments is not None) if stroke_state is not None else None,
            ):
                # The stroke stream already emits changes plus the last bar.
                # find_xds reuses the very same objects for certified segments.
                # Only a new or replaced proof can change a frozen movement.
                terminal = i == len(inputs) - 1
                if terminal and final_segments is not None:
                    segments = final_segments
                else:
                    find_xds(strokes[:-1], replay_state=segment_replay)
                    completed = segment_replay["segments"]
                    if not terminal and len(completed) == len(segments) and all(
                            a is b for a, b in zip(completed, segments, strict=True)):
                        continue
                    segments = completed
                if checkpoint is not None and not (final_segments is not None and i == len(inputs)-1):
                    records = [_encode_xd(segment, index) for segment in segments]
                    if records != encoded:
                        saved.append([i, records])
                        encoded = records
                yield inputs[i]["dt"], segments
        finished = True
    base, segments, status = freeze_f1(batches(), state=state)
    if checkpoint is not None and finished:
        reusable = len(inputs) - int(final_segments is not None)
        prefix = source_version if reusable == len(inputs) else _prefix_digest(inputs[:reusable])
        checkpoint.update(count=reusable, prefix=prefix,
                          standard=bi_standard, batches=saved)
        if stroke_state:
            checkpoint["stroke_state"] = stroke_state
        if segment_replay:
            checkpoint["segment_replay"] = _encode_segment_replay(segment_replay, index)
        if final_segments is None and state:
            checkpoint["frozen_state"] = _encode_frozen_state(state)
    # All F2+ inputs are completed F1 movements and their causal price
    # evidence. With an identical input prefix and identical ordered movements
    # no higher level receives a new event. Pending stroke revisions do not
    # alter this snapshot; revisions to the evidence prefix already reset it.
    movement_digest = _prefix_digest([item.to_dict() for item in base])
    if previous_levels is not None and previous_levels["movement_digest"] == movement_digest:
        from copy import deepcopy
        levels = deepcopy(previous_levels["levels"])
    else:
        old_ids = previous_levels.get("base_ids", []) if previous_levels else []
        if old_ids != [u.move_id for u in base[:len(old_ids)]] and movement_state is not None:
            movement_state.clear()
        levels = analyze_movement_levels(base, inputs, checkpoint=movement_state)
    if checkpoint is not None and finished:
        checkpoint["movement_state"] = movement_state
    if checkpoint is not None and finished and final_segments is None:
        from copy import deepcopy
        checkpoint["movement_levels"] = {"movement_digest": movement_digest, "base_ids": [u.move_id for u in base], "levels": deepcopy(levels)}
    return {"status": status, "origin": "window_start_unknown",
            "confirmation_basis": "closed_bar_prefix_model",
            "force_basis": "unit_travel_proxy_and_macd_auxiliary",
            "source_version": source_version,
            "segments": segments, "levels": levels}
