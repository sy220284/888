"""Causal whole-leg paths across finer pivots; observations, never projections."""
from collections import defaultdict
from functools import lru_cache
from itertools import pairwise
from math import log

from app.indicators.elliott import Shape, _record, pivot_events
from app.indicators.elliott_degree import describe_degree
from app.indicators.elliott_grammar import geometry
from app.indicators.elliott_paths import leg_envelope_holds
from app.indicators.theory_compute import price_axis

# Each radius gets its own budget. A dense fine lattice may not starve
# the slightly coarser lattice. Footprint is bounded even on oscillating data.
RADII = (2, 4, 8, 16, 1)
MAX_PIVOTS = 48
RECENT_ENDS = 6
PATH_BUDGET = 1800
DISPLAY_LIMIT = 8
HISTORY_RESERVE = 8
RANGE_VARIANTS = 4
RANGE_LIMIT = 96
INTERVAL_PIVOT_LIMIT = 192
INTERVAL_PATH_LIMIT = 32
PARENT_PER_FAMILY = 4
SHAPES = {
    "I": Shape("五浪推动", ("0", "1", "2", "3", "4", "5")),
    "Z": Shape("锯齿调整", ("0", "A", "B", "C")),
}


def _legs(pivots, axis):
    """A skipped turn is allowed only inside the leg's endpoint envelope."""
    predecessors = [[] for _ in pivots]
    for j, right in enumerate(pivots):
        for i in range(j - 1, -1, -1):
            left = pivots[i]
            if right.high == left.high:
                continue
            low, high = (left.price, right.price) if right.high else (right.price, left.price)
            if low >= high:
                continue
            # An endpoint bar contributes its chosen extreme. Its opposite
            # extreme has no assumed intraday order.
            if not leg_envelope_holds(left, right, axis):
                continue
            predecessors[j].append(i)
    return predecessors


def _prominence_fit(path, kind):
    """Favor coherent directional/reaction sizes instead of the largest span."""
    size = [abs(a.price - b.price) for a,b in pairwise(path)]
    time = [b.index - a.index for a,b in pairwise(path)]
    # Soft diagnostics only: Fibonacci depths vary, but combining a tiny
    # isolated reaction with a much coarser swing deserves a lower rank.
    def depth_penalty(value):
        return min(abs(log(value / level)) for level in (.236, .382, .5, .618, .786))

    if kind == "Z":
        return .55 * depth_penalty(size[1] / size[0]) + .16 * abs(log(time[0]/time[2]))
    depths = (size[1]/size[0], size[3]/size[2])
    return (.40 * sum(depth_penalty(d) for d in depths) + .24 * abs(log(depths[0]/depths[1]))
            + .34 * abs(log(time[1]/time[3])) + .18 * abs(log(size[0]/size[4])))


def _possible_tail(path, kind, pivots):
    sign = 1 if pivots[path[0]].high else -1
    values = [sign*pivots[i].price for i in path]
    if len(path) >= 3 and values[0] <= values[2]:
        return False
    if kind == "I":
        if len(path) >= 4 and values[1] <= values[3]:
            return False
        if len(path) >= 5 and values[1] <= values[4]:
            return False
        return len(path) < 6 or values[3] > values[5]
    return len(path) < 4 or values[1] > values[3]


def _bounded_range_keys(ranges, limit):
    """Give each observed endpoint a slot before repeating denser buckets."""
    endpoints = defaultdict(list)
    for key in ranges:
        kind, start, end = key
        endpoints[(kind, end)].append(key)
    tiers = [iter(sorted(values, key=lambda key: key[1]))
             for _, values in sorted(endpoints.items(), key=lambda item: (-item[0][1], item[0][0]))]
    selected = []
    while tiers and len(selected) < limit:
        pending = []
        for tier in tiers:
            key = next(tier, None)
            if key is None:
                continue
            selected.append(key)
            if len(selected) == limit:
                break
            pending.append(tier)
        tiers = pending
    return sorted(selected, key=lambda key: (-key[2], key[0], key[1]))


def wave_history_identity(row):
    return row["pattern"], row.get("direction"), tuple(point["date"] for point in row["points"])


def rank_wave_history(bars, historical, alternatives):
    """Presentation order only; never elect a forecast or prove a parent role."""
    indexes = {bar["date"]: i for i, bar in enumerate(bars)}
    direct = {"价格结构与直接细分符合", "第五浪直接细分符合"}
    incomplete = {"仅供复核", "第五浪待细分", "父浪位置待校验", "失败五浪候选"}

    def rank(row):
        first, last = row["points"][0]["date"], row["points"][-1]["date"]
        age = len(bars) - 1 - indexes.get(last, -1)
        if row["status"] in incomplete or row["pattern"] == "失败五浪候选":
            tier = 2
        elif row.get("developing") or row["status"] == "形成中":
            tier = 1
        else:
            tier = 0
        # Let evidence break ties among nearby terminal bars, not allow an
        # old proof to outrank the most recently completed segment by default.
        return (tier, age // 4, row["status"] not in direct, age,
                row.get("recognition_scope") == "coarse_geometry_only",
                -(row.get("score", 0.) + .5 * (row.get("guidelines", {}).get("score") or 0.)),
                first, row["pattern"])

    return sorted([*historical, *alternatives], key=rank)


