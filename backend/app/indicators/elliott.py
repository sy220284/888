"""Rule-based Elliott scenario enumeration over confirmed OHLC extrema."""

from collections.abc import Iterator, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise, product
from hashlib import sha256
import json
from math import exp, log

from app.indicators.elliott_active import active_projection, fibonacci_time_windows, projection_axis
from app.indicators.elliott_degree import describe_degree
from app.indicators.elliott_governance import govern_scenarios, projection_coverage
from app.indicators.elliott_grammar import (
    WaveProofGraph,
    allowed_parent,
    axis_geometry_inputs,
    flat_b_deep_enough,
    geometry_inputs,
    geometry_prepared,
    parse_wave_grammar,
    projected_wave5_respects_wave3,
    swing_price_pair,
)
from app.indicators.elliott_guidelines import (
    classic_channel_evidence,
    guideline_score,
    project_channels,
)
from app.indicators.elliott_paths import leg_envelope_holds, reachable_paths
from app.indicators.theory_compute import price_axis
from app.indicators.theory_search_budget import SearchBudget
from app.indicators.wavecycle_targets import calculate


@dataclass(frozen=True)
class Pivot:
    index: int
    price: float
    high: bool
    confirmed_at: int


class WaveSwingLattice:
    """One causal multi-scale Zigzag lattice for discovery and grammar proof.

    A scale is a confirmation radius, not a price-percentage filter. Retain
    raw extrema as well as alternating swings: exact endpoint and compound
    searches must never be restricted to the coarse discovery path.
    """
    def __init__(self, axis, bars):
        self.axis = axis
        self.bars = bars
        self._events = {}
        self._swings = {}

    def events(self, radius):
        if radius not in self._events:
            self._events[radius] = tuple(
                Pivot(int(i), self.bars[int(i)]["high" if top else "low"],
                      bool(top), int(i) + radius)
                for i, top in self.axis.pivots(radius)
            )
        return self._events[radius]

    def swings(self, radius):
        if radius not in self._swings:
            self._swings[radius] = tuple(consolidate_pivots(iter(self.events(radius))))
        return self._swings[radius]


def swing_lattice(bars):
    axis = price_axis(bars)
    # An axis owns immutable prices. No mutable lattice is shared between
    # observations, and callers only receive immutable pivot tuples.
    if axis.wave_lattice is None:
        axis.wave_lattice = WaveSwingLattice(axis, bars)
    return axis.wave_lattice


def pivot_events(bars: Sequence[dict], radius: int) -> Iterator[Pivot]:
    """Yield each confirmed extremum before same-side consolidation."""
    return iter(swing_lattice(bars).events(radius))


def confirmed_pivots(bars: Sequence[dict], radius: int) -> list[Pivot]:
    return list(swing_lattice(bars).swings(radius))


def endpoint_pivot_query(bars, events, *, proof_graph=None):
    """Reuse raw events and exact endpoint lookups for queries on this chart."""
    def date_label(value):
        return value.isoformat() if hasattr(value, "isoformat") else value

    return {"confirmed_lattice": (), "confirmed_events": events,
            "proof_graph": proof_graph if proof_graph is not None else WaveProofGraph(bars),
            "event_coordinates": {(date_label(bars[p.index]["date"]), p.price): p for p in events},
            "event_indices": [p.index for p in events]}


def consolidate_pivots(events: Iterator[Pivot]) -> list[Pivot]:
    result: list[Pivot] = []
    for pivot in events:
        top = pivot.high
        if result and result[-1].high == top:
            if (top and pivot.price > result[-1].price) or (not top and pivot.price < result[-1].price):
                result[-1] = pivot
        else:
            result.append(pivot)
    return result


@dataclass(frozen=True)
class Shape:
    name: str
    labels: tuple[str, ...]
    invalidation: float | None = None
    developing: bool = False
    review_only: bool = False


def _shape(points: Sequence[Pivot], bars: Sequence[dict] | None = None, *,
           include_review: bool = False) -> list[Shape]:
    """Enumerate display candidates under the recursive parser's price rules."""
    if len(points) < 3 or any(a.high == b.high for a, b in pairwise(points)):
        return []
    direction = 1 if points[1].high else -1
    prices = [p.price for p in points]
    oriented = [price * direction for price in prices]
    if any((right - left) * (-1 if i % 2 else 1) <= 0
           for i, (left, right) in enumerate(pairwise(oriented))):
        return []
    a, b, c, *tail = oriented
    prepared = None

    def check(kind):
        nonlocal prepared
        if prepared is None:
            extrema = None
            if bars is not None:
                axis = price_axis(bars)
                extrema = []
                for left, right in pairwise(points):
                    if right.index-left.index <= 1:
                        extrema.append((min(left.price,right.price),max(left.price,right.price)))
                    else:
                        low, high = axis.interval(left.index+1,right.index-1)
                        extrema.append((min(left.price,right.price,low),max(left.price,right.price,high)))
                prepared = axis_geometry_inputs(axis, prices, [p.index for p in points], extrema)
            else:
                prepared = geometry_inputs(prices, [p.index for p in points])
        return geometry_prepared(kind, prepared)

    def retracement_holds(leg, boundary):
        left, right = points[leg - 1:leg + 1]
        if right.price * direction <= boundary:
            return False
        if bars is None or right.index - left.index <= 1:
            return True
        lo, hi = price_axis(bars).interval(left.index + 1, right.index - 1)
        return (lo if direction == 1 else -hi) > boundary

    labels = ("0", "1", "2", "3", "4", "5")
    if len(points) == 3:
        return [Shape("推动浪进行中", labels[:3], prices[0], True)] if retracement_holds(2, a) else []
    d = tail[0]
    if len(points) == 4:
        shapes = []
        if check("Z")["status"] == "geometry_pass":
            shapes.append(Shape("锯齿调整", ("0", "A", "B", "C")))
        flat = check("F")
        name = {"expanded": "扩张平台", "regular": "普通平台"}.get(flat.get("subtype"))
        if flat["status"] == "geometry_pass" and name:
            shapes.append(Shape(name, ("0", "A", "B", "C")))
        if include_review and flat["status"] == "review_only" and flat["subtype"] == "running":
            shapes.append(Shape("顺势平台", ("0", "A", "B", "C"), review_only=True))
        if d > b and retracement_holds(2, a):
            shapes.append(Shape("推动浪进行中", labels[:4], prices[0], True))
        return shapes
    if len(points) == 5:
        if d > b and retracement_holds(2, a) and retracement_holds(4, max(b, c)):
            return [Shape("推动浪进行中", labels[:5], prices[1], True)]
        return []
    shapes = []
    impulse = check("I")
    if impulse["status"] == "geometry_pass":
        name = "五浪推动" if impulse["subtype"] == "regular" else "失败五浪候选"
        shapes.append(Shape(name, labels, prices[0]))
    if any(check(kind)["status"] == "geometry_pass" for kind in ("L", "E")):
        shapes.append(Shape("倾斜三角", labels, prices[0]))
    triangle = check("T")
    if triangle["status"] == "geometry_pass":
        name = "扩张三角调整" if triangle["subtype"] == "expanding" else "收敛三角调整"
        shapes.append(Shape(name, ("0", "A", "B", "C", "D", "E")))
    return shapes


