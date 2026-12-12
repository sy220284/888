"""Compiled reversible Chan stroke construction for closed-bar F1 replay.

81/106 reproduce chan-lun-core 1.2.6; 2007-09-18 retains the local raw
extreme distance rule.  Only the unstable right edge is rolled back.
Each observation emits a bounded tail delta, never a full prefix matrix.
Segment/movement proof stays in the original upstream analyzers.
"""
from base64 import b64decode, b64encode

import numpy as np
from tivelo_backtest.research.matrix_features import njit

from chan import BI, sma_series
from chan.fx import FX

# Store only the populated prefixes. The packed binary representation is
# substantially smaller than nested JSON numbers and preserves exact binary64.
_STATE_LAYOUT = (("f8", ()), ("f8", ()), *(("i8", ()),)*6,
                 ("i8", (7,)), ("f8", (2,)), ("i8", ()),
                 ("i8", (4,)), ("i8", ()), ("i8", ()))


def _empty_state():
    arrays = tuple(np.empty((0, *shape), dtype=dtype) for dtype, shape in _STATE_LAYOUT)
    cp = np.zeros((1, 4), np.int64)
    cp[0, 0] = -1
    return (*arrays[:11], cp, *arrays[12:])


def _encode_state(state, count):
    return {"count": count, "arrays": [
        b64encode(a.astype("<" + dtype, copy=False).tobytes()).decode("ascii")
        for a, (dtype, _) in zip(state, _STATE_LAYOUT, strict=True)
    ]}


def _decode_state(encoded, first):
    if encoded["count"] != first:
        raise ValueError("Chan stroke checkpoint boundary mismatch")
    state = tuple(
        np.frombuffer(b64decode(value, validate=True), dtype="<" + dtype)
        .reshape((-1, *shape)).astype(dtype, copy=True)
        for value, (dtype, shape) in zip(encoded["arrays"], _STATE_LAYOUT, strict=True)
    )
    ng, nf, ne, count = len(state[0]), len(state[10]), len(state[8]), len(state[12])
    if (not 0 <= count <= nf <= ng <= first or not nf <= ne <= 2*first
            or any(len(a) != ng for a in state[:8])
            or len(state[9]) != ne or len(state[11]) != nf+1 or len(state[13]) != count):
        raise ValueError("invalid Chan stroke checkpoint shape")
    return state


@njit(cache=True, nogil=True)
def _snapshot(gh, gl, gs, ge, hs, ls, h_last, l_last, meta, values,
              stack, cp, starts, ends, ng, ne, nf, count):
    return (gh[:ng].copy(), gl[:ng].copy(), gs[:ng].copy(), ge[:ng].copy(),
            hs[:ng].copy(), ls[:ng].copy(), h_last[:ng].copy(), l_last[:ng].copy(),
            meta[:ne].copy(), values[:ne].copy(), stack[:nf].copy(), cp[:nf+1].copy(),
            starts[:count].copy(), ends[:count].copy())


