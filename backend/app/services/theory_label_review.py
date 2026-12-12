"""Freeze blinded shape labels, retaining two submissions and adjudication provenance."""
import argparse
import json
import re
from datetime import date
from hashlib import sha256
from pathlib import Path

FIELDS = {
    "chan": "acceptable_chan_movements",
    "elliott": "acceptable_elliott_patterns",
    "gann": "acceptable_gann_trends",
}


def _read(path):
    raw = Path(path).read_bytes()
    return json.loads(raw), sha256(raw).hexdigest()


def _by_id(rows):
    records = {}
    for row in rows:
        key = row["case_id"]
        if not isinstance(key, str) or not key.strip() or key in records:
            raise ValueError("标签案例编号无效或重复")
        records[key] = row
    return records


def _choices(row):
    labels = row.get("labels")
    if (not isinstance(labels, list) or not labels
            or any(not isinstance(label, str) or not label.strip() for label in labels)
            or len(set(labels)) != len(labels)
            or not isinstance(row.get("evidence"), str) or not row["evidence"].strip()):
        raise ValueError("标注需有唯一标签与独立依据")
    return tuple(sorted(labels))


def freeze_labels(pack, pack_sha, first, second, decisions=None):
    if not re.fullmatch("[a-f0-9]{64}", pack["archive_sha256"]) or pack["price_basis"] != "qfq":
        raise ValueError("题包须锁定前复权行情与归档摘要")
    if pack.get("schema") == "three-theory-blind-pack-v1" and pack.get("coverage_complete") is not True:
        raise ValueError("正式双标题包未达到预先冻结的覆盖要求")
    case_rows = _by_id(pack["cases"])
    if not case_rows:
        raise ValueError("标注题包为空")
    submissions = [first, second] if decisions is None else [first, second, decisions]
    reviewers = [submission.get("reviewer") for submission in submissions]
    if (any(not isinstance(name, str) or not name.strip() or name != name.strip() for name in reviewers)
            or len(set(map(str.casefold, reviewers))) != len(reviewers)
            or any(submission.get("pack_sha256") != pack_sha for submission in submissions)):
        raise ValueError("提交人必须不同并使用同一锁定题包")
    a, b = (_by_id(submission["reviews"]) for submission in (first, second))
    if a.keys() != case_rows.keys() or b.keys() != case_rows.keys():
        raise ValueError("两份独立标注必须覆盖同一完整题包")
    arbitration = _by_id(decisions["reviews"]) if decisions else {}
    disputes = {key for key in case_rows if _choices(a[key]) != _choices(b[key])}
    if arbitration.keys() != disputes:
        raise ValueError("分歧案例须由第三人逐项仲裁")
    rows = {}
    for key, case in case_rows.items():
        symbol, period, cutoff, theory = (case[field] for field in ("symbol", "period", "cutoff", "theory"))
        if (not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", symbol) or period not in ("day", "week", "month")
                or date.fromisoformat(cutoff).isoformat() != cutoff or theory not in FIELDS):
            raise ValueError("案例行情坐标无效")
        row = rows.setdefault((symbol, period, cutoff), {
            "symbol": symbol, "period": period, "cutoff": cutoff, "reviewer": ", ".join(reviewers),
            "evidence": f"locked_pack_sha256:{pack_sha}", "reviewed_cases": {},
        })
        if "input_bars_sha256" in case:
            digest = case["input_bars_sha256"]
            chart = pack["charts"][case["chart_id"]]
            if (not re.fullmatch("[a-f0-9]{64}", digest)
                    or sha256(json.dumps(chart["bars"], sort_keys=True, allow_nan=False).encode()).hexdigest() != digest
                    or row.get("input_bars_sha256", digest) != digest):
                raise ValueError("盲标案例的行情坐标摘要不一致")
            row["input_bars_sha256"] = digest
        if theory in row["reviewed_cases"]:
            raise ValueError("同一证券周期时点和理论重复登记")
        chosen = arbitration.get(key, a[key])
        row[FIELDS[theory]] = list(_choices(chosen))
        row["reviewed_cases"][theory] = {"case_id": key, "review_1": a[key], "review_2": b[key],
                                        "adjudication": arbitration.get(key)}
    return [rows[key] for key in sorted(rows)]


