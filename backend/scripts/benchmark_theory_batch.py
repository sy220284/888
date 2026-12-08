"""Paired, exact-output benchmark for the production market batch path."""
import argparse
import hashlib
import json
from bisect import bisect_left
from datetime import datetime, time, timedelta
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

import polars as pl

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def run(args):
    from app.services.theory_archive import Archive,ReplayRepo,archive_symbol
    from app.services.theory_market_benchmark import sample_symbols,observation_dates,PERIODS,TZ
    from app.services.three_theories import analyze_three_theories,theory_response_section
    from app.services.engine_jobs.theory_index import direction_value
    archive=Archive(args.data)
    assigned=sample_symbols(archive.instruments,50)[args.shard::args.shards]
    loaded={archive_symbol(s):archive.load(s) for s in assigned}
    dates=observation_dates(archive.sessions,"sample150",2024,2026)
    class Bulk:
        def __init__(self,cutoff): self.cutoff=cutoff
        def resolve_asset_type(self,symbol): return ReplayRepo(symbol,*loaded[symbol],self.cutoff).resolve_asset_type(symbol)
        def get_backtest_raw_daily(self,symbols,start,end,**kwargs):
            assert end<=self.cutoff
            return pl.concat([ReplayRepo(s,*loaded[s],self.cutoff).get_backtest_raw_daily([s],start,end,**kwargs).with_columns(pl.lit(s).alias('symbol')) for s in symbols])
        def get_theory_factor_events_batch(self,symbols,end,asset):
            assert end<=self.cutoff
            return pl.concat([ReplayRepo(s,*loaded[s],self.cutoff).get_theory_factor_events(s,end,asset).with_columns(pl.lit(s).alias("symbol")) for s in symbols])
    def screen(p):
        overview=p["overview"] if "overview" in p else theory_response_section(p,"summary")["overview"]
        return {"symbol":p["symbol"],"period":p["period"],"latest_bar":p["latest_bar"],"daily_coverage":p["daily_coverage"],
                "overview":{k:overview[k] for k in ("f1_count","elliott_count","cross_status","adjacent_status")},
                "directions":[direction_value(p,m,cutoff) for m in ("chan","elliott","gann")]}
    rows=[]
    for cutoff in dates:
        symbols=[]
        for s,(history,events) in loaded.items():
            ds=[r["date"] for r in history]
            pos=bisect_left(ds,cutoff)
            if pos>=120 and pos<len(ds) and ds[pos]==cutoff: symbols.append(s)
        if not symbols: continue
        now=datetime.combine(cutoff,time(16),TZ)
        def single():
            for s in symbols:
                repo=ReplayRepo(s,*loaded[s],cutoff)
                for p in PERIODS:
                    yield s,p,analyze_three_theories(repo,s,p,now,cutoff,price_basis="qfq")
        if args.mode=="batch":
            from app.services.theory_batch import analyze_market
            def batch(screen_only=False):
                return analyze_market(Bulk(cutoff),symbols,PERIODS,now,cutoff,price_basis="qfq",screen_only=screen_only)
        for mode in ("cold","hot","screen","screen_cold") if args.mode=="batch" else ("cold","hot"):
            if mode=="screen_cold":
                from app.services.three_theories import _ANALYSIS_WORK,_CHART_WORK,_F1_WORK
                from app.indicators.elliott_grammar import _geometry_cached,_price_fraction
                _ANALYSIS_WORK.clear(); _CHART_WORK.clear(); _F1_WORK.clear()
                _geometry_cached.cache_clear(); _price_fraction.cache_clear()
            iterator=iter(batch(mode.startswith("screen")) if args.mode=="batch" else single())
            while True:
                t=perf_counter()
                try: s,p,value=next(iterator)
                except StopIteration: break
                elapsed=perf_counter()-t
                rows.append({"key":[s,cutoff.isoformat(),p],"mode":mode,"seconds":elapsed,
                             "full":None if mode.startswith("screen") else digest(value),"screen":digest(screen(value))})
    Path(args.output).write_text(json.dumps({"assigned":assigned,"rows":rows},ensure_ascii=False))
