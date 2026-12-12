"""Track frozen scenarios across observation intervals and bounded searches."""
import json
from hashlib import sha256


def _identity(candidate):
    shape = [candidate["pattern"], candidate["method"], candidate["direction"],
             [(p["label"], p["date"]) for p in candidate["points"]]]
    return sha256(json.dumps(shape, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _target_touches(row, bars, invalidation, cutoff, recorded):
    """Grade only targets in the previous snapshot; OHLC has no intrabar sequence."""
    direction = row["direction"]
    key = row["scenario_id"]
    pending = sorted({target for target in row["targets"] if (key, target) not in recorded},
                     reverse=direction == "down")
    for observed in bars:
        if not pending:
            return
        day = str(observed["date"])
        stopped = observed is invalidation
        touched = [target for target in pending if
                   (observed["high"] >= target if direction == "up" else observed["low"] <= target)]
        for target in touched:
            pending.remove(target)
            recorded.add((key, target))
            yield {"scenario_id": key, "role": row["role"], "target": target,
                   "touched_at": day, "known_at": cutoff,
                   "status": "same_bar_order_unknown" if stopped else "target_touched"}
        if stopped:
            return


def observe_wave_lifecycle(payload, previous=None, *, observation_bars=None):
    forecast = payload.get("forecast") or {}
    cutoff = payload["cutoff"]
    if previous is not None and previous["cutoff"] >= cutoff:
        raise ValueError("波浪场景观察截面必须严格递增")
    selected = (forecast.get("selected") or {}).get("elliott")
    current = {}
    if forecast.get("status") == "available":
        for item in forecast.get("elliott", ()):
            identity = _identity(item)
            if identity in current:
                continue
            current[identity] = {"scenario_id": identity, "role": "main" if item == selected else "alternative",
                                 "pattern": item["pattern"], "method": item["method"],
                                 "direction": item["direction"], "points": item["points"],
                                 "targets": item["targets"], "invalidation": item["invalidation"],
                                 "known_at": item["evidence_known_at"]}
    before = {row["scenario_id"]: row for row in previous["scenarios"]} if previous else {}
    tracked = dict(previous.get("tracking", {})) if previous else {}
    bars = (payload.get("bars") or ()) if observation_bars is None else observation_bars
    axis = {str(row["date"]): row for row in bars if str(row["date"])[:10] <= str(cutoff)[:10]}
    stamp = {str(row["date"]): [row[k] for k in ("low", "high", "close")] for row in axis.values()}
    preceding = previous.get("last_bar") if previous else None
    comparable = preceding is not None and stamp.get(preceding[0]) == preceding[1]
    if comparable and previous.get("observation_prices"):
        # A matching last close alone can hide a revision to an earlier
        # high or low, or a newly backfilled bar. Compare the common prefix.
        earliest = max(min(stamp), min(previous["observation_prices"]))
        overlap = {day: values for day, values in stamp.items() if earliest <= day <= preceding[0]}
        comparable = overlap == {day: values for day, values in previous["observation_prices"].items()
                                 if earliest <= day <= preceding[0]}
    subsequent = [row for key, row in sorted(axis.items())
                  if comparable and key > preceding[0] and
                  (observation_bars is None or key[:10] > previous["cutoff"][:10])]

    seen = dict(previous.get("first_observations", {})) if previous else {}
    events = []
    for key, row in current.items():
        old = before.get(key)
        if old is None:
            status = "reobserved" if key in seen else "first_observed"
        elif row["points"] != old["points"] or row["invalidation"] != old["invalidation"]:
            status = "coordinates_revised"
        elif row["role"] != old["role"]:
            status = "role_changed"
        elif row["targets"] != old["targets"]:
            status = "targets_revised"
        else:
            status = "retained"
        row["first_observed"] = seen.setdefault(key, old["first_observed"] if old else cutoff)
        events.append({"scenario_id": key, "status": status, "previous_role": old["role"] if old else None,
                       "role": row["role"]})
    archived = list(previous.get("invalidated", ())) if previous else []
    target_history = list(previous.get("targets_observed", ())) if previous else []
    recorded_targets = {(row["scenario_id"], row["target"]) for row in target_history
                        if row["known_at"] >= seen.get(row["scenario_id"], "")}
    target_events = []
    event_index = {event["scenario_id"]: i for i, event in enumerate(events)}
    for key, old in before.items():
        if key not in current:
            events.append({"scenario_id": key, "status": "not_observed"
                           if forecast.get("status") == "available" else "observation_unavailable",
                           "previous_role": old["role"], "role": None})
            event_index[key] = len(events) - 1
    for key, old in list(tracked.items()):
        if not comparable or old.get("coverage_unverified"):
            # A gap or changed price scale breaks proof of the first crossing.
            if key in current:
                # Keep the old interval unresolved. Subsequent crossings only
                # belong to the newly observed price basis.
                current[key]["first_observed"] = seen[key] = cutoff
                events[event_index[key]] = {
                    "scenario_id": key, "status": "invalidation_coverage_unverified",
                    "previous_role": old["role"], "role": current[key]["role"],
                    "previous_first_observed": old["first_observed"], "tracking_from": cutoff,
                }
                recorded_targets = {pair for pair in recorded_targets if pair[0] != key}
            else:
                tracked[key] = {**old, "coverage_unverified": True}
                notice = {"scenario_id": key, "status": "invalidation_coverage_unverified",
                          "previous_role": old["role"], "role": None}
                if forecast.get("status") == "available":
                    if key in event_index:
                        events[event_index[key]] = notice
                    elif not old.get("coverage_unverified"):
                        events.append(notice)
            continue
        limit = old["invalidation"]
        hit = next((row for row in subsequent
                    if (row["low"] <= limit if old["direction"] == "up" else row["high"] >= limit)), None)
        target_events.extend(_target_touches(old, subsequent, hit, cutoff, recorded_targets))
        if hit is None:
            continue
        reason = "observed_bar_breached_invalidation"
        event = {"scenario_id": key, "status": "invalidated",
                 "previous_role": old["role"], "role": None, "reason": reason}
        archived.append({"scenario_id": key, "pattern": old["pattern"], "direction": old["direction"],
                         "role": old["role"], "invalidation": limit, "first_observed": old["first_observed"],
                         "invalidated_at": str(hit["date"]), "known_at": cutoff, "reason": reason})
        if key in event_index:
            events[event_index[key]] = event
        else:
            events.append(event)
        tracked.pop(key)
        current.pop(key, None)
    archived_ids = {row["scenario_id"] for row in archived}
    # A previously refuted scenario with identical coordinates cannot be reactivated by a new ranking.
    current = {key: row for key, row in current.items() if key not in archived_ids}
    events = [event for event in events if event["scenario_id"] not in archived_ids
              or event["status"] == "invalidated"]
    for key, row in current.items():
        if row.get("invalidation") is not None:
            tracked[key] = row
        else:
            tracked.pop(key, None)
    last = max(stamp, default=None)
    return {"version": "wave-observation-ledger-v4", "cutoff": cutoff,
            "previous_cutoff": previous["cutoff"] if previous else None,
            "scope": "observed_scenarios_and_verified_interval_breaches",
            "scenarios": list(current.values()), "events": events, "first_observations": seen,
            "invalidated": archived, "tracking": tracked,
            "target_events": target_events, "targets_observed": [*target_history, *target_events],
            "observation_prices": stamp or (previous or {}).get("observation_prices", {}),
            "last_bar": [last, stamp[last]] if last is not None else preceding}
