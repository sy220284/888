"""Run an immutable, deterministic historical replay using the production service."""
import argparse
import json
import re
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from hashlib import sha256
from itertools import groupby
from pathlib import Path
from random import Random
from zoneinfo import ZoneInfo

from app.services.theory_admission import analysis_is_evaluable
from app.services.theory_archive import Archive, ReplayRepo, archive_symbol
from app.services.theory_benchmark_metrics import counters, evaluate, rates
from app.services.theory_forward_metrics import evaluate_forward
from app.services.theory_recognition_diagnostics import (
    instrument_group,
    local_regime,
    recognition_diagnostics,
)
from app.services.three_theories import analyze_three_theories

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
            and (days[-1].year<2026 or (profile=="quarterly" and days[-1].month<=9))]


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
            if not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", r.get("symbol", "")) or r.get("period") not in PERIODS:
                raise ValueError("invalid independent manual label coordinate")
            key=(r["symbol"],r["period"],date.fromisoformat(r["cutoff"]))
            categories={}
            for name,field in (("chan","acceptable_chan_movements"),("elliott","acceptable_elliott_patterns"),("gann","acceptable_gann_trends")):
                if field in r:
                    values=r[field]
                    if not isinstance(values,list) or not values or any(not isinstance(v,str) or not v for v in values):
                        raise ValueError("invalid shape label list")
                    categories[name]=set(values)
            if key in labels or not categories or any(
                not isinstance(r.get(field),str) or not r[field].strip() for field in ("reviewer","evidence")
            ):
                raise ValueError("invalid independent manual label")
            labels[key]=categories
    return labels


def _label_receipt(args):
    receipt = getattr(args, "label_receipt", None)
    if not receipt:
        return None
    from app.services.theory_label_review import check_receipt
    return check_receipt(args.labels, receipt, args.archive_sha)


GANN_PAIRED_METRICS = (
    ("forecast_gann", "direction_n", "direction_correct"),
    ("gann", "target_n", "target_hit"),
    ("gann", "calendar_date_n", "calendar_date_hit"),
    ("gann", "calendar_date_n", "calendar_date_baseline_hit"),
    ("gann", "session_date_n", "session_date_hit"),
    ("gann", "session_date_n", "session_date_baseline_hit"),
)


def gann_only_metric(name):
    return name in ("gann", "forecast_gann") or name.startswith(("method_gann_", "layer_gann_", "time_gann_"))


def paired_gann_update(target, qfq, raw, history_action, future_action):
    """Pair at the observation/method level; do not equate different anchors."""
    target["common_observations"] += 1
    target["corporate_action_in_history"] += int(history_action)
    target["corporate_action_in_scoring_window"] += int(future_action)
    affected = history_action or future_action
    target["excluded_corporate_action" if affected else "action_free_common"] += 1
    extra = tuple((name, den, hit) for name in sorted(set(qfq) | set(raw)) if gann_only_metric(name)
                  and name not in ("forecast_gann", "gann") for den, hit in (
                      ("direction_n", "direction_correct"), ("target_n", "target_hit"),
                      ("time_n", "time_hit"), ("time_n", "time_baseline_hit")))
    for name, denominator, hit in (*GANN_PAIRED_METRICS, *extra):
        a, b = qfq.get(name, {}), raw.get(name, {})
        nq, nr = a.get(denominator, 0), b.get(denominator, 0)
        if not (nq or nr):
            continue
        tag = ("affected|" if affected else "") + f"{name}|{hit}|"
        target[tag+"qfq_eligible"] += int(bool(nq))
        target[tag+"raw_eligible"] += int(bool(nr))
        if nq and nq == nr:
            target[tag+"paired_observations"] += 1
            target[tag+"paired_events_each"] += nq
            target[tag+"qfq_hit"] += a.get(hit, 0)
            target[tag+"raw_hit"] += b.get(hit, 0)
        elif nq and nr:
            target[tag+"unequal_event_count"] += 1


