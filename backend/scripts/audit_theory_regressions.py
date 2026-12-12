"""Replay every changed security against the pinned archive, without approving changes.

The output is a review packet, not an independent structural label or a
performance pass. It preserves both dates, prior fields, exact replay
comparison, and the current direction selection's causal evidence.
"""
import argparse
import json
from datetime import date, datetime, time, timedelta
from hashlib import sha256
import re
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


def build_regression_blind_pack(review, archive, archive_sha):
    """Use only cutoff price prefixes, never predicted directions or version labels."""
    from app.services.three_theories import _prepare_history
    if not re.fullmatch(r"[0-9a-f]{64}", archive_sha):
        raise ValueError("固定行情归档摘要无效")
    charts, cases = {}, []
    history = {}
    for item in review["cases"]:
        symbol, cutoff = item["symbol"], date.fromisoformat(item["cutoff"])
        identity = f"{symbol}:day:{cutoff.isoformat()}"
        if identity in charts:
            raise ValueError("差异证券观察截面重复")
        code, exchange = symbol.split(".")
        if symbol not in history:
            history[symbol] = archive.load(exchange + code)
        repo = ReplayRepo(symbol, *history[symbol], cutoff)
        prepared = _prepare_history(repo, symbol, (cutoff-timedelta(days=9000)).replace(day=1),
                                    cutoff, datetime.combine(cutoff, time(16), ZoneInfo("Asia/Shanghai")), "qfq")
        bars = prepared.chart("day").bars
        if not bars or bars[-1]["date"] > cutoff.isoformat():
            raise ValueError("缺少有效的截止日前行情")
        fingerprint = sha256(json.dumps(bars, sort_keys=True, allow_nan=False).encode()).hexdigest()
        charts[identity] = {"bars": bars, "input_bars_sha256": fingerprint}
        for theory in ("chan", "elliott", "gann"):
            cases.append({"case_id": f"{identity}:{theory}", "chart_id": identity,
                          "symbol": symbol, "period": "day", "cutoff": cutoff.isoformat(),
                          "theory": theory, "input_bars_sha256": fingerprint})
    return {"schema": "three-theory-regression-blind-pack-v1", "archive_sha256": archive_sha,
            "price_basis": "qfq", "cases": cases, "charts": charts}


def wave_vote_errors(forecast, cutoff):
    """Independent checks on the published daily vote, without assigning labels."""
    vote = (forecast.get("selected") or {}).get("elliott")
    direction = (forecast.get("agreement") or {}).get("directions", {}).get("elliott")
    if not vote:
        return ["unselected_vote"] if direction is not None else []
    errors = []
    if vote["scope"] == "structure_watch" or direction != vote["direction"]:
        errors.append("ineligible_vote")
    known = vote["evidence_known_at"]
    points = vote["points"]
    if not vote["anchor_date"] <= known <= cutoff.isoformat() or any(
            not point["date"] <= point["confirmed_at"] <= known for point in points):
        errors.append("confirmation_order")
    sign = 1 if vote["direction"] == "up" else -1
    close = vote["origin_close"]
    if sign * (close - vote["invalidation"]) <= 0:
        errors.append("invalidated")
    if not vote["targets"] or any(sign * (price - close) <= 0 for price in vote["targets"]):
        errors.append("target_direction")
    if vote["method"] == "active_C":
        start, a, b = (p["price"] for p in points)
        if sign * (a - start) <= 0 or sign * (a - b) <= 0:
            errors.append("ab_direction")
        if any(sign * (price - a) <= 0 for price in vote["targets"]):
            errors.append("review_only_c")
    return errors


def replay(folder, archive, output, *, blind_output=None, archive_sha=None):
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
            "wave_vote_errors": wave_vote_errors(forecast, cutoff),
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
    if blind_output is not None and cases:
        pack = build_regression_blind_pack(result, archive, archive_sha)
        blind_output.write_text(json.dumps(pack, ensure_ascii=False, sort_keys=True, allow_nan=False))
    print(f"复现 {result['replayed']}/{len(cases)}，待独立标注 {len(cases)}")
    if result["replayed"] != len(cases) or any(c["wave_vote_errors"] for c in cases):
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--blind-output", type=Path)
    parser.add_argument("--archive-sha")
    args = parser.parse_args()
    if args.blind_output and not args.archive_sha:
        parser.error("--blind-output requires --archive-sha")
    replay(args.reports, Archive(args.data), args.output, blind_output=args.blind_output, archive_sha=args.archive_sha)
