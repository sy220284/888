from copy import deepcopy
import pytest
from scripts.merge_truth_layer_real import merge_reports

SYMBOLS=["SH600000","SZ000001"]
DATES=["2025-12-31","2026-06-30"]


def report(shard):
    return {"schema":3,"algorithm_sha256":"fixed-code","profile":{"period":"day","price_basis":"qfq","bi_standard":"81"},"commit":"test","controls_seed":"sha256:20261204+archive_symbol","shifts":20,
            "panel":{"archive_sha256":"fixed","shard":shard,"shards":2,"universe_count":2,
                     "symbols":[SYMBOLS[shard]],"cutoffs":DATES,"stride":"month","split_date":"2026-03-31",
                     "evaluated_symbols":[SYMBOLS[shard]],"errors":[],"evaluated_by_segment":{"tuning":1,"holdout":1},
                     "coverage":{"symbols_attempted":1,"symbols_loaded":1,"load_error":0,
                                 "observations_evaluated":2,"ineligible_cutoffs":0,"stale_daily":0,"analysis_error":0}},
            "merge_state":{"metrics":{"tuning":{},"holdout":{"elliott_rank_primary":{
                "eligible":1+shard,"target_first":shard}}},
                "samples":{"tuning":[],"holdout":[]},"tolerance_metrics":{}},
            "gann_ab":{"events":0}}


def test_merge_uses_sufficient_statistics_not_average_of_rates():
    result,rows=merge_reports([(report(1),[]),(report(0),[])],SYMBOLS,DATES,"test","fixed")
    assert result["coverage"]["observations_evaluated"]==4
    assert result["segments"]["holdout"]["rates"]["elliott_rank_primary"]["target_first_rate"]==1/3
    assert result["gann_ab"]["events"]==0 and rows==[]
    # The merged tables carry BH-FDR q values, computed on the merged
    # counters (one cell here: 1/1 resolved target-first, q 0.5).
    assert result["truth_fdr"]["threshold"]==0.05
    assert [c["cell"] for c in result["truth_fdr"]["cells"]]==["holdout/elliott_rank_primary"]
    assert result["truth_fdr"]["cells"][0]["q_value"]==pytest.approx(0.5)
    assert result["truth_fdr"]["cells"][0]["passes"] is False


@pytest.mark.parametrize("field",["commit","algorithm_sha256","cutoffs","symbols","coverage"])
def test_merge_rejects_drift_and_incomplete_grid(field):
    changed=deepcopy(report(1))
    if field in ("commit","algorithm_sha256"): changed[field]="other"
    elif field=="coverage": changed["panel"][field]["observations_evaluated"]=1
    else: changed["panel"][field]=[]
    with pytest.raises(ValueError):
        merge_reports([(report(0),[]),(changed,[])],SYMBOLS,DATES,"test","fixed")
