from datetime import date, datetime, timedelta
from math import sin
import json
from zoneinfo import ZoneInfo

import polars as pl
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.stock_analysis import router
from app.services.theory_minute import session_minutes, aggregate_minutes
from app.services.three_theories import analyze_three_theories

DAY=date(2026,11,13)
NOW=datetime(2026,11,13,16,tzinfo=ZoneInfo("Asia/Shanghai"))


def minute_rows(day):
    return [{"datetime":datetime.combine(day,datetime.min.time()).replace(hour=h,minute=m)+timedelta(minutes=i),
             "open":p,"high":p+.1,"low":p-.1,"close":p,"volume":100.}
            for h,m,base in ((9,30,0),(13,0,120)) for i in range(120) for p in (20+sin((base+i)/4),)]


class Repo:
    def __init__(self):
        self.days=[DAY-timedelta(days=1),DAY]
        self.rows=[r for d in self.days for r in minute_rows(d)]

    def resolve_asset_type(self,symbol):
        return "stock"

    def get_backtest_raw_daily(self,symbols,start,end,**kwargs):
        result=[]
        for day in self.days:
            r=minute_rows(day)
            result.append({"date":day,"raw_open":r[0]["open"],"raw_close":r[-1]["close"],
                           "raw_high":max(x["high"] for x in r),"raw_low":min(x["low"] for x in r),"raw_volume":24000.})
        return pl.DataFrame(result)

    def get_minute_for_backtest(self,symbols,dates,**kwargs):
        return pl.DataFrame([r for r in self.rows if r["datetime"].date() in dates])


def test_session_grid_and_no_lunch_bridge():
    rows=minute_rows(DAY)
    closed=session_minutes(rows)
    assert closed[0]["datetime"].minute==31
    assert session_minutes(closed)==closed
    broken=[dict(r) for r in rows]
    broken[120]["datetime"]-=timedelta(minutes=30)
    assert session_minutes(broken) is None
    result=aggregate_minutes(closed,60)
    assert [(r["date"].hour,r["date"].minute) for r in result]==[(10,30),(11,30),(14,0),(15,0)]
    assert sum(r["volume"] for r in result)==24000


def test_minutes_all_three_engines_and_cutoff(monkeypatch):
    repo=Repo()
    result=analyze_three_theories(repo,"600000.SH","minute",NOW,minutes=5)
    assert len(result["bars"])==96
    assert result["latest_bar"]=="2026-11-13T15:00:00"
    assert result["chan"] and result["elliott_grammar"] and result["gann"]
    assert result["gann"]["time_axis"]=="bar"
    assert all(w["calendar_date"] is None for w in result["gann"]["time_windows"])
    assert result["gann_trend_indicators"] is None
    json.dumps(result,allow_nan=False)
    earlier=analyze_three_theories(repo,"600000.SH","minute",NOW,as_of=repo.days[0],minutes=5)
    assert len(earlier["bars"])==48
    repo.rows.pop(0)
    suffix=analyze_three_theories(repo,"600000.SH","minute",NOW,minutes=5)
    assert not suffix["bars"] and suffix["minute_coverage"]["used"]==1
    assert suffix["analysis_status"] == "not_evaluable"
    monkeypatch.setattr("app.api.stock_analysis.cn_now",lambda:NOW)
    app=FastAPI()
    app.state.repo=repo
    app.include_router(router)
    client=TestClient(app)
    response=client.get("/api/stock-analysis/theories",params={"symbol":"600000.SH","period":"minute","minutes":15})
    assert response.status_code==200,response.text
    assert response.json()["analysis_status"] == "not_evaluable"
    assert response.json()["bars"] == []
    assert client.get("/api/stock-analysis/theories",params={"symbol":"600000.SH","period":"minute","minutes":7}).status_code==422


def test_missing_whole_day_breaks_minute_suffix():
    repo = Repo()
    repo.days[0] -= timedelta(days=1)
    repo.rows = [row for day in repo.days for row in minute_rows(day)]
    result = analyze_three_theories(repo, "600000.SH", "minute", NOW, minutes=5, session_count=3)
    assert [row["status"] for row in result["minute_coverage"]["rows"]] == [
        "complete", "missing_daily_bar", "complete",
    ]
    assert result["minute_coverage"]["used"] == 1
    assert result["bars"] == [] and result["forecast"]["status"] == "unavailable"


