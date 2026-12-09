"""Gann geometry with explicit price units, bar counts and calendar axes."""

from bisect import bisect_left
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from itertools import pairwise
from math import fsum, isfinite, sqrt
from statistics import median

RATIOS = ((1, 8), (1, 4), (1, 3), (1, 2), (1, 1), (2, 1), (3, 1), (4, 1), (8, 1))
ANGLES = (45, 90, 135, 180, 225, 270, 315, 360)
CYCLES = (7, 14, 21, 28, 30, 45, 60, 90, 120, 144, 180, 270, 360)


ELAPSED_AXIS = "anchor_excluded"
ORIGINAL_CALENDAR_AXIS = "anchor_included_ga29"
TIME_COUNT_MODES = {"bar": ELAPSED_AXIS, "session": ELAPSED_AXIS, "calendar": ELAPSED_AXIS}


def add_count_days(anchor, count, *, axis=ELAPSED_AXIS):
    """The single day-count convention for every Gann time tool.

    ``anchor_excluded`` counts the anchor as day 0 (target = anchor + count);
    ``anchor_included_ga29`` is the declared GA29 profile where the anchor
    itself is day 1 (target = anchor + count - 1). Tools must call this
    function instead of writing their own ``anchor + timedelta`` arithmetic,
    so the two origins can never drift apart silently.
    """
    if count < 1:
        raise ValueError("计时数量须为正数")
    if axis == ELAPSED_AXIS:
        return anchor + timedelta(days=count)
    if axis == ORIGINAL_CALENDAR_AXIS:
        return anchor + timedelta(days=count - 1)
    raise ValueError(f"未知计时轴: {axis}")


def _axis_dates(bars, index, anchor, future_sessions, count, *, include_calendar_anchor=False):
    """Calendar-day and observed/trading axes use separately declared origins."""
    if count < 1:
        raise ValueError("计时数量须为正数")
    calendar_day = (add_count_days(anchor, count,
                                    axis=ORIGINAL_CALENDAR_AXIS if include_calendar_anchor else ELAPSED_AXIS)
                    if anchor is not None and count <= 36525 else None)
    return (bars[index + count]["date"] if index + count < len(bars) else None,
            calendar_day.isoformat() if calendar_day is not None else None,
            future_sessions[count - 1].isoformat() if count <= len(future_sessions) else None)


from app.indicators.theory_rulebook import GANN


def frozen_atr_fan(bars, anchor_index, known_index, price, direction, *, lookback=14):
    """Separate engineering calibration; a first-visible anchor freezes price/bar."""
    if not 0 <= anchor_index <= known_index < len(bars) or lookback < 1:
        raise ValueError("校准锚点、确认位置或回看长度无效")
    base = {"rule_id": GANN.FAN, "reason": f"{GANN.FAN}:frozen_mean_true_range", "basis": "frozen_mean_true_range", "scope": "engineering_research",
            "lookback": lookback, "known_at": bars[known_index]["date"],
            "anchor_date": bars[anchor_index]["date"]}
    if known_index < lookback:
        return {**base, "status": "warmup", "unit": None, "fan": []}
    start = known_index - lookback + 1
    ranges = []
    for i in range(start, known_index + 1):
        row, previous_close = bars[i], bars[i-1]["close"]
        ranges.append(max(row["high"]-row["low"], abs(row["high"]-previous_close), abs(row["low"]-previous_close)))
    unit = fsum(ranges) / lookback
    if unit <= 0:
        return {**base, "status": "flat_window", "unit": None, "fan": []}
    elapsed = len(bars) - 1 - anchor_index
    return {**base, "status": "available", "unit": unit, "window_start": bars[start]["date"],
            "fan": [{"ratio": f"{p}×{t}", "slope": direction * unit * p / t,
                     "price": price + direction * unit * p / t * elapsed} for p, t in RATIOS]}


