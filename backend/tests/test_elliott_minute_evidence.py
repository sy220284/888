from datetime import date, datetime, timedelta
from itertools import pairwise

from app.indicators.elliott_minute_evidence import check_minute_window, inspect_minute_child


def inputs():
    days = [date(2019, 1, day) for day in (18, 21, 22, 23, 24)]
    rows = []
    daily = []
    for day in days:
        group = []
        for hour, minute in ((9, 30), (13, 0)):
            session = datetime.combine(day, datetime.min.time()).replace(hour=hour, minute=minute)
            for i in range(1, 25):
                stamp = session + timedelta(minutes=5*i)
                price = 100 + i/100
                group.append({"datetime": stamp, "open": price, "high": round(price+.01, 2),
                              "low": round(price-.01, 2), "close": price})
        rows.extend(group)
        daily.append({"date": day, "open": group[0]["open"], "close": group[-1]["close"],
                      "high": max(row["high"] for row in group), "low": min(row["low"] for row in group)})
    return days, rows, daily


def test_price_and_grid_match_at_exchange_tick():
    days, rows, daily = inputs()
    d = [dict(row, high=row["high"]+0.0000001) for row in daily]
    receipt, chart = check_minute_window(rows, d, days, minutes=5, tick=".01",
                                        as_of=datetime.combine(days[-1], datetime.min.time()).replace(hour=15))
    assert receipt["status"] == "verified"
    assert len(chart) == 240
    assert chart[-1]["date"].endswith("15:00:00")
    assert all(row["bars"] == 48 for row in receipt["sessions"])


def test_missing_session_mismatch_and_future_block_finer_proof():
    days, rows, daily = inputs()
    cutoff = datetime.combine(days[-1], datetime.min.time()).replace(hour=15)
    bad = [dict(row, high=row["high"]+.02) if row["date"] == days[2] else row for row in daily]
    receipt, chart = check_minute_window(rows[:-1], bad, days, minutes=5, tick=".01", as_of=cutoff)
    assert chart == []
    assert receipt["sessions"][2]["status"] == "daily_price_mismatch"
    assert receipt["sessions"][-1]["status"] == "incomplete_session"
    options = dict(minutes=5, tick=".01", as_of=cutoff-timedelta(minutes=1))
    result = inspect_minute_child(rows, daily, days, "I.2", days[1], "high", days[3], **options)
    assert result["status"] == "unavailable"
    assert result["coverage"]["sessions"][-1]["status"] == "session_not_closed_at_cutoff"


def test_synthetic_intraday_child_needs_unique_exact_boundaries():
    days, rows, _ = inputs()
    turns = [(0, 110), (60, 130), (92, 103), (115, 115), (163, 85), (239, 110)]
    values = []
    for (left, a), (right, b) in pairwise(turns):
        values.extend(round(a+(b-a)*i/(right-left), 2) for i in range(right-left))
    values.append(turns[-1][1])
    candles = [{**row, "open": v, "high": v, "low": v, "close": v}
               for row, v in zip(rows, values, strict=True)]
    daily = []
    for day in days:
        batch = [r for r in candles if r["datetime"].date() == day]
        daily.append({"date": day, "open": batch[0]["open"], "close": batch[-1]["close"],
                      "high": max(r["high"] for r in batch), "low": min(r["low"] for r in batch)})
    args = dict(minutes=5, tick=".01", as_of=rows[-1]["datetime"])
    result = inspect_minute_child(candles, daily, days, "I.2", days[1], "high", days[3], **args)
    assert result["status"] == "child_geometry_at_leaf_grain"
    assert result["search"]["candidates"][0]["family"] == "Z"
    tied = [{**row, "high": 130.} if i == 61 else row for i, row in enumerate(candles)]
    result = inspect_minute_child(tied, daily, days, "I.2", days[1], "high", days[3], **args)
    assert result["status"] == "ambiguous_intraday_endpoint"
    assert len(result["candidate_times"]) == 2


def test_recorded_opening_print_and_float32_need_explicit_provenance():
    from struct import pack, unpack

    day = date(2019, 1, 21)
    cutoff = datetime(2019, 1, 21, 15)
    values = {k: 663.13 for k in ("open", "high", "low", "close")}
    daily = [{"date": day, **values}]
    times = [datetime(2019, 1, 21, 9, 30), *[
        datetime(2019, 1, 21, h, m) + timedelta(minutes=i)
        for h, m in ((9, 30), (13, 0)) for i in range(1, 121)
    ]]
    value = unpack(">f", pack(">f", 663.13))[0]
    rows = [{"datetime": stamp, **dict.fromkeys(values, value)} for stamp in times]
    opts = dict(minutes=1, tick=".01", as_of=cutoff)
    assert not check_minute_window(rows, daily, [day], **opts)[1]
    receipt, chart = check_minute_window(rows, daily, [day], **opts, source_float32=True,
                                        allow_opening_print=True)
    assert receipt["sessions"][0]["opening_print"]
    assert chart[0]["open"] == 663.13 and len(chart) == 241
    broken = [{**rows[0], "high": value+.01}, *rows[1:]]
    assert not check_minute_window(broken, daily, [day], **opts, source_float32=True,
                                   allow_opening_print=True)[1]


def test_real_parser_proves_same_child_under_two_synthetic_tied_starts():
    days, rows, _ = inputs()
    turns = [(0, 110), (60, 130), (92, 103), (115, 115), (163, 85), (239, 110)]
    values = []
    for (left, a), (right, b) in pairwise(turns):
        values.extend(round(a+(b-a)*i/(right-left), 2) for i in range(right-left))
    values.append(turns[-1][1])
    candles = [{**row, "open": v, "high": 130.0 if i == 61 else v, "low": v, "close": v}
               for i, (row, v) in enumerate(zip(rows, values, strict=True))]
    daily = []
    for day in days:
        batch = [r for r in candles if r["datetime"].date() == day]
        daily.append({"date": day, "open": batch[0]["open"], "close": batch[-1]["close"],
                      "high": max(r["high"] for r in batch), "low": min(r["low"] for r in batch)})
    result = inspect_minute_child(candles, daily, days, "I.2", days[1], "high", days[3],
                                 minutes=5, tick=".01", as_of=rows[-1]["datetime"], compare_ties=True)
    assert result["status"] == "ambiguous_intraday_endpoint"
    proof = result["boundary_sensitivity"]
    assert proof["status"] == "invariant_child_geometry" and proof["invariant_family"] == "Z"
    assert proof["pairs_total"] == 2 and not proof["unique_time"]