def _correction_chain(points: Sequence[Pivot], bars: Sequence[dict] | None = None) -> Shape | None:
    """Join three-leg corrections using explicit connector legs."""
    direction = points[1].high
    for count in (2, 3):
        for sizes in product((4, 6), repeat=count):
            if sum(sizes) != len(points) or 6 in sizes[:-1]:
                continue
            offset = 0
            labels = ["0"]
            for i, size in enumerate(sizes):
                part = points[offset:offset + size]
                correction = ("0", "A", "B", "C") if size == 4 else ("0", "A", "B", "C", "D", "E")
                if part[1].high != direction or not any(s.labels == correction for s in _shape(part, bars)):
                    break
                name = ("W", "Y", "Z")[i]
                labels.extend(f"{name}{letter.lower()}" for letter in correction[1:-1])
                labels.append(name)
                offset += size
                if i < count - 1:
                    labels.append("X" if i == 0 else "XX")
            else:
                return Shape("双重组合调整" if count == 2 else "三重组合调整", tuple(labels))
    return None


def _targets(points: Sequence[Pivot], shape: Shape) -> list[dict]:
    if not shape.developing:
        return []
    direction = "up" if points[1].high else "down"
    ratios = (0.236, 0.382, 0.5) if len(points) == 4 else (
        (1., 1.618, 2.618) if len(points) == 3 else (0.618, 1., 1.618)
    )
    if len(points) == 4:
        direction = "down" if direction == "up" else "up"
    result = calculate(points[0].price, points[1].price, "projection", ratios,
                       points[-1].price, direction)
    targets = [row for row in result["values"] if row["price"] > 0]
    if len(points) == 5:
        prices = [p.price for p in points]
        targets = [row for row in targets if projected_wave5_respects_wave3([*prices, row["price"]])]
    return targets


def _extension(points: Sequence[Pivot]) -> int | None:
    # Port of SmarterSystems/ElliottWavesEngine WaveMath.DetectExtension (MIT).
    # This is an amplitude guideline; the child wave still needs structural evidence.
    lengths = {}
    for i in (1, 3, 5):
        high, low = swing_price_pair(points[i - 1].price, points[i].price)
        lengths[i] = log(high) - log(low)
    leg = max(lengths, key=lengths.__getitem__)
    return leg if lengths[leg] >= 1.618 * max(v for i, v in lengths.items() if i != leg) else None


def _extension_evidence(record: dict) -> dict | None:
    """Promote an amplitude extension candidate only with subdivision proof.

    The framework forbids manufacturing an extension from a fixed length
    multiple alone: the candidate leg must also carry a confirmed motive
    subdivision.  Unproven candidates stay visible but explicitly
    unverified, and governance counts them as a research mark.
    """
    leg = record.get("extension_leg")
    if leg is None:
        return None
    prices = [point["price"] for point in record["points"]]
    lengths = {}
    for i in (1, 3, 5):
        high, low = swing_price_pair(prices[i - 1], prices[i])
        lengths[i] = log(high) - log(low)
    ratio = lengths[leg] / max(v for i, v in lengths.items() if i != leg)
    row = next((row for row in record.get("subdivision", ()) if row["leg"] == str(leg)), None)
    confirmed = (row is not None and row["status"] == "细分符合"
                 and row.get("pattern") in ("五浪推动", "领先倾斜三角", "终结倾斜三角"))
    return {"leg": leg, "amplitude_ratio": round(ratio, 6),
            "basis": "subdivision_confirmed" if confirmed else "amplitude_only",
            "status": "confirmed" if confirmed else "unverified_no_subdivision_evidence"}


