"""Current publication and the legacy cross-session expiry contract."""
from datetime import date, datetime, time

from app.market_time import CN_TZ
from app.services.engine_jobs.theory_fields import field_valid_until


def test_valid_until_is_exclusive_next_midnight_even_before_closures():
    for day in (2, 3, 27):
        assert field_valid_until(date(2025, 1, day)) == datetime(2025, 1, day + 1, tzinfo=CN_TZ)


def test_failed_monday_cannot_reuse_friday_direction_at_the_decision():
    from types import SimpleNamespace
    from tivelo_backtest.controlled_fields import extension_observations
    from tivelo_contracts.base import fingerprint
    from tivelo_contracts.extension_fields import ExtensionField, ExtensionValue

    old, monday = date(2025, 1, 3), date(2025, 1, 6)
    mark = datetime.combine(old, time(15, 35), CN_TZ)
    decision = datetime.combine(monday, time(15, 35), CN_TZ)
    field = ExtensionField(table_id="theory_scan", table_version="test", field_id="day_chan_selected_direction",
        field_version="test", value_type="int", unit="direction", granularity="instrument",
        time_basis="derived_at_same_session_close_v4")
    digest = fingerprint(field)
    old_row = ExtensionValue(field_sha256=digest, instrument_id="A", effective_at=mark,
        available_at=mark, ingested_at=mark, valid_until=datetime(2025, 1, 7, tzinfo=CN_TZ),
        revision_id="test", source_id="test", int_value=1)
    reader = SimpleNamespace(extension_values=lambda _: (old_row,))
    reference = SimpleNamespace(dataset_id="test", field_sha256=digest)
    version = SimpleNamespace(contents=SimpleNamespace(scope=SimpleNamespace(extension_field=field), source_ids=("test",)))
    assert extension_observations(reader, [(reference, version, ("A",))], mark) == (old_row,)
    assert extension_observations(reader, [(reference, version, ("A",))], decision) == ()
