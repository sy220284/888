"""Only a complete, current-algorithm daily truth report is displayed."""
import json
import re
from math import isfinite
from pathlib import Path

from app.services.theory_structure_store import code_version

PROFILE = {"period": "day", "price_basis": "qfq", "bi_standard": "81"}


def _rate(value):
    if type(value) not in (int, float) or not isfinite(value) or not 0 <= value <= 1:
        raise ValueError("invalid rate")
    return value


def current_report(repo):
    file = Path(repo.store.data_dir) / "theory-truth-report.json"
    try:
        report = json.loads(file.read_text(encoding="utf-8"))
        if (report["schema"] != 3 or report["profile"] != PROFILE or report["stride"] != "day"
                or report["algorithm_sha256"] != code_version()
                or not re.fullmatch(r"[0-9a-f]{64}", report["archive_sha256"])):
            raise ValueError("report scope")
        coverage = report["coverage"]
        symbols, cutoffs = report["symbols"], report["cutoffs"]
        counts = report["evaluated_by_segment"]
        if (not symbols or not cutoffs or len(set(symbols)) != len(symbols) or len(set(cutoffs)) != len(cutoffs)
                or set(counts) != {"tuning", "holdout"} or any(type(n) is not int or n <= 0 for n in counts.values())
                or coverage["load_error"] or coverage["analysis_error"]
                or coverage["symbols_attempted"] != len(symbols) or coverage["symbols_loaded"] != len(symbols)
                or coverage["observations_evaluated"] != sum(counts.values())
                or sum(coverage[k] for k in ("observations_evaluated","ineligible_cutoffs","stale_daily")) != len(symbols)*len(cutoffs)):
            raise ValueError("incomplete grid")
        cells = report["truth_fdr"]["cells"]
        if report["truth_fdr"]["threshold"] != 0.05:
            raise ValueError("invalid correction")
        for cell in cells:
            if (cell["segment"] not in counts or type(cell["n"]) is not int or cell["n"] < 1
                    or not isinstance(cell["passes"], bool)
                    or (cell["q_value"] is None and cell["passes"])):
                raise ValueError("invalid cell")
            if cell["q_value"] is not None and cell["passes"] != (_rate(cell["q_value"]) < 0.05):
                raise ValueError("inconsistent correction")
        segments = {}
        for segment in ("tuning","holdout"):
            rates = report["segments"][segment]["rates"]
            clean = {}
            for key in ("elliott_rank_primary","elliott_rank_co_leader","gann_time_all"):
                row = rates.get(key, {})
                if key.startswith("elliott"):
                    n = row.get("eligible",0)
                    if type(n) is not int or n < 0:
                        raise ValueError("invalid denominator")
                    if n:
                        clean[key] = {"n":n,"rate":_rate(row["target_first_rate"])}
                elif row.get("matched_windows",0):
                    n = row["matched_windows"]
                    if type(n) is not int or n < 1:
                        raise ValueError("invalid denominator")
                    clean[key] = {"n":n,"rate":_rate(row["matched_hit_rate"]),"baseline":_rate(row["baseline_rate"])}
            for bucket in ("early_chan_watch", "early_chan_strengthening",
                           "early_elliott_structure_watch", "early_gann_minor_direction",
                           "early_gann_main_direction"):
                row = rates.get(bucket, {})
                for horizon in (5, 10, 20):
                    n = row.get(f"h{horizon}_n", 0)
                    if type(n) is not int or n < 0:
                        raise ValueError("invalid early denominator")
                    if not n:
                        continue
                    hit = row[f"h{horizon}_hit"]
                    paired = row.get(f"h{horizon}_paired_n", 0)
                    if type(hit) is not int or not 0 <= hit <= n or type(paired) is not int or not 0 <= paired <= n:
                        raise ValueError("invalid early outcome")
                    value = {"n": n, "rate": hit / n}
                    if paired:
                        a = row[f"h{horizon}_paired_signal_hit"]
                        b = row[f"h{horizon}_paired_momentum_hit"]
                        if any(type(x) is not int or not 0 <= x <= paired for x in (a, b)):
                            raise ValueError("invalid paired outcome")
                        value.update(paired_n=paired, paired_rate=a/paired, baseline=b/paired)
                    clean[f"{bucket}_h{horizon}"] = value
            segments[segment] = clean
        return {"status":"verified", "profile":PROFILE, "algorithm_sha256":report["algorithm_sha256"],
                "observations":sum(counts.values()), "segments":segments,
                "fdr":{"passing":sum(c["passes"] for c in cells),"total":len(cells)}}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {"status":"unavailable"}
