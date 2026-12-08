import pytest

from app.indicators.elliott_grammar import geometry, validate_pattern, valid_children


@pytest.mark.parametrize("prices,valid",[
    ([100,120,109,144,130,150],True),
    ([100,120,110,132,121,151],False),
    ([100,120,110,133,121,151],True),
    ([200,180,190,156,170,150],True),
])
def test_log_wave3_is_strict_at_ties_and_invariant_under_rescaling(prices, valid):
    from fractions import Fraction

    assert (geometry("I",prices)["status"]!="invalid") is valid
    for scale in (Fraction(1, 1000), Fraction(3, 7), Fraction(2700)):
        assert geometry("I", [price * scale for price in prices]) == geometry("I", prices)


def test_diagonal_wedge_classification_uses_ratio_order():
    from fractions import Fraction

    # Point legs are 20 / 20.5 / 18 (not contracting), but the log legs
    # 0.1823 / 0.1783 / 0.1490 contract strictly: EW-R03 must follow the
    # same ratio order as the wave-3 rule, not point differences.
    prices = [100, 120, 105, 125.5, 112, 130]
    result = geometry("L", prices)
    assert result["status"] == "geometry_pass"
    assert result["subtype"] == "contracting"
    for scale in (Fraction(73, 10), Fraction(1, 100), Fraction(1000)):
        assert geometry("L", [price * scale for price in prices]) == result
    assert geometry("E", prices)["subtype"] == "contracting"


def test_intrawave_extremes_are_hard_rules():
    p=[100,120,109,144,130,150]
    assert geometry("I",p,extrema=[(100,120),(100,120),(109,144),(130,144),(130,150)])["status"]=="invalid"
    assert geometry("I",p,extrema=[(100,120),(109,120),(109,144),(120,144),(130,150)])["status"]=="invalid"


def test_unclassified_flat_cannot_be_certified_as_a_child():
    assert geometry("F", [100, 120, 101, 115])["status"] == "review_only"
    assert validate_pattern("F", [100, 120, 101, 115], ["Z", "Z", "I"], "I.4")["status"] == "review_only"


@pytest.mark.parametrize("kind,prices,children,role,subtype",[
    ("L",[100,130,109,136,120,140],["Z"]*5,"I.1","contracting"),
    ("E",[100,130,109,136,120,140],["Z"]*5,"I.5","contracting"),
    ("L",[100,120,110,140,115,166],["Z"]*5,"I.1","expanding"),
    ("Z",[100,80,92,71],["I","Z","I"],"I.2","regular"),
    ("F",[100,80,98,78],["Z","Z","I"],"I.4","regular"),
    ("F",[100,80,103,75],["Z","Z","I"],"I.4","expanded"),
    ("T",[100,84,97,88,94,90],["Z"]*5,"I.4","contracting"),
    ("T",[100,84,97,88,97,91],["Z"]*5,"I.4","barrier"),
    ("T",[100,91,99,89,101,87],["Z"]*5,"I.4","expanding"),
    ("MZ",[100,80,89,72],["Z","Z","Z"],"I.2","double"),
    ("CMB",[100,80,91,84],["F","Z","T"],"I.2","double"),
])
def test_source_fixture(kind,prices,children,role,subtype):
    result=validate_pattern(kind,prices,children,role)
    assert result["status"]=="confirmed"
    assert result["subtype"]==subtype


def test_parent_role_and_compound_restrictions():
    p=[100,130,109,136,120,140]
    assert validate_pattern("L",p,["Z"]*5,"I.3")["status"]=="invalid"
    assert not valid_children("L",["I","Z","Z","Z","I"])
    assert not valid_children("MZ",["Z","T","Z","Z","Z"])
    assert valid_children("MZ",["Z","Z","Z","T","Z"])
    assert not valid_children("CMB",["Z","F","Z"])
    assert valid_children("T",["Z","Z","MZ","Z","Z"])
    assert not valid_children("T",["T","Z","Z","Z","Z"])
    assert validate_pattern("I",[100,120,109,144,130,150],None)["status"]=="insufficient"


