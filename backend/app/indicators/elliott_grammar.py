"""Recursive rule profile ew-888-cash-v2, PR #8 framework §§5.3,6.1.

Rule validation is independent of candidate generation. Partition search
memoizes interval/family states (NexusHero WaveGrammarParser approach).
The root is conditional until its parent position is supplied.
"""
from bisect import bisect_left, bisect_right
from collections import OrderedDict
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from itertools import pairwise, product
from math import lcm
from hashlib import sha256
import json

from app.indicators.elliott_guidelines import guideline_score
from app.indicators.theory_rulebook import EW

PROFILE = "ew-888-cash-v2"
R = ("Z", "F", "T", "MZ", "CMB")
NO_T = tuple(k for k in R if k != "T")
FAMILIES = ("I", "L", "E", *R)


def child_templates(kind, count, final=True):
    if kind == "I" and count == 5:
        return [(("I", "L"), NO_T, ("I",), R, ("I", "E"))]
    if kind == "L" and count == 5:
        return [(("Z",),)*5, (("I",), ("Z",), ("I",), ("Z",), ("I",))]
    if kind == "E" and count == 5:
        return [(("Z",),)*5] if final else []
    if kind == "Z" and count == 3:
        return [(("I", "L"), R, ("I", "E") if final else ("I",))]
    if kind == "F" and count == 3:
        return [(NO_T, R, ("I", "E") if final else ("I",))]
    if kind == "T" and count == 5:
        base = [("Z",)]*5
        result = [tuple(base)]
        for i in range(5):
            result.append(tuple(("MZ",) if j == i else x for j,x in enumerate(base)))
        result.append(tuple(base[:4]+[("T",)]))
        return result
    if kind in ("MZ", "CMB") and count in (3,5):
        action = ("Z",) if kind == "MZ" else ("Z","F")
        last = ("Z",) if kind == "MZ" else ("Z","F","T")
        return [tuple(action if i % 2 == 0 else R if i == count-2 else NO_T
                      for i in range(count-1))+(last,)]
    return []


_GEOMETRY_LEGS = {kind: tuple(n for n in (3, 5) if child_templates(kind, n)) for kind in FAMILIES}


def compound_identity(kind, legs):
    if kind in ("MZ", "CMB") and legs in (3, 5):
        return {"structure_id": ("zigzag" if kind == "MZ" else "combination")
                                + ("_double" if legs == 3 else "_triple"),
                "child_roles": ["W", "X", "Y"] if legs == 3 else ["W", "X1", "Y", "X2", "Z"]}
    return {}


def valid_children(kind, children, final=True):
    if not any(all(c in options for c, options in zip(children, template, strict=True))
               for template in child_templates(kind, len(children), final)):
        return False
    if kind == "CMB":
        actions = children[::2]
        return actions.count("Z") <= 1 and actions.count("T") <= 1
    return True


def allowed_parent(kind, role):
    if role is None:
        return None
    parts = role.split(".")
    if len(parts) != 2:
        return False
    parent, slot = parts
    if parent == "I":
        if slot not in ("1", "2", "3", "4", "5"):
            return False
        index = int(slot)-1
        return 0 <= index < 5 and kind in child_templates("I",5)[0][index]
    if parent in ("Z","F"):
        return slot in ("A", "B", "C") and kind in child_templates(parent,3)[0]["ABC".index(slot)]
    if parent == "T":
        return slot in ("A", "B", "C", "D", "E") and (kind in ("Z","MZ") or (slot == "E" and kind == "T"))
    if parent in ("L","E"):
        return slot in ("1","2","3","4","5") and any(
            kind in tpl[int(slot)-1] for tpl in child_templates(parent,5))
    if parent in ("MZ","CMB"):
        if slot in ("X1","X"):
            return kind in NO_T
        if slot in ("X2", "Xfinal"):
            return kind in R
        if parent == "MZ":
            return slot in ("W","Y","Z") and kind == "Z"
        return slot in ("W","Y","Z","final") and (kind in ("Z","F") or (slot == "final" and kind == "T"))
    return False


@lru_cache(maxsize=32768)
def _price_fraction(text):
    return Fraction(text)


def _exact_price(value):
    return value if isinstance(value, Fraction) else _price_fraction(str(value))


def _flat_b_depth_ok(a, b):
    return a > 0 and 10 * b >= 9 * a


def flat_b_deep_enough(start, a, b):
    """Same exact 90% rule for an A/B-only developing scenario."""
    p, q, r = (_price_fraction(str(value)) for value in (start, a, b))
    return _flat_b_depth_ok(abs(q - p), abs(r - q))


def swing_price_pair(start, end):
    """Numerator and denominator of exp(abs(log(end/start)))."""
    return (start, end) if start > end else (end, start)


def _wave3_exceeds_peer(prices):
    """Frost/Prechter, Motive Waves: percentage movement greater than one peer.

    The ratio order equals absolute log-amplitude order for three same-direction
    legs. A tie at the minimum is not greater than a peer; arithmetic points
    can produce a different ordering.
    """
    high1, low1 = swing_price_pair(prices[0], prices[1])
    high3, low3 = swing_price_pair(prices[2], prices[3])
    high5, low5 = swing_price_pair(prices[4], prices[5])
    return high3 * low1 > high1 * low3 or high3 * low5 > high5 * low3


def projected_wave5_respects_wave3(prices):
    """Apply the completed motive rule to a proposed sixth price endpoint."""
    points = tuple(_exact_price(price) for price in prices)
    return min(points) > 0 and _wave3_exceeds_peer(points)


def _leg_ratio_exceeds(prices, a, b):
    """Exact ratio (log-amplitude) order between legs a and b of one pattern.

    Cross-multiplying the swing price pairs compares exp(log amplitudes)
    without rounding; a point-difference comparison can order the same two
    legs differently and must not classify wedges (EW-R03)."""
    high_a, low_a = swing_price_pair(prices[a], prices[a + 1])
    high_b, low_b = swing_price_pair(prices[b], prices[b + 1])
    return high_a * low_b > high_b * low_a


