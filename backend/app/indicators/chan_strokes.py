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
    if not fractals:
        return groups, fractals, strokes

    # At equal prices use the earliest original extremum. For a later end,
    # this also prevents a repeated price from inventing extra separation.
    def source_index(fractal):
        column = "high" if fractal.kind == "top" else "low"
        return next(i for i in groups[fractal.bar_index].elements if raw[i][column] == fractal.value)

    last = fractals[0]
    for current in fractals[1:]:
        if current.kind == last.kind:
            further = current.value > last.value if current.kind == "top" else current.value < last.value
            if further:
                if strokes:
                    previous = strokes[-1]
                    strokes[-1] = BI(previous.direction, previous.fx_a, current,
                                     previous.start_index, current.bar_index)
                last = current
            continue
        # The two triples need disjoint merged bars. Three intervening raw
        # bars are counted from the price extrema, not from merged labels.
        if current.bar_index - last.bar_index < 3 or source_index(current) - source_index(last) < 4:
            continue
        direction = "up" if current.kind == "top" else "down"
        if (current.value > last.value if direction == "up" else current.value < last.value):
            strokes.append(BI(direction, last, current, last.bar_index, current.bar_index))
            last = current
    return groups, fractals, strokes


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