def test_grammar_beam_is_ranked_deterministic_and_budgeted():
    from datetime import date,timedelta
    from app.indicators.elliott_grammar import parse_wave_grammar
    prices = [100,120,110,140,130,150,125,138,110,125,105,140,130,155,141,160,135,145,120,132,115]
    bars = [{"date":(date(2025,1,1)+timedelta(days=i)).isoformat(),
             "high":p+.1,"low":p-.1,"close":p} for i,p in enumerate(prices)]
    result = parse_wave_grammar(bars,budget=1000)
    assert result == parse_wave_grammar(bars,budget=1000)
    assert result["partitions_examined"]+result["combinations_examined"]<=1000
    assert result["candidates"]
    def rank(c):
        return (c["status"]!="recursive_pass",c["status"]=="review_only",-c["score"],
                -c["span"]["last_index"],c["span"]["first_index"])
    assert result["candidates"] == sorted(result["candidates"],key=rank)
    assert all(0<=c["score"]<=1 for c in result["candidates"])
    bounded = parse_wave_grammar(bars,budget=1)
    assert bounded["budget_exhausted"]
    assert bounded["search_bounded"]


def test_large_search_reaches_multiple_endpoints_before_widening():
    from datetime import date, timedelta

    from app.indicators.elliott_grammar import parse_wave_grammar

    bars = [{"date": (date(2025, 1, 1) + timedelta(days=i)).isoformat(),
             "high": p + .1, "low": p - .1, "close": p}
            for i in range(75) for p in [130 - i / 3 + 20 * (i % 2)]]
    result = parse_wave_grammar(bars, budget=1000)
    assert len(result["covered_ranges"]) == 3
    assert all(entry["completed_starts"] for entry in result["covered_ranges"])
    assert result["partitions_examined"] + result["combinations_examined"] <= 1000
    if result["budget_exhausted"]:
        assert sum(entry["partial_start"] is not None for entry in result["covered_ranges"]) == 1


def test_grammar_dates_are_json_serializable_and_review_is_separate():
    import json
    from datetime import date, timedelta
    from app.indicators.elliott_grammar import parse_wave_grammar

    prices = [110, 100, 120, 95, 115, 90, 130, 100, 140, 110, 155, 130]
    bars = [{"date": date(2025, 1, 1) + timedelta(days=i), "high": p + .1,
             "low": p - .1, "close": p, "volume": 100.}
            for i, p in enumerate(prices)]
    result = parse_wave_grammar(bars)
    json.dumps(result, allow_nan=False)
    assert result["covered_ranges"]
    assert all(isinstance(row["end"], str) for row in result["covered_ranges"])
    assert all(c["status"] != "review_only" for c in result["candidates"])
    assert all(c["status"] == "review_only" for c in result["review_candidates"])


@pytest.mark.parametrize("prices,status,subtype",[
    ([100,80,90,75],"invalid",None),
    ([100,80,97.99,78],"invalid",None),
    ([100,80,98,78],"geometry_pass","regular"),
    ([100,80,100,78],"geometry_pass","regular"),
    ([100,80,103,75],"geometry_pass","expanded"),
    ([100,80,103,84],"review_only","running"),
    ([100,80,103,80],"review_only","unresolved"),
    ([100,80,99,81],"review_only","unresolved"),
])
@pytest.mark.parametrize("mirror",[False,True])
def test_flat_requires_deep_b_and_only_proven_variants_can_confirm(prices,status,subtype,mirror):
    if mirror:
        prices=[200-p for p in prices]
    result=geometry("F",prices)
    assert (result["status"],result.get("subtype"))==(status,subtype)
    assert validate_pattern("F",prices,["Z","Z","I"],"I.4")["status"]==(
        "confirmed" if status=="geometry_pass" else status
    )
    if status=="invalid":
        assert result["reason"]=="EW-R05:B_retracement_below_90_percent"


def test_flat_hidden_b_origin_crossing_is_not_child_evidence():
    from app.indicators.elliott import Pivot,_shape,_child_pattern

    prices=[100,80,98,78]
    series=[100,80,101,98,78]
    bars=[{"high":p,"low":p} for p in series]
    extrema=[(80,100),(80,101),(78,98)]
    result=geometry("F",prices,extrema=extrema)
    assert (result["status"],result["subtype"])==("review_only","regular")
    assert validate_pattern("F",prices,["Z","Z","I"],"I.4",extrema=extrema)["status"]=="review_only"
    points=[Pivot(i,p,high,i) for i,p,high in zip((0,1,3,4),prices,(True,False,True,False),strict=True)]
    assert not any("平台" in s.name for s in _shape(points,bars))
    assert _child_pattern(points,3,bars=bars) is None



