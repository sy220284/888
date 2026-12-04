"""Seeded truth-layer evaluation on a deterministic synthetic panel.

The production market archive (qlib_bin) exists only in CI, so this
script validates the truth-layer accounting end to end on synthetic
data whose distribution is fully known: twelve regime-switching
geometric Brownian motions (per-symbol seed; drift regime resampled
with p=0.01 per session from {-0.0022, -0.0008, 0, 0.0010, 0.0024},
volatility regime from {0.010, 0.016, 0.026}) laid over the real XSHG
session calendar 2024-01-02..2026-12-02.  On near-random data no theory
should materially beat its baseline; deviations flag harness defects
or DGP artefacts, which is exactly what a truth layer must surface.
These numbers are NOT real-market accuracy — that requires the CI
archive replay (app.services.theory_market_benchmark).

Replay discipline mirrors the market benchmark: each observation
cutoff freezes a ReplayRepo at that date, the production service runs
on it, and only the independent evaluators see later bars.  Segments
follow a time-ordered split: cutoffs up to 2026-03-31 form the tuning
segment, later cutoffs the holdout.  The single tuning target is the
Elliott governance proportion proxy tolerance (a disclosed soft
parameter feeding the evidence score); hard rules are never trialled.
"""
import argparse
import json
import math
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from random import Random
from statistics import median
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.indicators import elliott_governance
from app.indicators.elliott import wave_scenarios
from app.services.theory_archive import ReplayRepo
from app.services.theory_truth_metrics import (
    HORIZONS,
    evaluate_chan_points,
    evaluate_elliott_ranks,
    evaluate_gann_time_windows,
    forward_excursion,
    sample_medians,
    truth_counters,
    truth_rates,
)
from app.services.three_theories import analyze_three_theories
from app.services.today_research import VENUES, calendar_days

TZ = ZoneInfo("Asia/Shanghai")
PANEL_END = date(2026, 12, 2)
SPLIT_DATE = date(2026, 3, 31)
TOLERANCE_TRIALS = (0.01, 0.02, 0.03, 0.05)
DEFAULT_TOLERANCE = 0.02


def xshg_sessions():
    out = []
    for year in (2024, 2025, 2026):
        for record in calendar_days(VENUES["SH"], year):
            if record.is_open and record.trading_date <= PANEL_END:
                out.append(record.trading_date)
    return sorted(set(out))


def gen_series(seed, days, start_price):
    rng = Random(seed)
    price = start_price
    rows = []
    drift, vol = 0.0, 0.016
    for d in days:
        if rng.random() < 0.01:
            drift = rng.choice([-0.0022, -0.0008, 0.0, 0.0010, 0.0024])
            vol = rng.choice([0.010, 0.016, 0.026])
        open_ = price
        close = price * math.exp(drift + rng.gauss(0, vol))
        rows.append({"date": d, "open": open_, "close": close,
                     "high": max(open_, close) * (1 + abs(rng.gauss(0, vol * 0.35))),
                     "low": min(open_, close) * (1 - abs(rng.gauss(0, vol * 0.35))),
                     "volume": float(rng.randint(400_000, 6_000_000))})
        price = close
    return rows


def month_end_cutoffs(days):
    result = []
    for d in days:
        if d.year < 2025 or (d.year == 2025 and d.month < 6) or (d.year == 2026 and d.month > 9):
            continue
        if result and (result[-1].year, result[-1].month) == (d.year, d.month):
            result[-1] = d
        else:
            result.append(d)
    return result


def segment_of(cutoff):
    return "tuning" if cutoff <= SPLIT_DATE else "holdout"


def pooled_baseline(panel, first, last):
    """All-bar forward statistics for entries inside [first, last]."""
    out = {}
    for horizon in HORIZONS:
        sides = {"long": [], "short": []}
        for rows in panel.values():
            for entry, row in enumerate(rows):
                if not first <= row["date"] <= last:
                    continue
                for side, direction in (("long", 1), ("short", -1)):
                    outcome = forward_excursion(rows, entry, direction, horizon)
                    if outcome is not None:
                        sides[side].append(outcome)
        out[f"h{horizon}"] = {
            side: {"n": len(values),
                   "hit_rate": (sum(o["fwd"] > 0 for o in values) / len(values)) if values else None,
                   "median_fwd": median(o["fwd"] for o in values) if values else None,
                   "median_fav": median(o["fav"] for o in values) if values else None,
                   "median_adv": median(o["adv"] for o in values) if values else None}
            for side, values in sides.items()}
    return out