def run(args):
    receipt_sha = _label_receipt(args)
    archive=Archive(args.data)
    labels=load_labels(args.labels)
    label_inputs = {}
    if args.labels:
        for line in Path(args.labels).read_text().splitlines():
            if line.strip():
                record = json.loads(line)
                if record.get("input_bars_sha256"):
                    label_inputs[(record["symbol"], record["period"], date.fromisoformat(record["cutoff"]))] = record["input_bars_sha256"]
    label_sha=sha256(Path(args.labels).read_bytes()).hexdigest() if args.labels else None
    market_symbol=next((s for s in ("SH000001","SH000300") if s in archive.instruments),None)
    market_rows,_=archive.load(market_symbol) if market_symbol else ([],[])
    market_dates=[r["date"] for r in market_rows]
    symbols=sorted(archive.instruments)
    if args.profile=="quick":
        symbols=[s for s in QUICK if s in archive.instruments]
        if len(symbols)<4:
            raise ValueError("quick sample missing")
    elif args.profile in ("sample","sample150"):
        symbols=sample_symbols(archive.instruments,50 if args.profile=="sample150" else 12)
    paired_profile = args.profile == "sample150"
    bases=("qfq", "raw") if paired_profile else BASIS
    gann_pairs = defaultdict(Counter)
    assigned=[s for i,s in enumerate(symbols) if i%args.shards==args.shard]
    dates=observation_dates(archive.sessions,args.profile,args.start_year,args.end_year)
    if not dates:
        raise ValueError("no observation dates in requested range")
    groups=defaultdict(counters)
    diagnostics=defaultdict(lambda: defaultdict(Counter))
    coverage=Counter()
    clusters=defaultdict(counters)
    errors=[]
    attempted_grid = []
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
        seen_windows=defaultdict(set)
        last_forecasts={}
        action_dates = [e["trade_date"] for e in events if e["ex_factor"] != 1]
        for cutoff in dates:
            pos=bisect_left(rowdates,cutoff)
            if pos>=len(rows) or rowdates[pos]!=cutoff or pos<120:
                coverage["ineligible_cutoffs"]+=1
                continue
            repo=ReplayRepo(symbol,rows,events,cutoff)
            market_pos=bisect_left(market_dates,cutoff)
            regime="unknown"
            if market_pos>=60 and market_pos<len(market_rows) and market_dates[market_pos]==cutoff and market_dates[market_pos-60:market_pos+1]==archive.sessions[bisect_left(archive.sessions,cutoff)-60:bisect_left(archive.sessions,cutoff)+1]:
                ret=market_rows[market_pos]["close"]/market_rows[market_pos-60]["close"]-1
                regime="up" if ret>=.10 else "down" if ret<=-.10 else "range"
            # The future slice never enters the production service; only the
            # independent evaluator sees it after the payload is frozen.
            pair_grid = {}
            for basis in bases:
                raw_gann = paired_profile and basis == "raw"
                path=future_daily(rows,events,cutoff,basis,archive.sessions,by_day=by_day)
                for period in PERIODS:
                    coverage["attempted"]+=1
                    attempted_grid.append([source, cutoff.isoformat(), period, basis])
                    try:
                        payload=analyze_three_theories(repo,symbol,period,datetime.combine(cutoff,datetime.min.time().replace(hour=16),TZ),cutoff,price_basis=basis,
                                                        theory="gann" if raw_gann else None)
                        if payload["cutoff"]!=cutoff.isoformat() or any(b["date"][:10]>cutoff.isoformat() for b in payload["bars"]):
                            raise ValueError("future input leakage")
                        if not analysis_is_evaluable(payload):
                            coverage["analysis_not_evaluable"]+=1
                            continue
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
                        forecast=payload.get("forecast") or {}
                        if forecast:
                            for theory,item in forecast["selected"].items():
                                life_key=(basis,period,theory)
                                previous=last_forecasts.get(life_key)
                                identity=(item["method"],item["direction"],item["anchor_date"],item["invalidation"]) if item else None
                                if previous is not None or identity is not None:
                                    state="first_observed" if previous is None else "withdrawn" if identity is None else "unchanged" if identity==previous else "replaced"
                                    coverage["lifecycle_"+theory+"_"+state]+=1
                                last_forecasts[life_key]=identity
                        label_key = (symbol,period,cutoff)
                        case_labels=labels.get(label_key) if basis == "qfq" else None
                        if case_labels and label_key in label_inputs and label_inputs[label_key] != payload["provenance"]["input_bars_sha256"]:
                            raise ValueError("盲标行情摘要与回放行情不一致")
                        if case_labels and basis=="qfq" and split(cutoff)=="retrospective_holdout":
                            for name in case_labels:
                                coverage["labeled_qfq_holdout_"+name]+=1
                        if basis == "qfq" and period == "day":
                            diagnostic_key = f"{cutoff.year}|{instrument_group(source)}|{local_regime(payload['bars'])}"
                            for name, values in recognition_diagnostics(payload).items():
                                diagnostics[diagnostic_key][name].update(values)
                        for horizon in HORIZONS:
                            key=f"{split(cutoff)}|{period}|{basis}|{horizon}|{source[:2]}|{regime}"
                            metrics=counters()
                            outcome=future[:horizon] if len(future)>=horizon else []
                            target_path=[r for r in path if r["date"]<=outcome[-1]["date"]] if outcome else []
                            evaluate(payload,outcome,timing_daily,metrics,
                                     case_labels,origin_close=origin_close,target_path=target_path)
                            evaluate_forward(payload,outcome,target_path,timing_daily,metrics,origin_close,seen_windows[(basis,horizon)])
                            if paired_profile:
                                scope = period, horizon
                                if not raw_gann:
                                    pair_grid[scope] = (metrics, date.fromisoformat(payload["bars"][0]["date"][:10]))
                                elif scope in pair_grid:
                                    paired, earlier = pair_grid[scope]
                                    first_bar = min(earlier, date.fromisoformat(payload["bars"][0]["date"][:10]))
                                    # Closed week/month labels are ends of the first chart bar;
                                    # don't miss a price action inside that aggregate.
                                    if period == "week":
                                        first_bar -= timedelta(days=first_bar.weekday())
                                    elif period == "month":
                                        first_bar = first_bar.replace(day=1)
                                    scoring_end = (timing_daily[-1]["date"] if timing_daily else
                                                   target_path[-1]["date"] if target_path else cutoff)
                                    paired_gann_update(
                                        gann_pairs[f"{split(cutoff)}|{period}|{horizon}"], paired, metrics,
                                        any(first_bar <= when <= cutoff for when in action_dates),
                                        any(cutoff < when <= scoring_end for when in action_dates),
                                    )
                            for name,m in metrics.items():
                                if raw_gann and not gann_only_metric(name):
                                    continue
                                groups[key][name].update(m)
                                if split(cutoff)=="retrospective_holdout" and period=="day" and basis=="qfq" and horizon==5 and name.startswith("forecast_"):
                                    clusters[source][name].update(m)
                            coverage["evaluated"]+=1
                            if not outcome:
                                coverage["outcome_unavailable"]+=1
                                last_observable=path[-1]["date"] if path else cutoff
                                if last_observable>=archive.sessions[-1]:
                                    reason="archive_end"
                                elif last_observable>=max(b for a,b in archive.instruments[source]):
                                    reason="instrument_interval_ended"
                                else:
                                    reason="missing_session_or_unsettled_period"
                                coverage["outcome_"+reason]+=1
                        coverage[f"successful_{basis}"]+=1
                        coverage["successful"]+=1
                    except (ValueError,KeyError,TypeError,ArithmeticError) as exc:
                        coverage["analysis_error"]+=1
                        errors.append({"symbol":symbol,"cutoff":cutoff.isoformat(),"period":period,"basis":basis,"error":str(exc)[:200]})
    result={"schema":4,"profile":args.profile,"start_year":args.start_year,"end_year":args.end_year,"shard":args.shard,"shards":args.shards,"archive_sha256":args.archive_sha,
            "commit":args.commit,"coverage":dict(coverage),"assigned_symbols":len(assigned),"sample_symbols":assigned,"attempted_grid":attempted_grid,
            "gann_basis_pairs":{k:dict(v) for k,v in gann_pairs.items()},
            "recognition_diagnostics_v1":{k:{n:dict(v) for n,v in g.items()} for k,g in diagnostics.items()},
            "label_records":len(labels),"label_sha256":label_sha,"label_receipt_sha256":receipt_sha,"market_regime_reference":market_symbol,"metrics":{k:{name:dict(m) for name,m in v.items()} for k,v in groups.items()},
            "clusters":{s:{k:dict(m) for k,m in values.items()} for s,values in clusters.items()},"errors":errors[:100],"scope":"retrospective current archive; no historical publication vintages; no intraday"}
    Path(args.output).write_text(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2)+"\n")
    print(json.dumps({"shard":args.shard,"coverage":dict(coverage),"assigned_symbols":len(assigned),"errors":errors[:10]},ensure_ascii=False))
    if coverage["load_error"] or coverage["analysis_error"] or not coverage["successful"]:
        raise SystemExit("replay execution errors or no successful observations; inspect report")


