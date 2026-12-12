"""Ports of NexusHero/ElliotWaveAnalyzer 21173af (MIT):
VolumeGuidelineChecker, MomentumDivergenceChecker, FibConfluenceCalculator.
See licenses/nexushero-mit.txt. Missing volume and warmup stay indeterminate.
"""
from math import isfinite
from statistics import mean


def momentum_series(closes, period=14):
    """Wilder RSI, explicitly unavailable during warm-up."""
    out = [None] * len(closes)
    if len(closes) <= period:
        return out
    changes = [b-a for a,b in zip(closes, closes[1:])]
    gain = mean(max(d, 0) for d in changes[:period])
    loss = mean(max(-d, 0) for d in changes[:period])
    for i in range(period, len(closes)):
        if i > period:
            d = changes[i-1]
            gain = (gain*(period-1)+max(d,0))/period
            loss = (loss*(period-1)+max(-d,0))/period
        out[i] = 100-100/(1+gain/loss) if loss else (100.0 if gain else 50.0)
    return out


def market_guidelines(pattern, points, bars, rsi, indexes):
    """Use only the completed pattern's own legs, not subsequent candles."""
    motive = pattern in ("五浪推动", "失败五浪", "失败五浪候选")
    corrective = pattern in ("锯齿调整", "普通平台", "扩张平台", "顺势平台")
    if not ((motive and len(points)==6) or (corrective and len(points)==4)):
        return {}
    idx = [indexes[p["date"]] for p in points]
    def volume(a,b):
        vals = [bar.get("volume") for bar in bars[idx[a]+1:idx[b]+1]]
        if not vals or any(v is None or not isfinite(v) or v<0 for v in vals) or not any(vals):
            return None
        return sum(vals)
    vols = ({"3":volume(2,3),"5":volume(4,5)} if motive else
            {"A":volume(0,1),"B":volume(1,2),"C":volume(2,3)})
    passed = None if any(v is None for v in vols.values()) else (
        vols["3"]>vols["5"] if motive else vols["B"]<min(vols["A"],vols["C"]))
    a,b = (3,5) if motive else (1,3)
    first,last = rsi[idx[a]],rsi[idx[b]]
    up = points[1]["price"]>points[0]["price"]
    extends = points[b]["price"]>points[a]["price"] if up else points[b]["price"]<points[a]["price"]
    divergence = None if first is None or last is None or not extends else (last<first if up else last>first)
    def status(v):
        return "indeterminate" if v is None else "pass" if v else "fail"
    return {"volume":{"status":status(passed),"legs":vols},
            "momentum":{"status":status(divergence),"reference_rsi":first,"final_rsi":last,
                        "new_price_extreme":extends},
            "scope":"soft_guidelines"}


def fib_zones(legs, kind, project_from=None, tolerance_percent=1.0):
    """Upstream anchored greedy clustering. Linear-price projection."""
    if kind not in ("entry","target"):
        raise ValueError("未知斐波那契聚集区类型")
    ratios = (.382,.5,.618,.786) if kind=="entry" else (1.,1.272,1.618)
    levels = []
    for leg in legs:
        a,b = leg["start"],leg["end"]
        for ratio in ratios:
            price = b-(b-a)*ratio if kind=="entry" else project_from+(b-a)*ratio
            if price>0:
                levels.append({"price":price,"weight":leg["weight"],"label":leg["label"],"ratio":ratio})
    groups = []
    for level in sorted(levels,key=lambda x:x["price"]):
        if groups and abs(level["price"]-groups[-1][0]["price"])/groups[-1][0]["price"]*100<=tolerance_percent:
            groups[-1].append(level)
        else:
            groups.append([level])
    return sorted([{"low":g[0]["price"],"high":g[-1]["price"],"score":sum(x["weight"] for x in g),
                    "kind":kind,"scale":"linear","contributions":g} for g in groups],
                  key=lambda x:(-x["score"],x["low"]))


def scenario_zones(record):
    """Do not combine incompatible alternate counts; use only completed legs of this count."""
    points = record["points"]
    active = record["active_leg"]
    if active not in ("2","3","4","5","C"):
        return []
    if active in ("2","4"):
        pairs = [(0,1)] if active=="2" else [(2,3),(0,3)]
        kind = "entry"
    elif active=="3" or active=="C":
        pairs,kind = [(0,1)],"target"
    else:
        pairs,kind = [(0,1),(2,3),(0,3)],"target"
    legs = [{"start":points[a]["price"],"end":points[b]["price"],"weight":1,
             "label":points[a]["label"]+"–"+points[b]["label"]}
            for a,b in pairs if b<len(points)]
    return fib_zones(legs,kind,points[-1]["price"])[:8]


def triangle_volume_evidence(points, bars, indexes):
    """Triangle guideline: volume tends to contract leg by leg (A..E).

    Soft evidence only, in the same indeterminate-on-missing-data style
    as market_guidelines.  Pass requires a non-increasing leg-volume
    sequence whose last leg is strictly below the first.
    """
    if len(points) != 6:
        return {}
    idx = [indexes[p["date"]] for p in points]

    def volume(a, b):
        vals = [bar.get("volume") for bar in bars[idx[a] + 1:idx[b] + 1]]
        if not vals or any(v is None or not isfinite(v) or v < 0 for v in vals) or not any(vals):
            return None
        return sum(vals)

    legs = {label: volume(i, i + 1) for i, label in enumerate("ABCDE")}
    if any(v is None for v in legs.values()):
        status = "indeterminate"
    else:
        seq = [legs[label] for label in "ABCDE"]
        status = "pass" if all(a >= b for a, b in zip(seq, seq[1:])) and seq[-1] < seq[0] else "fail"
    return {"volume_decline": {"status": status, "legs": legs},
            "scope": "soft_guidelines"}
