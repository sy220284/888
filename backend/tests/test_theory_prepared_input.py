from datetime import timedelta
from copy import deepcopy

import pytest

from app.services.three_theories import _prepare_history, _analyze_three_theories
from test_three_theories import Repo, NOW


def prepare(repo):
    end = NOW.date()
    start = (end - timedelta(days=9000)).replace(day=1)
    return _prepare_history(repo, "600000.SH", start, end, NOW, "raw")


def test_prepared_input_prevents_cross_request_reuse_and_mutation():
    repo = Repo()
    prepared = prepare(repo)
    original = prepared.raw_digest
    chart = prepared.chart("day")
    for mutate in (
        lambda: prepared.history.append({}),
        lambda: prepared.raw_history[0].update(close=1),
        lambda: chart.bars[0].update(close=1),
        lambda: chart.coverage["missing_dates"].append("2026-01-01"),
    ):
        with pytest.raises(TypeError, match="不可修改"):
            mutate()
    assert prepared.raw_digest == original
    assert prepared.chart("day") is chart
    copy = deepcopy(chart.bars)
    copy[0]["close"] = 1
    assert chart.bars[0]["close"] != 1
    for symbol, price_basis, now in (
        ("600001.SH", "raw", NOW),
        ("600000.SH", "qfq", NOW),
        ("600000.SH", "raw", NOW + timedelta(minutes=1)),
    ):
        with pytest.raises(ValueError, match="已准备行情"):
            _analyze_three_theories(repo, symbol, "day", now, price_basis=price_basis, prepared=prepared)
