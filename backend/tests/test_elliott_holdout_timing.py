import pytest
from test_elliott_holdout import packet, positive, submit

from scripts.elliott_holdout_timing import TIMING_SCHEMA, score_timing, timing_truth


def scenario():
    p = packet()
    p.update(price_basis="raw", timing_schema=TIMING_SCHEMA)
    dates = [r["date"] for r in p["cases"][0]["bars"]]
    answer = {**positive(p), "eligible_from": dates[37]}
    truth = timing_truth(p, submit(p, "a", **answer), submit(p, "b", **answer))
    return p, dates, answer, truth


def test_review_requires_causal_confirmation_date_and_independent_agreement():
    p, dates, answer, _ = scenario()
    with pytest.raises(ValueError, match="confirmation"):
        timing_truth(p, submit(p, "a", **positive(p)), submit(p, "b", **answer))
    with pytest.raises(ValueError, match="arbitration"):
        timing_truth(p, submit(p, "a", **answer), submit(p, "b", **{**answer, "eligible_from": dates[38]}))


def test_timeline_distinguishes_early_wrong_primary_right_backup_and_late():
    p, dates, answer, truth = scenario()
    target = ("Z", "up", tuple(answer["endpoints"]))
    wrong = ("Z", "down", tuple(answer["endpoints"]))
    calls = []
    def evaluate(bars, monitor_start):
        cutoff = bars[-1]["date"]
        calls.append(cutoff)
        assert monitor_start < answer["eligible_from"]
        return {
            "fixed": ([target] if cutoff >= dates[37] else [], 2),
            "volatility": ([wrong, target] if cutoff >= dates[36] else [], 3),
            "volatility_elasticity": ([target] if cutoff >= dates[38] else [], 4),
        }
    report = score_timing(p, truth, dates, evaluate=evaluate)
    assert dates[36] in calls and calls[-1] == dates[-1]
    scores = report["cases"][0]["arms"]
    assert scores["fixed"]["first_valid_lead_lag"] == 0
    assert scores["volatility"]["premature_any_cuts"] == 1
    assert scores["volatility"]["off_reference_leading_cuts"] == 4
    assert scores["volatility"]["first_valid_leading"] is None
    assert scores["volatility"]["first_valid_any"] == dates[37]
    assert scores["volatility_elasticity"]["first_valid_lead_lag"] == 1


def test_missing_session_never_reaches_parser_or_denominator():
    from scripts.elliott_holdout import pack_digest
    p, dates, answer, _ = scenario()
    c = p["cases"][0]
    c["bars"].pop(6)
    c["input_bars_sha256"] = pack_digest(c["bars"])
    truth = timing_truth(p, submit(p, "a", **answer), submit(p, "b", **answer))
    report = score_timing(p, truth, dates, evaluate=lambda *a: pytest.fail("gap reached parser"))
    assert report["eligible_counts"] == {}
    assert report["excluded"] == {"missing_sessions": 1}


def test_absent_charts_count_wrong_output_without_using_future_prices():
    p, dates, answer, _ = scenario()
    truth = timing_truth(p, submit(p, "a", state="absent"), submit(p, "b", state="absent"))
    prediction = ("Z", "up", tuple(answer["endpoints"]))
    def pretend(bars, monitor_start):
        # A deliberately broken backend claims a future endpoint on each prefix.
        return {mode: ([prediction], 1) for mode in ("fixed", "volatility", "volatility_elasticity")}
    report = score_timing(p, truth, dates, evaluate=pretend)
    assert report["totals"]["fixed"]["absent_leading_cuts"] == 5
    assert report["eligible_counts"]["absent"] == 1


def test_real_three_queues_replay_the_same_causal_mirror():
    from test_elliott_sparse_search import zigzag

    from scripts.elliott_holdout import pack_digest
    bars, anchors = zigzag(-1)
    p = packet()
    p.update(price_basis="raw", timing_schema=TIMING_SCHEMA)
    p["cases"][0].update(bars=bars, input_bars_sha256=pack_digest(bars))
    dates = [b["date"] for b in bars]
    from scripts.elliott_holdout_timing import evaluate_queues
    actual = evaluate_queues(bars, dates[-33])
    target = next(path for path in actual["fixed"][0]
                  if path[0] == "Z" and path[2][-1] == anchors[-1]["date"])
    terminal = dates.index(target[2][-1])
    answer = dict(state="confirmed", family=target[0], direction=target[1], endpoints=list(target[2]),
                  eligible_from=dates[terminal+1])
    truth = timing_truth(p, submit(p, "a", **answer), submit(p, "b", **answer))
    receipt = score_timing(p, truth, dates)
    for arm in receipt["cases"][0]["arms"].values():
        assert arm["first_valid_any"] >= answer["eligible_from"]
        assert arm["premature_any_cuts"] == 0
        assert arm["spent"] <= 32 * 18_000
