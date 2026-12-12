"""Python port of NexusHero/ElliotWaveAnalyzer 21173af:
WaveGuidelineScorer, WaveScoringOptions and ChannelProjector.
MIT; see licenses/nexushero-mit.txt. Calendar days are the time axis.
"""
from datetime import date, datetime, timedelta
from math import sqrt
from statistics import mean


def guideline_score(pattern: str, prices: list[float], days: list[int], child_kinds: list[str | None]) -> dict:
    """Rank hard-rule survivors, never turn a guideline into a hard rule."""
    motive = pattern in ("五浪推动", "失败五浪候选", "失败五浪", "倾斜三角")
    zigzag = pattern == "锯齿调整"
    flat = pattern in ("普通平台", "扩张平台", "顺势平台")
    triangle = pattern in ("收敛三角调整", "扩张三角调整")
    if not (((motive or triangle) and len(prices) == 6) or ((zigzag or flat) and len(prices) == 4)):
        return {}
    p = prices
    values = []

    def add(numerator, denominator, targets):
        if denominator:
            ratio = abs(numerator) / abs(denominator)
            values.append(max(0., 1 - min(abs(ratio - t) for t in targets) / .30))

    if motive:
        add(p[2]-p[1], p[1]-p[0], (.382, .5, .618))
        add(p[3]-p[2], p[1]-p[0], (1.618, 2., 2.618))
        add(p[4]-p[3], p[3]-p[2], (.236, .382, .5))
        add(p[5]-p[4], p[1]-p[0], (.618, 1.))
    elif zigzag or flat:
        add(p[2]-p[1], p[1]-p[0], (.382, .5, .618) if zigzag else (1.,))
        add(p[3]-p[2], p[1]-p[0], (1., 1.618))
    else:
        for i in (3, 4, 5):
            add(p[i]-p[i-1], p[i-2]-p[i-3], (.618,))
    durations = [max(1, b-a) for a, b in zip(days, days[1:])]
    components = {"fib": mean(values) if values else 0.,
                  "time": max(0., min(1., (30 - max(durations)/min(durations))/22))}
    weights = {"fib": .4, "time": .2}
    if motive:
        w1, w3 = abs(p[1]-p[0]), abs(p[3]-p[2])
        depth = min(1., abs(abs(p[2]-p[1])/w1 - abs(p[4]-p[3])/w3)/.3) if w1 and w3 else 0.
        k2, k4 = (child_kinds[1], child_kinds[3]) if len(child_kinds) >= 4 else (None, None)
        components["alternation"] = (1. if k2 != k4 else min(depth, .25)) if k2 and k4 else depth
        weights["alternation"] = .2
    if pattern in ("五浪推动", "失败五浪", "失败五浪候选"):
        x, y = days[1::2], p[1::2]
        dx, dy = [v-mean(x) for v in x], [v-mean(y) for v in y]
        vx, vy = sum(v*v for v in dx), sum(v*v for v in dy)
        components["channel"] = min(1., (sum(a*b for a,b in zip(dx,dy))/sqrt(vx*vy))**2) if vx and vy else 1.
        weights["channel"] = .2
    score = sum(weights[k]*v for k,v in components.items())/sum(weights.values())
    return {"score": round(score, 6), "components": components}


def project_channels(points: list[dict]) -> list[dict]:
    """Linear-price base 0–2 and acceleration 2–4 channels from the upstream projector."""
    if len(points) < 3:
        return []
    intraday = len(points[0]["date"]) > 10
    parse = datetime.fromisoformat if intraday else date.fromisoformat
    origin = parse(points[0]["date"])
    x = [(parse(p["date"])-origin).total_seconds()/60 if intraday else (parse(p["date"])-origin).days for p in points]
    y = [p["price"] for p in points]
    rows = []
    for kind, a, b, parallel in (("base", 0, 2, 1), ("acceleration", 2, 4, 3)):
        if b >= len(points) or x[b] == x[a]:
            continue
        slope = (y[b]-y[a])/(x[b]-x[a])
        intercept = y[a]-slope*x[a]
        other = y[parallel]-slope*x[parallel]
        at = x[b]+(x[b]-x[a])
        row = {"kind": kind, "origin": origin.isoformat(), "slope": slope, "time_unit": "calendar_minute" if intraday else "calendar_day",
               "baseline": intercept, "parallel": other,
               "target_date": None, "target_low": None, "target_high": None}
        if kind == "acceleration":
            row.update(target_date=(origin+(timedelta(minutes=at) if intraday else timedelta(days=at))).isoformat(),
                       target_low=min(intercept+slope*at, other+slope*at),
                       target_high=max(intercept+slope*at, other+slope*at))
        rows.append(row)
    return rows


