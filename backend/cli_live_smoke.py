"""One-time CLI smoke test using a real local HTTP server and isolated fixtures."""
import os
import sys
import json
import time
import subprocess
import tempfile
from pathlib import Path
from datetime import date, timedelta

import httpx
import polars as pl
from app.tickflow.repository import DataStore, KlineRepository
from app.services import api_tokens

root=Path(os.environ["DATA_DIR"])
root.mkdir(parents=True, exist_ok=True)
base="http://127.0.0.1:18318"
env=dict(os.environ,TSP_BASE=base,TSP_PASSWORD="local-smoke-password",PYTHONUTF8="1")
env.pop("TSP_TOKEN",None)
exe=Path(sys.executable).parent/"tsp"
if not exe.exists():
    raise RuntimeError("installed tsp console script missing")
symbol="600000.SH"
# Fixed, artificial bars; not actual market prices.
days=[date(2026,6,1)+timedelta(days=i) for i in range(120)]
days=[d for d in days if d.weekday()<5]
rows=[]
for i,d in enumerate(days):
    close=10.0+i*.03
    rows.append(dict(date=d,symbol=symbol,open=close-.02,high=close+.1,low=close-.1,close=close,volume=1000.+i,amount=1000000.,raw_open=close-.02,raw_high=close+.1,raw_low=close-.1,raw_close=close,name="测试标的",change_pct=.003,turnover_rate=2.,consecutive_limit_ups=0,signal_limit_up=False,signal_limit_down=False,signal_broken_limit_up=False,signal_limit_down_recovery=False))
repo=KlineRepository(DataStore(root))
try:
    frame=pl.DataFrame(rows)
    repo.append_daily(frame.select("date","symbol","open","high","low","close","volume","amount"))
    repo.append_enriched(frame)
finally:
    repo.db.close()
inst=root/"instruments"/"instruments.parquet"
inst.parent.mkdir(parents=True,exist_ok=True)
pl.DataFrame({"symbol":[symbol],"code":["600000"],"name":["测试标的"],"listing_date":[date(2000,1,1)],"exchange":["SH"]}).write_parquet(inst)
_,token=api_tokens.create_token(root,"smoke",["read:market","read:analysis","read:ext","run:backtest","paper:trade"])
_,restricted=api_tokens.create_token(root,"restricted",["read:market"])
log=root/"server.log"
report=[]
def run(args, code=0, credential="session", check=None, parse=True, timeout=75):
    args=list(args)
    callenv=dict(env)
    if credential=="token": callenv["TSP_TOKEN"]=token
    elif credential=="restricted": callenv["TSP_TOKEN"]=restricted
    elif credential=="invalid": callenv["TSP_TOKEN"]="tsp_invalid"
    argv=[str(exe),"--format","json","--timeout","45"]
    if credential=="session": argv.append("--session")
    result=subprocess.run(argv+args,env=callenv,capture_output=True,text=True,encoding="utf-8",timeout=timeout)
    if result.returncode!=code:
        raise AssertionError(f"exit {result.returncode} expected {code}; stderr={result.stderr[-1800:]}; stdout={result.stdout[-1200:]}")
    value=None
    if code==0 and parse:
        value=json.loads(result.stdout)
    if check is not None:
        check(value,result)
    return value
def test(label, fn):
    try:
        detail=fn()
        print("LIVE_PASS",label,detail if isinstance(detail,str) else "",flush=True)
        report.append((label,"PASS"))
    except Exception as exc:
        print("LIVE_FAIL",label,type(exc).__name__,str(exc)[:2400],flush=True)
        report.append((label,"FAIL"))
def require(condition,message):
    if not condition: raise AssertionError(message)
def flow_watchlist():
    a=run(["watchlist","add",symbol,"--yes"])
    require(any(x["symbol"]==symbol for x in a["symbols"]),"add missing")
    a=run(["watchlist","list"])
    require(any(x["symbol"]==symbol for x in a["symbols"]),"readback missing")
    a=run(["watchlist","remove",symbol,"--yes"])
    require(not any(x["symbol"]==symbol for x in a["symbols"]),"remove did not persist")
def flow_paper():
    a=run(["paper","create","--field","initial_cash=100000","--field","account_id=cli_smoke","--yes"],credential="token")
    require(a["account"]["cash"]==100000,"cash mismatch")
    a=run(["paper","order","--query","account=cli_smoke","--field","symbol="+symbol,"--field","side=buy","--field","qty=100","--field","ref_price=10","--field","order_type=next_open","--yes"],credential="token")
    oid=a["order"]["id"]
    require(a["order"]["status"]=="pending","not pending")
    a=run(["paper","orders","--query","account=cli_smoke"],credential="token")
    require(any(x["id"]==oid for x in a["orders"]),"order missing")
    a=run(["paper","cancel",oid,"--query","account=cli_smoke","--yes"],credential="token")
    require(a["order"]["status"]=="cancelled","cancel not persisted")
    run(["paper","positions","--query","account=cli_smoke"],credential="token")
