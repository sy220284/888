"""Gann day-count: one shared convention function for all time tools."""
from datetime import date

import pytest

from app.indicators.gann import ELAPSED_AXIS, ORIGINAL_CALENDAR_AXIS, add_count_days
from app.indicators.gann_original import anniversaries


def test_add_count_days_two_declared_origins():
    anchor = date(2025, 1, 3)
    assert add_count_days(anchor, 10) == date(2025, 1, 13)
    assert add_count_days(anchor, 10, axis=ELAPSED_AXIS) == date(2025, 1, 13)
    assert add_count_days(anchor, 10, axis=ORIGINAL_CALENDAR_AXIS) == date(2025, 1, 12)
    with pytest.raises(ValueError):
        add_count_days(anchor, 0)
    with pytest.raises(ValueError):
        add_count_days(anchor, 5, axis="bogus")


def test_anniversaries_calendar_days_use_shared_convention():
    anchor = date(2025, 1, 3)
    rows = {row["count"]: row["date"] for row in anniversaries(anchor)
            if row["basis"] == "calendar_days"}
    for count, day in rows.items():
        assert day == add_count_days(anchor, count).isoformat()