def merge(args):
    def read(folder):
        assigned=[]; rows={}
        for path in sorted(Path(folder).glob("*.json")):
            data=json.loads(path.read_text());assigned+=data["assigned"]
            for r in data["rows"]:
                key=tuple(r["key"]+[r["mode"]])
                if key in rows: raise ValueError("duplicate observation")
                rows[key]=r
        if len(assigned)!=150 or len(set(assigned))!=150: raise ValueError("incomplete 150-symbol grid")
        return sorted(assigned),rows
    a,old=read(args.baseline);b,new=read(args.current)
    if a!=b or set(old)!={k for k in new if not k[-1].startswith("screen")}: raise ValueError("unequal observation grid")
    if {k[:-1] for k in old if k[-1]=="cold"}!={k[:-1] for k in new if k[-1]=="screen"}: raise ValueError("incomplete screen grid")
    differences=[k for k,v in old.items() if v["full"]!=new[k]["full"]]
    screen_differences=[(*k[:-1],mode) for k,v in old.items() if k[-1]=="cold" for mode in ("screen","screen_cold") if v["screen"]!=new[k[:-1]+(mode,)]["screen"]]
    timing={}
    for name,items in (("baseline",old),("batch",new)):
        for period in ("day","week","month"):
            for mode in ("cold","hot","screen","screen_cold"):
                ts=sorted(r["seconds"]*1000 for k,r in items.items() if k[2:]==(period,mode))
                if ts: timing[f"{name}/{period}/{mode}"]={"n":len(ts),"median_ms":round(median(ts),2),"p95_ms":round(ts[(95*len(ts)+99)//100-1],2),"total_s":round(sum(ts)/1000,2)}
    result={"symbols":len(a),"observations":len(old)//2,"full_mismatch":len(differences),"screen_mismatch":len(screen_differences),"examples":(differences+screen_differences)[:20],"timing":timing}
    Path(args.output).write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if differences or screen_differences: raise SystemExit(1)


def production_sample(archive, previous, cutoff):
    """Pick 50 stocks and two separate query probes per exchange."""
    from app.services.theory_archive import archive_symbol

    selected, probes, histories = [], [], {}
    for exchange in ("SH", "SZ", "BJ"):
        candidates = sorted(
            (symbol for symbol, spans in archive.instruments.items()
             if symbol.startswith(exchange) and any(a <= previous and cutoff <= b for a, b in spans)),
            key=lambda symbol: digest(["native-screen-v1", symbol]),
        )
        members = []
        for symbol in candidates:
            rows, events = archive.load(symbol)
            if len(rows) < 121 or [row["date"] for row in rows[-2:]] != [previous, cutoff]:
                continue
            code = archive_symbol(symbol)
            histories[code] = rows, events
            members.append(code)
            if len(members) == 52:
                break
        if len(members) != 52:
            raise ValueError(f"{exchange} 缺少符合相邻交易日条件的标的")
        selected.extend(members[:50])
        probes.extend(members[50:])
    return selected, probes, histories


def materialize_history(root, histories, start, *, end=None):
    """Load the fixed replay into the same date partitions as the workbench."""
    daily = pl.DataFrame([{"symbol": symbol, **row} for symbol, (rows, _) in histories.items()
                         for row in rows if row["date"] >= start and (end is None or row["date"] <= end)])
    for (day,), frame in daily.partition_by("date", as_dict=True).items():
        directory = root / "kline_daily" / f"date={day.isoformat()}"
        directory.mkdir(parents=True, exist_ok=True)
        frame.write_parquet(directory / "part.parquet")
    factors = pl.DataFrame([{"symbol": symbol, **event} for symbol, (_, events) in histories.items()
                            for event in events if end is None or event["trade_date"] <= end])
    factors.write_parquet(root / "adj_factor" / "all.parquet")


def measure_screen(repo, symbols, cutoff, *, diagnostics=None):
    from app.services.theory_screener import TheoryScreenRequest, result, submit

    request = TheoryScreenRequest(as_of=cutoff, symbols=symbols)
    started = perf_counter()
    task_id = submit(repo, request, lambda: None, diagnostics=diagnostics)["task_id"]
    while True:
        snapshot = result(repo, task_id)
        if snapshot is None:
            raise RuntimeError("三理论选股任务在完成前消失")
        if snapshot["done"]:
            break
        if perf_counter() - started > 900:
            raise TimeoutError("三理论选股超过 15 分钟")
        sleep(0.01)
    elapsed = perf_counter() - started
    rows = snapshot["rows"]
    if not snapshot["complete"] or snapshot["errors"] or snapshot["absent"] or [row["symbol"] for row in rows] != symbols:
        raise RuntimeError(f"选股验收失败 {snapshot['error']}, {snapshot['errors']}, {snapshot['absent']}")
    return elapsed, rows


PRODUCTION_PERF_TARGETS = {
    "cold_day_query_median": 200,
    "next_bar_day_query_median": 20,
    "cold_all_periods_median": 200,
    "next_bar_all_periods_median": 20,
    "cold_market_screen": 10000,
}


def production_performance_failures(summary):
    return [name for name in PRODUCTION_PERF_TARGETS if not summary[name]["met"]]


def screen_behavior_digest(rows):
    """Keep all selection and input proof fields; omit only the code version."""
    def project(row):
        if "chart_proof" not in row:
            return row
        return {**row, "chart_proof": {k: v for k, v in row["chart_proof"].items()
                                       if k != "algorithm_sha256"}}

    return digest([project(row) for row in rows])


# Profile real repository requests separately from the latency acceptance runs.
# Inclusive stages can overlap. Exclusive leaf time and full call paths are
# emitted too; do not add nested inclusive values to estimate wall time.
_NATIVE_STAGES = {
    "prepare_history": ("three_theories.py", "_prepare_history"),
    "raw_window": ("repository.py", "_read_raw_daily_window"),
    "archive_manifest": ("repository_files.py", "date_partition_files"),
    "raw_parquet_scan": ("repository.py", "_scan_raw_daily_files"),
    "factor_archive": ("repository.py", "get_theory_factor_events_batch"),
    "raw_validation": ("three_theories.py", "_read_bars"),
    "adjustment": ("theory_price_basis.py", "project_prices_batch"),
    "coverage": ("three_theories.py", "_complete_input"),
    "period_aggregation": ("three_theories.py", "_aggregate"),
    "axis_hash": ("three_theories.py", "_axis_digest"),
    "result_key_hash": ("three_theories.py", "_content_digest"),
    "numerical_and_assembly": ("three_theories.py", "_calculate_prepared"),
    "chan": ("three_theories.py", "_calculate_chan"),
    "chan_f1": ("chan_f1.py", "analyze_f1"),
    "chan_movement_levels": ("chan_f1.py", "analyze_movement_levels"),
    "chan_strokes": ("chan_compiled.py", "_stroke_events"),
    "chan_auxiliary": ("three_theories.py", "chan_auxiliary"),
    "wave_grammar": ("elliott_grammar.py", "parse_wave_grammar"),
    "wave_geometry": ("elliott_grammar.py", "_geometry_cached"),
    "wave_scenarios": ("elliott.py", "wave_scenarios"),
    "wave_cross_period": ("three_theories.py", "_cross_period_wave"),
    "gann": ("three_theories.py", "_calculate_gann"),
    "gann_swing": ("gann.py", "gann_swing_indicator"),
    "forecast": ("theory_forecasts.py", "build_forecast"),
    "checkpoint_read": ("theory_checkpoints.py", "_read_checkpoint"),
    "checkpoint_write": ("theory_checkpoints.py", "_write_checkpoint"),
    "sqlite_batch_write": ("theory_checkpoints.py", "_persist_cache_rows"),
    "structure_cache": ("theory_structure_store.py", "cached_structure"),
    "json_encode": ("encoder.py", "iterencode"),
    "json_decode": ("decoder.py", "raw_decode"),
    "copy": ("copy.py", "deepcopy"),
}


def profile_stages(stats, stages=_NATIVE_STAGES):
    result = {}
    for stage, (filename, name) in stages.items():
        rows = [v for (path, _, function), v in stats.items()
                if Path(path).name == filename and function == name]
        result[stage] = {"calls": sum(v[1] for v in rows),
                         "self_ms": round(sum(v[2] for v in rows)*1000, 3),
                         "inclusive_ms": round(sum(v[3] for v in rows)*1000, 3)}
    return result


def profile_native_queries(root, probe, previous, cutoff, analyze, *, prepare_raw=True):
    """Fresh real partition repository and empty durable state, then true append.

    Hard-link immutable benchmark input only, leaving all database/structure
    state in a separate temporary directory. The first six queries are never
    included in acceptance timings. Profile overhead is reported explicitly.
    """
    import cProfile
    import os
    import pstats
    import shutil
    from io import StringIO
    from app.repository import DataStore, KlineRepository
    from app.services import three_theories
    from app.services.theory_checkpoints import _SWING_LOCK, _SWINGS
    from app.indicators.theory_compute import _PIVOT_PREFIXES
    from app.indicators.elliott_grammar import _geometry_cached, _price_fraction

    three_theories._ANALYSIS_WORK.clear()
    three_theories._CHART_WORK.clear()
    three_theories._F1_WORK.clear()
    with _SWING_LOCK:
        _SWINGS.clear()
    with _PIVOT_PREFIXES.lock:
        _PIVOT_PREFIXES.rows.clear()
    _geometry_cached.cache_clear()
    _price_fraction.cache_clear()
    report = {}
    with TemporaryDirectory(prefix="theory-native-profile-") as directory:
        target = Path(directory)
        for table in ("kline_daily", "adj_factor"):
            shutil.copytree(root/table, target/table, copy_function=os.link)
        store = DataStore(target, defer_database=True)
        repo = KlineRepository(store)
        try:
            if prepare_raw:
                repo.prepare_raw_market_snapshot("stock")
            for phase, day in (("cold", previous), ("append", cutoff)):
                report[phase] = {}
                for period in ("day", "week", "month"):
                    output = StringIO()
                    profiler = cProfile.Profile()
                    begin = perf_counter()
                    profiler.enable()
                    try:
                        analyze(repo, probe, day, period)
                    finally:
                        profiler.disable()
                    elapsed = perf_counter()-begin
                    stats = pstats.Stats(profiler, stream=output)
                    stages = profile_stages(stats.stats)
                    stats.strip_dirs().sort_stats("cumulative").print_stats(45)
                    report[phase][period] = {
                        "profiled_wall_ms": round(elapsed*1000, 3),
                        "stages": stages, "profile": output.getvalue(),
                    }
        finally:
            store.close()
    return {"symbol": probe, "source": "native_partition_repository",
            "timing": "profiled_diagnostic_not_acceptance",
            "inclusive_stages_overlap": True, "observations": report}


def production(args):
    """Measure user-visible wall time and a genuinely advanced close date."""
    from app.repository import DataStore, KlineRepository
    from app.services import three_theories
    from app.services.theory_archive import Archive, ReplayRepo
    from app.services.theory_checkpoints import _SWING_LOCK, _SWINGS
    from app.services.theory_market_benchmark import TZ
    from app.services.three_theories import analyze_three_theories
    from app.indicators.theory_compute import _PIVOT_PREFIXES

    profile_scan = getattr(args, "profile_scan", False)
    if profile_scan and args.enforce_targets:
        raise ValueError("性能诊断不能作为验收计时")
    scan_diagnostics = {"initial": {}, "append": {}} if profile_scan else None
    archive = Archive(args.data)
    previous, cutoff = archive.sessions[-2:]
    symbols, probes, histories = production_sample(archive, previous, cutoff)

    def analyze(repo, symbol, day, period):
        return analyze_three_theories(repo, symbol, period, datetime.combine(day, time(16), TZ),
                                      day, price_basis="qfq")

    def timed(repo, symbol, day):
        wall_start = perf_counter()
        values, timings = {}, {}
        for period in ("day", "week", "month"):
            start = perf_counter()
            values[period] = analyze(repo, symbol, day, period)
            timings[period] = perf_counter() - start
        return perf_counter() - wall_start, values, timings

    with TemporaryDirectory(prefix="theory-native-benchmark-") as tmp:
        root = Path(tmp)
        store = DataStore(root, defer_database=True)
        materialize_history(root, histories, (previous - timedelta(days=9000)).replace(day=1), end=previous)
        repo = KlineRepository(store)
        snapshot_build = None
        if not args.legacy_raw:
            started = perf_counter()
            snapshot_build = repo.prepare_raw_market_snapshot("stock")
            snapshot_build["elapsed_ms"] = round((perf_counter() - started) * 1000, 2)
        # No selected security or cache entry is shared between individual
        # query probes and the first full screening task.
        cold = [timed(repo, symbol, previous) for symbol in probes]
        cold_scan, first_rows = measure_screen(repo, symbols, previous,
            diagnostics=scan_diagnostics["initial"] if profile_scan else None)
        started = perf_counter()
        materialize_history(root, histories, cutoff, end=cutoff)
        append_ingest_ms = round((perf_counter() - started) * 1000, 2)
        append_build = None
        if not args.legacy_raw:
            started = perf_counter()
            append_build = repo.prepare_raw_market_snapshot("stock")
            append_build["elapsed_ms"] = round((perf_counter() - started) * 1000, 2)
        append = [timed(repo, symbol, cutoff) for symbol in probes]
        append_scan, next_rows = measure_screen(repo, symbols, cutoff,
            diagnostics=scan_diagnostics["append"] if profile_scan else None)
        store.close()
        native_profile = profile_native_queries(root, probes[0], previous, cutoff, analyze,
                                                prepare_raw=not args.legacy_raw)

    # Rebuild the six updated charts without the durable checkpoints or cached
    # result, then compare the complete evidence, including confirmation dates.
    three_theories._ANALYSIS_WORK.clear()
    three_theories._CHART_WORK.clear()
    three_theories._F1_WORK.clear()
    with _SWING_LOCK:
        _SWINGS.clear()
    with _PIVOT_PREFIXES.lock:
        _PIVOT_PREFIXES.rows.clear()
    differences = []
    for symbol, (_, values, _) in zip(probes, append, strict=True):
        repo = ReplayRepo(symbol, *histories[symbol], cutoff)
        for period, value in values.items():
            if digest(value) != digest(analyze(repo, symbol, cutoff, period)):
                differences.append({"symbol": symbol, "period": period})

    def target(seconds, budget):
        return {"elapsed_ms": round(seconds * 1000, 2), "budget_ms": budget, "met": seconds * 1000 <= budget}

    summary = {
        "previous_close": previous.isoformat(), "next_close": cutoff.isoformat(),
        "selected_symbols": len(symbols), "sample_sha256": digest(symbols), "query_probes": probes,
        "cold_day_query_median": target(median(parts["day"] for _, _, parts in cold), PRODUCTION_PERF_TARGETS["cold_day_query_median"]),
        "next_bar_day_query_median": target(median(parts["day"] for _, _, parts in append), PRODUCTION_PERF_TARGETS["next_bar_day_query_median"]),
        "cold_all_periods_median": target(median(total for total, _, _ in cold), PRODUCTION_PERF_TARGETS["cold_all_periods_median"]),
        "next_bar_all_periods_median": target(median(total for total, _, _ in append), PRODUCTION_PERF_TARGETS["next_bar_all_periods_median"]),
        "cold_market_screen": target(cold_scan, PRODUCTION_PERF_TARGETS["cold_market_screen"]),
        "query_timings_ms": {
            symbol: {"cold": {k: round(t * 1000, 2) for k, t in cold_run[2].items()},
                     "append": {k: round(t * 1000, 2) for k, t in append_run[2].items()}}
            for symbol, cold_run, append_run in zip(probes, cold, append, strict=True)
        },
        "next_bar_market_screen_ms": round(append_scan * 1000, 2),
        "first_screen_sha256": digest(first_rows), "next_screen_sha256": digest(next_rows),
        "first_screen_behavior_sha256": screen_behavior_digest(first_rows),
        "next_screen_behavior_sha256": screen_behavior_digest(next_rows),
        "first_screen_rows": first_rows, "next_screen_rows": next_rows,
        "next_bar_full_mismatches": differences,
        "native_query_profile": native_profile,
        "raw_snapshot_build": snapshot_build,
        "next_bar_ingest_ms": append_ingest_ms,
        "next_bar_snapshot_build": append_build,
    }
    if scan_diagnostics is not None:
        summary["profiled_diagnostic_only"] = True
        summary["screen_diagnostics"] = scan_diagnostics
    # Diagnose the actual remaining cold-compute cost, outside timed samples.
    import cProfile
    import pstats
    from io import StringIO
    three_theories._ANALYSIS_WORK.clear()
    three_theories._CHART_WORK.clear()
    three_theories._F1_WORK.clear()
    with _PIVOT_PREFIXES.lock:
        _PIVOT_PREFIXES.rows.clear()
    profiler = cProfile.Profile()
    profiler.enable()
    analyze(ReplayRepo(probes[0], *histories[probes[0]], cutoff), probes[0], cutoff, "day")
    profiler.disable()
    report = StringIO()
    profile = pstats.Stats(profiler, stream=report)
    stages = {
        "data_prepare": ("three_theories.py", "_prepare_history"),
        "adjust_prices": ("theory_price_basis.py", "project_prices_batch"),
        "chan": ("three_theories.py", "_calculate_chan"),
        "gann": ("three_theories.py", "_calculate_gann"),
        "wave_search": ("elliott_grammar.py", "parse_wave_grammar"),
        "wave_scenarios": ("elliott.py", "wave_scenarios"),
        "wave_cross_period": ("three_theories.py", "_cross_period_wave"),
        "forward_evidence": ("theory_forecasts.py", "build_forecast"),
    }
    summary["single_probe_inclusive_stage_ms"] = {
        label: round(sum(values[3]*1000 for (filename, _, name), values in profile.stats.items()
                         if Path(filename).name == file and name == call),2)
        for label,(file,call) in stages.items()
    }
    profile.strip_dirs().sort_stats("cumulative").print_stats(30)
    summary["cold_cpu_profile"] = report.getvalue()
    summary["cold_cpu_profile_source"] = "in_memory_replay_not_native_repository"
    summary["failed_performance_targets"] = production_performance_failures(summary)
    Path(args.output).write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if differences or (args.enforce_targets and summary["failed_performance_targets"]):
        raise SystemExit(1)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest="action",required=True)
    p=sub.add_parser("run")
    for arg in ("data", "mode", "output"):
        p.add_argument("--" + arg, required=True)
    p.add_argument("--shard", type=int, required=True)
    p.add_argument("--shards", type=int, default=15)
    p=sub.add_parser("merge")
    for arg in ("baseline", "current", "output"):
        p.add_argument("--" + arg, required=True)
    p = sub.add_parser("production")
    p.add_argument("--data", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--legacy-raw", action="store_true", help="Measure without prebuilt raw read model")
    p.add_argument("--profile-scan", action="store_true", help="Profile sampled workers; not for acceptance timing")
    p.add_argument("--enforce-targets", action="store_true", help="Fail if any recorded production latency exceeds its target")
    args=parser.parse_args()
    {"run": run, "merge": merge, "production": production}[args.action](args)
