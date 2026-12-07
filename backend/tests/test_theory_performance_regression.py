from scripts.compare_theory_performance import BEHAVIOR, IDENTITY, METRICS, compare
import pytest


def report(ms):
    return {**{k: "fixed" for k in (*IDENTITY,*BEHAVIOR)},
            **{k: ms if k.endswith("_ms") else {"elapsed_ms":ms} for k in METRICS},
            "next_bar_full_mismatches":[]}


def test_same_runner_repeated_regression_and_noise():
    assert compare([report(100),report(100)],[report(110),report(111)])["regressions"] == list(METRICS)
    assert not compare([report(100),report(100)],[report(104),report(112)])["regressions"]
    assert not compare([report(100),report(100)],[report(95),report(93)])["regressions"]


def test_same_runner_rejects_different_behavior_and_append():
    old=[report(100),report(100)]
    changed=report(10)
    changed[BEHAVIOR[0]]="different"
    with pytest.raises(ValueError,match="筛选行为"):
        compare(old,[changed,report(10)])
    changed=report(10)
    changed["next_bar_full_mismatches"]=[{"symbol":"x"}]
    with pytest.raises(ValueError,match="独立重算"):
        compare(old,[changed,report(10)])


def test_profile_stage_aggregation_distinguishes_inclusive_and_self_time():
    from scripts.benchmark_theory_batch import profile_stages
    stats = {("/x/repository.py",10,"_read_raw_daily_window"):(1,3,.003,.080,{}),
             ("/x/repository.py",20,"_scan_raw_daily_files"):(1,1,.002,.050,{}),
             ("/x/other.py",30,"_read_raw_daily_window"):(1,1,.1,.1,{})}
    stages = profile_stages(stats)
    assert stages["raw_window"] == {"calls":3,"self_ms":3.0,"inclusive_ms":80.0}
    assert stages["raw_parquet_scan"]["inclusive_ms"] == 50.0
    assert stages["wave_grammar"]["calls"] == 0


def test_behavior_diff_names_the_changed_security():
    rows = [{"symbol": "A", "signal": "buy", "chart_proof": {"algorithm_sha256": "old"}},
            {"symbol": "B", "signal": "sell", "chart_proof": {"algorithm_sha256": "old"}}]
    baseline = {**report(100), "first_screen_rows": rows}
    current = {**report(100), BEHAVIOR[0]: "changed", "first_screen_rows": [
        {**rows[0], "chart_proof": {"algorithm_sha256": "new"}},
        {**rows[1], "signal": "buy"}]}
    with pytest.raises(ValueError, match="差异证券 1: B"):
        compare([baseline, baseline], [current, current])
