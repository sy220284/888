"""Independent layered recognition and conditional forecast evaluation.

Keep legacy scores alongside new evidence methods. All target tests use the
frozen cutoff and actual subsequent daily path; no candidate is selected by
its future performance. Recognition reference extrema are operational
diagnostics, not expert annotations of original theory rules.
"""
from bisect import bisect_left
from collections import Counter
from math import isclose

from app.indicators.gann import gann_swing_indicator
from app.services.theory_admission import analysis_is_evaluable
from app.services.theory_benchmark_metrics import (
    day,
    direction_eval,
    extrema,
    match_points,
    sign,
    target_eval,
)


def assess_layers(payload, metrics):
    bars=payload["bars"]
    axis={day(b["date"]):i for i,b in enumerate(bars)}
    chan=payload.get("chan") or {}
    layers={}
    def add(name, when, price, known=None, kind=None):
        if when is None or day(when) not in axis:
            return
        i=axis[day(when)]
        b=bars[i]
        high=isclose(float(price),b["high"],rel_tol=1e-7)
        low=isclose(float(price),b["low"],rel_tol=1e-7)
        if kind is None:
            if high==low:
                return
            kind="top" if high else "bottom"
        elif not (high if kind=="top" else low):
            return
        delay=axis[day(known)]-i if known and day(known) in axis else None
        if (known and day(known)>day(payload["cutoff"])) or (delay is not None and delay<0):
            raise ValueError("future or negative confirmation")
        layers.setdefault(name,{})[i,kind]=(i,kind,float(price),delay)
    for pen in chan.get("bis",[]):
        for end in ("start","end"):
            coord=pen.get(end+"_coordinate") or {}
            add("layer_chan_pen",coord.get("date"),pen[end])
    for segment in chan.get("xds",[]):
        if segment.get("complete"):
            for end in ("start","end"):
                when,price=segment[end]
                add("layer_chan_segment",when,price)
    for level in (chan.get("f1") or {}).get("levels",[]):
        for move in level["movements"]:
            for end in ("start","end"):
                add("layer_chan_"+level["level"],move.get(end+"_dt"),move[end+"_price"],move.get("confirmed_dt"))
    gs=payload.get("gann_trend_indicators") or {n:gann_swing_indicator(bars,d) for n,d in (("minor",1),("main",3))}
    for name,row in gs.items():
        for p in row["turns"]:
            add("layer_gann_"+name,p["date"],p["price"],p["confirmed_at"],p["kind"])
    forecast=payload.get("forecast") or {}
    wave=(forecast.get("elliott") or [None])[0]
    if wave:
        for p in wave["points"]:
            add("layer_elliott_active",p["date"],p["price"],p["confirmed_at"])
    expected={"layer_chan_pen":4,"layer_chan_segment":8,"layer_chan_L1":16,
              "layer_gann_minor":2,"layer_gann_main":4,"layer_elliott_active":4}
    expected.update({name:16 for name in layers if name.startswith("layer_chan_L")})
    for name,radius in expected.items():
        low=max(radius,len(bars)-64)
        high=len(bars)-radius
        ref=[p for p in extrema(bars,radius) if low<=p[0]<high]
        p=[v for v in layers.get(name,{}).values() if low<=v[0]<high]
        pairs=match_points(p,ref)
        m=metrics[name]
        m.update({"observations":1,"point_predicted":len(p),"point_reference":len(ref),"point_matched":len(pairs),
                  "point_time_abs_sum":sum(abs(a[0]-b[0]) for a,b in pairs),
                  "point_price_relative_abs_sum":sum(abs(a[2]/b[2]-1) for a,b in pairs),
                  "confirmation_delay_count":sum(a[3] is not None for a,b in pairs),
                  "confirmation_delay_sum":sum(a[3] for a,b in pairs if a[3] is not None)})


def evaluate_wave_duration(item, future, metric, *, history):
    """Evaluate the first future radius-2 extreme using observed left context."""
    if not item or not (window := item.get("duration_reference")):
        return
    direction = item["direction"]
    low, high = window["min_remaining_bars"], window["max_remaining_bars"]
    # Equal-width immediate baseline. Do not score incomplete predicted windows.
    if low < 1 or high < low or len(future) < high + 2 or len(history) < 2:
        metric["window_outcome_unavailable"] += 1
        return
    kind = "top" if direction == "up" else "bottom"
    prefix = list(history[-2:])
    # Historical neighbors allow day/period 1 and 2 to be extrema.
    # Ignore extrema beyond the scored window; the last two bars are
    # confirmation context, not additional eligible outcomes.
    expected = next((i-len(prefix)+1 for i, k, _ in extrema([*prefix, *future[:high+2]], 2)
                     if k == kind and len(prefix) <= i < len(prefix)+high), None)
    metric["window_eligible"] += 1
    metric["window_reference"] += int(expected is not None)
    metric["window_hit"] += int(expected is not None and low <= expected <= high)
    metric["window_baseline_hit"] += int(expected is not None and expected <= high-low+1)