def test_developing_flat_uses_same_exact_decimal_b_boundary():
    from app.indicators.elliott_grammar import flat_b_deep_enough

    for prices in ((100.01,100,100.009,99.99),(100,100.01,100.001,100.02)):
        assert flat_b_deep_enough(*prices[:3])
        assert geometry("F",prices)["status"]=="geometry_pass"
    assert not flat_b_deep_enough(100.01,100,100.00899)


def test_interrupted_grammar_cell_never_joins_structural_candidate_list(monkeypatch):
    from datetime import date, timedelta
    from app.indicators import elliott_grammar

    # Stub both stages of the geometry oracle to force feasible partitions;
    # drive the actual pivot, recurrence, budget and output paths. Endpoint
    # rejection equivalence is covered independently below.
    monkeypatch.setattr(elliott_grammar, "_partition_endpoint_possible", lambda *args: True)
    monkeypatch.setattr(elliott_grammar, "_partition_extension_possible", lambda *args: True)
    monkeypatch.setattr(elliott_grammar, "_retracement_prefix_possible", lambda *args: True)
    monkeypatch.setattr(elliott_grammar, "_geometry_cached", lambda *args: {
        "status": "geometry_pass", "subtype": "regular", "direction": "up",
    })
    bars = [{"date": (date(2025,1,1)+timedelta(days=i)).isoformat(),
             "high": p+.1, "low": p-.1, "close": p}
            for i in range(24) for p in [100+20*(i%2)]]
    result = elliott_grammar.parse_wave_grammar(bars, budget=47)
    assert result["budget_exhausted"] and result["partial_candidate_count"] == 1
    exhausted = next(row for row in result["covered_ranges"] if row["partial_start"])
    assert ("2025-01-14", "2025-01-23") == (exhausted["partial_start"], exhausted["end"])
    assert all((node["endpoints"][0]["date"], node["endpoints"][-1]["date"])
               != (exhausted["partial_start"], exhausted["end"]) for node in result["candidates"])


def test_displayed_developing_wave5_targets_obey_completed_geometry():
    from app.indicators.elliott import Pivot, _shape, _targets

    prices = [100, 120, 105, 126, 121]
    points = [Pivot(i, p, bool(i % 2), i) for i, p in enumerate(prices)]
    shape, = _shape(points)
    targets = _targets(points, shape)
    assert [row["ratio"] for row in targets] == [0.618, 1.]
    assert all(geometry("I", [*prices, row["price"]])["status"] == "geometry_pass"
               for row in targets)


def test_endpoint_gate_never_discards_exact_geometry():
    from random import Random
    from itertools import pairwise
    from app.indicators.elliott_grammar import _partition_endpoint_possible, FAMILIES, child_templates
    rng = Random(23107)
    for kind in FAMILIES:
        for count in (3, 5):
            if not child_templates(kind, count):
                continue
            for _ in range(350):
                prices = [rng.randrange(100, 200)]
                direction = rng.choice((-1, 1))
                for i in range(count):
                    prices.append(prices[-1] + direction * (-1)**i * rng.randrange(1, 30))
                times = [0]
                for _ in range(count):
                    times.append(times[-1] + rng.randrange(1, 8))
                extrema = [(min(a,b) - rng.randrange(0,4), max(a,b) + rng.randrange(0,4))
                           for a,b in pairwise(prices)]
                if not _partition_endpoint_possible(kind, prices):
                    assert geometry(kind, prices, times, extrema)["status"] == "invalid"


def test_endpoint_gate_preserves_recursive_tree_and_budget(monkeypatch):
    from datetime import date, timedelta
    from random import Random
    from app.indicators import elliott_grammar as grammar
    rng = Random(516)
    prices = [100 + (1 if i % 2 else -1) * rng.randrange(5, 35) for i in range(80)]
    bars = [{"date": (date(2025, 1, 1) + timedelta(days=i)).isoformat(),
             "high": p + .1, "low": p - .1, "close": p} for i,p in enumerate(prices)]
    optimized = [grammar.parse_wave_grammar(bars, budget=n) for n in (700, 18000)]
    monkeypatch.setattr(grammar, "_partition_endpoint_possible", lambda kind, points: True)
    reference = [grammar.parse_wave_grammar(bars, budget=n) for n in (700, 18000)]
    assert optimized == reference


