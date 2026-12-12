"""Independent evaluation of frozen production analysis, not a trading simulator."""
import math
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date

from app.indicators.gann import gann_swing_indicator


def day(value):
    return date.fromisoformat(str(value)[:10])


def sign(value):
    return (value > 0) - (value < 0)


def extrema(bars, radius=4):
    """Independent operational definition: unique local extrema, no theory labels."""
    result = []
    for i in range(radius, len(bars)-radius):
        window = bars[i-radius:i+radius+1]
        for kind, key, fn in (("top","high",max),("bottom","low",min)):
            price = bars[i][key]
            if price == fn(b[key] for b in window) and sum(b[key] == price for b in window) == 1:
                result.append((i, kind, price))
    return result


def match_points(predicted, reference, tolerance=2):
    """One-to-one chronological match; maximize cardinality, then minimize error."""
    # Independent per kind, ordered dynamic programming. Small (last 60 bars).
    matches = []
    for kind in ("top", "bottom"):
        p = sorted((x for x in predicted if x[1] == kind), key=lambda x:x[0])
        r = sorted((x for x in reference if x[1] == kind), key=lambda x:x[0])
        dp = {(0,0): (0,0,[])}
        for i in range(len(p)+1):
            for j in range(len(r)+1):
                if i == j == 0:
                    continue
                options = []
                if i: options.append(dp[i-1,j])
                if j: options.append(dp[i,j-1])
                if i and j and abs(p[i-1][0]-r[j-1][0]) <= tolerance:
                    a,b,m = dp[i-1,j-1]
                    options.append((a+1,b-abs(p[i-1][0]-r[j-1][0]),m+[(p[i-1],r[j-1])]))
                dp[i,j] = max(options,key=lambda x:x[:2])
        matches.extend(dp[len(p),len(r)][2])
    return matches


def points(payload):
    bars = payload["bars"]
    axis = {day(b["date"]):i for i,b in enumerate(bars)}
    result = {name:{} for name in ("chan","elliott","gann")}
    def add(name, d, kind, price, known):
        if d is None or kind not in ("top","bottom"):
            return
        d = day(d)
        if d not in axis:
            return
        i = axis[d]
        if not math.isfinite(float(price)):
            raise ValueError("non-finite turning point")
        if known and day(known) > day(payload["cutoff"]):
            raise ValueError("future confirmation")
        # For Chan right-group evidence is not a certified first confirmation.
        delay = axis[day(known)]-i if known and day(known) in axis else None
        result[name][i,kind] = (i,kind,float(price),delay)
    chan = payload.get("chan") or {}
    for fx in chan.get("fxs",[]):
        coord = fx.get("coordinate",{})
        d = coord.get("date")
        if d is None or day(d) not in axis:
            continue
        kind = fx["kind"]
        bar = bars[axis[day(d)]]
        add("chan", d, kind, bar["high" if kind=="top" else "low"], None)
    waves = [row for row in payload.get("elliott", []) if row.get("recognition_scope") != "coarse_geometry_only"]
    if waves:
        wave = waves[0]
        for p in wave["points"]:
            i = axis.get(day(p["date"]))
            if i is None:
                continue
            b = bars[i]
            price = p["price"]
            high = math.isclose(price,b["high"],rel_tol=1e-7)
            low = math.isclose(price,b["low"],rel_tol=1e-7)
            if high != low:
                add("elliott",p["date"],"top" if high else "bottom",price,p["confirmed_at"])
    swing = (payload.get("gann_trend_indicators") or {}).get("main")
    if swing is None:
        swing = gann_swing_indicator(bars,3)
    for p in swing["turns"]:
        add("gann",p["date"],p["kind"],p["price"],p["confirmed_at"])
    return {k:list(v.values()) for k,v in result.items()},swing


