"""Exhaustive equivalence for the exact bounded-leg path solver."""
from itertools import combinations
from random import Random

import pytest

from app.indicators import elliott
from app.indicators.elliott import Pivot
from app.indicators.elliott_paths import reachable_paths
from app.indicators.theory_search_budget import SearchBudget


def exhaustive(nodes, count):
    if len(nodes) <= count:
        return
    for mids in combinations(range(1, len(nodes) - 1), count - 1):
        indexes = (0, *mids, len(nodes) - 1)
        valid = True
        for i, j in zip(indexes, indexes[1:]):
            a, b = nodes[i], nodes[j]
            lo, hi = sorted((a.price, b.price))
            if a.high == b.high or any(not lo <= p.price <= hi for p in nodes[i + 1:j]):
                valid = False
                break
        if valid:
            yield tuple(nodes[i] for i in indexes)


def legacy_paths(nodes, count):
    """Independent oracle: original all-edge graph and exact-depth traversal."""
    terminal = len(nodes) - 1
    edges = [[] for _ in nodes]
    for i, left in enumerate(nodes[:-1]):
        low = high = left.price
        for j in range(i + 1, len(nodes)):
            right = nodes[j]
            if left.high != right.high and min(left.price, right.price) <= low <= high <= max(left.price, right.price):
                edges[i].append(j)
            low, high = min(low, right.price), max(high, right.price)

    def visit(i, remaining, path):
        if remaining == 0:
            if i == terminal:
                yield tuple(nodes[j] for j in path)
            return
        for j in edges[i]:
            yield from visit(j, remaining - 1, (*path, j))

    return list(visit(0, count, (0,)))


@pytest.mark.parametrize("count", [3, 5])
def test_exact_path_order_and_equal_extrema(count):
    rng = Random(20261204)
    for n in range(2, 15):
        for _ in range(100):
            nodes = [Pivot(i, rng.randrange(1, 10), bool(rng.getrandbits(1)), i) for i in range(n)]
            assert list(reachable_paths(nodes, count)) == legacy_paths(nodes, count) == list(exhaustive(nodes, count))


@pytest.mark.parametrize("count", [3, 5])
def test_child_path_keeps_legacy_logical_budget_and_first_match(monkeypatch, count):
    nodes = [Pivot(i, p, bool(i % 2), i) for i, p in enumerate([10, 20, 12, 25, 14, 30, 16, 35])]
    paths = list(exhaustive(nodes, count))
    edge_cost = len(nodes) * (len(nodes) - 1) // 2
    marker = object()
    for limit in range(edge_cost - 2, edge_cost + len(paths) + 3):
        visited = []

        def verify(path, *args):
            visited.append(path)
            return marker if len(visited) == 2 else None

        monkeypatch.setattr(elliott, "_child_pattern", verify)
        budget = SearchBudget(limit)
        result = elliott._child_path(nodes[0], nodes[-1], nodes[1:-1], count, budget=budget)
        admitted = min(len(paths), 2, max(0, limit - edge_cost))
        assert visited == paths[:admitted]
        assert budget.spent == min(limit, edge_cost + min(len(paths), 2))
        bounded = limit < edge_cost or (admitted < min(len(paths), 2))
        assert budget.exhausted == bounded == result[3]
        assert result[:2] == ((paths[1], marker) if admitted == 2 else (None, None))