def frozen_swing_iqr(slopes, *, known_at):
    """Middle half of already confirmed adjacent swing speeds, in price/bar."""
    from statistics import quantiles

    if len(slopes) < 4:
        return {"status": "insufficient_anchors", "known_at": known_at, "sample_size": len(slopes)}
    if any(not isfinite(s) or s <= 0 for s in slopes):
        raise ValueError("摆动速度必须为有限正数")
    low, _, high = quantiles(slopes, n=4, method="inclusive")
    return {"status": "available", "known_at": known_at, "sample_size": len(slopes),
            "low": low, "high": high}


def calibrate_swing_speed(points, *, known_at):
    """Shared scale for ordered, causally admitted (bar index, price) points.

    The calling profile owns the choice of pivots and confirmation times.
    Only its last seven admitted anchors participate in this frozen scale.
    """
    slopes = [abs(pb-pa)/(ib-ia) for (ia,pa),(ib,pb) in pairwise(points[-7:])
              if ib>ia and pb!=pa]
    if not slopes:
        return None
    return median(slopes), frozen_swing_iqr(slopes, known_at=known_at)


def gann_geometry(
    bars: Sequence[dict], index: int, price: float, direction: int, scale: float,
    sessions: Sequence[date] = (), *, bar_only: bool = False,
    scale_basis: str = "explicit_price_per_bar", swing_iqr: dict | None = None,
) -> dict:
    if not isfinite(scale) or scale <= 0:
        raise ValueError("角度线基准须为有限正数")
    anchor_label, latest_label = bars[index]["date"], bars[-1]["date"]
    anchor = None if bar_only else date.fromisoformat(anchor_label)
    latest = None if bar_only else date.fromisoformat(latest_label)
    elapsed = len(bars) - 1 - index
    root = sqrt(price)
    wheel = []
    for angle in ANGLES:
        offset = angle / 180
        wheel.append({
            "angle": angle, "upper": (root + offset) ** 2,
            "lower": (root - offset) ** 2 if root > offset else None,
        })
    line_values = [
        {"ratio": f"{p}×{t}", "slope": direction * scale * p / t,
         "price": price + direction * scale * p / t * elapsed}
        for p, t in RATIOS
    ]
    if swing_iqr is not None and scale_basis != "median_recent_swing_speed":
        raise ValueError("摆动速度区间只适用于中位数摆动速度扇")
    if swing_iqr is not None and swing_iqr["status"] == "available":
        for row, (p, t) in zip(line_values, RATIOS, strict=True):
            low, high = sorted(direction * value * p / t for value in (swing_iqr["low"], swing_iqr["high"]))
            row.update(slope_low=low, slope_high=high, price_low=price+elapsed*low, price_high=price+elapsed*high)
    future_sessions = [session for session in sessions if session > anchor] if anchor in sessions else []
    windows = []
    for count in CYCLES:
        bar_date, calendar_date, session_date = _axis_dates(bars,index,anchor,future_sessions,count)
        windows.append({"rule_id": GANN.COUNT, "reason": f"{GANN.COUNT}:anchor_excluded", "count":count,"bar_date":bar_date,"calendar_date":calendar_date,"session_date":session_date,
                        "session_status":"not_applicable" if bar_only else
                        "calendar_uncovered" if anchor not in sessions else
                        "beyond_calendar" if session_date is None else "available"})
    swing = bars[index:]
    swing_low = min(bar["low"] for bar in swing)
    swing_high = max(bar["high"] for bar in swing)
    divisions = [
        {"ratio": step / 8, "price": swing_low + (swing_high - swing_low) * step / 8}
        for step in range(9)
    ]
    close = bars[-1]["close"]
    tolerance = close * 0.01
    near_levels = []
    for row in wheel:
        for side in ("upper", "lower"):
            value = row[side]
            if value is not None and abs(value - close) <= tolerance:
                near_levels.append({"angle": row["angle"], "side": side, "price": value, "family": "modern_square_of_nine"})
    days = [
        {"axis": key, "date": window[key], "count": window["count"]}
        for window in windows for key in ("calendar_date", "bar_date", "session_date")
        if not bar_only and window[key] and abs((date.fromisoformat(window[key]) - latest).days) <= 2
    ]
    if bar_only:
        days = [{"axis":"bar","date":w["bar_date"],"count":w["count"]} for w in windows
                if w["bar_date"] and abs(w["count"]-elapsed)<=2]
    days = [{**hit, "family": "fixed_cycle"} for hit in days]
    families = sorted({hit["family"] for hit in (*near_levels, *days)})
    return {
        "time_axis": "bar" if bar_only else "calendar_and_bar",
        "anchor": {"date": anchor_label, "price": price, "direction": direction},
        "scale": scale, "elapsed_bars": elapsed, "square_of_nine": wheel, "fan": line_values,
        "fan_calibration": {"rule_id": GANN.ANGLE, "reason": f"{GANN.ANGLE}:{scale_basis}", "basis":scale_basis,"scope":
            "engineering_speed_projection" if scale_basis=="median_recent_swing_speed" else "explicit_chart_scale",
            "unit":"price_per_chart_bar", **({"swing_iqr": swing_iqr} if swing_iqr is not None else {})},
        "time_count_modes":dict(TIME_COUNT_MODES),
        "square_of_nine_profile": "modern-root-projection",
        "time_windows": windows, "range_divisions": divisions,
        "box": {"start": anchor_label, "end": latest_label, "low": swing_low, "high": swing_high,
                "time_divisions": [
                    {"ratio": step / 8, "date": bars[index + round(elapsed * step / 8)]["date"]}
                    for step in range(9)
                ]},
        "price_time_square": {"price": price + direction * elapsed * scale,
                              "elapsed_bars": elapsed, "units_moved": (close - price) / scale},
        "confluence": {"price_hits": near_levels, "time_hits": days, "tolerance_pct": 1,
                       "active": bool(near_levels and days), "families": families, "family_count": len(families)},
    }


