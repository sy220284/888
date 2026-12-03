from datetime import date, timedelta

import pandas as pd
import pytest

from app.indicators.elliott_guidelines import guideline_score, project_channels
from app.indicators.gann_angle_study import angle_holdout, gann_regime
from app.indicators.wavecycle_targets import calculate


def test_wavecycle_targets_preserve_both_directions():
    assert calculate(100, 200, "projection", (1.,), 150, "up")["values"][0]["price"] == 250
    assert calculate(200, 100, "projection", (1.,), 150, "down")["values"][0]["price"] == 50
    assert calculate(100, 200, "retracement", (.5,))["values"][0]["price"] == 150
    with pytest.raises(ValueError):
        calculate(100, 100, "retracement")


def test_nexus_guidelines_and_channels_mirror():
    prices = [100, 120, 110, 150, 140, 160]
    days = [0, 4, 8, 12, 16, 20]
    up = guideline_score("五浪推动", prices, days, [None] * 5)
    down = guideline_score("五浪推动", [300 - p for p in prices], days, [None] * 5)
    assert up == down
    assert 0 <= up["score"] <= 1
    assert set(up["components"]) == {"fib", "time", "alternation", "channel"}
    points = [{"date": (date(2025, 1, 1) + timedelta(days=d)).isoformat(), "price": p}
              for p, d in zip(prices, days, strict=True)]
    base, accel = project_channels(points)
    assert base["slope"] == 1.25
    assert accel["target_date"] == "2025-01-25"
    assert accel["target_low"] < accel["target_high"]


def test_gann_angle_confirmation_and_frozen_slope():
    lows = [12, 11, 10, 9, 8, 9, 10, 11, 12]
    frame = pd.DataFrame({"low": lows, "close": [p + 1 for p in lows]})
    reg = gann_regime(frame, win=5, slope=.5)
    assert pd.isna(reg["line"].iloc[5])
    assert reg["line"].iloc[6] == 9
    prefix = gann_regime(frame.iloc[:7], win=5, slope=.5)
    pd.testing.assert_frame_equal(prefix, reg.iloc[:7])


def test_gann_angle_holdout_does_not_fit_on_later_prices():
    bars = [{"date": (date(2025, 1, 1) + timedelta(days=i)).isoformat(),
             "low": 20 + abs(i % 30 - 15), "close": 21 + abs(i % 30 - 15)}
            for i in range(100)]
    result = angle_holdout(bars)
    changed = [dict(row) for row in bars]
    for row in changed[60:]:
        row["close"] *= 2
        row["low"] *= 2
    assert result["samples"] > 0
    assert result["slope"] == angle_holdout(changed)["slope"]
    assert result["holdout_start"] == bars[60]["date"]
