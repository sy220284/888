import pytest
from test_elliott_sparse_search import zigzag

from app.indicators.elliott import confirmed_pivots, endpoint_pivot_query, pivot_events
from app.indicators.elliott_grammar import parse_wave_grammar
from app.indicators.elliott_parent_preflight import legal_child_partitions, preflight_jobs


def test_grammar_depth_sets_minimum_recursive_spans():
    assert legal_child_partitions("Z", 9) == ()
    assert legal_child_partitions("I", 19) == ()
    assert legal_child_partitions("Z", 13) == ((5, 3, 5),)
    assert legal_child_partitions("I", 21) == ((5, 3, 5, 3, 5),)
    assert legal_child_partitions("Z", 17) == ()


@pytest.mark.parametrize("sign", [1, -1])
def test_preflight_keeps_real_mirrored_positive_and_stays_bounded(sign):
    bars, ends = zigzag(sign)
    pivots = confirmed_pivots(bars, 1)
    jobs, receipt = preflight_jobs(pivots, max_jobs=48, limit=2000)
    q = [("Z", ends[0]["date"], ends[-1]["date"])]
    assert q[0] in [(family, bars[a.index]["date"], bars[b.index]["date"]) for family, a, b in jobs]
    assert receipt["spent"] <= receipt["limit"]
    limited, tight = preflight_jobs(pivots, max_jobs=48, limit=1)
    assert not limited
    assert tight["search_incomplete"] and tight["spent"] == 1
    report = parse_wave_grammar(bars, families=("Z",), endpoint_query=ends,
                                **endpoint_pivot_query(bars, tuple(pivot_events(bars, 1))))
    assert report["candidates"][0]["status"] == "recursive_pass"


@pytest.mark.parametrize("sign", [1, -1])
def test_an_impulse_with_all_five_native_children_reaches_the_queue(sign):
    values = [108, 100, 107, 104, 115, 110, 120, 113, 116, 112, 123, 118,
              142, 132, 154, 140, 145, 137, 146, 141, 159, 150, 168, 161]
    values = [200 + sign * (p - 100) for p in values]
    bars = [{"date": f"2025-01-{i+1:02d}", "open": p, "high": p+.01, "low": p-.01, "close": p}
            for i, p in enumerate(values)]
    pivots = confirmed_pivots(bars, 1)
    jobs, _ = preflight_jobs(pivots, max_jobs=48, limit=2000)
    root = next((a, b) for family, a, b in jobs if family == "I" and (a.index, b.index) == (1, 22))
    ends = [{"date": bars[p.index]["date"], "price": p.price} for p in root]
    parsed = parse_wave_grammar(bars, families=("I",), endpoint_query=ends,
                                sparse_partitions=True, prune_infeasible_partitions=True)
    assert parsed["candidates"][0]["status"] == "recursive_pass"


def test_price_gate_skips_three_leg_envelope_that_cannot_make_a_regular_zigzag():
    from app.indicators.elliott import Pivot

    # A downward terminal with upward boundary directions cannot be a regular Z.
    values = [100 if i % 2 == 0 else 110 for i in range(13)] + [99]
    points = [Pivot(i, p, bool(i % 2), i+1) for i, p in enumerate(values)]
    jobs, receipt = preflight_jobs(points, max_jobs=48, limit=100)
    assert not jobs
    assert receipt["rejected"]["ordinary_root_direction"] == 1


def test_preflight_is_opt_in_and_charges_selection_to_the_same_cap():
    from scripts.replay_elliott_parent_queue import chart_report

    bars, _ = zigzag(1)
    old = chart_report(bars, "day", budget=1_000, coverage_verified=True)
    experiment = chart_report(bars, "day", budget=1_000, coverage_verified=True, preflight=True)
    lane = experiment["shadow"].pop("preflight")
    assert old == experiment
    assert lane["preflight"]["spent"] <= 250
    assert lane["spent"] == lane["preflight"]["spent"] + lane["proof_spent"] <= 1_000
    assert lane["recursive"][0]["family"] == "Z"
