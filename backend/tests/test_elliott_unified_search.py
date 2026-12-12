"""The fast swing search must be lossless against the original grammar."""
import json
from datetime import date, timedelta
from pathlib import Path
from random import Random

from app.indicators import elliott
from app.indicators import elliott_grammar as grammar
from app.indicators.theory_compute import theory_scope


def _bars(seed, length=100):
    rng = Random(seed)
    return [
        {"date": (date(2025, 1, 1) + timedelta(days=i)).isoformat(),
         "open": p, "close": p, "high": p + .1, "low": p - .1,
         "volume": 100.}
        for i in range(length)
        for p in [100 + (-1)**i * rng.randrange(2, 38)]
    ]


def test_multiscale_lattice_shares_causal_events_and_retains_raw_endpoints():
    bars = _bars(7)
    with theory_scope():
        lattice = elliott.swing_lattice(bars)
        assert elliott.swing_lattice(bars) is lattice
        for radius in (1, 2, 4, 8, 16, 32):
            events = lattice.events(radius)
            assert lattice.events(radius) is events
            assert tuple(elliott.pivot_events(bars, radius)) == events
            assert tuple(elliott.confirmed_pivots(bars, radius)) == lattice.swings(radius)
            assert all(p.confirmed_at == p.index + radius < len(bars) for p in events)
            assert all(a.high != b.high for a,b in zip(lattice.swings(radius), lattice.swings(radius)[1:], strict=False))
        prefix = bars[:-1]
        old = elliott.swing_lattice(prefix)
        assert old is not lattice
        assert old.events(1) == tuple(p for p in lattice.events(1) if p.confirmed_at < len(prefix))
        revised = [{**b, "high": b["high"] + 100} if i == 5 else b for i,b in enumerate(bars)]
        assert elliott.swing_lattice(revised).events(1) != lattice.events(1)


def test_fast_retracement_gate_preserves_real_and_dense_grammar_results(monkeypatch):
    fixture = Path(__file__).parent / "fixtures" / "theory_manual" / "ai_market_review.json"
    charts = [case["bars"] for case in json.loads(fixture.read_text())["charts"].values()]
    charts += [_bars(seed) for seed in range(6)]
    budgets = (47, 700, 18000)

    def evaluate():
        out = []
        for bars in charts:
            with theory_scope():
                for budget in budgets:
                    out.append(grammar.parse_wave_grammar(bars, budget=budget))
        return out

    optimized = evaluate()
    monkeypatch.setattr(grammar, "_retracement_prefix_possible", lambda *args: True)
    assert optimized == evaluate()


def test_exact_retracement_gate_uses_interior_extremes_both_directions():
    # Endpoints alone permit wave 2, but a hidden wick crossed its origin.
    for sign in (1, -1):
        prices = [200 + sign * value for value in (100, 120, 110, 140, 125)]
        def interval(a, b, prices=prices, sign=sign):
            values = [prices[a], prices[b]]
            if (a, b) == (1, 2):
                values.append(200 + sign * 99)
            return min(values), max(values)
        for kind in ("I", "L", "E", "Z"):
            assert not grammar._retracement_prefix_possible(kind, (0, 1, 2), prices, interval)
        for kind in ("F", "T", "MZ", "CMB"):
            assert grammar._retracement_prefix_possible(kind, (0, 1, 2), prices, interval)


def test_shared_connector_and_root_proof_graph_preserves_budgets():
    bars = _bars(88)
    graph = grammar.WaveProofGraph(bars)
    with theory_scope():
        lattice = elliott.swing_lattice(bars)
        events = lattice.events(1)
        query = elliott.endpoint_pivot_query(bars, events, proof_graph=graph)
        assert query["proof_graph"] is graph
        endpoints = tuple({"date": bars[p.index]["date"], "price": p.price} for p in events[-22:-4:17])
        for budget in (47, 700, 18000):
            grammar.parse_wave_grammar(bars, endpoint_query=endpoints, budget=budget, **query)
            assert grammar.parse_wave_grammar(bars, proof_graph=graph, budget=budget) == grammar.parse_wave_grammar(bars, budget=budget)
        assert graph.replayed > 0


def test_certified_chart_grammar_reused_across_process_cache_and_invalidated(tmp_path):
    from types import SimpleNamespace

    from app.services import three_theories as service

    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    calls = []
    def compute(bars, budget):
        calls.append((len(bars), budget))
        return grammar.parse_wave_grammar(bars, budget=budget)

    bars = _bars(88)
    for axis, budget in ((bars, 700), (bars, 700), (bars[:-1], 700), (bars[:-1], 47)):
        service._CHART_WORK.clear()
        result = service._shared_wave_grammar(repo, axis, service._content_digest(axis), budget,
                                              lambda axis=axis, budget=budget: compute(axis, budget))
        assert result == grammar.parse_wave_grammar(axis, budget=budget)
    assert calls == [(100, 700), (99, 700), (99, 47)]
    service._CHART_WORK.clear()


def test_sliding_grammar_relocates_nodes_but_rechecks_revised_prices(tmp_path):
    from types import SimpleNamespace
    from app.services import three_theories as service

    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    bars = _bars(71)
    shifted = bars[1:]
    revised = [dict(bar) for bar in shifted]
    revised[-9]["high"] += .03
    calls = []

    def compute():
        calls.append(len(axis))
        return grammar.parse_wave_grammar(axis, budget=1800)

    for axis in (bars, shifted, revised):
        service._CHART_WORK.clear()
        report = service._shared_wave_grammar(repo, axis, service._content_digest(axis), 1800, compute)
        assert report == grammar.parse_wave_grammar(axis, budget=1800)
    assert calls == [100, 99]
    service._CHART_WORK.clear()


def test_active_discovery_and_full_discovery_agree_even_with_tight_budgets():
    for seed in range(10):
        bars = _bars(seed)
        with theory_scope():
            full = elliott.wave_geometry_seed(bars)
            live = elliott.wave_geometry_seed(bars, active_only=True)
            assert list(live[2]) == [(k, v) for k, v in full[2] if v["developing"]]
            for budget in (0, 60_000):
                def active(geometry_seed):
                    return elliott.wave_scenarios(bars, period="day", selection_only=True,
                        geometry_seed=geometry_seed, subdivision_budget=budget)["active"]
                assert active(live) == active(full)
