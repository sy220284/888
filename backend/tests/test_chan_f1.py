from datetime import datetime, timedelta

from chan.xd import XD

from app.indicators.chan_f1 import analyze_movement_levels, freeze_f1


def segments(prices):
    start = datetime(2025, 1, 1)
    return [XD("up" if b > a else "down", (start + timedelta(days=i), a, i),
               (start + timedelta(days=i+1), b, i+1), 1, complete=True,
               evidence_dt=start + timedelta(days=i+2))
            for i, (a, b) in enumerate(zip(prices, prices[1:]))]


def test_f1_requires_complete_type_and_later_confirmation():
    items = segments([10, 20, 12, 18, 25, 22, 15])
    batches = [(s.evidence_dt, items[:i+1]) for i, s in enumerate(items)]
    before, _, _ = freeze_f1(batches[:-1])
    result, evidence, status = freeze_f1(batches)
    assert not before
    assert len(result) == 1
    move = result[0]
    assert move.kind == "consolidation"
    assert len(move.unit_ids) == 5
    assert len(move.evidence_ids) == 6
    assert move.confirmed_dt == items[-1].evidence_dt > move.end_dt
    assert evidence[-1]["confirmed_dt"] == str(move.confirmed_dt)
    assert status == "conditional_on_window_origin"


def test_f1_revision_rejected():
    items = segments([10, 20, 12, 18, 25, 22, 15])
    changed = segments([10, 21, 12, 18, 25, 22, 15])
    result, _, status = freeze_f1([(items[0].evidence_dt, items[:1]),
                                  (items[-1].evidence_dt, changed)])
    assert result == []
    assert status == "confirmed_segment_revision"


def test_f1_levels_use_same_bar_coordinates_and_original_point_chain():
    from chan import ConfirmedMoveType

    start = datetime(2025, 1, 1)
    prices = [100, 120, 110, 115]
    units = [ConfirmedMoveType(
        str(i), "L1", "consolidation", "up" if b > a else "down",
        start + timedelta(days=i), start + timedelta(days=i+1), a, b, min(a,b), max(a,b),
        start + timedelta(days=i+2), (f"seg-{i}",), (f"seg-{i}",), ((min(a,b)+1, max(a,b)-1),),
    ) for i, (a,b) in enumerate(zip(prices, prices[1:]))]
    bars = [{"dt": start + timedelta(days=i), "open": p, "high": p+1, "low": p-1,
             "close": p, "volume": 100} for i, p in enumerate(prices + [116])]
    levels = analyze_movement_levels(units, bars)
    assert levels[0]["next_level_lineage"]["centers"]
    assert levels[0]["next_level_points"]["first_points"] == []
    assert levels[0]["next_level_scan"]["results"] == []
