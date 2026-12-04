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


def test_automatic_chain_matches_upstream_force_rejection():
    # chan-lun-core tests/test_strict.py TestStrictNestedChain: pinned adf9cad.
    from chan import ConfirmedMove, scan_strict_divergence
    from app.indicators.chan_f1 import automatic_chains

    start = datetime(2025,1,1)
    def make(rows, level, begin):
        result = []
        for i,(a,b,hours) in enumerate(rows):
            end = begin+timedelta(hours=hours)
            result.append(ConfirmedMove(f"{level}-{i}",level,"up" if b>a else "down",
                                        begin,end,a,b,min(a,b),max(a,b),end+timedelta(minutes=2)))
            begin=end
        return result
    prices = [120,110,115,108,114,90,95,88,94,70,74,68,72,67,69,65,76,70,78,75,82,76,86]
    units = make([(a,b,20) for a,b in zip(prices,prices[1:])],"base",start)
    sub = make([(72,70,10),(70,67.5,5),(67.5,69,10),(69,68,5),(68,69.5,5),(69.5,65,25)],
               "sub",start+timedelta(hours=240))
    now = units[-1].confirmed_dt+timedelta(days=1)
    scan = scan_strict_divergence(units,now,"main")
    result = automatic_chains(scan,units,[("sub",sub)],now)
    assert result[0]["nested"]["levels"][0]["status"] == "force_not_declining"
    assert result[0]["nested"]["break_depth"] == 1
    assert result[0]["completion"]["complete"] is False


def test_f1_rejects_evidence_beyond_observation():
    import pytest

    items = segments([10, 20, 12, 18, 25, 22, 15])
    with pytest.raises(ValueError, match="当前可见"):
        freeze_f1([(items[-1].end_dt, items)])


def test_structure_only_replay_matches_full_analyzer_by_observation():
    from math import sin

    from chan import analyze_bars, find_xds

    from app.indicators.chan_f1 import analyze_f1

    rows = [{"dt": datetime(2025, 1, 1) + timedelta(days=i), "open": p,
             "high": p + .2, "low": p - .2, "close": p, "volume": 1000.}
            for i in range(240) for p in [20 + 4 * sin(i / 4) + 3 * sin(i / 23) + i / 90]]
    for standard in ("81", "106"):
        expected = []
        for stop, row in enumerate(rows, start=1):
            full = analyze_bars(rows[:stop], bi_standard=standard)
            expected.append((row["dt"], [seg for seg in find_xds(full.bis[:-1]) if seg.complete]))
        moves, segments, status = freeze_f1(expected)
        actual = analyze_f1(rows, standard)
        assert actual["status"] == status
        assert actual["segments"] == segments
        assert actual["levels"] == analyze_movement_levels(moves, rows)


def test_september_new_stroke_counts_original_lines_and_disjoint_merged_triples():
    from app.indicators.chan_strokes import analyze_chan_profile

    ranges = [(5, 9), (3, 7), (4, 8), (5, 8), (6, 10), (7, 11), (6, 9)]
    def rows(ranges):
        return [{"dt": datetime(2025, 1, 1) + timedelta(days=i), "low": low, "high": high,
                 "open": (low + high) / 2, "close": (low + high) / 2, "volume": 1.}
                for i, (low, high) in enumerate(ranges)]
    new = analyze_chan_profile(rows(ranges), "2007-09-18")
    assert [(bi.start_value, bi.end_value) for bi in new.bis] == [(3, 11)]
    assert not analyze_chan_profile(rows(ranges[:-1]), "2007-09-18").bis
    assert not analyze_chan_profile(rows(ranges), "81").bis
    assert not analyze_chan_profile(rows(ranges[:3] + ranges[5:]), "2007-09-18").bis


