"""Study 486, Open-Alpha-Lab 08970c36, MIT.
Krausz's later Gann HiLo Activator, separate from original W.D. Gann rules.
See licenses/open-alpha-lab-mit.txt.
"""
from functools import lru_cache

import numpy as np
import pandas as pd

from app.indicators.theory_compute import hilo_state


def hilo_activator(bars: pd.DataFrame, period: int = 10):
    """The flipping Gann Hi-Lo Activator line and its regime over ``bars.index``.

    Returns ``(activator, regime)`` aligned Series. ``regime`` is +1 (long; activator = SMA of
    lows, a trailing stop below) or -1 (short; activator = SMA of highs, above). Both SMAs are
    **shifted one bar** so the line at bar ``t`` uses only highs/lows through ``t-1`` — the flip
    at ``t`` is therefore knowable on the close of ``t`` with no look-ahead. Warm-up has
    NaN activator and regime 0 (unknown), not a short signal.
    """
    high = bars["high"].astype(float)
    low = bars["low"].astype(float)
    close = bars["close"].astype(float)
    valid_range = np.isfinite(high) & np.isfinite(low) & (low > 0) & (high >= low)
    high, low = high.where(valid_range), low.where(valid_range)
    visible_close = np.isfinite(close) & (close > 0)
    close = close.where(visible_close)
    sma_hi = high.rolling(period).mean().shift(1)
    sma_lo = low.rolling(period).mean().shift(1)

    act, reg = hilo_state(close.to_numpy(), sma_hi.to_numpy(), sma_lo.to_numpy())
    idx = bars.index
    # The low-level transition cannot flip on NaN; mask its inherited output
    # so an unavailable close is not reported as a newly observed direction.
    return pd.Series(act, index=idx).where(visible_close), pd.Series(reg, index=idx).where(visible_close,0)

def _draw_indices(rng, population, count, draws):
    # Sampling an integer population uses precisely the same Generator
    # choice algorithm as sampling the corresponding return array.
    indices = np.empty((draws, count), dtype=np.intp)
    for i in range(draws):
        indices[i] = rng.choice(population, size=count, replace=False)
    indices.setflags(write=False)
    return indices


@lru_cache(maxsize=64)
def _sampling_plan(seed, draws, shapes):
    """Deterministic, data-independent placebo indices shared by securities."""
    rng = np.random.default_rng(seed)
    return tuple(_draw_indices(rng, n, k, draws) for n, k in shapes)


def _placebo_means(returns, count, draws, rng, indices=None):
    if indices is not None:
        return returns[indices].mean(axis=1)
    # Bound temporary matrices for unusual research-sized requests. Maintain
    # the exact per-draw RNG sequence and the original row-wise mean.
    batch = max(1, min(draws, 65_536 // count))
    means = np.empty(draws)
    for offset in range(0, draws, batch):
        size = min(batch, draws-offset)
        means[offset:offset+size] = returns[_draw_indices(rng, len(returns), count, size)].mean(axis=1)
    return means


def hilo_holdout(bars,period=10,n_draws=1000,seed=486,cost_bps=2.0):
    """Exact shifted activator plus equal-count, same-horizon holdout placebo."""
    frame=pd.DataFrame(bars)
    if period < 1 or n_draws < 1:
        raise ValueError("HiLo 周期和对照抽样次数须为正数")
    if len(frame)<=period:
        return {"scope":"krausz_derived_daily","status":"insufficient_history","period":period,
                "direction":None,"line":None,"horizons":[]}
    line,reg=hilo_activator(frame,period)
    state=reg.to_numpy()
    flips=np.flatnonzero((state[1:]==1)&(state[:-1]==-1))+1
    split=max(period*2,len(frame)*3//5)
    price=frame["close"].to_numpy(dtype=float)
    horizons=[]
    for horizon in (5,10,20,60):
        valid=np.arange(split,len(frame)-1-horizon)
        valid=valid[np.isfinite(price[valid+1]) & np.isfinite(price[valid+1+horizon])
                    & (price[valid+1]>0) & (price[valid+1+horizon]>0)]
        selected=np.intersect1d(valid,flips,assume_unique=True)
        horizons.append((horizon, valid, selected))
    shapes = tuple((len(valid), len(selected)) for _, valid, selected in horizons if len(selected))
    rng = np.random.default_rng(seed)
    # Max 32 MiB of index matrices across the bounded plan cache on a
    # 64-bit runtime. Only reuse plans for immutable integer seeds.
    plan = (iter(_sampling_plan(int(seed), n_draws, shapes))
            if isinstance(seed, (int, np.integer)) and sum(k for _, k in shapes)*n_draws <= 65_536
            else None)
    results=[]
    for horizon, valid, selected in horizons:
        k=len(selected)
        row={"horizon":horizon,"samples":k,"mean_return":None,"random_mean":None,"p_value":None,"win_rate":None}
        if k:
            returns=price[valid+1+horizon]/price[valid+1]-1-2*cost_bps/1e4
            observed=returns[np.searchsorted(valid,selected)]
            means=_placebo_means(returns,k,n_draws,rng,next(plan) if plan is not None else None)
            avg=float(observed.mean())
            row.update(mean_return=avg,random_mean=float(means.mean()),win_rate=float((observed>0).mean()),
                       p_value=float((1+(means>=avg).sum())/(n_draws+1)),draws=n_draws)
        results.append(row)
    latest_line=float(line.iloc[-1])
    latest_direction={1:"up",-1:"down"}.get(int(state[-1])) if np.isfinite(latest_line) else None
    return {"scope":"krausz_derived_daily","status":"observed" if latest_direction else "unknown_latest","period":period,
            "line":latest_line if latest_direction else None,"direction":latest_direction,
            "holdout_start":bars[split]["date"] if split<len(bars) else None,
            "cost_bps":cost_bps,"horizons":results,
            "flip_up_dates":[bars[i]["date"] for i in flips[-12:]]}
