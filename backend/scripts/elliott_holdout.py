"""Build and score a separate endpoint holdout without changing frozen cases."""
import argparse
import json
from collections import Counter
from datetime import datetime, timedelta
from hashlib import file_digest, sha256
from pathlib import Path

from app.indicators.elliott import wave_scenarios
from app.services.theory_archive import Archive, ReplayRepo, archive_symbol
from app.services.theory_label_review import _by_id
from app.services.theory_market_benchmark import TZ, observation_dates
from app.services.three_theories import CLOSE_READY, _prepare_history

SCHEMA = "elliott-endpoint-holdout-v1"
FAMILIES = {"I": ("五浪推动", 6), "Z": ("锯齿调整", 4)}
DIRECTIONS = {"up": "上行", "down": "下行"}
MIN_SPAN = 30
SNAPSHOT_BARS = 252
MIN_POSITIVES, MIN_NEGATIVES = 90, 45


def pack_digest(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _cases(pack):
    if pack.get("schema") != SCHEMA:
        raise ValueError("unexpected holdout schema")
    cases = _by_id(pack["cases"])
    if not cases:
        raise ValueError("empty holdout")
    for case in cases.values():
        bars = case["bars"]
        dates = [b["date"] for b in bars]
        if pack_digest(bars) != case["input_bars_sha256"] or dates != sorted(set(dates)):
            raise ValueError("chart digest or date sequence mismatch")
    return cases


def freeze_wave_reviews(pack, first, second, decisions=None, *, monitor_bars=None):
    """Compare two full reviews, with a third independent decision on each disagreement."""
    cases = _cases(pack)
    digest = pack_digest(pack)
    submissions = (first, second) if decisions is None else (first, second, decisions)
    reviewers = [s.get("reviewer") for s in submissions]
    if (any(not isinstance(r, str) or not r or r.strip() != r for r in reviewers)
            or len({r.casefold() for r in reviewers}) != len(reviewers)):
        raise ValueError("distinct reviewers are required")
    if any(s.get("pack_sha256") != digest for s in submissions):
        raise ValueError("review pack digest mismatch")

    def normalized(rows):
        result = {}
        for key, row in _by_id(rows).items():
            if key not in cases:
                raise ValueError("unknown case")
            state = row.get("state")
            if state not in ("confirmed", "absent", "uncertain"):
                raise ValueError("review state must be completed")
            if not isinstance(row.get("evidence"), str) or not row["evidence"].strip():
                raise ValueError("independent evidence is required")
            family, side, ends = row.get("family"), row.get("direction"), row.get("endpoints")
            result[key] = {"state": state}
            if state == "confirmed":
                chart = {b["date"]: i for i, b in enumerate(cases[key]["bars"])}
                if (family not in FAMILIES or side not in DIRECTIONS or not isinstance(ends, list)
                        or len(ends) != FAMILIES[family][1] or any(d not in chart for d in ends)
                        or ends != sorted(set(ends)) or chart[ends[-1]] - chart[ends[0]] < MIN_SPAN):
                    raise ValueError("invalid endpoint sequence, family, direction or span")
                result[key].update({"family": family, "direction": side, "endpoints": ends})
                if monitor_bars is not None:
                    eligible = row.get("eligible_from")
                    monitor = len(chart) - monitor_bars
                    if (eligible not in chart or chart[eligible] <= max(chart[ends[-1]], monitor, 0)
                            or chart[ends[-1]] < max(0, monitor - 1)):
                        raise ValueError("confirmation must be inside the review window after the final endpoint")
                    result[key]["eligible_from"] = eligible
            elif (family is not None or side is not None or ends not in (None, [])
                  or (monitor_bars is not None and row.get("eligible_from") is not None)):
                raise ValueError("negative or uncertain review cannot carry a target endpoint")
        return result

    a, b = (normalized(s["reviews"]) for s in (first, second))
    if a.keys() != cases.keys() or b.keys() != cases.keys():
        raise ValueError("both independent reviews must cover the full holdout")
    disputed = {k for k in cases if a[k] != b[k]}
    arbitration = normalized(decisions["reviews"]) if decisions is not None else {}
    if arbitration.keys() != disputed:
        raise ValueError("arbitration must cover precisely the disputed cases")
    return {"pack_sha256": digest, "reviewers": reviewers, "disputed_cases": sorted(disputed),
            "review_digests": [pack_digest(s) for s in submissions],
            "labels": {k: arbitration.get(k, a[k]) for k in cases}}


def measure_wave_cases(pack, truth, *, evaluate=wave_scenarios):
    cases = _cases(pack)
    if truth.get("pack_sha256") != pack_digest(pack) or truth["labels"].keys() != cases.keys():
        raise ValueError("frozen label digest mismatch")
    names = {info[0] for info in FAMILIES.values()}
    counts, metrics = Counter(), Counter({k: 0 for k in
        ("base_first_exact", "base_any_exact", "auto_geometry_any_exact", "base_negative_emitted",
         "auto_geometry_negative_emitted")})
    for key, case in cases.items():
        entry, bars = truth["labels"][key], case["bars"]
        state = entry["state"]
        counts[state] += 1
        if state == "uncertain":
            continue
        rows = evaluate(bars, period=case["period"], parent_history=True)["recognition"]
        axis = {b["date"]: i for i, b in enumerate(bars)}

        def in_scope(row, axis=axis):
            points = row["points"]
            return (row["pattern"] in names and not row.get("developing") and row.get("status") != "仅供复核"
                    and len(points) >= 2 and points[0]["date"] in axis and points[-1]["date"] in axis
                    and axis[points[-1]["date"]] - axis[points[0]["date"]] >= MIN_SPAN)

        base = [r for r in rows if r.get("recognition_scope") != "coarse_geometry_only" and in_scope(r)]
        automatic = [r for r in rows if r.get("recognition_scope") == "coarse_geometry_only" and in_scope(r)]
        if state == "absent":
            metrics.update({"base_negative_emitted": int(bool(base)),
                            "auto_geometry_negative_emitted": int(bool(automatic))})
            continue

        def exact(row, entry=entry):
            return (row["pattern"] == FAMILIES[entry["family"]][0]
                    and row["direction"] == DIRECTIONS[entry["direction"]]
                    and [p["date"] for p in row["points"]] == entry["endpoints"])

        metrics.update({"base_first_exact": int(bool(base and exact(base[0]))),
                        "base_any_exact": int(any(map(exact, base))),
                        "auto_geometry_any_exact": int(any(map(exact, automatic)))})
    enough = counts["confirmed"] >= MIN_POSITIVES and counts["absent"] >= MIN_NEGATIVES
    return {"pack_sha256": truth["pack_sha256"], "counts": dict(counts), "metrics": dict(metrics),
            "evidence_status": "independent_scores_only" if enough else "sample_insufficient",
            "scope": "completed_long_wave_endpoints_not_release_acceptance"}


def held_symbols(fixtures):
    result = set()
    for path in fixtures.glob("*.json"):
        content = json.loads(path.read_text())
        for row in content.get("wave", []):
            if row.get("symbol"):
                result.add(row["symbol"])
        for row in content.get("reviews", []):
            if row.get("case_id"):
                result.add(row["case_id"].split(":")[0])
    return result


def build_holdout(archive, archive_sha, excluded, per_venue, *, price_basis="qfq", chart_eligible=None):
    """Take one prefix per symbol, selected without prices, candidates or outcomes."""
    if not 1 <= per_venue <= 100:
        raise ValueError("per-venue size must be in 1..100")
    cutoffs = observation_dates(archive.sessions, "quarterly", 2024, 2026)
    cases, mapping, coverage = [], {}, Counter()
    for venue in ("SH", "SZ", "BJ"):
        eligible = (s for s in archive.instruments if s.startswith(venue) and archive_symbol(s) not in excluded)
        ordered = sorted(eligible, key=lambda s: pack_digest([SCHEMA, s]))
        for s in ordered:
            if coverage[venue] == per_venue:
                break
            dates = sorted((day for day in cutoffs if any(a <= day <= b for a, b in archive.instruments[s])),
                           key=lambda d: pack_digest([SCHEMA, s, d.isoformat()]))
            if not dates:
                continue
            symbol = archive_symbol(s)
            rows, events = archive.load(s)
            seen = {r["date"] for r in rows}
            for day in dates:
                if day not in seen:
                    continue
                repo = ReplayRepo(symbol, rows, events, day)
                try:
                    prepared = _prepare_history(repo, symbol, day - timedelta(days=900),
                                                day, datetime.combine(day, CLOSE_READY, tzinfo=TZ), price_basis)
                except ValueError:
                    continue
                bars = list(prepared.chart("day").bars[-SNAPSHOT_BARS:])
                if (len(bars) != SNAPSHOT_BARS or bars[-1]["date"] != day.isoformat()
                        or (chart_eligible is not None and not chart_eligible(bars))):
                    continue
                key = pack_digest([SCHEMA, archive_sha, s, day.isoformat()])[:24]
                cases.append({"case_id": key, "period": "day", "bars": bars,
                              "input_bars_sha256": pack_digest(bars)})
                mapping[key] = {"symbol": symbol, "cutoff": day.isoformat()}
                coverage[venue] += 1
                break
    pack = {"schema": SCHEMA, "archive_sha256": archive_sha, "price_basis": price_basis,
            "coverage": dict(coverage), "cases": sorted(cases, key=lambda row: row["case_id"])}
    return pack, mapping


def _read(path):
    return json.loads(path.read_text())


def _save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True) + "\n")


