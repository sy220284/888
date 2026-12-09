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
segment with outcomes ending at that same date, later cutoffs the holdout.
Only tuning scores select the candidate evaluated in holdout. The single tuning target is the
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
from app.services.theory_admission import analysis_is_evaluable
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


def pooled_baseline(panel, first, last, *, outcome_through=None):
    """All-bar forward statistics for entries inside [first, last]."""
    out = {}
    for horizon in HORIZONS:
        sides = {"long": [], "short": []}
        for series in panel.values():
            rows = series if outcome_through is None else [r for r in series if r["date"] <= outcome_through]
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


def rank_at_tolerance(cases, segment, tolerance):
    previous = elliott_governance.PROPORTION_PROXY_TOLERANCE
    elliott_governance.PROPORTION_PROXY_TOLERANCE = tolerance
    try:
        metrics, seen = truth_counters(), {}
        for symbol, case_segment, records, personalities, active, future in cases:
            if case_segment == segment:
                governance = elliott_governance.govern_scenarios(records, personalities)
                evaluate_elliott_ranks({"active": active, "governance": governance}, future, metrics,
                                       seen.setdefault(symbol, set()))
        return rank_summary(metrics)
    finally:
        elliott_governance.PROPORTION_PROXY_TOLERANCE = previous


def select_tolerance(trials):
    base = next(t for t in trials if t["tolerance"] == DEFAULT_TOLERANCE)
    base_score = base["tuning"]["discrimination"]
    if base_score is None:
        return DEFAULT_TOLERANCE
    best = base
    for trial in trials:
        score = trial["tuning"]["discrimination"]
        rate = trial["tuning"]["primary_target_first_rate"]
        base_rate = base["tuning"]["primary_target_first_rate"]
        if (score is not None and score > best["tuning"]["discrimination"]
                and rate is not None and base_rate is not None and rate >= base_rate):
            best = trial
    return best["tolerance"]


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
    samples = {name: [] for name in ("tuning", "holdout")}
    elliott_cases = []  # (symbol, segment, records, personalities, active, future)
    gann_rng = Random(20261204)
    errors = []
    evaluated = 0
    for symbol in symbols:
        rows = panel[symbol]
        tuning_rows = [row for row in rows if row["date"] <= SPLIT_DATE]
        seen = {name: set() for name in ("tuning", "holdout")}
        for cutoff in cutoffs:
            segment = segment_of(cutoff)
            repo = ReplayRepo(symbol, rows, events, cutoff)
            now = datetime.combine(cutoff, time(16, 0), TZ)
            try:
                payload = analyze_three_theories(repo, symbol, "day", now, cutoff,
                                                 price_basis="qfq", rank_replay=True)
            except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
                errors.append({"symbol": symbol, "cutoff": cutoff.isoformat(),
                               "error": str(exc)[:200]})
                continue
            if not analysis_is_evaluable(payload):
                continue
            evaluated += 1
            evaluation_rows = tuning_rows if segment == "tuning" else rows
            future = [r for r in evaluation_rows if r["date"] > cutoff]
            evaluate_chan_points(payload, evaluation_rows, metrics[segment], seen[segment],
                                 samples[segment], after=SPLIT_DATE if segment == "holdout" else None)
            scenarios = payload["research"]["elliott_rank_replay"]
            evaluate_elliott_ranks(scenarios, future, metrics[segment], seen[segment])
            records, personalities = {}, {}
            for record in [*scenarios["recognition"], *scenarios["active"]]:
                records[(record["pattern"], tuple(p["date"] for p in record["points"]))] = record
            for group in scenarios["governance"]["groups"]:
                for row in group["ranking"]:
                    identity = row["identity"]
                    personalities[(identity["pattern"], identity["points"][0],
                                   identity["points"][-1])] = row["evidence"]["personality"]
            elliott_cases.append((symbol, segment, list(records.values()), personalities,
                                  scenarios["active"], future))
            forecast = payload.get("forecast") or {}
            if forecast.get("status") == "available":
                evaluate_gann_time_windows(forecast.get("gann_time", []), evaluation_rows, cutoff,
                                           metrics[segment], seen[segment], gann_rng,
                                           shifts=args.shifts)

    trials = [{"tolerance": tolerance, "tuning": rank_at_tolerance(elliott_cases, "tuning", tolerance)}
              for tolerance in TOLERANCE_TRIALS]
    selected = select_tolerance(trials)
    baseline_holdout = rank_at_tolerance(elliott_cases, "holdout", DEFAULT_TOLERANCE)
    candidate_holdout = (baseline_holdout if selected == DEFAULT_TOLERANCE
                         else rank_at_tolerance(elliott_cases, "holdout", selected))

    result = {
        "schema": 2,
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
            "tuning": pooled_baseline(panel, days[0], SPLIT_DATE, outcome_through=SPLIT_DATE),
            "holdout": pooled_baseline(panel, SPLIT_DATE + timedelta(days=1), date(2026, 9, 30)),
        },
        "tuning_trials": trials,
        "selected_tolerance": selected,
        "holdout_comparison": {"baseline": baseline_holdout, "candidate": candidate_holdout},
        "scope": "synthetic panel only; real-market accuracy requires the CI archive replay",
    }
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"evaluated": evaluated, "errors": len(errors),
                      "selected_tolerance": selected,
                      "holdout_discrimination": {k: v["discrimination"] for k, v in result["holdout_comparison"].items()}},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
