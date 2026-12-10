from datetime import date, timedelta
from itertools import pairwise

import pytest

from app.indicators.elliott_grammar import WaveProofGraph, parse_wave_grammar


def zigzag(sign):
    lv = [110, 100, 115, 108, 135, 123, 150, 130, 140, 125, 140, 133, 159, 147, 175, 167]
    prices = [200 + sign*(a+(b-a)*i/4-100)
              for a, b in pairwise(lv) for i in range(4)]
    prices.append(200 + sign*(lv[-1]-100))
    bars = [{"date": (date(2025, 1, 1)+timedelta(days=i)).isoformat(), "open": p,
             "close": p, "high": p+.1, "low": p-.1} for i, p in enumerate(prices)]
    ends = [{"date": bars[4]["date"], "price": bars[4]["low" if sign == 1 else "high"]},
            {"date": bars[56]["date"], "price": bars[56]["high" if sign == 1 else "low"]}]
    return bars, ends


@pytest.mark.parametrize("sign", [1, -1])
def test_sparse_mode_confirms_same_tree_on_untruncated_mirrors(sign):
    bars, endpoints = zigzag(sign)
    args = dict(endpoint_query=endpoints, families=("Z",), beam_width=24, budget=18000)
    normal = parse_wave_grammar(bars, **args)
    graph = WaveProofGraph(bars)
    sparse = parse_wave_grammar(bars, **args, sparse_partitions=True, proof_graph=graph)
    assert not sparse["budget_exhausted"]
    assert sparse["candidates"] == normal["candidates"]
    assert sparse["candidates"][0]["status"] == "recursive_pass"
    assert sparse["partition_budget_mode"] == "branch_checks"
    assert sparse["skipped_logical_partitions"] >= sparse["pruned_branches"] > 0
    assert not graph.cells  # A differently metered probe must not contaminate the normal memo.


def test_sparse_mode_bounds_actual_checks_and_forbids_market_scan():
    bars, endpoints = zigzag(1)
    found = parse_wave_grammar(bars, endpoint_query=endpoints, families=("Z",), budget=2,
                               sparse_partitions=True)
    assert found["budget_exhausted"] and not found["candidates"]
    assert found["partitions_examined"] + found["combinations_examined"] == 2
    with pytest.raises(ValueError, match="端点"):
        parse_wave_grammar(bars, sparse_partitions=True)


@pytest.mark.parametrize("sign", [1, -1])
def test_sparse_price_pruning_cannot_accept_zigzag_crossing_origin(sign):
    levels = [110, 100, 120, 95, 130, 125]
    prices = [200 + sign*(a+(b-a)*i/4-100)
              for a, b in pairwise(levels) for i in range(4)]
    prices.append(200 + sign*(levels[-1]-100))
    bars = [{"date": (date(2025, 1, 1)+timedelta(days=i)).isoformat(),
             "open": p, "close": p, "high": p+.1, "low": p-.1} for i, p in enumerate(prices)]
    ends = [{"date": bars[4]["date"], "price": bars[4]["low" if sign == 1 else "high"]},
            {"date": bars[16]["date"], "price": bars[16]["high" if sign == 1 else "low"]}]
    result = parse_wave_grammar(bars, endpoint_query=ends, families=("Z",), sparse_partitions=True)
    assert result["endpoint_status"] in ("exact", "anchored_extreme_overrun")
    assert not result["candidates"] and not result["budget_exhausted"]
