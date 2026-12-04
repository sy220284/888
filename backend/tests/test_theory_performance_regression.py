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
