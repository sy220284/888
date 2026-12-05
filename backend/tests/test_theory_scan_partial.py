"""Partial theory scans: one failing symbol must not void the whole artifact.

Covers the publish contract (TheoryScanContents), the index readback
(read_index) and an end-to-end execute_theory_scan run where one symbol's
analysis raises and the remaining symbol is still published with the error
recorded.
"""
import json
from datetime import date, datetime
from hashlib import sha256
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from tivelo_contracts.artifacts import ArchiveFile

from app.market_time import CN_TZ
from app.services.engine_jobs.theory_index import INDEX_PATH, INDEX_VERSION, index_frame, read_index, structure_row
from app.services.engine_jobs.theory_scan_models import (
    TheoryInstrument, TheoryScan, TheoryScanContents, TheoryScanFailure,
)

DIGEST = "a" * 64
CUTOFF = date(2025, 1, 6)
INSTRUMENTS = (
    TheoryInstrument(instrument_id="A", symbol="600000.SH"),
    TheoryInstrument(instrument_id="B", symbol="000001.SZ"),
)


def make_request(periods=("day", "week")):
    return TheoryScan(instruments=INSTRUMENTS, cutoffs=(CUTOFF,), periods=periods)


def make_files(observations, *, index=True):
    files = [ArchiveFile(path="summary.json", sha256=DIGEST, size_bytes=1)]
    files += [ArchiveFile(path=f"evidence/{i:06d}.json", sha256=DIGEST, size_bytes=1)
              for i in range(observations)]
    if index:
        files.append(ArchiveFile(path=INDEX_PATH, sha256=DIGEST, size_bytes=1,
                                 row_count=observations))
    return tuple(files)


def make_contents(observations, errors=(), *, periods=("day", "week"), eligible=None, index=True):
    return TheoryScanContents(
        snapshot_id=DIGEST, bundle_id=DIGEST, algorithm_sha256=DIGEST,
        request=make_request(periods), files=make_files(observations, index=index),
        observations=observations, index_version=INDEX_VERSION if index else None,
        strategy_eligible_rows=eligible,
        strategy_evidence_version="theory-point-in-time-v2" if eligible is not None else None,
        errors=tuple(errors),
    )


def failure(instrument_id="B", cutoff=CUTOFF, period="week"):
    return TheoryScanFailure(instrument_id=instrument_id, cutoff=cutoff, period=period,
                             kind="RuntimeError", error="注入故障")


def test_partial_contents_with_recorded_failure_validates():
    contents = make_contents(3, [failure()], eligible=(0, 2))
    assert contents.observations == 3
    assert contents.errors[0].instrument_id == "B"


def test_partial_contents_without_recorded_failure_rejected():
    with pytest.raises(ValidationError, match="不完整"):
        make_contents(3, [])


def test_failure_accounting_must_match_exactly():
    # Two missing cells but only one recorded failure: unexplained gap.
    with pytest.raises(ValidationError, match="不完整"):
        make_contents(2, [failure()])
    # A recorded failure on top of a complete scan is also incoherent.
    with pytest.raises(ValidationError, match="不完整"):
        make_contents(4, [failure()])


def test_duplicate_and_unknown_failure_cells_rejected():
    with pytest.raises(ValidationError):
        make_contents(2, [failure(), failure()])
    with pytest.raises(ValidationError):
        make_contents(3, [failure(instrument_id="ZZ")])
    with pytest.raises(ValidationError):
        make_contents(3, [failure(period="month")])
    with pytest.raises(ValidationError):
        make_contents(3, [failure(cutoff=date(2025, 1, 7))])


def test_complete_contents_still_validate_without_errors():
    contents = make_contents(4, [], eligible=(0, 1, 2, 3))
    assert contents.errors == ()


def test_strategy_eligible_rows_bounded_by_observations():
    with pytest.raises(ValidationError):
        make_contents(3, [failure()], eligible=(3,))


def _payload(symbol):
    return {
        "symbol": symbol, "latest_bar": "2025-01-06",
        "daily_coverage": {"status": "complete", "calendar_prefix_unverified": False,
                           "calendar_tail_unverified": False, "quarantined_closed_day_count": 0},
        "provenance": {"input_bars_sha256": DIGEST},
        "forecast": {},
    }


