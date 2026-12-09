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
import os
import sys
from hashlib import sha256
import time
from bisect import bisect_left
from datetime import date, datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from random import Random
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.indicators import elliott_governance
from app.services.theory_admission import analysis_is_evaluable
from app.services.theory_archive import Archive, ReplayRepo, archive_symbol
from app.services.theory_market_benchmark import sample_symbols
from app.services.theory_price_basis import project_prices
from app.services.theory_paired_evidence import evidence_pairs, summarize_evidence_pairs
from app.services.theory_truth_metrics import (
    HORIZONS,
    evaluate_chan_points,
    evaluate_early_observations,
    evaluate_elliott_ranks,
    evaluate_gann_time_windows,
    forward_excursion,
    main_table_fdr,
    sample_medians,
    significant_swing_events,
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
    parser.add_argument("--start", type=date.fromisoformat, default=CUTOFF_LO)
    parser.add_argument("--end", type=date.fromisoformat, default=CUTOFF_HI)
    parser.add_argument("--split", type=date.fromisoformat, default=SPLIT_DATE)
    parser.add_argument("--all-symbols", action="store_true")
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--stride", choices=("day", "month", "quarter", "year"), default="month")
    parser.add_argument("--gann-ab", action="store_true", help="记录同样本江恩时间窗启用/停用的配对证据")
    parser.add_argument("--legacy-pooled-baseline", action="store_true",
                        help="额外计算不可用于验收的旧版全行情对照；全市场禁止使用该内存密集诊断")
    args = parser.parse_args()

    if not args.all_symbols and args.per_exchange < 12:
        parser.error("每交易所样本数至少 12，以保留固定核心样本")
    if args.max_symbols is not None and args.max_symbols < 1:
        parser.error("max-symbols 须为正整数")
    started = time.time()
    archive = Archive(args.data)
    sessions = archive.sessions
    session_axis = {day: pos for pos, day in enumerate(sessions)}
    if not 0 <= args.shard < args.shards or not args.start <= args.split < args.end or args.shifts < 1:
        parser.error("须满足 0<=shard<shards、start<=split<end 且 shifts>=1")
    if args.all_symbols and args.legacy_pooled_baseline:
        parser.error("全市场请使用同截面匹配基线")
    cutoffs = ([d for d in sessions if args.start <= d <= args.end] if args.stride == "day"
               else month_end_cutoffs(sessions, args.start, args.end))
    if args.stride == "quarter":
        cutoffs = [d for d in cutoffs if d.month % 3 == 0]
    if args.stride == "year":
        cutoffs = [d for d in cutoffs if d.month == 12]
    sources = sorted(archive.instruments) if args.all_symbols else sample_symbols(archive.instruments, args.per_exchange)
    if args.max_symbols:
        sources = sources[:args.max_symbols]
    universe_count = len(sources)
    sources = sources[args.shard::args.shards]

    metrics = {name: truth_counters() for name in ("tuning", "holdout")}
    samples = {name: [] for name in ("tuning", "holdout")}
    tolerance_metrics = {t: {name: truth_counters() for name in ("tuning", "holdout")}
                         for t in TOLERANCE_TRIALS}
    errors = []
    coverage = {"symbols_attempted": 0, "symbols_loaded": 0, "load_error": 0,
                "observations_evaluated": 0, "ineligible_cutoffs": 0,
                "stale_daily": 0, "analysis_error": 0}
    evaluated_symbols = []
    evaluated_by_segment = {"tuning": 0, "holdout": 0}
    pairs = [] if args.gann_ab else None

    for source in sources:
        # Stable controls by security, regardless of shard partition/order.
        gann_rng = Random(int.from_bytes(sha256(("20261204:"+source).encode()).digest(),"big"))
        coverage["symbols_attempted"] += 1
        symbol = archive_symbol(source)
        try:
            rows, events = archive.load(source)
        except (ValueError, OSError) as exc:
            coverage["load_error"] += 1
            errors.append({"symbol": symbol, "error": str(exc)[:200]})
            continue
        coverage["symbols_loaded"] += 1
        seen = set()  # identities include shape and dates, and are scoped per security
        tolerance_seen = {t: set() for t in TOLERANCE_TRIALS}
        rowdates = [r["date"] for r in rows]
        symbol_evaluated = False
        for cutoff in cutoffs:
            pos = bisect_left(rowdates, cutoff)
            if pos >= len(rows) or rowdates[pos] != cutoff or pos < MIN_HISTORY:
                coverage["ineligible_cutoffs"] += 1
                continue
            segment = "tuning" if cutoff <= args.split else "holdout"
            repo = ReplayRepo(symbol, rows, events, cutoff)
            now = datetime.combine(cutoff, dtime(16, 0), TZ)
            try:
                payload = analyze_three_theories(repo, symbol, "day", now, cutoff,
                                                 price_basis="qfq", rank_replay=True)
                if payload["cutoff"] != cutoff.isoformat() or \
                        any(b["date"][:10] > cutoff.isoformat() for b in payload["bars"]):
                    raise ValueError("future input leakage")
                if not analysis_is_evaluable(payload) or not payload["bars"] or payload["bars"][-1]["date"][:10] != cutoff.isoformat():
                    coverage["stale_daily"] += 1
                    continue
                hist, _meta = project_prices(
                    [r for r in rows if r["date"] <= cutoff],
                    [e for e in events if e["trade_date"] <= cutoff],
                    symbol, cutoff, "qfq")
                future = future_continuation(rows, events, cutoff, sessions)
                if segment == "tuning":
                    future = [bar for bar in future if bar["date"] <= args.split]
                all_bars = hist + future
            except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
                coverage["analysis_error"] += 1
                errors.append({"symbol": symbol, "cutoff": cutoff.isoformat(),
                               "error": str(exc)[:200]})
                continue
            coverage["observations_evaluated"] += 1
            evaluated_by_segment[segment] += 1
            symbol_evaluated = True
            evaluate_chan_points(payload, all_bars, metrics[segment], seen,
                                 samples[segment], after=args.split if segment == "holdout" else None)
            evaluate_early_observations(payload, all_bars, metrics[segment], seen, samples[segment],
                                        after=args.split if segment == "holdout" else None)
            scenarios = payload["research"]["elliott_rank_replay"]
            evaluate_elliott_ranks(scenarios, future, metrics[segment], seen)
            records, personalities = {}, {}
            for record in [*scenarios["recognition"], *scenarios["active"]]:
                records[(record["pattern"], tuple(p["date"] for p in record["points"]))] = record
            for group in scenarios["governance"]["groups"]:
                for row in group["ranking"]:
                    identity = row["identity"]
                    personalities[(identity["pattern"], identity["points"][0],
                                   identity["points"][-1])] = row["evidence"]["personality"]
            # Reduce each checkpoint into counters immediately. No archived
            # case payload or long future paths accumulate in memory.
            for tolerance in TOLERANCE_TRIALS:
                elliott_governance.PROPORTION_PROXY_TOLERANCE = tolerance
                try:
                    governed = elliott_governance.govern_scenarios(records.values(), personalities)
                    evaluate_elliott_ranks({"active": scenarios["active"], "governance": governed}, future,
                                           tolerance_metrics[tolerance][segment], tolerance_seen[tolerance])
                finally:
                    elliott_governance.PROPORTION_PROXY_TOLERANCE = DEFAULT_TOLERANCE
            forecast = payload.get("forecast") or {}
            if pairs is not None:
                pairs.extend({**row, "symbol":symbol, "segment":segment}
                             for row in evidence_pairs(forecast, future, cutoff, session_axis, seen))
            if forecast.get("status") == "available":
                gann_windows = forecast.get("gann_time", [])
                if gann_windows:
                    verified = significant_swing_events(all_bars, session_axis)
                    turns = {pos for pos, bar in enumerate(all_bars) if session_axis[bar["date"]] in verified}
                    evaluate_gann_time_windows(gann_windows, all_bars, cutoff,
                                               metrics[segment], seen, gann_rng,
                                               shifts=args.shifts, event_indexes=turns)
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

    baselines = None
    if args.legacy_pooled_baseline:
        panel = {}
        for source in evaluated_symbols:
            rows, events = archive.load(source)
            full, _meta = project_prices(rows, events, archive_symbol(source), sessions[-1], "qfq")
            panel[source] = full
        baselines = {
            "tuning": pooled_baseline(
                {symbol: [bar for bar in bars if bar["date"] <= args.split] for symbol, bars in panel.items()},
                args.start, args.split),
            "holdout": pooled_baseline(panel, args.split + timedelta(days=1), args.end),
        }

    # The held results are descriptive only. Leave the current production
    # tolerance unchanged; no held outcomes feed a selection.
    trials = [{"tolerance": t, **{name: rank_summary(v) for name, v in tolerance_metrics[t].items()}}
              for t in TOLERANCE_TRIALS]

    adopted = DEFAULT_TOLERANCE
    from app.services.theory_structure_store import code_version
    result = {
        "schema": 3,
        "algorithm_sha256": code_version(),
        "profile": {"period":"day","price_basis":"qfq","bi_standard":"81"},
        "commit": os.environ.get("GITHUB_SHA"),
        "controls_seed": "sha256:20261204+archive_symbol",
        "shifts": args.shifts,
        "panel": {"kind": "real_market_qlib_bin_archive",
                  "archive_sha256": args.archive_sha,
                  "archive_sessions": len(sessions),
                  "archive_first_session": sessions[0].isoformat(),
                  "archive_last_session": sessions[-1].isoformat(),
                  "archive_instruments": len(archive.instruments),
                  "universe": "all archive instruments" if args.all_symbols else f"sample ({args.per_exchange} per exchange)",
                  "universe_count": universe_count, "shard": args.shard, "shards": args.shards,
                  "stride": args.stride,
                  "symbols": sources,
                  "evaluated_symbols": evaluated_symbols,
                  "cutoffs": [c.isoformat() for c in cutoffs],
                  "split_date": args.split.isoformat(),
                  "coverage": coverage, "evaluated_by_segment": evaluated_by_segment,
                  "errors": errors},
        "segments": {name: {"rates": truth_rates(metrics[name]),
                            "chan_medians": sample_medians(samples[name])}
                     for name in ("tuning", "holdout")},
        "baselines": baselines,
        "tuning_trials": trials,
        "adopted_tolerance": adopted,
        "scope": "real market data (archived qlib_bin through 2026-12-02); day period, qfq basis only",
    }
    # Retain sufficient statistics and underlying observations for exact
    # cross-shard merges. Never average shard-level rates or medians.
    result["merge_state"] = {
        "metrics": metrics,
        "samples": samples,
        "tolerance_metrics": {str(t): v for t,v in tolerance_metrics.items()},
    }
    if pairs is not None:
        evidence_file = Path(args.output + ".gann-ab.jsonl")
        with evidence_file.open("w", encoding="utf-8") as stream:
            for row in pairs:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        result["gann_ab"] = {"scope":"directional_research_h5_same_denominator", "events":len(pairs),
                             "by_cell":summarize_evidence_pairs(pairs) if args.shards==1 else None}
    # FDR belongs on the merged tables, not on one shard: a sharded run
    # leaves it to merge_truth_layer_real.py.
    if args.shards == 1:
        result["truth_fdr"] = main_table_fdr(
            {name: result["segments"][name]["rates"] for name in ("tuning", "holdout")})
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
