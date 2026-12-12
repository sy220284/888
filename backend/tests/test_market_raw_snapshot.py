from datetime import date
from pathlib import Path

import polars as pl
import pytest

from app.repository import DataStore, KlineRepository
from app.services import market_raw_snapshot as snapshot


def put(root, day, closes, part="part"):
    path = root / "kline_daily" / f"date={day}" / f"{part}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame({
        "symbol": ["600000.SH", "000001.SZ"][:len(closes)],
        "date": [day] * len(closes), "volume": [None, 200.][:len(closes)],
        **{name: closes for name in ("open", "high", "low", "close")},
    }).write_parquet(path)
    return path


def test_shared_snapshot_exact_restart_append_revision_and_deletion(tmp_path, monkeypatch):
    a, b, c, d = (date(2025, 1, 2), date(2025, 1, 3), date(2025, 2, 3), date(2025, 2, 4))
    put(tmp_path, a, [10., 20.])
    prior = put(tmp_path, b, [11., 21.])
    put(tmp_path, c, [12., 22.])
    store = DataStore(tmp_path, defer_database=True)
    repo = KlineRepository(store)
    original = repo.get_backtest_raw_daily([], a, c, include_volume=True).sort(["symbol", "date"])
    assert repo.prepare_raw_market_snapshot("stock") == {"blocks": 2, "rebuilt": 2, "reused": 0}
    assert repo.prepare_raw_market_snapshot("stock")["rebuilt"] == 0
    store.close()
    store = DataStore(tmp_path, defer_database=True)
    repo = KlineRepository(store)
    scan = repo._scan_raw_daily_files
    calls = []

    def observe(paths, *args):
        calls.append(sorted(Path(p).parent.name for p in paths))
        return scan(paths, *args)

    monkeypatch.setattr(repo, "_scan_raw_daily_files", observe)
    assert repo.get_backtest_raw_daily([], a, c, include_volume=True).sort(["symbol", "date"]).equals(original)
    assert repo.get_theory_raw_daily(["600000.SH"], a, b)["raw_close"].to_list() == [10., 11.]
    assert calls == []
    # New and revised days use the authoritative archive, unaffected dates
    # still use the persistent view. No stale deleted rows enter the result.
    put(tmp_path, d, [13., 23.])
    put(tmp_path, b, [9., 19.])
    assert repo.get_backtest_raw_daily(["600000.SH"], a, d).sort("date")["raw_close"].to_list() == [10., 9., 12., 13.]
    assert calls == [[f"date={b}", f"date={d}"]]
    prior.unlink()
    assert repo.get_backtest_raw_daily(["600000.SH"], a, d).sort("date")["raw_close"].to_list() == [10., 12., 13.]
    assert repo.prepare_raw_market_snapshot("stock") == {"blocks": 2, "rebuilt": 2, "reused": 0}
    calls.clear()
    assert repo.get_backtest_raw_daily(["600000.SH"], a, d).sort("date")["raw_close"].to_list() == [10., 12., 13.]
    assert calls == []
    store.close()


def test_snapshot_publish_cancel_and_corruption(tmp_path):
    day = date(2025, 1, 2)
    put(tmp_path, day, [10., 20.])
    store = DataStore(tmp_path, defer_database=True)
    repo = KlineRepository(store)
    directory = snapshot._directory(tmp_path / "kline_daily")
    repo.prepare_raw_market_snapshot("stock")
    catalog = (directory / "catalog.json").read_bytes()
    put(tmp_path, day, [11., 21.])
    with pytest.raises(ValueError, match="取消"):
        repo.prepare_raw_market_snapshot("stock", cancelled=lambda: True)
    assert (directory / "catalog.json").read_bytes() == catalog
    assert repo.get_backtest_raw_daily(["600000.SH"], day, day)["raw_close"].to_list() == [11.]
    repo.prepare_raw_market_snapshot("stock")
    entry = snapshot._catalog(directory)["2025-01"]
    (directory / entry["file"]).write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="快照文件已变化"):
        repo.get_backtest_raw_daily(["600000.SH"], day, day)
    assert repo.prepare_raw_market_snapshot("stock")["rebuilt"] == 1
    assert repo.get_backtest_raw_daily(["600000.SH"], day, day)["raw_close"].to_list() == [11.]
    store.close()


