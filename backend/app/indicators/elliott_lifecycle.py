"""Deterministic scenario observations on frozen cutoff evidence.

A missing bounded-search candidate is not proof of invalidation.  Coordinates
and ranks are retained for the main and alternative observed hypotheses.
"""
from hashlib import sha256
import json


def _identity(candidate):
    shape = [candidate["pattern"], candidate["method"], candidate["direction"],
             [(p["label"], p["date"]) for p in candidate["points"]]]
    return sha256(json.dumps(shape, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def observe_wave_lifecycle(payload, previous=None):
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
    for key, old in before.items():
        if key not in current:
            events.append({"scenario_id": key, "status": "not_observed" if forecast.get("status") == "available"
                           else "observation_unavailable", "previous_role": old["role"], "role": None})
    return {"version": "wave-observation-ledger-v1", "cutoff": cutoff,
            "previous_cutoff": previous["cutoff"] if previous else None,
            "scope": "observed_candidates_not_proof_of_invalidation",
            "scenarios": list(current.values()), "events": events, "first_observations": seen}
