"""Truth-layer evaluation on the REAL archived market data (qlib_bin).

Real-data counterpart of evaluate_truth_layer.py.  The panel is the
repository's own archived A-share daily archive (qlib_bin, full market
through 2026-12-02, byte-identical to the draft-release package
pr7-market-data-20261202; sha256 verified before extraction).  The
universe is the benchmark's deterministic sample150 set
(theory_market_benchmark.sample_symbols with per_exchange=50), replayed
at the same 16 month-end cutoffs and the same time-ordered split
(tuning <= 2026-03-31, holdout after) as the synthetic panel, so the
three accounting tables are directly comparable with the synthetic
zero-hypothesis reference.

Causality discipline is identical to the synthetic run and to the
market benchmark: each cutoff freezes a ReplayRepo at that date, the
production service runs on it with price_basis="qfq" (cutoff-anchored
projection, the service's own project_prices), and only the independent
evaluators see later bars.  Evaluator-side future bars continue the
cutoff-anchored qfq series with the benchmark's own convention
(future_daily: raw prices scaled by the cumulative post-cutoff factor
events).  The single tuning target remains the Elliott governance
proportion proxy tolerance; hard rules are never trialled.
"""
import argparse
import json
import sys
import time
from bisect import bisect_left
from datetime import date, datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from random import Random
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.indicators import elliott_governance
from app.indicators.elliott import wave_scenarios
from app.services.theory_archive import Archive, ReplayRepo, archive_symbol
from app.services.theory_market_benchmark import sample_symbols
from app.services.theory_price_basis import project_prices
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

TZ = ZoneInfo("Asia/Shanghai")
SPLIT_DATE = date(2026, 3, 31)
TOLERANCE_TRIALS = (0.01, 0.02, 0.03, 0.05)
DEFAULT_TOLERANCE = 0.02
CUTOFF_LO = date(2025, 6, 1)
CUTOFF_HI = date(2026, 9, 30)
MIN_HISTORY = 120  # same eligibility floor as theory_market_benchmark.run


def month_end_cutoffs(sessions, lo, hi):
    out = []
    for d in sessions:
        if not lo <= d <= hi:
            continue
        if out and (out[-1].year, out[-1].month) == (d.year, d.month):
            out[-1] = d
        else:
            out.append(d)
    return out


def segment_of(cutoff):
    return "tuning" if cutoff <= SPLIT_DATE else "holdout"


def future_continuation(rows, events, cutoff, sessions):
    """Benchmark-convention future path in the cutoff-anchored qfq basis.

    Mirrors theory_market_benchmark.future_daily's scaling (cumulative
    post-cutoff factor events applied to raw prices) but runs to the end
    of the archive instead of the benchmark's 20-period scoring cap, so
    Gann windows and Elliott paths resolve as far as the data allows.
    Stops at the first missing session, exactly like future_daily.
    """
    by_day = {r["date"]: r for r in rows}
    changes = {e["trade_date"]: e["ex_factor"] for e in events if e["trade_date"] > cutoff}
    factor = 1.0
    out = []
    start = bisect_left(sessions, cutoff) + 1
    for d in sessions[start:]:
        if d not in by_day:
            break
        factor *= changes.get(d, 1.0)
        r = by_day[d]
        out.append({**r, **{k: r[k] * factor for k in ("open", "high", "low", "close")}})
    return out


