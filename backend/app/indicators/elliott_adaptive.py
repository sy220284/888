"""Causal, opt-in research profile for parent-wave discovery, never a hard rule."""

from datetime import date
from itertools import pairwise, product
from math import isfinite, log, sqrt
from statistics import median

from app.indicators.elliott import confirmed_pivots
from app.indicators.theory_compute import price_axis

ROOT_FAMILIES = {"I": 15, "Z": 9}
TERMINAL_BACK = (0, 1, 2, 4, 7, 11, 16, 22, 29, 37)
SPAN_EXTRA = (0, 2, 4, 8, 12, 18, 24)
MODES = ("fixed", "volatility", "volatility_elasticity")
SHORT, LONG = 20, 80


def chart_input_error(bars):
    try:
        dates = [date.fromisoformat(b["date"]) for b in bars]
    except (KeyError, TypeError, ValueError):
        return "invalid_dates"
    if any(a >= b for a,b in pairwise(dates)):
        return "invalid_dates"
    try:
        for bar in bars:
            o, h, lo, c = (bar[k] for k in ("open", "high", "low", "close"))
            if not all(isfinite(p) and p > 0 for p in (o, h, lo, c)) or not lo <= min(o,c) <= max(o,c) <= h:
                return "invalid_ohlc"
    except (KeyError, TypeError, ValueError):
        return "invalid_ohlc"
    return None


def adaptive_profile(bars, *, coverage_verified=True):
    """Measure completed bars only; never guess the cause of a data break."""
    receipt = {"known_from": bars[-1].get("date") if bars else None}

    def fallback(reason):
        return {**receipt, "status": "fixed_fallback", "reason": reason}

    invalid = chart_input_error(bars)
    if invalid is not None:
        return fallback(invalid)
    if not coverage_verified:
        return fallback("unverified_coverage")
    if len(bars) <= LONG:
        return fallback("insufficient_history")
    tail = bars[-LONG-1:]
    values = [[bar[name] for name in ("open", "high", "low", "close")] for bar in tail]
    latest = tail[-SHORT:]
    volumes = [b.get("volume") for b in latest]
    reported = [v for v in volumes if isinstance(v, (float, int)) and isfinite(v) and v >= 0]
    if len(reported) < SHORT * 4 // 5:
        return fallback("unverified_volume")
    if (sum(b["high"] == b["low"] for b in latest) >= SHORT // 5
            or sum(v == 0 for v in reported) >= SHORT // 5):
        return fallback("sparse_trading")

    ranges = [max(hi-lo, abs(hi-prev), abs(lo-prev))/prev for (_, _, _, prev), (_, hi, lo, _) in pairwise(values)]
    typical = median(ranges)
    if typical <= 0:
        return fallback("flat_history")
    changes = [log(y[3]/x[3]) for x, y in pairwise(values)]
    if any(abs(delta) > max(.12, 12*typical) for delta in changes[-5:]):
        return fallback("structural_jump")
    current = median(ranges[-SHORT:])

    def direction_efficiency(returns):
        path = sum(map(abs, returns))
        return abs(sum(returns))/path if path else 0.0

    short_efficiency = direction_efficiency(changes[-SHORT:])
    long_efficiency = direction_efficiency(changes[-2*SHORT:])
    increments = [n for n in changes[-SHORT:] if n]
    persistence = (sum(a*b > 0 for a,b in pairwise(increments))/(len(increments)-1)
                   if len(increments) > 1 else 0.0)
    return {**receipt, "status": "eligible", "typical_range": typical, "recent_range": current,
            "range_regime": min(1.65, max(.65, current/typical)),
            "efficiency": (.55*short_efficiency + .45*long_efficiency),
            "persistence": persistence}


def discovery_queue(bars, mode, *, coverage_verified=True, pivot_limit=45, max_jobs=48):
    """Rank the same exact root candidates under a fixed maximum job count."""
    if mode not in MODES or pivot_limit < 4 or max_jobs < 1:
        raise ValueError("invalid discovery queue configuration")
    profile = adaptive_profile(bars, coverage_verified=coverage_verified)
    if profile.get("reason") in ("invalid_ohlc", "invalid_dates"):
        return [], profile
    pivots = confirmed_pivots(bars, 1)[-pivot_limit:]
    queue = []
    for delta, rank, family in product(SPAN_EXTRA, TERMINAL_BACK, ROOT_FAMILIES):
        end = len(pivots)-1-rank
        start = end-ROOT_FAMILIES[family]-delta
        if start >= 0:
            queue.append((family, pivots[start], pivots[end]))

    if mode == "fixed" or profile["status"] != "eligible":
        return queue[:max_jobs], profile

    axis = price_axis(bars)
    scale = profile["typical_range"]*profile["range_regime"]
    # Continuity complements magnitude. If two investments have the
    # same range, require stronger prominence in the choppier path.
    elastic = mode == "volatility_elasticity"
    noise = (1 - (.75*profile["efficiency"] + .25*profile["persistence"])) if elastic else 0

    def rank(item):
        index, (_, start, end) = item
        duration = end.index-start.index
        low, high = axis.interval(start.index, end.index)
        prominence = log(high/low)/max(1e-9, scale*sqrt(duration)) if low > 0 else 0
        floor = 1.0 + .9*noise
        penalty = max(0.0, (floor-prominence)/floor)
        # Never remove a candidate on the strength of a profile alone.
        # Preserve the fixed queue's deterministic order when scores tie.
        return penalty + index/max(1,len(queue))*.7, index

    queue = [job for _,job in sorted(enumerate(queue), key=rank)]
    return queue[:max_jobs], profile
