"""Gann geometry with explicit price units, bar counts and calendar axes."""

from collections.abc import Sequence
from datetime import date, timedelta
from math import sqrt

RATIOS = ((1, 8), (1, 4), (1, 3), (1, 2), (1, 1), (2, 1), (3, 1), (4, 1), (8, 1))
ANGLES = (45, 90, 135, 180, 225, 270, 315, 360)
CYCLES = (7, 14, 21, 28, 30, 45, 60, 90, 120, 144, 180, 270, 360)


def gann_geometry(
    bars: Sequence[dict], index: int, price: float, direction: int, scale: float,
    sessions: Sequence[date] = (),
) -> dict:
    anchor = date.fromisoformat(bars[index]["date"])
    latest = date.fromisoformat(bars[-1]["date"])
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
    future_sessions = [session for session in sessions if session > anchor] if anchor in sessions else []
    windows = [
        {"count": count, "calendar_date": (anchor + timedelta(days=count)).isoformat(),
         "bar_date": bars[index + count]["date"] if index + count < len(bars) else None,
         "session_date": future_sessions[count - 1].isoformat() if len(future_sessions) >= count else None}
        for count in CYCLES
    ]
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
                near_levels.append({"angle": row["angle"], "side": side, "price": value})
    days = [
        {"axis": key, "date": window[key], "count": window["count"]}
        for window in windows for key in ("calendar_date", "bar_date", "session_date")
        if window[key] and abs((date.fromisoformat(window[key]) - latest).days) <= 2
    ]
    return {
        "anchor": {"date": anchor.isoformat(), "price": price, "direction": direction},
        "scale": scale, "elapsed_bars": elapsed, "square_of_nine": wheel, "fan": line_values,
        "time_windows": windows, "range_divisions": divisions,
        "box": {"start": anchor.isoformat(), "end": latest.isoformat(), "low": swing_low, "high": swing_high,
                "time_divisions": [
                    {"ratio": step / 8, "date": bars[index + round(elapsed * step / 8)]["date"]}
                    for step in range(9)
                ]},
        "price_time_square": {"price": price + direction * elapsed * scale,
                              "elapsed_bars": elapsed, "units_moved": (close - price) / scale},
        "confluence": {"price_hits": near_levels, "time_hits": days, "tolerance_pct": 1,
                       "active": bool(near_levels and days)},
    }