def test_read_index_skips_recorded_failure_cells(tmp_path):
    present = [(INSTRUMENTS[0], "day"), (INSTRUMENTS[0], "week"), (INSTRUMENTS[1], "day")]
    rows = []
    for i, (instrument, period) in enumerate(present):
        path = f"evidence/{i:06d}.json"
        rows.append(structure_row(_payload(instrument.symbol), instrument, CUTOFF, period,
                                  {"f1_count": 0, "elliott_count": 0, "cross_status": "none",
                                   "adjacent_status": "none"}, path, DIGEST))
    frame = index_frame(rows)
    target = tmp_path / INDEX_PATH
    frame.write_parquet(target)
    digest = sha256(target.read_bytes()).hexdigest()
    files = [ArchiveFile(path="summary.json", sha256=DIGEST, size_bytes=1)]
    files += [ArchiveFile(path=f"evidence/{i:06d}.json", sha256=DIGEST, size_bytes=1)
              for i in range(3)]
    files.append(ArchiveFile(path=INDEX_PATH, sha256=digest, size_bytes=target.stat().st_size,
                             row_count=3))
    contents = TheoryScanContents(
        snapshot_id=DIGEST, bundle_id=DIGEST, algorithm_sha256=DIGEST,
        request=make_request(), files=tuple(files), observations=3,
        index_version=INDEX_VERSION, errors=(failure(),))
    archive = SimpleNamespace(contents=contents)
    store = SimpleNamespace(path=lambda relative, *nested: tmp_path.joinpath(relative, *nested))
    result = read_index(store, "", archive)
    assert result.height == 3
    assert result["period"].to_list() == ["day", "week", "day"]


# ---------------------------------------------------------------------------
# End-to-end: execute_theory_scan with a fake snapshot reader. Symbol B's
# analysis raises; symbol A must still be published with the error recorded.
# ---------------------------------------------------------------------------

def _bar(instrument_id, day, close):
    return SimpleNamespace(
        instrument_id=instrument_id, trading_date=date(2025, 1, day),
        bar_end=datetime(2025, 1, day, 15, 0, tzinfo=CN_TZ), quote_currency="CNY",
        quantity_unit="share", open=close, high=close, low=close, close=close, volume=1000.0)


def _identity(instrument_id, display, venue):
    return SimpleNamespace(
        instrument_id=instrument_id, venue_id=venue, display_symbol=display,
        asset_class="equity", quote_currency="CNY", market_id="cn.equity",
        timezone="Asia/Shanghai", calendar_id=f"cn.equity.{venue.lower()}.regular-auction")


class _Reader:
    def __init__(self):
        def dataset(record_type, price_basis=None):
            return SimpleNamespace(contents=SimpleNamespace(
                record_type=record_type, price_basis=price_basis,
                knowledge_basis="historical_versions"))
        self.datasets = [dataset("bar", "raw"), dataset("instrument")]
        self._identities = [_identity("A", "600000", "XSHG"), _identity("B", "000001", "XSHE")]
        self._bars = [_bar("A", day, 10.0) for day in (2, 3, 6)] + \
                     [_bar("B", day, 20.0) for day in (2, 3, 6)]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def instruments(self, query):
        return list(self._identities)

    def iter_bars(self, query):
        return iter(self._bars)

    def actions(self, query):
        return iter(())

    def factors(self, query):
        return iter(())

    def verify(self):
        return None


@pytest.mark.parametrize("periods,failed_period,survivors", [
    (("day",), "day", {("A","day")}),
    (("day","week","month"), "week", {("A","day"),("A","week"),("A","month"),("B","day"),("B","month")}),
])
def test_scan_publishes_surviving_cells_when_one_period_fails(tmp_path, monkeypatch, periods, failed_period, survivors):
    from app.services import three_theories as svc
    from app.services.engine_jobs import theory_scan as scan_module
    from app.services.engine_jobs.theory_scan_models import TheoryScanArchive
    from app.services.theory_fingerprint import algorithm_digest

    real_analyze = svc._analyze_three_theories

    def flaky(chunk, symbol, period, *args, **kwargs):
        if symbol == "000001.SZ" and period == failed_period:
            raise RuntimeError("注入的单标的故障")
        return real_analyze(chunk, symbol, period, *args, **kwargs)

    monkeypatch.setattr(svc, "_analyze_three_theories", flaky)
    monkeypatch.setattr(scan_module, "PortableSnapshotReader", lambda *a, **k: _Reader())

    spec = TheoryScan(instruments=INSTRUMENTS, cutoffs=(CUTOFF,), periods=periods)
    store = SimpleNamespace(
        path=lambda relative, *nested: tmp_path.joinpath(relative, *nested),
        data_dir=tmp_path)
    locked = SimpleNamespace(
        request=SimpleNamespace(theory=spec, snapshot="snapshot"),
        snapshot_id=DIGEST, bundle_id=DIGEST, theory_code_sha256=algorithm_digest())
    observer = SimpleNamespace(cancelled=lambda: False, progress=lambda *a: None)
    directory = tmp_path / "attempt"
    scan_module.execute_theory_scan(store, locked, directory, observer)

    archive = TheoryScanArchive.model_validate_json((directory / "manifest.json").read_text())
    contents = archive.contents
    assert contents.observations == len(survivors)
    assert len(contents.errors) == 1
    assert contents.errors[0].instrument_id == "B"
    assert contents.errors[0].period == failed_period
    summary = json.loads((directory / "summary.json").read_text())
    assert summary["observations"] == len(survivors)
    assert len(summary["errors"]) == 1
    assert summary["errors"][0]["symbol"] == "000001.SZ"
    assert summary["errors"][0]["period"] == failed_period
    assert summary["rows"][0]["symbol"] == "600000.SH"
    frame = read_index(store, "attempt", archive)
    assert set(frame.select("instrument_id","period").iter_rows()) == survivors
