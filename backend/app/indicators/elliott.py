"""Rule-based Elliott scenario enumeration over confirmed OHLC extrema."""

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise, product


@dataclass(frozen=True)
class Pivot:
    index: int
    price: float
    high: bool
    confirmed_at: int


def confirmed_pivots(bars: Sequence[dict], radius: int) -> list[Pivot]:
    result: list[Pivot] = []
    for i in range(radius, len(bars) - radius):
        neighbors = [bars[j] for j in range(i - radius, i + radius + 1) if j != i]
        high, low = bars[i]["high"], bars[i]["low"]
        top = all(high > bar["high"] for bar in neighbors)
        bottom = all(low < bar["low"] for bar in neighbors)
        # The order of both extremes in an outside bar is unknowable from OHLC.
        if top == bottom:
            continue
        pivot = Pivot(i, high if top else low, top, i + radius)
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
    if c > a and d > b and e > c and f > d and third >= min(first, fifth):
        if e > b:
            shapes.append(Shape("五浪推动", ("0", "1", "2", "3", "4", "5"), a * direction))
        elif e < b and (first > third > fifth or first < third < fifth):
            shapes.append(Shape("倾斜三角", ("0", "1", "2", "3", "4", "5"), a * direction))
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
    direction = 1 if points[1].high else -1
    length = abs(points[1].price - points[0].price)
    anchor = points[-1].price
    if len(points) == 4:
        values = [(ratio, anchor - direction * length * ratio) for ratio in (0.236, 0.382, 0.5)]
    else:
        ratios = (1., 1.618, 2.618) if len(points) == 3 else (0.618, 1., 1.618)
        values = [(ratio, anchor + direction * length * ratio) for ratio in ratios]
    return [{"ratio": ratio, "price": price} for ratio, price in values if price > 0]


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
        "pattern": shape.name, "radius": radius, "status": "形成中" if shape.developing else "已识别",
        "degree": {"bars": end - start, "pivot_radius": radius},
        "direction": "上行" if points[1].high else "下行",
        "as_of": bars[confirmation]["date"], "score": round(score, 6),
        "invalidation": invalid, "targets": targets,
        "active_leg": str(len(points)) if shape.developing else None,
        "points": [
            {"date": bars[p.index]["date"], "price": p.price, "label": label,
             "confirmed_at": bars[p.confirmed_at]["date"]}
            for p, label in zip(points, labels, strict=True)
        ],
    }


def _subdivision(record: dict, bars: Sequence[dict], fine: Sequence[Pivot]) -> list[dict]:
    """Separate visible internal legs from a coarse price-shape match."""
    if record["status"] == "形成中":
        return []
    pattern = record["pattern"]
    expected = {
        "五浪推动": (5, 3, 5, 3, 5), "锯齿调整": (5, 3, 5),
        "普通平台": (3, 3, 5), "扩张平台": (3, 3, 5), "顺势平台": (3, 3, 5),
        "收敛三角调整": (3, 3, 3, 3, 3), "扩张三角调整": (3, 3, 3, 3, 3),
    }.get(pattern)
    if expected is None:
        return []
    indexes = {bar["date"]: i for i, bar in enumerate(bars)}
    evidence = []
    for (left, right), count in zip(pairwise(record["points"]), expected, strict=True):
        start, end = indexes[left["date"]], indexes[right["date"]]
        interior = [p for p in fine if start < p.index < end]
        rising = right["price"] > left["price"]
        path = [Pivot(start, left["price"], not rising, start), *interior,
                Pivot(end, right["price"], rising, end)]
        same = len(path) == count + 1
        matches = same and any(
            (count == 5 and found.name in {"五浪推动", "倾斜三角"})
            or (count == 3 and found.labels == ("0", "A", "B", "C"))
            for found in _shape(path)
        )
        evidence.append({
            "leg": right["label"], "expected": count, "visible": len(path) - 1,
            "status": "细分符合" if matches else "细分待确认",
        })
    return evidence


def wave_analysis(bars: Sequence[dict]) -> list[dict]:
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
                            record["targets"] = [
                                {"ratio": ratio, "price": b.price + sign * ratio * length}
                                for ratio in (0.618, 1., 1.618)
                                if b.price + sign * ratio * length > 0
                            ]
                            scenarios.append(record)
    unique: dict[tuple, dict] = {}
    for record in sorted(scenarios, key=lambda item: (-item["score"], item["radius"])):
        key = (record["pattern"], tuple(point["date"] for point in record["points"]))
        unique.setdefault(key, record)
    for record in unique.values():
        record["subdivision"] = _subdivision(record, bars, fine_by_radius[record["radius"] // 2])
        # An unverified detailed subdivision remains a price-shape candidate.
        if record["subdivision"] and all(row["status"] == "细分符合" for row in record["subdivision"]):
            record["status"] = "价格结构与细分符合"
    return sorted(unique.values(), key=lambda record: (
        record["status"] != "价格结构与细分符合", -record["score"], record["radius"],
    ))[:12]