def check_receipt(labels_path, receipt_path, archive_sha):
    if labels_path is None or receipt_path is None:
        raise ValueError("正式验收须提供双标结果和留痕文件")
    receipt, receipt_sha = _read(receipt_path)
    hashes = receipt.get("source_sha256", {})
    if (receipt.get("schema") != "three-theory-label-freeze-v1"
            or receipt.get("archive_sha256") != archive_sha
            or receipt.get("labels_sha256") != sha256(Path(labels_path).read_bytes()).hexdigest()
            or not {"pack", "review_1", "review_2"} <= hashes.keys()
            or any(not re.fullmatch("[a-f0-9]{64}", h) for h in hashes.values())):
        raise ValueError("双标留痕与本次标签或行情不一致")
    return receipt_sha


def pack_sources(instruments, initial, exchange, cutoffs):
    """Keep the original panel first, then exhaust lifecycle-eligible reserves.

    This ordering depends on identifiers and archived lifecycle dates only,
    never price returns or the analysis engine. It avoids treating an
    insufficient benchmark subset as proof the exchange lacks coverage.
    """
    core = [s for s in initial if s.startswith(exchange)]
    reserve = [s for s, spans in instruments.items()
               if s.startswith(exchange) and s not in core
               and any(a <= max(cutoffs) and b >= min(cutoffs) for a, b in spans)]
    reserve.sort(key=lambda s: sha256(("blind-pack-reserve-v2:" + s).encode()).hexdigest())
    return core + reserve


