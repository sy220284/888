"""Read-only diagnostics for archive factor changes and stock-price plateaux."""

import argparse
import json
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal
from hashlib import file_digest, sha256
from pathlib import Path

from app.services.theory_archive import Archive

ARCHIVE_SHA = "c8f8a21d87fe3f4a1a084b10d86209f2a5c0951f52236bbaa50562175c2243e3"


def _tick(value):
    if value is None:
        return None
    result = Decimal(str(value))
    if not result.is_finite() or result <= 0:
        raise ValueError("tick must be finite and positive")
    return result


def audit_factor_steps(rows, events, cutoff, *, reference=None, tick=None):
    """Count archived steps by magnitude, never infer a corporate action."""
    grid = _tick(tick)
    close = {r["date"]: r["close"] for r in rows if r["date"] <= cutoff}
    by_year = {}
    observed_dates, small_dates = set(), set()
    for event in events:
        day = event["trade_date"]
        step = abs(event["ex_factor"] - 1)
        if day not in close or not step:
            continue
        observed_dates.add(day)
        counts = by_year.setdefault(str(day.year), Counter())
        counts["non_identity_steps"] += 1
        if step < 1e-5:
            small_dates.add(day)
            counts["under_10ppm"] += 1
            if grid is not None and step * close[day] < float(grid) / 2:
                counts["under_10ppm_and_half_tick"] += 1
        if step >= .01:
            counts["at_least_1percent"] += 1
    eligible_reference = {d for d in reference or () if d <= cutoff and d in close}
    def totals(counts):
        return {
            "non_identity_steps": counts["non_identity_steps"],
            "under_10ppm": counts["under_10ppm"],
            "under_10ppm_and_half_tick": counts["under_10ppm_and_half_tick"] if grid is not None else None,
            "at_least_1percent": counts["at_least_1percent"],
        }
    total = Counter()
    for counts in by_year.values():
        total.update(counts)
    return {
        **totals(total),
        "by_year": {year: totals(counts) for year, counts in sorted(by_year.items())},
        "reference_dates_with_steps": None if reference is None else sorted(d.isoformat() for d in
                                                                           eligible_reference & observed_dates),
        "reference_dates_overlapping_small_steps": None if reference is None else sorted(
            d.isoformat() for d in eligible_reference & small_dates),
    }


def plateau_evidence(rows, adjusted, endpoint, side, cutoff, *, tick=None, sessions=None):
    """Find the maximal local same-tick run on the available raw prefix.

    This establishes non-uniqueness at quote precision, never an alternative
    Elliott endpoint, a preferred session, or a rounding rule for the engine.
    """
    if side not in ("high", "low"):
        raise ValueError("side must be high or low")
    grid = _tick(tick)
    if grid is None:
        return {"status": "tick_unknown"}
    rows = [r for r in rows if r["date"] <= cutoff]
    position = next((i for i, r in enumerate(rows) if r["date"] == endpoint), None)
    if position is None:
        return {"status": "outside_prefix"}
    def units(i):
        return (Decimal(str(rows[i][side])) / grid).to_integral_value(rounding=ROUND_HALF_UP)
    target = units(position)
    left = right = position
    while left > 0 and units(left - 1) == target:
        left -= 1
    while right + 1 < len(rows) and units(right + 1) == target:
        right += 1
    if left == 0:
        return {"status": "left_flank_missing"}
    if right + 1 == len(rows):
        return {"status": "waiting_for_right_flank"}
    days = [r["date"] for r in rows[left-1:right+2]]
    if sessions is not None and [d for d in sessions if days[0] <= d <= days[-1]] != days:
        return {"status": "nonconsecutive_source_sessions"}
    flank_test = max if side == "high" else min
    if left == right or flank_test(units(left - 1), units(right + 1), target) != target:
        return {"status": "no_tick_plateau"}
    candidates = days[1:-1]
    candidate_set = set(candidates)
    adjusted_values = {r["date"]: r[side] for r in adjusted if r["date"] in candidate_set}
    extreme = flank_test(adjusted_values.values(), default=None) if len(adjusted_values) == len(candidates) else None
    return {
        "status": "ambiguous_tick_plateau", "side": side, "tick": str(grid),
        "tick_price": str(target * grid),
        "candidate_dates": [d.isoformat() for d in candidates],
        "confirmation_date": days[-1].isoformat(),
        "adjusted_extreme_dates_within_run": [d.isoformat() for d in candidates
                                             if extreme is not None and adjusted_values[d] == extreme],
    }


def sample_archive(archive, per_venue):
    out = {}
    for venue in ("SH", "SZ", "BJ"):
        symbols = sorted((s for s in archive.instruments if s.startswith(venue)),
                         key=lambda s: sha256(("factor-evidence-v1|" + s).encode()).digest())[:per_venue]
        results = []
        for symbol in symbols:
            rows, events = archive.load(symbol)
            # The archive universe does not carry verified asset types or
            # tick sizes. The cent analysis belongs to explicitly scoped cases.
            audit = audit_factor_steps(rows, events, archive.sessions[-1])
            results.append({"symbol": symbol, **audit})
        out[venue] = results
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--per-venue", type=int, default=32)
    args = parser.parse_args()
    if not 1 <= args.per_venue <= 256:
        parser.error("--per-venue must be between 1 and 256")
    with args.archive.open("rb") as fd:
        if file_digest(fd, "sha256").hexdigest() != ARCHIVE_SHA:
            raise ValueError("archive SHA-256 mismatch")
    result = {"schema": "archive-factor-evidence-v1", "archive_sha256": ARCHIVE_SHA,
              "scope": "diagnostic_only", "sample": sample_archive(Archive(args.data), args.per_venue)}
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
