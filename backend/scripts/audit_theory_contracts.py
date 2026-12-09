"""Reproduce the three Layer-0 defects on the baseline or revised checkout.

Run with the checkout's backend as cwd and PYTHONPATH=. . Output is JSON.
This script uses deterministic synthetic data and the official calendar.
"""
from datetime import date, datetime, timedelta
from hashlib import sha256
from math import sin
import json
import subprocess
import sys
from zoneinfo import ZoneInfo

import polars as pl

from app.indicators.elliott import _connector_evidence, confirmed_pivots, endpoint_pivot_query, pivot_events
from app.indicators.theory_search_budget import SearchBudget
from app.indicators.gann import frozen_atr_fan, gann_geometry, gann_swing_indicator
from app.indicators.gann_original import calibrated_chart_cell
from app.indicators.chan_divergence import divergence_summary
from app.indicators.chan_center_exit import observe_center_exits
from app.services.three_theories import analyze_three_theories
from app.services.today_research import calendar_days
from chan import ConfirmedMove, track_center_lineage

NOW = datetime(2026, 11, 6, 16, tzinfo=ZoneInfo("Asia/Shanghai"))
SESSIONS = [r.trading_date for y in (2025, 2026) for r in calendar_days("XSHG", y)
            if r.is_open and r.trading_date <= NOW.date()][-430:]


class Repo:
    def __init__(self, gap=False):
        self.rows = [{"date": d, "raw_open": p, "raw_close": p, "raw_high": p+.1,
                      "raw_low": p-.1, "raw_volume": 1000.}
                     for i, d in enumerate(SESSIONS)
                     for p in [100+5*sin(i/3)+2*sin(i/15)+i/20]
                     if not gap or i != len(SESSIONS)-118]

    def resolve_asset_type(self, symbol):
        return "stock"

    def get_backtest_raw_daily(self, symbols, start, end, **kwargs):
        return pl.DataFrame([r for r in self.rows if start <= r["date"] <= end])


def analyze(repo, period="day", cutoff=None):
    return analyze_three_theories(repo, "600000.SH", period, NOW, cutoff or NOW.date())


def receipt():
    bars = [{"date": (date(2025,1,1)+timedelta(days=i)).isoformat(),
             "low": p-.01, "high": p+.01, "close": p}
            for i in range(160) for p in [100+5*sin(i*1.4)+2*sin(i/7)+i/20]]
    pivots = confirmed_pivots(bars, 1)
    fine = endpoint_pivot_query(bars, list(pivot_events(bars, 1)))
    for length in range(16, 43, 2):
        for left in range(min(6, len(pivots)-length)):
            a, b = pivots[left], pivots[left+length-1]
            record = {"points": [{"label":"W","date":bars[a.index]["date"],"price":a.price},
                                 {"label":"X","date":bars[b.index]["date"],"price":b.price}]}
            budget = SearchBudget(60000)
            proof = _connector_evidence(record, bars, budget, {}, fine)[0]
            if budget.spent == 512 and proof["status"] == "budget_exhausted":
                return {"proof_status": proof["status"], **budget.snapshot()}
    raise AssertionError("connector fixture did not hit its independent cap")


def gap():
    good = analyze(Repo())
    bad = analyze(Repo(True))
    return {"complete_bars": len(good["bars"]), "gap_bars": len(bad["bars"]),
            "analysis_status": bad.get("analysis_status"), "structure": bool(bad["chan"]),
            "forecast": (bad.get("forecast") or {}).get("status"), "latest_bar": bad["latest_bar"],
            "preview": (bad.get("historical_preview") or {}).get("latest_bar")}


def rule_ids():
    data = analyze(Repo())
    bars = data["bars"]
    start=NOW-timedelta(days=2)
    prices=[108,100,110,104,118,108]
    units=[ConfirmedMove(str(i),"minor","up" if b>a else "down",
                         start+timedelta(minutes=i),start+timedelta(minutes=i+1),
                         a,b,min(a,b),max(a,b),start+timedelta(minutes=i+1))
           for i,(a,b) in enumerate(zip(prices,prices[1:]))]
    exits=observe_center_exits(units,units[-1].confirmed_dt,"trend",
                               track_center_lineage(units,units[-1].confirmed_dt,"trend"))["events"]
    geo=gann_geometry(bars,0,bars[0]["low"],1,1)
    records={"pen":data["chan"].get("stroke_evidence",{}),"exit":exits[-1],
             "divergence":divergence_summary(data["chan"])["primary"],
             "grid":calibrated_chart_cell("m402-spiral-v1","7",origin_price="5",price_per_cell=".25"),
             "angle":geo["fan_calibration"],"fan":frozen_atr_fan(bars,0,14,bars[0]["low"],1),
             "swing":gann_swing_indicator(bars,3),"count":geo["time_windows"][0]}
    return {k:v.get("rule_id") for k,v in records.items()}


def digest(payload):
    # Cache path is not a public signal; omit build identity and hash the
    # actual structural and forecast output, including search receipts.
    keys=("bars","chan","elliott","elliott_grammar","elliott_cross_period","gann","forecast")
    return sha256(json.dumps({k:payload.get(k) for k in keys},sort_keys=True,
                             ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def incremental():
    repo=Repo()
    analyze(repo, cutoff=SESSIONS[-2])
    a=digest(analyze(repo))
    analyze(repo,"week")
    b=digest(analyze(repo))
    c=subprocess.check_output([sys.executable,__file__,"fresh"],text=True).strip()
    return {"previous_day_then_day":a,"week_then_day":b,"fresh_process":c,"equal":a==b==c}


if __name__ == "__main__":
    mode=sys.argv[1] if len(sys.argv)>1 else "all"
    if mode=="fresh":
        print(digest(analyze(Repo())))
    else:
        funcs={"budget":receipt,"gap":gap,"rules":rule_ids,"incremental":incremental}
        print(json.dumps({k:f() for k,f in funcs.items() if mode in ("all",k)},ensure_ascii=False,indent=2))
