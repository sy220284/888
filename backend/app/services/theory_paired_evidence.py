"""Paired study layer. It neither calibrates candidate scores nor changes output."""
from collections import defaultdict
from datetime import date
from math import fsum
from random import Random
from statistics import mean

from app.backtest.stats_v2 import bh_fdr_qvalues

MIN_EVENTS = 30
MIN_BLOCKS = 12
DRAWS = 4096


def evidence_pairs(forecast, future, cutoff, session_axis, seen):
    """Fixed-horizon Gann ablation, using exactly the same structure observations.

    Baseline follows all admitted structure-method observations in the study.
    The challenger follows the same direction only if a prospective Gann time
    window is 1–2 sessions ahead. An abstention scores zero, so filtering out
    observations cannot silently shrink the denominator.
    """
    day = cutoff.isoformat()
    if forecast.get("status") != "available" or forecast.get("observed_at") != day:
        return ()
    origin = session_axis[cutoff]
    if len(future) < 5 or [session_axis[b["date"]] for b in future[:5]] != list(range(origin+1, origin+6)):
        return ()
    pnl = future[4]["close"] - forecast["origin_close"]
    near = False
    for window in forecast.get("gann_time", ()):
        if window["axis"] != "session_date":
            continue
        if not window.get("evidence_known_at") or window["evidence_known_at"][:10] > day:
            continue
        target = session_axis.get(date.fromisoformat(window["date"][:10]))
        near |= target is not None and 0 < target-origin <= 2
    rows = []
    for theory in ("chan", "elliott"):
        item = (forecast.get("selected") or {}).get(theory)
        if (not item or item.get("observed_at") != day or not item.get("evidence_known_at")
                or item["evidence_known_at"][:10] > day):
            continue
        if theory == "chan" and not item["scope"].startswith("conditional_f1_"):
            continue
        if theory == "elliott" and item["scope"] != "active_conditional":
            continue
        direction = item.get("direction")
        if direction not in ("up","down"):
            continue
        identity = ("gann_ab", theory, item["method"], direction, item["anchor_date"])
        if identity in seen:
            continue
        seen.add(identity)
        signed = pnl if direction=="up" else -pnl
        baseline = int(signed > 0) - int(signed < 0)
        rows.append({"family": theory, "session": origin, "date": day,
                     "identity": list(identity), "a": baseline, "b": baseline if near else 0,
                     "gann_window": near})
    return rows


def _paired_test(rows, block_size, seed):
    blocks = defaultdict(list)
    for row in rows:
        blocks[row["session"] // block_size].append(row["b"] - row["a"])
    by_block = [values for _, values in sorted(blocks.items())]
    count = len(rows)
    report = {"events": count, "blocks": len(by_block), "block_sessions": block_size,
              "mean_delta": mean(r["b"]-r["a"] for r in rows) if rows else None,
              "p_value": None, "q_value": None, "interval_95": None,
              "status": "insufficient", "gann_coverage": sum(r["gann_window"] for r in rows)}
    informative = sum(any(v != 0 for v in block) for block in by_block)
    if count < MIN_EVENTS or len(by_block) < MIN_BLOCKS or informative < MIN_BLOCKS:
        return report
    # Hold market-date groups together across symbols. Consecutive sessions
    # are a block so overlapping h5 returns are not permuted individually.
    rng=Random(seed)
    aggregates=[(fsum(block),len(block)) for block in by_block]
    observed=abs(fsum(x for x,_ in aggregates))
    tails=0
    bootstrap=[]
    for _ in range(DRAWS):
        tails += abs(fsum(total if rng.getrandbits(1) else -total for total,_ in aggregates)) >= observed
        draw = rng.choices(aggregates, k=len(aggregates))
        bootstrap.append(fsum(total for total,_ in draw)/sum(n for _,n in draw))
    bootstrap.sort()
    report.update(p_value=(tails+1)/(DRAWS+1), interval_95=[bootstrap[int(.025*DRAWS)],bootstrap[int(.975*DRAWS)]],
                  status="exploratory_block_test")
    return report


def summarize_evidence_pairs(rows):
    """One predeclared family across theories, periods and sensitivity blocks.

    Block tests assume approximately exchangeable blocks. Dependence between
    tested cells is unspecified, so multiply BH by the BY harmonic factor.
    """
    cells = defaultdict(list)
    used = set()
    for row in rows:
        identity = (row["symbol"], *row["identity"])
        if identity in used:
            raise ValueError("同一真实信号重复进入研究对照")
        used.add(identity)
        cells[(row["segment"], row["family"])].append(row)
    result = {}
    for segment in ("tuning","holdout"):
        for family in ("chan","elliott"):
            for block in (20,40):
                name = f"{segment}/{family}/{block}"
                result[name] = _paired_test(cells[(segment,family)],block,447+block)
    pvalues=[row["p_value"] for row in result.values()]
    m=sum(v is not None for v in pvalues)
    harmonic=fsum(1/j for j in range(1,m+1))
    for cell,q in zip(result.values(),bh_fdr_qvalues(pvalues),strict=True):
        cell["q_value"]=None if q is None else min(1., q*harmonic)
    return result