def test_prefix_branch_pruning_never_rejects_geometry_survivors():
    from random import Random
    from app.indicators import elliott_grammar as grammar

    rng = Random(261204)
    for family in grammar.FAMILIES:
        for count in (3, 5):
            if not grammar.child_templates(family, count):
                continue
            for _ in range(600):
                prices = [rng.randrange(100, 200)]
                direction = rng.choice((-1, 1))
                for i in range(count):
                    prices.append(prices[-1] + direction*(-1)**i*rng.randrange(1, 30))
                if grammar.geometry(family, prices)["status"] == "invalid":
                    continue
                for size in range(2, count+1):
                    assert grammar._partition_extension_possible(family, prices[:size], prices[-1])


def test_branch_and_bound_retains_exact_finite_budget_outputs(monkeypatch):
    from datetime import date, timedelta
    from random import Random
    from app.indicators import elliott_grammar as grammar

    rng = Random(20261204)
    fixtures = []
    for _ in range(3):
        fixtures.append([
            {"date": (date(2025,1,1)+timedelta(days=i)).isoformat(),
             "high": price+.1, "low": price-.1, "close": price}
            for i in range(70)
            for price in [100+(-1)**i*rng.randrange(5,40)]
        ])
    budgets = (1, 47, 700, 18000)
    optimized = [[grammar.parse_wave_grammar(bars,budget=n) for n in budgets] for bars in fixtures]
    monkeypatch.setattr(grammar, "_partition_extension_possible", lambda *args: True)
    reference = [[grammar.parse_wave_grammar(bars,budget=n) for n in budgets] for bars in fixtures]
    assert optimized == reference


def test_short_decimal_pivot_lattice_preserves_insufficient_evidence():
    from app.indicators.elliott import Pivot
    from app.indicators.elliott_grammar import parse_wave_grammar

    bars = [{"date": f"2025-01-{i+1:02d}", "high": p+.1, "low": p-.1, "close": p}
            for i,p in enumerate([10.123, 11.456, 9.789, 12.123, 10.456])]
    lattice = [Pivot(1, bars[1]["high"], True, 2), Pivot(2, bars[2]["low"], False, 3)]
    for n in (0, 1, 2):
        result = parse_wave_grammar(bars, confirmed_lattice=lattice[:n])
        assert result["pivot_count"] == n
        assert not result["candidates"]
        assert result["partitions_examined"] == 0


def _prefix_oracle(kind, prefix, terminal):
    """Necessary hard-rule constraints on a partial endpoint assignment.

    The terminal is fixed before partitioning. A rejected prefix eliminates
    every completion below it; it never certifies a shape. The complete
    endpoint and OHLC oracles still check every surviving partition.
    """
    from itertools import pairwise

    if len(prefix) < 2:
        return True
    sign = 1 if prefix[1] > prefix[0] else -1
    q = tuple(sign*p for p in prefix)
    end = sign*terminal
    if any((b-a)*(-1 if i%2 else 1) <= 0 for i,(a,b) in enumerate(pairwise(q))):
        return False
    size = len(q)
    if kind in ("I", "L", "E"):
        if size >= 3 and q[2] <= q[0]:
            return False
        if size >= 4 and q[3] <= q[1]:
            return False
        if size >= 5 and (q[4] <= q[2] or kind == "I" and q[4] <= q[1]):
            return False
    elif kind == "Z" and size >= 3:
        return q[2] > q[0]
    elif kind == "F" and size >= 3:
        return (q[1]-q[0] > 0 and 10*(q[1]-q[2]) >= 9*(q[1]-q[0]))
    elif kind == "T":
        if end <= q[0]:
            return False
        if size >= 4:
            if q[3] == q[1]:
                return False
            contracting = q[3] < q[1]
            if not (end < q[3] if contracting else end > q[3]):
                return False
            if size >= 5 and not (q[2] <= q[4] < end if contracting else q[4] < q[2]):
                return False
    elif kind in ("MZ", "CMB"):
        return end > q[0]
    return True


def test_incremental_partition_gate_matches_full_prefix_oracle():
    from random import Random
    from app.indicators.elliott_grammar import _partition_extension_possible

    rng = Random(9)
    for _ in range(50000):
        prices = [rng.randrange(1, 100)*10**12+rng.randrange(5) for i in range(6)]
        kind = rng.choice(("I", "L", "E", "Z", "F", "T", "MZ", "CMB"))
        for size in range(2, 6):
            prefix = tuple(prices[:size])
            expected = _prefix_oracle(kind, prefix, prices[-1])
            assert _partition_extension_possible(kind, prefix, prices[-1]) == expected
            if not expected:
                break


