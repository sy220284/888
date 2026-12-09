"""Versioned Gann research operators from PR #8 framework, sections 3–12.

These operators implement original-chart arithmetic and conditional observations.
Position sizing and risk simulation belong to the strategy research layer.
No price is silently converted to a chart cell or trading order.
"""
from calendar import monthrange
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from math import ceil, floor, isfinite

from app.indicators.gann import add_count_days

PROFILE = "gann-888-source-v1"
COLUMN_PROFILES = {"m400-master12-v1": 12, "m403-column9-v1": 9, "m405-column19-v1": 19}


def spiral_grid() -> dict[int, tuple[int, int]]:
    cells = {1: (0, 0)}
    x = y = 0
    number = 1
    length = 1
    directions = ((-1, 0), (0, 1), (1, 0), (0, -1))
    i = 0
    while number < 361:
        dx, dy = directions[i % 4]
        for _ in range(length):
            if number == 361:
                return cells
            x, y = x + dx, y + dy
            number += 1
            cells[number] = (x, y)
        i += 1
        if i % 2 == 0:
            length += 1
    return cells


_SPIRAL = spiral_grid()
_SPIRAL_BY_COORD = {xy: number for number, xy in _SPIRAL.items()}


def chart_cell(profile: str, value: int) -> dict:
    if profile == "m402-spiral-v1":
        coord = _SPIRAL.get(value)
        page = "M p.402"
    elif profile in COLUMN_PROFILES:
        n = COLUMN_PROFILES[profile]
        coord = divmod(value - 1, n) if 1 <= value <= n * n else None
        page = {"m400-master12-v1": "M p.400", "m403-column9-v1": "M p.403",
                "m405-column19-v1": "M p.405"}[profile]
    else:
        return {"profile_id": profile, "value": value, "status": "source_unverified"}
    if coord is None:
        return {"profile_id": profile, "value": value, "status": "out_of_domain", "source": page}
    x, y = coord
    ray = None
    if profile == "m402-spiral-v1" and (x or y):
        if x == 0:
            ray = "up" if y > 0 else "down"
        elif y == 0:
            ray = "right" if x > 0 else "left"
        elif abs(x) == abs(y):
            ray = ("right" if x > 0 else "left") + ("_up" if y > 0 else "_down")
    return {"profile_id": profile, "value": value, "status": "source_backed",
            "x": x, "y": y, "ray": ray, "source": page}


def chart_value(profile: str, x: int, y: int) -> int | None:
    """Invert the original chart coordinate without extrapolating missing rings."""
    if type(x) is not int or type(y) is not int:
        raise ValueError("江恩格位坐标必须为整数")
    if profile == "m402-spiral-v1":
        return _SPIRAL_BY_COORD.get((x, y))
    if (n := COLUMN_PROFILES.get(profile)) is not None and 0 <= x < n and 0 <= y < n:
        return n * x + y + 1
    return None


def _chart_capacity(profile):
    return len(_SPIRAL) if profile == "m402-spiral-v1" else COLUMN_PROFILES.get(profile, 0) ** 2


def format_grid_price(value: Fraction) -> str:
    with localcontext() as ctx:
        ctx.prec = 100
        return format(Decimal(value.numerator) / Decimal(value.denominator), "f")


def fit_chart_grid(profile: str, low: str, high: str, price_tick: str) -> dict:
    """Cover the declared range with the smallest positive tick-aligned step."""
    lower, upper, tick = Fraction(low), Fraction(high), Fraction(price_tick)
    capacity = _chart_capacity(profile)
    if capacity < 2 or tick <= 0 or lower < 0 or upper <= lower:
        raise ValueError("须提供有效原图、递增的非负价格区间及正报价单位")
    origin = floor(lower / tick) * tick
    step = max(1, ceil((upper - origin) / (tick * (capacity - 1)))) * tick
    return {"profile_id": profile, "status": "range_fitted", "scope": "tick_aligned_range_adapter",
            "origin_price": format_grid_price(origin), "price_per_cell": format_grid_price(step),
            "covered_high": format_grid_price(origin + (capacity - 1) * step), "capacity": capacity,
            "price_tick": price_tick, "range_low": low, "range_high": high}


from app.indicators.theory_rulebook import GANN