def _history_representatives(findings, selected, rank):
    # Keep one leading path per family, terminal pivot and logarithmic span.
    # The reserve covers different degrees without undoing the existing
    # chart shortlist; longer spans have independent slots from short swings.
    excluded = {key for key, _ in selected}
    best = {}
    widest = {}
    for key, value in findings.items():
        if key in excluded:
            continue
        family, indexes = key
        span_group = (indexes[-1] - indexes[0]).bit_length()
        bucket = (family, span_group, indexes[-1])
        entry = (key, value)
        end_group = (family, indexes[-1])
        former = widest.get(end_group)
        if former is None or (indexes[0], rank(entry)) < (former[0][1][0], rank(former)):
            widest[end_group] = entry
        if bucket not in best or rank(entry) < rank(best[bucket]):
            best[bucket] = entry
    lengths = sorted({span for _, span, _ in best}, reverse=True)
    grouped = defaultdict(list)
    for (family, span, _), entry in sorted(best.items(), key=lambda pair: (-pair[0][2], rank(pair[1]))):
        grouped[(family, span)].append(entry)
    pools = [grouped[(family, span)] for span in lengths for family in SHAPES
             if grouped[(family, span)]]
    # Prefer representation of each span. If a group still has room after
    # the first pass, a different terminal pivot can take a later slot.
    # For each family, devote two terminal slots to the widest usable
    # interval, then alternate span buckets for the remaining slots.
    ends = {family: [entry for (kind, _), entry in sorted(widest.items(), key=lambda item: -item[0][1])
                      if kind == family] for family in SHAPES}
    out = [entries[i] for i in range(2) for entries in ends.values() if i < len(entries)]
    chosen = {key for key, _ in out}
    while pools and len(out) < HISTORY_RESERVE:
        remaining = []
        for pool in pools:
            key, _ = pool[0]
            if key not in chosen:
                out.append(pool[0])
                chosen.add(key)
            if len(out) == HISTORY_RESERVE:
                break
            if len(pool) > 1:
                remaining.append(pool[1:])
        pools = remaining
    return out


def coarse_wave_interval(bars, family, start, end):
    """Inspect one supplied interval; estimate neither its degree nor direction of the next move."""
    if family not in SHAPES or start >= end:
        raise ValueError("波浪区间须指定浪型且起点早于终点")
    indexes = {bar["date"]: i for i, bar in enumerate(bars)}
    if start not in indexes or end not in indexes:
        return {"status": "outside_chart", "paths": [], "scope": "price_geometry_only"}
    return coarse_wave_recognition(bars, _interval=(family, indexes[start], indexes[end]))


def _compact_path(path, skipped):
    return {"up": not path[0].high, "at": [(p.index, p.confirmed_at) for p in path], "skipped": skipped}


def completed_parent_history(bars, *, period, existing):
    """Automatic bounded search for completed parent shapes, not forecast inputs."""
    seen = {wave_history_identity(row) for row in existing}
    rows = coarse_wave_recognition(bars, period=period, radii=RADII[:-1], _parent_seen=seen)["parent_history"]
    _mark_radius_stability(bars, rows)
    return rows


