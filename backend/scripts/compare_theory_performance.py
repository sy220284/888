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


def _normalize(rows):
    result = {}
    for row in rows:
        symbol = row["symbol"]
        if symbol in result:
            raise ValueError(f"重复筛选证券: {symbol}")
        result[symbol] = {
            **row, "chart_proof": {
                k: v for k, v in row.get("chart_proof", {}).items()
                if k != "algorithm_sha256"
            }
        }
    return result


def _field_differences(before, after, path=""):
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            child = f"{path}.{key}" if path else key
            if key not in before or key not in after:
                yield {"path": child, "before": before.get(key), "after": after.get(key),
                       "before_present": key in before, "after_present": key in after}
            else:
                yield from _field_differences(before[key], after[key], child)
    elif before != after:
        yield {"path": path, "before": before, "after": after}


def audit(old, new, tolerance=0.05):
    if len(old) != 2 or len(new) != 2:
        raise ValueError("要求同机两轮交叉对照")
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("无效性能容差")
    errors = []
    named = dict(zip(("baseline-1", "baseline-2", "current-1", "current-2"), (*old, *new)))
    for name, report in named.items():
        if any(report[k] != old[0][k] for k in IDENTITY):
            errors.append(f"行情或证券范围不一致: {name}")
        if report["next_bar_full_mismatches"]:
            errors.append(f"新增行情与独立重算不一致: {name}")
    behavior = {}
    for k in BEHAVIOR:
        key = k.replace("_behavior_sha256", "_rows")
        comparisons = {}
        symbols = set()
        pairs = (("baseline-1", "baseline-2"), ("current-1", "current-2"),
                 ("baseline-1", "current-1"), ("baseline-2", "current-2"))
        for left, right in pairs:
            before, after = named[left], named[right]
            changed = before[k] != after[k]
            differences = []
            if key in before and key in after:
                reference, actual = _normalize(before[key]), _normalize(after[key])
                for symbol in sorted(reference.keys() | actual.keys()):
                    if symbol not in reference or symbol not in actual:
                        fields = [{"path": "", "before": reference.get(symbol), "after": actual.get(symbol)}]
                    else:
                        fields = list(_field_differences(reference[symbol], actual[symbol]))
                    if fields:
                        differences.append({"symbol": symbol, "fields": fields})
                        symbols.add(symbol)
            if changed or differences:
                comparisons[f"{left}:{right}"] = {
                    "kind": "repeatability" if left.split("-")[0] == right.split("-")[0] else "cross_version",
                    "digest_changed": changed, "differences": differences,
                }
        if comparisons:
            behavior[k] = comparisons
            suffix = f"; 差异证券 {len(symbols)}: {', '.join(sorted(symbols))}" if symbols else ""
            errors.append(f"筛选行为发生变化: {k}{suffix}")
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
    return {"metrics": metrics, "regressions": regressions,
            "behavior": behavior, "errors": errors,
            "append_mismatches": {n: r["next_bar_full_mismatches"] for n, r in named.items()}}


def compare(old, new, tolerance=0.05):
    report = audit(old, new, tolerance)
    if report["errors"]:
        raise ValueError("; ".join(report["errors"]))
    return report


def main(folder):
    root = Path(folder)
    old, new = ([json.loads((root / f"{name}-{i}.json").read_text()) for i in (1,2)]
                for name in ("baseline", "current"))
    report = audit(old, new)
    (root / "comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps({k: report[k] for k in ("metrics", "regressions", "errors")}, ensure_ascii=False, indent=2))
    if report["errors"] or report["regressions"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main(sys.argv[1])
