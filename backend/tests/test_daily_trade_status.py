"""Suspension-evidence scoping (M5) and write-ordering/failure behaviour (M4).

M5: the contradiction lookup inside observe_daily_status must be scoped to
the symbols in the current batch, not the whole asset+date-range.
M4: repository writes persist data first and record evidence afterwards;
an evidence-store failure degrades to a warning instead of killing the
sync, and evidence is never recorded for data that failed to persist.
"""
import sqlite3
from datetime import date

import polars as pl
import pytest

from app.services import daily_trade_status
from app.services.daily_trade_status import observe_daily_status, read_daily_status

DAY = date(2026, 11, 2)


def zero_row(symbol, day=DAY):
    return {"symbol": symbol, "date": day, "open": 0., "high": 0., "low": 0.,
            "close": 0., "volume": 0., "amount": 0.}


def traded_row(symbol, day=DAY):
    return {"symbol": symbol, "date": day, "open": 10., "high": 10., "low": 10.,
            "close": 10., "volume": 100., "amount": 1000.}


def test_observe_scopes_previous_evidence_lookup_by_batch_symbols(tmp_path, monkeypatch):
    observe_daily_status(tmp_path, "stock", pl.DataFrame([zero_row("600000.SH")]), "test", cutoff=DAY)
    assert DAY in read_daily_status(tmp_path, "stock", "600000.SH", DAY, DAY)

    statements = []

    class RecordingConnection(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            statements.append(sql)
            return super().execute(sql, parameters)

    real_connect = sqlite3.connect

    def recording_connect(path, **kwargs):
        kwargs["factory"] = RecordingConnection
        return real_connect(path, **kwargs)

    from types import SimpleNamespace
    monkeypatch.setattr(daily_trade_status, "sqlite3",
                        SimpleNamespace(connect=recording_connect))
    observe_daily_status(tmp_path, "stock", pl.DataFrame([zero_row("600001.SH")]), "test", cutoff=DAY)

    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert selects, "expected the contradiction lookup to run"
    assert all("symbol IN" in s for s in selects), selects
    # The other symbol's evidence is untouched by this batch.
    assert DAY in read_daily_status(tmp_path, "stock", "600000.SH", DAY, DAY)
    assert DAY in read_daily_status(tmp_path, "stock", "600001.SH", DAY, DAY)


def test_observe_contradiction_still_retracts_after_scoping(tmp_path):
    observe_daily_status(tmp_path, "stock", pl.DataFrame([zero_row("600000.SH")]), "test", cutoff=DAY)
    assert DAY in read_daily_status(tmp_path, "stock", "600000.SH", DAY, DAY)
    observe_daily_status(tmp_path, "stock", pl.DataFrame([traded_row("600000.SH")]), "test", cutoff=DAY)
    assert not read_daily_status(tmp_path, "stock", "600000.SH", DAY, DAY)


def _repo(tmp_path):
    from app.repository import DataStore, KlineRepository
    return KlineRepository(DataStore(tmp_path))


def _frame(rows):
    return pl.DataFrame(rows)


def test_append_daily_survives_evidence_failure_after_persisting(tmp_path, monkeypatch, caplog):
    repo = _repo(tmp_path)

    def broken_observe(*args, **kwargs):
        raise RuntimeError("证据库不可用")

    monkeypatch.setattr(daily_trade_status, "observe_daily_status", broken_observe)
    with caplog.at_level("WARNING"):
        repo.append_daily(_frame([zero_row("600000.SH")]))
    part = tmp_path / "kline_daily" / f"date={DAY.isoformat()}" / "part.parquet"
    assert part.exists()
    assert pl.read_parquet(part)["symbol"].to_list() == ["600000.SH"]
    assert any("非交易凭证" in record.message for record in caplog.records)


def test_append_daily_records_no_evidence_when_write_fails(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    calls = []
    monkeypatch.setattr(daily_trade_status, "observe_daily_status",
                        lambda *a, **k: calls.append(a))

    def broken_write(self, df, dirname):
        raise RuntimeError("分区写入失败")

    monkeypatch.setattr(type(repo), "_write_daily_partition", broken_write)
    with pytest.raises(RuntimeError, match="分区写入失败"):
        repo.append_daily(_frame([zero_row("600000.SH")]))
    assert calls == []


def test_repair_records_no_evidence_when_atomic_write_fails(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    repo.append_daily(_frame([traded_row("600000.SH"), traded_row("600001.SH")]))
    calls = []
    monkeypatch.setattr(daily_trade_status, "observe_daily_status",
                        lambda *a, **k: calls.append(a))

    def broken_atomic(self, frame, out):
        raise RuntimeError("原子写失败")

    monkeypatch.setattr(type(repo), "_atomic_write_parquet", broken_atomic)
    incoming = _frame([zero_row("600000.SH"), traded_row("600001.SH")])
    with pytest.raises(RuntimeError, match="原子写失败"):
        repo.replace_daily_rows("stock", DAY, incoming,
                                symbols=["600000.SH", "600001.SH"],
                                backup_dir=tmp_path / "backup")
    assert calls == []


def test_repair_records_evidence_after_successful_write(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    repo.append_daily(_frame([traded_row("600000.SH"), traded_row("600001.SH")]))
    calls = []
    monkeypatch.setattr(daily_trade_status, "observe_daily_status",
                        lambda *a, **k: calls.append(a))
    incoming = _frame([zero_row("600000.SH"), traded_row("600001.SH")])
    repo.replace_daily_rows("stock", DAY, incoming,
                            symbols=["600000.SH", "600001.SH"],
                            backup_dir=tmp_path / "backup")
    assert calls, "evidence observation must run once the repair is persisted"
    repaired = pl.read_parquet(tmp_path / "kline_daily" / f"date={DAY.isoformat()}" / "part.parquet")
    assert repaired.filter(pl.col("symbol") == "600000.SH")["open"].item() == 0.


@pytest.mark.parametrize("asset", ["stock", "etf"])
def test_tickflow_corrupt_store_does_not_stop_main_ingest(tmp_path, monkeypatch, asset):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from app.services import index_sync, kline_sync

    repo = _repo(tmp_path)
    symbol = "600000.SH" if asset == "stock" else "510300.SH"
    raw = _frame([traded_row(symbol), zero_row("600001.SH")]).drop("date").with_columns(
        pl.lit(int(datetime(2026, 11, 2, tzinfo=timezone.utc).timestamp() * 1000)).alias("timestamp"))
    monkeypatch.setattr(kline_sync.preferences, "get_daily_data_provider", lambda: "tickflow")
    monkeypatch.setattr(kline_sync, "get_client", lambda: SimpleNamespace(klines=SimpleNamespace(batch=lambda *a, **kw: None)))
    monkeypatch.setattr(kline_sync, "_sdk_call_with_deadline", lambda call: call())
    monkeypatch.setattr(kline_sync, "_compact_klines_to_df", lambda _: raw)
    monkeypatch.setattr(index_sync, "_load_etf_factors", lambda _: pl.DataFrame())
    monkeypatch.setattr(index_sync, "compute_enriched", lambda *a, **kw: pl.DataFrame())
    capset = SimpleNamespace(has=lambda _: True, limits=lambda _: None)
    path = daily_trade_status._path(tmp_path)
    path.write_bytes(b"corrupt test version")
    if asset == "stock":
        count = kline_sync.sync_and_persist_daily_batch([symbol], repo, capset)
        folder = "kline_daily"
    else:
        count = index_sync.sync_and_persist_etf_daily(repo, capset, symbols_override=[symbol])
        folder = "kline_etf_daily"
    assert count == 1
    assert pl.read_parquet(tmp_path / folder / f"date={DAY}" / "part.parquet")["symbol"].to_list() == [symbol]
    assert daily_trade_status.status_pending(tmp_path, asset)
    path.unlink()
    if asset == "stock":
        assert kline_sync.sync_and_persist_daily_batch([symbol], repo, capset) == 1
    else:
        assert index_sync.sync_and_persist_etf_daily(repo, capset, symbols_override=[symbol]) == 1
    assert not daily_trade_status.status_pending(tmp_path, asset)
    assert DAY in read_daily_status(tmp_path, asset, "600001.SH", DAY, DAY)


def test_locked_store_keeps_affected_evidence_unknown_until_same_keys_return(tmp_path):
    frame = _frame([zero_row("600000.SH")])
    observe_daily_status(tmp_path, "stock", frame, "test", cutoff=DAY)
    with sqlite3.connect(daily_trade_status._path(tmp_path)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        daily_trade_status.record_daily_status(tmp_path, "stock", _frame([traded_row("600000.SH")]), "test")
    assert daily_trade_status.status_pending(tmp_path, "stock")
    assert not read_daily_status(tmp_path, "stock", "600000.SH", DAY, DAY)
    daily_trade_status.record_daily_status(tmp_path, "stock", _frame([traded_row("600001.SH")]), "test")
    assert daily_trade_status.status_pending(tmp_path, "stock")
    daily_trade_status.record_daily_status(tmp_path, "stock", _frame([traded_row("600000.SH")]), "test")
    assert not daily_trade_status.status_pending(tmp_path, "stock")
    assert not read_daily_status(tmp_path, "stock", "600000.SH", DAY, DAY)