def calibrated_chart_cell(profile: str, price: str, *, origin_price: str, price_per_cell: str) -> dict:
    """Research-only price adapter. Callers must state the price of cell 1 and a positive step.

    Prices between cells have no exact coordinate; never round or wrap across an original sheet.
    """
    origin, step = Fraction(origin_price), Fraction(price_per_cell)
    if step <= 0:
        raise ValueError("每格价格必须为正")
    offset = (Fraction(price) - origin) / step
    flags = {"rule_id": GANN.GRID, "reason": f"{GANN.GRID}:explicit_price_grid_adapter", "scope": "explicit_price_grid_adapter", "origin_price": origin_price,
             "price_per_cell": price_per_cell}
    capacity = _chart_capacity(profile)
    if not capacity:
        return {"profile_id": profile, "status": "source_unverified", **flags}
    if offset < 0 or offset > capacity - 1:
        if offset.denominator == 1:
            return {**chart_cell(profile, offset.numerator + 1), **flags}
        return {"profile_id": profile, "status": "out_of_domain", **flags}
    if offset.denominator != 1:
        adjacent = []
        for i in (floor(offset), ceil(offset)):
            cell = chart_cell(profile, i + 1)
            adjacent.append({**{key: cell[key] for key in ("value", "x", "y")},
                             "price": format_grid_price(origin + step * i)})
        return {"profile_id": profile, "status": "between_cells", "adjacent_cells": adjacent, **flags}
    return {**chart_cell(profile, offset.numerator + 1), **flags}


def calibrated_chart_price(profile: str, x: int, y: int, *, origin_price: str, price_per_cell: str) -> Fraction | None:
    step = Fraction(price_per_cell)
    if step <= 0:
        raise ValueError("每格价格必须为正")
    number = chart_value(profile, x, y)
    return None if number is None else Fraction(origin_price) + step * (number - 1)


def hex_ring_end(ring: int) -> int:
    if not isinstance(ring, int) or isinstance(ring, bool) or ring < 0:
        raise ValueError("环号须为非负整数")
    return 1 + 3 * ring * (ring + 1)


def add_months(anchor: date, count: int) -> date:
    year, month0 = divmod(anchor.year * 12 + anchor.month - 1 + count, 12)
    month = month0 + 1
    return date(year, month, min(anchor.day, monthrange(year, month)[1]))


def anniversaries(anchor: date) -> list[dict]:
    rows = [{"basis": "calendar_years", "count": n, "date": add_months(anchor, n * 12).isoformat()}
            for n in (1, 2, 3, 4, 5, 7, 10, 15, 20, 30, 50, 60)]
    rows.extend({"basis": "calendar_months", "count": n, "date": add_months(anchor, n).isoformat()}
                for n in (3, 6, 9, 12, 15, 21, 30, 42, 60, 84, 120))
    rows.extend({"basis": "calendar_days", "count": n, "date": add_count_days(anchor, n).isoformat()}
                for n in (46, 91, 121, 136, 182, 227, 242, 273, 319, 364, 365))
    return rows


def price_divisions(low: float, high: float) -> dict:
    if not all(isfinite(v) for v in (low, high)) or low >= high:
        raise ValueError("价格区间须有限且低点小于高点")
    l, h = Decimal(str(low)), Decimal(str(high))
    ratios = sorted({Fraction(i, d) for d in (3, 4, 8, 16) for i in range(1, d)})
    rows = []
    for r in ratios:
        q = Decimal(r.numerator) / Decimal(r.denominator)
        rows.append({"ratio": str(r), "from_low": float(l + q * (h - l)),
                     "from_high": float(h - q * (h - l)), "absolute_high": float(q * h)})
    return {"low": low, "high": high, "midpoint": float((l + h) / 2),
            "absolute_half_high": float(h / 2), "levels": rows}


def historical_angle(profile: str, anchor: float, unit: float, steps: int, direction: int = 1) -> dict:
    scales = {"m123:price_per_time=2/1": Fraction(2), "m125:price_per_time=1/2": Fraction(1, 2)}
    if profile not in scales:
        return {"status": "ambiguous_scale", "profile_id": profile}
    if unit <= 0 or steps < 0 or direction not in (-1, 1):
        raise ValueError("价格单位、时间格与方向无效")
    slope = Fraction(str(unit)) * scales[profile] * direction
    return {"status": "source_backed", "profile_id": profile, "slope": float(slope),
            "price": float(Fraction(str(anchor)) + slope * steps)}


