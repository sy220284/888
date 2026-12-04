from app.indicators.elliott_active import fibonacci_time_windows
from app.indicators.elliott_market_guidelines import triangle_volume_evidence


def bars(n, volumes=None):
    return [{"date": f"2025-02-{i + 1:02d}", "open": 100.0, "high": 101.0,
             "low": 99.0, "close": 100.0,
             "volume": (volumes[i] if volumes else 1000)} for i in range(n)]


def test_fibonacci_windows_list_counts_and_dates_only_within_data():
    out = fibonacci_time_windows(bars(30), 10)
    assert out["anchor_date"] == "2025-02-11"
    by_offset = {row["offset_bars"]: row for row in out["windows"]}
    assert by_offset[8] == {"offset_bars": 8, "date": "2025-02-19", "status": "within_data"}
    assert by_offset[21]["status"] == "beyond_data" and by_offset[21]["date"] is None
    assert out["basis"] == "fibonacci_bar_counts_list_only"


def test_fibonacci_windows_bad_anchor_is_empty_not_invented():
    out = fibonacci_time_windows(bars(5), -1)
    assert out["anchor_date"] is None and out["windows"] == []


def _triangle_points():
    return [{"date": f"2025-02-{i + 1:02d}", "price": price}
            for i, price in enumerate([100.0, 90.0, 97.0, 92.0, 96.0, 94.0])]


def test_triangle_volume_decline_passes_on_contracting_legs():
    # Legs span bars (0,1],(1,2],(2,3],(3,4],(4,5] in point indexes == bar indexes here.
    points = _triangle_points()
    indexes = {point["date"]: i for i, point in enumerate(points)}
    data = bars(6, volumes=[0, 500, 400, 300, 200, 100])
    out = triangle_volume_evidence(points, data, indexes)
    assert out["volume_decline"]["status"] == "pass"
    assert out["volume_decline"]["legs"] == {"A": 500, "B": 400, "C": 300, "D": 200, "E": 100}


def test_triangle_volume_rising_legs_fail_and_missing_volume_is_indeterminate():
    points = _triangle_points()
    indexes = {point["date"]: i for i, point in enumerate(points)}
    rising = bars(6, volumes=[0, 100, 200, 300, 400, 500])
    assert triangle_volume_evidence(points, rising, indexes)["volume_decline"]["status"] == "fail"
    missing = bars(6, volumes=[0, 100, 200, 300, 400, 500])
    missing[3]["volume"] = None
    assert triangle_volume_evidence(points, missing, indexes)["volume_decline"]["status"] == "indeterminate"
