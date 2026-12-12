"""Persistent positive evidence of security-level non-trading sessions.

Absence from a provider response is never evidence of suspension. Keep the
original daily observation's reason before the normalizer removes it.
Current archive reconstruction, not historical vendor publication timestamps.
"""
import json
import logging
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from threading import RLock

import polars as pl

from app.market_time import cn_now
from app.services.today_research import closed_through

DB = "daily_trade_status.sqlite3"
_PENDING_LOCK = RLock()
# Fail closed in-process if the durable marker itself could not be written.
_PENDING_UNDURABLE: dict[Path, set[tuple[str, date]]] = {}
logger = logging.getLogger(__name__)


def _path(root):
    return Path(root) / DB


def _pending_path(root, asset):
    return Path(root) / f"daily_trade_status_pending_{asset}.parquet"


def status_pending(root, asset):
    marker = _pending_path(root, asset)
    return marker in _PENDING_UNDURABLE or marker.exists() or marker.with_suffix(".json").exists()


def _read_pending(marker):
    keys = set(_PENDING_UNDURABLE.get(marker, ()))
    journal = marker.with_suffix(".json")
    if journal.exists():
        entries = json.loads(journal.read_text(encoding="utf-8"))
        if not isinstance(entries, list):
            raise ValueError("补录日志格式无效")
        for entry in entries:
            if not isinstance(entry, list) or len(entry) != 2:
                raise ValueError("补录日志字段无效")
            symbol, day = entry
            if not isinstance(symbol, str) or not symbol:
                raise ValueError("补录证券代码无效")
            keys.add((symbol, date.fromisoformat(day)))
    if marker.exists():
        frame = pl.read_parquet(marker, columns=["symbol", "date"], glob=False)
        if frame.schema != {"symbol": pl.String, "date": pl.Date} or frame.drop_nulls().height != frame.height:
            raise ValueError("补录清单格式无效")
        keys.update(frame.iter_rows())
    return keys


def record_daily_status(root, asset, frame, source):
    """Commit optional evidence after the primary write; retry by re-observation.

    A successful batch only clears pending keys it actually re-observed. Do
    not replay old answers from a failed source after a later data revision.
    """
    if asset not in ("stock", "etf") or frame.is_empty() or not {"date", "symbol"} <= set(frame.columns):
        return
    if not {"open", "high"} <= set(frame.columns):
        return
    from app.services.fs_utils import atomic_write_parquet, atomic_write_text

    marker = _pending_path(root, asset)
    journal = marker.with_suffix(".json")
    with _PENDING_LOCK:
        cutoff = closed_through(cn_now())
        try:
            observe_daily_status(root, asset, frame, source, cutoff=cutoff)
        except Exception:  # The primary data has already committed.
            logger.warning("非交易凭证记录失败 (asset=%s, source=%s)", asset, source, exc_info=True)
            succeeded = False
        else:
            if not status_pending(root, asset):
                return
            succeeded = True
        keys = set(frame.filter(pl.col("date") <= cutoff).select("symbol", "date").drop_nulls().iter_rows())
        if not succeeded:
            _PENDING_UNDURABLE.setdefault(marker, set()).update(keys)
        try:
            pending = _read_pending(marker)
        except (OSError, ValueError, TypeError, pl.exceptions.PolarsError):
            logger.exception("无法核对待补录范围，保留原清单 (asset=%s)", asset)
            return
        if succeeded:
            pending.difference_update(keys)
        try:
            if pending:
                rows = pl.DataFrame(sorted(pending), schema=["symbol", "date"], orient="row")
                atomic_write_parquet(rows, marker)
            else:
                marker.unlink(missing_ok=True)
            journal.unlink(missing_ok=True)
        except (OSError, pl.exceptions.PolarsError):
            logger.exception("补录清单写入失败，改用独立日志 (asset=%s)", asset)
            _PENDING_UNDURABLE[marker] = pending
            try:
                atomic_write_text(journal, json.dumps(sorted(pending), default=str), durable=True)
                marker.unlink(missing_ok=True)
            except OSError:
                logger.exception("补录日志写入失败，保留内存记录 (asset=%s)", asset)
                return
        _PENDING_UNDURABLE.pop(marker, None)