def level_events(bars: list[dict], levels: list[float], first_known: int = 0) -> list[dict]:
    """Observe touches, gap crossings, close breaks and later retest outcomes."""
    output = []
    for level in sorted(set(levels)):
        pending = None
        for i in range(max(1, first_known + 1), len(bars)):
            bar, previous = bars[i], bars[i - 1]
            c, prev = bar["close"], previous["close"]
            touched = bar["low"] <= level <= bar["high"]
            kind = []
            if touched:
                kind.append("touch")
            up = prev <= level < c
            down = prev >= level > c
            if pending is not None:
                if (pending == "up" and c < level) or (pending == "down" and c > level):
                    kind.append("retest_failed")
                    pending = None
                elif touched and ((pending == "up" and c > level) or (pending == "down" and c < level)):
                    kind.append("retest_held")
                    pending = None
            if up or down:
                if not touched:
                    kind.append("gap_over")
                pending = "up" if up else "down"
                kind.append("break_up" if up else "break_down")
            output.extend({"date": bar["date"], "level": level, "kind": event} for event in kind)
    return sorted(output, key=lambda e: (e["date"], e["level"]))


def point_swing(prices: list[dict], points: float) -> dict:
    """Ordered prices, not unordered daily highs/lows. Equal threshold reverses."""
    if points <= 0 or not isfinite(points):
        raise ValueError("反转点数须为有限正数")
    if not prices:
        return {"direction": None, "active": None, "initial_turn": None, "turns": []}
    step = Decimal(str(points))
    direction = None
    high = low = prices[0]
    active = None
    initial_turn = None
    turns = []
    for row in prices[1:]:
        price = Decimal(str(row["price"]))
        if direction is None:
            if price > Decimal(str(high["price"])):
                high = row
            if price < Decimal(str(low["price"])):
                low = row
            if price - Decimal(str(low["price"])) >= step:
                direction, active = "up", row
                initial_turn = {**low, "kind":"bottom", "confirmed_at":row["date"]}
            elif Decimal(str(high["price"])) - price >= step:
                direction, active = "down", row
                initial_turn = {**high, "kind":"top", "confirmed_at":row["date"]}
            continue
        extreme = Decimal(str(active["price"]))
        if (direction == "up" and price >= extreme) or (direction == "down" and price <= extreme):
            active = row
        elif abs(price - extreme) >= step:
            turns.append({**active, "kind": "top" if direction == "up" else "bottom",
                          "confirmed_at": row["date"]})
            direction = "down" if direction == "up" else "up"
            active = row
    return {"direction": direction, "active": active, "initial_turn": initial_turn,
            "turns": turns, "reversal_points": points}


def reverse_comparison(price_distance: float, elapsed: int, prior_distance: float | None,
                       prior_elapsed: int | None, broken: bool) -> dict:
    return {"price_exceeded": None if prior_distance is None else price_distance > prior_distance,
            "time_exceeded": None if prior_elapsed is None else elapsed > prior_elapsed,
            "structure_broken": broken,
            "status": "insufficient_data" if prior_distance is None or prior_elapsed is None else "observed"}


def volume_observation(bars: list[dict], lookback: int = 3) -> dict:
    """GN-T18: known prior volume only; no fabricated accumulation label."""
    if lookback < 1:
        raise ValueError("量能窗口必须为正")
    if len(bars) <= lookback:
        return {"status": "insufficient_data", "ratio": None, "lookback": lookback}
    values = [row.get("volume") for row in bars[-lookback - 1:]]
    if any(v is None or not isfinite(v) or v < 0 for v in values):
        return {"status": "insufficient_data", "ratio": None, "lookback": lookback}
    baseline = sum(values[:-1]) / lookback
    return {"status": "observed" if baseline > 0 else "insufficient_data",
            "ratio": values[-1] / baseline if baseline > 0 else None, "lookback": lookback}


def angle_observations(bars: list[dict], index: int, known: int, price: float, rays: list[dict]) -> list[dict]:
    """GN-T08: report each ray independently, using its frozen slope."""
    rows = []
    for ray in rays:
        events = []
        slope = ray["slope"]
        for i in range(max(index + 1, known + 1), len(bars)):
            line = price + slope * (i - index)
            previous_line = price + slope * (i - index - 1)
            bar, prev = bars[i], bars[i - 1]
            touched = bar["low"] <= line <= bar["high"]
            if touched:
                events.append({"date": bar["date"], "kind": "touch", "price": line})
            if prev["close"] >= previous_line and bar["close"] < line:
                events.append({"date": bar["date"], "kind": "break_down", "price": line})
            elif prev["close"] <= previous_line and bar["close"] > line:
                events.append({"date": bar["date"], "kind": "break_up", "price": line})
        rows.append({"ratio": ray["ratio"], "price": ray["price"],
                     "position": "above" if bars[-1]["close"] > ray["price"] else
                                 "below" if bars[-1]["close"] < ray["price"] else "equal",
                     "events": events[-4:]})
    return rows