def assess_points(payload, metrics):
    bars=payload["bars"]
    lo=max(4,len(bars)-64)
    hi=len(bars)-4
    refs=[x for x in extrema(bars) if lo <= x[0] < hi]
    found,swing=points(payload)
    for name, candidates in found.items():
        p=[x for x in candidates if lo <= x[0] < hi]
        matches=match_points(p,refs)
        m=metrics[name]
        m.update({"point_predicted":len(p),"point_reference":len(refs),"point_matched":len(matches),
                  "point_time_abs_sum":sum(abs(a[0]-b[0]) for a,b in matches),
                  "point_price_relative_abs_sum":sum(abs(a[2]/b[2]-1) for a,b in matches),
                  "confirmation_delay_count":sum(a[3] is not None for a,b in matches),
                  "confirmation_delay_sum":sum(a[3] for a,b in matches if a[3] is not None)})
        chronological=sorted(matches,key=lambda pair:pair[1][0])
        intervals=[abs((b[0][0]-a[0][0])-(b[1][0]-a[1][0])) for a,b in zip(chronological,chronological[1:]) if a[1][1]!=b[1][1]]
        m.update({"cycle_interval_n":len(intervals),"cycle_interval_error_sum":sum(intervals)})
        m["observations"]+=1
    return swing


def direction_eval(metric, direction, bars, future, origin_close=None):
    if not future:
        return
    metric["direction_outcome_n"]+=1
    if direction not in (-1,1):
        metric["direction_abstained"]+=1
        return
    close=bars[-1]["close"] if origin_close is None else origin_close
    actual=sign(future[-1]["close"]-close)
    if not actual:
        metric["flat_outcomes"]+=1
        return
    baseline=sign(close-bars[-min(6,len(bars))]["close"])
    metric.update({"direction_n":1,"direction_correct":int(direction==actual),
                   "momentum_correct":int(baseline==actual),
                   "always_up_correct":int(actual==1)})


def target_eval(m, target, invalid, direction, bars, future, origin_close=None):
    if not future or not math.isfinite(target):
        return
    close=bars[-1]["close"] if origin_close is None else origin_close
    if direction*(target-close)<=0 or (invalid is not None and direction*(close-invalid)<=0):
        return
    ranges=[max(b["high"]-b["low"],abs(b["high"]-a["close"]),abs(b["low"]-a["close"])) for a,b in zip(bars[-15:-1],bars[-14:])]
    atr=sum(ranges)/len(ranges) if ranges else 0
    baseline=close+direction*atr
    extreme=max(b["high"] for b in future) if direction==1 else min(b["low"] for b in future)
    m.update({"target_n":1,"target_relative_abs_sum":abs(target-extreme)/close,
              "atr_target_relative_abs_sum":abs(baseline-extreme)/close,
              "target_hit":int(direction*(extreme-target)>=0),
              "atr_target_hit":int(direction*(extreme-baseline)>=0)})
    for b in future:
        hit=b["high"]>=target if direction==1 else b["low"]<=target
        stopped=invalid is not None and (b["low"]<=invalid if direction==1 else b["high"]>=invalid)
        if hit or stopped:
            m["target_same_bar_unknown" if hit and stopped else "target_before_invalid" if hit else "invalid_before_target"]+=1
            break
    else:
        m["target_neither"]+=1


def timing_eval(m, payload, all_daily, horizon=60):
    g=payload.get("gann")
    if not g:
        return
    # Use only the earliest still-future emitted date per axis. The comparison
    # gets the same tolerance and +5 sessions, with equal observable follow-up.
    dates=[day(b["date"]) for b in all_daily]
    cutoff=day(payload["cutoff"])
    origin=bisect_left(dates,cutoff)
    if origin>=len(dates) or dates[origin]!=cutoff:
        return
    ref={p[0] for p in extrema(all_daily)}
    for axis in ("calendar_date","session_date"):
        candidates=sorted({day(w[axis]) for w in g["time_windows"] if w.get(axis) and day(w[axis])>cutoff})
        if not candidates:
            continue
        i=bisect_left(dates,candidates[0])
        if i-2<=origin or i-origin>horizon or i+5+2+4>=len(dates):
            continue
        hit=any(abs(i-j)<=2 for j in ref)
        base=any(abs(i+5-j)<=2 for j in ref)
        error=min((abs(i-j) for j in ref if j>origin),default=None)
        m.update({f"{axis}_n":1,f"{axis}_hit":int(hit),f"{axis}_baseline_hit":int(base),f"{axis}_lead_sum":i-origin})
        if error is not None:
            m.update({f"{axis}_error_n":1,f"{axis}_error_sum":error})