def evaluate_wave_invalidation(item, path, metric):
    """Audit an engineering boundary on actual future OHLC; ties stay unordered."""
    if not item or item.get("invalidation") is None or not path:
        return
    metric["eligible"] += 1
    rising = item["direction"] == "up"
    level = item["invalidation"]
    target = next(iter(item.get("targets", ())), None)
    first = None
    triggered = False
    for bar in path:
        stop = bar["low"] <= level if rising else bar["high"] >= level
        hit = target is not None and (bar["high"] >= target if rising else bar["low"] <= target)
        triggered |= stop
        if first is None and (stop or hit):
            first = "same_bar_unknown" if stop and hit else "invalidation_first" if stop else "target_first"
    metric["triggered"] += int(triggered)
    metric[first or "neither"] += 1


def evaluate_forward(payload, future, target_path, all_daily, metrics, origin_close, seen_windows):
    forecast=payload.get("forecast")
    if not analysis_is_evaluable(payload) or not forecast:
        return
    assess_layers(payload,metrics)
    chan=payload.get("chan") or {}
    review=(chan.get("f1") or {}).get("origin_review")
    if review:
        m=metrics["research_chan_origins"]
        m["observations"]+=1
        m["common_conditional_closed"]+=int(bool(review.get("consensus_levels")))
    if forecast.get("status")!="available":
        for theory in ("chan","elliott","gann"):
            direction_eval(metrics["forecast_"+theory],0,payload["bars"],future,origin_close)
        return
    bars=payload["bars"]
    if not isclose(forecast["origin_close"],origin_close,rel_tol=1e-7):
        raise ValueError("forecast origin does not match observed close")
    def score(name,item):
        m=metrics[name]
        d={"up":1,"down":-1}.get(item["direction"],0) if item else 0
        direction_eval(m,d,bars,future,origin_close)
        if item and item["targets"] and target_path:
            target=item["targets"][0]
            before=m["target_n"]
            target_eval(m,target,item["invalidation"],d,bars,target_path,origin_close)
            if m["target_n"]>before:
                distance=abs(target-origin_close)
                momentum=sign(origin_close-bars[-min(6,len(bars))]["close"])
                if momentum:
                    level=origin_close+momentum*distance
                    hit=any((b["high"]>=level if momentum==1 else b["low"]<=level) for b in target_path)
                    m.update({"equal_distance_baseline_n":1,"equal_distance_baseline_hit":int(hit),
                              "equal_distance_forecast_hit":int(any((b["high"]>=target if d==1 else b["low"]<=target) for b in target_path))})
        return d
    selected=forecast["selected"]
    warning=chan.get("early_warning")
    early_direction={"up":1,"down":-1}.get(warning["direction"],0) if warning and warning["status"]=="strengthening" else 0
    direction_eval(metrics["research_chan_early_warning"],early_direction,bars,future,origin_close)
    evaluate_wave_duration(selected["elliott"], future, metrics["research_elliott_duration"], history=bars)
    evaluate_wave_invalidation(selected["elliott"], target_path, metrics["research_elliott_invalidation"])
    ds={name:score("forecast_"+name,selected[name]) for name in ("chan","elliott","gann")}
    for path in forecast.get("joint_paths",[])[:1]:
        if path["status"]=="conditional_confluence":
            score("joint_price_time",selected["elliott"])
    # Compare alternatives by deterministic per-method priority, without
    # cherry-picking among future outcomes. Preserve separate denominators.
    for theory in ("chan","elliott","gann"):
        methods={}
        for item in forecast[theory]:
            methods.setdefault(item["method"],item)
        for method,item in methods.items():
            score("method_"+theory+"_"+method,item)
    # Same hypothesis, horizon and invalidation; only target calibration changes.
    seen_profiles=set()
    for profile in forecast.get("stock_wave_projections", []):
        key=profile["method"]
        if key in seen_profiles:
            continue
        seen_profiles.add(key)
        metric=metrics["research_stock_"+key]
        metric["profile_n"]+=1
        target=profile["median_target"]
        if target is None or not target_path:
            continue
        direction=1 if profile["direction"]=="up" else -1
        before=Counter()
        after=Counter()
        target_eval(before,profile["reference_target"],profile["invalidation"],direction,bars,target_path,origin_close)
        target_eval(after,target,profile["invalidation"],direction,bars,target_path,origin_close)
        if before["target_n"] and after["target_n"]:
            metric["paired_target_n"]+=1
            metric["reference_error_sum"]+=before["target_relative_abs_sum"]
            metric["stock_error_sum"]+=after["target_relative_abs_sum"]
            metric["reference_target_first"]+=before["target_before_invalid"]
            metric["stock_target_first"]+=after["target_before_invalid"]
            metric["reference_same_bar"]+=before["target_same_bar_unknown"]
            metric["stock_same_bar"]+=after["target_same_bar_unknown"]
    gd=ds["gann"]
    if gd:
        for item in forecast["gann_geometry"]:
            if item["direction"]==("up" if gd==1 else "down"):
                score("method_gann_"+item["method"],item)
    if future:
        # Paired comparison on exactly the same observed outcomes.
        chan=payload.get("chan") or {}
        tail=chan.get("tail_state") or {}
        legacy_chan={"up":1,"down":-1}.get(tail.get("pen_direction"),0) if tail.get("status")=="observed_pen_candidate" else 0
        legacy_wave=0
        old_waves=payload.get("elliott") or []
        if old_waves and old_waves[0].get("status")=="形成中" and old_waves[0].get("targets"):
            legacy_wave=sign(float(old_waves[0]["targets"][0]["price"])-old_waves[0]["points"][-1]["price"])
        old_gann=(payload.get("gann_trend_indicators") or {}).get("main") or gann_swing_indicator(bars,3)
        legacy={"chan":legacy_chan,"elliott":legacy_wave,"gann":{"up":1,"down":-1}.get(old_gann.get("direction"),0)}
        actual=sign(future[-1]["close"]-origin_close)
        if actual:
            for name,d in ds.items():
                if d and legacy[name]:
                    m=metrics["forecast_"+name]
                    m.update({"legacy_paired_n":1,"legacy_paired_new_correct":int(d==actual),"legacy_paired_old_correct":int(legacy[name]==actual)})
        active=[d for d in ds.values() if d]
        actual=sign(future[-1]["close"]-origin_close)
        if actual:
            joint=metrics["forecast_joint"]
            joint["direction_outcome_n"]+=1
            if len(active)==3:
                joint.update({"paired_n":1,"majority_correct":int(sign(sum(active))==actual),
                              **{name+"_correct":int(d==actual) for name,d in ds.items()},
                              "paired_momentum_correct":int(sign(origin_close-bars[-min(6,len(bars))]["close"])==actual),
                              "unanimous_n":int(len(set(active))==1),
                              "unanimous_correct":int(len(set(active))==1 and active[0]==actual)})
            # Separately score partial agreement, never mix denominators.
            for left,right in (("chan","elliott"),("chan","gann"),("elliott","gann")):
                if ds[left] and ds[right]:
                    m=metrics["agreement_"+left+"_"+right]
                    m.update({"paired_n":1,"left_correct":int(ds[left]==actual),"right_correct":int(ds[right]==actual),
                              "unanimous_n":int(ds[left]==ds[right]),
                              "unanimous_correct":int(ds[left]==ds[right]==actual)})
    if payload["period"]!="day" or not all_daily:
        return
    dates=[day(b["date"]) for b in all_daily]
    cutoff=day(payload["cutoff"])
    origin=bisect_left(dates,cutoff)
    if origin>=len(dates) or dates[origin]!=cutoff:
        return
    reference={p[0] for p in extrema(all_daily)}
    # One earliest eligible forecast per family/axis; dedupe repeated
    # anchor+target across observation cutoffs and report actual lead.
    picked=set()
    for item in forecast["gann_time"]:
        method,axis=item["method"],item["axis"]
        profile=item.get("anchor_profile","pivot")
        group=(profile,method,axis)
        key=(profile,method,axis,item["anchor_date"],item["date"])
        if group in picked or key in seen_windows:
            continue
        target=day(item["date"])
        i=bisect_left(dates,target)
        if i-2<=origin or i-origin>60 or i+5+2+4>=len(dates):
            continue
        if axis=="session_date" and dates[i]!=target:
            continue
        picked.add(group)
        seen_windows.add(key)
        hit=any(abs(i-p)<=2 for p in reference)
        baseline=any(abs(i+5-p)<=2 for p in reference)
        m=metrics["time_gann_"+profile+"_"+method+"_"+axis]
        m.update({"time_n":1,"time_hit":int(hit),"time_baseline_hit":int(baseline),
                  "time_both":int(hit and baseline),"time_forecast_only":int(hit and not baseline),
                  "time_baseline_only":int(baseline and not hit),"time_lead_sum":i-origin})
