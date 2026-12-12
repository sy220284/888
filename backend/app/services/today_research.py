"""Personal research observations based on exact-date local raw A-share closes."""
from __future__ import annotations

import json
import math
import sqlite3
import uuid
from collections.abc import Callable
from contextlib import closing
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from tivelo_market_cn.presets import compile_calendar, installed_calendar_presets

MAX_ITEMS = 200
MAX_CANDIDATES = 50
CLOSE_READY = time(15, 35)
VENUES = {"SH": "XSHG", "SZ": "XSHE", "BJ": "XBSE"}


def closed_through(now: datetime) -> date:
    return now.date() - timedelta(days=int(now.time() < CLOSE_READY))


# Three venues with up to 26 years per analysis must not evict all published
# calendars on each scan of long histories with partially published coverage.
@lru_cache(maxsize=96)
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


def observation_draft_digest(payload: dict, theory: str) -> str | None:
    forecast = payload.get("forecast") or {}
    candidate = (forecast.get("selected") or {}).get(theory)
    if forecast.get("status") != "available" or not candidate:
        return None
    proof = payload.get("provenance") or {}
    identity = {
        "symbol": payload.get("symbol"), "period": payload.get("period"), "cutoff": payload.get("cutoff"),
        "proof": proof, "theory": theory, "candidate": candidate,
        "origin_date": forecast.get("origin_date"), "origin_close": forecast.get("origin_close"),
    }
    return sha256(json.dumps(identity, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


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
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS observations "
            "(id TEXT PRIMARY KEY, payload TEXT UNIQUE NOT NULL)"
        )
    except BaseException:
        conn.close()
        raise
    return conn


def _observation_metadata(conn):
    # Old clients insert exactly two values. Move timestamps from the draft
    # schema under the same write transaction, preserving IDs and verification.
    conn.execute("""CREATE TABLE IF NOT EXISTS observation_times (
        observation_id TEXT PRIMARY KEY REFERENCES observations(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL)""")
    if any(row[1] == "created_at" for row in conn.execute("PRAGMA table_info(observations)")):
        conn.execute("""INSERT INTO observation_times SELECT id,created_at FROM observations
                        WHERE created_at IS NOT NULL
                        ON CONFLICT(observation_id) DO UPDATE SET created_at=excluded.created_at""")
        conn.execute("ALTER TABLE observations DROP COLUMN created_at")


def list_items(root: Path) -> list[dict]:
    if not (root / "user_data" / "today_research.sqlite3").exists():
        return []
    with closing(_connect(root)) as conn:
        conn.execute("BEGIN")
        has_times = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='observation_times'"
        ).fetchone()
        has_created = any(row[1] == "created_at" for row in conn.execute("PRAGMA table_info(observations)"))
        stamp_expr = "o.created_at" if has_created else "NULL"
        join = ""
        if has_times:
            stamp_expr = f"COALESCE({stamp_expr}, t.created_at)"
            join = "LEFT JOIN observation_times t ON t.observation_id=o.id"
        rows = conn.execute(f"SELECT o.id,o.payload,{stamp_expr} FROM observations o {join} ORDER BY o.rowid DESC")
        return [{**json.loads(payload), "id": key, **({"created_at": stamp} if stamp else {})}
                for key, payload, stamp in rows]