@njit(cache=True, nogil=True)
def _stroke_events(high, low, ma, standard, first, resume, save_at, initial):
    n = len(high)
    gh = np.empty(n)
    gl = np.empty(n)
    gs = np.empty(n, np.int64)
    ge = np.empty(n, np.int64)
    hs = np.empty(n, np.int64)
    ls = np.empty(n, np.int64)
    h_last = np.empty(n, np.int64)
    l_last = np.empty(n, np.int64)
    # At most two recalculated fractals per observation, each immutable.
    meta = np.empty((2*n, 7), np.int64)
    values = np.empty((2*n, 2))
    stack = np.empty(n, np.int64)
    # checkpoint after each stable fractal: last, count, last BI endpoints
    cp = np.zeros((n+1, 4), np.int64)
    cp[0, 0] = -1
    starts = np.empty(n, np.int64)
    ends = np.empty(n, np.int64)
    # Delta: retained prefix, resulting length, up to 3 changed strokes.
    delta = np.full((n-first, 8), -1, np.int64)
    seed = np.empty((0, 2), np.int64)
    ng, nf, ne, count = len(initial[0]), len(initial[10]), len(initial[8]), len(initial[12])
    gh[:ng], gl[:ng] = initial[0], initial[1]
    gs[:ng], ge[:ng], hs[:ng], ls[:ng] = initial[2], initial[3], initial[4], initial[5]
    h_last[:ng], l_last[:ng] = initial[6], initial[7]
    meta[:ne], values[:ne] = initial[8], initial[9]
    stack[:nf], cp[:nf+1] = initial[10], initial[11]
    starts[:count], ends[:count] = initial[12], initial[13]
    if resume == first:
        seed = np.empty((count, 2), np.int64)
        seed[:, 0], seed[:, 1] = starts[:count], ends[:count]
    saved = initial
    for i in range(resume, n):
        h, l = high[i], low[i]
        append = ng == 0
        if ng:
            j = ng-1
            append = not ((gh[j] >= h and gl[j] <= l) or
                          (h >= gh[j] and l <= gl[j]))
        if append:
            j = ng
            ng += 1
            gh[j], gl[j] = h, l
            gs[j], ge[j], hs[j], ls[j] = i, i, i, i
            h_last[j], l_last[j] = i, i
        else:
            up = gh[j] >= gh[j-1] if ng >= 2 else h >= gh[j]
            if (up and h > gh[j]) or (not up and h < gh[j]):
                gh[j], hs[j], h_last[j] = h, i, i
            elif h == gh[j]:
                h_last[j] = i
            if (up and l > gl[j]) or (not up and l < gl[j]):
                gl[j], ls[j], l_last[j] = l, i, i
            elif l == gl[j]:
                l_last[j] = i
            ge[j] = i
        unstable = max(1, ng-(3 if append else 2))
        while nf and meta[stack[nf-1], 1] >= unstable:
            nf -= 1
        old_count = count
        last, count, a, b = cp[nf]
        offset = max(0, count-1)
        if count:
            starts[count-1], ends[count-1] = a, b
        for j in range(unstable, ng-1):
            top = (gh[j] > gh[j-1] and gh[j] > gh[j+1] and
                   gl[j] > gl[j-1] and gl[j] > gl[j+1])
            bot = (gh[j] < gh[j-1] and gh[j] < gh[j+1] and
                   gl[j] < gl[j-1] and gl[j] < gl[j+1])
            if not (top or bot):
                continue
            e = ne
            ne += 1
            kind = 1 if top else -1
            meta[e,0], meta[e,1], meta[e,2] = kind, j, ge[j]
            meta[e,3], meta[e,4], meta[e,5] = gs[j-1], ge[j+1], hs[j] if top else ls[j]
            meta[e,6] = h_last[j] if top else l_last[j]
            values[e,0] = gh[j] if top else max(gh[j-1],gh[j],gh[j+1])
            values[e,1] = min(gl[j-1],gl[j],gl[j+1]) if top else gl[j]
            if last < 0:
                last = e
            else:
                current = values[e,0] if top else values[e,1]
                previous = values[last,0] if meta[last,0] == 1 else values[last,1]
                further = current > previous if top else current < previous
                if meta[last,0] == kind:
                    if further:
                        if count and ends[count-1] == last:
                            ends[count-1] = e
                        last = e
                elif further and j-meta[last,1] >= (4 if standard == 81 else 3):
                    valid = True
                    if standard == 106:
                        valid = False
                        for k in range(meta[last,1],j+1):
                            m = ma[ge[k]]
                            if np.isfinite(m) and ((top and gh[k] >= m) or
                                                  (not top and gl[k] <= m)):
                                valid = True
                                break
                    elif standard == 2007:
                        valid = meta[e,5]-meta[last,6] >= 4
                    if valid:
                        starts[count], ends[count] = last, e
                        count += 1
                        last = e
            stack[nf] = e
            nf += 1
            cp[nf,0], cp[nf,1] = last, count
            if count:
                cp[nf,2], cp[nf,3] = starts[count-1], ends[count-1]
        # A stable prefix can only retain all strokes except its trailing BI.
        # Two reprocessed fractals can append at most two more BIs.
        if i == first - 1:
            seed = np.empty((count, 2), np.int64)
            seed[:, 0], seed[:, 1] = starts[:count], ends[:count]
        if i >= first and (count != old_count or offset < count):
            if count-offset > 3:
                raise ValueError("unexpected Chan tail width")
            delta[i-first,0], delta[i-first,1] = offset, count
            for k in range(offset,count):
                delta[i-first,2+2*(k-offset)] = starts[k]
                delta[i-first,3+2*(k-offset)] = ends[k]
        if i+1 == save_at:
            saved = _snapshot(gh, gl, gs, ge, hs, ls, h_last, l_last,
                              meta, values, stack, cp, starts, ends, ng, ne, nf, count)
    return meta[:ne], values[:ne], delta, seed, saved