def manual_label_coverage(coverage, minimum=1):
    """Count usable, once-per-observation holdout labels, not file rows or horizons."""
    counts={name:coverage.get("labeled_qfq_holdout_"+name,0) for name in ("chan","elliott","gann")}
    return {"status":"minimum_met" if all(n>=minimum for n in counts.values()) else "insufficient_independent_labels",
            "minimum_per_theory":minimum,"observations":counts}


def merge(args):
    paths=sorted(Path(args.reports).rglob("shard-*.json"))
    reports=[json.loads(p.read_text()) for p in paths]
    if not reports:
        raise ValueError("no shard reports")
    first=reports[0]
    identity=("schema","profile","archive_sha256","commit","shards","label_sha256","start_year","end_year","market_regime_reference")
    if any(any(r[k]!=first[k] for k in identity) or r.get("label_receipt_sha256") != first.get("label_receipt_sha256") for r in reports) or sorted(r["shard"] for r in reports)!=list(range(first["shards"])):
        raise ValueError("missing, duplicate, or inconsistent shards")
    coverage=Counter()
    groups=defaultdict(counters)
    clusters={}
    for r in reports:
        for symbol,values in r.get("clusters",{}).items():
            if symbol in clusters:
                raise ValueError("duplicate symbol cluster")
            clusters[symbol]=values
        coverage.update(r["coverage"])
        for key,value in r["metrics"].items():
            for name,m in value.items():
                groups[key][name].update(m)
    diagnostics=defaultdict(lambda: defaultdict(Counter))
    for report in reports:
        for key, group in report.get('recognition_diagnostics_v1', {}).items():
            for name, values in group.items():
                diagnostics[key][name].update(values)
    merged_pairs = defaultdict(Counter)
    for report in reports:
        for key, counts in report.get("gann_basis_pairs", {}).items():
            merged_pairs[key].update(counts)
    grid = [tuple(point) for report in reports for point in report.get("attempted_grid", [])]
    if any("attempted_grid" in report for report in reports):
        if len(grid) != coverage["attempted"] or len(grid) != len(set(grid)):
            raise ValueError("missing or duplicate attempted grid entries")
        grid_hash = sha256(json.dumps(sorted(grid), separators=(",", ":")).encode()).hexdigest()
    else:
        grid_hash = None
    grid_by_basis = {basis: sha256(json.dumps(sorted(p for p in grid if p[-1] == basis),
                                             separators=(",", ":")).encode()).hexdigest()
                     for basis in sorted({p[-1] for p in grid})}
    summary = {
        key: {name: rates(m) for name, m in group.items()
              if first["profile"] != "sample150" or key.split("|")[2] != "raw" or gann_only_metric(name)}
        for key, group in sorted(groups.items())
    }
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
    def cluster_interval(name,denominator,positive,negative):
        pairs=[(m.get(denominator,0),m.get(positive,0)-m.get(negative,0)) for v in clusters.values() if (m:=v.get(name,{})).get(denominator,0)]
        if len(pairs)<10:
            return {"symbols":len(pairs),"delta":None,"interval_95":None}
        rng=Random(20261203)
        draws=[]
        for _ in range(1000):
            sample=rng.choices(pairs,k=len(pairs))
            draws.append(sum(b for a,b in sample)/sum(a for a,b in sample))
        draws.sort()
        return {"symbols":len(pairs),"delta":sum(b for a,b in pairs)/sum(a for a,b in pairs),"interval_95":[draws[25],draws[974]]}
    intervals={name:{"vs_momentum":cluster_interval(name,"direction_n","direction_correct","momentum_correct"),
                     "vs_legacy_paired":cluster_interval(name,"legacy_paired_n","legacy_paired_new_correct","legacy_paired_old_correct")}
               for name in ("forecast_chan","forecast_elliott","forecast_gann")}
    out={**{k:first[k] for k in identity},"symbol_cluster_diagnostics":intervals,"coverage":dict(coverage),
         "assigned_symbols":sum(r["assigned_symbols"] for r in reports),"attempted_grid_sha256":grid_hash,"attempted_grid_sha256_by_basis":grid_by_basis,
         "primary_holdout_daily_qfq_h5":{k:rates(v) for k,v in overall.items()},"strata":summary,
         "holdout_qfq_by_period_h5":{k:{name:rates(v) for name,v in g.items()} for k,g in sorted(by_period.items())},
         "holdout_qfq_by_regime_day_h5":{k:{name:rates(v) for name,v in g.items()} for k,g in sorted(by_regime.items())},
         "holdout_qfq_by_horizon":{k:{name:rates(v) for name,v in g.items()} for k,g in sorted(by_horizon.items())},
         "sample_symbols":sorted(s for r in reports for s in r.get("sample_symbols",[])),
         "gann_raw_qfq_paired":{key:dict(value) for key,value in sorted(merged_pairs.items())},
         "recognition_diagnostics_v1":{key:{name:rates(v) for name,v in group.items()} for key,group in sorted(diagnostics.items())},
         "manual_shape_labels":first["label_records"],"label_receipt_sha256":first.get("label_receipt_sha256"),
         "manual_shape_label_coverage":manual_label_coverage(coverage,getattr(args,"min_manual_labels",None) or 1),"errors":[e for r in reports for e in r["errors"]][:100]}
    Path(args.output).write_text(json.dumps(out,ensure_ascii=False,allow_nan=False,indent=2)+"\n")
    print(json.dumps({"coverage":out["coverage"],"assigned_symbols":out["assigned_symbols"],"market_regime_reference":out["market_regime_reference"],"symbol_cluster_diagnostics":intervals,"primary_holdout_daily_qfq_h5":{k:v for k,v in out["primary_holdout_daily_qfq_h5"].items() if k in ("chan","elliott","gann","consensus","forecast_chan","forecast_elliott","forecast_gann","forecast_joint","joint_price_time")}},ensure_ascii=False))
    if getattr(args,"require_label_receipt",False) and not out["label_receipt_sha256"]:
        raise ValueError("missing reviewed independent label receipt")
    if getattr(args,"min_manual_labels",None) and out["manual_shape_label_coverage"]["status"]!="minimum_met":
        raise ValueError("usable independent qfq holdout labels below the per-theory minimum")
    # Compact diagnostics in logs allow inspection even without downloading ZIP.
    keys=("observations","point_predicted","point_reference","point_matched","point_precision","point_recall",
          "mean_point_time_error_bars","mean_confirm_delay_bars","mean_cycle_interval_error_bars",
          "direction_n","direction_correct","direction_accuracy","direction_coverage","momentum_accuracy",
          "signal_direction_n","signal_direction_accuracy","target_n","target_hit_rate","atr_target_hit_rate",
          "mean_target_relative_error","mean_atr_target_relative_error","calendar_date_n","calendar_hit_rate",
          "calendar_baseline_rate","session_date_n","session_hit_rate","session_baseline_rate",
          "paired_n","majority_accuracy","paired_chan_accuracy","paired_elliott_accuracy","paired_gann_accuracy","paired_momentum_accuracy",
          "legacy_paired_n","legacy_paired_new_accuracy","legacy_paired_old_accuracy","equal_distance_baseline_n","equal_distance_baseline_rate","equal_distance_forecast_rate","time_n","time_hit_rate","time_baseline_rate","time_forecast_only","time_baseline_only","mean_time_lead_bars","unanimous_n","unanimous_accuracy")
    for section in ("holdout_qfq_by_period_h5","holdout_qfq_by_regime_day_h5","holdout_qfq_by_horizon"):
        for group,values in out[section].items():
            print(json.dumps({"diagnostic":section,"group":group,"scores":{name:{f:m[f] for f in keys if f in m and m[f] is not None} for name,m in values.items()}},ensure_ascii=False))
    if coverage["load_error"] or coverage["analysis_error"] or not coverage["successful"]:
        raise SystemExit("benchmark incomplete")


