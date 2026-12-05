"""Shared SearchBudget adoption and explicit recursion depth for the grammar."""
from datetime import date, timedelta

from app.indicators.elliott_grammar import parse_wave_grammar
from app.indicators.theory_search_budget import SearchBudget

PRICES = [100, 120, 110, 140, 130, 150, 125, 138, 110, 125, 105, 140, 130, 155, 141, 160, 135, 145, 120, 132, 115]


def _bars():
    return [{"date": (date(2025, 1, 1) + timedelta(days=i)).isoformat(),
             "high": p + .1, "low": p - .1, "close": p} for i, p in enumerate(PRICES)]


def test_parse_charges_a_shared_search_budget():
    shared = SearchBudget(1000)
    result = parse_wave_grammar(_bars(), budget=shared)
    assert shared.spent == result["partitions_examined"] + result["combinations_examined"]
    assert shared.spent <= 1000


def test_parse_marks_shared_budget_exhausted():
    shared = SearchBudget(1)
    result = parse_wave_grammar(_bars(), budget=shared)
    assert result["budget_exhausted"]
    assert shared.exhausted


def test_max_depth_zero_forbids_recursive_proof_but_keeps_leaf_geometry():
    # Fractal impulse: every coarse leg is itself a small impulse, so the
    # unbounded search proves recursive children.
    prices = [100, 105, 102, 110, 107, 120, 115, 117, 110, 118, 114, 128, 124,
              140, 135, 137, 130, 138, 134, 150, 146, 148, 144]
    bars = [{"date": (date(2025, 1, 1) + timedelta(days=i)).isoformat(),
             "high": p + .1, "low": p - .1, "close": p} for i, p in enumerate(prices)]
    full = parse_wave_grammar(bars, budget=200_000)
    assert any(c["status"] == "recursive_pass" for c in full["candidates"])
    limited = parse_wave_grammar(bars, budget=200_000, max_depth=0)
    assert limited["max_depth"] == 0
    assert limited["depth_limited"] is True
    assert all(c["status"] != "recursive_pass" for c in limited["candidates"])
    assert limited["candidates"]  # leaf-grain geometry still surfaces