def _double_retracement_evidence(record: dict, points: Sequence[Pivot],
                                 bars: Sequence[dict]) -> dict | None:
    """Track the double retracement that may follow an extended fifth wave.

    Elliott (1938 ch. V; 1946 ch. VI, fig. 48) singles out the correction
    after a final-wave extension: price first retraces back to near the
    start of the extension, passing once through the price region the
    extension covered; an intervening counter-move re-enters that region;
    then price passes through the extension origin a second time, the
    three legs forming the A/B/C of the correction.  Framework 3.1 lists
    this as a sourced scenario annotation to be tracked -- extension
    degree, origin, first-pass direction, second pass, whether A/B/C has
    formed -- never as a promise that it must occur, so this is evidence
    only: it neither confirms nor rejects any scenario (rulebook
    EW-DOUBLE-RETRACE, guideline kind).

    Only a subdivision-confirmed fifth-wave extension earns the tracker
    (the same promotion rule as `_extension_evidence`); an amplitude-only
    candidate has no confirmed extension whose origin could be passed
    twice.  The scan is a linear pass over the bars after the impulse's
    last pivot, in the impulse's own window: a pass is a bar trading
    at-or-through the extension origin against the impulse direction, a
    leg ends when a close crosses back through the origin the other way,
    and each leg reports its extreme as of its end (or the window end).
    If the first pass and the bounce begin on the same bar, their
    intrabar order is unknowable at this resolution and the bounce is
    flagged `same_bar` instead of being silently asserted.
    """
    extension = record.get("extension") or {}
    if (record.get("pattern") != "五浪推动" or len(points) != 6
            or extension.get("leg") != 5
            or extension.get("basis") != "subdivision_confirmed"):
        return None
    end = points[-1].index
    if end + 1 >= len(bars):
        return None
    up = points[1].high
    sign = 1 if up else -1
    origin = points[4].price

    def adverse(bar):
        return bar["low"] if up else bar["high"]

    def favourable(bar):
        return bar["high"] if up else bar["low"]

    def reached(price):
        return sign * (price - origin) <= 0

    first_pass = bounce = second_pass = None
    bounce_same_bar = False
    first_reach = None
    adverse_extreme = None
    favourable_extreme = None
    phase = "first"
    for t in range(end + 1, len(bars)):
        bar = bars[t]
        adv, fav = adverse(bar), favourable(bar)
        if phase != "bounce" and (adverse_extreme is None
                                  or sign * (adv - adverse_extreme[0]) < 0):
            adverse_extreme = (adv, t)
        if phase == "first":
            if first_reach is None and reached(adv):
                first_reach = t
            if (adverse_extreme is not None and reached(adverse_extreme[0])
                    and sign * (bar["close"] - origin) > 0):
                first_pass = adverse_extreme
                bounce_same_bar = t == first_reach
                phase = "bounce"
                favourable_extreme = (fav, t)
        elif phase == "bounce":
            if sign * (fav - favourable_extreme[0]) > 0:
                favourable_extreme = (fav, t)
            if sign * (bar["close"] - origin) < 0:
                bounce = favourable_extreme
                phase = "second"
                adverse_extreme = (adv, t)
        elif reached(adverse_extreme[0]) and sign * (bar["close"] - origin) > 0:
            second_pass = adverse_extreme
            break
    if phase == "first" and adverse_extreme is not None and reached(adverse_extreme[0]):
        first_pass = adverse_extreme
    if phase == "bounce":
        bounce = favourable_extreme
    if phase == "second" and adverse_extreme is not None and reached(adverse_extreme[0]):
        second_pass = adverse_extreme

    def leg(extreme, direction):
        if extreme is None:
            return None
        price, t = extreme
        return {"direction": direction, "extreme_price": price, "date": bars[t]["date"]}

    adverse_word = "down" if up else "up"
    bounce_row = leg(bounce, "up" if up else "down")
    if bounce_row is not None:
        bounce_row["same_bar"] = bounce_same_bar
    status = ("double_retracement" if second_pass is not None else
              "first_pass" if first_pass is not None else "no_pass")
    return {
        "extension_leg": 5,
        "degree": record.get("wave_degree"),
        "extension_start": {"date": bars[points[4].index]["date"], "price": origin},
        "extension_extreme": {"date": bars[points[5].index]["date"],
                              "price": points[5].price},
        "first_pass": leg(first_pass, adverse_word),
        "bounce": bounce_row,
        "second_pass": leg(second_pass, adverse_word),
        "abc_formed": bool(first_pass and bounce and second_pass),
        "status": status,
        "basis": "extended_fifth_subdivision_confirmed",
    }


def _wave3_extension_amplitude(points: Sequence[Pivot]) -> tuple[float, float] | None:
    """Log lengths (wave 1, wave 3) when wave 3 is an extension candidate.

    A developing impulse has no fifth wave yet, so the completed-record
    amplitude test (longest of 1/3/5 at 1.618x) reduces to wave 3
    against wave 1.  Returns None when wave 3 is not a candidate.
    """
    lengths = {}
    for i in (1, 3):
        high, low = swing_price_pair(points[i - 1].price, points[i].price)
        lengths[i] = log(high) - log(low)
    if lengths[1] <= 0 or lengths[3] < 1.618 * lengths[1]:
        return None
    return lengths[1], lengths[3]


