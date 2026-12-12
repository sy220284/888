"""Offline cross-timeframe child evidence, never a new daily acceptance result."""

import struct
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from app.indicators.elliott import endpoint_pivot_query, pivot_events
from app.indicators.elliott_grammar import child_templates, parse_wave_grammar
from app.indicators.elliott_minute_ties import compare_tied_child
from app.services.theory_minute import OHLC, local_stamp, session_minutes


def _ticks(value, grid):
    price = Decimal(str(value))
    if not price.is_finite() or price <= 0:
        raise ValueError("nonpositive or nonfinite price")
    return (price / grid).to_integral_value(rounding=ROUND_HALF_UP)


def _close_grid(day, minutes):
    midnight = datetime.combine(day, datetime.min.time())
    return [midnight.replace(hour=h, minute=m) + timedelta(minutes=i)
            for h, m in ((9, 30), (13, 0)) for i in range(minutes, 121, minutes)]


def _on_quote_grid(value, quoted, *, source_float32):
    if Decimal(str(value)) == quoted:
        return True
    return source_float32 and float(value) == struct.unpack(">f", struct.pack(">f", float(quoted)))[0]


def check_minute_window(rows, daily, sessions, *, minutes, tick, as_of, allow_closing_auction=False,
                        allow_opening_print=False, source_float32=False):
    """Verify known raw stock OHLC against strictly closed China-time sessions."""
    grid = Decimal(str(tick))
    if ((allow_opening_print and minutes != 1) or minutes not in (1, 5, 15, 30, 60)
            or not grid.is_finite() or grid <= 0):
        raise ValueError("invalid minute size or quote tick")
    days = list(sessions)
    if not 1 <= len(days) <= 25 or days != sorted(set(days)):
        raise ValueError("require 1–25 ordered known trading sessions")
    cutoff = local_stamp(as_of)
    raw_daily = {r["date"]: r for r in daily}
    if len(raw_daily) != len(daily):
        raise ValueError("duplicate daily input")
    groups = defaultdict(list)
    for row in rows:
        stamp = local_stamp(row["datetime"])
        if stamp.date() in days and stamp <= cutoff:
            groups[stamp.date()].append({**row, "datetime": stamp})
    receipt = {"status": "verified", "minutes": minutes, "tick": str(grid),
               "as_of": cutoff.isoformat(), "timezone": "Asia/Shanghai", "sessions": [],
               "source_float32": source_float32, "opening_print_allowed": allow_opening_print}
    chart = []
    for day in days:
        source = sorted(groups[day], key=lambda r: r["datetime"])
        expected = _close_grid(day, minutes)
        norm = source if [row["datetime"] for row in source] == expected else None
        if norm is None and minutes == 1 and allow_closing_auction and source:
            folded = session_minutes(source, allow_closing_auction=True)
            if folded and len(folded) == 238 and folded[-1].get("closing_auction"):
                norm = folded
        opening_print = False
        if norm is None and allow_opening_print and len(source) == len(expected) + 1:
            head = source[0]
            if ([row["datetime"] for row in source[1:]] == expected
                    and head["datetime"] == expected[0] - timedelta(minutes=1)
                    and all(head[k] == head["close"] for k in OHLC)):
                norm, opening_print = source, True
        row_report = {"date": day.isoformat(), "bars": len(source), "status": "verified",
                      "opening_print": opening_print}
        receipt["sessions"].append(row_report)
        anchor = raw_daily.get(day)
        if expected[-1] > cutoff:
            row_report["status"] = "session_not_closed_at_cutoff"
            continue
        if anchor is None:
            row_report["status"] = "missing_daily_bar"
            continue
        if norm is None:
            row_report["status"] = "incomplete_session"
            continue
        try:
            clean = [{k: _ticks(v[k], grid) for k in OHLC} for v in norm]
            aligned = all(_on_quote_grid(v[k], p[k]*grid, source_float32=source_float32)
                          for v, p in zip(norm, clean, strict=True) for k in OHLC)
            bounds = all(p["low"] <= min(p["open"], p["close"]) <= max(p["open"], p["close"]) <= p["high"]
                         for p in clean)
            expected_daily = {k: _ticks(anchor[k], grid) for k in OHLC}
        except (ValueError, ArithmeticError, KeyError, struct.error):
            row_report["status"] = "invalid_ohlc"
            continue
        if not aligned or not bounds:
            row_report["status"] = "invalid_ohlc"
            continue
        actual = {"open": clean[0]["open"], "close": clean[-1]["close"],
                  "high": max(r["high"] for r in clean), "low": min(r["low"] for r in clean)}
        mismatch = [k for k in OHLC if expected_daily[k] != actual[k]]
        if mismatch:
            row_report["status"] = "daily_price_mismatch"
            row_report["mismatched_fields"] = mismatch
            continue
        chart.extend({"date": v["datetime"].isoformat(), **{k: float(p[k]*grid) for k in OHLC}}
                     for v, p in zip(norm, clean, strict=True))
    if any(row["status"] != "verified" for row in receipt["sessions"]):
        receipt["status"] = "unavailable"
        chart = []
    return receipt, chart


