"""0.4 regression: theory field expiry follows the trading calendar.

Before the fix, valid_until was the natural next midnight, so a Friday
field expired on Saturday 00:00 while its fill is Monday's open.
"""
from datetime import date, datetime, time

from app.market_time import CN_TZ
from app.services.engine_jobs.theory_fields import field_valid_until, next_trading_day


def test_next_trading_day_skips_weekend():
    assert next_trading_day(date(2025, 1, 3)) == date(2025, 1, 6)  # Fri -> Mon
    assert next_trading_day(date(2025, 1, 2)) == date(2025, 1, 3)  # Thu -> Fri


def test_next_trading_day_skips_spring_festival_closure():
    # A-share market was closed 2025-01-28..2025-02-04 for Spring Festival.
    assert next_trading_day(date(2025, 1, 27)) == date(2025, 2, 5)


def test_valid_until_covers_next_trading_day_open_and_close():
    for cutoff in (date(2025, 1, 2), date(2025, 1, 3), date(2025, 1, 27)):
        following = next_trading_day(cutoff)
        expires = field_valid_until(cutoff)
        assert expires > datetime.combine(following, time(9, 30), CN_TZ)
        assert expires > datetime.combine(following, time(15, 0), CN_TZ)
        assert expires == datetime.combine(
            following.fromordinal(following.toordinal() + 1), time.min, CN_TZ)



def test_missing_calendar_is_not_replaced_by_weekdays(monkeypatch):
    import pytest
    from app.services import today_research
    from app.services.engine_jobs.storage import JobError
    monkeypatch.setattr(today_research, "calendar_days", lambda venue, year: ())
    assert next_trading_day(date(2025, 1, 3)) is None
    with pytest.raises(JobError, match="交易日历"):
        field_valid_until(date(2025, 1, 3))


def test_calendar_uses_venue_and_publication_time(monkeypatch):
    from types import SimpleNamespace
    from app.services import today_research
    seen = []
    def calendar(venue, year):
        seen.append(venue)
        return [SimpleNamespace(is_open=True, available_at=datetime(2025, 1, 4, tzinfo=CN_TZ))] * 365
    monkeypatch.setattr(today_research, "calendar_days", calendar)
    assert next_trading_day(date(2025, 1, 3), "000001.SZ") is None
    assert seen == ["XSHE"]