def _active_extension_targets(points: Sequence[Pivot], subdivision_rows: list[dict],
                              bars: Sequence[dict], post_bars: Sequence[dict] = ()) -> dict:
    """Extension-aware wave-5 targets for a developing impulse.

    Frost & Prechter: when wave 3 is extended, wave 5 most often ends
    near equality with wave 1, with 0.618 of wave 1 the shorter
    alternative.  Those relationships are earned only when the wave-3
    extension is confirmed by the leg's own motive subdivision (the
    same promotion rule as `_extension_evidence`); an amplitude-only
    candidate gets the evidence row but NO targets.  Confirmed targets
    are an additional, explicitly labelled basis alongside the generic
    developing-wave targets, measured in the shared log metric from
    the wave-4 endpoint, filtered by the wave-3 invalidation geometry
    and by prices already reached after the last confirmed pivot.
    """
    leg1, leg3 = _wave3_extension_amplitude(points)
    row = next((r for r in subdivision_rows if r["leg"] == "3"), None)
    confirmed = (row is not None and row["status"] == "细分符合"
                 and row.get("pattern") in ("五浪推动", "领先倾斜三角", "终结倾斜三角"))
    evidence = {"leg": 3, "amplitude_ratio": round(leg3 / leg1, 6),
                "basis": "subdivision_confirmed" if confirmed else "amplitude_only",
                "status": "confirmed" if confirmed else "unverified_no_subdivision_evidence"}
    targets = []
    if confirmed:
        up = points[1].high
        sign = 1 if up else -1
        anchor = points[-1].price
        prices = [p.price for p in points]
        observed = [*bars[points[-1].index + 1:], *post_bars]
        close = (post_bars[-1] if post_bars else bars[-1])["close"]
        reached = (max([close, *(bar["high"] for bar in observed)]) if up
                   else min([close, *(bar["low"] for bar in observed)]))
        for ratio, relation in ((0.618, "wave5_0.618_of_wave1"),
                                (1.0, "wave5_equality_with_wave1")):
            price = anchor * exp(sign * ratio * leg1)
            if price <= 0 or sign * (price - reached) <= 0:
                continue
            if not projected_wave5_respects_wave3([*prices, price]):
                continue
            targets.append({"price": price, "ratio": ratio, "relation": relation,
                            "basis": "extended_wave3_subdivision_confirmed",
                            "extension_leg": 3, "scale": "log"})
        targets.sort(key=lambda row: abs(row["price"] - anchor))
    return {"evidence": evidence, "targets": targets}


def _record(points: Sequence[Pivot], shape: Shape, bars: Sequence[dict], radius: int) -> dict:
    labels = shape.labels
    start = points[0].index
    end = points[-1].index
    magnitude = abs(max(p.price for p in points) - min(p.price for p in points))
    scale = max(p.price for p in points)
    targets = _targets(points, shape)
    invalid = shape.invalidation
    if shape.developing and invalid is not None:
        upwards = points[1].high
        since = bars[end + 1:]
        if any((bar["low"] <= invalid if upwards else bar["high"] >= invalid) for bar in since):
            return {}
    confirmation = max(p.confirmed_at for p in points)
    score = 2 * end / len(bars) + magnitude / scale + (0 if shape.developing else 0.25)
    return {
        "pattern": shape.name, "radius": radius,
        "status": "仅供复核" if shape.review_only else "形成中" if shape.developing else "价格形态候选",
        "span": {"bars": end - start, "pivot_radius": radius},
        "direction": "上行" if points[1].high else "下行",
        "as_of": bars[confirmation]["date"], "score": round(score, 6),
        "invalidation": invalid, "targets": targets,
        "active_leg": str(len(points)) if shape.developing else None,
        "developing": shape.developing,
        "extension_leg": _extension(points) if shape.name == "五浪推动" else None,
        "points": [
            {"date": bars[p.index]["date"], "price": p.price, "label": label,
             "confirmed_at": bars[p.confirmed_at]["date"]}
            for p, label in zip(points, labels, strict=True)
        ],
    }


_SUBDIVISIONS = {
    "五浪推动": (5, 3, 5, 3, 5), "失败五浪候选": (5, 3, 5, 3, 5), "锯齿调整": (5, 3, 5),
    "普通平台": (3, 3, 5), "扩张平台": (3, 3, 5),
    "收敛三角调整": (3, 3, 3, 3, 3), "扩张三角调整": (3, 3, 3, 3, 3),
}


def _child_pattern(path: Sequence[Pivot], count: int, diagonal: str | None = None, bars: Sequence[dict] | None = None) -> Shape | None:
    expected_labels = ("0", "1", "2", "3", "4", "5") if count == 5 else ("0", "A", "B", "C")
    for shape in _shape(path, bars):
        if shape.labels != expected_labels or shape.developing or shape.name == "失败五浪候选":
            continue
        if shape.name == "倾斜三角":
            if diagonal:
                return Shape(diagonal, shape.labels, shape.invalidation)
            continue
        return shape
    return None


def _child_path(start: Pivot, end: Pivot, fine: Sequence[Pivot], count: int, diagonal: str | None = None, bars: Sequence[dict] | None = None, *,
                budget: SearchBudget | None = None):
    if budget is None:
        budget = SearchBudget(60_000)
    interval = [pivot for pivot in fine if start.index < pivot.index < end.index]
    nodes = [start, *interval, end]
    # Keep the logical budget of the exhaustive reference, including rejected
    # edges. The DP can skip impossible edges without changing which scenario
    # gets a finite search budget or how exhaustion is reported.
    edge_cost = len(nodes) * (len(nodes) - 1) // 2
    if edge_cost > budget.remaining:
        budget.record(budget.remaining, exhausted=True)
        return None, None, len(interval) + 1, True
    budget.record(edge_cost)
    for path in reachable_paths(nodes, count):
        if not budget.charge():
            return None, None, len(interval) + 1, True
        shape = _child_pattern(path, count, diagonal, bars)
        if shape is not None:
            return path, shape, len(interval) + 1, False
    return None, None, len(interval) + 1, False


