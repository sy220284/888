from datetime import date
from math import isclose

from app.indicators.elliott_adaptive import adaptive_profile, discovery_queue


def candles(noisy=False, multiplier=1):
    prices = [100+i*.4+(1.8 if i % 2 and noisy else 0) for i in range(104)]
    return [dict(date=date.fromordinal(i+738000).isoformat(), open=p*multiplier,
                 high=(p+.22)*multiplier, low=(p-.22)*multiplier, close=p*multiplier,
                 volume=10_000) for i,p in enumerate(prices)]


def test_adaptive_metrics_separate_directional_continuity_from_price_scale():
    smooth = adaptive_profile(candles())
    noisy = adaptive_profile(candles(noisy=True))
    scaled = adaptive_profile(candles(multiplier=100))
    assert smooth["status"] == noisy["status"] == "eligible"
    assert smooth["efficiency"] > noisy["efficiency"]
    assert noisy["typical_range"] > smooth["typical_range"]
    assert isclose(scaled["typical_range"], smooth["typical_range"], rel_tol=1e-12)
    assert isclose(scaled["efficiency"], smooth["efficiency"], rel_tol=1e-12)


def test_bad_coverage_and_isolated_price_jump_fall_back_without_selecting():
    for chart, options, reason in [
        (candles()[:18], {}, "insufficient_history"),
        (candles(), {"coverage_verified": False}, "unverified_coverage"),
        (candles(), {}, "structural_jump"),
    ]:
        if reason == "structural_jump":
            for key in ("open","high","low","close"):
                chart[-1][key] *= 1.25
        profile = adaptive_profile(chart, **options)
        assert profile["status"] == "fixed_fallback"
        assert profile["reason"] == reason
        assert discovery_queue(chart, "volatility_elasticity", coverage_verified=False)[0] == (
            discovery_queue(chart, "fixed")[0]
        )


def test_profile_does_not_upgrade_unordered_or_nontrading_quotes():
    chart = candles()
    for bar in chart[-20:]:
        bar["volume"] = 0
    assert adaptive_profile(chart)["reason"] == "sparse_trading"


def test_invalid_ohlc_stays_out_of_the_shadow_queue():
    chart = candles()
    chart[-1]["high"] = float("nan")
    for mode in ("fixed", "volatility", "volatility_elasticity"):
        jobs, report = discovery_queue(chart, mode)
        assert jobs == []
        assert report["reason"] == "invalid_ohlc"


def test_unreported_or_nonfinite_volume_does_not_pass_liquidity_check():
    bars = candles()
    for row in bars[-20:]:
        row["volume"] = float("nan")
    assert adaptive_profile(bars)["reason"] == "unverified_volume"