def observe_daily_status(root, asset_type, frame, source, *, cutoff=None):
    if asset_type not in ("stock", "etf") or frame.is_empty():
        return
    if not {"symbol", "date", "open", "high"}.issubset(frame.columns):
        return
    cutoff = cutoff or closed_through(cn_now())
    zero = (pl.col("open") == 0) & (pl.col("high") == 0)
    if {"volume", "amount"}.issubset(frame.columns):
        zero = (zero | ((pl.col("volume") == 0) & (pl.col("amount") == 0))) & (
            (pl.col("volume").fill_null(0) == 0) & (pl.col("amount").fill_null(0) == 0)
        )
    elif "volume" in frame.columns:
        zero = zero & (pl.col("volume").fill_null(0) == 0)
    path = _path(root)
    # Normal large batches with no evidence need no group-by or SQLite I/O.
    if not path.exists() and not frame.select(zero.fill_null(False).any()).item():
        return
    observed = (frame.filter(pl.col("date") <= cutoff)
                .select("symbol", "date", zero.fill_null(False).alias("nontrading"))
                .drop_nulls(["symbol", "date"]))
    confirmed = observed.group_by("symbol", "date").agg(pl.col("nontrading").all())
    halted = confirmed.filter(pl.col("nontrading"))
    if halted.is_empty() and not path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=0.5)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS evidence (
            asset TEXT NOT NULL, symbol TEXT NOT NULL, day TEXT NOT NULL,
            source TEXT NOT NULL, reason TEXT NOT NULL,
            PRIMARY KEY(asset, symbol, day))""")
        # Only remove existing evidence if a new explicit observation contradicts it.
        # The lookup is scoped to this batch's symbols: only they can be
        # contradicted, and the (asset, symbol, day) key stays index-usable
        # instead of scanning every symbol in the observed date range.
        previous = []
        if not observed.is_empty():
            symbols = observed["symbol"].unique().to_list()
            first, last = observed["date"].min().isoformat(), observed["date"].max().isoformat()
            for i in range(0, len(symbols), 400):
                chunk = symbols[i:i + 400]
                slots = ",".join("?" for _ in chunk)
                previous += db.execute(
                    f"SELECT symbol, day FROM evidence WHERE asset=? AND symbol IN ({slots}) AND day BETWEEN ? AND ?",
                    (asset_type, *chunk, first, last)).fetchall()
        if previous:
            known = pl.DataFrame(previous, schema=["symbol", "day"], orient="row")
            contradicted = (confirmed.filter(~pl.col("nontrading"))
                            .with_columns(pl.col("date").cast(pl.String).alias("day"))
                            .join(known, on=["symbol", "day"], how="inner"))
            db.executemany("DELETE FROM evidence WHERE asset=? AND symbol=? AND day=?",
                           [(asset_type, r["symbol"], r["day"]) for r in contradicted.to_dicts()])
        db.executemany("INSERT OR REPLACE INTO evidence VALUES (?, ?, ?, ?, ?)",
                       [(asset_type, r["symbol"], r["date"].isoformat(), source,
                         "explicit_zero_trade_observation") for r in halted.to_dicts()])


def read_daily_status(root, asset_type, symbol, start, end):
    return read_daily_status_many(root, asset_type, [symbol], start, end)[symbol]

def _pending_keys(root, asset_type, symbols, start, end):
    """None means the affected scope cannot be proved; fail closed."""
    marker = _pending_path(root, asset_type)
    try:
        allowed = set(symbols)
        with _PENDING_LOCK:
            return {(symbol, day) for symbol, day in _read_pending(marker)
                    if symbol in allowed and start <= day <= end}
    except (OSError, ValueError, TypeError, pl.exceptions.PolarsError):
        return None


def read_daily_status_many(root, asset_type, symbols, start, end):
    """Bulk positive evidence; only verified, unaffected keys may be used."""
    result = {symbol: {} for symbol in symbols}
    path = _path(root)
    if not result or asset_type not in ("stock", "etf") or not path.exists():
        return result
    keys = list(result)
    pending = _pending_keys(root, asset_type, keys, start, end)
    if pending is None:
        return result
    try:
        with closing(sqlite3.connect(path, timeout=30)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='evidence'").fetchone():
                return result
            for i in range(0, len(keys), 400):
                chunk = keys[i:i+400]
                slots = ",".join("?" for _ in chunk)
                for symbol, day, source, reason in db.execute(
                    f"SELECT symbol,day,source,reason FROM evidence WHERE asset=? AND symbol IN ({slots}) AND day BETWEEN ? AND ?",
                    (asset_type, *chunk, start.isoformat(), end.isoformat()),
                ):
                    result[symbol][date.fromisoformat(day)] = {"source": source, "reason": reason}
    except sqlite3.Error:
        # A pending write may be due to a corrupt/locked SQLite database.
        # Preserve the prior fail-closed behavior when it cannot be read.
        if status_pending(root, asset_type):
            return {symbol: {} for symbol in keys}
        raise
    # Also mask any affected keys recorded while the SQLite read was in flight.
    after = _pending_keys(root, asset_type, keys, start, end)
    if after is None:
        return {symbol: {} for symbol in keys}
    for symbol, day in pending | after:
        result[symbol].pop(day, None)
    return result