def evaluate(payload, future, all_daily, metrics, labels=None, *, origin_close=None, target_path=None):
    bars=payload["bars"]
    if len(bars)<30:
        return False
    swing=assess_points(payload,metrics)
    close=bars[-1]["close"] if origin_close is None else origin_close
    target_path=future if target_path is None else target_path
    labels=labels or {}
    chan=payload.get("chan") or {}
    tail=chan.get("tail_state") or {}
    # These are explicit continuation proxies, not original buy/sell forecasts.
    cd={"up":1,"down":-1}.get(tail.get("pen_direction"),0) if tail.get("status")=="observed_pen_candidate" else 0
    gd={"up":1,"down":-1}.get(swing.get("direction"),0)
    ed=0
    waves = [row for row in payload.get("elliott", []) if row.get("recognition_scope") != "coarse_geometry_only"]
    moves=(chan.get("segment_decomposition") or {}).get("same_level",[])
    shapes={"chan":moves[-1]["kind"] if moves else None,
            "elliott":waves[0]["pattern"] if waves else None,
            "gann":swing.get("structural_break_direction") or swing.get("direction")}
    for name,shape in shapes.items():
        if shape:
            metrics[name]["shape_candidate_count"]+=1
        if name in labels:
            metrics[name].update({"shape_label_n":1,"shape_label_correct":int(shape in labels[name]),
                                  "shape_label_abstained":int(shape is None)})
    if waves:
        w=waves[0]
        if w.get("status")=="形成中" and w.get("targets"):
            target=float(w["targets"][0]["price"])
            ed=sign(target-w["points"][-1]["price"])
            target_eval(metrics["elliott"],target,w.get("invalidation"),ed,bars,target_path,close)
    for name,d in (("chan",cd),("elliott",ed),("gann",gd)):
        direction_eval(metrics[name],d,bars,future,close)
    # Explicit recent buy/sell candidates are a separate Chan prediction
    # score. The cutoff is when the candidate is observed, never its pivot date.
    recent=day(bars[-min(5,len(bars))]["date"])
    signals=[(day(p["dt"]),d) for key,d in (("buy_points",1),("sell_points",-1))
             for p in chan.get(key,[]) if recent<=day(p["dt"])<=day(payload["cutoff"])]
    latest=max((d for d,_ in signals),default=None)
    sides={s for d,s in signals if d==latest}
    signal=next(iter(sides)) if len(sides)==1 else 0
    signal_score=Counter()
    direction_eval(signal_score,signal,bars,future,close)
    metrics["chan"].update({"signal_"+k:v for k,v in signal_score.items()})
    if cd and ed and gd:
        # Paired on exactly the same observations; ties/abstentions counted.
        consensus=cd if cd==ed==gd else 0
        actual=sign(future[-1]["close"]-close) if future else 0
        if actual:
            m=metrics["consensus"]
            m.update({"paired_n":1,"chan_correct":int(cd==actual),"elliott_correct":int(ed==actual),
                      "gann_correct":int(gd==actual),"unanimous_n":int(bool(consensus)),
                      "unanimous_correct":int(consensus==actual),
                      "majority_correct":int(sign(cd+ed+gd)==actual),
                      "paired_momentum_correct":int(sign(close-bars[-min(6,len(bars))]["close"])==actual)})
            if consensus:
                for name,d in (("chan",cd),("elliott",ed),("gann",gd)):
                    m[f"unanimous_{name}_correct"]+=int(d==actual)
    g=payload.get("gann")
    if g and gd:
        side="upper" if gd==1 else "lower"
        targets=[x[side] for x in g["square_of_nine"] if x[side] is not None and gd*(x[side]-close)>0]
        if targets:
            target_eval(metrics["gann"],min(targets,key=lambda x:abs(x-close)),None,gd,bars,target_path,close)
    if payload["period"]=="day":
        timing_eval(metrics["gann"],payload,all_daily)
    return True


