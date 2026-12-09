"""Closed exchange-session minutes for all three theory engines."""
from collections import defaultdict
from datetime import date, datetime, timedelta
from math import isclose, isfinite
from zoneinfo import ZoneInfo

from app.services.minute_adjust import MinutePriceBasisError

OHLC = ("open", "high", "low", "close")
PERIODS = (1, 5, 15, 30, 60)
COMMON_CLOSING_AUCTION_START = date(2018, 8, 20)


def local_stamp(value):
    return value.astimezone(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None) if value.tzinfo else value


def session_minutes(minutes, *, allow_closing_auction=False):
    """Normalize a complete grid or a verified single-print closing auction."""
    if len(minutes) not in (238, 240):
        return None
    rows = sorted(({**row, "datetime": local_stamp(row["datetime"])} for row in minutes), key=lambda r:r["datetime"])
    day = rows[0]["datetime"].date()
    grid = [datetime.combine(day, datetime.min.time()).replace(hour=h, minute=m)+timedelta(minutes=i)
            for h,m in ((9,30),(13,0)) for i in range(120)]
    times = [row["datetime"] for row in rows]
    if times == grid:
        return [{**row,"datetime":row["datetime"]+timedelta(minutes=1)} for row in rows]
    close_grid = [t + timedelta(minutes=1) for t in grid]
    if times == close_grid:
        return rows
    # SSE and SZSE continuous trading ends at 14:57. An exact single-price
    # 15:00 print can represent the whole auction with no 14:58/14:59 rows.
    if (allow_closing_auction and day >= COMMON_CLOSING_AUCTION_START
            and times == close_grid[:-3] + close_grid[-1:]
            and rows[-1].get("close") is not None
            and all(rows[-1].get(key) == rows[-1]["close"] for key in OHLC)):
        return [*rows[:-1], {**rows[-1], "closing_auction": True}]
    return None


def aggregate_minutes(rows, size, ratio=1.0):
    if size not in PERIODS:
        raise ValueError("分钟周期须为 1、5、15、30 或 60")
    result = []
    groups = defaultdict(list)
    for row in rows:
        stamp = row["datetime"]
        session_start = (9 * 60 + 30) if stamp.hour < 12 else 13 * 60
        minute = stamp.hour * 60 + stamp.minute - session_start
        groups[(session_start, (minute - 1) // size)].append(row)
    for part in groups.values():
        result.append({"date":part[-1]["datetime"],"open":part[0]["open"]*ratio,
                       "high":max(r["high"] for r in part)*ratio,
                       "low":min(r["low"] for r in part)*ratio,"close":part[-1]["close"]*ratio,
                       "volume":sum(r["volume"] for r in part) if all(r.get("volume") is not None for r in part) else None})
        if size == 1 and part[-1].get("closing_auction"):
            result[-1]["closing_auction"] = True
    return result


def read_minutes(repo, symbol, raw_history, history, size, session_count, expected_days):
    asset = repo.resolve_asset_type(symbol)
    if asset not in ("stock","etf"):
        raise ValueError("分钟三理论分析目前支持股票与 ETF")
    if size not in PERIODS or type(session_count) is not int or not 1 <= session_count <= 20:
        raise ValueError("分钟周期无效或交易日数超出 1–20")
    daily = {row["date"]: row for row in raw_history}
    ratios = {r["date"]:r["close"] for r in history}
    coverage = {"requested":len(expected_days),"complete":0,"used":0,"rows":[],"period_minutes":size,
                "session_limit":session_count,"bar_limit":420,"timezone":"Asia/Shanghai"}
    if not expected_days:
        return [],coverage
    groups = defaultdict(list)
    available_days = [day for day in expected_days if day in daily]
    if available_days:
        try:
            frame = repo.get_minute_for_backtest([symbol], available_days, asset_type=asset)
        except MinutePriceBasisError as exc:
            coverage.update(status="unverified_minute_basis", reason=str(exc))
            return [], coverage
        for row in frame.to_dicts():
            groups[local_stamp(row["datetime"]).date()].append(row)
    result = []
    used = 0
    last_complete_block = []
    last_complete_count = 0
    for day in expected_days:
        d = daily.get(day)
        rows = session_minutes(groups[day], allow_closing_auction=symbol.endswith((".SH", ".SZ")))
        status = "complete"
        if d is None:
            status = "missing_daily_bar"
        elif rows is None:
            status = "incomplete_session"
        elif any(any(r.get(k) is None or not isfinite(r[k]) or r[k]<=0 for k in OHLC)
                 or not r["low"]<=min(r["open"],r["close"])<=max(r["open"],r["close"])<=r["high"]
                 or (r.get("volume") is not None and (not isfinite(r["volume"]) or r["volume"]<0)) for r in rows):
            status = "invalid_ohlcv"
        elif any(not isclose(a,b,rel_tol=1e-8,abs_tol=1e-8) for a,b in (
            (rows[0]["open"],d["open"]),(rows[-1]["close"],d["close"]),
            (max(r["high"] for r in rows),d["high"]),(min(r["low"] for r in rows),d["low"]))):
            status = "daily_price_mismatch"
        coverage["rows"].append({
            "date": day.isoformat(), "status": status, "source_minutes": len(groups[day]),
            "closing_auction_folded": status == "complete" and bool(rows[-1].get("closing_auction")),
        })
        if status != "complete":
            # Never bridge a missing session in a structural analysis.
            if result:
                last_complete_block, last_complete_count = result, used
            result, used = [], 0
            continue
        coverage["complete"]+=1
        used+=1
        result.extend(aggregate_minutes(rows,size,ratios[day]/d["close"]))
    status = "complete_suffix" if result else "insufficient_data"
    if not result and last_complete_block:
        result, used = last_complete_block, last_complete_count
        status = "previous_complete_block"
    coverage.update(used=used, status=status, effective_date=result[-1]["date"].date().isoformat() if result else None,
                    bars_before_limit=len(result), bars_returned=min(len(result), 420))
    if last_complete_block:
        coverage["_historical_preview"] = last_complete_block[-420:]
    return result[-420:],coverage
