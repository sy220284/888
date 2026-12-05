"""5d isolation: packed matrix axes and F1 checkpoint prefix safety.

PackedPriceMatrix keys axes by the (high, low) sequence only. That is safe
exactly because PriceAxis derives every feature (pivots, interval extrema,
decimal scale) from high/low alone; these tests pin that contract with two
charts that share high/low but differ in close, volume and dates.
"""
from datetime import datetime, timedelta
from math import sin
from types import SimpleNamespace

import numpy as np

from app.indicators import chan_f1
from app.indicators.theory_compute import packed_theory_axes, price_axis, theory_scope
from app.services.theory_checkpoints import daily_f1_checkpoint


def _chart(offset_close, volume, start_day):
    base = datetime(2025, 1, 1) + timedelta(days=start_day)
    return [{"date": (base + timedelta(days=i)).isoformat(),
             "high": 20 + sin(i / 3), "low": 18 + sin(i / 3),
             "close": 19 + offset_close, "volume": volume} for i in range(60)]


def test_same_high_low_different_close_volume_axes_are_equivalent():
    first = _chart(0.0, 100.0, 0)
    second = _chart(5.0, 999.0, 400)
    with packed_theory_axes([first, second]) as batch, theory_scope():
        axis_a = batch.axis(first)
        axis_b = batch.axis(second)
        assert axis_a is axis_b  # shared column: H/L identical by construction
        for radius in (1, 2, 4):
            assert axis_b.pivots(radius).tolist() == price_axis(second).pivots(radius).tolist()
        assert axis_b.interval(3, 40) == price_axis(second).interval(3, 40)


def test_different_high_low_never_shares_a_column():
    first = _chart(0.0, 100.0, 0)
    changed = _chart(0.0, 100.0, 0)
    changed[10] = {**changed[10], "high": changed[10]["high"] + 1}
    with packed_theory_axes([first, changed]) as batch:
        assert batch.axis(first) is not batch.axis(changed)
        assert not np.array_equal(batch.axis(first).high, batch.axis(changed).high)


def test_f1_checkpoint_not_reused_after_price_revision_inside_prefix(tmp_path, monkeypatch):
    rows = [{"dt": datetime(2020, 1, 1) + timedelta(days=i), "open": p,
             "high": p + .2, "low": p - .2, "close": p, "volume": 1000.}
            for i in range(300) for p in [30 + 4 * sin(i / 4) + 3 * sin(i / 23) + i / 150]]
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    base = daily_f1_checkpoint(repo, "600000.SH", "raw", rows[:280], "81")
    assert base == chan_f1.analyze_f1(rows[:280], "81")
    revised = [dict(b) for b in rows]
    revised[5]["high"] += 3.0  # price revision well inside the saved prefix
    calls = []
    original = chan_f1.find_xds

    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(chan_f1, "find_xds", counted)
        got = daily_f1_checkpoint(repo, "600000.SH", "raw", revised, "81")
    assert got == chan_f1.analyze_f1(revised, "81")
    assert calls  # stale segments were recomputed, not silently reused