def rates(m):
    def ratio(n,d):
        return m.get(n,0)/m[d] if m.get(d,0) else None
    result=dict(m)
    for k,n,d in (
        ("point_precision","point_matched","point_predicted"),("point_recall","point_matched","point_reference"),
        ("mean_point_time_error_bars","point_time_abs_sum","point_matched"),
        ("control_precision","control_matches","control_predicted"),
        ("control_observed_precision","control_observed_matches","control_observed_predicted"),
        ("mean_control_tail_fraction","control_tail_sum","control_windows"),
        ("mean_reference_radius","radius_sum","observations"),
        ("mean_point_price_relative_error","point_price_relative_abs_sum","point_matched"),
        ("mean_confirm_delay_bars","confirmation_delay_sum","confirmation_delay_count"),
        ("mean_cycle_interval_error_bars","cycle_interval_error_sum","cycle_interval_n"),
        ("signal_direction_accuracy","signal_direction_correct","signal_direction_n"),("signal_direction_coverage","signal_direction_n","signal_direction_outcome_n"),
        ("direction_accuracy","direction_correct","direction_n"),("direction_coverage","direction_n","direction_outcome_n"),
        ("legacy_paired_new_accuracy","legacy_paired_new_correct","legacy_paired_n"),("legacy_paired_old_accuracy","legacy_paired_old_correct","legacy_paired_n"),
        ("equal_distance_baseline_rate","equal_distance_baseline_hit","equal_distance_baseline_n"),
        ("equal_distance_forecast_rate","equal_distance_forecast_hit","equal_distance_baseline_n"),
        ("time_hit_rate","time_hit","time_n"),("time_baseline_rate","time_baseline_hit","time_n"),
        ("mean_time_lead_bars","time_lead_sum","time_n"),("paired_left_accuracy","left_correct","paired_n"),("paired_right_accuracy","right_correct","paired_n"),("momentum_accuracy","momentum_correct","direction_n"),
        ("always_up_accuracy","always_up_correct","direction_n"),
        ("target_hit_rate","target_hit","target_n"),("atr_target_hit_rate","atr_target_hit","target_n"),
        ("mean_target_relative_error","target_relative_abs_sum","target_n"),
        ("mean_atr_target_relative_error","atr_target_relative_abs_sum","target_n"),
        ("shape_accuracy","shape_label_correct","shape_label_n"),
        ("calendar_hit_rate","calendar_date_hit","calendar_date_n"),
        ("calendar_baseline_rate","calendar_date_baseline_hit","calendar_date_n"),
        ("mean_calendar_error_sessions","calendar_date_error_sum","calendar_date_error_n"),
        ("mean_calendar_lead_sessions","calendar_date_lead_sum","calendar_date_n"),
        ("session_hit_rate","session_date_hit","session_date_n"),
        ("session_baseline_rate","session_date_baseline_hit","session_date_n"),
        ("mean_session_error_sessions","session_date_error_sum","session_date_error_n"),
        ("mean_session_lead_sessions","session_date_lead_sum","session_date_n"),
        ("majority_accuracy","majority_correct","paired_n"),("paired_chan_accuracy","chan_correct","paired_n"),
        ("paired_elliott_accuracy","elliott_correct","paired_n"),("paired_gann_accuracy","gann_correct","paired_n"),
        ("paired_momentum_accuracy","paired_momentum_correct","paired_n"),
        ("unanimous_accuracy","unanimous_correct","unanimous_n"),
        ("unanimous_coverage","unanimous_n","paired_n")):
        result[k]=ratio(n,d)
    total=m.get("point_predicted",0)+m.get("point_reference",0)
    result["point_f1"]=2*m.get("point_matched",0)/total if total else None
    return result


def counters():
    return defaultdict(Counter,{k:Counter() for k in ("chan","elliott","gann","consensus")})
