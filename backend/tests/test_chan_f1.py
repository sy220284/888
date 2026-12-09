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


def test_automatic_chain_requires_macd_evidence():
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
    from app.indicators.chan_macd_evidence import MacdEvidence
    result = automatic_chains(scan, units, [("sub", sub)], now, MacdEvidence({}, now))
    assert result[0]["scope"] == "conditional_f1_ancestry_macd"
    assert result[0]["nested"] is None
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


def test_new_stroke_extreme_ties_never_certify_too_short_raw_interval():
    from app.indicators.chan_compiled import compiled_prefixes
    from app.indicators.chan_strokes import stroke_structure

    # The downward inclusion merges these adjacent low-96 candles at
    # source index 3 and 4. The next high is at index 7: 3→7 has
    # three intervening rows, but 4→7 has two.
    ranges = [(100,103),(97,103),(98,103),(96,100),(96,102),
              (99,102),(100,103),(101,106),(100,104)]

    def check(rows, expected):
        bars = [{"dt": datetime(2025,1,1)+timedelta(days=i), "low":float(lo),
                 "high":float(hi),"open":(hi+lo)/2,"close":(hi+lo)/2,"volume":1.}
                for i,(lo,hi) in enumerate(rows)]
        compiled = list(compiled_prefixes(bars,"2007-09-18"))
        for j,prefix in enumerate(compiled,1):
            _,_,full=stroke_structure(bars[:j],"2007-09-18")
            assert [b.to_dict() for b in prefix]==[b.to_dict() for b in full]
        assert [(b.start_value,b.end_value) for b in compiled[-1]]==expected

    def mirror(rows):
        return [(200-hi,200-lo) for lo,hi in rows]

    unique = [*ranges[:4],(96.1,102),*ranges[5:]]
    # If the high is a further bar away, the ambiguous low is legal
    # under both candidate coordinates.
    wider = [*ranges[:7],(100.5,104),*ranges[7:]]
    for rows, expected in ((ranges,[]),(unique,[(96.,106.)]),(wider,[(96.,106.)])):
        check(rows,expected)
        check(mirror(rows),[(200-a,200-b) for a,b in expected])


def test_frozen_real_etf_confirms_pens_and_first_center_events_at_annotated_times():
    """Independent upstream manual 0.9.3 ETF fixture, at its native pen level."""
    import json
    from pathlib import Path

    from chan import ConfirmedMove, track_center_lineage
    from app.indicators.chan_compiled import compiled_prefixes

    data=json.loads((Path(__file__).parent/"fixtures"/"chan_upstream_completed.json").read_text())
    for case in data["cases"]:
        bars=[dict(dt=datetime.fromisoformat(row["dt"]),open=row["open"],close=row["close"],
                   high=row["high"],low=row["low"],volume=row["vol"]) for row in case["raw_rows"]]
        fixed_expected=case["units"]
        seen={}
        formation=[]
        snapshots=list(compiled_prefixes(bars,case["standard"]))
        for count,strokes in enumerate(snapshots,1):
            seen.update({i: min(count,seen.get(i,count)) for i in range(len(strokes[:-1]))})
            records = [(b.direction,b.start_index,b.end_index,round(b.start_value*1000),round(b.end_value*1000))
                       for b in strokes[:-1]]
            assert records==[(b["direction"],b["start_index"],b["end_index"],b["start_ticks"],b["end_ticks"])
                             for b in fixed_expected[:len(records)]]
        assert list(seen.values())==case["foundation"]["bis_confirmed_raw_count"]
        units=[]
        for i,(unit,frozen) in enumerate(zip(snapshots[-1][:-1],fixed_expected,strict=True)):
            first_visible=bars[seen[i]-1]["dt"]+timedelta(hours=15,minutes=5)
            assert first_visible==datetime.fromisoformat(frozen["confirmed_dt"])
            assert (unit.start_dt.date().isoformat(),unit.end_dt.date().isoformat())==(
                frozen["start_dt"],frozen["end_dt"])
            assert (round(unit.low*1000),round(unit.high*1000))==(frozen["low_ticks"],frozen["high_ticks"])
            units.append(ConfirmedMove(str(i),"bi",unit.direction,unit.start_dt,unit.end_dt,
                                       unit.start_value,unit.end_value,unit.low,unit.high,first_visible))
        for name in ("A","B"):
            role=case["roles"][name]
            event=next(row for row in case["ledger"] if row["event"]==name+"_open")
            known=datetime.fromisoformat(event["first_dt"])
            prior=track_center_lineage(units,known-timedelta(microseconds=1), "trend")
            current=track_center_lineage(units,known,"trend")
            assert all(snap.unit_ids[0]!=str(role["zn"][0]) for snap in prior.centers)
            formed=next(snap for snap in current.centers if snap.unit_ids[0]==str(role["zn"][0]))
            assert formed.confirmed_dt==known
            assert tuple(round(getattr(formed,k)*1000) for k in ("zd","zg","dd","gg"))==tuple(
                role[k] for k in ("zd","zg","dd","gg"))
            formation.append(formed)
        assert case["trend"]["direction"]=="up"
        assert round((formation[1].dd-formation[0].gg)*1000)==case["roles"]["gap_ticks"]>0