def gann_timing_replay(bars: Sequence[dict], radius: int = 4) -> dict:
    """Holdout audit of predeclared bar offsets against nearby shifted dates."""
    from app.indicators.elliott import pivot_events

    holdout_start = len(bars) * 3 // 5
    events = list(pivot_events(bars, radius))
    turns = {point.index for point in events}
    tolerance, shift = 2, 5
    counts = (7, 14, 21, 28, 45, 60)
    windows = []

    def hit(at: int) -> bool:
        return any(i in turns for i in range(at - tolerance, at + tolerance + 1))

    for point in events:
        # Keep identical anchor and confirmation information for the baseline.
        if point.confirmed_at < holdout_start:
            continue
        for count in counts:
            target = point.index + count
            comparison = target + shift
            if target - tolerance <= point.confirmed_at or comparison + tolerance + radius >= len(bars):
                continue
            windows.append({"anchor": bars[point.index]["date"], "confirmed_at": bars[point.confirmed_at]["date"],
                            "count": count, "target": bars[target]["date"], "baseline": bars[comparison]["date"],
                            "hit": hit(target), "baseline_hit": hit(comparison)})
    samples = len(windows)
    hits = sum(w["hit"] for w in windows)
    baseline_hits = sum(w["baseline_hit"] for w in windows)
    return {
        "axis": "bar", "holdout_start": bars[holdout_start]["date"] if bars else None,
        "tolerance_bars": tolerance, "baseline_shift_bars": shift, "counts": counts,
        "samples": samples, "unique_target_dates": len({w["target"] for w in windows}),
        "hits": hits, "baseline_hits": baseline_hits,
        "hit_rate": hits / samples if samples else None,
        "baseline_hit_rate": baseline_hits / samples if samples else None,
        "windows": windows[-24:],
    }


