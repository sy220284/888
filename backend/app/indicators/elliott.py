"""Rule-based Elliott scenario enumeration over confirmed OHLC extrema."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import pairwise, product
from math import log
from datetime import datetime

from app.indicators.elliott_guidelines import guideline_score, project_channels
from app.indicators.wavecycle_targets import calculate


@dataclass(frozen=True)
class Pivot:
    index: int
    price: float
    high: bool
    confirmed_at: int


def pivot_events(bars: Sequence[dict], radius: int) -> Iterator[Pivot]:
    """Yield each confirmed extremum before same-side consolidation."""
    for i in range(radius, len(bars) - radius):
        neighbors = [bars[j] for j in range(i - radius, i + radius + 1) if j != i]
        high, low = bars[i]["high"], bars[i]["low"]
        top = all(high > bar["high"] for bar in neighbors)
        bottom = all(low < bar["low"] for bar in neighbors)
        # The order of both extremes in an outside bar is unknowable from OHLC.
        if top == bottom:
            continue
        yield Pivot(i, high if top else low, top, i + radius)


def confirmed_pivots(bars: Sequence[dict], radius: int) -> list[Pivot]:
    result: list[Pivot] = []
    for pivot in pivot_events(bars, radius):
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


def _shape(points: Sequence[Pivot]) -> list[Shape]:
    """Check price geometry after orienting the first leg upwards."""
    if len(points) < 3 or any(a.high == b.high for a, b in pairwise(points)):
        return []
    direction = 1 if points[1].high else -1
    prices = [p.price * direction for p in points]
    legs = [abs(a - b) for a, b in pairwise(prices)]
    if any(leg <= 0 for leg in legs):
        return []
    a, b, c = prices[:3]
    if b <= a or c >= b:
        return []
    if len(points) == 3:
        return [Shape("推动浪进行中", ("0", "1", "2"), a * direction, True)] if c > a else []
    d = prices[3]
    if d <= c:
        return []
    if len(points) == 4:
        shapes = []
        retracement = (b - c) / (b - a)
        if 0 < retracement < 0.9 and d > b:
            shapes.append(Shape("锯齿调整", ("0", "A", "B", "C")))
        if retracement >= 0.9:
            if c < a and d > b:
                kind = "扩张平台"
            elif c < a and a < d < b:
                kind = "顺势平台"
            elif c >= a and abs(d - b) <= (b - a) * 0.25:
                kind = "普通平台"
            else:
                kind = None
            if kind:
                shapes.append(Shape(kind, ("0", "A", "B", "C")))
        if c > a and d > b:
            shapes.append(Shape("推动浪进行中", ("0", "1", "2", "3"), a * direction, True))
        return shapes
    e = prices[4]
    if e >= d:
        return []
    if len(points) == 5:
        return [Shape("推动浪进行中", ("0", "1", "2", "3", "4"), b * direction, True)] if c > a and d > b and e > b else []
    f = prices[5]
    if f <= e:
        return []
    shapes = []
    first, third, fifth = legs[0], legs[2], legs[4]
    if c > a and d > b and e > c and third >= min(first, fifth):
        impulse = ("0", "1", "2", "3", "4", "5")
        if e > b:
            name = "五浪推动" if f > d else "失败五浪候选"
            shapes.append(Shape(name, impulse, a * direction))
        elif e < b and f > d and (first > third > fifth or first < third < fifth):
            shapes.append(Shape("倾斜三角", impulse, a * direction))
    if b > d > f and c < e and e < f:
        shapes.append(Shape("收敛三角调整", ("0", "A", "B", "C", "D", "E")))
    if b < d < f and c > e:
        shapes.append(Shape("扩张三角调整", ("0", "A", "B", "C", "D", "E")))
    return shapes


def _correction_chain(points: Sequence[Pivot]) -> Shape | None:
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
                if part[1].high != direction or not any(s.labels == correction for s in _shape(part)):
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
    return [row for row in result["values"] if row["price"] > 0]


def _extension(points: Sequence[Pivot]) -> int | None:
    # Port of SmarterSystems/ElliottWavesEngine WaveMath.DetectExtension (MIT).
    # This is an amplitude guideline; the child wave still needs structural evidence.
    lengths = {i: abs(log(points[i].price) - log(points[i - 1].price)) for i in (1, 3, 5)}
    leg = max(lengths, key=lengths.__getitem__)
    return leg if lengths[leg] >= 1.618 * max(v for i, v in lengths.items() if i != leg) else None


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
        "pattern": shape.name, "radius": radius, "status": "形成中" if shape.developing else "价格形态候选",
        "degree": {"bars": end - start, "pivot_radius": radius},
        "direction": "上行" if points[1].high else "下行",
        "as_of": bars[confirmation]["date"], "score": round(score, 6),
        "invalidation": invalid, "targets": targets,
        "active_leg": str(len(points)) if shape.developing else None,
        "extension_leg": _extension(points) if shape.name == "五浪推动" else None,
        "points": [
            {"date": bars[p.index]["date"], "price": p.price, "label": label,
             "confirmed_at": bars[p.confirmed_at]["date"]}
            for p, label in zip(points, labels, strict=True)
        ],
    }


_SUBDIVISIONS = {
    "五浪推动": (5, 3, 5, 3, 5), "失败五浪候选": (5, 3, 5, 3, 5), "锯齿调整": (5, 3, 5),
    "普通平台": (3, 3, 5), "扩张平台": (3, 3, 5), "顺势平台": (3, 3, 5),
    "收敛三角调整": (3, 3, 3, 3, 3), "扩张三角调整": (3, 3, 3, 3, 3),
}


def _child_pattern(path: Sequence[Pivot], count: int, diagonal: str | None = None) -> Shape | None:
    expected_labels = ("0", "1", "2", "3", "4", "5") if count == 5 else ("0", "A", "B", "C")
    for shape in _shape(path):
        if shape.labels != expected_labels or shape.developing or shape.name == "失败五浪候选":
            continue
        if shape.name == "倾斜三角":
            if diagonal:
                return Shape(diagonal, shape.labels, shape.invalidation)
            continue
        return shape
    return None


def _child_path(start: Pivot, end: Pivot, fine: Sequence[Pivot], count: int, diagonal: str | None = None):
    interval = [pivot for pivot in fine if start.index < pivot.index < end.index]
    # Search the full set of extrema. Build edges only when the skipped
    # extrema lie inside the leg's price range; impossible paths are pruned
    # before enumeration, without discarding eligible interior pivots.
    nodes = [start, *interval, end]
    terminal = len(nodes) - 1
    edges: list[list[int]] = [[] for _ in nodes]
    for i, left in enumerate(nodes[:-1]):
        low = high = left.price
        for j in range(i + 1, len(nodes)):
            right = nodes[j]
            if (left.high != right.high and
                min(left.price, right.price) <= low <= high <= max(left.price, right.price)):
                edges[i].append(j)
            low, high = min(low, right.price), max(high, right.price)
    # Reachability by exact remaining leg count prevents exploring dead ends.
    reachable = [{terminal}]
    for _ in range(count):
        reachable.append({i for i, targets in enumerate(edges) if any(j in reachable[-1] for j in targets)})

    def paths(i, remaining, path):
        if remaining == 0:
            if i == terminal:
                yield tuple(nodes[j] for j in path)
            return
        for j in edges[i]:
            if j in reachable[remaining - 1]:
                yield from paths(j, remaining - 1, (*path, j))

    for path in paths(0, count, (0,)):
        shape = _child_pattern(path, count, diagonal)
        if shape is not None:
            return path, shape, len(interval) + 1, False
    return None, None, len(interval) + 1, False


def _subdivision(pattern: str, points: Sequence[Pivot], labels: Sequence[str], bars: Sequence[dict],
                 radius: int, fine_by_radius: dict[int, list[Pivot]]) -> list[dict]:
    expected = _SUBDIVISIONS.get(pattern)
    if pattern == "终结倾斜三角":
        expected = (3, 3, 3, 3, 3)
    elif pattern == "领先倾斜三角":
        expected = (5, 3, 5, 3, 5)
    if expected is None or radius not in fine_by_radius:
        return []
    evidence = []
    for (left, right), label, count in zip(pairwise(points), labels[1:], expected, strict=True):
        # Port the contextual positions from SmarterSystems TryBuildDiagonal.
        diagonal = {"1": "领先倾斜三角", "A": "领先倾斜三角",
                    "5": "终结倾斜三角", "C": "终结倾斜三角"}.get(label)
        child, shape, visible, bounded = _child_path(left, right, fine_by_radius[radius], count, diagonal)
        row = {"leg": label, "expected": count, "visible": visible, "search_bounded": bounded,
               "status": "细分符合" if shape else "细分待确认", "points": [], "children": []}
        if shape:
            children = _subdivision(shape.name, child, shape.labels, bars, radius // 2, fine_by_radius)
            if shape.name == "领先倾斜三角" and not all(item["status"] == "细分符合" for item in children):
                alternative = _subdivision("终结倾斜三角", child, shape.labels, bars, radius // 2, fine_by_radius)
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


def wave_analysis(bars: Sequence[dict]) -> list[dict]:
    from app.indicators.elliott_market_guidelines import market_guidelines, momentum_series, scenario_zones

    rsi = momentum_series([bar['close'] for bar in bars])
    scenarios = []
    fine_by_radius = {radius: confirmed_pivots(bars, radius) for radius in (1, 2, 4, 8)}
    for radius in (2, 4, 8, 16):
        pivots = confirmed_pivots(bars, radius)
        for end in range(max(3, len(pivots) - 10), len(pivots) + 1):
            for count in (3, 4, 5, 6, 8, 10, 12, 14):
                if end < count:
                    continue
                points = pivots[end - count:end]
                # Developing counts represent the current end of this swing scale.
                shapes = _shape(points) if count <= 6 else [_correction_chain(points)]
                for shape in shapes:
                    if shape is None or (shape.developing and end != len(pivots)):
                        continue
                    record = _record(points, shape, bars, radius)
                    if record:
                        scenarios.append(record)
            if end == len(pivots) and end >= 3:
                # A/B only. Distinguish a feasible zigzag and a potential flat.
                start, a, b = pivots[end - 3:end]
                length = abs(a.price - start.price)
                if length and (a.price > start.price) != (b.price > a.price):
                    retracement = abs(b.price - a.price) / length
                    label = "锯齿 C 浪候选" if retracement < 0.9 else "平台 C 浪候选"
                    shape = Shape(label, ("0", "A", "B"), None, True)
                    record = _record((start, a, b), shape, bars, radius)
                    if record:
                        sign = 1 if a.high else -1
                        after_b = bars[b.index + 1:]
                        invalidated = any(
                            bar["high"] > b.price if sign < 0 else bar["low"] < b.price for bar in after_b
                        )
                        if not invalidated:
                            record["invalidation"] = b.price
                            record["active_leg"] = "C"
                            projected = calculate(start.price, a.price, "projection", (0.618, 1., 1.618),
                                                  b.price, "up" if sign > 0 else "down")
                            record["targets"] = [item for item in projected["values"] if item["price"] > 0]
                            scenarios.append(record)
    unique: dict[tuple, dict] = {}
    for record in sorted(scenarios, key=lambda item: (-item["score"], item["radius"])):
        key = (record["pattern"], tuple(point["date"] for point in record["points"]))
        unique.setdefault(key, record)
    indexes = {bar["date"]: i for i, bar in enumerate(bars)}
    # Only expand the bounded set eligible for display; keep alternate hypotheses inspectable.
    candidates = list(unique.values())[:24]
    for record in candidates:
        points = [Pivot(indexes[p["date"]], p["price"], p["price"] > record["points"][i - 1]["price"]
                        if i else record["direction"] == "下行", indexes[p["confirmed_at"]])
                  for i, p in enumerate(record["points"])]
        record["subdivision"] = _subdivision(
            record["pattern"], points, [p["label"] for p in record["points"]], bars,
            record["radius"] // 2, fine_by_radius,
        )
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
        intraday = len(record["points"][0]["date"]) > 10
        days = [int((day-dates[0]).total_seconds()//60) if intraday else (day-dates[0]).days for day in dates]
        record["guidelines"] = guideline_score(
            record["pattern"], [point["price"] for point in record["points"]], days,
            [row.get("pattern") if row["status"] == "细分符合" else None for row in record["subdivision"]],
        )
        record["market_guidelines"] = market_guidelines(record["pattern"], record["points"], bars, rsi, indexes)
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
        record["fib_zones"] = scenario_zones(record)
        labels = [point["label"] for point in record["points"]]
        record["channels"] = project_channels(record["points"]) if labels[:3] == ["0", "1", "2"] else []
    return sorted(candidates, key=lambda record: (
        record["status"] != "价格结构与直接细分符合",
        -(record["score"] + record["guidelines"].get("score", 0) * .5), record["radius"],
    ))[:12]
