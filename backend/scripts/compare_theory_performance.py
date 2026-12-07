"""Same-runner cross-version regression gate; keep absolute SLO separate."""
import json
import math
from pathlib import Path
from statistics import median
import sys

METRICS = ("cold_day_query_median", "next_bar_day_query_median",
           "cold_all_periods_median", "next_bar_all_periods_median",
           "cold_market_screen", "next_bar_market_screen_ms")
IDENTITY = ("previous_close", "next_close", "sample_sha256", "query_probes",
            "selected_symbols")
BEHAVIOR = ("first_screen_behavior_sha256", "next_screen_behavior_sha256")


def compare(old, new, tolerance=0.05):
    if len(old) != 2 or len(new) != 2:
        raise ValueError("要求同机两轮交叉对照")
    for report in (*old, *new):
        if any(report[k] != old[0][k] for k in IDENTITY):
            raise ValueError("行情或证券范围不一致")
        if report["next_bar_full_mismatches"]:
            raise ValueError("新增行情与独立重算不一致")
    for k in BEHAVIOR:
        if len({report[k] for report in (*old, *new)}) != 1:
            key = k.replace("_behavior_sha256", "_rows")
            if all(key in report for report in (*old, *new)):
                # Keep proof fields except algorithm version. Compare each symbol.
                def normalize(rows):
                    return {r["symbol"]: {**r, "chart_proof": {name:value for name,value in r.get("chart_proof",{}).items()
                                   if name!="algorithm_sha256"}} for r in rows}
                reference = normalize(old[0][key])
                diffs = set()
                for other in (*old[1:], *new):
                    actual = normalize(other[key])
                    diffs.update(s for s in reference.keys() | actual.keys() if reference.get(s)!=actual.get(s))
                raise ValueError(f"筛选行为发生变化: {k}; 差异证券 {len(diffs)}: {', '.join(sorted(diffs))}")
            raise ValueError(f"筛选行为发生变化: {k}")
    metrics, regressions = {}, []
    for key in METRICS:
        def values(reports):
            vals = [r[key] if key.endswith("_ms") else r[key]["elapsed_ms"] for r in reports]
            if not all(math.isfinite(v) and v > 0 for v in vals):
                raise ValueError(f"无效性能样本: {key}")
            return vals
        before, after = values(old), values(new)
        ratio = median(after) / median(before)
        # Both paired rounds must regress beyond the noise margin before
        # declaring a sustained regression. Keep all raw values for review.
        failed = ratio > 1+tolerance and all(b > a*(1+tolerance) for a,b in zip(before,after))
        metrics[key] = {"baseline_ms": before, "current_ms": after,
                        "ratio": ratio, "regressed": failed}
        if failed:
            regressions.append(key)
    return {"metrics": metrics, "regressions": regressions}


def main(folder):
    root = Path(folder)
    old, new = ([json.loads((root / f"{name}-{i}.json").read_text()) for i in (1,2)]
                for name in ("baseline", "current"))
    report = compare(old, new)
    (root / "comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["regressions"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main(sys.argv[1])