def strategy_flow():
    code='''"""Smoke strategy"""
import polars as pl
META = {"id": "custom_cli_smoke", "name": "CLI smoke", "description": "fixture", "tags": ["test"], "params": [], "scoring": {}, "basic_filter": {"enabled": False}}
ENTRY_SIGNALS = []
EXIT_SIGNALS = []
STOP_LOSS = -0.05
MAX_HOLD_DAYS = 20
RULES = "Test"
def filter(df: pl.DataFrame, params: dict) -> pl.Expr:
    return pl.col("close") > 0
'''
    body=root/"strategy.json"
    body.write_text(json.dumps(dict(code=code,strategy_id="custom_cli_smoke",name="CLI smoke")),encoding="utf-8")
    a=run(["strategy","validate","--body","@"+str(body),"--yes"])
    require(a.get("ok") is not False,"invalid strategy")
    a=run(["strategy","save","--body","@"+str(body),"--yes"])
    require(a["ok"],"save false")
    a=run(["strategy","list"],credential="token")
    require(any(x["id"]=="custom_cli_smoke" for x in a["strategies"]),"saved strategy missing")
def check_daily(a,r):
    require(isinstance(a,dict),"not JSON object")
    # Locate rows without assuming a presentation-layer wrapper.
    candidates=[v for v in a.values() if isinstance(v,list) and v and isinstance(v[0],dict) and "close" in v[0]]
    require(bool(candidates),"no OHLC rows; keys="+str(list(a)))
    require(any(abs(float(row["close"])-rows[-1]["close"])<1e-6 for v in candidates for row in v),"fixture closing price missing")
def check_symbol(a,r):
    require(any(x["symbol"]==symbol for x in a["results"]),"fixture instrument missing")
def scan():
    a=run(["strategy","scan","custom_cli_smoke","--field","as_of="+days[-1].isoformat(),"--yes"],credential="token")
    require("rows" in a,"no rows in screener response")
    require(any(x["symbol"]==symbol for x in a["rows"]),"test strategy did not select fixture")
    return "selected fixture symbol"
def backtest():
    a=run(["backtest","run","--body",json.dumps({"strategy_id":"custom_cli_smoke","symbols":[symbol],"start":days[30].isoformat(),"end":days[-1].isoformat(),"overrides":{"basic_filter":{"enabled":False}}}),"--yes"],credential="token",timeout=110)
    require(isinstance(a,dict) and a.get("ok") is not False and not a.get("error"),"backtest failed "+str(a)[:800])
    print("BACKTEST_KEYS",sorted(a),flush=True)
    require(bool(a),"empty response")
def output_file():
    path=root/"overview.json"
    run(["market","overview","--output",str(path)],credential="token",parse=False)
    require(isinstance(json.loads(path.read_text()),dict),"invalid exported JSON")
    run(["market","overview","--output",str(path)],credential="token",code=2,parse=False)
def denied():
    run(["paper","accounts"],credential="restricted",code=3)
    run(["market","overview"],credential="invalid",code=3)
    run(["watchlist","list"],credential="none",code=2)
def auth_init():
    run(["init","--yes"],credential="none")
    run(["system","settings"])
    run(["init","--yes"],credential="none",code=2)
with log.open("w",encoding="utf-8") as out:
    proc=subprocess.Popen([str(exe),"start","--host","127.0.0.1","--port","18318"],env=env,stdout=out,stderr=subprocess.STDOUT)
try:
    deadline=time.monotonic()+150
    while True:
        try:
            response=httpx.get(base+"/health",timeout=2,trust_env=False)
            if response.status_code==200: break
        except httpx.HTTPError: pass
        if proc.poll() is not None or time.monotonic()>deadline:
            raise RuntimeError("server failed to start: "+log.read_text()[-12000:])
        time.sleep(1)
    test("installed version",lambda: run(["--version"],credential="none",parse=False))
    test("health",lambda: run(["status"],credential="none"))
    test("init and session login",auth_init)
    test("API discovery",lambda: run(["api","list"],credential="session",check=lambda a,r:require(len(a)>136,"catalog incomplete")))
    test("token scopes and unauthenticated denial",denied)
    test("instrument search",lambda: run(["stock","search","600000"],credential="token",check=check_symbol))
    test("daily historical fixture",lambda: run(["stock","daily",symbol,"--query","start_date="+days[0].isoformat(),"--query","end_date="+days[-1].isoformat()],credential="token",check=check_daily))
    test("market overview",lambda: run(["market","overview"],credential="token"))
    test("market regime",lambda: run(["market","regime"],credential="token"))
    test("watchlist add/read/remove",flow_watchlist)
    test("strategy validate/save/read",strategy_flow)
    test("strategy scan",scan)
    test("backtest calculation",backtest)
    test("factor catalog",lambda: run(["factor","list"]))
    test("signal catalog",lambda: run(["signal","list"]))
    test("monitor catalog",lambda: run(["monitor","list"]))
    test("data status",lambda: run(["data","status"]))
    test("pipeline jobs",lambda: run(["data","jobs"]))
    test("research jobs",lambda: run(["research","jobs"]))
    test("paper create/order/read/cancel",flow_paper)
    test("file output and overwrite protection",output_file)
    test("AI status",lambda: run(["ai","status"],check=lambda a,r:require(a["configured"] is False,"unexpected AI configuration")))
    test("AI agent no-key error",lambda: run(["agent","测试","--yes"],code=1,parse=False,check=lambda a,r:require('"type": "error"' in r.stdout or '"type":"error"' in r.stdout,"missing structured error")))
    for engine in ["data","backtest","market","extensions"]:
        test("engine "+engine,lambda e=engine:run(["engine",e,"--","--help"],credential="none",parse=False))
finally:
    proc.terminate()
    try: proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    print("SERVER_LOG_TAIL",log.read_text(encoding="utf-8",errors="replace")[-12000:],flush=True)
    print("LIVE_SUMMARY",json.dumps(report,ensure_ascii=False),flush=True)
if any(v=="FAIL" for _,v in report): sys.exit(1)