def rank_summary(metrics):
    rates = truth_rates(metrics)
    primary = rates.get("elliott_rank_primary", {})
    alternate = rates.get("elliott_rank_alternate", {})
    p_rate = primary.get("target_first_rate")
    a_rate = alternate.get("target_first_rate")
    co_leader = rates.get("elliott_rank_co_leader", {})
    return {"primary_target_first_rate": p_rate,
            "alternate_target_first_rate": a_rate,
            "co_leader_target_first_rate": co_leader.get("target_first_rate"),
            "discrimination": (p_rate - a_rate) if p_rate is not None and a_rate is not None else None,
            "primary_eligible": metrics["elliott_rank_primary"].get("eligible", 0),
            "alternate_eligible": metrics["elliott_rank_alternate"].get("eligible", 0),
            "co_leader_eligible": metrics["elliott_rank_co_leader"].get("eligible", 0)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--symbols", type=int, default=12)
    parser.add_argument("--seed-base", type=int, default=1000)
    parser.add_argument("--shifts", type=int, default=20)
    args = parser.parse_args()

    days = xshg_sessions()
    cutoffs = month_end_cutoffs(days)
    symbols = [f"600{100 + i}.SH" for i in range(1, args.symbols + 1)]
    panel = {symbol: gen_series(args.seed_base + i, days, 8.0 + 4.0 * i)
             for i, symbol in enumerate(symbols)}
    events = [{"trade_date": days[0], "ex_factor": 1.0}]

    metrics = {name: truth_counters() for name in ("tuning", "holdout")}
    seen = {name: set() for name in ("tuning", "holdout")}
    samples = {name: [] for name in ("tuning", "holdout")}
    elliott_cases = []  # (segment, records, personalities, active, future)
    gann_rng = Random(20261204)
    errors = []
    evaluated = 0
    for symbol in symbols:
        rows = panel[symbol]
        for cutoff in cutoffs:
            segment = segment_of(cutoff)
            repo = ReplayRepo(symbol, rows, events, cutoff)
            now = datetime.combine(cutoff, time(16, 0), TZ)
            try:
                payload = analyze_three_theories(repo, symbol, "day", now, cutoff,
                                                 price_basis="qfq")
            except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
                errors.append({"symbol": symbol, "cutoff": cutoff.isoformat(),
                               "error": str(exc)[:200]})
                continue
            evaluated += 1
            future = [r for r in rows if r["date"] > cutoff]
            evaluate_chan_points(payload, rows, metrics[segment], seen[segment],
                                 samples[segment])
            scenarios = wave_scenarios([{**b} for b in payload["bars"]], period="day")
            evaluate_elliott_ranks(scenarios, future, metrics[segment], seen[segment])
            records, personalities = {}, {}
            for record in [*scenarios["recognition"], *scenarios["active"]]:
                records[(record["pattern"], tuple(p["date"] for p in record["points"]))] = record
            for group in scenarios["governance"]["groups"]:
                for row in group["ranking"]:
                    identity = row["identity"]
                    personalities[(identity["pattern"], identity["points"][0],
                                   identity["points"][-1])] = row["evidence"]["personality"]
            elliott_cases.append((segment, list(records.values()), personalities,
                                  scenarios["active"], future))
            forecast = payload.get("forecast") or {}
            if forecast.get("status") == "available":
                evaluate_gann_time_windows(forecast.get("gann_time", []), rows, cutoff,
                                           metrics[segment], seen[segment], gann_rng,
                                           shifts=args.shifts)

    trials = []
    for tolerance in TOLERANCE_TRIALS:
        elliott_governance.PROPORTION_PROXY_TOLERANCE = tolerance
        try:
            per_segment = {}
            for segment in ("tuning", "holdout"):
                trial_metrics, trial_seen = truth_counters(), set()
                for case_segment, records, personalities, active, future in elliott_cases:
                    if case_segment != segment:
                        continue
                    governed = elliott_governance.govern_scenarios(records, personalities)
                    evaluate_elliott_ranks({"active": active, "governance": governed},
                                           future, trial_metrics, trial_seen)
                per_segment[segment] = rank_summary(trial_metrics)
            trials.append({"tolerance": tolerance, **per_segment})
        finally:
            elliott_governance.PROPORTION_PROXY_TOLERANCE = DEFAULT_TOLERANCE

    base = next(t for t in trials if t["tolerance"] == DEFAULT_TOLERANCE)
    adopted = DEFAULT_TOLERANCE
    for trial in trials:
        if trial["tolerance"] == DEFAULT_TOLERANCE:
            continue
        t_disc, h_disc = trial["tuning"]["discrimination"], trial["holdout"]["discrimination"]
        if t_disc is None or h_disc is None or base["tuning"]["discrimination"] is None \
                or base["holdout"]["discrimination"] is None:
            continue
        improves = t_disc > base["tuning"]["discrimination"]
        holds = h_disc >= base["holdout"]["discrimination"]
        guards = (trial["tuning"]["primary_target_first_rate"] or 0) >= (base["tuning"]["primary_target_first_rate"] or 0) \
            and (trial["holdout"]["primary_target_first_rate"] or 0) >= (base["holdout"]["primary_target_first_rate"] or 0)
        better_than_adopted = adopted == DEFAULT_TOLERANCE or t_disc > next(
            t["tuning"]["discrimination"] for t in trials if t["tolerance"] == adopted)
        if improves and holds and guards and better_than_adopted:
            adopted = trial["tolerance"]

    result = {
        "schema": 1,
        "panel": {"kind": "synthetic_regime_switching_gbm",
                  "sessions": len(days), "first_session": days[0].isoformat(),
                  "last_session": days[-1].isoformat(), "symbols": symbols,
                  "cutoffs": [c.isoformat() for c in cutoffs],
                  "split_date": SPLIT_DATE.isoformat(),
                  "evaluated_observations": evaluated, "errors": errors},
        "segments": {name: {"rates": truth_rates(metrics[name]),
                            "chan_medians": sample_medians(samples[name])}
                     for name in ("tuning", "holdout")},
        "baselines": {
            "tuning": pooled_baseline(panel, days[0], SPLIT_DATE),
            "holdout": pooled_baseline(panel, SPLIT_DATE + timedelta(days=1), date(2026, 9, 30)),
        },
        "tuning_trials": trials,
        "adopted_tolerance": adopted,
        "scope": "synthetic panel only; real-market accuracy requires the CI archive replay",
    }
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"evaluated": evaluated, "errors": len(errors),
                      "adopted_tolerance": adopted,
                      "trials": [{k: t[k] for k in ("tolerance",)} | {
                          s: t[s]["discrimination"] for s in ("tuning", "holdout")}
                          for t in trials]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
