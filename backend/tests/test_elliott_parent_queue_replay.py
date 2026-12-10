import pytest
from test_elliott_sparse_search import zigzag

from app.indicators.elliott_grammar import parse_wave_grammar
from scripts.replay_elliott_parent_queue import chart_report


@pytest.mark.parametrize("mirror", [1, -1])
def test_evidence_queue_finds_confirmed_native_tree_at_cutoff(mirror):
    bars, _ = zigzag(mirror)
    receipt = chart_report(bars, "day", budget=18_000)
    queue = receipt["shadow"]["fixed"]
    assert queue["jobs"] > 0
    assert queue["spent"] <= 18_000
    assert any(r["family"] == "Z" for r in queue["recursive"])
    for row in queue["recursive"]:
        check = parse_wave_grammar(bars, endpoint_query=(row["endpoints"][0], row["endpoints"][-1]), families=(row["family"],))
        assert any(c["status"] == "recursive_pass" for c in check["candidates"])
        assert row["confirmed_at"] <= bars[-1]["date"]


def test_queue_handles_absence_and_refuses_insufficient_budget():
    assert chart_report([], "day", budget=18_000)["shadow"]["fixed"]["jobs"] == 0
    bars, _ = zigzag(1)
    with pytest.raises(ValueError, match="budget"):
        chart_report(bars, "day", budget=1)


def test_shadow_replays_preserve_same_cutoff_and_budget():
    bars, _ = zigzag(1)
    cutoff = bars[-2]["date"]
    prefix = [bar for bar in bars if bar["date"] <= cutoff]
    receipt = chart_report(prefix, "day", budget=300, max_jobs=3)
    assert receipt["profile"]["known_from"] == cutoff
    assert receipt["shadow"]["fixed"] == receipt["shadow"]["volatility_elasticity"]
    for arm in receipt["shadow"].values():
        assert arm["jobs"] <= 3
        assert arm["spent"] <= 300
        assert all(node["confirmed_at"] <= cutoff for node in arm["recursive"])