def _throw_over_events(bars, positions, by_label, slope, other, known, end):
    """Event sequence of the fifth wave against one frozen channel line.

    Framework 4.2 / 5.3: a throw-over is recorded as the sequence
    touch -> beyond -> reentry against the SAME channel, frozen at the
    moment its anchors were all confirmed (`known`); the line is never
    refit afterwards and only bars after that moment are inspected, up
    to and including the fifth-wave endpoint bar.  The three events may
    independently be missing.  Going beyond and closing back inside on
    the very bar that first went beyond cannot be ordered without finer
    timing, so that reentry stays explicitly ambiguous instead of being
    asserted.  A close still outside the line is not a reentry.
    """
    start = by_label.get("0")
    if start is None or end["date"] not in positions:
        return None
    last = positions[end["date"]]
    if last <= known:
        return None
    direction = 1 if end["price"] > start["price"] else -1
    z = positions[other["date"]]

    def line_at(t):
        return other["price"] + slope * (t - z)

    events = []
    touch = beyond = reentry = None
    ambiguous = False
    for t in range(known + 1, last + 1):
        bar = bars[t]
        line = line_at(t)
        extreme = bar["high"] if direction > 0 else bar["low"]
        is_beyond = direction * (extreme - line) > 0
        straddles = bar["low"] <= line <= bar["high"]
        if touch is None and (straddles or is_beyond):
            touch = t
            events.append({"event": "touch", "index": t, "date": bar["date"],
                           "line": line, "extreme": extreme})
        if beyond is None and is_beyond:
            beyond = t
            events.append({"event": "beyond", "index": t, "date": bar["date"],
                           "line": line, "extreme": extreme})
        if beyond is not None and reentry is None:
            close = bar.get("close")
            if close is not None and direction * (close - line) <= 0:
                if t == beyond:
                    ambiguous = True
                    events.append({"event": "reentry", "index": t, "date": bar["date"],
                                   "line": line, "close": close,
                                   "status": "ambiguous_same_bar"})
                else:
                    reentry = t
                    events.append({"event": "reentry", "index": t, "date": bar["date"],
                                   "line": line, "close": close, "status": "confirmed"})
    if beyond is None:
        status = "touch_only" if touch is not None else "no_touch"
    elif reentry is not None:
        status = "throw_over_returned"
    elif ambiguous:
        status = "throw_over_reentry_ambiguous"
    else:
        status = "throw_over_open"
    return {"status": status, "events": events,
            "frozen_at": bars[known]["date"], "basis": "frozen_channel_event_sequence"}


def classic_channel_evidence(points, bars, positions=None):
    """Frost/Prechter channel, on an explicitly linear, equally spaced bar axis."""
    by_label = {p["label"]: p for p in points}
    if positions is None:
        positions = {b["date"]: i for i, b in enumerate(bars)}
    rows = []
    for kind, a, b, parallel, expected in (
        ("initial_1_3_through_2", "1", "3", "2", "4"),
        ("revised_2_4_through_3", "2", "4", "3", "5"),
        ("revised_2_4_through_1", "2", "4", "1", "5"),
    ):
        anchors = [by_label.get(k) for k in (a, b, parallel)]
        if any(p is None or p["date"] not in positions or p["confirmed_at"] not in positions for p in anchors):
            continue
        p, q, other = anchors
        x, y, z = (positions[r["date"]] for r in anchors)
        if x >= y:
            continue
        slope = (q["price"] - p["price"]) / (y - x)
        known = max(positions[r["confirmed_at"]] for r in anchors)
        end = by_label.get(expected)
        row = {"kind": kind, "source": "frost_prechter_channeling", "price_scale": "linear",
               "axis": "chart_bar", "known_at": bars[known]["date"], "slope": slope,
               "baseline_anchors": [p, q], "parallel_anchor": other, "target_wave": expected,
               "status": "endpoint_not_confirmed"}
        if end and end["date"] in positions and end["confirmed_at"] in positions:
            index = positions[end["date"]]
            value = other["price"] + slope * (index - z)
            bar = bars[index]
            if index <= known:
                status = "endpoint_before_channel_available"
            else:
                status = "touch" if bar["low"] <= value <= bar["high"] else "no_touch"
            row.update(status=status, endpoint_date=end["date"], endpoint_confirmed_at=end["confirmed_at"],
                       line_at_endpoint=value, endpoint_distance=end["price"] - value)
            if expected == "5":
                throw_over = _throw_over_events(bars, positions, by_label, slope, other, known, end)
                if throw_over is not None:
                    row["throw_over"] = throw_over
        rows.append(row)
    return rows
