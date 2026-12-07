"""Conditional same-security historical wave geometry projection."""
from functools import lru_cache
from math import ceil, exp, isfinite, log
from statistics import median

from app.indicators.elliott_grammar import projected_wave5_respects_wave3


def quantile(values, q):
    values=sorted(values)
    i=(len(values)-1)*q
    a=int(i)
    return values[a]+(values[min(a+1,len(values)-1)]-values[a])*(i-a)


def feature_reader(bars):
    @lru_cache(maxsize=None)
    def at(i):
        if i < 20:
            return None
        prior=bars[i-20:i+1]
        ranges=[max(b["high"]-b["low"],abs(b["high"]-a["close"]),
                    abs(b["low"]-a["close"]))/a["close"]
                for a,b in zip(prior,prior[1:]) if a["close"]>0]
        scale=median(ranges) if len(ranges)==20 else 0
        volumes=[b.get("volume") for b in prior[1:]]
        activity=None
        if all(v is not None and v>0 for v in volumes):
            activity=sum(volumes[-5:])/5/(sum(volumes)/20)
        return (scale,activity) if scale>0 else None
    return at


def family(pattern):
    if pattern in ("五浪推动","推动浪进行中"):
        return "impulse"
    if pattern in ("锯齿调整","锯齿 C 浪候选"):
        return "zigzag"
    if pattern in ("普通平台","扩张平台","平台 C 浪候选"):
        return "flat"
    return None


def history_samples(bars, pivots, features):
    from app.indicators.elliott import _shape
    groups={}
    last_end={}
    for end in range(4,len(pivots)+1):
        for n in (4,6):
            if end<n:
                continue
            path=pivots[end-n:end]
            if any(a.index>=b.index for a,b in zip(path,path[1:])):
                continue
            for shape in _shape(path,bars):
                kind=family(shape.name)
                if shape.developing or kind is None:
                    continue
                direction=1 if path[1].high else -1
                group=(kind,direction)
                if path[0].index < last_end.get(group,-1):
                    continue
                last_end[group]=path[-1].index
                confirmed=max(p.confirmed_at for p in path)
                for label,a,b in zip(shape.labels[1:],path,path[1:]):
                    context=features(a.index)
                    if context is None or a.price<=0 or b.price<=0:
                        continue
                    scale,activity=context
                    groups.setdefault((kind,direction,label),[]).append({
                        "confirmed":confirmed,"amplitude":abs(log(b.price/a.price))/scale,
                        "duration":b.index-a.index,"scale":scale,"activity":activity})
    return groups


def analogue_summary(samples, context, before, *, minimum=8, limit=24):
    eligible=[s for s in samples if s["confirmed"]<before]
    if context is None or len(eligible)<minimum:
        return None
    scale,activity=context
    def distance(s):
        value=abs(log(s["scale"]/scale))
        if activity is not None and s["activity"] is not None:
            value+=abs(log(s["activity"]/activity))
        return value
    selected=sorted(eligible,key=lambda s:(distance(s),-s["confirmed"]))[:limit]
    q=(.25,.5,.75)
    return {"sample_count":len(selected),"eligible_count":len(eligible),
            "amplitudes":[quantile([s["amplitude"] for s in selected],x)*scale for x in q],
            "durations":[quantile([s["duration"] for s in selected],x) for x in q],
            "relative_true_range":scale,"volume_activity":activity,
            "volume_matched_count":sum(activity is not None and s["activity"] is not None for s in selected)}


def project_stock_waves(bars, waves, post_bars=()):
    from app.indicators.elliott import confirmed_pivots
    if len(bars)<80 or not waves:
        return []
    bars=bars[-2520:]
    indexes={b["date"]:i for i,b in enumerate(bars)}
    features=feature_reader(bars)
    profiles={}
    result=[]
    for wave in waves:
        pts=wave.get("points") or []
        radius=wave.get("radius")
        kind=family(wave.get("pattern"))
        label=wave["method"].removeprefix("active_")
        if kind is None or radius not in (2,4,8,16) or label not in ("3","4","5","C"):
            continue
        if len(pts)<3 or any(p["date"] not in indexes for p in pts):
            continue
        start=indexes[pts[0]["date"]]
        anchor=indexes[pts[-1]["date"]]
        if radius not in profiles:
            profiles[radius]=history_samples(bars,confirmed_pivots(bars,radius),features)
        profile=profiles[radius]
        orientation=1 if pts[1]["price"]>pts[0]["price"] else -1
        summary=analogue_summary(profile.get((kind,orientation,label),[]),features(anchor),start)
        if summary is None:
            continue
        direction=1 if wave["direction"]=="up" else -1
        origin=pts[-1]["price"]
        amplitudes=summary.pop("amplitudes")
        durations=summary.pop("durations")
        elapsed=len(bars)-1-anchor
        logs=[log(origin)+direction*x for x in amplitudes]
        if any(not isfinite(x) or abs(x)>700 for x in logs):
            continue
        prices=[exp(x) for x in logs]
        path=[*bars[anchor+1:],*post_bars]
        close=wave["origin_close"]
        reached=(max([close,*[b["high"] for b in path]]) if direction>0 else
                 min([close,*[b["low"] for b in path]]))
        target=prices[1]
        valid=direction*(target-reached)>0
        boundary=wave.get("structural_boundary")
        if label=="4" and boundary is not None:
            valid &= orientation*(target-boundary)>0
        if label=="5":
            valid &= projected_wave5_respects_wave3([*[p["price"] for p in pts],target])
        lo=max(1,ceil(durations[0])-elapsed)
        hi=ceil(durations[-1])-elapsed
        result.append({"method":wave["method"],"anchor_date":wave["anchor_date"],
                       "direction":wave["direction"],"radius":radius,"family":kind,
                       "basis":"same_security_prior_price_geometry_analogues",
                       **summary,"target_range":sorted(prices),
                       "median_target":target if valid else None,
                       "remaining_bars":[lo,hi] if hi>=lo else None,
                       "elapsed_bars":elapsed,"invalidation":wave["invalidation"],
                       "reference_target":wave["targets"][0],
                       "status":"conditional" if valid else "median_already_reached_or_outside_rule",
                       "role_sample_counts":{role:sum(s["confirmed"]<start for s in profile.get((kind,orientation,role),[]))
                            for role in (("1","2","3","4","5") if kind=="impulse" else ("A","B","C"))}})
    return result
