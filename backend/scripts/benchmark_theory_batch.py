"""Paired, exact-output benchmark for the production market batch path."""
import argparse
import hashlib
import json
from bisect import bisect_left
from datetime import datetime,time
from pathlib import Path
from statistics import median
from time import perf_counter

import polars as pl

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def run(args):
    from app.services.theory_archive import Archive,ReplayRepo,archive_symbol
    from app.services.theory_market_benchmark import sample_symbols,observation_dates,PERIODS,TZ
    from app.services.three_theories import analyze_three_theories,theory_response_section
    from app.services.engine_jobs.theory_index import direction_value
    archive=Archive(args.data)
    assigned=sample_symbols(archive.instruments,50)[args.shard::args.shards]
    loaded={archive_symbol(s):archive.load(s) for s in assigned}
    dates=observation_dates(archive.sessions,"sample150",2024,2026)
    class Bulk:
        def __init__(self,cutoff): self.cutoff=cutoff
        def resolve_asset_type(self,symbol): return ReplayRepo(symbol,*loaded[symbol],self.cutoff).resolve_asset_type(symbol)
        def get_backtest_raw_daily(self,symbols,start,end,**kwargs):
            assert end<=self.cutoff
            return pl.concat([ReplayRepo(s,*loaded[s],self.cutoff).get_backtest_raw_daily([s],start,end,**kwargs).with_columns(pl.lit(s).alias('symbol')) for s in symbols])
        def get_theory_factor_events_batch(self,symbols,end,asset):
            assert end<=self.cutoff
            return pl.concat([ReplayRepo(s,*loaded[s],self.cutoff).get_theory_factor_events(s,end,asset).with_columns(pl.lit(s).alias("symbol")) for s in symbols])
    def screen(p):
        overview=p["overview"] if "overview" in p else theory_response_section(p,"summary")["overview"]
        return {"symbol":p["symbol"],"period":p["period"],"latest_bar":p["latest_bar"],"daily_coverage":p["daily_coverage"],
                "overview":{k:overview[k] for k in ("f1_count","elliott_count","cross_status","adjacent_status")},
                "directions":[direction_value(p,m,cutoff) for m in ("chan","elliott","gann")]}
    rows=[]
    for cutoff in dates:
        symbols=[]
        for s,(history,events) in loaded.items():
            ds=[r["date"] for r in history]
            pos=bisect_left(ds,cutoff)
            if pos>=120 and pos<len(ds) and ds[pos]==cutoff: symbols.append(s)
        if not symbols: continue
        now=datetime.combine(cutoff,time(16),TZ)
        def single():
            for s in symbols:
                repo=ReplayRepo(s,*loaded[s],cutoff)
                for p in PERIODS:
                    yield s,p,analyze_three_theories(repo,s,p,now,cutoff,price_basis="qfq")
        if args.mode=="batch":
            from app.services.theory_batch import analyze_market
            def batch(screen_only=False):
                return analyze_market(Bulk(cutoff),symbols,PERIODS,now,cutoff,price_basis="qfq",screen_only=screen_only)
        for mode in ("cold","hot","screen","screen_cold") if args.mode=="batch" else ("cold","hot"):
            if mode=="screen_cold":
                from app.services.three_theories import _ANALYSIS_WORK,_CHART_WORK,_F1_WORK
                from app.indicators.elliott_grammar import _geometry_cached,_price_fraction
                _ANALYSIS_WORK.clear(); _CHART_WORK.clear(); _F1_WORK.clear()
                _geometry_cached.cache_clear(); _price_fraction.cache_clear()
            iterator=iter(batch(mode.startswith("screen")) if args.mode=="batch" else single())
            while True:
                t=perf_counter()
                try: s,p,value=next(iterator)
                except StopIteration: break
                elapsed=perf_counter()-t
                rows.append({"key":[s,cutoff.isoformat(),p],"mode":mode,"seconds":elapsed,
                             "full":None if mode.startswith("screen") else digest(value),"screen":digest(screen(value))})
    Path(args.output).write_text(json.dumps({"assigned":assigned,"rows":rows},ensure_ascii=False))
def merge(args):
    def read(folder):
        assigned=[]; rows={}
        for path in sorted(Path(folder).glob("*.json")):
            data=json.loads(path.read_text());assigned+=data["assigned"]
            for r in data["rows"]:
                key=tuple(r["key"]+[r["mode"]])
                if key in rows: raise ValueError("duplicate observation")
                rows[key]=r
        if len(assigned)!=150 or len(set(assigned))!=150: raise ValueError("incomplete 150-symbol grid")
        return sorted(assigned),rows
    a,old=read(args.baseline);b,new=read(args.current)
    if a!=b or set(old)!={k for k in new if not k[-1].startswith("screen")}: raise ValueError("unequal observation grid")
    if {k[:-1] for k in old if k[-1]=="cold"}!={k[:-1] for k in new if k[-1]=="screen"}: raise ValueError("incomplete screen grid")
    differences=[k for k,v in old.items() if v["full"]!=new[k]["full"]]
    screen_differences=[(*k[:-1],mode) for k,v in old.items() if k[-1]=="cold" for mode in ("screen","screen_cold") if v["screen"]!=new[k[:-1]+(mode,)]["screen"]]
    timing={}
    for name,items in (("baseline",old),("batch",new)):
        for period in ("day","week","month"):
            for mode in ("cold","hot","screen","screen_cold"):
                ts=sorted(r["seconds"]*1000 for k,r in items.items() if k[2:]==(period,mode))
                if ts: timing[f"{name}/{period}/{mode}"]={"n":len(ts),"median_ms":round(median(ts),2),"p95_ms":round(ts[(95*len(ts)+99)//100-1],2),"total_s":round(sum(ts)/1000,2)}
    result={"symbols":len(a),"observations":len(old)//2,"full_mismatch":len(differences),"screen_mismatch":len(screen_differences),"examples":(differences+screen_differences)[:20],"timing":timing}
    Path(args.output).write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if differences or screen_differences: raise SystemExit(1)
if __name__=="__main__":
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest="action",required=True)
    p=sub.add_parser("run")
    for arg in ("data","mode","output"): p.add_argument("--"+arg,required=True)
    p.add_argument("--shard",type=int,required=True);p.add_argument("--shards",type=int,default=15)
    p=sub.add_parser("merge")
    for arg in ("baseline","current","output"): p.add_argument("--"+arg,required=True)
    args=parser.parse_args()
    (run if args.action=="run" else merge)(args)
