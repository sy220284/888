"""Persistent positive evidence of security-level non-trading sessions.

Absence from a provider response is never evidence of suspension. Keep the
original daily observation's reason before the normalizer removes it.
Current archive reconstruction, not historical vendor publication timestamps.
"""
import logging
import sqlite3
from threading import RLock
from contextlib import closing
from datetime import date
from pathlib import Path

import polars as pl

from app.market_time import cn_now
from app.services.today_research import closed_through

DB = "daily_trade_status.sqlite3"
_PENDING_LOCK = RLock()
# Fail closed in-process if the durable marker itself could not be written.
_PENDING_UNDURABLE = set()
logger = logging.getLogger(__name__)


def _path(root):
    return Path(root) / DB


def _pending_path(root, asset):
    return Path(root) / f"daily_trade_status_pending_{asset}.parquet"


def status_pending(root, asset):
    marker = _pending_path(root, asset)
    return marker in _PENDING_UNDURABLE or marker.exists()


def record_daily_status(root, asset, frame, source):
    """Commit optional evidence after the primary write; retry by re-observation.

    A successful batch only clears pending keys it actually re-observed. Do
    not replay old answers from a failed source after a later data revision.
    """
    if asset not in ("stock", "etf") or frame.is_empty() or not {"date", "symbol"} <= set(frame.columns):
        return
    from app.services.fs_utils import atomic_write_parquet

    marker = _pending_path(root, asset)
    with _PENDING_LOCK:
        try:
            cutoff = closed_through(cn_now())
            observe_daily_status(root, asset, frame, source, cutoff=cutoff)
            if marker.exists():
                keys = frame.filter(pl.col("date") <= cutoff).select("symbol", "date").drop_nulls().unique()
                pending = pl.read_parquet(marker).join(keys, on=["symbol", "date"], how="anti")
                if pending.is_empty():
                    marker.unlink()
                else:
                    atomic_write_parquet(pending, marker)
        except Exception:  # The primary data has already committed.
            logger.warning("非交易凭证记录失败 (asset=%s, source=%s)", asset, source, exc_info=True)
            try:
                keys = frame.filter(pl.col("date") <= closed_through(cn_now())).select("symbol", "date").drop_nulls()
                if marker.exists():
                    keys = pl.concat([pl.read_parquet(marker), keys], how="vertical_relaxed")
                atomic_write_parquet(keys.unique(), marker)
            except Exception:
                _PENDING_UNDURABLE.add(marker)
                logger.exception("无法登记停牌凭证待补录范围 (asset=%s)", asset)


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
    if marker in _PENDING_UNDURABLE:
        return None
    try:
        if not marker.exists():
            return set()
        keys = pl.read_parquet(marker, columns=["symbol", "date"], glob=False)
        if (keys.schema != {"symbol": pl.String, "date": pl.Date}
                or keys.drop_nulls().height != keys.height):
            return None
        return set(keys.filter(pl.col("symbol").is_in(symbols)
                               & pl.col("date").is_between(start, end)).iter_rows())
    except (OSError, pl.exceptions.PolarsError):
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
