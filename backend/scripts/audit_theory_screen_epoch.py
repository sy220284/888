"""Fixed archive: verify close + two updates against independent cold replays.

Sharding bounds history memory. The merger enforces exact universe assignment;
parallel-shard duration is not described as single-machine market latency.
"""
import argparse
import json
from datetime import datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

from app.repository import DataStore, KlineRepository
from app.services import theory_screener
from app.services.theory_archive import Archive, archive_symbol
from app.services.theory_market_benchmark import TZ
from benchmark_theory_batch import digest, materialize_history


def _write(path, result):
    Path(path).write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n")


def _screen(repo, cutoff, basis):
    request=theory_screener.TheoryScreenRequest(as_of=cutoff, price_basis=basis)
    theory_screener.cn_now=lambda: datetime.combine(cutoff,time(16),TZ)
    started=perf_counter()
    try:
        task=theory_screener.submit(repo,request,None)["task_id"]
    except ValueError as exc:
        if str(exc)!="所选收盘日没有可分析证券":
            raise
        return {}, {}, {"compute_ms":0, "read_ms":0}
    deadline=started+1800
    while True:
        live=theory_screener.result(repo,task)
        if live is None or perf_counter()>deadline:
            raise RuntimeError("未取得选股终态")
        if live["done"]:
            break
        sleep(.03)
    if not live["complete"]:
        raise RuntimeError(live["error"])
    elapsed=perf_counter()-started
    start=perf_counter()
    sealed=theory_screener.published(repo,request)
    read=perf_counter()-start
    if (not sealed or sealed["snapshot_state"]!="current" or sealed["rows"]!=live["rows"]
            or sealed["errors"]!=live["errors"]):
        raise RuntimeError("已发布快照与任务结果不一致")
    return {r["symbol"]:r for r in sealed["rows"]}, sealed["errors"], {
        "compute_ms":round(elapsed*1000,2), "read_ms":round(read*1000,2)}


def run(args, archive):
    members=sorted(archive.instruments)[args.shard::args.shards]
    days=archive.sessions[-3:]
    start=perf_counter()
    histories={archive_symbol(s):archive.load(s) for s in members}
    slices={day:{s for s,(rows,_) in histories.items() if day in {r["date"] for r in rows[-3:]}}
            for day in days}
    with TemporaryDirectory(prefix="theory-screen-epoch-") as tmp:
        root=Path(tmp)
        warm_store=DataStore(root/"warm",defer_database=True)
        materialize_history(warm_store.data_dir,histories,(days[0]-timedelta(days=9000)).replace(day=1))
        warm=KlineRepository(warm_store)
        prepare=perf_counter()-start
        results=[]
        for index, day in enumerate(days):
            left, left_errors, timing=_screen(warm,day,args.basis)
            if set(left)|set(left_errors)!=slices[day] or set(left)&set(left_errors):
                raise ValueError(f"快照证券覆盖与当日归档不同：{day}")
            differences=[]
            differing_fields={}
            if index:
                # Separate DATA roots (hence separate disk caches) even when
                # raw Parquet is shared. Clear process-local results as well.
                from app.services import three_theories
                from app.services.theory_checkpoints import _SWING_LOCK, _SWINGS
                from app.indicators.theory_compute import _PIVOT_PREFIXES
                for cache in (three_theories._ANALYSIS_WORK,three_theories._CHART_WORK,three_theories._F1_WORK):
                    cache.clear()
                with _SWING_LOCK:
                    _SWINGS.clear()
                with _PIVOT_PREFIXES.lock:
                    _PIVOT_PREFIXES.rows.clear()
                with TemporaryDirectory(dir=root) as scratch:
                    # Use directory copies, including on platforms where
                    # links are unavailable to an unprivileged CI worker.
                    from shutil import copytree
                    cold_store=DataStore(Path(scratch),defer_database=True)
                    for name in ("kline_daily","adj_factor"):
                        copytree(warm_store.data_dir/name,cold_store.data_dir/name,dirs_exist_ok=True)
                    try:
                        right,right_errors,cold_timing=_screen(KlineRepository(cold_store),day,args.basis)
                    finally:
                        cold_store.close()
                if set(right)|set(right_errors)!=slices[day] or set(right)&set(right_errors):
                    raise ValueError(f"冷重算证券覆盖与当日归档不同：{day}")
                differences=[s for s in sorted(set(left)|set(right)|set(left_errors)|set(right_errors))
                             if (left.get(s),left_errors.get(s))!=(right.get(s),right_errors.get(s))]
                differing_fields={s:sorted(k for k in set(left.get(s,{}))|set(right.get(s,{}))
                                            if left.get(s,{}).get(k)!=right.get(s,{}).get(k))
                                  for s in differences[:12]}
                timing["cold_recompute_ms"]=cold_timing["compute_ms"]
            results.append({"date":day.isoformat(),"eligible":len(slices[day]),"rows":len(left),
                            "errors":left_errors,"differences":differences,"differing_fields":differing_fields,"timing":timing,
                            "row_digest":digest(left)})
        warm_store.close()
    result={"shard":args.shard,"shards":args.shards,"members":members,
            "archive_sha256":args.archive_sha,"basis":args.basis,"prepare_ms":round(prepare*1000,2),
            "dates":results}
    _write(args.output,result)
    return not any(row["differences"] for row in results)


def merge(args, archive):
    sources=sorted(archive.instruments)
    shards=[json.loads(p.read_text()) for p in sorted(Path(args.reports).glob("shard-*.json"))]
    modes={r["basis"] for r in shards}
    if len(modes)!=1 or len(shards)!=args.shards or {r["shard"] for r in shards}!=set(range(args.shards)):
        raise ValueError("分片或口径不完整")
    days=[day.isoformat() for day in archive.sessions[-3:]]
    for row in shards:
        if (row["shards"]!=args.shards or row["archive_sha256"]!=args.archive_sha
                or row["members"]!=sources[row["shard"]::args.shards]
                or [d["date"] for d in row["dates"]]!=days):
            raise ValueError("分片行情、日期或证券全集不一致")
    result={"symbols":len(sources),"shards":args.shards,"basis":next(iter(modes)),
            "archive_sha256":args.archive_sha,
            "dates":[{"date":days[i],"eligible":sum(r["dates"][i]["eligible"] for r in shards),
                      "rows":sum(r["dates"][i]["rows"] for r in shards),
                      "data_errors":sum(len(r["dates"][i]["errors"]) for r in shards),
                      "mismatches":[s for r in shards for s in r["dates"][i]["differences"]]}
                     for i in range(len(days))]}
    _write(args.output,result)
    return not any(row["mismatches"] for row in result["dates"])


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--data",required=True)
    parser.add_argument("--output",required=True)
    parser.add_argument("--archive-sha",required=True)
    parser.add_argument("--shard",type=int,default=0)
    parser.add_argument("--shards",type=int,default=96)
    parser.add_argument("--basis",choices=("raw","qfq"),default="qfq")
    parser.add_argument("--reports")
    args=parser.parse_args()
    if not 0<=args.shard<args.shards:
        parser.error("分片编号无效")
    archive=Archive(args.data)
    if not (merge(args,archive) if args.reports else run(args,archive)):
        raise SystemExit("同一截面增量与独立冷重算差异非零")


if __name__=="__main__":
    main()
