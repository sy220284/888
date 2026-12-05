"""Provisional same-side price extension and momentum exhaustion."""
from statistics import median


def compare_legs(bars, hist, previous_start, previous_end, active_start, direction, volumes):
    if len(bars)<35 or not (0<=previous_start<previous_end<active_start<len(bars)-1):
        return None
    field="high" if direction==1 else "low"
    extreme=(max if direction==1 else min)(b[field] for b in bars[active_start+1:])
    matches=[i for i in range(active_start+1,len(bars)) if bars[i][field]==extreme]
    if len(matches)!=1 or direction*(extreme-bars[previous_end][field])<=0:
        return None
    end=matches[0]
    def effort(a,b):
        values=[max(0,direction*float(v)) for v in hist[a+1:b+1]]
        return (sum(values)/len(values),max(values)) if values else (0,0)
    old=effort(previous_start,previous_end)
    new=effort(active_start,end)
    if min(old)<=0 or new[0]>=old[0] or new[1]>=old[1]:
        return None
    tail=bars[-21:]
    tr=median([max(b["high"]-b["low"],abs(b["high"]-a["close"]),
                   abs(b["low"]-a["close"])) for a,b in zip(tail,tail[1:])])
    if tr<=0:
        return None
    retreat=direction*(extreme-bars[-1]["close"])/tr
    def activity(a,b):
        x=volumes[a+1:b+1]
        return sum(x)/len(x) if x and all(v is not None and v>0 for v in x) else None
    before,after=activity(previous_start,previous_end),activity(active_start,end)
    return {"status":"strengthening" if retreat>=.5 else "watch",
            "direction":"down" if direction==1 else "up",
            "anchor_date":str(bars[end]["dt"]),"observed_at":str(bars[-1]["dt"]),
            "invalidation":extreme,"macd_rate_ratio":new[0]/old[0],
            "macd_peak_ratio":new[1]/old[1],"retreat_in_true_range":retreat,
            "volume_ratio":after/before if before and after is not None else None,
            "scope":"provisional_same_side_pen_exhaustion"}


def early_warning(inputs, result, volumes):
    pens=result.bis
    if len(pens)<3 or len(volumes)!=len(inputs):
        return None
    active,previous=pens[-1],pens[-3]
    if active.direction!=previous.direction:
        return None
    def endpoint(pen, start):
        index=pen.start_index if start else pen.end_index
        value=pen.start_value if start else pen.end_value
        field=("low" if pen.direction=="up" else "high") if start else ("high" if pen.direction=="up" else "low")
        matches=[i for i in result.new_bars[index].elements if inputs[i][field]==value]
        return matches[0] if len(matches)==1 else None
    a,b,c=endpoint(previous,True),endpoint(previous,False),endpoint(active,True)
    if None in (a,b,c):
        return None
    return compare_legs(inputs,result.hist,a,b,c,1 if active.direction=="up" else -1,volumes)