def geometry_inputs(prices, times=None, extrema=None):
    """Reuse immutable geometry subproblems across overlapping wave searches.

    Absolute time coordinates are translation invariant; the bounded parser
    still enumerates candidates in exactly the same order and charges every
    candidate against its own search budget.
    """
    points = tuple(_exact_price(p) for p in prices)
    axis = tuple(times) if times is not None else None
    if axis:
        axis = tuple(t-axis[0] for t in axis)
    ranges = (tuple(tuple(sorted(_exact_price(p) for p in pair)) for pair in extrema)
              if extrema is not None else None)
    # A canonical integer grid is exact and avoids repeatedly hashing rational
    # numbers in the shared memo. Uniform positive scaling preserves every rule.
    scale = lcm(*(p.denominator for p in points), *(p.denominator for pair in (ranges or ()) for p in pair))
    def grid(x):
        return x.numerator * (scale // x.denominator)
    return (tuple(grid(p) for p in points), axis,
            tuple(tuple(grid(p) for p in pair) for pair in ranges) if ranges is not None else None)


@lru_cache(maxsize=65_536)
def _grid_price(scale, value):
    """Convert an exact decimal to a shared axis grid, never round."""
    price = _exact_price(value)
    quotient, remainder = divmod(scale, price.denominator)
    if remainder:
        raise ValueError("价格不在声明的精确坐标网格内")
    return price.numerator * quotient


def axis_geometry_inputs(axis, prices, times, extrema):
    """Use the same exact integer grid as the recursive grammar."""
    scale = axis.decimal_scale
    exact = tuple(_exact_price(p) for p in prices)
    scale = lcm(scale, *(p.denominator for p in exact))
    # Extrema come from the axis and the endpoints; both are on this grid.
    points = tuple(_grid_price(scale, p) for p in exact)
    relative = tuple(t-times[0] for t in times)
    ranges = tuple(tuple(_grid_price(scale, p) for p in pair) for pair in extrema)
    return points, relative, ranges


def geometry_prepared(kind, prepared):
    return dict(_geometry_cached(kind, *prepared))


def _compound_geometry(kind, n, sign, start, end):
    # Compound corrections depend on net direction after alternation.
    # Their component families validate their own interval extrema.
    if sign * (end - start) <= 0:
        return {"status": "invalid", "reason": f"{EW.R07}:net_correction"}
    return {"status": "review_only" if kind == "CMB" and n == 5 else "geometry_pass",
            "subtype": "double" if n == 3 else "triple",
            "direction": "up" if sign > 0 else "down", "running_triangle": False}


def geometry(kind, prices, times=None, extrema=None):
    return geometry_prepared(kind, geometry_inputs(prices, times, extrema))


# Keep at least one complete 18,000-step ordinary search resident. The
# old 8,192-cell limit evicted the common prefix before the next K-line.
@lru_cache(maxsize=32_768)
def _geometry_cached(kind, prices, times=None, extrema=None):
    """Exact price ratios and line intersections, with explicit interval extrema."""
    p = prices
    n = len(p)-1
    if n not in _GEOMETRY_LEGS.get(kind, ()) or any(x <= 0 for x in p):
        return {"status":"invalid","reason":"shape_length_or_price"}
    t = tuple(range(len(p))) if times is None else tuple(times)
    if len(t) != len(p) or any(a >= b for a,b in pairwise(t)):
        return {"status":"invalid","reason":"time_order"}
    sign = 1 if p[1]>p[0] else -1
    q = tuple(sign*x for x in p)
    lengths = tuple((b-a)*(1 if i%2==0 else -1) for i,(a,b) in enumerate(pairwise(q)))
    if any(x <= 0 for x in lengths):
        return {"status":"invalid","reason":"direction_order"}
    if extrema is None:
        ranges = [tuple(sorted((a,b))) for a,b in pairwise(q)]
    else:
        if len(extrema)!=n:
            raise ValueError("每段均须提供极值")
        ranges = extrema if sign > 0 else tuple((-hi, -lo) for lo, hi in extrema)
        if any(lo>min(a,b) or hi<max(a,b) for (lo,hi),(a,b) in zip(ranges,pairwise(q),strict=True)):
            raise ValueError("区间极值必须覆盖端点")
    lo = [x[0] for x in ranges]
    hi = [x[1] for x in ranges]
    def invalid(reason):
        return {"status":"invalid","reason":reason}
    def gap(x):
        # Both line differences share a positive denominator; compare numerators.
        d1,d2=t[3]-t[1],t[4]-t[2]
        return ((q[1]*d1+(q[3]-q[1])*(x-t[1]))*d2
                -(q[2]*d2+(q[4]-q[2])*(x-t[2]))*d1)
    status, subtype = "geometry_pass", None
    if kind in ("I","L","E"):
        if lo[1]<=q[0] or lo[3]<=q[2] or q[3]<=q[1]:
            return invalid(f"{EW.R01}:retracement_or_wave3_endpoint")
        # Log is strictly increasing. Compare the exact price ratios to avoid
        # rounding away a tie or a genuine difference in the hard rule.
        if not _wave3_exceeds_peer(p):
            return invalid(f"{EW.R01}:wave3_not_strictly_longer")
        if kind=="I":
            if lo[3]<=hi[0]:
                return invalid(f"{EW.R01}:wave1_wave4_overlap")
            if q[5]<=q[3]:
                subtype="touch" if q[5]==q[3] else "short"
                if hi[4]>q[3]:
                    subtype,status="terminal_extreme_differs","review_only"
            else:
                subtype="regular"
        else:
            if not q[0]<lo[3]<hi[0]:
                return invalid(f"{EW.R03}:diagonal_overlap")
            g0=gap(t[2])
            g1=gap(t[5])
            if min(g0,g1)<=0:
                return invalid(f"{EW.R03}:crossed_wedge")
            if g1<g0 and _leg_ratio_exceeds(p,0,2) and _leg_ratio_exceeds(p,2,4) and _leg_ratio_exceeds(p,1,3):
                subtype="contracting"
            elif g1>g0 and _leg_ratio_exceeds(p,2,0) and _leg_ratio_exceeds(p,4,2) and _leg_ratio_exceeds(p,3,1):
                subtype="expanding"
                if kind=="E":
                    status="review_only"
            else:
                return invalid(f"{EW.R03}:wedge_shape")
            if q[5]<=q[3]:
                status="review_only"
    elif kind=="Z":
        if lo[1]<=q[0]:
            return invalid(f"{EW.R04}:B_origin")
        subtype="regular" if q[3]>q[1] else "short_C"
        if subtype!="regular":
            status="review_only"
    elif kind=="F":
        a,b=lengths[:2]
        if not _flat_b_depth_ok(a,b):
            return invalid(f"{EW.R05}:B_retracement_below_90_percent")
        # Admit only variants with geometric evidence. Boundary cases and the
        # project's rare running variant can be inspected but cannot prove a parent.
        status="review_only"
        if q[3]>q[1]:
            subtype,status=("expanded" if b>a else "regular"),"geometry_pass"
        elif b>a and q[0]<q[3]<q[1]:
            subtype="running"
        else:
            subtype, status = "unresolved", "review_only"
        if (q[2]>=q[0] and lo[1]<q[0]):
            status="review_only"
    elif kind=="T":
        g0=gap(t[2])
        g1=gap(t[5])
        if min(g0,g1)<=0 or q[5]<=q[0] or any(
                min(hi[i],hi[i+2])<=max(lo[i],lo[i+2]) for i in range(3)):
            return invalid(f"{EW.R06}:triangle_geometry")
        if q[3]<q[1] and q[2]<=q[4]<q[5]<q[3]:
            subtype="barrier" if q[2]==q[4] else "contracting"
        elif q[3]>q[1] and q[4]<q[2] and q[5]>q[3]:
            subtype="expanding"
        else:
            return invalid(f"{EW.R06}:triangle_variant")
    elif kind in ("MZ","CMB"):
        return _compound_geometry(kind, n, sign, p[0], p[-1])
    return {"status":status,"subtype":subtype,"direction":"up" if sign>0 else "down",
            "running_triangle":kind=="T" and q[2]<q[0]}


def _partition_endpoint_possible(kind, p):
    """Necessary endpoint inequalities, before expensive full-OHLC validation.

    This is only a rejection gate for parser partitions of supported lengths.
    Every retained partition still passes exact geometry including intervening
    extremes; a rejected partition consumes the same search budget as before.
    """
    direction = 1 if p[1] > p[0] else -1
    if kind in ("I", "L", "E"):
        # Each interval includes both endpoints, hence these failures can
        # never be repaired by any intervening high or low.
        if (direction * (p[2] - p[0]) <= 0 or direction * (p[4] - p[2]) <= 0
                or direction * (p[3] - p[1]) <= 0):
            return False
        if kind == "I" and direction * (p[4] - p[1]) <= 0:
            return False
        return _wave3_exceeds_peer(p)
    if kind == "Z":
        return direction * (p[2] - p[0]) > 0
    if kind == "F":
        return _flat_b_depth_ok(abs(p[1] - p[0]), abs(p[2] - p[1]))
    if kind == "T":
        if direction * (p[5] - p[0]) <= 0:
            return False
        q1, q2, q3, q4, q5 = (direction * value for value in p[1:])
        return ((q3 < q1 and q2 <= q4 < q5 < q3)
                or (q3 > q1 and q4 < q2 and q5 > q3))
    if kind in ("MZ", "CMB"):
        return direction * (p[-1] - p[0]) > 0
    raise ValueError("未知浪型分区")


def _partition_extension_possible(kind, prefix, terminal):
    """Check only the new endpoint of a previously admitted prefix.

    The caller descends only after this gate succeeds, and a terminal is
    fixed throughout one partition search. Earlier inequalities therefore
    remain true. All surviving complete partitions still undergo the same
    exact endpoint and full-OHLC checks and logical budget accounting.
    """
    size = len(prefix)
    if size < 2:
        return True
    sign = 1 if prefix[1] > prefix[0] else -1
    if (prefix[-1] - prefix[-2]) * sign * (1 if size % 2 == 0 else -1) <= 0:
        return False
    if size == 2:
        return kind not in ("T", "MZ", "CMB") or (terminal - prefix[0]) * sign > 0
    if kind in ("I", "L", "E"):
        if size == 3:
            return (prefix[2] - prefix[0]) * sign > 0
        if size == 4:
            return (prefix[3] - prefix[1]) * sign > 0
        if size == 5:
            return ((prefix[4] - prefix[2]) * sign > 0
                    and (kind != "I" or (prefix[4] - prefix[1]) * sign > 0))
    elif kind == "Z" and size == 3:
        return (prefix[2] - prefix[0]) * sign > 0
    elif kind == "F" and size == 3:
        return _flat_b_depth_ok((prefix[1] - prefix[0]) * sign,
                               (prefix[1] - prefix[2]) * sign)
    elif kind == "T":
        if size == 4:
            direction = (prefix[3] - prefix[1]) * sign
            end_gap = (terminal - prefix[3]) * sign
            return end_gap < 0 if direction < 0 else direction > 0 and end_gap > 0
        if size == 5:
            change = (prefix[4] - prefix[2]) * sign
            if (prefix[3] - prefix[1]) * sign < 0:
                return change >= 0 and (terminal - prefix[4]) * sign > 0
            return change < 0
    return True



def _retracement_prefix_possible(kind, prefix, prices, interval):
    """Reject only an already impossible reaction on the Zigzag swing path.

    Use the actual intervening OHLC, not just the swing endpoints. The rule
    is necessary for these families; platforms, triangles and combinations
    deliberately retain their full separate search space.
    """
    size = len(prefix)
    if kind not in ("I", "L", "E", "Z") or size not in (3, 5):
        return True
    if size == 5 and kind == "Z":
        return True
    sign = 1 if prices[prefix[1]] > prices[prefix[0]] else -1
    low, high = interval(prefix[-2], prefix[-1])
    reaction_low = low if sign > 0 else -high
    if reaction_low <= sign * prices[prefix[-3]]:
        return False
    if size == 5 and kind == "I":
        low, high = interval(prefix[0], prefix[1])
        first_high = high if sign > 0 else -low
        if reaction_low <= first_high:
            return False
    return True


def validate_pattern(kind, prices, children, parent_role=None, times=None, extrema=None, final=True):
    result=geometry(kind,prices,times,extrema)
    if result["status"]=="invalid":
        return result
    if allowed_parent(kind,parent_role) is False:
        return {"status":"invalid","reason":"parent_role"}
    if children is None:
        return {**result,"status":"insufficient","reason":"child_evidence"}
    if len(children)!=len(prices)-1 or not valid_children(kind,tuple(children),final):
        return {"status":"invalid","reason":f"{EW.G}:child_grammar"}
    if kind=="I" and result["subtype"] in ("short","touch") and children[-1]!="I":
        return {"status":"invalid","reason":f"{EW.R02}:truncated_fifth_requires_impulse"}
    if result["status"]!="geometry_pass":
        return result
    return {**result,"status":"confirmed" if parent_role is not None else "insufficient",
            "reason":None if parent_role is not None else "parent_role_unknown"}


@dataclass(frozen=True)
class _CellProof:
    nodes: tuple
    dependencies: tuple
    partitions: int
    combinations: int
    beam_pruned: bool
    depth_limited: bool
    origin: int


def _shift_nodes(nodes, shift):
    if not shift:
        return nodes
    shifted = {}
    def shift_node(node):
        identity = id(node)
        if identity not in shifted:
            span = node["span"]
            shifted[identity] = {**node, "span": {**span, "first_index": span["first_index"] + shift,
                                  "last_index": span["last_index"] + shift},
                "children": [shift_node(child) for child in node["children"]]}
        return shifted[identity]
    return tuple(shift_node(node) for node in nodes)


class WaveProofGraph:
    """Observation-local DAG of fully evaluated recursive grammar cells.

    A cell's dependencies and its own logical search cost are retained
    separately. Replaying a proof walks dependencies in their original order
    and charges only cells not yet present in the current logical search.
    This preserves finite budgets, candidate ordering and coverage reports.
    The graph owns one immutable chart. Checkpoints carry interval evidence,
    not the chart object; absolute pivot dates and exact adjacent extrema
    distinguish revised intervals, and nodes are rebased on replay.
    """
    def __init__(self, bars, max_cells=4096, max_weight=8*1024**2, *, checkpoint=None):
        self.bars = bars
        self.cells = OrderedDict()
        self.subdivision_cells = OrderedDict()
        self.max_cells = max_cells
        self.max_weight = max_weight
        self.weight = 0
        self.replayed = 0
        self.changed = False
        if checkpoint:
            nodes = []
            def restored_node(index):
                if type(index) is not int or not 0 <= index < len(nodes):
                    raise ValueError("波浪证据节点引用无效")
                return nodes[index]
            for node in checkpoint["nodes"]:
                nodes.append({**node, "children": [restored_node(i) for i in node["children"]]})
            for key, refs, deps, partitions, combinations, pruned, limited, origin in checkpoint["cells"]:
                self.put(tuple(key), _CellProof(tuple(restored_node(i) for i in refs), tuple(map(tuple, deps)), partitions,
                                                combinations, pruned, limited, origin))
            for key, proof in checkpoint.get("subdivision_cells", ()):
                self.put_subdivision(key, proof)
            self.changed = False

    def get_subdivision(self, key):
        proof = self.subdivision_cells.get(key)
        if proof is not None:
            self.subdivision_cells.move_to_end(key)
        return proof

    def put_subdivision(self, key, proof):
        if key in self.subdivision_cells:
            self.subdivision_cells.move_to_end(key)
            return
        # A direct leg proof is at most six pivot coordinates plus shape.
        # Keep this separate from the recursive grammar's bounded cell ledger.
        self.subdivision_cells[key] = proof
        while len(self.subdivision_cells) > 512:
            self.subdivision_cells.popitem(last=False)
        self.changed = True

    @staticmethod
    def cell_weight(key, proof):
        return 256 + 160*key[-2] + 128*len(proof.dependencies) + 2048*len(proof.nodes)

    def get(self, key):
        proof = self.cells.get(key)
        if proof is not None:
            self.cells.move_to_end(key)
        return proof

    def put(self, key, proof):
        if key in self.cells:
            self.cells.move_to_end(key)
            return
        weight = self.cell_weight(key, proof)
        if weight > self.max_weight or self.max_cells < 1:
            return
        while self.cells and (len(self.cells) >= self.max_cells or self.weight + weight > self.max_weight):
            old_key, old_proof = self.cells.popitem(last=False)
            self.weight -= self.cell_weight(old_key, old_proof)
        self.cells[key] = proof
        self.weight += weight
        self.changed = True

    def checkpoint(self):
        # Child references are written before their parents. Repeated recursive
        # evidence is stored once, without changing candidate order or costs.
        nodes = []
        indices = {}
        def node_index(node):
            identity = id(node)
            if identity not in indices:
                children = [node_index(child) for child in node["children"]]
                indices[identity] = len(nodes)
                nodes.append({**node, "children": children})
            return indices[identity]
        cells = [(key, [node_index(n) for n in proof.nodes], proof.dependencies, proof.partitions, proof.combinations,
                           proof.beam_pruned, proof.depth_limited, proof.origin)
                          for key, proof in self.cells.items()]
        return {"nodes": nodes, "cells": cells,
                "subdivision_cells": list(self.subdivision_cells.items())}

DEFAULT_PIVOT_LIMIT = 45


def grammar_window(bars, pivots):
    """All price/time evidence read by the default, non-endpoint parser."""
    selected = pivots[-DEFAULT_PIVOT_LIMIT:]
    origin = selected[0].index if selected else 0
    lattice = [(p.index - origin, p.price, p.high, p.confirmed_at - origin,
                bars[p.confirmed_at]["date"]) for p in selected]
    # A revision between pivots can invalidate an enclosing interval even
    # when every pivot survives. Unconfirmed trailing prices cannot do so.
    prices = [(b["date"], b["low"], b["high"])
              for b in bars[origin:selected[-1].index + 1]] if selected else []
    return origin, (len(pivots) > DEFAULT_PIVOT_LIMIT, lattice, prices)


def relocate_grammar(report, shift):
    if not shift:
        return report
    return {**report, **{key: list(_shift_nodes(report[key], shift))
                         for key in ("candidates", "review_candidates")}}


def parse_wave_grammar(bars, pivot_limit=DEFAULT_PIVOT_LIMIT, budget=18000, endpoint_query=None, families=FAMILIES, final=True, beam_width=4,
                       confirmed_lattice=None, confirmed_events=None, event_coordinates=None, event_indices=None,
                       interior_events=None, lattice_radius=1, max_depth=None, proof_graph=None,
                       sparse_partitions=False, prune_infeasible_partitions=False):
    """Search coherent trees on a shared fine-pivot lattice, not independent labels.

    ``budget`` may be an int or a shared ``SearchBudget``; a shared budget is
    charged the examined+combined work and marked exhausted on overrun.
    ``max_depth`` bounds grammar recursion: cells at the depth limit may
    still prove leaf-grain geometry but cannot claim recursive children.
    In an explicit endpoint audit, sparse_partitions meters each branch
    check and terminal trial instead of charging for unreachable leaves.
    """
    from app.indicators.elliott import confirmed_pivots, consolidate_pivots, pivot_events
    from app.indicators.theory_search_budget import SearchBudget

    if sparse_partitions and endpoint_query is None:
        raise ValueError("稀疏分支核验必须提供精确端点")
    if prune_infeasible_partitions and not sparse_partitions:
        raise ValueError("可行性剪枝须使用实际分支计量")
    if max_depth is not None and max_depth < 0:
        raise ValueError("递归深度上限不得为负")
    shared_budget = budget if isinstance(budget, SearchBudget) else None
    budget_limit = shared_budget.remaining if shared_budget is not None else budget
    if pivot_limit<4 or budget_limit<1 or beam_width<1:
        # The precise endpoint query may intentionally declare a too-small bound.
        if pivot_limit<1 or budget_limit<1 or beam_width<1:
            raise ValueError("搜索边界必须为正")
    budget = budget_limit
    def date_label(value):
        return value.isoformat() if hasattr(value, "isoformat") else value

    all_pivots=confirmed_pivots(bars,1) if confirmed_lattice is None else confirmed_lattice
    pivots=all_pivots[-pivot_limit:]
    examined=0
    combinations=0
    pruned_branches = skipped_logical_partitions = feasibility_pruned_branches = 0
    beam_pruned=False
    bounded=len(all_pivots)>pivot_limit
    endpoint_status = None
    if endpoint_query is not None:
        events = list(pivot_events(bars, 1)) if confirmed_events is None else confirmed_events
        by_coordinate = (event_coordinates if event_coordinates is not None else
                         {(date_label(bars[p.index]["date"]), p.price): p for p in events})
        start, end = [by_coordinate.get((date_label(target["date"]), target["price"])) for target in endpoint_query]
        pivots = []
        bounded = False
        if start is None or end is None:
            endpoint_status = "endpoint_not_confirmed_on_fine_axis"
        elif start.index >= end.index:
            endpoint_status = "endpoint_order_invalid"
        elif start.high == end.high:
            endpoint_status = "endpoint_direction_invalid"
        else:
            indices = event_indices if event_indices is not None else [p.index for p in events]
            interior = consolidate_pivots(iter(events[bisect_right(indices,start.index):bisect_left(indices,end.index)]))
            near_start = interior[0] if interior and interior[0].high == start.high else None
            near_end = interior[-1] if interior and interior[-1].high == end.high else None

            def exceeds(neighbor, anchor):
                return neighbor is not None and (
                    neighbor.price > anchor.price if anchor.high else neighbor.price < anchor.price
                )

            if exceeds(near_start, start) or exceeds(near_end, end):
                endpoint_status = "anchored_extreme_overrun"
            else:
                # Exact endpoints and full-resolution overrun checks remain
                # unchanged even on a coarser candidate lattice. Every edge
                # below is still checked against ALL intervening OHLC.
                if interior_events is not None:
                    interior = consolidate_pivots(p for p in interior_events if start.index < p.index < end.index)
                    near_start = interior[0] if interior and interior[0].high==start.high else None
                    near_end = interior[-1] if interior and interior[-1].high==end.high else None
                pivots = [start, *interior[int(near_start is not None):len(interior) - int(near_end is not None)], end]
                bounded = len(pivots) > pivot_limit
                endpoint_status = "pivot_limit" if bounded else "insufficient_fine_pivots" if len(pivots) < 4 else "exact"
                if bounded:
                    pivots = []
    from app.indicators.theory_compute import price_axis
    axis = price_axis(bars)
    exact_prices = tuple(_exact_price(p.price) for p in pivots)
    # Normalize once per price axis, then convert each pivot and interval only
    # once. Arbitrary-width integers preserve the decimal hard-rule boundaries.
    scale = lcm(axis.decimal_scale if len(pivots) >= 4 else 1, *(p.denominator for p in exact_prices))

    def units(price):
        return _grid_price(scale, price)

    prices = tuple(units(p) for p in exact_prices)
    bar_indices = tuple(p.index for p in pivots)
    exhausted=False
    graph = (proof_graph if not sparse_partitions and len(pivots) >= 4
             and proof_graph is not None and proof_graph.bars is bars else None)
    frames = []
    # The proof depends on pivot metadata, exact interval extrema, relative
    # elapsed bars and parser options. Absolute window indices are output
    # coordinates, not evidence. Include BOTH sides of each pivot bar because
    # an intermediate pivot may lie inside a larger hard-rule interval.
    lattice = tuple((date_label(bars[p.index]["date"]), p.price, p.high,
                     date_label(bars[p.confirmed_at]["date"]),
                     str(bars[p.index]["low"]), str(bars[p.index]["high"]))
                    for p in pivots) if graph is not None else ()
    @lru_cache(maxsize=8192)
    def own_score(kind, indices, subtype, child_families):
        points=[pivots[i] for i in indices]
        names={"I":"五浪推动","L":"倾斜三角","E":"倾斜三角","Z":"锯齿调整",
               "F":{"regular":"普通平台","expanded":"扩张平台","running":"顺势平台"}.get(subtype,""),
               "T":"扩张三角调整" if subtype=="expanding" else "收敛三角调整"}
        return guideline_score(names.get(kind,""),[p.price for p in points],
                               [p.index-points[0].index for p in points],
                               child_families).get("score",.5)

    @lru_cache(maxsize=8192)
    def endpoint_dates(indices):
        return tuple(date_label(bars[pivots[i].index]["date"]) for i in indices)

    def node(kind, indices, result, children, own, child_score, score):
        points=[pivots[i] for i in indices]
        return {"family":kind,"status":result["status"],"subtype":result["subtype"],
                **compound_identity(kind, len(indices)-1),
                "score":score,"own_score":own,"child_score":child_score,
                "span": {"first_index":points[0].index,"last_index":points[-1].index,"pivot_span":indices[-1]-indices[0]},
                "confirmed_at":max([date_label(bars[max(x.confirmed_at for x in points)]["date"]),
                                    *[child["confirmed_at"] for child in children]]),
                "direction":result["direction"],
                "endpoints":[{"date":date_label(bars[x.index]["date"]),"price":x.price,
                              "confirmed_at":date_label(bars[x.confirmed_at]["date"])} for x in points],
                "children":children,
                "compatible_parent_roles":[] if result["status"]=="review_only" else [role for role in ("I.1","I.2","I.3","I.4","I.5","Z.A","Z.B","Z.C","F.A","F.B","F.C","MZ.Xfinal","CMB.final") if allowed_parent(kind,role)]}
    @lru_cache(None)
    def interval(a,b):
        x,y=pivots[a],pivots[b]
        # Only interior bars count; endpoint bars contribute the selected
        # extremum, not their unordered opposite extremum.
        if y.index-x.index <= 1:
            return min(prices[a], prices[b]), max(prices[a], prices[b])
        lo, hi = axis.interval(x.index+1,y.index-1)
        return (min(prices[a], prices[b], units(_exact_price(lo))),
                max(prices[a], prices[b], units(_exact_price(hi))))

    @lru_cache(None)
    def proof_edge(i):
        return (bar_indices[i+1] - bar_indices[i], *(f.as_integer_ratio() for f in (Fraction(v, scale) for v in interval(i, i+1))))

    @lru_cache(maxsize=8192)
    def partition_prices(indices):
        return tuple(prices[i] for i in indices)

    @lru_cache(maxsize=8192)
    def partition_coordinates(indices):
        # Construct full interval coordinates only for endpoint-feasible
        # partitions. Families share identical immutable price evidence.
        start = bar_indices[indices[0]]
        return (tuple(bar_indices[i] - start for i in indices),
                tuple(interval(a, b) for a, b in pairwise(indices)))

    positive_axis = all(price > 0 for price in prices)

    def check_geometry(kind, indices):
        points = partition_prices(indices)
        # Prefix expansion already proved every alternating edge except
        # the terminal one. Keep its logical cost even on early rejection.
        sign = 1 if points[1] > points[0] else -1
        if sign * (points[-1] - points[-2]) <= 0:
            return None
        if positive_axis and kind in ("MZ", "CMB"):
            return _compound_geometry(kind, len(points)-1, sign, points[0], points[-1])
        if not _partition_endpoint_possible(kind, points):
            return None
        times, extrema = partition_coordinates(indices)
        return _geometry_cached(kind, points, times if kind in ("T", "L", "E") else None, extrema)

    @lru_cache(maxsize=4096)
    def partition_count(span, n, min_leg):
        from math import comb
        remaining = span - n * min_leg
        return comb(remaining//2+n-1,n-1) if remaining >= 0 and remaining % 2 == 0 else 0

    @lru_cache(maxsize=2048)
    def child_span_possible(options, span):
        # The parser accepts a leaf of exactly its family length (except
        # compound families), or a partition with >=3 edges per child.
        return any(any((span == count and family not in ("MZ", "CMB")) or span >= count * 3
                       for count in _GEOMETRY_LEGS[family]) for family in options)

    def triangle_retracements_possible(indices, end):
        edges = len(indices) - 1
        if edges < 3:
            return True

        def overlap(a, b, c, d):
            low1, high1 = interval(a, b)
            low2, high2 = interval(c, d)
            return min(high1, high2) > max(low1, low2)

        if edges == 3:
            return overlap(*indices)
        return overlap(*indices[1:]) and overlap(*indices[2:], end)

    def partitions(kind,a,b,n,min_leg,dead,prefix=(),templates=()):
        # Branch-and-bound on the partial assignment. A rejected subtree
        # contributes its exact combinatorial size to the existing logical
        # search ledger, so finite-budget coverage and tie ordering stay
        # equivalent to the exhaustive enumeration.
        nonlocal exhausted, pruned_branches, skipped_logical_partitions, feasibility_pruned_branches
        prefix=(*prefix,a)
        if n==1:
            if b-a>=min_leg and (b-a)%2==1:
                yield (*prefix,b),1
            return
        for mid in range(a+min_leg,b-min_leg*(n-1)+1,2):
            count=partition_count(b-mid,n-1,min_leg)
            if not count:
                continue
            # Charge before evaluating the branch: stopping with zero
            # remaining work cannot perform an unmetered price-rule check.
            if sparse_partitions:
                yield None, 1
                if examined + combinations >= budget:
                    exhausted = True
                    return
            partial=(*prefix,mid)
            if (not _partition_extension_possible(kind, partition_prices(partial), prices[b])
                    or not _retracement_prefix_possible(kind, partial, prices, interval)):
                if sparse_partitions:
                    pruned_branches += 1
                    skipped_logical_partitions += count
                else:
                    yield None,count
                continue
            next_templates = templates
            if prune_infeasible_partitions:
                slot = len(prefix) - 1
                if templates and min_leg > 1:
                    next_templates = tuple(t for t in templates if child_span_possible(t[slot], mid-a)
                                           and (n != 2 or child_span_possible(t[slot+1], b-mid)))
                terminal_ok = (n != 2 or (prices[b]-prices[mid]) * (prices[partial[1]]-prices[partial[0]]) > 0)
                if ((templates and not next_templates) or not terminal_ok
                        or (kind == "T" and not triangle_retracements_possible(partial, b))):
                    feasibility_pruned_branches += 1
                    pruned_branches += 1
                    skipped_logical_partitions += count
                    continue
            yield from partitions(kind,mid,b,n-1,min_leg,dead,prefix,next_templates)
            # A completed child search can rule out every remaining split
            # below this prefix. Charge the exact size of the untouched tail
            # (the next first leg must be at least two edges longer).
            if dead and prefix in dead:
                remaining = partition_count(b-mid-2+min_leg, n, min_leg)
                if remaining:
                    yield None, remaining
                return
            if sparse_partitions and exhausted:
                return

    def rank(candidate):
        return (candidate["status"]!="recursive_pass",candidate["status"]=="review_only",
                -candidate["score"],-candidate["span"]["last_index"],candidate["span"]["first_index"])

    def beam_rank(identity, status, score):
        return status != "recursive_pass", status == "review_only", -score, identity

    def retain(best,kind,indices,result,children):
        nonlocal beam_pruned
        families=tuple(c["family"] for c in children)
        identity=(kind,endpoint_dates(indices),families)
        if any(key==identity for key,_ in best):
            return
        # Rank compact evidence before constructing a recursive output dict.
        # All children of retained nodes share their memoized subproof objects.
        own=own_score(kind,indices,result["subtype"],families)
        child_score=sum(c["score"] for c in children)/len(children) if children else .5
        score=round(.7*own+.3*child_score,6)
        order=beam_rank(identity,result["status"],score)
        if len(best)>=beam_width:
            beam_pruned=True
            if frames:
                frames[-1]["beam"] = True
            last_key,last=best[-1]
            if order>=beam_rank(last_key,last["status"],last["score"]):
                return
        best.append((identity,node(kind,indices,result,children,own,child_score,score)))
        best.sort(key=lambda pair: beam_rank(pair[0],pair[1]["status"],pair[1]["score"]))
        if len(best)>beam_width:
            best.pop()

    complete_cells = {}
    depth_limited = False

    def local_key(kind,a,b,final,depth):
        return (kind,a,b,final) if max_depth is None else (kind,a,b,final,depth)

    # All family/depth cells on the same interval share exact geometry.
    # Persist its canonical identity once instead of repeating whole pivot
    # lattices in every cell and recursively rebuilding those keys on load.
    @lru_cache(None)
    def interval_identity(a, b):
        evidence = (tuple(proof_edge(i) for i in range(a,b)), lattice[a:b+1])
        return sha256(json.dumps(evidence, separators=(",", ":"), allow_nan=False).encode()).hexdigest()

    def graph_key(kind,a,b,final,depth):
        return (kind, final, None if max_depth is None else max_depth-depth,
                beam_width, b-a+1, interval_identity(a,b))

    def replay(kind,a,b,final,depth):
        # First construct a bounded transaction against the local memo.
        # No global flags, counters or cells change until the cost fits.
        pending = {}
        p_cost = c_cost = 0
        pruned = limited = False
        remaining = budget - examined - combinations

        def visit(kind,x,y,final,depth):
            nonlocal p_cost,c_cost,pruned,limited
            key = local_key(kind,x,y,final,depth)
            if key in complete_cells or key in pending:
                return True
            proof = graph.get(graph_key(kind,x,y,final,depth))
            if proof is None:
                return False
            p_cost += proof.partitions
            c_cost += proof.combinations
            if p_cost+c_cost > remaining:
                return False
            for family,left,right,child_final,delta in proof.dependencies:
                if not visit(family,x+left,x+right,child_final,depth+delta):
                    return False
            pending[key] = _shift_nodes(proof.nodes, pivots[x].index - proof.origin)
            pruned |= proof.beam_pruned
            limited |= proof.depth_limited
            return True

        if visit(kind,a,b,final,depth):
            return pending,p_cost,c_cost,pruned,limited
        return None

    def parse(kind,a,b,final=True,depth=0):
        nonlocal examined,combinations,beam_pruned,depth_limited
        key = local_key(kind,a,b,final,depth)
        # Record the dependency even if this invocation already has the
        # child in its local memo. A later invocation may not have it.
        parent = frames[-1] if frames else None
        if parent is not None:
            parent["deps"].setdefault((kind,a-parent["a"],b-parent["a"],final,depth-parent["depth"]), None)
        if key in complete_cells:
            return complete_cells[key]
        if graph is None:
            cell = search_cell(kind,a,b,final,depth)
            if not exhausted:
                complete_cells[key] = cell
            return cell
        before_p,before_c = examined,combinations
        gkey = graph_key(kind,a,b,final,depth)
        reused = replay(kind,a,b,final,depth) if gkey in graph.cells and not exhausted else None
        if reused is not None:
            pending,p_cost,c_cost,pruned,limited = reused
            complete_cells.update(pending)
            examined += p_cost
            combinations += c_cost
            beam_pruned |= pruned
            depth_limited |= limited
            graph.replayed += len(pending)
            cell = complete_cells[key]
        else:
            frame = {"a":a,"depth":depth,"deps":{},"child_p":0,"child_c":0,"beam":False,"limited":False}
            frames.append(frame)
            try:
                cell = search_cell(kind,a,b,final,depth)
            finally:
                frames.pop()
            if not exhausted:
                complete_cells[key] = cell
                graph.put(gkey, _CellProof(cell,tuple(frame["deps"]),
                          examined-before_p-frame["child_p"],
                          combinations-before_c-frame["child_c"],
                          frame["beam"],frame["limited"],pivots[a].index))
        if parent is not None:
            parent["child_p"] += examined-before_p
            parent["child_c"] += combinations-before_c
        return cell

    def search_cell(kind,a,b,final,depth=0):
        nonlocal examined,combinations,exhausted,depth_limited
        if exhausted or b-a<3 or (b-a)%2==0:
            return ()
        best=[]
        # Many partitions share the same child interval. Resolve an option
        # set once per parent so its dependency edges and budget stay local.
        resolved = {}
        def kept():
            return tuple(c for _,c in best)
        for count in (3,5):
            templates=child_templates(kind,count,final)
            if not templates or count>b-a:
                continue
            # Preserve the project's strict leaf-grain contract: mixed
            # unresolved single legs cannot count as recursive proof.
            if b-a!=count and b-a<3*count:
                continue
            min_leg=1 if b-a==count else 3
            if not partition_count(b-a, count, min_leg):
                continue
            dead = set()
            for indices,logical_count in partitions(kind,a,b,count,min_leg,dead,templates=templates if prune_infeasible_partitions else ()):
                remaining=budget-examined-combinations
                if logical_count>remaining:
                    examined+=remaining
                    exhausted=True
                    return kept()
                examined+=logical_count
                if indices is None:
                    continue
                result=check_geometry(kind, indices)
                if result is None or result["status"] not in ("geometry_pass","review_only"):
                    continue
                if b-a==count:
                    if kind not in ("MZ","CMB"):
                        retain(best,kind,indices,{**result,"status":"review_only" if result["status"]=="review_only" else "leaf_grain"},[])
                    continue
                if max_depth is not None and depth>=max_depth:
                    depth_limited=True
                    if frames:
                        frames[-1]["limited"] = True
                    continue
                failed_by = 0
                for template in templates:
                    choices=[]
                    for j,((x,y),options) in enumerate(zip(pairwise(indices),template,strict=True)):
                        child_final=final and (kind not in ("MZ","CMB") or j==count-1)
                        slot = (x, y, options, child_final)
                        if slot in resolved:
                            if not resolved[slot]:
                                break
                            choices.append(resolved[slot])
                            continue
                        options=tuple(k for k in options if k!="E" or child_final)
                        found=[]
                        for k in options:
                            # For a fixed family, interval and parent slot,
                            # the highest-ranked child is sufficient for the
                            # parent's geometry/grammar and weighted score.
                            eligible=[c for c in parse(k,x,y,child_final,depth+1) if c["status"] in ("recursive_pass","leaf_grain")]
                            if eligible:
                                found.append(eligible[0])
                            if exhausted:
                                return kept()
                        resolved[slot] = found
                        if not found:
                            break
                        choices.append(found)
                    if len(choices)!=count:
                        failed_by = max(failed_by, len(choices) + 1)
                        continue
                    failed_by = count
                    for children in product(*choices):
                        if examined+combinations>=budget:
                            exhausted=True
                            return kept()
                        combinations+=1
                        kinds=tuple(c["family"] for c in children)
                        if not valid_children(kind,kinds,final):
                            continue
                        if kind=="I" and result["subtype"] in ("short","touch") and (
                                kinds[-1]!="I" or children[-1]["status"]=="leaf_grain"):
                            continue
                        retain(best,kind,indices,{**result,"status":
                            "review_only" if result["status"]=="review_only" else "recursive_pass"},list(children))
                # Only prune after every template actually failed. Explicit
                # endpoint audits meter individual visits, so preserve those.
                if not sparse_partitions and 0 < failed_by < count - 1:
                    dead.add(indices[:failed_by + 1])
        return kept()

    candidates = []
    partial = []
    coverage = {}
    if endpoint_query is not None and len(pivots) >= 4:
        end = len(pivots) - 1
        for kind in families:
            cell = parse(kind, 0, end, final)
            if exhausted:
                partial.extend(cell)
                break
            if cell:
                candidates.append(cell[0])
        coverage[end] = {"completed_starts": [] if exhausted else [0], "partial_start": 0 if exhausted else None}
    elif endpoint_query is None:
        ends = list(range(len(pivots) - 1, max(-1, len(pivots) - 4), -1))
        coverage = {end: {"completed_starts": [], "partial_start": None} for end in ends if end >= 3}
        # Visit equal spans across the recent endpoints before expanding any
        # single interval. The memoized cells keep child work shared.
        for span in range(3, len(pivots), 2):
            for end, visited in coverage.items():
                start = end - span
                if start < 0:
                    continue
                for kind in families:
                    cell = parse(kind, start, end, final)
                    if exhausted:
                        partial.extend(cell)
                        break
                    candidates.extend(cell)
                if exhausted:
                    visited["partial_start"] = start
                    break
                visited["completed_starts"].append(start)
            if exhausted:
                break
    candidates.sort(key=rank)
    review = [candidate for candidate in candidates if candidate["status"] == "review_only"]
    candidates = [candidate for candidate in candidates if candidate["status"] != "review_only"]
    if endpoint_query is None:
        # Surface distinct intervals first. Leave same-interval variants in the
        # available slots, without letting them displace other observed ranges.
        groups = {}
        for candidate in candidates:
            span = candidate["span"]
            groups.setdefault((span["first_index"], span["last_index"]), candidate)
        displayed = list(groups.values())[:12]
        selected = {id(row) for row in displayed}
        displayed.extend([row for row in candidates if id(row) not in selected][:12 - len(displayed)])
        displayed.sort(key=rank)
    else:
        groups = {(0, len(pivots) - 1): None} if candidates else {}
        displayed = candidates[:12]

    def label(index):
        return date_label(bars[pivots[index].index]["date"])

    covered_ranges = [
        {"end": label(end), "completed_starts": [label(i) for i in visit["completed_starts"]],
         "partial_start": label(visit["partial_start"]) if visit["partial_start"] is not None else None}
        for end, visit in coverage.items()
    ]
    if lattice_radius>1 and endpoint_query is not None:
        def annotate(node):
            return {**node,"status":"scale_geometry","lattice_radius":lattice_radius,
                    "proof_scope":"hard_geometry_on_full_ohlc_finer_tree_unproved",
                    "children":[annotate(child) for child in node["children"]]}
        displayed=[annotate(node) for node in displayed if node["status"]!="review_only"]
        bounded=True
        if displayed:
            endpoint_status="adaptive_scale_geometry"
    def tree_depth(candidate):
        return 1 + max((tree_depth(child) for child in candidate["children"]), default=0)
    if shared_budget is not None:
        shared_budget.record(examined+combinations, exhausted)
    meter = ({"partition_budget_mode": "branch_checks", "pruned_branches": pruned_branches,
              "skipped_logical_partitions": skipped_logical_partitions} if sparse_partitions else {})
    if prune_infeasible_partitions:
        meter.update(partition_budget_mode="feasible_branch_checks",
                     feasibility_pruned_branches=feasibility_pruned_branches)
    return {**meter, "profile":PROFILE,"pivot_radius":lattice_radius,"pivot_count":len(pivots),
            "max_depth":max_depth,"depth_limited":depth_limited,
            "proven_tree_depth":max((tree_depth(row) for row in displayed if row["status"]=="recursive_pass"), default=0),
            "completed_subproblems":len(complete_cells),
            "search_bounded":bounded or exhausted or beam_pruned or depth_limited,"partitions_examined":examined,
            "combinations_examined":combinations,"beam_width":beam_width,"beam_pruned":beam_pruned,
            "budget_exhausted":exhausted, "endpoint_status": endpoint_status,
            "primary":None,"root_role":"unknown","leaf_policy":"geometry_only_at_finest_pivot_grain",
            "candidates": displayed, "review_candidates": review[:12], "review_candidate_count": len(review), "covered_ranges": covered_ranges, "distinct_intervals": len(groups),
            "candidate_count":len(candidates),
            "partial_candidate_count":len(partial),
            "selection":"ranked_conditional_candidates_at_declared_leaf_grain"}
