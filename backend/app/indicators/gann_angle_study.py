"""Imported Open-Alpha-Lab Study 447 at 08970c36, MIT.
See licenses/open-alpha-lab-mit.txt. Callers must supply a slope frozen
before the evaluation interval. The anchor uses the pivot low, correcting
the upstream close/low discrepancy. Backtest is a close-to-close model.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

ANN = 252.0
PIVOT_WIN = 21          # window (centred) defining a confirmed swing low (~1 month)


# --------------------------------------------------------------------------- #
# Pivots and the 1x1 line
# --------------------------------------------------------------------------- #
def confirmed_pivot_lows(low: pd.Series, win: int = PIVOT_WIN) -> pd.Series:
    """Boolean series: True on bars that are a centred-window swing low.

    A bar ``i`` is a pivot low if ``low[i]`` is the minimum of ``low[i-h : i+h+1]`` with
    ``h = win//2``. Such a pivot is only *confirmable* h bars after it prints; callers
    must lag its use by h bars (see :func:`gann_regime`). No look-ahead leaks here — this
    just marks where the pivots are.
    """
    h = win // 2
    lv = low.to_numpy(dtype=float)
    n = lv.size
    is_piv = np.zeros(n, dtype=bool)
    if n >= 2*h+1:
        windows = np.lib.stride_tricks.sliding_window_view(lv, 2*h+1)
        is_piv[h:n-h if h else n] = lv[h:n-h if h else n] == windows.min(axis=1)
    return pd.Series(is_piv, index=low.index)


def daily_slope(bars: pd.DataFrame) -> float:
    """The fixed 1x1 slope: a **price increment per bar** (arithmetic, the chart 1x1).

    A Gann 1x1 line is the literal 45-degree line a charting package draws — it rises a
    fixed *price* amount each *bar*. We calibrate "one price unit per one time unit" to the
    instrument's own scale as the full price range divided by the number of bars
    (rise-over-run of the whole chart), a single structural constant fixed once over the
    sample (no per-day fitting). Returned in *price units per bar*.
    """
    c = bars["close"]
    rise = float(c.max() - c.min())
    run = max(len(c) - 1, 1)
    return rise / run


def gann_regime(bars: pd.DataFrame, win: int = PIVOT_WIN, *, slope: float,
                latched: bool = False) -> pd.DataFrame:
    """Build the 1x1 line and the bullish/bearish regime, lag-clean.

    For every bar we know the most recent **confirmed** pivot low (a pivot at bar ``j`` is
    only usable from bar ``j + win//2`` onward). From that anchor ``(t0, P0)`` we draw the
    arithmetic 1x1 up-line ``P0 + slope*(t-t0)`` (a fixed price increment per bar — the
    literal chart 1x1) and flag ``above`` = close >= line.

    ``latched=False`` → ``regime`` is the instantaneous ``above`` flag.
    ``latched=True``  → go bullish on a cross **above** the line, stay bullish until a
    cross **below** it (Gann's "trend holds until the angle breaks").

    Returns a frame with columns ``close, line, above, regime`` (regime in {0,1}).
    """
    h = win // 2
    close = bars["close"].to_numpy(dtype=float)
    n = close.size
    piv = confirmed_pivot_lows(bars["low"], win).to_numpy()

    line = np.full(n, np.nan)
    anchors = np.full(n, -1, dtype=np.int64)
    indices = np.flatnonzero(piv)
    indices = indices[indices+h<n]
    anchors[indices+h] = indices
    np.maximum.accumulate(anchors, out=anchors)
    visible = anchors >= 0
    line[visible] = bars["low"].to_numpy(dtype=float)[anchors[visible]] + slope * (np.flatnonzero(visible)-anchors[visible])

    above = close >= line
    above = np.where(np.isnan(line), np.nan, above.astype(float))

    if not latched:
        regime = np.where(np.isnan(line), 0.0, above)
    else:
        regime = np.zeros(n)
        state = 0
        for t in range(n):
            if np.isnan(line[t]):
                regime[t] = 0
                continue
            if state == 0 and close[t] >= line[t]:
                state = 1
            elif state == 1 and close[t] < line[t]:
                state = 0
            regime[t] = state

    out = pd.DataFrame({"close": bars["close"].values, "line": line,
                        "above": above, "regime": regime}, index=bars.index)
    return out


# --------------------------------------------------------------------------- #
# Backtest: long-when-bullish vs buy-and-hold
# --------------------------------------------------------------------------- #
def backtest(bars: pd.DataFrame, win: int = PIVOT_WIN, *, slope: float,
             latched: bool = False, cost_bps: float = 2.0) -> dict:
    """Long-when-above-the-1x1 vs buy-and-hold, one execution lag, net of costs.

    Regime known at close ``t`` earns the asset return of ``t+1`` (one ``shift``). Costs
    are charged one-way x NAV on every change in the held position (turnover). Returns
    daily series + headline stats (excess-of-cash; cash earns 0, so excess == raw here,
    and both legs are raced excess-vs-excess consistently).
    """
    reg = gann_regime(bars, win=win, slope=slope, latched=latched)
    ret = bars["close"].pct_change().fillna(0.0)
    pos = reg["regime"].shift(1).fillna(0.0)              # one execution lag
    turn = pos.diff().abs().fillna(pos.abs())
    cost = turn * (cost_bps / 1e4)
    strat = pos * ret - cost
    bh = ret.copy()
    spread = strat - bh                                    # active minus benchmark

    valid = ~reg["line"].isna()
    strat_v = strat[valid]
    bh_v = bh[valid]
    spread_v = spread[valid]

    return {
        "ret": ret, "pos": pos, "strat": strat, "bh": bh, "spread": spread,
        "line": reg["line"], "regime": reg["regime"],
        "n": int(valid.sum()),
        "on_frac": float(pos[valid].mean()),
        "n_flips": int(turn[valid].gt(0).sum()),
        "sharpe_strat": _sharpe(strat_v),
        "sharpe_bh": _sharpe(bh_v),
        "ann_strat": float(strat_v.mean() * ANN),
        "ann_bh": float(bh_v.mean() * ANN),
        "spread_mean_ann": float(spread_v.mean() * ANN),
        "t_spread": hac_t(spread_v.to_numpy()),
        "cost_bps": cost_bps,
    }


def _sharpe(r: pd.Series) -> float:
    sd = r.std(ddof=1)
    if sd == 0 or len(r) < 2:
        return float("nan")
    return float(r.mean() / sd * np.sqrt(ANN))


# --------------------------------------------------------------------------- #
# Inference
# --------------------------------------------------------------------------- #
def hac_t(x: np.ndarray) -> float:
    """Newey-West (HAC) one-sample t of mean(x) vs 0, auto bandwidth."""
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = x.size
    if n < 6:
        return float("nan")
    mu = x.mean()
    e = x - mu
    lags = int(np.floor(4.0 * (n / 100.0) ** (2.0 / 9.0)))
    lrv = float(e @ e) / n
    for k in range(1, lags + 1):
        w = 1.0 - k / (lags + 1.0)
        lrv += 2.0 * w * float(e[k:] @ e[:-k]) / n
    se = np.sqrt(max(lrv, 0.0) / n)
    return float(mu / se) if se > 0 else float("nan")


def _run_lengths(pos: np.ndarray) -> tuple[float, float]:
    """Average on-run and off-run length of a 0/1 position (for a fair placebo)."""
    pos = np.asarray(pos, dtype=int)
    if pos.size == 0:
        return 1.0, 1.0
    on_runs, off_runs, cur, val = [], [], 1, pos[0]
    for p in pos[1:]:
        if p == val:
            cur += 1
        else:
            (on_runs if val == 1 else off_runs).append(cur)
            cur, val = 1, p
    (on_runs if val == 1 else off_runs).append(cur)
    return (float(np.mean(on_runs)) if on_runs else 1.0,
            float(np.mean(off_runs)) if off_runs else 1.0)

def holdout_placebo(bt, valid, n_draws=2000, seed=447):
    """Study 447 Markov placebo, adapted to exactly the frozen holdout mask.

    Match run lengths on evaluated positions; vectorize the independent draws.
    Degenerate all-cash/all-invested paths have no informative random timing null.
    """
    mask = np.asarray(valid, dtype=bool)
    real = bt["pos"].to_numpy()[mask]
    if len(real)<6 or len(np.unique(real))<2:
        return {"status":"insufficient_variation","p_value":None}
    on_len,off_len = _run_lengths(real)
    p_stay_on = max(0.,1.-1./max(on_len,1.))
    p_go_on = min(1.,1./max(off_len,1.))
    rng = np.random.default_rng(seed)
    ret = bt["ret"].to_numpy()
    state = np.zeros(n_draws,dtype=bool)
    previous = state.copy()
    held = state.copy()
    total = np.zeros(n_draws)
    for t,r in enumerate(ret):
        if mask[t]:
            total += previous*r - np.abs(previous.astype(int)-held.astype(int))*bt["cost_bps"]/1e4 - r
        held = previous.copy()
        # State for signal at close t, used for return at t+1.
        state = rng.random(n_draws)<np.where(state,p_stay_on,p_go_on)
        previous = state.copy()
    obs = float(bt["spread"].to_numpy()[mask].mean()*ANN)
    means = total / mask.sum()*ANN
    return {"status":"evaluated","p_value":float((1+(means>=obs).sum())/(n_draws+1)),
            "draws":n_draws,"seed":seed,"observed_annual_spread":obs,
            "placebo_mean_annual_spread":float(means.mean()),"on_run":on_len,"off_run":off_len}


def next_open_replay(frame: pd.DataFrame, desired: pd.Series, start: int, cost_bps: float) -> dict:
    """Use the prior close signal, carry overnight separately, and flag unverified fills."""
    if not 1 <= start < len(frame) or len(desired) != len(frame):
        raise ValueError("次日开盘回放须有对应的前收盘信号和留后行情")
    if not 0 <= cost_bps < 10_000:
        raise ValueError("单边交易成本须小于全部成交额")
    if not desired.index.equals(frame.index):
        raise ValueError("前收盘信号必须与行情索引对齐")
    signals = desired.iloc[start-1:-1]
    if not signals.dropna().isin((0, 1)).all():
        raise ValueError("开盘回放信号须为 0、1 或未知")
    required = frame.loc[:, ["open","high","low","close"]].iloc[start-1:].to_numpy(dtype=float)
    if not np.isfinite(required).all() or (required <= 0).any():
        raise ValueError("开盘回放价格须为有限正数")
    position = False
    portfolio = benchmark = 1.0
    trades = one_price_trades = unknown_signal_sessions = 0
    open_count = len(frame) - start
    # The required columns were already validated and converted once above.
    # Iterate numeric arrays rather than allocating two Series per session.
    # Keep the original sequential products and transaction order.
    open_prices, highs, lows, closes = required.T
    overnight_returns = open_prices[1:] / closes[:-1]
    intraday_returns = closes[1:] / open_prices[1:]
    one_price = highs[1:] == lows[1:]
    signal_values = signals.to_numpy(dtype=float, na_value=np.nan)
    for i, (overnight, intraday, signal) in enumerate(zip(overnight_returns, intraday_returns, signal_values, strict=True)):
        overnight, intraday = float(overnight), float(intraday)
        portfolio *= overnight if position else 1.0
        benchmark *= intraday * (overnight if i else 1.0)
        if np.isnan(signal):
            # No new instruction: retain the position already held through the open.
            unknown_signal_sessions += 1
            target = position
        else:
            target = bool(signal)
        if target != position:
            trades += 1
            one_price_trades += int(one_price[i])
            portfolio *= 1.0 - cost_bps / 10_000
            position = target
        portfolio *= intraday if position else 1.0
    return {
        "execution_model": "prior_close_next_open_ohlc_simulation",
        "sessions": open_count, "turnover_events": trades, "one_price_assumed_fills": one_price_trades,
        "unknown_signal_sessions": unknown_signal_sessions,
        "strategy_return": portfolio - 1.0, "benchmark_return": benchmark - 1.0,
        "cost_bps": cost_bps, "fill_assumption": "observed_open_ignores_order_availability",
        "end_position_open": position,
    }


def angle_holdout(bars: list[dict]) -> dict:
    """Freeze calibration on the first 60%, evaluate only later returns."""
    split = len(bars) * 3 // 5
    if split < PIVOT_WIN or len(bars) - split < 6:
        return {"samples": 0, "reason": "insufficient_history"}
    frame = pd.DataFrame(bars)
    slope = daily_slope(frame.iloc[:split])
    if slope <= 0:
        return {"samples": 0, "reason": "zero_calibration_range"}
    bt = backtest(frame, slope=slope)
    valid = bt["line"].shift(1).notna() & (frame.index >= split)
    strat = bt["strat"][valid]
    bh = bt["bh"][valid]
    spread = bt["spread"][valid]
    def finite(value):
        return float(value) if np.isfinite(value) else None
    return {
        "samples": len(strat), "calibration_end": bars[split - 1]["date"],
        "holdout_start": bars[split]["date"], "slope": slope, "cost_bps": bt["cost_bps"],
        "strategy_return": finite((1 + strat).prod() - 1) if len(strat) else None,
        "benchmark_return": finite((1 + bh).prod() - 1) if len(bh) else None,
        "strategy_sharpe": finite(_sharpe(strat)), "benchmark_sharpe": finite(_sharpe(bh)),
        "hac_t": finite(hac_t(spread.to_numpy())),
        "exposure": finite(bt["pos"][valid].mean()),
        "placebo": holdout_placebo(bt, valid),
        "execution_model": "previous_close_signal_close_to_close_hypothetical",
        "next_open_replay": next_open_replay(frame, bt["regime"], split, bt["cost_bps"])
        if "open" in frame else None,
    }