def inspect_minute_child(rows, daily, sessions, role, first, side, last, *, minutes, tick,
                         as_of, budget=18000, pivot_limit=45, allow_closing_auction=False,
                         allow_opening_print=False, source_float32=False, compare_ties=False, sparse_partitions=False,
                         audit_child_legs=False, prune_infeasible_partitions=False):
    """Check one supported child role against unique, confirmed minute extrema."""
    if prune_infeasible_partitions and not (sparse_partitions and audit_child_legs):
        raise ValueError("feasibility pruning requires a sparse child-leg audit")
    if audit_child_legs and not compare_ties:
        raise ValueError("child-leg audit requires boundary comparison")
    parent, label = role.split(".")
    labels = {"I": "12345", "Z": "ABC"}.get(parent, "")
    if len(label) != 1 or label not in labels or first >= last or side not in ("high", "low"):
        raise ValueError("invalid child role, direction or interval")
    days = list(sessions)
    if first not in days or last not in days:
        raise ValueError("both boundary dates must be known sessions")
    families = child_templates(parent, len(labels))[0][labels.index(label)]
    coverage, chart = check_minute_window(rows, daily, days, minutes=minutes, tick=tick, as_of=as_of,
                                         allow_closing_auction=allow_closing_auction,
                                         allow_opening_print=allow_opening_print, source_float32=source_float32)
    base = {"scope": "independent_intraday_evidence", "role": role, "coverage": coverage}
    if not chart:
        return {**base, "status": "unavailable"}
    ends = []
    for day, field in ((first, side), (last, "low" if side == "high" else "high")):
        group = [r for r in chart if r["date"][:10] == day.isoformat()]
        price = (max if field == "high" else min)(r[field] for r in group)
        matches = [r["date"] for r in group if r[field] == price]
        if len(matches) != 1:
            report = {**base, "status": "ambiguous_intraday_endpoint", "endpoint_date": day.isoformat(),
                      "candidate_times": matches}
            if compare_ties:
                report["boundary_sensitivity"] = compare_tied_child(
                    chart, first, side, last, families, minutes=minutes, budget=budget, pivot_limit=pivot_limit,
                    sparse_partitions=sparse_partitions, audit_child_legs=audit_child_legs,
                    prune_infeasible_partitions=prune_infeasible_partitions)
            return report
        ends.append({"date": matches[0], "price": price})
    events = tuple(pivot_events(chart, 1))
    confirmed = {(chart[p.index]["date"], p.price) for p in events}
    if any((p["date"], p["price"]) not in confirmed for p in ends):
        return {**base, "status": "endpoint_not_confirmed_on_minute_axis", "endpoints": ends}
    child = parse_wave_grammar(chart, endpoint_query=ends, families=families, pivot_limit=pivot_limit,
                               budget=budget, sparse_partitions=sparse_partitions, **endpoint_pivot_query(chart, events))
    supporting = [r for r in child["candidates"] if r["status"] in ("recursive_pass", "leaf_grain")]
    status = ("recursive_child_found" if any(r["status"] == "recursive_pass" for r in supporting)
              else "child_geometry_at_leaf_grain" if supporting else
              "search_incomplete" if child["search_bounded"] else "no_verified_child")
    return {**base, "status": status, "endpoints": ends, "search": child}
