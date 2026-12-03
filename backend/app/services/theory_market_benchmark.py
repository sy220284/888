"""Run an immutable, deterministic historical replay using the production service."""
import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from app.services.theory_archive import Archive, ReplayRepo, archive_symbol
from app.services.three_theories import analyze_three_theories
from app.services.theory_benchmark_metrics import counters, evaluate, rates

QUICK=("SH600519","SZ000001","SZ300750","SH688981","BJ920002","SH000300")
PERIODS=("day","week","month")
HORIZONS=(5,20)
BASIS=("raw","qfq")
TZ=ZoneInfo("Asia/Shanghai")


def split(day):
    return "development" if day.year <= 2015 else "validation" if day.year <= 2020 else "retrospective_holdout"


def period_key(d, period):
    if period=="day":
        return d
    if period=="week":
        return d.isocalendar()[:2]
    return d.year,d.month


def observation_dates(sessions, profile):
    if profile=="quick":
        return [max(d for d in sessions if d<=date.fromisoformat(s)) for s in ("2014-12-31","2019-12-31","2024-06-28")]
    # Frozen quarterly or annual grid. No selection on realized price.
    groups=groupby(sessions,key=lambda d:(d.year,(d.month-1)//3 if profile=="quarterly" else 0))
    return [days[-1] for _,g in groups if (days:=list(g)) and 2003<=days[-1].year<=2025]


def observed_and_future(rows, events, cutoff, basis, sessions, period):
    # Outcome prices use future events ONLY in the evaluator. Normalize future
    # and past to the raw close scale at cutoff; the production input is separate.
    factor=1.0
    event_iter=iter(e for e in events if e["trade_date"]>cutoff)
    next_event=next(event_iter,None)
    output=[]
    for r in rows:
        if r["date"]<=cutoff:
            continue
        while next_event and next_event["trade_date"]<=r["date"]:
            factor*=next_event["ex_factor"]
            next_event=next(event_iter,None)
        scale=factor if basis=="qfq" else 1.0
        output.append({**r,**{k:r[k]*scale for k in ("open","high","low","close")}})
    after=[d for d in sessions if d>cutoff]
    by_day={r["date"]:r for r in output}
    # Never bridge unknown missing or suspended days. Do not assume a missing
    # session is a valid trade, or make a partially populated week/month a bar.
    future=[]
    for key,group in groupby(after,key=lambda d:period_key(d,period)):
        dates=list(group)
        if key==period_key(cutoff,period):
            continue
        if dates[-1]==sessions[-1] and period!="day":
            break
        if any(d not in by_day for d in dates):
            break
        batch=[by_day[d] for d in dates]
        future.append({"date":dates[-1],"open":batch[0]["open"],"close":batch[-1]["close"],
                       "high":max(r["high"] for r in batch),"low":min(r["low"] for r in batch)})
        if len(future)>=max(HORIZONS):
            break
    return future


def load_labels(path):
    labels={}
    if path:
        for line in Path(path).read_text().splitlines():
            if not line.strip():
                continue
            r=json.loads(line)
            key=(r["symbol"],r["period"],date.fromisoformat(r["cutoff"]))
            if key in labels or not r.get("acceptable_elliott_patterns") or not r.get("reviewer") or not r.get("evidence"):
                raise ValueError("invalid independent manual label")
            labels[key]=set(r["acceptable_elliott_patterns"])
    return labels


def run(args):
    archive=Archive(args.data)
    labels=load_labels(args.labels)
    symbols=sorted(archive.instruments)
    if args.profile=="quick":
        symbols=[s for s in QUICK if s in archive.instruments]
        if len(symbols)<4:
            raise ValueError("quick sample missing")
    assigned=[s for i,s in enumerate(symbols) if i%args.shards==args.shard]
    dates=observation_dates(archive.sessions,args.profile)
    groups=defaultdict(counters)
    coverage=Counter()
    errors=[]
    for source in assigned:
        symbol=archive_symbol(source)
        try:
            rows, events=archive.load(source)
        except (ValueError,OSError) as exc:
            coverage["load_error"]+=1
            errors.append({"symbol":symbol,"error":str(exc)[:200]})
            continue
        rowdates=[r["date"] for r in rows]
        coverage["symbols_loaded"]+=1
        for cutoff in dates:
            pos=bisect_left(rowdates,cutoff)
            if pos>=len(rows) or rowdates[pos]!=cutoff or pos<120:
                coverage["ineligible_cutoffs"]+=1
                continue
            repo=ReplayRepo(symbol,rows,events,cutoff)
            # The future slice never enters the production service; only the
            # independent evaluator sees it after the payload is frozen.
            for basis in BASIS:
                for period in PERIODS:
                    coverage["attempted"]+=1
                    try:
                        payload=analyze_three_theories(repo,symbol,period,datetime.combine(cutoff,datetime.min.time().replace(hour=16),TZ),cutoff,price_basis=basis)
                        if payload["cutoff"]!=cutoff.isoformat() or any(b["date"][:10]>cutoff.isoformat() for b in payload["bars"]):
                            raise ValueError("future input leakage")
                        if len(payload["bars"])<30:
                            coverage["insufficient_structure"]+=1
                            continue
                        # Daily timing reference: only actual contiguous sessions
                        # around cutoff, with qfq factors anchored at cutoff.
                        future=observed_and_future(rows,events,cutoff,basis,archive.sessions,period)
                        # Avoid measuring the same date from a partial period as
                        # a new forecast; require a closed period at the cutoff.
                        if period_key(date.fromisoformat(payload["bars"][-1]["date"][:10]),period)!=period_key(cutoff,period):
                            coverage["unfinished_period"]+=1
                            continue
                        timing_daily=[]
                        if period=="day":
                            past=[{**b,"date":date.fromisoformat(b["date"][:10])} for b in payload["bars"]]
                            # Timing reference uses actual raw OHLC for raw runs;
                            # qfq outcome prices include future factors only here.
                            # 60-session prediction horizon needs 71 sessions.
                            after=[d for d in archive.sessions if d>cutoff][:72]
                            by_day={r["date"]:r for r in rows}
                            cumulative=1.0
                            changes={e["trade_date"]:e["ex_factor"] for e in events if e["trade_date"]>cutoff}
                            timing_daily=list(past)
                            for d in after:
                                if d not in by_day: break
                                cumulative*=changes.get(d,1.0)
                                r=by_day[d]
                                scale=cumulative if basis=="qfq" else 1.0
                                timing_daily.append({**r,**{k:r[k]*scale for k in ("open","high","low","close")}})
                        for horizon in HORIZONS:
                            key=f"{split(cutoff)}|{period}|{basis}|{horizon}|{source[:2]}"
                            metrics=groups[key]
                            evaluate(payload,future[:horizon] if len(future)>=horizon else [],timing_daily,metrics,
                                     labels.get((symbol,period,cutoff)))
                            coverage["evaluated"]+=1
                            if len(future)<horizon:
                                coverage["outcome_unavailable"]+=1
                        coverage["successful"]+=1
                    except (ValueError,KeyError,TypeError,ArithmeticError) as exc:
                        coverage["analysis_error"]+=1
                        errors.append({"symbol":symbol,"cutoff":cutoff.isoformat(),"period":period,"basis":basis,"error":str(exc)[:200]})
    result={"schema":1,"profile":args.profile,"shard":args.shard,"shards":args.shards,"archive_sha256":args.archive_sha,
            "commit":args.commit,"coverage":dict(coverage),"assigned_symbols":len(assigned),
            "label_records":len(labels),"metrics":{k:{name:dict(m) for name,m in v.items()} for k,v in groups.items()},
            "errors":errors[:100],"scope":"retrospective current archive; no historical publication vintages; no intraday"}
    Path(args.output).write_text(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2)+"\n")
    print(json.dumps({"shard":args.shard,"coverage":dict(coverage),"assigned_symbols":len(assigned)},ensure_ascii=False))
    if coverage["load_error"] or coverage["analysis_error"] or not coverage["successful"]:
        raise SystemExit("replay execution errors or no successful observations; inspect report")


def merge(args):
    paths=sorted(Path(args.reports).rglob("shard-*.json"))
    reports=[json.loads(p.read_text()) for p in paths]
    if not reports:
        raise ValueError("no shard reports")
    first=reports[0]
    identity=("schema","profile","archive_sha256","commit","shards")
    if any(any(r[k]!=first[k] for k in identity) for r in reports) or sorted(r["shard"] for r in reports)!=list(range(first["shards"])):
        raise ValueError("missing, duplicate, or inconsistent shards")
    coverage=Counter()
    groups=defaultdict(counters)
    for r in reports:
        coverage.update(r["coverage"])
        for key,value in r["metrics"].items():
            for name,m in value.items():
                groups[key][name].update(m)
    summary={k:{name:rates(m) for name,m in value.items()} for k,value in sorted(groups.items())}
    overall=counters()
    # Different horizons repeat recognition observations, and separate raw/qfq
    # views are correlated. Preserve all strata; don't average them as IID.
    for key, group in groups.items():
        if key.split("|")[3]=="5" and key.split("|")[2]=="qfq" and key.startswith("retrospective_holdout|day|"):
            for name,m in group.items():
                overall[name].update(m)
    out={**{k:first[k] for k in identity},"coverage":dict(coverage),
         "assigned_symbols":sum(r["assigned_symbols"] for r in reports),
         "primary_holdout_daily_qfq_h5":{k:rates(v) for k,v in overall.items()},"strata":summary,
         "manual_shape_labels":first["label_records"],"errors":[e for r in reports for e in r["errors"]][:100]}
    Path(args.output).write_text(json.dumps(out,ensure_ascii=False,allow_nan=False,indent=2)+"\n")
    print(json.dumps({"coverage":out["coverage"],"assigned_symbols":out["assigned_symbols"],"primary_holdout_daily_qfq_h5":out["primary_holdout_daily_qfq_h5"]},ensure_ascii=False))
    if coverage["load_error"] or coverage["analysis_error"] or not coverage["successful"]:
        raise SystemExit("benchmark incomplete")


def main():
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest="command",required=True)
    p=sub.add_parser("run")
    p.add_argument("--data",required=True)
    p.add_argument("--profile",choices=["quick","annual","quarterly"],required=True)
    p.add_argument("--shards",type=int,default=1)
    p.add_argument("--shard",type=int,default=0)
    p.add_argument("--archive-sha",required=True)
    p.add_argument("--commit",required=True)
    p.add_argument("--labels")
    p.add_argument("--output",required=True)
    m=sub.add_parser("merge")
    m.add_argument("--reports",required=True)
    m.add_argument("--output",required=True)
    args=parser.parse_args()
    if args.command=="run":
        if not 0<=args.shard<args.shards:
            parser.error("invalid shard")
        run(args)
    else:
        merge(args)


if __name__=="__main__":
    main()