def compiled_prefixes(raw, standard, *, changed_only=False, first=0, checkpoint=None, save_at=None):
    if standard not in ("81", "106", "2007-09-18"):
        raise ValueError("unsupported stroke standard")
    if not raw:
        return
    high = np.asarray([b["high"] for b in raw], dtype=np.float64)
    low = np.asarray([b["low"] for b in raw], dtype=np.float64)
    ma = np.asarray(sma_series([b["close"] for b in raw],5), dtype=np.float64) if standard == "106" else np.empty(0)
    if not 0 <= first <= len(raw):
        raise ValueError("invalid Chan replay boundary")
    if save_at is None:
        save_at = len(raw) if checkpoint is not None else -1
    if save_at != -1 and not first <= save_at <= len(raw):
        raise ValueError("invalid Chan checkpoint boundary")
    resume = first if checkpoint else 0
    initial = _decode_state(checkpoint, first) if checkpoint else _empty_state()
    meta, values, delta, seed, saved = _stroke_events(
        high, low, ma, 2007 if standard == "2007-09-18" else int(standard),
        first, resume, save_at, initial,
    )
    if checkpoint is not None:
        checkpoint.clear()
        checkpoint.update(_encode_state(saved, save_at))
    objects = {}
    def fractal(e):
        if e not in objects:
            kind, j, dt, first, end, _, _ = meta[e]
            objects[e] = FX("top" if kind == 1 else "bottom", raw[dt]["dt"],
                            float(values[e,0]), float(values[e,1]), int(j),
                            list(range(first,end+1)))
        return objects[e]
    def stroke(start, end):
        a, b = fractal(start), fractal(end)
        return BI("up" if b.kind == "top" else "down", a, b, a.bar_index, b.bar_index)

    def visible_tail(offset):
        return tuple((b.start_index, b.end_index, b.start_dt, b.end_dt, b.start_value, b.end_value)
                     for b in strokes[offset:-1])

    strokes = [stroke(start, end) for start, end in seed]
    for i, row in enumerate(delta, first):
        offset, count = row[:2]
        previous_visible = max(0, len(strokes) - 1)
        # The delta replaces at most three strokes. Compare just that tail
        # when its visible length is unchanged, never the entire prefix.
        changed = offset >= 0 and max(0, count - 1) != previous_visible
        compare = changed_only and not changed and 0 <= offset < previous_visible
        if compare:
            before = visible_tail(offset)
        if offset >= 0:
            del strokes[offset:]
            for k in range(count-offset):
                strokes.append(stroke(row[2+2*k], row[3+2*k]))
        if not changed_only:
            yield list(strokes)
            continue
        if changed or (compare and visible_tail(offset) != before) or i == len(raw)-1:
            yield i,list(strokes)