def build_blind_pack(data, archive_sha, *, per_exchange=3):
    """Generate blind cases from actual archive prefixes, never model outputs."""
    from datetime import datetime, timedelta

    from app.services.theory_archive import Archive, ReplayRepo, archive_symbol
    from app.services.theory_market_benchmark import TZ, observation_dates, sample_symbols
    from app.services.three_theories import _CHART_PERIODS, CLOSE_READY, _prepare_history

    if not re.fullmatch("[a-f0-9]{64}", archive_sha) or not 1 <= per_exchange <= 50:
        raise ValueError("无效的档案摘要或样本规模")
    archive = Archive(data)
    selected = sample_symbols(archive.instruments, 50)
    cutoffs = observation_dates(archive.sessions, "sample150", 2024, 2026)
    cases, charts = [], {}
    coverage, diagnostics = {}, {}
    short_charts, short_cases = {}, []
    for exchange in ("SH", "SZ", "BJ"):
        counts = {period:0 for period in ("day","week","month")}
        sources = pack_sources(archive.instruments, selected, exchange, cutoffs)
        inspected = 0
        short = {period: 0 for period in counts}
        short_pool = {period: {} for period in counts}
        for source in sources:
            inspected += 1
            rows, events = archive.load(source)
            available = {r["date"] for r in rows}
            symbol = archive_symbol(source)
            used = set()
            for cutoff in reversed(cutoffs):
                if cutoff not in available or all(v >= per_exchange for v in counts.values()):
                    continue
                repo = ReplayRepo(symbol, rows, events, cutoff)
                start = (cutoff - timedelta(days=9000)).replace(day=1)
                try:
                    prepared = _prepare_history(
                        repo, symbol, start, cutoff, datetime.combine(cutoff, CLOSE_READY, tzinfo=TZ), "qfq")
                except ValueError:
                    continue
                for period in _CHART_PERIODS:
                    if counts[period] >= per_exchange or period in used:
                        continue
                    bars = prepared.chart(period).bars
                    if len(bars) < 30 or (period == "day" and bars[-1]["date"] != cutoff.isoformat()):
                        short[period] += 1
                        # A separate diagnostic sample must never enter the
                        # formal 30-bar coverage count or label receipt.
                        if 12 <= len(bars) < 30 and period != "day" and len(short_pool[period]) < per_exchange:
                            short_pool[period].setdefault(symbol, (cutoff, bars))
                        continue
                    identity = f"{symbol}:{period}:{cutoff.isoformat()}"
                    digest = sha256(json.dumps(bars, sort_keys=True, allow_nan=False).encode()).hexdigest()
                    charts[identity] = {"bars": bars, "input_bars_sha256": digest}
                    for theory in FIELDS:
                        cases.append({"case_id": f"{identity}:{theory}", "chart_id": identity,
                                      "symbol": symbol, "period": period, "cutoff": cutoff.isoformat(),
                                      "theory": theory, "input_bars_sha256": digest})
                    counts[period] += 1
                    used.add(period)
            if all(v >= per_exchange for v in counts.values()):
                break
        for period, found in counts.items():
            if found >= per_exchange:
                continue
            for symbol, (cutoff, bars) in short_pool[period].items():
                identity = f"{symbol}:{period}:{cutoff.isoformat()}"
                if identity in charts:
                    continue
                digest = sha256(json.dumps(bars, sort_keys=True, allow_nan=False).encode()).hexdigest()
                short_charts[identity] = {"bars": bars, "input_bars_sha256": digest,
                                          "scope": "short_history_diagnostic_only"}
                for theory in FIELDS:
                    short_cases.append({"case_id": f"{identity}:{theory}", "chart_id": identity,
                                        "symbol": symbol, "period": period, "cutoff": cutoff.isoformat(),
                                        "theory": theory, "input_bars_sha256": digest,
                                        "scope": "short_history_diagnostic_only"})
        coverage[exchange] = counts
        diagnostics[exchange] = {"available_sources": len(sources), "inspected_sources": inspected,
                                 "short_or_stale_prefixes": short,
                                 "exhausted": inspected == len(sources)}
    return {"schema":"three-theory-blind-pack-v1","archive_sha256":archive_sha,
            "price_basis":"qfq","cases":cases,"charts":charts,
            "coverage":coverage,"minimum_per_exchange_period":per_exchange,
            "selection_policy":"benchmark_core_then_lifecycle_reserve_v2",
            "coverage_diagnostics":diagnostics,
            "supplemental_short_history":{"minimum_bars":12, "formal_minimum_bars":30,
                                          "charts":short_charts, "cases":short_cases},
            "coverage_complete":all(v>=per_exchange for counts in coverage.values() for v in counts.values())}


def main():
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "build-pack":
        parser = argparse.ArgumentParser()
        parser.add_argument("command")
        parser.add_argument("--data", required=True)
        parser.add_argument("--archive-sha", required=True)
        parser.add_argument("--output", required=True)
        parser.add_argument("--per-exchange", type=int, default=3)
        args = parser.parse_args()
        pack = build_blind_pack(args.data, args.archive_sha, per_exchange=args.per_exchange)
        Path(args.output).write_text(json.dumps(pack, ensure_ascii=False, sort_keys=True, allow_nan=False))
        return
    parser = argparse.ArgumentParser()
    for name in ("pack", "review-1", "review-2", "labels", "receipt"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--adjudication")
    args = parser.parse_args()
    pack, pack_sha = _read(args.pack)
    first, first_sha = _read(args.review_1)
    second, second_sha = _read(args.review_2)
    decisions, decision_sha = _read(args.adjudication) if args.adjudication else (None, None)
    rows = freeze_labels(pack, pack_sha, first, second, decisions)
    data = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows).encode()
    Path(args.labels).write_bytes(data)
    hashes = {"pack": pack_sha, "review_1": first_sha, "review_2": second_sha}
    if decision_sha is not None:
        hashes["adjudication"] = decision_sha
    schema = ("three-theory-regression-label-freeze-v1"
              if pack.get("schema") == "three-theory-regression-blind-pack-v1"
              else "three-theory-label-freeze-v1")
    receipt = {"schema": schema, "archive_sha256": pack["archive_sha256"],
               "source_sha256": hashes, "labels_sha256": sha256(data).hexdigest()}
    Path(args.receipt).write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
