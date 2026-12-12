"""Single-machine full archive universe acceptance. Never substitute a sample."""
import argparse
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

import polars as pl

from app.repository import DataStore, KlineRepository
from app.services.theory_archive import Archive, archive_symbol
from app.services.theory_screener import TheoryScreenRequest, published, result, submit
from scripts.benchmark_theory_batch import screen_behavior_digest


def stage_archive(archive, root):
    """Bound memory by batches of 64 instruments and one calendar year."""
    stage = root / "stage"
    stage.mkdir()
    names = sorted(archive.instruments)
    for offset in range(0, len(names), 64):
        rows, factors = [], []
        for name in names[offset:offset+64]:
            bars, events = archive.load(name)
            symbol = archive_symbol(name)
            rows.extend({"symbol": symbol, **row} for row in bars)
            factors.extend({"symbol": symbol, **event} for event in events)
        if rows:
            for (year,), frame in pl.DataFrame(rows).with_columns(
                    pl.col("date").dt.year().alias("year")).partition_by("year", as_dict=True).items():
                folder = stage / str(year)
                folder.mkdir(exist_ok=True)
                frame.drop("year").write_parquet(folder / f"{offset}.parquet")
        if factors:
            pl.DataFrame(factors).write_parquet(stage / f"factor-{offset}.parquet")
    return stage


def ingest(stage, root, cutoff, *, after=None):
    for folder in sorted(stage.iterdir()):
        if not folder.is_dir() or int(folder.name) > cutoff.year:
            continue
        if after is not None and int(folder.name) < after.year:
            continue
        query = pl.scan_parquet(sorted(folder.glob("*.parquet")))
        query = query.filter(pl.col("date") <= cutoff)
        if after is not None:
            query = query.filter(pl.col("date") > after)
        for (day,), frame in query.collect().partition_by("date", as_dict=True).items():
            target = root / "kline_daily" / f"date={day}"
            target.mkdir(parents=True, exist_ok=True)
            frame.write_parquet(target / "part.parquet")
    factors = root / "adj_factor"
    factors.mkdir(exist_ok=True)
    pl.scan_parquet(sorted(stage.glob("factor-*.parquet"))).filter(
        pl.col("trade_date") <= cutoff).collect().write_parquet(factors / "all.parquet")


def scan(repo, cutoff, *, timeout, force=False, profile=False):
    request = TheoryScreenRequest(as_of=cutoff)
    started = perf_counter()
    diagnostics = {} if profile else None
    task = submit(repo, request, None, bypass_snapshot=force, diagnostics=diagnostics)
    while True:
        value = result(repo, task["task_id"])
        if value and value["done"]:
            break
        if perf_counter() - started > timeout:
            from app.services.theory_screener import cancel
            cancel(repo, task["task_id"])
            return {"elapsed_ms": round((perf_counter()-started)*1000, 2),
                    "complete": False, "error": "验收超时", "total": task["total"],
                    "processed": (value or {}).get("processed", 0)}
        sleep(0.25)
    elapsed = round((perf_counter()-started)*1000, 2)
    report = {"elapsed_ms": elapsed, "complete": value["complete"],
              "total": value["total"], "processed": value["processed"],
              "errors": value["errors"], "absent": value["absent"], "error": value["error"]}
    if diagnostics is not None:
        report["diagnostics"] = diagnostics
    if value["complete"]:
        report["behavior_sha256"] = screen_behavior_digest(value["rows"])
        start = perf_counter()
        durable = published(repo, request)
        report["published_read_ms"] = round((perf_counter()-start)*1000, 2)
        report["published"] = bool(durable and durable["snapshot_state"] == "current"
                                   and screen_behavior_digest(durable["rows"]) == report["behavior_sha256"])
    return report


def main(args):
    archive = Archive(args.data)
    previous, cutoff = archive.sessions[-2:]
    output = Path(args.output)
    report = {"archive_instruments": len(archive.instruments), "previous": str(previous),
              "cutoff": str(cutoff), "profiled_diagnostic_only": args.profile, "acceptance_targets_ms": {"initial": 300000, "daily": 60000,
                                                                "published_read": 20}}
    def save():
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    with TemporaryDirectory(prefix="full-market-", dir=args.workdir) as tmp:
        root = Path(tmp)
        stage = stage_archive(archive, root)
        started = perf_counter()
        ingest(stage, root, previous)
        report["initial_ingest_ms"] = round((perf_counter()-started)*1000, 2)
        store = DataStore(root, defer_database=True)
        repo = KlineRepository(store)
        try:
            start = perf_counter()
            report["initial_build"] = repo.prepare_raw_market_snapshot("stock")
            report["initial_build"]["elapsed_ms"] = round((perf_counter()-start)*1000, 2)
            save()
            report["initial"] = scan(repo, previous, timeout=args.timeout, profile=args.profile)
            save()
            if not report["initial"]["complete"]:
                raise SystemExit(1)
            start = perf_counter()
            ingest(stage, root, cutoff, after=previous)
            report["daily_ingest_ms"] = round((perf_counter()-start)*1000, 2)
            start = perf_counter()
            report["daily_build"] = repo.prepare_raw_market_snapshot("stock")
            report["daily_build"]["elapsed_ms"] = round((perf_counter()-start)*1000, 2)
            report["daily"] = scan(repo, cutoff, timeout=args.timeout, profile=args.profile)
            save()
            if not report["daily"]["complete"]:
                raise SystemExit(1)
        finally:
            store.close()
        # Independent store and fresh process-local caches, with exactly the
        # same canonical archive and no previous structure checkpoints.
        clean = root / "clean"
        clean.mkdir()
        for name in ("kline_daily", "adj_factor"):
            shutil.copytree(root/name, clean/name)
        # Clear shared results and pivot caches before independent replay.
        from app.indicators.theory_compute import _PIVOT_PREFIXES
        from app.services import three_theories
        from app.services.theory_checkpoints import _SWING_LOCK, _SWINGS
        for cache in (three_theories._ANALYSIS_WORK, three_theories._CHART_WORK, three_theories._F1_WORK):
            cache.clear()
        with _PIVOT_PREFIXES.lock:
            _PIVOT_PREFIXES.rows.clear()
        with _SWING_LOCK:
            _SWINGS.clear()
        store = DataStore(clean, defer_database=True)
        try:
            repo = KlineRepository(store)
            repo.prepare_raw_market_snapshot("stock")
            report["independent"] = scan(repo, cutoff, timeout=args.timeout, force=True, profile=args.profile)
        finally:
            store.close()
        report["exact_match"] = bool(report["independent"]["complete"] and
            report["daily"]["behavior_sha256"] == report["independent"]["behavior_sha256"])
        report["met"] = {
            "initial": report["initial_build"]["elapsed_ms"] + report["initial"]["elapsed_ms"] <= 300000,
            "daily": report["daily_ingest_ms"] + report["daily_build"]["elapsed_ms"] + report["daily"]["elapsed_ms"] <= 60000,
            "published_read": all(report[phase].get("published") and report[phase]["published_read_ms"] <= 20
                                  for phase in ("initial", "daily")),
            "exact_match": report["exact_match"],
        }
        save()
        if not all(report["met"].values()):
            raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--workdir", required=True)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--profile", action="store_true", help="Sample worker stages; never use these timings as acceptance")
    main(parser.parse_args())
