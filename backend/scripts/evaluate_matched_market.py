"""Fixed market diagnostic: matched-outcome accounting, no rule tuning.

The archive path must already be verified against the pinned SHA. Output
is one JSON line per security (stage counts, shape outcomes, errors and
matched Chan opportunities). Independent structure labels are not inferred
from outcome paths. Use this file as the diagnostic counterpart to the
full-market production workflow, not as a trade simulation.
"""
import argparse
import json
from bisect import bisect_left
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, time
from pathlib import Path

from app.indicators.elliott import wave_scenarios
from app.services.theory_archive import Archive, ReplayRepo, archive_symbol
from app.services.theory_forward_metrics import evaluate_wave_invalidation
from app.services.theory_market_benchmark import TZ, observation_dates, sample_symbols
from app.services.theory_truth_metrics import _identity_key, significant_swing_events
from app.services.three_theories import analyze_three_theories

archive = None
cutoffs = None
session_axis = None
split = date(2020,12,31)


def init(folder, profile):
    global archive, cutoffs, session_axis
    archive = Archive(folder)
    cutoffs = observation_dates(archive.sessions, profile)
    if profile == "annual":
        cutoffs = [*cutoffs, max(d for d in archive.sessions if d<=date(2026,9,30))]
    session_axis = {d: i for i,d in enumerate(archive.sessions)}


def path_from(by_day, factors, pos, horizon, basis, *, through=None):
    bars=[]
    factor=1.
    for day in archive.sessions[pos+1:pos+1+horizon]:
        if (through is not None and day > through) or day not in by_day:
            break
        raw=by_day[day]
        if basis=="qfq":
            factor*=factors.get(day,1.)
        elif factors.get(day,1.)!=1.:
            break
        bars.append({**raw,**{k:raw[k]*factor for k in ("open","high","low","close")}})
    return bars


def wave_outcome(record, path):
    metrics=Counter()
    item={"direction":record["forecast_direction"], "invalidation":record["invalidation"],
          "targets":[t["price"] for t in record["targets"]]}
    evaluate_wave_invalidation(item, path, metrics)
    return metrics