def test_incremental_inclusion_matches_all_three_profiles_on_every_prefix():
    from random import Random

    from chan import find_xds

    from app.indicators.chan_f1 import _structure_prefixes, analyze_f1
    from app.indicators.chan_strokes import stroke_structure

    random = Random(982)
    start = datetime(2024, 1, 1)
    bar_ranges = [(130, 70), (125, 75), (126, 74), (127, 74)]
    for i in range(420):
        mid = 100 + 12 * ((i // 8) % 2) + random.randrange(-12, 13)
        bar_ranges.append((mid + random.randrange(2, 8), mid - random.randrange(2, 8)))
    bars = [{"dt": start + timedelta(days=i), "open": (hi + lo) / 2, "close": (hi + lo) / 2,
             "high": float(hi), "low": float(lo), "volume": 100.0}
            for i, (hi, lo) in enumerate(bar_ranges)]
    for standard in ("81", "106", "2007-09-18"):
        snapshots = []
        for stop, incremental in enumerate(_structure_prefixes(bars, standard), 1):
            full = stroke_structure(bars[:stop], standard)[2]
            assert [stroke.to_dict() for stroke in incremental] == [stroke.to_dict() for stroke in full]
            snapshots.append((bars[stop - 1]["dt"], [xd for xd in find_xds(full[:-1]) if xd.complete]))
        _, evidence, status = freeze_f1(snapshots)
        actual = analyze_f1(bars, standard)
        assert actual["segments"] == evidence
        assert actual["status"] == status


def test_long_prefix_replay_matches_reference_and_reports_cold_cost():
    from math import sin
    from time import perf_counter

    from app.indicators.chan_f1 import _structure_prefixes, analyze_f1
    from app.indicators.chan_strokes import stroke_structure

    rows = [{"dt": datetime(2016, 1, 1) + timedelta(days=i), "open": p,
             "high": p + .2, "low": p - .2, "close": p, "volume": 1000.}
            for i in range(2520) for p in [30 + 4 * sin(i / 4) + 3 * sin(i / 23) + i / 150]]
    for standard in ("81", "106", "2007-09-18"):
        for stop, incremental in enumerate(_structure_prefixes(rows, standard), 1):
            if stop % 127 == 0 or stop == len(rows):
                expected = stroke_structure(rows[:stop], standard)[2]
                assert [b.to_dict() for b in incremental] == [b.to_dict() for b in expected]
        for size in (600, 1260, 2520):
            t = perf_counter()
            result = analyze_f1(rows[:size], standard)
            print(f"F1 cold {standard} {size}: {(perf_counter()-t)*1000:.1f} ms; {len(result['segments'])} segments")


def test_persistent_f1_append_and_revision(tmp_path, monkeypatch):
    from math import sin
    from types import SimpleNamespace
    from app.indicators import chan_f1
    from app.services.theory_checkpoints import daily_f1_checkpoint

    rows = [{"dt": datetime(2020, 1, 1) + timedelta(days=i), "open": p,
             "high": p+.2, "low": p-.2, "close": p, "volume": 1000.}
            for i in range(900) for p in [30+4*sin(i/4)+3*sin(i/23)+i/150]]
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    for standard in ("81", "106", "2007-09-18"):
        expected = chan_f1.analyze_f1(rows, standard)
        base = daily_f1_checkpoint(repo, "600000.SH", "qfq", rows[:870], standard)
        assert base == chan_f1.analyze_f1(rows[:870], standard)
        calls = []
        original = chan_f1.find_xds
        def counted(*args, **kwargs):
            calls.append(1)
            return original(*args, **kwargs)
        with monkeypatch.context() as patch:
            patch.setattr(chan_f1, "find_xds", counted)
            assert daily_f1_checkpoint(repo, "600000.SH", "qfq", rows, standard) == expected
            assert len(calls) < 30
            calls.clear()
            assert daily_f1_checkpoint(repo, "600000.SH", "qfq", rows, standard) == expected
            assert not calls
        revised = [dict(b) for b in rows]
        revised[10]["volume"] = 2000.
        assert daily_f1_checkpoint(repo, "600000.SH", "qfq", revised, standard) == chan_f1.analyze_f1(revised, standard)
        assert daily_f1_checkpoint(repo, "600000.SH", "qfq", revised[1:], standard) == chan_f1.analyze_f1(revised[1:], standard)


def test_compiled_f1_resume_reproduces_visible_changes_at_checkpoint():
    from math import sin

    from app.indicators.chan_compiled import compiled_prefixes

    rows = [{"dt": datetime(2020, 1, 1) + timedelta(days=i), "close": price,
             "high": price + 0.4, "low": price - 0.2}
            for i in range(95) for price in [20 + 5 * sin(i / 5) + i / 20]]
    for standard in ("81", "106", "2007-09-18"):
        full = list(compiled_prefixes(rows, standard, changed_only=True))
        for first in (1, 16, 49, 80, len(rows) - 1):
            resumed = list(compiled_prefixes(rows, standard, changed_only=True, first=first))
            assert [(i, [b.to_dict() for b in strokes]) for i, strokes in resumed] == [
                (i, [b.to_dict() for b in strokes]) for i, strokes in full if i >= first
            ]
