"""Causal whole-leg paths across finer pivots; observations, never projections."""
from collections import defaultdict
from functools import lru_cache
from itertools import pairwise
from math import log

from app.indicators.elliott import Shape, _record, pivot_events
from app.indicators.elliott_degree import describe_degree
from app.indicators.elliott_grammar import geometry
from app.indicators.theory_compute import price_axis

# Each radius gets its own budget. A dense fine lattice may not starve
# the slightly coarser lattice. Footprint is bounded even on oscillating data.
RADII = (2, 4, 8, 16, 1)
MAX_PIVOTS = 48
RECENT_ENDS = 6
PATH_BUDGET = 1800
DISPLAY_LIMIT = 8
RANGE_VARIANTS = 4
RANGE_LIMIT = 96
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
            if right.index - left.index > 1:
                inner_low, inner_high = axis.interval(left.index + 1, right.index - 1)
                if inner_low < low or inner_high > high:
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


def coarse_wave_recognition(bars, *, period=None, diagnostic=False, radii=RADII):
    """Keep both legacy adjacent pivots and coarser OHLC-validated hypotheses.

    Search complete ordinary impulses and zigzag price skeletons only. Do
    not claim the children, predict the next move, or edit legacy voting.
    """
    lengths = ((6, "I"), (4, "Z"))
    axis = price_axis(bars)
    findings = {}
    runs = []
    lane_limits = {}
    for radius in radii:
        events = list(pivot_events(bars, radius))
        pivots = events[-MAX_PIVOTS:]
        pred = _legs(pivots, axis)
        count = 0
        exhausted = False
        ceiling = PATH_BUDGET
        truncated = False

        @lru_cache(None)
        def reach(index):
            return 1 + max((reach(i) for i in pred[index]), default=0)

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
            # The ordinary adjacent recognizer runs radii 2/4/8/16 only.
            # Radius 1 is an independent fine-scale geometry lane: excluding
            # its adjacent paths creates a real coverage hole (notably for
            # short monthly histories) even with every pivot confirmed.
            # The same exact OHLC envelope/hard-rule gate still applies.
            if radius != 1 and all(b - a == 1 for a, b in pairwise(indices)):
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
        quota = PATH_BUDGET // len(lengths) // RECENT_ENDS
        for length, kind in lengths:
            for end in range(len(pivots) - 1, max(-1, len(pivots) - RECENT_ENDS - 1), -1):
                if reach(end) >= length:
                    ceiling = count + quota
                    exhausted = False
                    visit((end,), length, kind)
                    truncated |= exhausted
        lane_limits[radius] = (pivots[0].index, pivots[-RECENT_ENDS:][0].index) if pivots else None
        runs.append({"radius":radius,"pivots":len(pivots),"examined":count,
                     "pivot_window_limited":len(events)>MAX_PIVOTS,"exhausted":truncated})

    # Keep the cross-pivot shortlist independent of the new adjacent
    # fine-scale lane. Otherwise extra radius-one endpoints can displace
    # previously visible cross-pivot paths even though search still finds them.
    def rank(pair):
        (family, indexes), (_, radii, penalty, _) = pair
        return (penalty, -len(radii), -(indexes[-1] - indexes[0]), family, indexes)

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

    candidates = []
    for (kind, _), (path, radii, penalty, skipped) in selected:
        item = _record(path, SHAPES[kind], bars, radii[0])
        item.update(status="跨小拐点 · 细分待确认" if skipped else "细粒度 · 细分待确认",
                    wave_degree=describe_degree(period),
                    subdivision=[], recognition_scope="coarse_geometry_only",
                    skipped_pivots=skipped, confirmation_radii=radii, scale_penalty=penalty)
        candidates.append(item)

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
            rows.append({"up":not path[0].high, "at":[(p.index,p.confirmed_at) for p in path],
                         "skipped":skipped})
        compact.append({"family":kind,"start":start,"end":end,"paths":rows})

    out = {"candidates":candidates,"ranges":compact,"range_limit_reached":len(ranges)>len(range_keys),
           "candidate_count":len(findings),"lanes":runs,"scope":"price_geometry_only"}
    if diagnostic:
        out["paths"] = [(kind, tuple(bars[i]["date"] for i in indices)) for kind,indices in findings]
        out["path_lanes"] = {key: frozenset(item[1]) for key,item in findings.items()}
        out["lane_limits"] = lane_limits
    return out


def coarse_wave_stability(bars, *, period=None):
    """Diagnostic only. Exact endpoints, bounded search, no votes or penalties."""
    base = coarse_wave_recognition(bars, period=period, diagnostic=True)
    visible = base["candidates"]
    if visible:
        # Create only the additional lanes needed by the visible shortlist.
        vicinity = {k for row in visible for k in (row["radius"]-1,row["radius"]+1) if k > 0}
        extra = tuple(sorted(vicinity-set(RADII)))
        compared = coarse_wave_recognition(bars, period=period, diagnostic=True, radii=extra) if extra else None
        coverage = {lane["radius"]: lane for lane in base["lanes"]}
        limits = dict(base["lane_limits"])
        paths = dict(base["path_lanes"])
        if compared:
            coverage.update((lane["radius"],lane) for lane in compared["lanes"])
            limits.update(compared["lane_limits"])
            for key, value in compared["path_lanes"].items():
                paths[key] = paths.get(key, frozenset()) | value
        dates = {row["date"]: i for i, row in enumerate(bars)}
        families = {shape.name: kind for kind, shape in SHAPES.items()}
        for row in visible:
            indexes = tuple(dates[point["date"]] for point in row["points"])
            available = paths.get((families[row["pattern"]], indexes), ())
            checks = {}
            for radius in (row["radius"]-1, row["radius"]+1):
                if radius <= 0:
                    continue
                lane = coverage[radius]
                edges = limits[radius]
                if radius in available:
                    status = "matched"
                elif indexes[-1]+radius >= len(bars):
                    status = "pending_confirmation"
                elif lane["exhausted"] or (edges and ((indexes[0] < edges[0] and lane["pivot_window_limited"])
                                                      or (indexes[-1] < edges[1] and lane["pivots"]>RECENT_ENDS))):
                    status = "search_incomplete"
                else:
                    status = "not_matched"
                checks[str(radius)] = status
            verdict = ("untested" if any(v in ("pending_confirmation","search_incomplete") for v in checks.values())
                       else "param_sensitive" if "not_matched" in checks.values() else "stable")
            row["radius_stability"] = {"status": verdict, "neighbors": checks,
                                       "scope": "coarse_geometry_same_endpoints_only"}
    return {k:v for k,v in base.items() if k not in ("path_lanes","paths","lane_limits")}