def test_frozen_f1_state_resumes_without_replaying_confirmed_movements(monkeypatch):
    from app.indicators import chan_f1
    items = segments([10, 20, 12, 18, 25, 22, 15, 19, 13])
    batches = [(s.evidence_dt, items[:i+1]) for i,s in enumerate(items)]
    expected = freeze_f1(batches)
    state = {}
    freeze_f1(batches[:6], state=state)
    calls = []
    original = chan_f1.CausalPartitionCursor.advance
    def measured(self, units, stop=None):
        calls.append((self.seen, len(units)))
        return original(self, units, stop)
    monkeypatch.setattr(chan_f1.CausalPartitionCursor, "advance", measured)
    assert freeze_f1(batches[6:], state=state) == expected
    assert calls == [(6, 7), (7, 8)]
    assert freeze_f1([], state=state) == expected
    assert len(calls) == 2


def test_segment_search_stops_after_earliest_proof_but_checks_competing_starts(monkeypatch):
    from types import SimpleNamespace

    from chan import xd

    prices = [10, 18, 15, 20, 17, 22, 18, 24, 20, 26, 21, 28, 23, 30, 25]
    strokes = [SimpleNamespace(direction="up" if a < b else "down", start_value=a,
                               end_value=b, low=min(a, b), high=max(a, b))
               for a, b in zip(prices, prices[1:], strict=False)]
    visited = []

    def candidate_end(_bars, _start, candidate, _left, _context, _memo):
        visited.append(candidate)
        evidence = {3: 11, 5: 8}.get(candidate)
        return (candidate, evidence, 1) if evidence is not None else None

    monkeypatch.setattr(xd, "_candidate_end", candidate_end)
    assert xd._segment_end(strokes, 0) == (5, 8, 1)
    assert {3, 5, 7} == set(visited)


