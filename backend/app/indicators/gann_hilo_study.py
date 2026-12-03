"""Study 486, Open-Alpha-Lab 08970c36, MIT.
Krausz's later Gann HiLo Activator, separate from original W.D. Gann rules.
See licenses/open-alpha-lab-mit.txt.
"""
import numpy as np
import pandas as pd

def hilo_activator(bars: pd.DataFrame, period: int = 10):
    """The flipping Gann Hi-Lo Activator line and its regime over ``bars.index``.

    Returns ``(activator, regime)`` aligned Series. ``regime`` is +1 (long; activator = SMA of
    lows, a trailing stop below) or -1 (short; activator = SMA of highs, above). Both SMAs are
    **shifted one bar** so the line at bar ``t`` uses only highs/lows through ``t-1`` — the flip
    at ``t`` is therefore knowable on the close of ``t`` with no look-ahead. NaN during warm-up.
    """
    high = bars["high"].astype(float)
    low = bars["low"].astype(float)
    close = bars["close"].astype(float)
    sma_hi = high.rolling(period).mean().shift(1)
    sma_lo = low.rolling(period).mean().shift(1)

    n = len(bars)
    act = np.full(n, np.nan)
    reg = np.zeros(n, dtype=int)
    cl = close.to_numpy()
    shi = sma_hi.to_numpy()
    slo = sma_lo.to_numpy()
    regime = 1
    for t in range(n):
        if np.isnan(shi[t]) or np.isnan(slo[t]):
            reg[t] = 0
            continue
        # current activator under the standing regime
        if regime == 1:
            line = slo[t]
            if cl[t] < line:               # close below the long-stop -> flip short
                regime = -1
                line = shi[t]
        else:
            line = shi[t]
            if cl[t] > line:               # close above the short-stop -> flip long
                regime = +1
                line = slo[t]
        act[t] = line
        reg[t] = regime
    idx = bars.index
    return pd.Series(act, index=idx), pd.Series(reg, index=idx)

def hilo_holdout(bars,period=10,n_draws=1000,seed=486,cost_bps=2.0):
    """Exact shifted activator plus equal-count, same-horizon holdout placebo."""
    frame=pd.DataFrame(bars)
    if len(frame)<=period:
        return {"scope":"krausz_derived_daily","status":"insufficient_history","period":period,"horizons":[]}
    line,reg=hilo_activator(frame,period)
    state=reg.to_numpy()
    flips=np.flatnonzero((state[1:]==1)&(state[:-1]==-1))+1
    split=max(period*2,len(frame)*3//5)
    price=frame["close"].to_numpy(dtype=float)
    rng=np.random.default_rng(seed)
    results=[]
    for horizon in (5,10,20,60):
        valid=np.arange(split,len(frame)-1-horizon)
        selected=flips[(flips>=split)&(flips+1+horizon<len(frame))]
        k=len(selected)
        row={"horizon":horizon,"samples":k,"mean_return":None,"random_mean":None,"p_value":None,"win_rate":None}
        if k:
            returns=price[valid+1+horizon]/price[valid+1]-1-2*cost_bps/1e4
            observed=returns[selected-split]
            means=np.array([rng.choice(returns,size=k,replace=False).mean() for _ in range(n_draws)])
            avg=float(observed.mean())
            row.update(mean_return=avg,random_mean=float(means.mean()),win_rate=float((observed>0).mean()),
                       p_value=float((1+(means>=avg).sum())/(n_draws+1)),draws=n_draws)
        results.append(row)
    return {"scope":"krausz_derived_daily","status":"observed","period":period,
            "line":float(line.iloc[-1]),"direction":"up" if state[-1]==1 else "down",
            "holdout_start":bars[split]["date"] if split<len(bars) else None,
            "cost_bps":cost_bps,"horizons":results,
            "flip_up_dates":[bars[i]["date"] for i in flips[-12:]]}