def coarse_wave_recognition(bars, *, period=None, diagnostic=False, radii=RADII, history_reserve=False,
                            _interval=None, _parent_seen=None):
    """Keep both legacy adjacent pivots and coarser OHLC-validated hypotheses.

    Search complete ordinary impulses and zigzag price skeletons only. Do
    not claim the children, predict the next move, or edit legacy voting.
    """
    lengths = ((6, "I"), (4, "Z")) if _interval is None else ((len(SHAPES[_interval[0]].labels), _interval[0]),)
    axis = price_axis(bars)
    findings = {}
    runs = []
    lane_limits = {}
    pending = False
    for radius in radii:
        events = list(pivot_events(bars, radius))
        if _interval is None:
            pivots = events[-MAX_PIVOTS:]
        else:
            _, start, end = _interval
            pivots = [p for p in events if start <= p.index <= end]
            if not pivots or pivots[0].index != start:
                continue
            if pivots[-1].index != end:
                pending |= end + radius >= len(bars)
                continue
            if len(pivots) > INTERVAL_PIVOT_LIMIT:
                runs.append({"radius": radius, "pivot_window_limited": True, "exhausted": False, "examined": 0})
                continue
        pred = _legs(pivots, axis)
        count = 0
        exhausted = False
        ceiling = PATH_BUDGET
        truncated = False

        @lru_cache(None)
        def reach(index):
            predecessors = pred[index]
            if _interval is None or index == 0:
                return 1 + max((reach(i) for i in predecessors), default=0)
            return max((n + 1 for i in predecessors if (n := reach(i))), default=0)

        def visit(reverse, length, kind):
            nonlocal count, exhausted
            if count >= ceiling:
                exhausted = True
                return
            count += 1
            if not _possible_tail(reverse, kind, pivots):
                return
            if len(reverse) < length:
                for i in pred[reverse[-1]]:
                    if reach(i) >= length - len(reverse):
                        visit((*reverse, i), length, kind)
                        if exhausted:
                            return
                return
            indices = reverse[::-1]
            if _interval is not None and indices[0] != 0:
                return
            # The ordinary adjacent recognizer runs radii 2/4/8/16 only.
            # Radius 1 is an independent fine-scale geometry lane: excluding
            # its adjacent paths creates a real coverage hole (notably for
            # short monthly histories) even with every pivot confirmed.
            # The same exact OHLC envelope/hard-rule gate still applies.
            if _interval is None and radius != 1 and all(b - a == 1 for a, b in pairwise(indices)):
                return
            path = [pivots[i] for i in indices]
            prices = [p.price for p in path]
            offsets = [p.index - path[0].index for p in path]
            # Edges were independently checked on every intervening OHLC.
            # Their inclusive price envelope is exactly the endpoint range.
            checked = geometry(kind, prices, offsets)
            if checked["status"] != "geometry_pass" or checked["subtype"] != "regular":
                return
            key = kind, tuple(p.index for p in path)
            if key not in findings:
                findings[key] = (path, [radius], round(_prominence_fit(path, kind), 6),
                                 sum(b - a - 1 for a, b in pairwise(indices)))
            elif radius not in findings[key][1]:
                findings[key][1].append(radius)

        # Each family has a hard independent ceiling. Within that ceiling,
        # reserve a slice for each recent end to avoid concentrating on one.
        quota = PATH_BUDGET // len(lengths) // RECENT_ENDS if _interval is None else PATH_BUDGET
        ends = (range(len(pivots) - 1, max(-1, len(pivots) - RECENT_ENDS - 1), -1)
                if _interval is None else (len(pivots) - 1,))
        for length, kind in lengths:
            for end in ends:
                if reach(end) >= length:
                    ceiling = count + quota
                    exhausted = False
                    visit((end,), length, kind)
                    truncated |= exhausted
        lane_limits[radius] = (pivots[0].index, pivots[-RECENT_ENDS:][0].index) if pivots else None
        runs.append({"radius":radius,"pivots":len(pivots),"examined":count,
                     "pivot_window_limited":_interval is None and len(events)>MAX_PIVOTS,"exhausted":truncated})

    # Keep the cross-pivot shortlist independent of the new adjacent
    # fine-scale lane. Otherwise extra radius-one endpoints can displace
    # previously visible cross-pivot paths even though search still finds them.
    def rank(pair):
        (family, indexes), (_, radii, penalty, _) = pair
        return (penalty, -len(radii), -(indexes[-1] - indexes[0]), family, indexes)

    if _interval is not None:
        family, start, end = _interval
        limited = any(row["pivot_window_limited"] or row["exhausted"] for row in runs)
        ordered = sorted(findings.items(), key=rank)
        if ordered:
            status = "matched"
        elif limited:
            status = "search_incomplete"
        elif pending:
            status = "pending_confirmation"
        else:
            status = "no_match"
        return {"family": family, "start": start, "end": end, "status": status,
                "scope": "price_geometry_only", "search_incomplete": limited,
                "candidate_count": len(ordered), "display_limited": len(ordered) > INTERVAL_PATH_LIMIT,
                "paths": [_compact_path(path, skipped)
                          for _, (path, _, _, skipped) in ordered[:INTERVAL_PATH_LIMIT]],
                "lanes": runs}

    def candidate(entry):
        (kind, _), (path, confirm_radii, penalty, skipped) = entry
        item = _record(path, SHAPES[kind], bars, confirm_radii[0])
        item.update(status="跨小拐点 · 细分待确认" if skipped else "细粒度 · 细分待确认",
                    wave_degree=describe_degree(period),
                    subdivision=[], recognition_scope="coarse_geometry_only",
                    skipped_pivots=skipped, confirmation_radii=confirm_radii, scale_penalty=penalty)
        return item

    if _parent_seen is not None:
        eligible = defaultdict(list)
        for key, value in findings.items():
            family, indexes = key
            path, scales, penalty, skipped = value
            width = max(scales)
            if width < 2 or not skipped:
                continue
            identity = (SHAPES[family].name, "上行" if path[1].high else "下行",
                        tuple(bars[i]["date"] for i in indexes))
            if identity in _parent_seen:
                continue
            age = len(bars) - 1 - indexes[-1]
            eligible[family].append(((age // max(2, width), -width, penalty, -len(scales), indexes),
                                     (key, value)))
        return {"parent_history": [candidate(entry)
                for family in SHAPES
                for _, entry in sorted(eligible[family], key=lambda row: row[0])[:PARENT_PER_FAMILY]]}

    def shortlist(pool):
        groups = defaultdict(list)
        for key, item in pool.items():
            family, indexes = key
            groups[(family, indexes[-1])].append((key, item))
        buckets = {family: sorted((values for (k, _), values in groups.items() if k == family),
                                  key=lambda values: -values[0][0][1][-1]) for family in SHAPES}
        first = []
        for i in range(3):
            for values in buckets.values():
                if i < len(values):
                    first.append(min(values[i], key=rank))
        first_keys = {key for key, _ in first}
        extra = {}
        for key, value in pool.items():
            if key in first_keys:
                continue
            kind, indexes = key
            bucket = kind, indexes[-1], (indexes[-1] - indexes[0]).bit_length()
            pair = key, value
            if bucket not in extra or rank(pair) < rank(extra[bucket]):
                extra[bucket] = pair
        return first + sorted(extra.values(), key=lambda pair: (-pair[0][1][-1], rank(pair)))

    crossed = {key: item for key, item in findings.items() if item[3]}
    fine = {key: item for key, item in findings.items() if not item[3]}
    selected = (shortlist(crossed) + shortlist(fine))[:DISPLAY_LIMIT]

    candidates = list(map(candidate, selected))

    # Compact secondary drill-down for recent terminal pivots. Group by
    # interval so one start's many variants cannot hide another plausible
    # start. The user selects a range; every path is still drawn by the engine.
    ranges = defaultdict(list)
    for (kind, indexes), evidence in findings.items():
        ranges[(kind, indexes[0], indexes[-1])].append(((kind,indexes), evidence))
    range_keys = _bounded_range_keys(ranges, RANGE_LIMIT)
    compact = []
    for kind, start, end in range_keys:
        rows = []
        for _, (path, _, _, skipped) in sorted(ranges[(kind,start,end)], key=rank)[:RANGE_VARIANTS]:
            rows.append(_compact_path(path, skipped))
        compact.append({"family":kind,"start":start,"end":end,"paths":rows})

    out = {"candidates":candidates,"ranges":compact,"range_limit_reached":len(ranges)>len(range_keys),
           "candidate_count":len(findings),"lanes":runs,"scope":"price_geometry_only"}
    if history_reserve:
        out["history_reserve"] = list(map(candidate, _history_representatives(findings, selected, rank)))
    if diagnostic:
        out["paths"] = [(kind, tuple(bars[i]["date"] for i in indices)) for kind,indices in findings]
        out["path_lanes"] = {key: frozenset(item[1]) for key,item in findings.items()}
        out["lane_limits"] = lane_limits
    return out


def coarse_wave_stability(bars, *, period=None, history_reserve=False):
    """Verify a fixed path on neighboring radii, without rediscovering it."""
    base = coarse_wave_recognition(bars, period=period, history_reserve=history_reserve)
    visible = [*base["candidates"], *base.get("history_reserve", ())]
    _mark_radius_stability(bars, visible)
    return base


def _mark_radius_stability(bars, rows):
    if not rows:
        return

    @lru_cache(None)
    def coordinates(radius):
        return {(point.index, point.high, point.price) for point in pivot_events(bars, radius)}

    dates = {row["date"]: i for i, row in enumerate(bars)}
    for row in rows:
        up = row["direction"] == "上行"
        path = [(dates[point["date"]], up == (i % 2 == 1), point["price"])
                for i, point in enumerate(row["points"])]
        checks = {}
        for radius in (row["radius"] - 1, row["radius"] + 1):
            if radius <= 0:
                continue
            # A discovered path has already passed the identical OHLC leg
            # envelope and grammar at these exact coordinates. Neither test
            # depends on radius. Only confirmation of the very same extrema
            # remains; shortlist limits and adjacency exclusions are irrelevant.
            observed = coordinates(radius)
            missing = [point for point in path if point not in observed]
            if not missing:
                status = "matched"
            elif any(i < radius or i + radius < len(bars) for i, _, _ in missing):
                status = "not_matched"
            else:
                status = "pending_confirmation"
            checks[str(radius)] = status
        verdict = ("untested" if "pending_confirmation" in checks.values()
                   else "param_sensitive" if "not_matched" in checks.values() else "stable")
        row["radius_stability"] = {"status": verdict, "neighbors": checks,
                                   "scope": "coarse_geometry_same_endpoints_only"}