def save(
    root: Path, item: dict, *, created_at: datetime | None = None,
    admission_clock: Callable[[], datetime] | None = None,
    admission_deadline: datetime | None = None,
) -> dict:
    if (admission_clock is None) != (admission_deadline is None):
        raise ValueError("观察截止时间和校验时钟必须同时提供")
    payload = json.dumps(item, sort_keys=True, ensure_ascii=False, allow_nan=False)
    with closing(_connect(root)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        _observation_metadata(conn)
        existing = conn.execute("""SELECT o.id,t.created_at FROM observations o
            LEFT JOIN observation_times t ON t.observation_id=o.id WHERE o.payload=?""", (payload,)).fetchone()
        if existing:
            return {"id": existing[0], **item, **({"created_at": existing[1]} if existing[1] else {})}
        if conn.execute("SELECT count(*) FROM observations").fetchone()[0] >= MAX_ITEMS:
            raise ValueError("跟踪已达上限，请先清理一条旧记录")
        key = uuid.uuid4().hex
        if admission_clock is not None:
            created_at = admission_clock()
            if created_at >= admission_deadline:
                raise ValueError("验证交易日已进入竞价，当前候选不能登记为盘前观察")
        stamp = created_at.isoformat() if created_at is not None else None
        conn.execute("INSERT INTO observations (id,payload) VALUES (?,?)", (key, payload))
        if stamp:
            conn.execute("INSERT INTO observation_times (observation_id,created_at) VALUES (?,?)", (key, stamp))
        return {"id": key, **item, **({"created_at": stamp} if stamp else {})}


def evaluate_observations(root, items, prices, now):
    """Freeze first observed outcomes and append subsequent close revisions atomically."""
    closed = closed_through(now)
    output = []
    pending = []
    for item in items:
        due = date.fromisoformat(item["due"])
        close = prices.get((item["symbol"], due))
        latest = evaluate(item, close, closed)
        row = {**item, **latest}
        output.append(row)
        if item.get("kind") != "theory_close_before_open_v1":
            continue
        if item.get("verification_policy") != "freeze_first_raw_close_v1":
            row.update(verification_state="legacy_unrecorded")
            if latest["status"] in ("hit", "miss"):
                row.update(status="unrecorded", observed_close=None,
                           current_recalculation=latest)
            continue
        pending.append((row, latest, due))
    if not pending:
        return output
    with closing(_connect(root)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""CREATE TABLE IF NOT EXISTS observation_verification (
            observation_id TEXT NOT NULL REFERENCES observations(id) ON DELETE CASCADE,
            sequence INTEGER NOT NULL, checked_at TEXT NOT NULL, price_sha256 TEXT NOT NULL,
            observed_close REAL NOT NULL, status TEXT NOT NULL,
            PRIMARY KEY(observation_id, sequence))""")
        for row, latest, due in pending:
            key = row["id"]
            first = conn.execute(
                "SELECT sequence,checked_at,price_sha256,observed_close,status FROM observation_verification "
                "WHERE observation_id=? ORDER BY sequence LIMIT 1", (key,),
            ).fetchone()
            last = conn.execute(
                "SELECT sequence,checked_at,price_sha256,observed_close,status FROM observation_verification "
                "WHERE observation_id=? ORDER BY sequence DESC LIMIT 1", (key,),
            ).fetchone()
            if latest["status"] in ("hit", "miss") and conn.execute(
                "SELECT 1 FROM observations WHERE id=?", (key,),
            ).fetchone():
                close = latest["observed_close"]
                evidence = json.dumps(["raw_daily_close_v1", row["symbol"], due.isoformat(), close],
                                      separators=(",", ":"), allow_nan=False).encode()
                digest = sha256(evidence).hexdigest()
                if last is None or (last[2] != digest and datetime.fromisoformat(last[1]) <= now):
                    entry = (last[0] + 1 if last else 1, now.isoformat(), digest, close, latest["status"])
                    conn.execute("INSERT INTO observation_verification VALUES (?,?,?,?,?,?)", (key, *entry))
                    first = first or entry
                    last = entry
            if first is None:
                row["verification_state"] = "awaiting_verification"
                continue
            def disclose(entry):
                seq, stamp, digest, value, status = entry
                return {"sequence": seq, "checked_at": stamp, "price_sha256": digest,
                        "observed_close": value, "status": status}
            row.update(status=first[4], observed_close=first[3], verification_state="frozen",
                       verification=disclose(first), latest_revision=disclose(last) if last[0] > 1 else None)
    return output


def delete(root: Path, key: str) -> bool:
    with closing(_connect(root)) as conn, conn:
        return conn.execute("DELETE FROM observations WHERE id = ?", (key,)).rowcount == 1
