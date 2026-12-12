"""Causal active-leg projection, separate from completed-wave recognition.

SmarterSystems ddfc230 ProjectionBuilder filters already exceeded targets;
NexusHero 21173af separates current context and completed structural counts.
Keep hard Elliott constraints, active-leg boundaries and uncalibrated guideline
scores distinct. No invented probabilities or automatic target escalation.
"""
from math import ceil, isfinite

from app.indicators.elliott_grammar import geometry, projected_wave5_respects_wave3


def projection_axis(bars, post_bars=()):
    """One exact suffix envelope for all hypotheses on this observation."""
    lows = [float("inf")] * len(bars)
    highs = [float("-inf")] * len(bars)
    lo = min((b["low"] for b in post_bars), default=float("inf"))
    hi = max((b["high"] for b in post_bars), default=float("-inf"))
    for i in range(len(bars) - 1, -1, -1):
        lows[i], highs[i] = lo, hi
        lo = min(lo, bars[i]["low"])
        hi = max(hi, bars[i]["high"])
    return {b["date"]: i for i,b in enumerate(bars)}, lows, highs


def active_projection(record, bars, post_bars=(), *, observed_axis=None):
    if not record.get("developing") or len(record["points"])<3 or not record.get("targets"):
        return None
    axis, lows, highs = projection_axis(bars, post_bars) if observed_axis is None else observed_axis
    points=record["points"]
    # Both pivot and confirmation must be present on the observed chart.
    # Never substitute the pivot date for an absent/future confirmation.
    if any(p.get("date") not in axis or p.get("confirmed_at") not in axis for p in points):
        return None
    positions=[axis[p["date"]] for p in points]
    confirm_positions=[axis[p["confirmed_at"]] for p in points]
    if any(a >= b for a,b in zip(positions,positions[1:])) or any(
            confirmed < pivot for pivot,confirmed in zip(positions,confirm_positions,strict=True)):
        return None
    known_from=max(confirm_positions)
    prices=[float(p["price"]) for p in points]
    orientation=1 if prices[1]>prices[0] else -1
    p=[v*orientation for v in prices]
    leg=record["active_leg"]
    if len(points) != {"3":3,"4":4,"5":5,"C":3}.get(leg):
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
    lo, hi = lows[positions[-1]], highs[positions[-1]]
    if (lo <= invalid if direction == 1 else hi >= invalid):
        return None
    if leg == "4" and (lo if orientation == 1 else -hi) <= p[1]:
        return None
    close=(post_bars[-1] if post_bars else bars[-1])["close"]
    if direction*(close-invalid)<=0:
        return None
    reached = max(close, hi) if direction == 1 else min(close, lo)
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
    status = "active_conditional"
    if leg == "C":
        # The confirmed A/B envelope was checked at discovery. Test each
        # remaining destination against the same terminal rules as a completed
        # ABC. A running flat or short C alone is review evidence only.
        family = {"平台 C 浪候选": "F", "锯齿 C 浪候选": "Z"}[record["pattern"]]
        actionable = [row for row in targets
                      if geometry(family, [*prices, row["price"]])["status"] == "geometry_pass"]
        if actionable:
            targets = actionable
        else:
            status = "structure_watch"
    comparable=positions[1]-positions[0] if leg in ("3","5","C") else positions[2]-positions[1]
    # Elapsed time runs from when the last pivot became knowable, not from
    # the pivot bar itself; the confirmation lag is not projection time.
    elapsed=len(bars)-1-max(positions[-1],known_from)
    duration={"basis":"previous_comparable_leg_0.618_1.618_guideline",
              "elapsed_closed_bars":elapsed,"min_remaining_bars":max(1,ceil(comparable*.618)-elapsed),
              "max_remaining_bars":max(0,ceil(comparable*1.618)-elapsed)}
    if duration["max_remaining_bars"]<duration["min_remaining_bars"]:
        duration=None
    return {**record,"known_from":bars[known_from]["date"],
            "forecast_direction":"up" if direction==1 else "down",
            "targets":targets,"invalidation":invalid,"structural_boundary":prices[1] if leg=="4" else None,
            "observed_close":close,"duration_reference":duration,"forecast_status":status,
            "forecast_scope":"confirmed_pivot_active_leg_not_probability"}


FIBONACCI_BAR_COUNTS = (8, 13, 21, 34, 55)


def fibonacci_time_windows(bars, anchor_index):
    """Fibonacci time windows listed from a confirmed pivot, nothing more.

    The framework permits Fibonacci dates only as windows, never as
    turning-point predictions, so each window is just a bar count and,
    when it falls inside the observed data, its date.  Windows beyond
    the data carry no date: projecting calendar dates past the last bar
    would invent trading days this layer does not own.
    """
    if not 0 <= anchor_index < len(bars):
        return {"anchor_date": None, "windows": [],
                "basis": "fibonacci_bar_counts_list_only"}
    windows = []
    for count in FIBONACCI_BAR_COUNTS:
        target = anchor_index + count
        inside = target < len(bars)
        windows.append({"offset_bars": count,
                        "date": bars[target]["date"] if inside else None,
                        "status": "within_data" if inside else "beyond_data"})
    return {"anchor_date": bars[anchor_index]["date"], "windows": windows,
            "basis": "fibonacci_bar_counts_list_only"}