def test_daily_service_feeds_verified_minute_order_to_gann_swing():
    repo = Repo()
    repo.days.insert(0, DAY - timedelta(days=2))
    for day, high, low in zip(repo.days, [10., 11., 12.], [9., 10., 8.], strict=True):
        center = (high + low) / 2
        session = [{**row, "high": center, "low": center} for row in minute_rows(day)]
        session[10]["high"] = high
        session[200]["low"] = low
        if day == DAY:
            repo.rows = session

    def daily(*args, **kwargs):
        return pl.DataFrame({
            "date": repo.days, "raw_open": [9.5, 10.5, 10.], "raw_close": [9.5, 10.5, 10.],
            "raw_high": [10., 11., 12.], "raw_low": [9., 10., 8.], "raw_volume": [100., 100., 100.],
        })

    repo.get_backtest_raw_daily = daily
    daily_only = analyze_three_theories(repo, "600000.SH", "day", NOW)
    assert daily_only["gann_trend_indicators"]["minor"]["ambiguous_dates"] == [DAY.isoformat()]
    verified = analyze_three_theories(repo, "600000.SH", "day", NOW, verify_intraday=True)
    assert verified["gann_intraday_evidence"]["ordered_count"] == 1
    assert verified["gann_trend_indicators"]["minor"]["direction"] == "down"
    assert verified["gann_trend_indicators"]["minor"]["turns"][0]["price"] == 12


def test_closing_auction_grid_preserves_ohlcv_without_inventing_minute_bars():
    full = session_minutes(minute_rows(DAY))
    last = full[-1]
    auction = {**last, **dict.fromkeys(("open", "high", "low", "close"), last["close"])}
    sparse = [*full[:-3], auction]
    assert session_minutes(sparse) is None
    normalized = session_minutes(sparse, allow_closing_auction=True)
    assert len(normalized) == 238
    assert normalized[-1]["closing_auction"]
    assert session_minutes(sparse[1:], allow_closing_auction=True) is None
    assert session_minutes([*full[:-3], last], allow_closing_auction=True) is None
    minutes = aggregate_minutes(normalized, 1)
    assert minutes[-1]["closing_auction"]
    assert len(minutes) == 238
    for size in (5, 15, 30, 60):
        bars = aggregate_minutes(normalized, size)
        assert len(bars) == 240 // size
        assert bars[-1]["date"].strftime("%H:%M") == "15:00"
        assert bars[-1]["close"] == auction["close"]
        assert sum(bar["volume"] for bar in bars) == sum(bar["volume"] for bar in sparse)


def test_latest_incomplete_minute_session_uses_previous_complete_block():
    repo = Repo()
    repo.rows.pop(-100)
    result = analyze_three_theories(repo, "600000.SH", "minute", NOW, minutes=5, session_count=2)
    earlier = analyze_three_theories(repo, "600000.SH", "minute", NOW, as_of=repo.days[0], minutes=5)
    assert result["bars"] == [] and result["chan"] is None
    assert result["historical_preview"]["bars"] == earlier["bars"]
    assert result["minute_coverage"]["status"] == "previous_complete_block"
    assert result["minute_coverage"]["effective_date"] == repo.days[0].isoformat()
    assert result["minute_coverage"]["rows"][-1]["status"] == "incomplete_session"


def test_confirmed_nontrading_between_minute_sessions_preserves_both():
    repo = Repo()
    repo.days[0] -= timedelta(days=1)
    repo.rows = [r for day in repo.days for r in minute_rows(day)]
    halt = DAY - timedelta(days=1)
    repo.get_daily_nontrading_evidence = lambda *args: {
        halt: {"source": "test", "reason": "explicit_zero_trade_observation"}}
    result = analyze_three_theories(repo, "600000.SH", "minute", NOW, minutes=5, session_count=3)
    assert len(result["bars"]) == 96
    assert result["daily_coverage"]["nontrading_dates"] == [halt.isoformat()]
    assert result["minute_coverage"]["used"] == 2