def main():
    from scripts.audit_theory_factor_evidence import ARCHIVE_SHA

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build")
    for key in ("archive", "data", "pack", "mapping", "template"):
        build.add_argument("--" + key, type=Path, required=True)
    build.add_argument("--per-venue", type=int, default=60)
    score = sub.add_parser("score")
    for key in ("pack", "first", "second", "output"):
        score.add_argument("--" + key, type=Path, required=True)
    score.add_argument("--decisions", type=Path)
    args = parser.parse_args()
    if args.command == "build":
        with args.archive.open("rb") as fd:
            if file_digest(fd, "sha256").hexdigest() != ARCHIVE_SHA:
                raise ValueError("archive digest mismatch")
        excluded = held_symbols(Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "theory_manual")
        pack, mapping = build_holdout(Archive(args.data), ARCHIVE_SHA, excluded, args.per_venue)
        _save(args.pack, pack)
        _save(args.mapping, {"pack_sha256": pack_digest(pack), "identity_mapping": mapping})
        _save(args.template, {"pack_sha256": pack_digest(pack), "reviewer": None,
                              "reviews": [{"case_id": row["case_id"], "state": None,
                                           "evidence": None} for row in pack["cases"]]})
    else:
        pack = _read(args.pack)
        truth = freeze_wave_reviews(pack, _read(args.first), _read(args.second),
                                    _read(args.decisions) if args.decisions else None)
        _save(args.output, {"freeze": truth, "report": measure_wave_cases(pack, truth)})


if __name__ == "__main__":
    main()
