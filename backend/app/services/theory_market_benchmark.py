"""Run an immutable, deterministic historical replay using the production service."""
import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from hashlib import sha256
from itertools import groupby
import json
from time import perf_counter
from statistics import median
from app.services.three_theories import theory_response_section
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


def sample_symbols(instruments, per_exchange=12):
    """Deterministic exchange-balanced sample, with historical-ended intervals.
    Selection uses only archived symbol IDs/lifecycle metadata, never returns.
    This is a diagnostic sample, not a market-weighted estimate.
    """
    result=[]
    for exchange in ("SH","SZ","BJ"):
        eligible=[s for s,intervals in instruments.items() if s.startswith(exchange)
                  and min(a for a,b in intervals)<=date(2024,1,1)
                  and max(b for a,b in intervals)>=date(2007,1,1)]
        ordered=sorted(eligible,key=lambda s:sha256(("benchmark-sample-v1:"+s).encode()).hexdigest())
        fixed=[s for s in QUICK if s in eligible]
        ended=[s for s in ordered if s not in fixed and max(b for a,b in instruments[s])<date(2026,12,2)]
        # Preserve the original 36-symbol sample as a nested core.
        chosen=fixed+ended[:min(3,12-len(fixed))]
        chosen.extend([s for s in ordered if s not in chosen][:12-len(chosen)])
        if per_exchange>12:
            historical=[s for s in ended if s not in chosen]
            chosen.extend(historical[:min(max(0,per_exchange//4-sum(max(b for a,b in instruments[s])<date(2026,12,2) for s in chosen)),per_exchange-len(chosen))])
            chosen.extend([s for s in ordered if s not in chosen][:per_exchange-len(chosen)])
        if len(chosen)!=per_exchange:
            raise ValueError(f"insufficient sample universe {exchange}")
        result.extend(chosen)
    return sorted(result)


def observation_dates(sessions, profile, start_year=2000, end_year=2026):
    if profile in ("sample","sample150"):
        # Fixed quarter-end grid covering major historical regimes, independent
        # of individual securities' subsequent outcomes.
        targets=("2007-09-30","2008-09-30","2015-06-30","2018-12-31",
                 "2021-06-30","2022-09-30","2024-06-30","2025-09-30","2026-09-30")
        return [max(d for d in sessions if d<=date.fromisoformat(s)) for s in targets if start_year<=int(s[:4])<=end_year]
    if profile=="quick":
        return [max(d for d in sessions if d<=date.fromisoformat(s)) for s in ("2014-12-31","2019-12-31","2024-06-28") if start_year<=int(s[:4])<=end_year]
    # Frozen quarterly or annual grid. No selection on realized price.
    groups=groupby(sessions,key=lambda d:(d.year,(d.month-1)//3 if profile=="quarterly" else 0))
    return [days[-1] for _,g in groups if (days:=list(g))
            and start_year<=days[-1].year<=end_year and period_key(days[-1],"month") != period_key(sessions[-1],"month")
            and (days[-1].year<2026 or profile=="quarterly" and days[-1].month<=9)]


def future_daily(rows, events, cutoff, basis, sessions, *, by_day=None):
    # Only the evaluator receives future factor events. The origin remains the
    # raw close at cutoff in either basis. Unknown gaps stop outcome evaluation.
    factor=1.0
    changes={e["trade_date"]:e["ex_factor"] for e in events if e["trade_date"]>cutoff}
    by_day={r["date"]:r for r in rows} if by_day is None else by_day
    result=[]
    start=bisect_left(sessions,cutoff)+1
    # Twenty completed monthly periods are the longest score horizon.
    # Keep the exact date grid through the end of that period, plus 72 days
    # for timing windows, rather than scanning all future decades.
    ends=[]
    for key,g in groupby(sessions[start:],key=lambda d:period_key(d,"month")):
        month=list(g)
        if key!=period_key(cutoff,"month"):
            ends.append(month[-1])
        if len(ends)==max(HORIZONS):
            break
    limit=max(start+72,bisect_left(sessions,ends[-1])+1 if ends else start)
    for d in sessions[start:limit]:
        if d not in by_day:
            break
        factor*=changes.get(d,1.0)
        r=by_day[d]
        scale=factor if basis=="qfq" else 1.0
        result.append({**r,**{k:r[k]*scale for k in ("open","high","low","close")}})
    return result


def observed_and_future(rows, events, cutoff, basis, sessions, period, *, daily=None):
    # Evaluate the requested number of next *complete* chart periods, while
    # retaining the daily path from the observation date for target/stop order.
    daily=future_daily(rows,events,cutoff,basis,sessions) if daily is None else daily
    by_day={r["date"]:r for r in daily}
    after=[d for d in sessions if d>cutoff]
    future=[]
    for key,group in groupby(after,key=lambda d:period_key(d,period)):
        dates=list(group)
        if key==period_key(cutoff,period):
            if any(d not in by_day for d in dates):
                break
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
            categories={}
            for name,field in (("chan","acceptable_chan_movements"),("elliott","acceptable_elliott_patterns"),("gann","acceptable_gann_trends")):
                if field in r:
                    values=r[field]
                    if not isinstance(values,list) or not values or any(not isinstance(v,str) or not v for v in values):
                        raise ValueError("invalid shape label list")
                    categories[name]=set(values)
            if key in labels or not categories or not r.get("reviewer") or not r.get("evidence"):
                raise ValueError("invalid independent manual label")
            labels[key]=categories
    return labels


def run(args):
    archive=Archive(args.data)
    labels=load_labels(args.labels)
    label_sha=sha256(Path(args.labels).read_bytes()).hexdigest() if args.labels else None
    market_rows,_=archive.load("SH000001") if "SH000001" in archive.instruments else ([],[])
    market_dates=[r["date"] for r in market_rows]
    symbols=sorted(archive.instruments)
    if args.profile=="quick":
        symbols=[s for s in QUICK if s in archive.instruments]
        if len(symbols)<4:
            raise ValueError("quick sample missing")
    elif args.profile in ("sample","sample150"):
        symbols=sample_symbols(archive.instruments,50 if args.profile=="sample150" else 12)
    bases=("qfq",) if args.profile=="sample150" else BASIS
    assigned=[s for i,s in enumerate(symbols) if i%args.shards==args.shard]
    dates=observation_dates(archive.sessions,args.profile,args.start_year,args.end_year)
    if not dates:
        raise ValueError("no observation dates in requested range")
    groups=defaultdict(counters)
    coverage=Counter()
    errors=[]
    performance=[]
    for source in assigned:
        symbol=archive_symbol(source)
        try:
            rows, events=archive.load(source)
        except (ValueError,OSError) as exc:
            coverage["load_error"]+=1
            errors.append({"symbol":symbol,"error":str(exc)[:200]})
            continue
        coverage.update(archive.last_diagnostics)
        rowdates=[r["date"] for r in rows]
        by_day={r["date"]:r for r in rows}
        coverage["symbols_loaded"]+=1
        for cutoff in dates:
            pos=bisect_left(rowdates,cutoff)
            if pos>=len(rows) or rowdates[pos]!=cutoff or pos<120:
                coverage["ineligible_cutoffs"]+=1
                continue
            repo=ReplayRepo(symbol,rows,events,cutoff)
            market_pos=bisect_left(market_dates,cutoff)
            regime="unknown"
            if market_pos>=60 and market_pos<len(market_rows) and market_dates[market_pos]==cutoff:
                ret=market_rows[market_pos]["close"]/market_rows[market_pos-60]["close"]-1
                regime="up" if ret>=.10 else "down" if ret<=-.10 else "range"
            # The future slice never enters the production service; only the
            # independent evaluator sees it after the payload is frozen.
            for basis in bases:
                path=future_daily(rows,events,cutoff,basis,archive.sessions,by_day=by_day)
                for period in PERIODS:
                    coverage["attempted"]+=1
                    try:
                        started=perf_counter()
                        payload=analyze_three_theories(repo,symbol,period,datetime.combine(cutoff,datetime.min.time().replace(hour=16),TZ),cutoff,price_basis=basis)
                        elapsed=perf_counter()-started
                        fingerprint=lambda obj: sha256(json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()).hexdigest()
                        hashes={k:fingerprint(v) for k,v in payload.items()}
                        started=perf_counter()
                        repeated=analyze_three_theories(repo,symbol,period,datetime.combine(cutoff,datetime.min.time().replace(hour=16),TZ),cutoff,price_basis=basis)
                        repeated_elapsed=perf_counter()-started
                        if fingerprint(repeated)!=fingerprint(payload):
                            raise ValueError('same input repeated output differs')
                        sizes={section: len(json.dumps(theory_response_section(payload,section),ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()) for section in ('all','chan','elliott','gann','summary')}
                        f1=(payload.get('chan') or {}).get('f1') or {}
                        cross=payload.get('elliott_cross_period') or {}
                        adjacent=cross.get('adjacent_period') or {}
                        performance.append({'symbol':symbol,'cutoff':cutoff.isoformat(),'period':period,'seconds':elapsed,'warm_seconds':repeated_elapsed,'hashes':hashes,'bytes':sizes,'bars':len(payload['bars']),'source_bars':payload['provenance']['source_daily_rows'],'f1_bars':f1.get('observed_bars',0),'f1_complete':bool(f1.get('levels') and f1['levels'][0]['movements']),'cross_status':cross.get('status'),'adjacent_status':adjacent.get('status'),'missing_count':payload['daily_coverage']['missing_count'],'calendar_unverified':payload['daily_coverage'].get('calendar_prefix_unverified',False)})
                        if payload["cutoff"]!=cutoff.isoformat() or any(b["date"][:10]>cutoff.isoformat() for b in payload["bars"]):
                            raise ValueError("future input leakage")
                        if len(payload["bars"])<30:
                            coverage["insufficient_structure"]+=1
                            continue
                        # Daily timing reference: only actual contiguous sessions
                        # around cutoff, with qfq factors anchored at cutoff.
                        future=observed_and_future(rows,events,cutoff,basis,archive.sessions,period,daily=path)
                        last=date.fromisoformat(payload["bars"][-1]["date"][:10])
                        # Retain the last closed chart even if the current week
                        # or month is unfinished. Score from the actual cutoff
                        # close, not from a stale chart close.
                        origin_close=rows[pos]["close"]
                        if last!=cutoff:
                            coverage["older_closed_chart"]+=1
                        # A valid daily prediction cannot use a stale daily bar.
                        if period=="day" and last!=cutoff:
                            coverage["stale_daily"]+=1
                            continue
                        timing_daily=[]
                        if period=="day":
                            timing_daily=[{**b,"date":date.fromisoformat(b["date"][:10])} for b in payload["bars"]]+path[:72]
                        for horizon in HORIZONS:
                            key=f"{split(cutoff)}|{period}|{basis}|{horizon}|{source[:2]}|{regime}"
                            metrics=groups[key]
                            outcome=future[:horizon] if len(future)>=horizon else []
                            target_path=[r for r in path if r["date"]<=outcome[-1]["date"]] if outcome else []
                            evaluate(payload,outcome,timing_daily,metrics,
                                     labels.get((symbol,period,cutoff)),origin_close=origin_close,target_path=target_path)
                            coverage["evaluated"]+=1
                            if not outcome:
                                coverage["outcome_unavailable"]+=1
                        coverage["successful"]+=1
                    except (ValueError,KeyError,TypeError,ArithmeticError) as exc:
                        coverage["analysis_error"]+=1
                        errors.append({"symbol":symbol,"cutoff":cutoff.isoformat(),"period":period,"basis":basis,"error":str(exc)[:200]})
    result={"schema":3,"profile":args.profile,"start_year":args.start_year,"end_year":args.end_year,"shard":args.shard,"shards":args.shards,"archive_sha256":args.archive_sha,
            "commit":args.commit,"coverage":dict(coverage),"assigned_symbols":len(assigned),"sample_symbols":assigned,
            "label_records":len(labels),"label_sha256":label_sha,"metrics":{k:{name:dict(m) for name,m in v.items()} for k,v in groups.items()},
            "performance":performance,"errors":errors[:100],"scope":"retrospective current archive; no historical publication vintages; no intraday"}
    Path(args.output).write_text(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2)+"\n")
    print(json.dumps({"shard":args.shard,"coverage":dict(coverage),"assigned_symbols":len(assigned),"errors":errors[:10]},ensure_ascii=False))
    if coverage["load_error"] or coverage["analysis_error"] or not coverage["successful"]:
        raise SystemExit("replay execution errors or no successful observations; inspect report")


def merge(args):
    paths=sorted(Path(args.reports).rglob("shard-*.json"))
    reports=[json.loads(p.read_text()) for p in paths]
    if not reports:
        raise ValueError("no shard reports")
    first=reports[0]
    identity=("schema","profile","archive_sha256","commit","shards","label_sha256","start_year","end_year")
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
    by_period=defaultdict(counters)
    by_regime=defaultdict(counters)
    by_horizon=defaultdict(counters)
    # Different horizons repeat recognition observations, and separate raw/qfq
    # views are correlated. Preserve all strata; don't average them as IID.
    for key, group in groups.items():
        split_name,period,basis,horizon,exchange,regime=key.split("|")
        if split_name=="retrospective_holdout" and basis=="qfq":
            for name,m in group.items():
                by_horizon[period+"|"+horizon][name].update(m)
                if horizon=="5":
                    by_period[period][name].update(m)
                    if period=="day":
                        overall[name].update(m)
                        by_regime[regime][name].update(m)
    out={**{k:first[k] for k in identity},"coverage":dict(coverage),
         "assigned_symbols":sum(r["assigned_symbols"] for r in reports),
         "primary_holdout_daily_qfq_h5":{k:rates(v) for k,v in overall.items()},"strata":summary,
         "holdout_qfq_by_period_h5":{k:{name:rates(v) for name,v in g.items()} for k,g in sorted(by_period.items())},
         "holdout_qfq_by_regime_day_h5":{k:{name:rates(v) for name,v in g.items()} for k,g in sorted(by_regime.items())},
         "holdout_qfq_by_horizon":{k:{name:rates(v) for name,v in g.items()} for k,g in sorted(by_horizon.items())},
         "sample_symbols":sorted(s for r in reports for s in r.get("sample_symbols",[])),
         "manual_shape_labels":first["label_records"],"errors":[e for r in reports for e in r["errors"]][:100]}
    Path(args.output).write_text(json.dumps(out,ensure_ascii=False,allow_nan=False,indent=2)+"\n")
    measurements=[m for report in reports for m in report["performance"]]
    out["performance"]={}
    for period in PERIODS:
        records=[m for m in measurements if m["period"]==period]
        usable=[m for m in records if m["bars"]>=30]
        if not records:
            continue
        times=sorted(m["seconds"] for m in records)
        out["performance"][period]={"calls":len(records),"usable":len(usable),"median_seconds":median(times),"p95_seconds":times[min(len(times)-1,int(.95*len(times)))],"max_seconds":max(times),"median_bytes":{k:median(m["bytes"][k] for m in records) for k in records[0]["bytes"]},"max_source_bars":max(m["source_bars"] for m in records),"max_f1_bars":max(m["f1_bars"] for m in records),"f1_complete":sum(m["f1_complete"] for m in usable),"cross_status":dict(Counter(m["cross_status"] or "none" for m in usable)),"adjacent_status":dict(Counter(m["adjacent_status"] or "none" for m in usable)),"missing_sessions_observations":sum(m["missing_count"]>0 for m in records),"calendar_unverified":sum(m["calendar_unverified"] for m in records)}
    out["eligible_symbols"]=len({m["symbol"] for m in measurements})
    Path(args.output).write_text(json.dumps(out,ensure_ascii=False,allow_nan=False,indent=2)+"\n")
    print(json.dumps({"coverage":out["coverage"],"assigned_symbols":out["assigned_symbols"],"eligible_symbols":out["eligible_symbols"],"primary_holdout_daily_qfq_h5":out["primary_holdout_daily_qfq_h5"],"performance":out["performance"]},ensure_ascii=False))
    # Compact diagnostics in logs allow inspection even without downloading ZIP.
    keys=("observations","point_predicted","point_reference","point_matched","point_precision","point_recall",
          "mean_point_time_error_bars","mean_confirm_delay_bars","mean_cycle_interval_error_bars",
          "direction_n","direction_correct","direction_accuracy","direction_coverage","momentum_accuracy",
          "signal_direction_n","signal_direction_accuracy","target_n","target_hit_rate","atr_target_hit_rate",
          "mean_target_relative_error","mean_atr_target_relative_error","calendar_date_n","calendar_hit_rate",
          "calendar_baseline_rate","session_date_n","session_hit_rate","session_baseline_rate",
          "paired_n","majority_accuracy","paired_chan_accuracy","paired_elliott_accuracy","paired_gann_accuracy","paired_momentum_accuracy")
    for section in ("holdout_qfq_by_period_h5","holdout_qfq_by_regime_day_h5","holdout_qfq_by_horizon"):
        print(json.dumps({"diagnostic":section,"scores":{k:{name:{f:m[f] for f in keys if f in m} for name,m in g.items()} for k,g in out[section].items()}},ensure_ascii=False))
    if coverage["load_error"] or coverage["analysis_error"] or not coverage["successful"]:
        raise SystemExit("benchmark incomplete")


def compare(args):
    old=json.loads(Path(args.baseline).read_text())
    new=json.loads(Path(args.current).read_text())
    for key in ("schema","profile","archive_sha256","label_sha256","shards","assigned_symbols","start_year","end_year"):
        if old[key]!=new[key]:
            raise ValueError(f"incomparable benchmark: {key}")
    fields=("point_precision","point_recall","mean_point_time_error_bars","mean_point_price_relative_error",
            "direction_accuracy","direction_coverage","target_hit_rate","mean_target_relative_error",
            "calendar_hit_rate","session_hit_rate","majority_accuracy","shape_accuracy")
    result={}
    for key in sorted(set(old["strata"])|set(new["strata"])):
        before=old["strata"].get(key,{})
        after=new["strata"].get(key,{})
        result[key]={}
        for name in sorted(set(before)|set(after)):
            a,b=before.get(name,{}),after.get(name,{})
            result[key][name]={"metric_delta":{f:b[f]-a[f] if a.get(f) is not None and b.get(f) is not None else None for f in fields},
                               "denominators_before":{k:a.get(k,0) for k in ("observations","point_reference","direction_n","target_n","shape_label_n","paired_n")},
                               "denominators_after":{k:b.get(k,0) for k in ("observations","point_reference","direction_n","target_n","shape_label_n","paired_n")}}
    Path(args.output).write_text(json.dumps({"baseline_commit":old["commit"],"current_commit":new["commit"],
        "coverage_before":old["coverage"],"coverage_after":new["coverage"],"strata":result,
        "note":"aggregate matched scope; changing signal denominators are explicit; not a paired statistical significance test"},ensure_ascii=False,indent=2)+"\n")


def main():
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest="command",required=True)
    p=sub.add_parser("run")
    p.add_argument("--data",required=True)
    p.add_argument("--profile",choices=["quick","sample","sample150","annual","quarterly"],required=True)
    p.add_argument("--shards",type=int,default=1)
    p.add_argument("--shard",type=int,default=0)
    p.add_argument("--archive-sha",required=True)
    p.add_argument("--commit",required=True)
    p.add_argument("--labels")
    p.add_argument("--start-year",type=int,default=2000)
    p.add_argument("--end-year",type=int,default=2026)
    p.add_argument("--output",required=True)
    m=sub.add_parser("merge")
    m.add_argument("--reports",required=True)
    m.add_argument("--output",required=True)
    c=sub.add_parser("compare")
    c.add_argument("--baseline",required=True)
    c.add_argument("--current",required=True)
    c.add_argument("--output",required=True)
    args=parser.parse_args()
    if args.command=="run":
        if not 0<=args.shard<args.shards:
            parser.error("invalid shard")
        if not 2000<=args.start_year<=args.end_year<=2026:
            parser.error("invalid observation years")
        run(args)
    elif args.command=="merge":
        merge(args)
    else:
        compare(args)


if __name__=="__main__":
    main()