def gann_calendar_replay(
    bars: Sequence[dict], sessions_at: Callable[[date, date], Sequence[date]], radius: int = 4,
) -> dict:
    """Compare natural-day and exchange-session offsets, using the calendar known at confirmation.

    Calendar targets on non-session dates map to the first published session on or
    after the target. Missing market bars are excluded, not silently moved.
    The five-unit baseline shift uses the same axis as the target.
    """
    from app.indicators.elliott import pivot_events

    dates = [date.fromisoformat(bar["date"]) for bar in bars]
    positions = {day: i for i, day in enumerate(dates)}
    events = list(pivot_events(bars, radius))
    turns = {point.index for point in events}
    holdout = len(bars) * 3 // 5
    tolerance, shift = 2, 5
    counts = (7, 14, 21, 28, 45, 60)
    results = {}
    known_sessions = {}
    for axis in ("calendar", "session"):
        windows = []
        exclusions = dict(unpublished_calendar=0, missing_market_bar=0, unsettled=0,
                          pre_confirmation=0, same_target=0)
        for point in events:
            if point.confirmed_at < holdout:
                continue
            anchor, confirmed = dates[point.index], dates[point.confirmed_at]
            key = (anchor, confirmed)
            if key not in known_sessions:
                known_sessions[key] = tuple(sessions_at(anchor, confirmed))
            sessions = known_sessions[key]
            if anchor not in sessions:
                exclusions["unpublished_calendar"] += len(counts)
                continue
            start = sessions.index(anchor)

            def target(count: int) -> date | None:
                if axis == "session":
                    index = start + count
                else:
                    index = bisect_left(sessions, anchor + timedelta(days=count))
                return sessions[index] if index < len(sessions) else None

            for count in counts:
                a, b = target(count), target(count + shift)
                if a is None or b is None:
                    exclusions["unpublished_calendar"] += 1
                    continue
                if b > dates[-1]:
                    exclusions["unsettled"] += 1
                    continue
                if a not in positions or b not in positions:
                    exclusions["missing_market_bar"] += 1
                    continue
                ia, ib = positions[a], positions[b]
                if ia == ib:
                    exclusions["same_target"] += 1
                    continue
                if ia - tolerance <= point.confirmed_at:
                    exclusions["pre_confirmation"] += 1
                    continue
                if ib + tolerance + radius >= len(bars):
                    exclusions["unsettled"] += 1
                    continue
                windows.append({
                    "anchor": anchor.isoformat(), "confirmed_at": confirmed.isoformat(), "count": count,
                    "target": a.isoformat(), "baseline": b.isoformat(),
                    "hit": any(i in turns for i in range(ia - tolerance, ia + tolerance + 1)),
                    "baseline_hit": any(i in turns for i in range(ib - tolerance, ib + tolerance + 1)),
                })
        samples = len(windows)
        hits = sum(w["hit"] for w in windows)
        baseline_hits = sum(w["baseline_hit"] for w in windows)
        both_hit = sum(w["hit"] and w["baseline_hit"] for w in windows)
        results[axis] = {
            "axis": axis, "holdout_start": dates[holdout].isoformat() if dates else None,
            "counts": counts, "tolerance_bars": tolerance, "baseline_shift_units": shift,
            "samples": samples, "hits": hits, "baseline_hits": baseline_hits,
            "hit_rate": hits / samples if samples else None,
            "baseline_hit_rate": baseline_hits / samples if samples else None,
            "unique_target_dates": len({w["target"] for w in windows}),
            "both_hit": both_hit, "target_only_hit": hits - both_hit,
            "baseline_only_hit": baseline_hits - both_hit, "neither_hit": samples - hits - baseline_hits + both_hit,
            "eligible_rate": samples / (samples + sum(exclusions.values())) if windows or any(exclusions.values()) else None,
            "hit_rate_delta": (hits - baseline_hits) / samples if samples else None,
            "exclusions": exclusions,
            "unavailable_pairs": sum(exclusions[key] for key in ("unpublished_calendar", "missing_market_bar", "unsettled")),
            "windows": windows[-24:],
        }
    return results


