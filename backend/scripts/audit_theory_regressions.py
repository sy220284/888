"""Replay every changed security against the pinned archive, without approving changes.

The output is a review packet, not an independent structural label or a
performance pass. It preserves both dates, prior fields, exact replay
comparison, and the current direction selection's causal evidence.
"""
import argparse
import json
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from app.services.theory_archive import Archive, ReplayRepo
from app.services.theory_screener import screen_row
from app.services.three_theories import analyze_three_theories
from scripts.compare_theory_performance import BEHAVIOR, _normalize, _field_differences


def changed_cases(comparison):
    for behavior in BEHAVIOR:
        pairs = comparison["behavior"].get(behavior, {})
        cases = {}
        for name, pair in pairs.items():
            if pair["kind"] != "cross_version":
                continue
            for difference in pair["differences"]:
                cases.setdefault(difference["symbol"], {})[name] = difference["fields"]
        for symbol in sorted(cases):
            yield behavior, symbol, cases[symbol]


def replay(folder, archive, output):
    reports = {}
    for name in ("baseline", "current"):
        for i in (1, 2):
            reports[f"{name}-{i}"] = json.loads((folder / f"{name}-{i}.json").read_text())
    comparison = json.loads((folder / "comparison.json").read_text())
    history = {}
    cases = []
    for behavior, symbol, changes in changed_cases(comparison):
        phase = "first" if behavior.startswith("first") else "next"
        report = reports["current-1"]
        cutoff = date.fromisoformat(report["previous_close" if phase == "first" else "next_close"])
        key = f"{phase}_screen_rows"
        code, exchange = symbol.split(".")
        if symbol not in history:
            history[symbol] = archive.load(exchange + code)
        repo = ReplayRepo(symbol, *history[symbol], cutoff)
        payload = analyze_three_theories(repo, symbol, "day",
                                        datetime.combine(cutoff, time(16), ZoneInfo("Asia/Shanghai")),
                                        cutoff, price_basis="qfq")
        actual = _normalize([screen_row(payload, cutoff)])[symbol]
        expected = _normalize(report[key])[symbol]
        forecast = payload.get("forecast") or {}
        f1 = (payload.get("chan") or {}).get("f1") or {}
        levels = f1.get("levels") or []
        cases.append({
            "phase": phase, "cutoff": cutoff.isoformat(), "symbol": symbol,
            "changes": changes,
            "replays_current_artifact": actual == expected,
            "replay_differences": list(_field_differences(expected, actual)),
            "actual": actual,
            "wave_selection_status": forecast.get("elliott_selection_status"),
            "wave_candidates": forecast.get("elliott", []),
            "wave_context": forecast.get("wave_context"),
            "f1_status": f1.get("status"), "f1_movements": levels[0]["movements"] if levels else [],
            "f1_segments": f1.get("segments", []),
            "independent_review": "pending",
        })
    result = {"schema": "theory-regression-review-v1", "cases": cases,
              "replayed": sum(c["replays_current_artifact"] for c in cases),
              "independent_review_pending": len(cases)}
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(f"复现 {result['replayed']}/{len(cases)}，待独立标注 {len(cases)}")
    if result["replayed"] != len(cases):
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    replay(args.reports, Archive(args.data), args.output)