def _subdivision_proof_key(left, right, fine, radius, count, diagonal, bars):
    """Exact interval identity, independent of absolute rolling-window offsets."""
    axis = price_axis(bars)
    def relative(p):
        return (p.index-left.index, p.price, p.high, p.confirmed_at-left.index)
    pivots = [relative(left), *(relative(p) for p in fine if left.index < p.index < right.index),
              relative(right)]
    key = sha256(json.dumps([radius, count, diagonal, axis.decimal_scale, pivots],
                           separators=(",", ":"), allow_nan=False).encode())
    key.update(axis.high[left.index:right.index+1].tobytes())
    key.update(axis.low[left.index:right.index+1].tobytes())
    return key.hexdigest()


def _encode_subdivision_proof(cost, child, shape, visible, base):
    return [cost, None if child is None else
            [[p.index-base, p.price, p.high, p.confirmed_at-base] for p in child],
            None if shape is None else [shape.name, list(shape.labels), shape.invalidation, shape.developing],
            visible]


def _decode_subdivision_proof(proof, base):
    cost, points, shape, visible = proof
    child = None if points is None else [Pivot(i+base, p, high, confirmed+base)
                                        for i,p,high,confirmed in points]
    kind = None if shape is None else Shape(shape[0], tuple(shape[1]), shape[2], shape[3])
    return cost, child, kind, visible


