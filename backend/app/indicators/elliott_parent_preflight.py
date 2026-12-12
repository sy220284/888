"""Bounded, structural root shortlist for diagnostics, not wave confirmation."""

from collections import Counter
from functools import lru_cache

from app.indicators.elliott_grammar import child_templates

PIVOT_LIMIT = 45
ROOTS = (("I", 5), ("Z", 3))


def _possible_child(kind, span):
    # Leaf-grain requires exactly the family length; compounds cannot be
    # leaves. A recursive search requires at least three edges per leg.
    return any(child_templates(kind, n) and (span >= 3*n or (span == n and kind not in ("MZ", "CMB")))
               for n in (3, 5))


@lru_cache(maxsize=2*PIVOT_LIMIT)
def legal_child_partitions(family, span):
    if not 0 < span < PIVOT_LIMIT:
        return ()
    root_size = dict(ROOTS)[family]
    if span < root_size*3 or span % 2 == 0:
        return ()
    legal = []
    for template in child_templates(family, root_size):
        widths = [tuple(n for n in range(3, span - 3*(root_size-1)+1, 2)
                        if any(_possible_child(kind, n) for kind in allowed)) for allowed in template]
        def assign(widths, i, remaining, prefix):
            if i == len(widths) - 1:
                if remaining in widths[i]:
                    legal.append((*prefix, remaining))
                return
            floor = sum(sub[0] for sub in widths[i+1:])
            for n in widths[i]:
                if n + floor > remaining:
                    break
                assign(widths, i + 1, remaining - n, (*prefix, n))

        if all(widths):
            assign(widths, 0, span, ())
    return tuple(dict.fromkeys(legal))


def preflight_jobs(pivots, *, max_jobs, limit):
    """Only reject necessary conditions on the declared alternating pivot axis.

    The first pass is metered separately from parsing. Even if a partition
    survives, only the native parser may assign a recursive proof.
    """
    if max_jobs < 1 or limit < 0:
        raise ValueError("invalid preflight bounds")
    pivots = tuple(pivots[-PIVOT_LIMIT:])
    jobs, rejected = [], Counter()
    spent = 0

    def finish(reason):
        return jobs, {"limit": limit, "spent": spent, "rejected": dict(rejected), "queued": len(jobs),
                     "search_incomplete": reason != "all_intervals", "stopped_by": reason}

    for span in range(13, len(pivots), 2):
        legal = {family: legal_child_partitions(family, span) for family, _ in ROOTS}
        for end in range(len(pivots)-1, span-1, -1):
            start = end-span
            p0, p1 = pivots[start], pivots[end]
            sign = 1 if p1.high else -1
            origin, terminal = sign*p0.price, sign*p1.price
            for family, _ in ROOTS:
                if spent >= limit:
                    return finish("budget")
                spent += 1
                if not legal[family]:
                    rejected["impossible_child_span"] += 1
                    continue
                if p0.high == p1.high or origin >= terminal:
                    rejected["ordinary_root_direction"] += 1
                    continue
                if family == "Z":
                    survives = False
                    for a, b, _ in legal[family]:
                        if spent >= limit:
                            return finish("budget")
                        spent += 1
                        wave_a, wave_b = sign*pivots[start+a].price, sign*pivots[start+a+b].price
                        if origin < wave_b < wave_a < terminal:
                            survives = True
                            break
                    if not survives:
                        rejected["zigzag_price_order"] += 1
                        continue
                jobs.append((family, p0, p1))
                if len(jobs) == max_jobs:
                    return finish("job_cap")
    return finish("all_intervals")
