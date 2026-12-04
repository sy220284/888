"""Exact bounded-leg paths over confirmed pivot extrema."""


def reachable_paths(nodes, count):
    """Yield the same ascending-index paths as exhaustive edge construction.

    A left endpoint that is strictly inside the running price range can never
    bound that range with any later right endpoint. A backward bitset DP keeps
    only edges that can reach the terminal in at most the required leg count.
    Equal extrema remain eligible; shape validation belongs to the caller.
    """
    terminal = len(nodes) - 1
    if count < 1 or terminal < count:
        return
    edges = [[] for _ in nodes]
    reachable = [0] * len(nodes)
    reachable[terminal] = 1  # bit zero: no remaining legs
    mask = (1 << count) - 1
    for i in range(terminal - 1, -1, -1):
        left = nodes[i]
        low = high = left.price
        for j in range(i + 1, terminal + 1):
            right = nodes[j]
            tail = reachable[j] & mask
            if tail and left.high != right.high and min(left.price, right.price) <= low <= high <= max(left.price, right.price):
                edges[i].append(j)
                reachable[i] |= tail << 1
            low, high = min(low, right.price), max(high, right.price)
            if low < left.price < high:
                break
    if not reachable[0] & (1 << count):
        return

    def visit(i, remaining, path):
        if not remaining:
            yield tuple(nodes[j] for j in path)
            return
        bit = 1 << (remaining - 1)
        for j in edges[i]:
            if reachable[j] & bit:
                yield from visit(j, remaining - 1, (*path, j))

    yield from visit(0, count, (0,))
