"""Travel-force isolation: the next-level point chain and its scan evidence
are computed from structure plus MACD auxiliary evidence only. The research
travel proxy is not wired into this path; corrupting it must not change any
level's next_level_points or next_level_scan."""
from datetime import datetime, timedelta

from chan import ConfirmedMoveType

import app.indicators.chan_f1 as chan_f1
from app.indicators import chan_macd_evidence


def _fixture():
    start = datetime(2025, 1, 1)
    prices = [100, 130, 110, 140, 120, 150, 135, 160, 145, 170]
    units = [ConfirmedMoveType(
        str(i), "L1", "consolidation", "up" if b > a else "down",
        start + timedelta(days=i), start + timedelta(days=i + 1), a, b,
        min(a, b), max(a, b), start + timedelta(days=i + 2),
        (f"seg-{i}",), (f"seg-{i}",), ((min(a, b) + 1, max(a, b) - 1),),
    ) for i, (a, b) in enumerate(zip(prices, prices[1:]))]
    bars = [{"dt": start + timedelta(days=i), "open": p, "high": p + 1, "low": p - 1,
             "close": p, "volume": 100} for i, p in enumerate(prices + [172])]
    return units, bars


def test_point_chain_does_not_depend_on_travel_proxy(monkeypatch):
    units, bars = _fixture()
    baseline = chan_f1.analyze_movement_levels(units, bars)
    assert baseline and baseline[0]["next_level_points"] is not None
    # The scan evidence is structure + MACD auxiliary, not the travel proxy.
    assert baseline[0]["next_level_scan"]["evidence_scope"] == chan_macd_evidence.SCOPE

    # Corrupt the travel proxy: neither the point chain nor the scan may move.
    assert not hasattr(chan_f1, "travel_force")
    import chan
    from importlib import import_module
    monkeypatch.setattr(import_module(chan.travel_force.__module__), "travel_force", lambda unit: 1e18)
    degraded = chan_f1.analyze_movement_levels(units, bars)
    assert [level["next_level_points"] for level in degraded] == \
           [level["next_level_points"] for level in baseline]
    assert [level["next_level_scan"] for level in degraded] == \
           [level["next_level_scan"] for level in baseline]