def test_batch_read_scope_pins_manifest_and_rejects_mid_batch_revision(tmp_path, monkeypatch):
    day = date(2025, 1, 2)
    put(tmp_path, day, [10., 20.])
    store = DataStore(tmp_path, defer_database=True)
    repo = KlineRepository(store)
    repo.prepare_raw_market_snapshot("stock")
    scan = snapshot.date_partition_files
    calls = []

    def count(*args):
        calls.append(args)
        return scan(*args)

    monkeypatch.setattr(snapshot, "date_partition_files", count)
    with snapshot.read_scope():
        for symbol in ("600000.SH", "000001.SZ"):
            assert repo.get_backtest_raw_daily([symbol], day, day).height == 1
    assert len(calls) == 2
    with pytest.raises(ValueError, match="批量计算期间"), snapshot.read_scope():
        repo.get_backtest_raw_daily(["600000.SH"], day, day)
        put(tmp_path, day, [12., 22.])
    assert repo.get_backtest_raw_daily(["600000.SH"], day, day)["raw_close"].to_list() == [12.]
    store.close()

def test_sealed_year_and_active_months(tmp_path):
    old = date(2023, 2, 1)
    new = date(2024, 1, 2)
    later = date(2024, 2, 2)
    put(tmp_path, old, [10.])
    put(tmp_path, date(2023, 3, 1), [11.])
    put(tmp_path, new, [12.])
    put(tmp_path, later, [13.])
    store = DataStore(tmp_path, defer_database=True)
    repo = KlineRepository(store)
    assert repo.prepare_raw_market_snapshot("stock") == {"blocks": 3, "rebuilt": 3, "reused": 0}
    entries = snapshot._catalog(snapshot._directory(tmp_path / "kline_daily"))
    assert set(entries) == {"2023", "2024-01", "2024-02"}
    put(tmp_path, date(2024, 2, 5), [14.])
    assert repo.prepare_raw_market_snapshot("stock") == {"blocks": 3, "rebuilt": 1, "reused": 2}
    assert repo.get_backtest_raw_daily(["600000.SH"], old, date(2024, 2, 5)).sort("date")["raw_close"].to_list() == [10., 11., 12., 13., 14.]
    store.close()


def test_invalid_catalog_entry_rejected_and_rebuilt(tmp_path):
    import json

    day = date(2025, 1, 2)
    put(tmp_path, day, [10.])
    store = DataStore(tmp_path, defer_database=True)
    repo = KlineRepository(store)
    repo.prepare_raw_market_snapshot("stock")
    path = snapshot._directory(tmp_path / "kline_daily") / "catalog.json"
    path.write_text(json.dumps({"format": 1, "months": {"2025-01": {"file": "wrong"}}}))
    with pytest.raises(ValueError, match="索引条目无效"):
        repo.get_backtest_raw_daily(["600000.SH"], day, day)
    assert repo.prepare_raw_market_snapshot("stock")["rebuilt"] == 1
    assert repo.get_backtest_raw_daily(["600000.SH"], day, day)["raw_close"].to_list() == [10.]
    store.close()


def test_scope_reuses_coverage_plan_and_nested_scope_keeps_outer_version(tmp_path, monkeypatch):
    day = date(2025, 1, 2)
    put(tmp_path, day, [10., 20.])
    store = DataStore(tmp_path, defer_database=True)
    repo = KlineRepository(store)
    repo.prepare_raw_market_snapshot("stock")
    original = snapshot._read_plan
    calls = []

    def counted(*args):
        calls.append(args)
        return original(*args)

    monkeypatch.setattr(snapshot, "_read_plan", counted)
    with snapshot.read_scope():
        assert repo.get_backtest_raw_daily(["600000.SH"], day, day).height == 1
        with snapshot.read_scope():
            assert repo.get_backtest_raw_daily(["000001.SZ"], day, day).height == 1
        assert len(calls) == 1
    with pytest.raises(ValueError, match="批量计算期间"), snapshot.read_scope():
        repo.get_backtest_raw_daily(["600000.SH"], day, day)
        with snapshot.read_scope():
            put(tmp_path, day, [11., 21.])
    store.close()


def test_native_benchmark_ingests_only_observable_dates(tmp_path):
    from scripts.benchmark_theory_batch import materialize_history

    first, later = date(2025, 1, 2), date(2025, 1, 3)
    (tmp_path / "adj_factor").mkdir()
    histories = {"600000.SH": (
        [{"date": d, "open": 10., "high": 10., "low": 10., "close": 10., "volume": 100.}
         for d in (first, later)],
        [{"trade_date": first, "ex_factor": 1.}, {"trade_date": later, "ex_factor": 2.}])}
    materialize_history(tmp_path, histories, first, end=first)
    assert not (tmp_path / "kline_daily" / f"date={later}").exists()
    assert pl.read_parquet(tmp_path / "adj_factor" / "all.parquet").height == 1
    materialize_history(tmp_path, histories, later, end=later)
    assert (tmp_path / "kline_daily" / f"date={later}").exists()
    assert pl.read_parquet(tmp_path / "adj_factor" / "all.parquet").height == 2