def run_symbol(source):
    rows, events=archive.load(source)
    symbol=archive_symbol(source)
    raw={r["date"]:r for r in rows}
    factors={e["trade_date"]:e["ex_factor"] for e in events}
    significant=significant_swing_events(rows,session_axis)
    rowdays=[r["date"] for r in rows]
    stats=defaultdict(Counter)
    rows_out=[]
    groups=defaultdict(Counter)
    errors=[]
    all_seen=set()
    gann_centers=set()
    first_wave_seen={}
    for cutoff in cutoffs:
        group="design" if cutoff <= split else "held"
        m=stats[group]
        j=bisect_left(rowdays,cutoff)
        m["scheduled"]+=1
        if j<120 or cutoff not in raw:
            m["ineligible"]+=1
            continue
        idx=session_axis[cutoff]
        outcome_end = split if group == "design" else None
        path=path_from(raw,factors,idx,60,"qfq",through=outcome_end)
        now=datetime.combine(cutoff,time(16),TZ)
        try:
            repo=ReplayRepo(symbol,rows,events,cutoff)
            p=analyze_three_theories(repo,symbol,"day",now,cutoff,price_basis="qfq")
            gr=analyze_three_theories(repo,symbol,"day",now,cutoff,price_basis="raw",theory="gann")
        except (ValueError,ArithmeticError,KeyError) as exc:
            errors.append([cutoff.isoformat(),type(exc).__name__,str(exc)[:180]])
            continue
        if not p["bars"] or p["latest_bar"]!=cutoff.isoformat():
            m["stale_or_gap"]+=1
            continue
        bars=p["bars"]
        f=p.get("forecast") or {}
        if seen_wave := (f.get("elliott") or [None])[0]:
            m["elliott_displayed_first"]+=1
            if seen_wave["pattern"]=="推动浪进行中":
                m["elliott_displayed_developing_impulse"]+=1
                if (f.get("selected") or {}).get("elliott") is None:
                    m["elliott_withheld_developing_impulse"]+=1
        if (f.get("selected") or {}).get("elliott") is not None:
            m["elliott_selected_direction"]+=1
        for joint in f.get("joint_paths") or []:
            m["joint_"+joint["status"]]+=1
            m["joint_has_time_overlap"]+=bool(joint.get("time_overlaps"))
        m["evaluated"]+=1
        ch=p.get("chan") or {}
        f1 = ch.get("f1") or {}
        c=f1.get("levels",[])
        m["chan_eligible_point_levels"]+=sum(len(l["movements"])>=3 for l in c)
        if readiness := f1.get("point_readiness"):
            m["chan_readiness_"+readiness["status"]]+=1
        m["chan_any_f1_movement"]+=bool(c and c[0].get("movements"))
        m["chan_any_f1_upper_center"]+=any((l.get("next_level_exit_evidence") or {}).get("events") for l in c)
        m["chan_point_chain"]+=any(any((l.get("next_level_points") or {}).get(k) for k in ("first_points","second_points","third_points")) for l in c)
        m["chan_bi"]+=len(ch.get("bis",()))
        m["chan_xd"]+=len(ch.get("xds",()))
        if len(path)>=5 and len(bars)>=6:
            trend=bars[-1]["close"]-bars[-6]["close"]
            realized=path[4]["close"]-bars[-1]["close"]
            all_c=f.get("chan") or []
            m["chan_opp"]+=1
            if trend and realized:
                m["chan_full_mom_n"]+=1
                m["chan_full_mom_hit"]+=trend*realized>0
            for c in all_c:
                method=c["method"]
                key=method,c["direction"],c["anchor_date"]
                if key in all_seen:
                    continue
                all_seen.add(key)
                if method=="pen_continuation":
                    continue
                u=1 if c["direction"]=="up" else -1
                g=m if method.startswith("pen_") else groups[group+"|"+method]
                g["chan_matched_n"]+=1
                g["chan_hit"]+=u*realized>0
                g["chan_mom_hit"]+=trend*realized>0
                g["chan_mom_match_direction"]+=u*trend>0
                rows_out.append((group,symbol,cutoff.isoformat(),method,int(u*realized>0),int(trend*realized>0)))
        # Governance layers are scored once at first actual actionable snapshot,
        # separately from the first structural sighting.
        ws=wave_scenarios(bars,period="day")
        active={(r["pattern"],tuple(q["date"] for q in r["points"])):r for r in ws["active"]}
        for g in ws["governance"]["groups"]:
            primary=_identity_key(g["primary"]) if g.get("primary") else None
            alternatives=[]
            pm=None
            for r in g["ranking"]:
                key=_identity_key(r["identity"])
                frozen=first_wave_seen.setdefault(key,[idx,False])
                v=active.get(key)
                if v is None or not v.get("targets") or v.get("invalidation") is None:
                    m["wave_structure_without_projection"]+=1
                    continue
                first_projection = not frozen[1]
                if first_projection:
                    m["wave_first_projectable"]+=1
                    m["wave_projected_after_structure"]+=frozen[0]<idx
                frozen[1]=True
                if len(path)<60:
                    if first_projection:
                        m["wave_outcome_unavailable"]+=1
                    continue
                z=wave_outcome(v,path)
                if first_projection:
                    groups[group+"|wave:"+v["pattern"]].update(z)
                if not z.get("eligible"):
                    continue
                outcome=float(bool(z.get("target_first")))
                close=bars[-1]["close"]
                direction=1 if v["forecast_direction"]=="up" else -1
                targets=sorted(direction*(item["price"]-close) for item in v["targets"]
                               if direction*(item["price"]-close)>0)
                risk=direction*(close-v["invalidation"])
                if not targets or risk<=0:
                    continue
                limits=(targets[0]/close,risk/close)
                if key==primary: pm=(outcome,limits,v["forecast_direction"],key)
                else: alternatives.append((outcome,limits,v["forecast_direction"]))
            if pm is not None and ("paired",pm[-1]) not in all_seen:
                peers=[x for x in alternatives if x[2]==pm[2] and all(.8<=b/a<=1.25 for a,b in zip(pm[1],x[1]) if a>0)]
                if peers:
                    all_seen.add(("paired",pm[-1]))
                    m["wave_paired_n"]+=1
                    m["wave_primary_paired_hit"]+=pm[0]
                    m["wave_alternate_paired_hit"]+=sum(x[0] for x in peers)/len(peers)
        raw_path=path_from(raw,factors,idx,192,"raw",through=outcome_end)
        if gr.get("forecast") and raw_path:
            emitted=set()
            for w in gr["forecast"].get("gann_time",()):
                date0=date.fromisoformat(w["date"][:10])
                t=bisect_left(archive.sessions,date0)
                if w["axis"]=="session_date" and (t>=len(archive.sessions) or archive.sessions[t]!=date0):
                    continue
                if 2<=t-idx<=len(raw_path)-6:
                    emitted.add(t)
            # Widening the number of windows does not increase the denominator:
            # adjacent windows are one slot. Shift within the same origin and
            # similar lead, always strictly future with complete outcomes.
            for target in sorted(emitted):
                if any(t in gann_centers for t in range(target-2,target+3)):
                    continue
                lead=target-idx
                controls=[k for k in range(max(idx+2,target-min(12,lead//2)),min(idx+len(raw_path)-6,target+min(12,lead//2))+1)
                          if all(j not in emitted for j in (k-2,k-1,k,k+1,k+2))]
                if not controls:
                    m["gann_no_matched_control"]+=1
                    continue
                gann_centers.add(target)
                def hit(index): return bool(significant.intersection((index-1,index,index+1)))
                ctrl=min(controls,key=lambda i:(abs(i-target),i))
                m["gann_paired_n"]+=1
                m["gann_hit"]+=hit(target)
                m["gann_matched_hit"]+=hit(ctrl)
    return source,{k:dict(v) for k,v in stats.items()},{k:dict(v) for k,v in groups.items()},errors,rows_out


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--data",required=True);ap.add_argument("--output",required=True)
    ap.add_argument("--profile",choices=("sample150","annual","quarterly"),default="sample150")
    ap.add_argument("--count",type=int,default=50);ap.add_argument("--workers",type=int,default=6)
    args=ap.parse_args()
    init(args.data,args.profile)
    sources=sample_symbols(archive.instruments,args.count)
    out=Path(args.output)
    with ProcessPoolExecutor(max_workers=args.workers,initializer=init,initargs=(args.data,args.profile)) as ex:
        with out.open("w") as f:
            for i,r in enumerate(ex.map(run_symbol,sources),1):
                f.write(json.dumps(r,ensure_ascii=False)+"\n");f.flush()
                if i%10==0: print(i,len(sources),flush=True)

if __name__=="__main__":main()
