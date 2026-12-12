from copy import deepcopy
from datetime import date, timedelta
from itertools import pairwise

import pytest

from scripts.elliott_holdout import freeze_wave_reviews, measure_wave_cases, pack_digest


def packet():
    dates = [(date(2024, 1, 1) + timedelta(days=i)).isoformat() for i in range(40)]
    bars = [{"date": d, "open": 10, "high": 12, "low": 9, "close": 10, "volume": 100.0} for d in dates]
    return {"schema": "elliott-endpoint-holdout-v1", "archive_sha256": "c" * 64,
            "cases": [{"case_id": "a", "period": "day", "bars": bars,
                       "input_bars_sha256": pack_digest(bars)}]}


def submit(pack, reviewer, **extra):
    return {"pack_sha256": pack_digest(pack), "reviewer": reviewer,
            "reviews": [{"case_id": "a", "evidence": "reviewer-led case", **extra}]}


def positive(pack):
    dates = [r["date"] for r in pack["cases"][0]["bars"]]
    return {"state": "confirmed", "family": "Z", "direction": "up", "endpoints": [dates[i] for i in (2, 12, 20, 35)]}


def test_two_readings_and_adjudication_compare_all_endpoints():
    p = packet()
    answer = positive(p)
    first = submit(p, "analyst1", **answer)
    shifted = [*answer["endpoints"]]
    shifted[0] = p["cases"][0]["bars"][3]["date"]
    second = submit(p, "analyst2", **{**answer, "endpoints": shifted})
    with pytest.raises(ValueError, match="arbitration"):
        freeze_wave_reviews(p, first, second)
    third = submit(p, "analyst3", state="uncertain")
    frozen = freeze_wave_reviews(p, first, second, third)
    assert frozen["disputed_cases"] == ["a"]
    assert frozen["labels"]["a"]["state"] == "uncertain"
    with pytest.raises(ValueError, match="distinct reviewers"):
        freeze_wave_reviews(p, first, {**second, "reviewer": "Analyst1"}, third)


def test_exact_family_direction_and_endpoints_are_required_and_never_mix_layers():
    p = packet()
    answer = positive(p)
    truth = freeze_wave_reviews(p, submit(p, "alice", **answer), submit(p, "bob", **answer))
    row = {"pattern": "锯齿调整", "direction": "上行", "points": [{"date": d} for d in answer["endpoints"]]}
    def pretend(bars, **options):
        return {"recognition": [{**row, "direction": "下行"}, {**row, "recognition_scope": "coarse_geometry_only"}]}
    got = measure_wave_cases(p, truth, evaluate=pretend)
    assert got["counts"]["confirmed"] == 1
    assert got["metrics"]["base_any_exact"] == 0
    assert got["metrics"]["auto_geometry_any_exact"] == 1
    assert got["evidence_status"] == "sample_insufficient"
    modified = deepcopy(p)
    modified["cases"][0]["bars"][0]["high"] = 99
    with pytest.raises(ValueError, match="digest"):
        measure_wave_cases(modified, truth, evaluate=pretend)


def test_incomplete_template_and_future_endpoint_are_rejected():
    p = packet()
    first = submit(p, "a", state=None)
    with pytest.raises(ValueError, match="state"):
        freeze_wave_reviews(p, first, submit(p, "b", state="absent"))
    answer = positive(p)
    answer["endpoints"][-1] = "2099-01-01"
    with pytest.raises(ValueError, match="endpoint"):
        freeze_wave_reviews(p, submit(p, "a", **answer), submit(p, "b", **answer))


@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize(("family", "levels"), [
    ("Z", [100, 90, 128, 101, 144, 132]),
    ("I", [110, 100, 125, 112, 160, 139, 180, 170]),
])
def test_synthetic_long_holdout_runs_the_real_automatic_engine(sign, family, levels):
    values = [200 + sign * (left + (right - left) * j / 11 - 100)
              for left, right in pairwise(levels) for j in range(11)]
    values.append(200 + sign * (levels[-1] - 100))
    dates = [(date(2024, 1, 1) + timedelta(days=i)).isoformat() for i in range(len(values))]
    bars = [{"date": d, "open": v, "high": v+.1, "low": v-.1, "close": v, "volume": 100.0}
            for d, v in zip(dates, values, strict=True)]
    p = packet()
    p["cases"][0].update(bars=bars, input_bars_sha256=pack_digest(bars))
    labels = {"state": "confirmed", "family": family, "direction": "up" if sign == 1 else "down",
              "endpoints": [dates[11*i] for i in range(1, len(levels)-1)]}
    truth = freeze_wave_reviews(p, submit(p, "one", **labels), submit(p, "two", **labels))
    result = measure_wave_cases(p, truth)
    assert result["metrics"]["base_any_exact"] == 1
    assert result["evidence_status"] == "sample_insufficient"