def test_full_market_staging_preserves_all_instruments_and_daily_factors(tmp_path):
    from types import SimpleNamespace

    from scripts.benchmark_theory_full_market import ingest, stage_archive

    first, later = date(2025, 12, 31), date(2026, 1, 2)
    bars = [{"date": d, "open": 10., "high": 12., "low": 9., "close": 11., "volume": 100.}
            for d in (first, later)]
    events = [{"trade_date": first, "ex_factor": 1.}, {"trade_date": later, "ex_factor": 2.}]
    archive = SimpleNamespace(instruments={"SH600000": [], "SZ000001": []},
                              load=lambda _: (bars, events))
    stage = stage_archive(archive, tmp_path)
    ingest(stage, tmp_path, first)
    assert pl.read_parquet(tmp_path / "kline_daily" / f"date={first}" / "part.parquet").height == 2
    assert not (tmp_path / "kline_daily" / f"date={later}").exists()
    assert pl.read_parquet(tmp_path / "adj_factor" / "all.parquet").height == 2
    ingest(stage, tmp_path, later, after=first)
    assert pl.read_parquet(tmp_path / "kline_daily" / f"date={later}" / "part.parquet").height == 2
    assert pl.read_parquet(tmp_path / "adj_factor" / "all.parquet").height == 4


def test_read_plan_rejects_entire_day_when_only_one_partition_file_changes(tmp_path):
    table = tmp_path / "kline_daily"
    a, b = (table / "date=2025-01-02" / name for name in ("a.parquet", "b.parquet"))
    c = table / "date=2025-01-03" / "a.parquet"
    old = (1, 2, 3, 4, 5)
    revised = (1, 2, 3, 4, 6)
    entry = {"sources": {p.relative_to(table).as_posix(): list(old) for p in (a, b, c)}}
    guards, missing, dates = snapshot._read_plan(table, {a: old, b: revised, c: old}, {"2025-01": entry})
    assert guards == [entry]
    assert missing == {a: old, b: revised}
    assert dates == [date(2025, 1, 3)]
    # A removed file means the remainder of that day must also use the archive.
    assert snapshot._read_plan(table, {a: old, c: old}, {"2025": entry})[1] == {a: old}


def test_read_scope_rejects_auxiliary_revision_or_creation(tmp_path):
    from app.services import market_raw_snapshot as snapshot

    factor = tmp_path / "factor.parquet"
    status = tmp_path / "status.sqlite"
    factor.write_bytes(b"first")
    with snapshot.read_scope():
        snapshot.pin_auxiliary(factor, status)
        with snapshot.read_scope():
            snapshot.pin_auxiliary(factor, status)
    with pytest.raises(ValueError, match="复权或停牌"):
        with snapshot.read_scope():
            snapshot.pin_auxiliary(factor, status)
            status.write_bytes(b"created during read")
    with pytest.raises(ValueError, match="复权或停牌"):
        with snapshot.read_scope():
            snapshot.pin_auxiliary(factor)
            factor.write_bytes(b"second")
            snapshot.pin_auxiliary(factor)


def test_repository_bulk_nontrading_pins_wal_even_when_initially_absent(tmp_path):
    from types import SimpleNamespace
    from app.repository import KlineRepository
    from app.services import daily_trade_status
    from app.services.market_raw_snapshot import read_scope

    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    day = date(2025, 1, 2)
    path = daily_trade_status._path(tmp_path)
    wal = path.with_name(path.name + "-wal")
    with pytest.raises(ValueError, match="停牌证据已更新"), read_scope():
        KlineRepository.get_daily_nontrading_evidence_batch(repo, ["000001.SZ"], day, day, "stock")
        wal.write_bytes(b"new transaction")


def test_manifest_reuses_path_objects_but_restamps_each_file(tmp_path):
    from tivelo_data.legacy import repository_files

    a = date(2025, 1, 2)
    part = put(tmp_path, a, [10.])
    table = part.parent.parent
    first = repository_files.date_partition_files(table, a, a)
    with part.open("ab") as stream:
        stream.write(b"new bytes")
    second = repository_files.date_partition_files(table, a, a)
    assert next(iter(first)) is next(iter(second))
    assert first[part] != second[part]
    part.unlink()
    assert repository_files.date_partition_files(table, a, a) == {}