def test_persisted_compiled_state_resumes_without_old_bar_transitions(monkeypatch):
    """A JSON round trip resumes the numerical kernel at the verified boundary."""
    import json
    from math import sin
    from app.indicators import chan_compiled as module

    rows = [{"dt": datetime(2020, 1, 1) + timedelta(days=i), "close": p,
             "high": p + .4, "low": p - .2}
            for i in range(251) for p in [20 + 5*sin(i/5) + sin(i/2) + i/20]]
    original = module._stroke_events
    starts = []

    def checked(high, low, ma, standard, first, resume, save_at, initial):
        starts.append((first, resume, save_at, len(initial[0])))
        return original(high, low, ma, standard, first, resume, save_at, initial)

    monkeypatch.setattr(module, "_stroke_events", checked)
    def serialize(snapshots):
        return [(i, [b.to_dict() for b in strokes]) for i, strokes in snapshots]

    for standard in ("81", "106", "2007-09-18"):
        full = serialize(module.compiled_prefixes(rows, standard, changed_only=True))
        for first in (1, 16, 49, 80, 200, len(rows)-1):
            state = {}
            # Simulates a terminal override: the last observed bar is excluded
            # from the reusable numerical checkpoint.
            list(module.compiled_prefixes(rows[:first+1], standard, changed_only=True,
                                          checkpoint=state, save_at=first))
            state = json.loads(json.dumps(state))
            assert state["count"] == first
            resumed = serialize(module.compiled_prefixes(rows, standard, changed_only=True,
                                                         first=first, checkpoint=state))
            assert starts[-1][:3] == (first, first, len(rows))
            assert starts[-1][3] > 0
            assert resumed == [(i, strokes) for i, strokes in full if i >= first]
            assert state["count"] == len(rows)


def test_incremental_segment_proofs_match_full_search_on_append_and_revision():
    from random import Random
    from types import SimpleNamespace
    from chan.xd import find_xds

    rng = Random(907)
    reused = False
    for seed in range(12):
        prices = [100.]
        for i in range(90):
            prices.append(prices[-1] + (1 if i % 2 == 0 else -1) * rng.uniform(1, 12))
        def pens(values):
            return [SimpleNamespace(direction="up" if b > a else "down",
                     start_index=i, end_index=i+1, start_dt=i, end_dt=i+1,
                     start_value=a, end_value=b, low=min(a,b), high=max(a,b))
                    for i,(a,b) in enumerate(zip(values, values[1:]))]
        bis = pens(prices)
        state = {}
        for n in range(1, len(bis)+1):
            previous = state.get("segments", ())
            result = find_xds(bis[:n], replay_state=state)
            assert [x.to_dict() for x in result] == [x.to_dict() for x in find_xds(bis[:n])]
            if previous and result and result[0] is previous[0]:
                reused = True
        revised = prices.copy()
        # Retain alternating direction at the changed trough.
        revised[16] = min(prices[15], prices[17]) - 1
        changed = pens(revised)
        for sample in (changed, changed[:40], bis):
            assert [x.to_dict() for x in find_xds(sample, replay_state=state)] == [
                x.to_dict() for x in find_xds(sample)]
    assert reused


def test_confirmed_partition_suffix_has_global_traces():
    from chan.recurse import _level_up_traced

    items = segments([10,20,12,18,25,22,15,19,13,23,20,14,18,11,19])
    for n in range(1, len(items)+1):
        full, trace = _level_up_traced(items[:n])
        for m in full:
            if not m.complete:
                break
            start = m.seg_end + 1
            suffix, suffix_trace = _level_up_traced(items[:n], start=start)
            expected = [(x,t) for x,t in zip(full,trace) if x.seg_start >= start]
            assert [(x.to_dict(), t) for x,t in zip(suffix,suffix_trace)] == [
                (x.to_dict(),t) for x,t in expected]