def test_shared_proof_dag_preserves_exact_budget_and_depth_across_overlapping_queries():
    from datetime import date, timedelta
    from random import Random
    from app.indicators.elliott import endpoint_pivot_query, pivot_events
    from app.indicators.elliott_grammar import parse_wave_grammar, FAMILIES

    rng = Random(88)
    bars = [{"date": (date(2025,1,1)+timedelta(days=i)).isoformat(),
             "high": p+.1, "low": p-.1, "close":p}
            for i in range(72) for p in [100+(-1)**i*rng.randrange(2,38)]]
    events = list(pivot_events(bars,1))
    query = endpoint_pivot_query(bars,events)
    graph = query["proof_graph"]
    independent = {k:v for k,v in query.items() if k!="proof_graph"}
    def point(p):
        return {"date":bars[p.index]["date"],"price":p.price}
    for depth in (None,0,1):
        for left,right in ((3,18),(3,18),(5,20),(3,18),(7,28),(3,18)):
            for budget in (18000,1,47,700,18000):
                kwargs = {"endpoint_query":(point(events[left]),point(events[right])),
                          "families":FAMILIES,"budget":budget,"max_depth":depth}
                assert parse_wave_grammar(bars,**kwargs,**query) == parse_wave_grammar(bars,**kwargs,**independent)
    assert graph.replayed > 0
    assert graph.weight <= graph.max_weight


def test_persistent_proof_graph_rebases_and_invalidates_exact_interval_evidence():
    import json
    from datetime import date, timedelta
    from random import Random
    from app.indicators.elliott import endpoint_pivot_query, pivot_events
    from app.indicators.elliott_grammar import WaveProofGraph, parse_wave_grammar

    rng = Random(88)
    bars = [{"date": (date(2025, 1, 1) + timedelta(days=i)).isoformat(),
             "high": p + .1, "low": p - .1, "close": p}
            for i in range(74) for p in [100 + (-1)**i*rng.randrange(2, 38)]]
    initial = bars[:-2]
    events = list(pivot_events(initial, 1))
    endpoints = tuple({"date": initial[p.index]["date"], "price": p.price}
                      for p in (events[8], events[25]))

    def check(axis, graph):
        query = endpoint_pivot_query(axis, list(pivot_events(axis, 1)))
        query.pop("proof_graph")
        for depth in (None, 0, 1):
            for budget in (18000, 47, 700):
                kwargs = dict(endpoint_query=endpoints, max_depth=depth, budget=budget, **query)
                assert parse_wave_grammar(axis, proof_graph=graph, **kwargs) == parse_wave_grammar(axis, **kwargs)

    graph = WaveProofGraph(initial)
    check(initial, graph)
    checkpoint = json.loads(json.dumps(graph.checkpoint(), allow_nan=False))
    precision_append = [*bars[:-1], {**bars[-1], "high": bars[-1]["high"] + .000001}]
    for axis in (bars, precision_append, bars[3:], [{**b, "low": b["low"] - .5} if i == 15 else b
                                  for i, b in enumerate(bars[3:])]):
        restored = WaveProofGraph(axis, checkpoint=checkpoint)
        check(axis, restored)
        assert restored.replayed > 0
        assert restored.weight <= restored.max_weight


def test_checkpoint_packs_shared_wave_nodes_once():
    import json
    from app.indicators.elliott_grammar import WaveProofGraph, _CellProof

    leaf = {"span": {"first_index": 1, "last_index": 2}, "children": []}
    parent = {"span": {"first_index": 1, "last_index": 3}, "children": [leaf]}
    graph = WaveProofGraph([])
    first, second = ("first", 2, 0), ("second", 2, 0)
    graph.put(first, _CellProof((leaf,), (), 1, 0, False, False, 0))
    graph.put(second, _CellProof((parent, leaf), (first,), 2, 1, False, False, 0))
    packed = json.loads(json.dumps(graph.checkpoint()))
    assert len(packed["nodes"]) == 2
    restored = WaveProofGraph([], checkpoint=packed)
    assert restored.cells == graph.cells
    assert restored.cells[first].nodes[0] is restored.cells[second].nodes[0]["children"][0]
    assert restored.cells[first].nodes[0] is restored.cells[second].nodes[1]