def price_time_squares(
    bars: Sequence[dict], anchors: dict[str, dict], sessions: Sequence[date], period: str,
) -> list[dict]:
    """Square the high, low and their range against chart periods (Gann, GA-29/30).

    One native price point is one chart period. Fractional periods are reported
    exactly as projections and assigned to the first whole period that reaches them.
    This scale is intentionally independent of an analyst's fan slope.
    """
    from decimal import ROUND_CEILING, Decimal

    origins = {kind: (item["index"], Decimal(str(item["price"]))) for kind, item in anchors.items()}
    if "high" in origins and "low" in origins:
        hi_index, high = origins["high"]
        lo_index, low = origins["low"]
        # The full range is first measurable from the later extreme.
        if high > low:
            origins["range"] = (max(hi_index, lo_index), high - low)
    output = []
    for kind, (index, points) in origins.items():
        known_index = (max(anchors["high"].get("known_index", hi_index), anchors["low"].get("known_index", lo_index))
                       if kind == "range" else anchors[kind].get("known_index", index))
        if not index <= known_index < len(bars):
            raise ValueError("方正锚确认位置超出可见行情")
        known_at = bars[known_index]["date"]
        anchor_label = bars[index]["date"]
        anchor = date.fromisoformat(anchor_label) if period == "day" else None
        future = [day for day in sessions if day > anchor] if period == "day" and anchor in sessions else []
        windows = []
        for multiple in (1, 2, 3, 4, 7, 9):
            exact = points * multiple
            count = int(exact.to_integral_value(rounding=ROUND_CEILING))
            # GA-29's 386-day Dow example counts the extreme day as day one.
            bar_date, calendar_date, session_date = _axis_dates(
                bars,index,anchor,future,count,include_calendar_anchor=True,
            )
            windows.append({"multiple":multiple,"exact_periods":float(exact),"whole_periods":count,
                            "date":bar_date,"calendar_date":calendar_date,"session_date":session_date})
        subsequent = bars[index + 1:]
        if kind == "high":
            breached = next((bar["date"] for bar in subsequent if Decimal(str(bar["high"])) > points), None)
        elif kind == "low":
            breached = next((bar["date"] for bar in subsequent if Decimal(str(bar["low"])) < points), None)
        else:
            breached = next((bar["date"] for bar in subsequent
                             if Decimal(str(bar["high"])) > high or Decimal(str(bar["low"])) < low), None)
        def window_status(target, axis, missing_session="beyond_calendar" if anchor in sessions else "calendar_uncovered"):
            if target is None:
                if axis == "session_date" and period == "day":
                    return missing_session
                return "cancelled" if axis == "date" and breached else "target_unavailable"
            if breached and target >= breached:
                return "same_bar_order_unknown" if target == breached else "cancelled"
            if target <= known_at:
                return "pre_confirmation"
            return "elapsed" if target <= bars[-1]["date"] else "pending"
        for window in windows:
            window["axis_status"] = {axis: window_status(window[axis], axis)
                                     for axis in ("date", "calendar_date", "session_date")}
        output.append({"rule_id": GANN.COUNT, "reason": f"{GANN.COUNT}:ga29_calendar_inclusive", "kind": kind, "anchor_date": anchor_label, "known_at": known_at, "price_points": float(points),
                       "period": period, "breached_at": breached, "windows": windows,
                       "time_count_modes":{**TIME_COUNT_MODES,"calendar":ORIGINAL_CALENDAR_AXIS}})
    return output


