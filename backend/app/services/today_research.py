"""Personal research observations based on exact-date local raw A-share closes."""
from __future__ import annotations

import json
import math
import sqlite3
import uuid
from contextlib import closing
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path

from tivelo_market_cn.presets import compile_calendar, installed_calendar_presets

MAX_ITEMS = 200
MAX_CANDIDATES = 50
CLOSE_READY = time(15, 35)
VENUES = {"SH": "XSHG", "SZ": "XSHE", "BJ": "XBSE"}


def closed_through(now: datetime) -> date:
    return now.date() - timedelta(days=int(now.time() < CLOSE_READY))


@lru_cache(maxsize=12)
def calendar_days(venue: str, year: int):
    for preset in installed_calendar_presets():
        if any(item.venue_id == venue and item.year == year for item in preset.contents.years):
            return compile_calendar(
                preset, venue_id=venue, start=date(year, 1, 1), end=date(year, 12, 31),
            ).contents.days
    return ()


def session_near(day: date, symbol: str, now: datetime, step: int) -> date | None:
    venue = VENUES[symbol.rsplit(".", 1)[-1]]
    # Stop at an unknown date rather than assuming it is a holiday.
    for offset in range(1, 32):
        target = day + timedelta(days=step * offset)
        days = calendar_days(venue, target.year)
        if not days:
            return None
        entry = days[(target - date(target.year, 1, 1)).days]
        if entry.available_at > now:
            return None
        if entry.is_open:
            return target
    return None


def next_session(day: date, symbol: str, now: datetime) -> date | None:
    return session_near(day, symbol, now, 1)


def expected_day(now: datetime) -> date | None:
    cutoff = closed_through(now)
    return session_near(cutoff + timedelta(days=1), "600000.SH", now, -1)


def snapshot_day(repo, now: datetime) -> date | None:
    latest = repo.latest_daily_date()
    cutoff = closed_through(now)
    if latest and latest > cutoff:
        return expected_day(now)
    return latest


def read_prices(repo, symbols, start: date, end: date) -> dict:
    if not symbols or start > end:
        return {}
    try:
        frame = repo.get_backtest_raw_daily(sorted(set(symbols)), start, end)
    except ValueError as exc:
        # A legitimate empty partition is different from a failed or concurrent read.
        if str(exc) in {"回测区间没有本地原始日 K，请先同步行情", "所选标的没有本地原始日 K，请先同步行情"}:
            return {}
        raise
    return {
        (symbol, day): close
        for symbol, day, close in frame.select("symbol", "date", "raw_close").iter_rows()
        if start <= day <= end and close is not None and math.isfinite(close) and close > 0
    }


def candidates(rows, prices, as_of: date, previous: date | None) -> list[dict]:
    result = []
    for row in rows:
        symbol = row["symbol"]
        close, base = prices.get((symbol, as_of)), prices.get((symbol, previous))
        result.append({
            "symbol": symbol, "note": row.get("note"), "close": close, "previous_close": base,
            "change_pct": round(100 * (close / base - 1), 4) if close and base else None,
        })
    return result


def evaluate(item: dict, close: float | None, closed: date | None) -> dict:
    due = date.fromisoformat(item["due"])
    if closed is None or closed < due:
        return {"status": "pending", "observed_close": None}
    if close is None:
        return {"status": "missing", "observed_close": None}
    hit = close >= item["threshold"] if item["direction"] == "above" else close <= item["threshold"]
    return {"status": "hit" if hit else "miss", "observed_close": close}


def _connect(root: Path):
    path = root / "user_data" / "today_research.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS observations "
            "(id TEXT PRIMARY KEY, payload TEXT UNIQUE NOT NULL)"
        )
    except BaseException:
        conn.close()
        raise
    return conn


def list_items(root: Path) -> list[dict]:
    if not (root / "user_data" / "today_research.sqlite3").exists():
        return []
    with closing(_connect(root)) as conn:
        return [{"id": key, **json.loads(payload)} for key, payload in conn.execute(
            "SELECT id, payload FROM observations ORDER BY rowid DESC"
        )]


def save(root: Path, item: dict) -> dict:
    payload = json.dumps(item, sort_keys=True, ensure_ascii=False, allow_nan=False)
    with closing(_connect(root)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT id FROM observations WHERE payload = ?", (payload,)).fetchone()
        if existing:
            return {"id": existing[0], **item}
        if conn.execute("SELECT count(*) FROM observations").fetchone()[0] >= MAX_ITEMS:
            raise ValueError("跟踪已达上限，请先清理一条旧记录")
        key = uuid.uuid4().hex
        conn.execute("INSERT INTO observations VALUES (?, ?)", (key, payload))
        return {"id": key, **item}


def delete(root: Path, key: str) -> bool:
    with closing(_connect(root)) as conn, conn:
        return conn.execute("DELETE FROM observations WHERE id = ?", (key,)).rowcount == 1
