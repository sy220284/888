"""Resolve the temporal order of observed daily extremes from raw minute bars."""
from collections import defaultdict
from math import isclose

from app.services.minute_adjust import MinutePriceBasisError
from app.services.theory_minute import local_stamp, session_minutes, session_status


def extreme_order(day, minutes, *, allow_closing_auction=False):
    result = {"date": day["date"], "status": "insufficient_data", "order": None}
    if not minutes:
        return result
    minutes = session_minutes(minutes, allow_closing_auction=allow_closing_auction)
    status = session_status(day, minutes)
    if status != "complete":
        if status == "incomplete_session":
            return result
        return {**result, "status": "price_coordinates_mismatch" if status == "daily_price_mismatch" else status}

    def equal(a, b):
        return isclose(a, b, rel_tol=1e-10, abs_tol=1e-8)
    high = [row["datetime"] for row in minutes if equal(row["high"],day["high"])]
    low = [row["datetime"] for row in minutes if equal(row["low"],day["low"])]
    if not high or not low:
        return result
    # Repeated opposite extremes can imply both directions; preserve ambiguity.
    order = "high_then_low" if max(high)<min(low) else "low_then_high" if max(low)<min(high) else None
    return {**result,"status":"ordered" if order else "intrabar_order_unknown","order":order,
            "high_times":[x.isoformat() for x in high],"low_times":[x.isoformat() for x in low]}


def intraday_evidence(repo, symbol, daily_rows, ambiguous_dates):
    asset = repo.resolve_asset_type(symbol)
    if asset not in ("stock","etf"):
        return {"status":"unsupported_asset","rows":[]}
    dates = set(ambiguous_dates)
    selected = [row for row in daily_rows if row["date"].isoformat() in dates]
    if not selected:
        return {"status":"no_ambiguous_bars","rows":[]}
    try:
        frame = repo.get_minute_for_backtest([symbol],[r["date"] for r in selected],asset_type=asset)
    except MinutePriceBasisError as exc:
        return {"status":"unverified_minute_basis","reason":str(exc),"rows":[]}
    groups = defaultdict(list)
    for row in frame.to_dicts():
        groups[local_stamp(row["datetime"]).date()].append(row)
    rows = [extreme_order({**r, "date": r["date"].isoformat()}, groups[r["date"]],
                          allow_closing_auction=symbol.endswith((".SH", ".SZ"))) for r in selected]
    return {"status":"observed","rows":rows,"ordered_count":sum(r["status"]=="ordered" for r in rows),
            "requested_count":len(selected),"basis":"raw_minute_vs_raw_daily"}