def pooled_baseline(panel, first, last):
    """All-bar forward statistics for entries inside [first, last]."""
    from statistics import median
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
    parser.add_argument("--data", required=True, help="extracted qlib_bin root")
    parser.add_argument("--output", required=True)
    parser.add_argument("--archive-sha", default=None)
    parser.add_argument("--per-exchange", type=int, default=50)
    parser.add_argument("--shifts", type=int, default=20)
    parser.add_argument("--max-symbols", type=int, default=None)
    args = parser.parse_args()

    started = time.time()
    archive = Archive(args.data)
    sessions = archive.sessions
    cutoffs = month_end_cutoffs(sessions, CUTOFF_LO, CUTOFF_HI)
    sources = sample_symbols(archive.instruments, args.per_exchange)
    if args.max_symbols:
        sources = sources[: args.max_symbols]

    metrics = {name: truth_counters() for name in ("tuning", "holdout")}
    seen = {name: set() for name in ("tuning", "holdout")}
    samples = {name: [] for name in ("tuning", "holdout")}
    elliott_cases = []
    gann_rng = Random(20261204)
    errors = []
    coverage = {"symbols_attempted": 0, "symbols_loaded": 0, "load_error": 0,
                "observations_evaluated": 0, "ineligible_cutoffs": 0,
                "stale_daily": 0, "analysis_error": 0}
    evaluated_symbols = []

    for source in sources:
        coverage["symbols_attempted"] += 1
        symbol = archive_symbol(source)
        try:
            rows, events = archive.load(source)
        except (ValueError, OSError) as exc:
            coverage["load_error"] += 1
            errors.append({"symbol": symbol, "error": str(exc)[:200]})
            continue
        coverage["symbols_loaded"] += 1
        rowdates = [r["date"] for r in rows]
        symbol_evaluated = False
        for cutoff in cutoffs:
            pos = bisect_left(rowdates, cutoff)
            if pos >= len(rows) or rowdates[pos] != cutoff or pos < MIN_HISTORY:
                coverage["ineligible_cutoffs"] += 1
                continue
            segment = segment_of(cutoff)
            repo = ReplayRepo(symbol, rows, events, cutoff)
            now = datetime.combine(cutoff, dtime(16, 0), TZ)
            try:
                payload = analyze_three_theories(repo, symbol, "day", now, cutoff,
                                                 price_basis="qfq")
                if payload["cutoff"] != cutoff.isoformat() or \
                        any(b["date"][:10] > cutoff.isoformat() for b in payload["bars"]):
                    raise ValueError("future input leakage")
                if not payload["bars"] or payload["bars"][-1]["date"][:10] != cutoff.isoformat():
                    coverage["stale_daily"] += 1
                    continue
                hist, _meta = project_prices(
                    [r for r in rows if r["date"] <= cutoff],
                    [e for e in events if e["trade_date"] <= cutoff],
                    symbol, cutoff, "qfq")
                future = future_continuation(rows, events, cutoff, sessions)
                all_bars = hist + future
            except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
                coverage["analysis_error"] += 1
                errors.append({"symbol": symbol, "cutoff": cutoff.isoformat(),
                               "error": str(exc)[:200]})
                continue
            coverage["observations_evaluated"] += 1
            symbol_evaluated = True
            evaluate_chan_points(payload, all_bars, metrics[segment], seen[segment],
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
                evaluate_gann_time_windows(forecast.get("gann_time", []), all_bars, cutoff,
                                           metrics[segment], seen[segment], gann_rng,
                                           shifts=args.shifts)
        if symbol_evaluated:
            evaluated_symbols.append(source)
        print(f"[{time.time() - started:7.1f}s] {symbol} done; evaluated="
              f"{coverage['observations_evaluated']} errors={len(errors)}", flush=True)
        Path(args.output + ".partial.json").write_text(json.dumps(
            {"coverage": coverage, "errors": errors,
             "segments": {name: {"rates": truth_rates(metrics[name]),
                                 "chan_medians": sample_medians(samples[name])}
                          for name in ("tuning", "holdout")}},
            ensure_ascii=False, indent=2) + "\n")

    # Naive all-bar baselines on the full-archive qfq series (anchored at
    # the archive's last session) for the symbols actually evaluated.
    panel = {}
    for source in evaluated_symbols:
        symbol = archive_symbol(source)
        rows, events = archive.load(source)
        full, _meta = project_prices(rows, events, symbol, sessions[-1], "qfq")
        panel[symbol] = full
    baselines = {
        "tuning": pooled_baseline(panel, date(2024, 1, 2), SPLIT_DATE),
        "holdout": pooled_baseline(panel, SPLIT_DATE + timedelta(days=1), CUTOFF_HI),
    }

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
        "panel": {"kind": "real_market_qlib_bin_archive",
                  "archive_sha256": args.archive_sha,
                  "archive_sessions": len(sessions),
                  "archive_first_session": sessions[0].isoformat(),
                  "archive_last_session": sessions[-1].isoformat(),
                  "archive_instruments": len(archive.instruments),
                  "universe": "sample150 (sample_symbols per_exchange=50)",
                  "symbols": sources,
                  "evaluated_symbols": evaluated_symbols,
                  "cutoffs": [c.isoformat() for c in cutoffs],
                  "split_date": SPLIT_DATE.isoformat(),
                  "coverage": coverage, "errors": errors},
        "segments": {name: {"rates": truth_rates(metrics[name]),
                            "chan_medians": sample_medians(samples[name])}
                     for name in ("tuning", "holdout")},
        "baselines": baselines,
        "tuning_trials": trials,
        "adopted_tolerance": adopted,
        "scope": "real market data (archived qlib_bin through 2026-12-02); day period, qfq basis only",
    }
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"evaluated": coverage["observations_evaluated"],
                      "errors": len(errors), "adopted_tolerance": adopted,
                      "elapsed_s": round(time.time() - started, 1),
                      "trials": [{"tolerance": t["tolerance"],
                                  "tuning_disc": t["tuning"]["discrimination"],
                                  "holdout_disc": t["holdout"]["discrimination"]}
                                 for t in trials]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