def reverse_swing_observation(bars: list[dict], swing: dict) -> dict:
    """GN-T15: compare the active reverse leg to the last same-direction completed leg."""
    turns = swing["turns"]
    active = swing["active_extreme"]
    direction = swing["direction"]
    if not active or not direction or len(turns) < 3:
        return {"status": "insufficient_data", "price_exceeded": None,
                "time_exceeded": None, "structure_broken": None}
    a, b, start = turns[-3:]
    expected = "top" if direction == "down" else "bottom"
    if a["kind"] != expected or start["kind"] != expected or b["kind"] == expected:
        return {"status": "insufficient_data", "price_exceeded": None,
                "time_exceeded": None, "structure_broken": None}
    positions = {row["date"]: i for i, row in enumerate(bars)}
    if any(positions[a["date"]] < positions[d] <= positions[active["date"]]
           for d in swing["ambiguous_dates"]):
        return {"status": "intrabar_order_unknown", "price_exceeded": None,
                "time_exceeded": None, "structure_broken": None}
    price_distance = abs(active["price"] - start["price"])
    elapsed = positions[active["date"]] - positions[start["date"]]
    prior_distance = abs(b["price"] - a["price"])
    prior_elapsed = positions[b["date"]] - positions[a["date"]]
    broken = active["price"] < b["price"] if direction == "down" else active["price"] > b["price"]
    return {**reverse_comparison(price_distance, elapsed, prior_distance, prior_elapsed, broken),
            "direction": direction, "price_distance": price_distance, "elapsed_bars": elapsed,
            "prior_distance": prior_distance, "prior_elapsed_bars": prior_elapsed,
            "start": start["date"], "reference_end": b["date"]}


def original_analysis(bars: list[dict], geometry: dict) -> dict:
    anchor = geometry["anchor"]
    known = anchor.get("confirmed_at") or anchor["date"]
    i = next(j for j, bar in enumerate(bars) if bar["date"] == known)
    index = next(j for j, bar in enumerate(bars) if bar["date"] == anchor["date"])
    box = geometry["box"]
    divisions = price_divisions(box["low"], box["high"]) if box["high"] > box["low"] else None
    # Fixed old anchor levels only. A current box has not existed historically.
    events = level_events(bars, [anchor["price"]], i)
    # This adapted chart's price unit is chosen/frozen after the chart starts.
    # Arithmetic replays of earlier legs cannot claim earlier availability.
    step_known_at = bars[-1]["date"] if anchor.get("mode") == "manual" else known
    point_chart = point_swing([{"date": b["date"], "price": b["close"]} for b in bars],
                              geometry["scale"] * 9)
    for turn in [point_chart["initial_turn"], *point_chart["turns"]]:
        if turn and turn["confirmed_at"] < step_known_at:
            turn["threshold_reached_at"] = turn["confirmed_at"]
            turn["confirmed_at"] = step_known_at
    point_chart["threshold_known_at"] = step_known_at
    return {"profile_id": PROFILE,
            "anniversaries": anniversaries(date.fromisoformat(anchor["date"])) if len(anchor["date"]) == 10 else [],
            "divisions": divisions, "anchor_events": events[-24:],
            "volume_observation": volume_observation(bars),
            "angle_observations": angle_observations(bars, index, i, anchor["price"], geometry["fan"]),
            # The cited chart ratios are source-backed; their transposition to
            # this instrument is a display comparison on a declared calibration.
            "historical_angles": [{**historical_angle(profile, anchor["price"], geometry["scale"],
                                  geometry["elapsed_bars"], anchor["direction"]),
                                  "scope":"historical_ratio_comparison",
                                  "calibration":geometry.get("scale_mode","unspecified")}
                                  for profile in ("m123:price_per_time=2/1", "m125:price_per_time=1/2")],
            "hex_ring_ends": [hex_ring_end(r) for r in range(12)],
            "source_unverified": ["commodities-1941-first-edition", "outer-calendar-ring", "hexagon-orientation"],
            "continuous_square_of_nine_profile": "modern-root-projection",
            "point_swing": point_chart,
            "point_swing_scope": "adapted_close_sequence_not_intraday_9_point_chart"}
