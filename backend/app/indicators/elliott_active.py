"""Causal active-leg projection, separate from completed-wave recognition.

SmarterSystems ddfc230 ProjectionBuilder filters already exceeded targets;
NexusHero 21173af separates current context and completed structural counts.
Keep hard Elliott constraints, active-leg boundaries and uncalibrated guideline
scores distinct. No invented probabilities or automatic target escalation.
"""
from math import ceil, isfinite

from app.indicators.elliott_grammar import projected_wave5_respects_wave3


def active_projection(record, bars, post_bars=()):
    if not record.get("developing") or len(record["points"])<3 or not record.get("targets"):
        return None
    axis={b["date"]:i for i,b in enumerate(bars)}
    points=record["points"]
    positions=[axis[p["date"]] for p in points]
    # A pivot is only usable once confirmed. Records built from
    # confirmed_pivots always carry confirmed_at; reject any point whose
    # confirmation falls beyond the supplied bars instead of projecting
    # from a not-yet-knowable endpoint.
    confirm_positions=[axis[p["confirmed_at"]] if p.get("confirmed_at") in axis else pos
                       for p,pos in zip(points,positions)]
    if any(c>len(bars)-1 for c in confirm_positions):
        return None
    known_from=max(confirm_positions)
    prices=[float(p["price"]) for p in points]
    orientation=1 if prices[1]>prices[0] else -1
    p=[v*orientation for v in prices]
    leg=record["active_leg"]
    if leg not in ("3","4","5","C"):
        return None
    direction=orientation if leg!="4" else -orientation
    if leg!="C":
        if not p[2]>p[0] or (leg in ("4","5") and not p[3]>p[1]) or (leg=="5" and not p[4]>max(p[1],p[2])):
            return None
        # Wave 2 must stay above origin; wave 4 may not overlap wave 1
        # in the ordinary impulse template. Inspect real OHLC, not just pivots.
        def oriented_low(row):
            return row["low"] if orientation==1 else -row["high"]
        if any(oriented_low(row)<=p[0] for row in bars[positions[1]+1:positions[2]+1]):
            return None
        if leg=="5" and any(oriented_low(row)<=max(p[1],p[2]) for row in bars[positions[3]+1:positions[4]+1]):
            return None
    # Active-leg origin is a scenario replacement boundary; the enclosing
    # impulse may remain valid if the current count is subsequently relabelled.
    invalid=prices[-1]
    observed=[*bars[positions[-1]+1:],*post_bars]
    if any((row["low"]<=invalid if direction==1 else row["high"]>=invalid) for row in observed):
        return None
    if leg=="4" and any((row["low"] if orientation==1 else -row["high"])<=p[1] for row in observed):
        return None
    close=(post_bars[-1] if post_bars else bars[-1])["close"]
    if direction*(close-invalid)<=0:
        return None
    reached=max([close,*[row["high"] for row in observed]]) if direction==1 else min([close,*[row["low"] for row in observed]])
    targets=[]
    for row in record["targets"]:
        target=float(row["price"])
        if not isfinite(target) or target<=0 or direction*(target-reached)<=0:
            continue
        if leg=="4" and orientation*target<=p[1]:
            continue
        if leg=="5" and not projected_wave5_respects_wave3([*prices,target]):
            continue
        targets.append({**row,"price":target})
    targets.sort(key=lambda row:abs(row["price"]-close))
    if not targets:
        return None
    comparable=positions[1]-positions[0] if leg in ("3","5","C") else positions[2]-positions[1]
    # Elapsed time runs from when the last pivot became knowable, not from
    # the pivot bar itself; the confirmation lag is not projection time.
    elapsed=len(bars)-1-max(positions[-1],known_from)
    duration={"basis":"previous_comparable_leg_0.618_1.618_guideline",
              "elapsed_closed_bars":elapsed,"min_remaining_bars":max(1,ceil(comparable*.618)-elapsed),
              "max_remaining_bars":max(0,ceil(comparable*1.618)-elapsed)}
    if duration["max_remaining_bars"]<duration["min_remaining_bars"]:
        duration=None
    return {**record,"known_from":points[-1].get("confirmed_at",points[-1]["date"]),
            "forecast_direction":"up" if direction==1 else "down",
            "targets":targets,"invalidation":invalid,"structural_boundary":prices[1] if leg=="4" else None,
            "observed_close":close,"duration_reference":duration,"forecast_status":"active_conditional",
            "forecast_scope":"confirmed_pivot_active_leg_not_probability"}