def gann_swing_indicator(
    bars: Sequence[dict], reversal_days: int, outside_orders: dict[str, str] | None = None,
    *, checkpoint: dict | None = None, wide_policy: tuple[int, float, float] | None = None,
) -> dict:
    """Gann high/low swing-line core, with separate swing and structural break states.

    The 1/3-day rules use daily extrema, never close. Outside bars require intraday
    order to establish both turns, so the daily-only calculation records ambiguity
    and retires the affected open leg rather than inventing a path.
    Commodity-specific wide-range exceptions and point buffers are not inferred.
    """
    if reversal_days not in (1, 3):
        raise ValueError("reversal_days must be 1 or 3")
    if wide_policy is not None:
        lookback, ratio, near = wide_policy
        if reversal_days != 3 or checkpoint is not None or lookback < 3 or not (ratio > 0 and 0 <= near <= 1):
            raise ValueError("invalid isolated two-day reversal research policy")
    exceptions = []
    direction = None
    direction_known_at = None
    extreme = None
    turns = []
    ambiguous = []
    ambiguity_evidence = []
    ordered_dates = []
    breaks = []
    structural = None
    run_direction = None
    run_length = 0
    last_top = last_bottom = None
    signature = None
    trace = []
    previous_trace = []
    offset = common = reused = 0
    begin = 1
    event_lists = (turns, breaks, ambiguous, ambiguity_evidence, ordered_dates)

    def capture():
        return [direction, direction_known_at,
                extreme["date"] if extreme else None, extreme["price"] if extreme else None,
                structural, last_top, last_bottom, run_direction, run_length]

    def restore(state):
        nonlocal direction, direction_known_at, extreme, structural, last_top, last_bottom, run_direction, run_length
        (direction, direction_known_at, extreme_date, extreme_price,
         structural, last_top, last_bottom, run_direction, run_length) = state
        extreme = {"date": extreme_date, "price": extreme_price} if extreme_date is not None else None

    def record():
        return [capture(), [len(events) for events in event_lists]]

    if checkpoint is not None:
        from copy import deepcopy
        signature = [[row["date"], row["high"], row["low"], (outside_orders or {}).get(row["date"])] for row in bars]
        prior = checkpoint.get("signature", [])
        old = checkpoint.get("result")
        previous_trace = checkpoint.get("trace", [])
        if old and old["reversal_days"] == reversal_days and len(prior) == len(previous_trace) and prior and signature:
            # Align the exact overlap by date. A correction terminates the
            # eligible prefix; nothing after it can be copied as evidence.
            offset = next((i for i, row in enumerate(prior) if row[0] == signature[0][0]), len(prior))
            while common < min(len(signature), len(prior)-offset) and signature[common] == prior[offset+common]:
                common += 1
            old_events = tuple(old[name] for name in (
                "turns", "breaks", "ambiguous_dates", "ambiguity_evidence", "ordered_outside_dates"))
            if offset == 0 and common:
                trace = previous_trace[:common]
                state, counts = trace[-1]
                restore(state)
                for events, source, count in zip(event_lists, old_events, counts):
                    events.extend(deepcopy(source[:count]))
                begin = common
                reused = max(0, common-1)
        if not trace and bars:
            trace.append(record())

    def advance(i):
        nonlocal direction, direction_known_at, extreme, structural, last_top, last_bottom, run_direction, run_length
        prev, row = bars[i - 1], bars[i]
        higher = row["high"] > prev["high"]
        lower = row["low"] < prev["low"]
        order = (outside_orders or {}).get(row["date"]) if higher and lower else None
        phases = {"high_then_low": ("up", "down"), "low_then_high": ("down", "up")}.get(order)
        if higher and lower and phases is None:
            ambiguous.append(row["date"])
            ambiguity_evidence.append({"date": row["date"], "status": "intrabar_order_unknown",
                                       "high": row["high"], "low": row["low"],
                                       "breaks_prior_top": last_top is not None and row["high"] > last_top,
                                       "breaks_prior_bottom": last_bottom is not None and row["low"] < last_bottom})
            # The active leg spans an unknown intraday sequence. Retire it
            # without manufacturing a confirmed turn at the earlier extreme.
            direction, extreme, direction_known_at = None, None, None
            run_direction, run_length = None, 0
            return
        if phases is not None:
            ordered_dates.append(row["date"])
            # An outside day cannot establish the direction from a flat state
            # in the three-day chart: both extrema have to move together.
            if reversal_days == 3 and direction is None:
                phases = ()
        else:
            if reversal_days == 3 and direction is None:
                move = ("up" if higher and row["low"] > prev["low"] else
                        "down" if lower and row["high"] < prev["high"] else None)
            else:
                move = "up" if higher else "down" if lower else None
            phases = (move,) if move else ()
        if not phases:
            run_direction, run_length = None, 0
            return
        prior_top, prior_bottom = last_top, last_bottom
        for move in phases:
            if move == run_direction:
                run_length += 1
            else:
                run_direction, run_length = move, 1
            price = row["high" if move == "up" else "low"]
            level = prior_top if move == "up" else prior_bottom
            crossed = level is not None and (price > level if move == "up" else price < level)
            if crossed and structural != move:
                structural = move
                breaks.append({"date": row["date"], "direction": move, "level": level, "price": price})
            if direction == move:
                if (move == "up" and price > extreme["price"]) or (move == "down" and price < extreme["price"]):
                    extreme = {"date": row["date"], "price": price}
                continue
            if run_length < reversal_days:
                if not (wide_policy and run_length == 2 and direction and extreme
                        and i >= lookback + 1 and len(phases) == 1):
                    continue
                # The reference window ends before both counter-move days.
                if move == "down":
                    consecutive = all(bars[j]["low"] < bars[j-1]["low"] and bars[j]["high"] <= bars[j-1]["high"] for j in (i-1, i))
                else:
                    consecutive = all(bars[j]["high"] > bars[j-1]["high"] and bars[j]["low"] >= bars[j-1]["low"] for j in (i-1, i))
                history = bars[i-1-lookback:i-1]
                high, low = max(b["high"] for b in history), min(b["low"] for b in history)
                typical = sum(b["high"] - b["low"] for b in history) / lookback
                distance = extreme["price"] - price if move == "down" else price - extreme["price"]
                near_extreme = (extreme["price"] >= high - near*(high-low) if move == "down"
                                else extreme["price"] <= low + near*(high-low))
                if not (consecutive and near_extreme and typical > 0 and distance >= ratio * typical):
                    continue
                exceptions.append({"date": row["date"], "direction": move, "prior_extreme": dict(extreme),
                                   "distance": distance, "reference_mean_range": typical})
            if extreme is not None:
                turns.append({**extreme, "kind": "top" if direction == "up" else "bottom",
                              "confirmed_at": row["date"]})
                if direction == "up":
                    last_top = extreme["price"]
                else:
                    last_bottom = extreme["price"]
            direction = move
            direction_known_at = row["date"]
            extreme = {"date": row["date"], "price": price}
    i = begin
    while i < len(bars):
        advance(i)
        if checkpoint is not None:
            trace.append(record())
            # Sliding windows have a new origin. Only reuse the old suffix
            # after the complete causal state has converged, not merely when
            # the input dates coincide. Copy only events confirmed after i;
            # a turn's earlier extreme date is deliberately not its cutoff.
            if offset and i < common-1 and capture() == previous_trace[offset+i][0]:
                first, last = previous_trace[offset+i][1], previous_trace[offset+common-1][1]
                adjustment = [len(events)-count for events, count in zip(event_lists, first)]
                for events, source, a, b in zip(event_lists, old_events, first, last):
                    events.extend(deepcopy(source[a:b]))
                trace.extend([state, [count+delta for count, delta in zip(counts, adjustment)]]
                             for state, counts in previous_trace[offset+i+1:offset+common])
                restore(trace[-1][0])
                reused += common-i-1
                i = common
                continue
        i += 1
    result = {
        "reversal_days": reversal_days, "direction": direction, "direction_known_at": direction_known_at,
        "structural_break_direction": structural,
        "active_extreme": extreme, "last_top": last_top, "last_bottom": last_bottom,
        "turns": turns, "breaks": breaks, "ambiguous_dates": ambiguous,
        "ambiguity_evidence": ambiguity_evidence, "ordered_outside_dates": ordered_dates,
        "reversal_run": {"direction": run_direction, "days": run_length},
        "scope": "daily_high_low_core",
        "rule_profile": "wall_street_1949_ch7_three_consecutive" if reversal_days == 3 else "one_day_high_low_core",
        "structural_break_scope": "prior_confirmed_swing_extreme_proxy",
        "wide_two_day_exception": "not_evaluated_without_historical_validation" if reversal_days == 3 else None,
    }
    if reversal_days == 3:
        result.update(rule_id=GANN.S1949, reason=f"{GANN.S1949}:three_consecutive_extrema")
    if wide_policy is not None:
        result.update(scope="experimental_wide_two_day_rule", wide_two_day_exception="evaluated",
                      wide_policy={"lookback": lookback, "range_ratio": ratio, "near_fraction": near},
                      exception_events=exceptions)
    if checkpoint is not None:
        checkpoint.update(signature=signature, result=deepcopy(result), trace=trace, reused_bars=reused)
    return result
