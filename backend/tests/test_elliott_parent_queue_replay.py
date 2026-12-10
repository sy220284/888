import pytest
from test_elliott_sparse_search import zigzag

from app.indicators.elliott_grammar import parse_wave_grammar
from scripts.replay_elliott_parent_queue import chart_report


@pytest.mark.parametrize("mirror", [1, -1])
def test_evidence_queue_finds_confirmed_native_tree_at_cutoff(mirror):
    bars, _ = zigzag(mirror)
    receipt = chart_report(bars, "day", budget=18_000, coverage_verified=True)
    queue = receipt["shadow"]["fixed"]
    assert queue["jobs"] > 0
    assert queue["spent"] <= 18_000
    assert any(r["family"] == "Z" for r in queue["recursive"])
    for row in queue["recursive"]:
        check = parse_wave_grammar(bars, endpoint_query=(row["endpoints"][0], row["endpoints"][-1]), families=(row["family"],))
        assert any(c["status"] == "recursive_pass" for c in check["candidates"])
        assert row["confirmed_at"] <= bars[-1]["date"]


def test_queue_handles_absence_and_refuses_insufficient_budget():
    assert chart_report([], "day", budget=18_000, coverage_verified=True)["shadow"]["fixed"]["jobs"] == 0
    bars, _ = zigzag(1)
    with pytest.raises(ValueError, match="budget"):
        chart_report(bars, "day", budget=1, coverage_verified=True)


def test_shadow_replays_preserve_same_cutoff_and_budget():
    bars, _ = zigzag(1)
    cutoff = bars[-2]["date"]
    prefix = [bar for bar in bars if bar["date"] <= cutoff]
    receipt = chart_report(prefix, "day", budget=300, max_jobs=3, coverage_verified=True)
    assert receipt["profile"]["known_from"] == cutoff
    assert receipt["shadow"]["fixed"] == receipt["shadow"]["volatility_elasticity"]
    for arm in receipt["shadow"].values():
        assert arm["jobs"] <= 3
        assert arm["spent"] <= 300
        assert all(node["confirmed_at"] <= cutoff for node in arm["recursive"])


def test_replay_gates_early_invalid_quotes_and_unverified_coverage(monkeypatch):
    from scripts import replay_elliott_parent_queue as replay

    bars, _ = zigzag(1)
    def must_not_parse(*args, **kwargs):
        pytest.fail("invalid or unverified chart reached the grammar")
    monkeypatch.setattr(replay, "parse_wave_grammar", must_not_parse)
    first = [{**bars[0], "high": float("nan")}, *bars[1:]]
    for chart, verified, reason in [(first, True, "invalid_ohlc"),
                                    ([bars[1], bars[0], *bars[2:]], True, "invalid_dates"),
                                    (bars, False, "unverified_coverage")]:
        result = replay.chart_report(chart, "day", budget=18_000, coverage_verified=verified)
        assert result["profile"]["reason"] == reason
        assert all(not arm["checked"] for arm in result["shadow"].values())


def test_calendar_receipt_distinguishes_unknown_gap_and_off_calendar():
    from scripts.replay_elliott_parent_queue import chart_coverage

    bars, _ = zigzag(1)
    sessions = tuple(c["date"] for c in bars)
    assert chart_coverage(bars, sessions)["status"] == "verified"
    assert chart_coverage(bars[:5]+bars[6:], sessions) == {"status": "missing_sessions", "missing_sessions": 1}
    assert chart_coverage(bars, sessions[1:])["status"] == "date_not_in_calendar"
    assert chart_coverage(bars, None)["status"] == "unverified_coverage"


def test_pinned_calendar_is_extracted_without_looking_at_future_table(tmp_path):
    import io
    import tarfile
    from hashlib import sha256

    from scripts.replay_elliott_parent_queue import archive_sessions

    file = tmp_path / "archive.tgz"
    with tarfile.open(file, "w:gz") as archive:
        for name, text in [("day_future.txt", b"2025-01-02\n2025-02-01\n"),
                           ("day.txt", b"2025-01-02\n2025-01-03\n")]:
            member = tarfile.TarInfo("qlib_bin/calendars/" + name)
            member.size = len(text)
            archive.addfile(member, io.BytesIO(text))
    assert archive_sessions(file, sha256(file.read_bytes()).hexdigest()) == ("2025-01-02", "2025-01-03")
    with pytest.raises(ValueError, match="digest"):
        archive_sessions(file, "0" * 64)