def compare(args):
    old=json.loads(Path(args.baseline).read_text())
    new=json.loads(Path(args.current).read_text())
    for key in ("profile","archive_sha256","label_sha256","assigned_symbols","start_year","end_year","sample_symbols"):
        if old.get(key)!=new.get(key):
            raise ValueError(f"incomparable benchmark: {key}")
    exact_grid = old.get("attempted_grid_sha256") and new.get("attempted_grid_sha256")
    qfq_only = False
    if exact_grid and old["attempted_grid_sha256"] != new["attempted_grid_sha256"]:
        qfq_only = (old["profile"] == "sample150" and not old.get("gann_raw_qfq_paired")
                    and bool(new.get("gann_raw_qfq_paired"))
                    and old["attempted_grid_sha256"] == new.get("attempted_grid_sha256_by_basis", {}).get("qfq"))
        if not qfq_only:
            raise ValueError("incomparable benchmark: attempted observation grid")
    if getattr(args, "require_exact_grid", False) and not exact_grid:
        raise ValueError("strict comparison requires a verified observation grid in both runs")
    legacy_cross_schema=old["schema"]==3 and new["schema"]==4
    if old["schema"]!=new["schema"] and not legacy_cross_schema:
        raise ValueError("incomparable evaluation schema")
    fields=("point_precision","point_recall","mean_point_time_error_bars","mean_point_price_relative_error",
            "direction_accuracy","direction_coverage","target_hit_rate","mean_target_relative_error",
            "calendar_hit_rate","session_hit_rate","majority_accuracy","shape_accuracy")
    old_groups=old["holdout_qfq_by_horizon"] if legacy_cross_schema else old["strata"]
    new_groups=new["holdout_qfq_by_horizon"] if legacy_cross_schema else new["strata"]
    if not legacy_cross_schema and old.get("market_regime_reference")!=new.get("market_regime_reference"):
        raise ValueError("incomparable market regime reference")
    result={}
    for key in sorted(set(old_groups)|set(new_groups)):
        if qfq_only and not legacy_cross_schema and key.split("|")[2] != "qfq":
            continue
        before=old_groups.get(key,{})
        after=new_groups.get(key,{})
        result[key]={}
        for name in sorted(set(before)|set(after)):
            if legacy_cross_schema and name not in ("chan","elliott","gann","consensus"):
                continue
            a,b=before.get(name,{}),after.get(name,{})
            result[key][name]={"metric_delta":{f:b[f]-a[f] if a.get(f) is not None and b.get(f) is not None else None for f in fields},
                               "denominators_before":{k:a.get(k,0) for k in ("observations","point_reference","direction_n","target_n","shape_label_n","paired_n")},
                               "denominators_after":{k:b.get(k,0) for k in ("observations","point_reference","direction_n","target_n","shape_label_n","paired_n")}}
    Path(args.output).write_text(json.dumps({"baseline_commit":old["commit"],"current_commit":new["commit"],
        "coverage_before":old["coverage"],"coverage_after":new["coverage"],"scope":"legacy_period_horizon_only" if legacy_cross_schema else "same_schema_strata",
        "strata":result,"current_cluster_diagnostics":new.get("symbol_cluster_diagnostics"),
        "observation_grid_comparison":"exact_qfq_subset" if qfq_only else "exact" if exact_grid else "legacy_unverified",
        "note":"same fixed universe and date grid; changed signal counts explicit; new forecast vs legacy paired evidence reported separately"},ensure_ascii=False,indent=2)+"\n")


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
    p.add_argument("--label-receipt")
    p.add_argument("--start-year",type=int,default=2000)
    p.add_argument("--end-year",type=int,default=2026)
    p.add_argument("--output",required=True)
    m=sub.add_parser("merge")
    m.add_argument("--reports",required=True)
    m.add_argument("--output",required=True)
    m.add_argument("--require-label-receipt", action="store_true")
    m.add_argument("--min-manual-labels",type=int,help="Fail unless each theory has this many usable labeled qfq holdout observations")
    c=sub.add_parser("compare")
    c.add_argument("--baseline",required=True)
    c.add_argument("--current",required=True)
    c.add_argument("--output",required=True)
    c.add_argument("--require-exact-grid",action="store_true")
    args=parser.parse_args()
    if args.command=="run":
        if not 0<=args.shard<args.shards:
            parser.error("invalid shard")
        if not 2000<=args.start_year<=args.end_year<=2026:
            parser.error("invalid observation years")
        run(args)
    elif args.command=="merge":
        if args.min_manual_labels is not None and args.min_manual_labels<1:
            parser.error("minimum manual labels must be positive")
        merge(args)
    else:
        compare(args)


if __name__=="__main__":
    main()
