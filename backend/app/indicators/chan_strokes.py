"""The September 18, 2007 new-stroke profile from the Chan lesson addendum."""

from typing import Literal

from chan import (
    BAR_KEYS,
    BI,
    analyze_bars,
    chan_fx_bi,
    find_bis,
    find_fxs,
    remove_includes,
    validate_bars,
)
from chan.analysis import AnalysisResult
from chan.bi import _touch_ma5
from chan.bc import find_pan_bc, find_trend_bc, macd_series
from chan.bs import find_buy_points, find_sell_points
from chan.xd import find_xds
from chan.zs import classify_trend, find_zs

BiStandard = Literal["81", "106", "2007-09-18"]


def stroke_structure(raw, standard: BiStandard, *, groups=None, fractals=None, ma5=None):
    if groups is None and standard != "2007-09-18":
        return chan_fx_bi(raw, standard=standard)
    if groups is None:
        groups = remove_includes(raw)
    if fractals is None:
        fractals = find_fxs(groups)
    if standard != "2007-09-18":
        return groups, fractals, find_bis(groups, fractals, standard=standard, ma5=ma5)

    strokes = []
    last = None
    for current in fractals:
        last = advance_stroke(raw, standard, groups, ma5, strokes, last, current)
    return groups, fractals, strokes


def advance_stroke(raw, standard, groups, ma5, strokes, last, current):
    """Reversible transition of the pinned 1.2.6 find_bis state.

    Replace, rather than mutate, a trailing BI so a prior observation can be
    restored exactly. 81/106 full construction still uses upstream find_bis
    as an independent prefix oracle; the new-stroke profile shares this rule.
    """
    if last is None:
        return current
    if current.kind == last.kind:
        further = current.value > last.value if current.kind == "top" else current.value < last.value
        if further:
            if strokes and strokes[-1].fx_b is last:
                previous = strokes[-1]
                strokes[-1] = BI(previous.direction, previous.fx_a, current,
                                 previous.start_index, current.bar_index)
            return current
        return last
    start, end = last.bar_index, current.bar_index
    direction = "up" if current.kind == "top" else "down"
    if end - start < (4 if standard == "81" else 3):
        return last
    if not (current.value > last.value if direction == "up" else current.value < last.value):
        return last
    if standard == "106":
        if start < 1 or end + 1 >= len(groups) or not _touch_ma5(groups, ma5, start, end, direction):
            return last
    elif standard == "2007-09-18":
        # Several raw candles may own the same merged extreme. A strict
        # stroke is valid only if every possible pair leaves three raw bars
        # between the endpoints. A single earliest→earliest choice can admit
        # a stroke whose actual source interval is too short.
        def matching_sources(fractal):
            column = "high" if fractal.kind == "top" else "low"
            return (i for i in groups[fractal.bar_index].elements if raw[i][column] == fractal.value)

        if min(matching_sources(current)) - max(matching_sources(last)) < 4:
            return last
    strokes.append(BI(direction, last, current, start, end))
    return current


def analyze_chan_profile(bars, bi_standard: BiStandard):
    """Use the same pinned downstream analyzers for every stroke profile."""
    if bi_standard != "2007-09-18":
        return analyze_bars(bars, bi_standard=bi_standard)
    validate_bars(bars)
    raw = [{key: bar[key] if key == "dt" else float(bar[key]) for key in BAR_KEYS} for bar in bars]
    groups, fractals, strokes = stroke_structure(raw, bi_standard)
    segments = find_xds(strokes)
    stroke_centers = find_zs(strokes)
    dif, dea, hist = macd_series(raw)
    trend = find_trend_bc(strokes, stroke_centers, raw, hist=hist)
    return AnalysisResult(
        as_of=raw[-1]["dt"] if raw else None, new_bars=groups, fxs=fractals, bis=strokes, xds=segments,
        bi_zss=stroke_centers, xd_zss=find_zs(segments), bi_trends=classify_trend(stroke_centers),
        trend_bc=trend, pan_bc=find_pan_bc(strokes, stroke_centers, raw, hist=hist),
        buy_points=find_buy_points(strokes, stroke_centers, trend),
        sell_points=find_sell_points(strokes, stroke_centers, trend), dif=dif, dea=dea, hist=hist,
    )


def chan_pen_tail(bars, standard: BiStandard):
    """Chart-scale tail state needs no segments, MACD or buy/sell analysis."""
    from app.indicators.chan_context import pen_tail_state

    validate_bars(bars)
    groups, fractals, pens = stroke_structure(bars, standard)
    return pen_tail_state(groups, fractals, pens)