def test_single_pass_f2_matches_prefix_oracle_with_batched_arrivals():
    import json
    from random import Random
    from chan import ConfirmedMove, ConfirmedMoveType, confirm_level_up
    from chan.recurse import _level_up_traced

    rng = Random(603)
    start = datetime(2025,1,1)
    for sample in range(25):
        prices = [1000.]
        for i in range(100):
            prices.append(prices[-1]+(1 if i%2==0 else -1)*rng.uniform(1,15))
        units = [ConfirmedMove(str(i),"L1","up" if b>a else "down",
                 start+timedelta(days=i),start+timedelta(days=i+1),a,b,min(a,b),max(a,b),
                 start+timedelta(days=(i//3+1)*3+1))
                 for i,(a,b) in enumerate(zip(prices,prices[1:]))]
        expected, formations = {}, {}
        for stop in range(1,len(units)+1):
            if stop<len(units) and units[stop-1].confirmed_dt==units[stop].confirmed_dt:
                continue
            prefix=units[:stop]
            moves,traces=_level_up_traced(prefix)
            for move,spans in zip(moves,traces):
                if not move.complete:
                    continue
                first,last=prefix[move.seg_start],prefix[move.seg_end]
                key=json.dumps(["L2",first.move_id],ensure_ascii=False,separators=(",",":"))
                expected.setdefault(key,ConfirmedMoveType(
                    key,"L2",move.kind,move.direction,move.start_dt,move.end_dt,
                    first.start_price,last.end_price,move.low,move.high,prefix[-1].confirmed_dt,
                    tuple(u.move_id for u in prefix[move.seg_start:move.seg_end+1]),
                    tuple(u.move_id for u in prefix),tuple(move.centers)))
                formations.setdefault(key,tuple(tuple(u.move_id for u in prefix[a:b+1])
                                                for a,b,_ in spans))
        actual_formations={}
        actual=confirm_level_up(units,units[-1].confirmed_dt,"L2",center_formations=actual_formations)
        assert actual==list(expected.values())
        assert actual_formations==formations


def test_lineage_suffix_replay_matches_full_prefix_oracle(monkeypatch):
    from random import Random
    from chan import ConfirmedMove
    from chan import lineage
    from chan.recurse import _level_up_traced

    rng = Random(845)
    start = datetime(2025, 1, 1)
    for sample in range(25):
        prices = [1000.]
        for i in range(100):
            prices.append(prices[-1] + (1 if i % 2 == 0 else -1) * rng.uniform(1, 15))
        units = [ConfirmedMove(str(i), "L1", "up" if b > a else "down",
                 start + timedelta(days=i), start + timedelta(days=i+1), a, b,
                 min(a, b), max(a, b), start + timedelta(days=(i//3+1)*3+1))
                 for i, (a, b) in enumerate(zip(prices, prices[1:]))]
        actual = lineage.track_center_lineage(units, units[-1].confirmed_dt, "L2", "L3")
        with monkeypatch.context() as m:
            m.setattr(lineage, "_lineage_partition", lambda prefix, boundary: _level_up_traced(prefix))
            expected = lineage.track_center_lineage(units, units[-1].confirmed_dt, "L2", "L3")
        assert actual == expected


def test_causal_partition_is_shared_across_completion_consumers(monkeypatch):
    from chan import completion
    from chan import ConfirmedMove
    from chan.recurse import _level_up_traced

    start = datetime(2025, 1, 1)
    prices = [10, 20, 12, 18, 25, 22, 15, 19, 13]
    units = [ConfirmedMove(str(i), "L1", "up" if b > a else "down",
             start + timedelta(days=i), start + timedelta(days=i+1), a, b,
             min(a, b), max(a, b), start + timedelta(days=i+2))
             for i, (a, b) in enumerate(zip(prices, prices[1:]))]
    calls = []
    def trace(*args, **kwargs):
        calls.append(1)
        return _level_up_traced(*args, **kwargs)
    completion._causal_partition.cache_clear()
    monkeypatch.setattr(completion, "_level_up_traced", trace)
    try:
        first = completion.confirm_level_up(units, units[-1].confirmed_dt, "L2")
        completion.confirmed_partition(units)
        assert completion.confirm_level_up(units, units[-1].confirmed_dt, "L2") == first
        assert len(calls) == 1
    finally:
        completion._causal_partition.cache_clear()


def test_unchanged_upstream_movements_reuse_upper_levels(monkeypatch):
    from app.indicators import chan_f1
    from datetime import datetime, timedelta

    first = datetime(2025, 1, 1)
    rows = [{"dt":first + timedelta(days=i), "open":10., "high":11.,
             "low":9., "close":10., "volume":100.} for i in range(24)]
    checkpoint = {}
    reference = chan_f1.analyze_f1(rows, "81")
    chan_f1.analyze_f1(rows[:-1], "81", checkpoint=checkpoint)
    original = chan_f1.analyze_movement_levels
    calls = []

    def trace(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(chan_f1, "analyze_movement_levels", trace)
    assert chan_f1.analyze_f1(rows, "81", checkpoint=checkpoint) == reference
    assert not calls
    changed = [dict(r) for r in rows]
    changed[0]["high"] = 12.
    chan_f1.analyze_f1(changed, "81", checkpoint=checkpoint)
    assert len(calls) == 1


def test_upper_partition_and_lineage_checkpoint_exact_append_batch_revision(monkeypatch):
    import json
    from random import Random
    from chan import ConfirmedMove
    from chan.completion import prepared_causal_partition, confirm_level_up, confirmed_partition
    from chan.lineage import track_center_lineage
    from chan.recurse import CausalPartitionCursor

    rng=Random(6507)
    start=datetime(2025,1,1)
    prices=[100.]
    for i in range(90):
        prices.append(prices[-1]+rng.choice([-6.,-3.,2.,7.]))
    units=[ConfirmedMove(str(i),"L1","up" if b>a else "down",start+timedelta(days=i),
             start+timedelta(days=i+1),a,b,min(a,b),max(a,b),
             start+timedelta(days=(i//3+1)*3+1)) for i,(a,b) in enumerate(zip(prices,prices[1:]))]
    state={};lineage_state={}
    for n in list(range(1,91))+[67,90]:
        current=units[:n]
        as_of=current[-1].confirmed_dt
        expected=confirm_level_up(current,as_of,"L2")
        expected_lineage=track_center_lineage(current,as_of,"L2","L3")
        state=json.loads(json.dumps(state))
        lineage_state=json.loads(json.dumps(lineage_state))
        with prepared_causal_partition(current,as_of,"L2",state):
            actual=confirm_level_up(current,as_of,"L2")
            assert actual==expected
            assert confirmed_partition(current)==confirmed_partition(list(current))
        assert track_center_lineage(current,as_of,"L2","L3",checkpoint=lineage_state)==expected_lineage

    revised=list(units)
    revised[8]=revised[8]._replace(high=revised[8].high+1)
    expected=confirm_level_up(revised,revised[-1].confirmed_dt,"L2")
    with prepared_causal_partition(revised,revised[-1].confirmed_dt,"L2",state):
        assert confirm_level_up(revised,revised[-1].confirmed_dt,"L2")==expected
    assert track_center_lineage(revised,revised[-1].confirmed_dt,"L2","L3",checkpoint=lineage_state)==track_center_lineage(revised,revised[-1].confirmed_dt,"L2","L3")
    # Now prove an unchanged prefix starts at the persisted boundary, not 0.
    calls=[]
    original=CausalPartitionCursor.advance
    def observed(self,values,stop=None):
        calls.append(self.seen)
        return original(self,values,stop)
    monkeypatch.setattr(CausalPartitionCursor,"advance",observed)
    with prepared_causal_partition(revised,revised[-1].confirmed_dt,"L2",state):
        assert confirm_level_up(revised,revised[-1].confirmed_dt,"L2")==expected
    assert calls==[len(revised)]


def test_origin_review_replays_original_arrival_batches():
    from app.indicators.chan_origin_review import review_origins
    items=segments([10,20,12,18,25,22,15,19,14,25,20,10,14])
    batches=[(s.evidence_dt,items[:i+1]) for i,s in enumerate(items)]
    _,evidence,_=freeze_f1(batches)
    start=items[0].start_dt
    inputs=[{"dt":start+timedelta(days=i),"open":20.,"high":21.,"low":19.,"close":20.}
            for i in range(len(items)+2)]
    review=review_origins(evidence,inputs)
    assert review["evaluated_origins"]==len(items)-2
    for i,row in enumerate(review["candidates"]):
        moves,_,_=freeze_f1([(s.evidence_dt,items[i:j+1]) for j,s in enumerate(items) if j>=i])
        assert row["movement_count"]==len(moves)
    assert review["scope"]=="conditional_origin_hypotheses"


def test_early_warning_uses_weaker_same_side_macd_before_strict_confirmation():
    from app.indicators.chan_early_warning import compare_legs
    start=datetime(2025,1,1)
    bars=[{"dt":start+timedelta(days=i),"high":11.,"low":9.,"close":10.} for i in range(40)]
    bars[25].update(high=20.,close=19.)
    bars[36].update(high=21.,close=20.)
    bars[-1]["close"]=19.
    hist=[2.]*40
    for i in range(31,37):
        hist[i]=.5
    warning=compare_legs(bars,hist,20,25,30,1,[100.]*40)
    assert warning["direction"]=="down"
    assert warning["status"]=="strengthening"
    assert warning["invalidation"]==21.
    assert warning["macd_rate_ratio"]==.25
    assert compare_legs(bars,[2.]*40,20,25,30,1,[100.]*40) is None


def test_rejected_partition_does_not_permanently_block_later_valid_movement(monkeypatch):
    from app.indicators import chan_f1
    items = segments([10,20,12,18,25,22,15,19,14,25,20,10,14,22,15,25,21,12,20,15,25,17])
    batches = [(s.evidence_dt,items[:i+1]) for i,s in enumerate(items)]
    decisions = []
    def reject_first(*args):
        decisions.append(1)
        return len(decisions) > 1
    monkeypatch.setattr(chan_f1,"_peripheral_separated",reject_first)
    moves, _, _ = freeze_f1(batches)
    assert len(decisions)>1
    assert moves


def test_unchanged_closed_period_reuses_durable_f1_result_without_recalculation(tmp_path, monkeypatch):
    import pytest
    from types import SimpleNamespace
    from app.indicators import chan_f1
    from app.services import theory_checkpoints as store

    first = datetime(2025, 1, 1)
    rows = [{"dt": first + timedelta(days=i), "open": 10., "high": 11.,
             "low": 9., "close": 10., "volume": 100.} for i in range(24)]
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    initial = store.daily_f1_checkpoint(repo, "600000.SH", "raw", rows, "81",
                                        period="week", final_segments=[])
    with monkeypatch.context() as patch:
        def unexpected(*args, **kwargs):
            pytest.fail("unchanged chart must not be calculated or written again")
        patch.setattr(chan_f1, "analyze_f1", unexpected)
        patch.setattr(store, "_write_checkpoint", unexpected)
        assert store.daily_f1_checkpoint(repo, "600000.SH", "raw", rows, "81",
                                         period="week", final_segments=[]) == initial
    changed = [dict(row) for row in rows]
    changed[-1]["volume"] += 1
    assert store.daily_f1_checkpoint(repo, "600000.SH", "raw", changed, "81",
                                     period="week", final_segments=[]) == chan_f1.analyze_f1(changed, "81", [])


def test_f1_checkpoint_does_not_hash_full_new_input_twice(tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    from types import SimpleNamespace
    from app.indicators import chan_f1
    from app.services.theory_checkpoints import daily_f1_checkpoint

    start = datetime(2025, 1, 2)
    inputs = [{"dt": start+timedelta(days=i), "open": float(20+i%5), "high": float(21+i%5),
               "low": float(19+i%5), "close": float(20+i%5), "volume": 100.} for i in range(160)]
    expected = chan_f1.analyze_f1(inputs)
    original = chan_f1._prefix_digest
    count = []
    def source_digest(data):
        if data == inputs:
            count.append(len(data))
        return original(data)
    monkeypatch.setattr(chan_f1, "_prefix_digest", source_digest)
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    actual = daily_f1_checkpoint(repo, "600000.SH", "raw", inputs, "81")
    assert actual == expected
    assert count == [len(inputs)]
