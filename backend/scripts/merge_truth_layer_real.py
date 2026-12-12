"""Merge frozen truth replay shards; no averaging of precomputed rates."""
import argparse
from collections import Counter
from datetime import date
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services.theory_archive import Archive, archive_symbol
from app.services.theory_market_benchmark import sample_symbols
from app.services.theory_paired_evidence import summarize_evidence_pairs
from app.services.theory_truth_metrics import main_table_fdr, sample_medians, truth_counters, truth_rates
from scripts.evaluate_truth_layer_real import month_end_cutoffs, rank_summary

SEGMENTS=("tuning","holdout")
COUNTERS=("symbols_attempted","symbols_loaded","load_error","observations_evaluated",
          "ineligible_cutoffs","stale_daily","analysis_error")


def merge_reports(reports, expected_symbols, expected_cutoffs, commit, archive_sha, *,
                  stride="month", split="2026-03-31", shifts=20):
    count=len(reports)
    if not count:
        raise ValueError("缺少真值分片")
    by_shard={r["panel"]["shard"]:(r,pairs) for r,pairs in reports}
    if len(by_shard)!=count or set(by_shard)!=set(range(count)):
        raise ValueError("真值分片重复或缺失")
    algorithm = reports[0][0].get("algorithm_sha256")
    profile = {"period":"day","price_basis":"qfq","bi_standard":"81"}
    if not algorithm:
        raise ValueError("缺少算法指纹")
    coverage=Counter()
    segment_counts=Counter()
    metrics={name:truth_counters() for name in SEGMENTS}
    samples={name:[] for name in SEGMENTS}
    trials={}
    events=[]
    evaluated=[]
    for shard,(r,pairs) in sorted(by_shard.items()):
        p=r["panel"]
        assigned=expected_symbols[shard::count]
        if (r.get("algorithm_sha256") != algorithm or r.get("profile") != profile
                or r["schema"]!=3 or r["commit"]!=commit or p["archive_sha256"]!=archive_sha
                or r["shifts"]!=shifts or r["controls_seed"]!="sha256:20261204+archive_symbol"
                or p["shards"]!=count or p["universe_count"]!=len(expected_symbols)
                or p["symbols"]!=assigned or p["cutoffs"]!=expected_cutoffs
                or p["stride"]!=stride or p["split_date"]!=split):
            raise ValueError(f"真值分片 {shard} 行情、版本或网格不一致")
        c=p["coverage"]
        if set(c)!=set(COUNTERS) or any(type(v) is not int or v<0 for v in c.values()):
            raise ValueError("真值覆盖统计无效")
        if (c["symbols_attempted"]!=len(assigned) or c["symbols_loaded"]!=len(assigned)
                or c["load_error"] or c["analysis_error"] or p["errors"]):
            raise ValueError(f"真值分片 {shard} 有加载或计算错误")
        if sum(c[k] for k in ("observations_evaluated","ineligible_cutoffs","stale_daily","analysis_error"))!=len(assigned)*len(expected_cutoffs):
            raise ValueError("真值观察网格缺失")
        if sum(p["evaluated_by_segment"].values())!=c["observations_evaluated"]:
            raise ValueError("留后分段计数不一致")
        if not set(p["evaluated_symbols"]).issubset(assigned) or len(set(p["evaluated_symbols"]))!=len(p["evaluated_symbols"]):
            raise ValueError("真值证券集合不一致")
        coverage.update(c)
        segment_counts.update(p["evaluated_by_segment"])
        evaluated.extend(p["evaluated_symbols"])
        state=r["merge_state"]
        for segment in SEGMENTS:
            for key, values in state["metrics"][segment].items():
                metrics[segment][key].update(values)
            samples[segment].extend(state["samples"][segment])
        for tolerance, segments in state["tolerance_metrics"].items():
            target=trials.setdefault(tolerance,{name:truth_counters() for name in SEGMENTS})
            for segment in SEGMENTS:
                for key,values in segments[segment].items():
                    target[segment][key].update(values)
        valid={archive_symbol(s) for s in assigned}
        if len(pairs)!=r["gann_ab"]["events"] or any(row["symbol"] not in valid for row in pairs):
            raise ValueError("江恩配对明细与分片不一致")
        events.extend(pairs)
    if any(segment_counts[name]<=0 for name in SEGMENTS):
        raise ValueError("调参或留后区间没有有效观察")
    merged = {
        "schema":3,"commit":commit,"archive_sha256":archive_sha,
        "algorithm_sha256":algorithm,"profile":profile,
        "scope":"real qfq day observations; main rates descriptive with BH-FDR q values; paired block inference separate",
        "manual_label_status":"not_evaluated_by_this_replay",
        "symbols":expected_symbols,"evaluated_symbols":sorted(evaluated),
        "cutoffs":expected_cutoffs,"stride":stride,"split_date":split,"shifts":shifts,
        "coverage":dict(coverage),"evaluated_by_segment":dict(segment_counts),
        "segments":{name:{"rates":truth_rates(metrics[name]),
                          "chan_medians":sample_medians(samples[name])} for name in SEGMENTS},
        "tuning_trials":[{"tolerance":float(t),**{name:rank_summary(v[name]) for name in SEGMENTS}}
                         for t,v in sorted(trials.items(),key=lambda pair:float(pair[0]))],
        "gann_ab":{"events":len(events),"by_cell":summarize_evidence_pairs(events),
                   "scope":"same denominator h5, abstention=0; block/BY exploratory"},
    }
    merged["truth_fdr"] = main_table_fdr(
        {name: merged["segments"][name]["rates"] for name in SEGMENTS})
    return merged, events


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--data",required=True)
    ap.add_argument("--reports",required=True)
    ap.add_argument("--output",required=True)
    ap.add_argument("--archive-sha",required=True)
    ap.add_argument("--commit",required=True)
    ap.add_argument("--start",type=date.fromisoformat,required=True)
    ap.add_argument("--end",type=date.fromisoformat,required=True)
    ap.add_argument("--split",type=date.fromisoformat,required=True)
    ap.add_argument("--stride",choices=("day","month","quarter","year"),default="month")
    ap.add_argument("--all-symbols",action="store_true")
    ap.add_argument("--per-exchange",type=int,default=50)
    ap.add_argument("--shards",type=int,required=True)
    args=ap.parse_args()
    if args.per_exchange < 1:
        ap.error("--per-exchange must be positive")
    archive=Archive(args.data)
    symbols=sorted(archive.instruments) if args.all_symbols else sample_symbols(archive.instruments,args.per_exchange)
    cutoffs=([d for d in archive.sessions if args.start <= d <= args.end] if args.stride=="day"
             else month_end_cutoffs(archive.sessions,args.start,args.end))
    if args.stride=="quarter":
        cutoffs=[d for d in cutoffs if d.month%3==0]
    elif args.stride=="year":
        cutoffs=[d for d in cutoffs if d.month==12]
    paths=sorted(Path(args.reports).rglob("truth-*.json"))
    paths=[p for p in paths if not p.name.endswith(".partial.json")]
    if len(paths)!=args.shards:
        raise ValueError("真值分片数不符合固定计划")
    reports=[(json.loads(p.read_text()),[json.loads(line) for line in Path(str(p)+".gann-ab.jsonl").read_text().splitlines()]) for p in paths]
    merged,pairs=merge_reports(reports,symbols,[d.isoformat() for d in cutoffs],args.commit,args.archive_sha,
                               stride=args.stride,split=args.split.isoformat())
    Path(args.output).write_text(json.dumps(merged,ensure_ascii=False,indent=2)+"\n")
    Path(args.output+".gann-ab.jsonl").write_text("".join(json.dumps(row,ensure_ascii=False)+"\n" for row in pairs))
    print(json.dumps({"coverage":merged["coverage"],"evaluated_by_segment":merged["evaluated_by_segment"],
                      "gann_ab":merged["gann_ab"]},ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
