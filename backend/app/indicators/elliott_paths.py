"""Exact bounded-leg paths over confirmed pivot extrema."""


def leg_envelope_holds(left, right, axis):
    """Confirm each interior OHLC bar lies inside the two admitted endpoints."""
    if right.index <= left.index:
        return False
    if right.index == left.index + 1:
        return True
    low, high = axis.interval(left.index + 1, right.index - 1)
    return min(left.price, right.price) <= low <= high <= max(left.price, right.price)


def reachable_paths(nodes, count):
    """Yield exhaustive paths in ascending index order using backward bitsets.

    A valid leg's endpoints bound every intervening extremum. Once prices
    occur strictly on both sides of its left endpoint, no later endpoint can
    make that leg valid. The inclusive range preserves equal extrema.
    """
    terminal = len(nodes) - 1
    if count < 1 or terminal < count:
        return
    edges = [[] for _ in nodes]
    reachable = [0] * len(nodes)
    reachable[terminal] = 1
    mask = (1 << count) - 1
    for i in range(terminal - 1, -1, -1):
        left = nodes[i]
        price = left.price
        low = high = price
        for j in range(i + 1, terminal + 1):
            right = nodes[j]
            low, high = min(low, right.price), max(high, right.price)
            if low < price < high:
                break
            if left.high == right.high:
                continue
            if min(price, right.price) != low or max(price, right.price) != high:
                continue
            tail = reachable[j] & mask
            if tail:
                edges[i].append(j)
                reachable[i] |= tail << 1
    if not reachable[0] & (1 << count):
        return

    def visit(i, remaining, path):
        if remaining == 0:
            if i == terminal:
                yield tuple(nodes[j] for j in path)
            return
        bit = 1 << (remaining - 1)
        for j in edges[i]:
            if reachable[j] & bit:
                yield from visit(j, remaining - 1, (*path, j))

    yield from visit(0, count, (0,))
