"""Additive recognition diagnostics, independent of production rules."""
from collections import Counter
from statistics import median

from app.services.theory_benchmark_metrics import extrema, match_points, points


def adaptive_radius(bars):
    """Recent relative true range rank against the same security's history."""
    tail = bars[-121:]
    ranges = [max(b["high"]-b["low"], abs(b["high"]-a["close"]),
                  abs(b["low"]-a["close"]))/a["close"]
              for a,b in zip(tail,tail[1:]) if a["close"] > 0]
    if len(ranges) < 60:
        return 4
    current = median(ranges[-20:])
    historical = ranges[:-20]
    rank = (sum(x < current for x in historical)
            + .5 * sum(x == current for x in historical))/len(historical)
    return max(2, min(8, round(8 - 6*rank)))


def local_regime(bars):
    """Trailing 60-bar signed path efficiency, observed prices only."""
    closes = [float(b["close"]) for b in bars[-61:]]
    if len(closes) < 61:
        return "unknown"
    travel = sum(abs(b-a) for a,b in zip(closes,closes[1:]))
    efficiency = (closes[-1]-closes[0])/travel if travel else 0
    return "up" if efficiency >= .30 else "down" if efficiency <= -.30 else "range"


def instrument_group(source):
    # Archive manifest lacks complete asset types; classify known indices only.
    if source in {"SH000001","SH000300","SH000016","SH000905","SH000852",
                  "SZ399001","SZ399006","SZ399005"}:
        return "known_index"
    return "bj_archive" if source.startswith("BJ") else "other_archive"


def match_count(pred, refs, tolerance=2):
    """Maximum cardinality for sorted same-kind points."""
    i=j=n=0
    while i < len(pred) and j < len(refs):
        if pred[i] < refs[j]-tolerance:
            i+=1
        elif refs[j] < pred[i]-tolerance:
            j+=1
        else:
            i+=1
            j+=1
            n+=1
    return n


def circular_control(predicted, reference, lo, hi):
    """Enumerate every nonzero shared circular shift within the scoring band.
    Preserve point count, kind and circular spacing; report per-window tails,
    not an IID p-value for overlapping observations.
    """
    width=hi-lo
    if width < 2 or not predicted or not reference:
        return {}
    groups=[([p[0] for p in predicted if p[1]==kind],
             sorted(p[0] for p in reference if p[1]==kind))
            for kind in ("top","bottom")]
    def score(shift):
        return sum(match_count(sorted(lo+(i-lo+shift)%width for i in pred), refs)
                   for pred,refs in groups)
    actual=score(0)
    controls=[score(shift) for shift in range(1,width)]
    ge=sum(value>=actual for value in controls)
    return {"control_trials":len(controls),"control_matches":sum(controls),
            "control_predicted":len(predicted)*len(controls),
            "control_observed_matches":actual,"control_observed_predicted":len(predicted),
            "control_ge_trials":ge,"control_windows":1,
            "control_tail_sum":(1+ge)/width}


def recognition_diagnostics(payload):
    bars=payload["bars"]
    lo=max(8,len(bars)-64)
    hi=len(bars)-8
    if hi<=lo:
        return {}
    radius=adaptive_radius(bars)
    found,_=points(payload)
    result={}
    # Only local window + context is needed for extrema.
    offset=max(0,lo-8)
    for label,r in (("fixed_common",4),("adaptive",radius)):
        refs=[(i+offset,k,v) for i,k,v in extrema(bars[offset:],r) if lo<=i+offset<hi]
        for name,candidates in found.items():
            pred=[p for p in candidates if lo<=p[0]<hi]
            pairs=match_points(pred,refs)
            metric=Counter(observations=1,point_predicted=len(pred),point_reference=len(refs),
                           point_matched=len(pairs),point_time_abs_sum=sum(abs(a[0]-b[0]) for a,b in pairs),
                           point_price_relative_abs_sum=sum(abs(a[2]/b[2]-1) for a,b in pairs),
                           confirmation_delay_count=sum(a[3] is not None for a,b in pairs),
                           confirmation_delay_sum=sum(a[3] for a,b in pairs if a[3] is not None),
                           radius_sum=r)
            if label=="fixed_common":
                metric.update(circular_control(pred,refs,lo,hi))
            result[label+"_"+name]=metric
    return result