def _subdivision(pattern: str, points: Sequence[Pivot], labels: Sequence[str], bars: Sequence[dict],
                 radius: int, fine_by_radius: dict[int, Sequence[Pivot]], *,
                 budget: SearchBudget | None = None, memo=None, observed_prefix=False, proof_graph=None) -> list[dict]:
    expected = _SUBDIVISIONS.get(pattern)
    if pattern == "终结倾斜三角":
        expected = (3, 3, 3, 3, 3)
    elif pattern == "领先倾斜三角":
        expected = (5, 3, 5, 3, 5)
    if observed_prefix:
        # Only the explicit 0-4 impulse prefix is a valid unfinished fifth
        # wave. Preserve completed-pattern cardinality for all other callers.
        if pattern != "五浪推动" or tuple(labels) != ("0", "1", "2", "3", "4") or len(points) != 5:
            raise ValueError("进行中第五浪须提供完整的0至4浪端点")
        expected = expected[:4]
    if expected is None:
        return []
    if len(points) != len(expected) + 1 or len(labels) != len(points):
        raise ValueError("完整浪型端点数与细分模板不一致")
    if radius not in fine_by_radius:
        return []
    if budget is None:
        budget = SearchBudget(60_000)
    if memo is None:
        memo = {}
    evidence = []
    for (left, right), label, count in zip(pairwise(points), labels[1:], expected, strict=True):
        # Port the contextual positions from SmarterSystems TryBuildDiagonal.
        diagonal = {"1": "领先倾斜三角", "A": "领先倾斜三角",
                    "5": "终结倾斜三角", "C": "终结倾斜三角"}.get(label)
        key = (left,right,radius,count,diagonal)
        cached = memo.get(key)
        proof_key = None
        if cached is None and proof_graph is not None:
            proof_key = _subdivision_proof_key(left, right, fine_by_radius[radius], radius, count, diagonal, bars)
            proof = proof_graph.get_subdivision(proof_key)
            if proof is not None:
                cached = _decode_subdivision_proof(proof, left.index)
                memo[key] = cached
        if cached is not None and cached[0] <= budget.remaining:
            cost, child, shape, visible = cached
            budget.record(cost)
            bounded = False
        else:
            before = budget.spent
            child, shape, visible, bounded = _child_path(left, right, fine_by_radius[radius], count, diagonal, bars, budget=budget)
            if not bounded:
                cost = budget.spent-before
                memo[key] = (cost, child, shape, visible)
                if proof_key is not None:
                    proof_graph.put_subdivision(proof_key, _encode_subdivision_proof(cost, child, shape, visible, left.index))
        status = "细分符合" if shape else "细分搜索预算耗尽" if bounded else "细分待确认"
        row = {"leg": label, "expected": count, "visible": visible, "search_bounded": bounded,
               "status": status, "points": [], "children": []}
        if shape:
            children = _subdivision(shape.name, child, shape.labels, bars, radius // 2, fine_by_radius, budget=budget, memo=memo, proof_graph=proof_graph)
            if shape.name == "领先倾斜三角" and not all(item["status"] == "细分符合" for item in children):
                alternative = _subdivision("终结倾斜三角", child, shape.labels, bars, radius // 2, fine_by_radius, budget=budget, memo=memo, proof_graph=proof_graph)
                if alternative and all(item["status"] == "细分符合" for item in alternative):
                    children = alternative
            if shape.name in ("领先倾斜三角", "终结倾斜三角") and (
                not children or any(item["status"] != "细分符合" for item in children)
            ):
                row["status"] = "细分待确认"
            # A matched immediate shape is not evidence of its descendants.
            # Empty children at the finest resolution remain explicitly unresolved.
            row["recursive_status"] = (
                "分辨率不足" if not children else
                "可观测细分符合，末端分辨率不足" if all(
                    item["status"] == "细分符合" and item.get("recursive_status") in (
                        "分辨率不足", "可观测细分符合，末端分辨率不足",
                    ) for item in children
                ) else "深层待确认"
            )
            row.update({
                "pattern": shape.name,
                "points": [
                    {"label": name, "date": bars[point.index]["date"], "price": point.price,
                     "confirmed_at": bars[point.confirmed_at]["date"]}
                    for point, name in zip(child, shape.labels, strict=True)
                ],
                "children": children,
            })
        evidence.append(row)
    return evidence


def _connector_evidence(record, bars, budget, cache, fine_query):
    points = record["points"]
    indexes = [i for i, point in enumerate(points) if point["label"] in ("X", "XX")]
    rows = []
    for ordinal, i in enumerate(indexes):
        left, right = points[i-1], points[i]
        role = "CMB.Xfinal" if ordinal == len(indexes)-1 else "CMB.X1"
        key = (left["date"], right["date"], left["price"], right["price"], role)
        proof = cache.get(key)
        if proof is None:
            remaining = budget.remaining
            limit = min(512, remaining)
            proof = {"status": "budget_exhausted" if not limit else "unverified",
                     "family": None, "confirmed_at": None}
            if limit:
                kinds = tuple(k for k in ("Z", "F", "T", "MZ", "CMB") if allowed_parent(k, role))
                result = parse_wave_grammar(bars, budget=limit, endpoint_query=(left, right), families=kinds,
                                            final=False, **fine_query)
                stopped = result["budget_exhausted"]
                private_cap_hit = stopped and limit < remaining
                budget.record(result["partitions_examined"] + result["combinations_examined"], stopped and not private_cap_hit)
                tree = next((row for row in result["candidates"] if row["status"] == "recursive_pass"), None)
                if tree is not None:
                    proof = {"status": "recursive_pass", "family": tree["family"], "confirmed_at": tree["confirmed_at"]}
                elif stopped:
                    proof["status"] = "subquery_cap" if private_cap_hit else "budget_exhausted"
                elif any(row["status"] == "leaf_grain" for row in result["candidates"]):
                    proof["status"] = "geometry_only"
                if not stopped:
                    cache[key] = proof
            else:
                budget.exhausted = True
        rows.append({"role": right["label"], "start": left["date"], "end": right["date"], **proof})
    return rows


def _coarsened_completed_paths(pivots, end, count, axis):
    """Recover one nested counter-swing without hiding a real range breakout.

    Discovery only: subsequent grammar/child proof is unchanged. A missing
    lower-degree reversal can be subsumed by the enclosing parent leg only
    when the complete OHLC interval stays between that leg's visible extrema.
    """
    if end < count + 2:
        return
    window = pivots[end - count - 2:end]
    edges = tuple(leg_envelope_holds(left, right, axis) for left, right in pairwise(window))
    for i in range(1, count):
        if all(edges[:i - 1]) and all(edges[i + 2:]) and leg_envelope_holds(window[i - 1], window[i + 2], axis):
            yield (*window[:i], *window[i + 2:])


def wave_geometry_seed(bars: Sequence[dict], *, active_only=False):
    """Only closed-axis geometry; reusable when the later suffix changes."""
    scenarios = []
    lattice = swing_lattice(bars)
    fine_events = lattice.events(1)
    fine_by_radius = {radius: lattice.swings(radius) for radius in (1, 2, 4, 8, 16)}
    for radius in (2, 4, 8, 16):
        pivots = fine_by_radius[radius]
        # Developing candidates exist only at the final confirmed endpoint.
        # Historical and coarsened paths can only contribute completed forms.
        first = len(pivots) if active_only else max(3, len(pivots) - 10)
        counts = (3, 4, 5) if active_only else (3, 4, 5, 6, 8, 10, 12, 14)
        for end in range(first, len(pivots) + 1):
            for count in counts:
                if end < count:
                    continue
                points = pivots[end - count:end]
                # Developing counts represent the current end of this swing scale.
                shapes = (_shape(points, bars, include_review=True) if count <= 6
                          else [_correction_chain(points, bars)])
                for shape in shapes:
                    if shape is None or (shape.developing and end != len(pivots)) or (active_only and not shape.developing):
                        continue
                    record = _record(points, shape, bars, radius)
                    if record:
                        scenarios.append(record)
            # Limit the alternate discovery lane to the latest three
            # confirmed endpoints; full recursive proof has its own budget.
            if not active_only and end > len(pivots) - 3:
                for count in (4, 6):
                    for alternate in _coarsened_completed_paths(pivots, end, count, lattice.axis):
                        for shape in _shape(alternate, bars, include_review=True):
                            if not shape.developing:
                                record = _record(alternate, shape, bars, radius)
                                record["discovery_basis"] = "nested_counter_swing"
                                scenarios.append(record)
            if end == len(pivots) and end >= 3:
                # An A/B prefix cannot infer the internal type of A. At a
                # deep B that stops short of A's origin, both families are
                # viable under their hard rules. Let governance resolve the
                # competing counts or explicitly abstain.
                start, a, b = pivots[end - 3:end]
                sign = 1 if a.high else -1
                if not (leg_envelope_holds(start, a, lattice.axis)
                        and leg_envelope_holds(a, b, lattice.axis)):
                    continue
                after_b = bars[b.index + 1:]
                invalidated = any(bar["low"] <= b.price if sign > 0 else bar["high"] >= b.price
                                  for bar in after_b)
                if invalidated:
                    continue
                families = []
                if sign * (b.price - start.price) > 0:
                    families.append("锯齿 C 浪候选")
                if flat_b_deep_enough(start.price, a.price, b.price):
                    families.append("平台 C 浪候选")
                if not families:
                    continue
                projected = calculate(start.price, a.price, "projection", (0.618, 1., 1.618),
                                      b.price, "up" if sign > 0 else "down")
                for label in families:
                    shape = Shape(label, ("0", "A", "B"), None, True)
                    record = _record((start, a, b), shape, bars, radius)
                    if record:
                        record["invalidation"] = b.price
                        record["active_leg"] = "C"
                        record["targets"] = [value for value in projected["values"] if value["price"] > 0]
                        scenarios.append(record)
    unique: dict[tuple, dict] = {}
    for record in sorted(scenarios, key=lambda item: (-item["score"], item["radius"])):
        key = (record["pattern"], tuple(point["date"] for point in record["points"]))
        unique.setdefault(key, record)
    return fine_events, fine_by_radius, tuple(unique.items())


def wave_scenarios(bars: Sequence[dict], *, intraday: bool = False, post_bars: Sequence[dict] = (),
                   subdivision_budget: int = 60_000, period: str | None = None,
                   selection_only: bool = False, geometry_seed=None, proof_graph_factory=None,
                   subdivision_graph_factory=None, parent_history: bool = False) -> dict:
    """Compute the same candidates and votes; defer chart-only enrichment for a scan."""
    from app.indicators.elliott_market_guidelines import (
        market_guidelines,
        momentum_series,
        scenario_zones,
        triangle_volume_evidence,
    )

    if subdivision_budget < 0:
        raise ValueError("波浪细分预算不得为负")
    budget = SearchBudget(subdivision_budget)

    fine_events, fine_by_radius, records = wave_geometry_seed(bars) if geometry_seed is None else geometry_seed
    # The seed is shared: own each record before post-close enrichment, and
    # only copy nested evidence that will be returned to an external caller.
    unique = dict(records)
    rsi = momentum_series([bar["close"] for bar in bars])
    observed_axis = projection_axis(bars, post_bars)
    indexes = observed_axis[0]
    # Only expand the bounded set eligible for display; keep alternate hypotheses inspectable.
    review_keys = [key for key, row in unique.items() if row["status"] == "仅供复核"][:1]
    ordinary_keys = [key for key, row in unique.items() if row["status"] != "仅供复核"
                     and row.get("discovery_basis") != "nested_counter_swing"][:24]
    nested_keys = [key for key, row in unique.items() if row["status"] != "仅供复核"
                   and row.get("discovery_basis") == "nested_counter_swing"][:3]
    recognition_keys = [*ordinary_keys, *nested_keys, *review_keys]
    # Independently admit active hypotheses before the historical display cap.
    # A fixed per-(leg,scale) quota avoids one family monopolizing the pool.
    active_records = {}
    quota = {}
    for key, record in unique.items():
        candidate = active_projection(record, bars, post_bars, observed_axis=observed_axis)
        if candidate is None:
            continue
        family = (candidate["active_leg"], candidate["radius"],
                  candidate["pattern"] if candidate["active_leg"] == "C" else None)
        if quota.get(family,0)>=3:
            continue
        quota[family]=quota.get(family,0)+1
        active_records[key]=candidate
    # New completed alternatives cannot consume the subdivision budget that
    # ordinary and active candidates would have received.
    candidate_keys = dict.fromkeys((*ordinary_keys, *active_records, *nested_keys, *review_keys))
    for key in candidate_keys:
        unique[key] = deepcopy(unique[key])
    recognition = [unique[key] for key in recognition_keys]
    candidates = [unique[key] for key in candidate_keys]
    connector_cache = {}
    subdivision_memo = {}
    direct_factory = subdivision_graph_factory or proof_graph_factory
    subdivision_graph = direct_factory() if direct_factory and candidates else None
    # Give live projections the same budget and order in scans and reports.
    # Historical display limits must never decide a live extension target.
    evaluation_keys = dict.fromkeys((*active_records, *candidate_keys))
    for key in evaluation_keys:
        record = unique[key]
        points = [Pivot(indexes[p["date"]], p["price"], p["price"] > record["points"][i - 1]["price"]
                        if i else record["direction"] == "下行", indexes[p["confirmed_at"]])
                  for i, p in enumerate(record["points"])]
        record["subdivision"] = _subdivision(
            record["pattern"], points, [p["label"] for p in record["points"]], bars,
            record["radius"] // 2, fine_by_radius, budget=budget, memo=subdivision_memo, proof_graph=subdivision_graph,
        )
        # Relative wave degree (framework 5.2): the "span" field above is
        # span metadata (bars / pivot radius), so the degree lives under
        # its own key and the two can no longer be confused.
        record["wave_degree"] = describe_degree(period)
        for row in record["subdivision"]:
            row["wave_degree"] = describe_degree(period, 1)
        record["extension"] = _extension_evidence(record)
        # Framework 3.1 annotation: after a confirmed fifth-wave
        # extension, track whether the correction passes the extension
        # origin twice (Elliott's double retracement).  Evidence only;
        # it never alters the record's status or governance marks.
        if not selection_only:
            double_retracement = _double_retracement_evidence(record, points, bars)
            if double_retracement is not None:
                record["double_retracement"] = double_retracement
        # Developing wave 5 after a possibly extended wave 3: the leg-3
        # subdivision check runs only when the amplitude gate passes,
        # and its targets stay a separate labelled basis (see
        # _active_extension_targets); `extension` itself stays None for
        # developing records so governance research marks are unchanged.
        if (record["pattern"] == "推动浪进行中" and len(points) == 5
                and record.get("active_leg") == "5"
                and _wave3_extension_amplitude(points) is not None):
            leg_rows = _subdivision(
                "五浪推动", points, [p["label"] for p in record["points"]], bars,
                record["radius"] // 2, fine_by_radius, budget=budget, memo=subdivision_memo, proof_graph=subdivision_graph,
                observed_prefix=True,
            )
            outcome = _active_extension_targets(points, leg_rows, bars, post_bars)
            record["active_extension_evidence"] = outcome["evidence"]
            record["extension_targets"] = outcome["targets"]
        # An unverified detailed subdivision remains a price-shape candidate.
        if record["pattern"] == "倾斜三角":
            record["status"] = "父浪位置待校验"
        if record["pattern"] == "失败五浪候选":
            fifth = next((row for row in record["subdivision"] if row["leg"] == "5"), None)
            if fifth and fifth["status"] == "细分符合":
                record["pattern"] = "失败五浪"
                record["status"] = "第五浪直接细分符合"
            else:
                record["status"] = "第五浪待细分"
        if record["subdivision"] and all(row["status"] == "细分符合" for row in record["subdivision"]):
            record["status"] = "价格结构与直接细分符合"
        dates = [datetime.fromisoformat(point["date"]) for point in record["points"]]
        days = [int((day-dates[0]).total_seconds()//60) if intraday else (day-dates[0]).days for day in dates]
        record["guidelines"] = guideline_score(
            record["pattern"], [point["price"] for point in record["points"]], days,
            [row.get("pattern") if row["status"] == "细分符合" else None for row in record["subdivision"]],
        )
        record["market_guidelines"] = market_guidelines(record["pattern"], record["points"], bars, rsi, indexes)
        if not selection_only and record["pattern"] in ("收敛三角调整", "扩张三角调整"):
            record["triangle_volume"] = triangle_volume_evidence(record["points"], bars, indexes)
        evidence = record["market_guidelines"]
        if evidence:
            components = record["guidelines"].get("components", {})
            score = record["guidelines"].get("score")
            known = [float(evidence[k]["status"] == "pass") for k in ("volume", "momentum")
                     if evidence[k]["status"] != "indeterminate"]
            if known and score is not None:
                record["guidelines"]["score"] = (score + .1 * sum(known)) / (1 + .1 * len(known))
                components.update({k: float(evidence[k]["status"] == "pass") for k in ("volume", "momentum")
                                   if evidence[k]["status"] != "indeterminate"})
        if selection_only:
            continue
        record["fib_zones"] = scenario_zones(record)
        labels = [point["label"] for point in record["points"]]
        record["channels"] = project_channels(record["points"]) if labels[:3] == ["0", "1", "2"] else []
        if labels[:3] == ["0", "1", "2"]:
            record["classic_channels"] = classic_channel_evidence(record["points"], bars, indexes)
    if not selection_only:
        # Existing primary subdivision runs first. These optional legs may use
        # its remaining budget, never evict its evidence on another candidate.
        fine_query = None
        for record in candidates:
            if any(p["label"] == "X" for p in record["points"]):
                if fine_query is None:
                    fine_query = endpoint_pivot_query(
                        bars, fine_events, proof_graph=proof_graph_factory() if proof_graph_factory else None)
                record["connector_evidence"] = _connector_evidence(record, bars, budget, connector_cache, fine_query)
        # Framework 5.3 governance: personality needs bar volumes, which only
        # this layer owns; the governance module itself stays data-free.
        personalities = {}
        for record in candidates:
            if record["pattern"] != "五浪推动" or len(record["points"]) != 6:
                continue
            pts = record["points"]

            def _avg_volume(a, b):
                rows = bars[indexes[pts[a]["date"]] + 1:indexes[pts[b]["date"]] + 1]
                vals = [bar.get("volume") for bar in rows]
                if not rows or any(v is None for v in vals):
                    return None
                return sum(vals) / len(vals)

            v1, v3, v5 = _avg_volume(0, 1), _avg_volume(2, 3), _avg_volume(4, 5)
            key = (record["pattern"], pts[0]["date"], pts[-1]["date"])
            personalities[key] = {
                "state": "unknown" if None in (v1, v3, v5) else
                         "pass" if v3 > v1 and v3 > v5 else "fail",
                "basis": "framework_volume_personality"}
        governance = govern_scenarios(
            [record for record in candidates if record["status"] != "仅供复核"], personalities,
        )
    historical = sorted(
        (record for record in recognition if record["status"] != "仅供复核"),
        key=lambda record: (
            record["status"] != "价格结构与直接细分符合",
            -(record["score"] + record["guidelines"].get("score", 0) * .5), record["radius"],
        ),
    )[:12 - len(review_keys)]
    historical.extend(unique[key] for key in review_keys)
    active=[]
    for key, projected in active_records.items():
        enriched=unique[key]
        active.append({**enriched,**{field:projected[field] for field in (
            "known_from","forecast_direction","targets","invalidation","structural_boundary","observed_close",
            "duration_reference","forecast_status","forecast_scope")}})
    active.sort(key=lambda r:(-(r["score"]+r["guidelines"].get("score",0)*.5),r["radius"],r["points"][-1]["date"]))
    if selection_only:
        return {"recognition": historical, "active": active[:24]}
    if parent_history and period in ("day", "week", "month"):
        # Separate automatic geometry from the original proof and active
        # search. It can supplement the historical list, not evict its
        # candidates, consume their subdivision budget, or vote for a target.
        from app.indicators.elliott_coarse import completed_parent_history
        historical.extend(completed_parent_history(bars, period=period, existing=historical))
    unfinished_connectors = sum(
        row["status"] == "subquery_cap"
        for record in candidates for row in record.get("connector_evidence", ())
    )
    subdivision_search = budget.snapshot()
    if unfinished_connectors:
        subdivision_search["connector_subquery_cap_count"] = unfinished_connectors
    finest = fine_by_radius.get(1) or []
    return {"recognition":historical,"active":active[:24],"active_eligible":len(active),
            "governance":governance,
            "projection_coverage":projection_coverage(governance, active[:24], bars[-1]["close"] if bars else 0),
            "fib_time_windows":fibonacci_time_windows(bars, finest[-1].index if finest else -1),
            "active_search_quota":3,
            "subdivision_search":subdivision_search}


def wave_analysis(bars: Sequence[dict], *, intraday: bool = False) -> list[dict]:
    """Compatibility recognition list; prediction consumers use wave_scenarios."""
    return wave_scenarios(bars,intraday=intraday)["recognition"]
