from app.indicators.elliott_guidelines import classic_channel_evidence


def _bars(ohlc):
    return [{"date": f"2025-03-{i + 1:02d}", "open": (h + lo) / 2, "high": h,
             "low": lo, "close": c, "volume": 1000}
            for i, (h, lo, c) in enumerate(ohlc)]


def _points(prices, indexes):
    labels = ("0", "1", "2", "3", "4", "5")
    return [{"label": label, "date": f"2025-03-{index + 1:02d}", "price": price,
             "confirmed_at": f"2025-03-{index + 1:02d}"}
            for label, price, index in zip(labels, prices, indexes, strict=True)]


# Up impulse pivots at bars 0,2,4,6,8,12.  The revised 2-4 channel runs
# through points 2 (bar 4, 110) and 4 (bar 8, 130): slope 5 per bar, so
# the parallel line through point 3 (bar 6, 140) is 155/160/165/170 at
# bars 9/10/11/12.  The channel is frozen at bar 8 (last anchor known).
UP_PIVOTS = [0, 2, 4, 6, 8, 12]
UP_PRICES = [100.0, 120.0, 110.0, 140.0, 130.0, 150.0]


def _up_bars(fifth):
    ohlc = [(101, 99, 100), (119, 101, 118), (121, 110, 115), (125, 112, 120),
            (112, 109, 110), (139, 115, 135), (141, 128, 138), (136, 126, 130),
            (131, 124, 130), *fifth]
    return _bars(ohlc)


def _row(bars, points, kind="revised_2_4_through_3"):
    positions = {bar["date"]: i for i, bar in enumerate(bars)}
    rows = classic_channel_evidence(points, bars, positions)
    return next(row for row in rows if row["kind"] == kind)


def test_throw_over_touch_beyond_reentry_sequence():
    # Bar 9 touches the line exactly (high == 155, not beyond), bar 10
    # exceeds it and closes outside, bar 11 closes back inside, bar 12
    # is the fifth-wave endpoint.
    bars = _up_bars([(155, 148, 153), (168, 158, 166), (167, 158, 159), (152, 145, 150)])
    row = _row(bars, _points(UP_PRICES, UP_PIVOTS))
    assert row["status"] == "no_touch"  # legacy terminal state is untouched
    over = row["throw_over"]
    assert over["status"] == "throw_over_returned"
    assert over["frozen_at"] == "2025-03-09"
    assert [(e["event"], e["index"]) for e in over["events"]] == [
        ("touch", 9), ("beyond", 10), ("reentry", 11)]
    assert over["events"][0]["line"] == 155.0
    assert over["events"][1]["line"] == 160.0 and over["events"][1]["extreme"] == 168
    assert over["events"][2]["close"] == 159 and over["events"][2]["status"] == "confirmed"


def test_throw_over_open_when_price_never_returns_inside():
    bars = _up_bars([(158, 150, 157), (168, 160, 166), (172, 164, 170), (176, 168, 174)])
    over = _row(bars, _points(UP_PRICES, UP_PIVOTS))["throw_over"]
    assert over["status"] == "throw_over_open"
    assert [(e["event"], e["index"]) for e in over["events"]] == [("touch", 9), ("beyond", 9)]


def test_throw_over_same_bar_return_stays_ambiguous():
    # Bar 9 both exceeds the line and closes back inside: without finer
    # timing the reentry cannot be asserted (framework 5.3).  Later bars
    # close outside again, so no later bar confirms the return either.
    bars = _up_bars([(168, 148, 153), (168, 158, 166), (172, 164, 170), (176, 168, 174)])
    over = _row(bars, _points(UP_PRICES, UP_PIVOTS))["throw_over"]
    assert over["status"] == "throw_over_reentry_ambiguous"
    reentry = [e for e in over["events"] if e["event"] == "reentry"]
    assert len(reentry) == 1 and reentry[0]["status"] == "ambiguous_same_bar"
    assert reentry[0]["index"] == 9


def test_no_touch_and_touch_only_channels():
    bars = _up_bars([(140, 132, 136), (142, 134, 138), (144, 136, 140), (152, 145, 150)])
    over = _row(bars, _points(UP_PRICES, UP_PIVOTS))["throw_over"]
    assert over["status"] == "no_touch" and over["events"] == []
    bars = _up_bars([(155, 148, 150), (150, 142, 146), (148, 140, 144), (152, 145, 150)])
    over = _row(bars, _points(UP_PRICES, UP_PIVOTS))["throw_over"]
    assert over["status"] == "touch_only"
    assert [(e["event"], e["index"]) for e in over["events"]] == [("touch", 9)]


def test_throw_over_mirrored_for_down_impulse():
    # Down impulse: anchors 2 (bar 4, 190) and 4 (bar 8, 170), slope -5;
    # parallel through point 3 (bar 6, 160) is 145/140/135 at bars 9-11.
    pivots = [0, 2, 4, 6, 8, 12]
    prices = [200.0, 180.0, 190.0, 160.0, 170.0, 150.0]
    ohlc = [(201, 199, 200), (199, 181, 184), (182, 179, 180), (186, 176, 182),
            (192, 188, 190), (176, 162, 166), (172, 159, 164), (176, 168, 172),
            (172, 166, 170), (152, 145, 148), (158, 132, 134), (160, 133, 138),
            (156, 148, 150)]
    over = _row(_bars(ohlc), _points(prices, pivots))["throw_over"]
    assert over["status"] == "throw_over_returned"
    assert [(e["event"], e["index"]) for e in over["events"]] == [
        ("touch", 9), ("beyond", 10), ("reentry", 11)]


def test_throw_over_only_attached_to_fifth_wave_channels():
    bars = _up_bars([(155, 148, 153), (168, 158, 166), (167, 158, 159), (152, 145, 150)])
    positions = {bar["date"]: i for i, bar in enumerate(bars)}
    rows = classic_channel_evidence(_points(UP_PRICES, UP_PIVOTS), bars, positions)
    by_kind = {row["kind"]: row for row in rows}
    assert "throw_over" not in by_kind["initial_1_3_through_2"]
    assert "throw_over" in by_kind["revised_2_4_through_1"]
