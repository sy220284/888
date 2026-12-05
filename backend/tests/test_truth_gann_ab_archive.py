"""Pin the archived Gann A/B fixture (first local rerun, 85d499d7).

Source: docs/three-theory-gann-ab.md.  Numbers are literals copied from the
rerun output; a fresh rerun changing them must update fixture + doc + test
together.
"""
import json
from pathlib import Path

import pytest

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "truth-gann-ab.json").read_text(encoding="utf-8")
)


def _cell(name):
    return next(c for c in FIXTURE["truth_fdr"]["cells"] if c["cell"] == name)


def test_gann_ab_source_is_local_rerun_not_ci():
    assert FIXTURE["source"]["code_head"] == "85d499d7"
    assert FIXTURE["source"]["coverage"]["observations_evaluated"] == 1445
    assert FIXTURE["source"]["coverage"]["symbols_loaded"] == 150


def test_gann_ab_events_and_insufficiency():
    ab = FIXTURE["gann_ab"]
    assert ab["scope"] == "directional_research_h5_same_denominator"
    assert ab["events"] == 324
    cells = ab["by_cell"]
    assert len(cells) == 8
    # Every cell is insufficient: no p/q values exist to pin.
    assert all(c["status"] == "insufficient" for c in cells.values())
    assert all(c["p_value"] is None and c["q_value"] is None for c in cells.values())
    assert cells["tuning/elliott/20"]["events"] == 219
    assert cells["tuning/elliott/20"]["blocks"] == 7
    assert cells["tuning/elliott/20"]["mean_delta"] == pytest.approx(-0.0091324200913242)
    assert cells["holdout/elliott/20"]["events"] == 105
    assert cells["holdout/elliott/20"]["blocks"] == 6
    assert cells["holdout/elliott/20"]["mean_delta"] == pytest.approx(0.02857142857142857)
    assert cells["tuning/chan/20"]["events"] == 0
    assert cells["holdout/chan/40"]["events"] == 0


def test_gann_ab_fdr_refresh_verdicts():
    fdr = FIXTURE["truth_fdr"]
    assert fdr["threshold"] == 0.05
    assert len(fdr["cells"]) == 31
    passing = {c["cell"] for c in fdr["cells"] if c["passes"]}
    assert passing == {
        "holdout/elliott_rank_primary",
        "holdout/elliott/primary_vs_co_leader",
        "tuning/elliott/primary_vs_co_leader",
        "holdout/gann_time_all",
        "holdout/gann_time_anniversary",
        "holdout/gann_time_fixed_cycle",
        "tuning/gann_time_all",
        "tuning/gann_time_anniversary",
        "tuning/gann_time_fixed_cycle",
    }
    # Price-time-square fails both segments; Chan fails everywhere.
    assert _cell("tuning/gann_time_price_time_square")["q_value"] == pytest.approx(0.4895924277489711)
    assert _cell("holdout/gann_time_price_time_square")["q_value"] == pytest.approx(0.13477667205210025)
    assert not any(c["passes"] for c in fdr["cells"] if "/chan/" in c["cell"])
