"""Persistent positive evidence of security-level non-trading sessions.

Absence from a provider response is never evidence of suspension. Keep the
original daily observation's reason before the normalizer removes it.
Current archive reconstruction, not historical vendor publication timestamps.
"""
from contextlib import closing
from pathlib import Path
import sqlite3
from datetime import date

import polars as pl

from app.market_time import cn_now
from app.services.today_research import closed_through

DB = "daily_trade_status.sqlite3"


def _path(root):
    return Path(root) / DB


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
    with closing(sqlite3.connect(path, timeout=30)) as db, db:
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
    path = _path(root)
    if asset_type not in ("stock", "etf") or not path.exists():
        return {}
    with closing(sqlite3.connect(path, timeout=30)) as db:
        # An archive may be in its initial transaction. No published evidence
        # is visible until that transaction has created the table.
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='evidence'").fetchone():
            return {}
        rows = db.execute("""SELECT day, source, reason FROM evidence
            WHERE asset=? AND symbol=? AND day BETWEEN ? AND ? ORDER BY day""",
            (asset_type, symbol, start.isoformat(), end.isoformat())).fetchall()
    return {date.fromisoformat(day): {"source": source, "reason": reason}
            for day, source, reason in rows}



def read_daily_status_many(root, asset_type, symbols, start, end):
    """Bulk positive nontrading evidence; absent evidence remains unknown."""
    result = {symbol: {} for symbol in symbols}
    path = _path(root)
    if not result or asset_type not in ("stock", "etf") or not path.exists():
        return result
    with closing(sqlite3.connect(path, timeout=30)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='evidence'").fetchone():
            return result
        keys = list(result)
        for i in range(0, len(keys), 400):
            chunk = keys[i:i+400]
            slots = ",".join("?" for _ in chunk)
            for symbol, day, source, reason in db.execute(
                f"SELECT symbol,day,source,reason FROM evidence WHERE asset=? AND symbol IN ({slots}) AND day BETWEEN ? AND ?",
                (asset_type, *chunk, start.isoformat(), end.isoformat()),
            ):
                result[symbol][date.fromisoformat(day)] = {"source": source, "reason": reason}
    return result
