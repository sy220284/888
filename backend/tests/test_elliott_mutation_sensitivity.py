"""2.4 lightweight mutation check (documented choice).

Full mutmut integration is disproportionate for this suite; instead these
tests prove the hard-rule tests are mutation-sensitive: each test applies a
classic operator mutation to a hard-rule helper (tie-breaking <=/>= swap,
threshold relaxation) and asserts the mutated implementation flips a known
boundary verdict. If a future refactor makes a mutation survive (no flip),
the corresponding rule test has become vacuous and must be strengthened.
"""
import app.indicators.elliott_grammar as grammar
from app.indicators.elliott_grammar import geometry


def test_wave3_tie_mutation_would_flip_verdict(monkeypatch):
    # Log lengths of waves 1 and 3 are exactly tied here; wave 3 must NOT be
    # strictly longer, so the strict rule rejects it.
    prices = [100, 120, 105, 126, 121, 151]
    assert geometry("I", prices)["status"] == "invalid"
    original = grammar._wave3_exceeds_peer

    def mutant(points):
        # >= instead of >: a tied wave 3 now "exceeds" its peer.
        from app.indicators.elliott_grammar import swing_price_pair
        high1, low1 = swing_price_pair(points[0], points[1])
        high3, low3 = swing_price_pair(points[2], points[3])
        high5, low5 = swing_price_pair(points[4], points[5])
        return high3 * low1 >= high1 * low3 or high3 * low5 >= high5 * low3

    monkeypatch.setattr(grammar, "_wave3_exceeds_peer", mutant)
    grammar._geometry_cached.cache_clear()
    assert geometry("I", prices)["status"] != "invalid"
    monkeypatch.undo()
    grammar._geometry_cached.cache_clear()
    assert grammar._wave3_exceeds_peer is original


def test_flat_depth_threshold_mutation_would_flip_verdict(monkeypatch):
    # B retraces 89.95% of A: below the 90% hard floor, hence invalid.
    prices = [100, 80, 97.99, 78]
    assert geometry("F", prices)["status"] == "invalid"

    def mutant(a, b):
        return 10 * b >= 8 * a  # 90% floor relaxed to 80%

    monkeypatch.setattr(grammar, "_flat_b_depth_ok", mutant)
    grammar._geometry_cached.cache_clear()
    assert geometry("F", prices)["status"] == "geometry_pass"
    monkeypatch.undo()
    grammar._geometry_cached.cache_clear()
