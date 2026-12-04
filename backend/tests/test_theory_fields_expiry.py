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
