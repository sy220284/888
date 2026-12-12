"""F1 forward ledger: registration idempotency, horizon backfill, summary."""
from datetime import date, timedelta
from types import SimpleNamespace

from app.services.theory_forward_ledger import (
    backfill,
    extract_f1_points,
    register_points,
    summary,
)

START = date(2025, 1, 1)
SYMBOL = "000001.SZ"


def _repo(tmp_path):
    return SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))


def _bars(closes, *, start=START):
    return [{"date": start + timedelta(days=i), "open": c, "close": c,
             "high": c + 0.5, "low": c - 0.5} for i, c in enumerate(closes)]


def _d(i):
    return (START + timedelta(days=i)).isoformat() + " 00:00:00"


def _payload(*, confirmed=8, cutoff=10):
    return {
        "cutoff": (START + timedelta(days=cutoff)).isoformat(),
        "chan": {"f1": {"levels": [{"level": "L1", "movements": [],
                                     "next_level_points": {
                                         "first_points": [
                                             {"kind": "buy1", "dt": _d(5),
                                              "confirmed_dt": _d(confirmed), "price": 99.0}],
                                         "second_points": [
                                             {"kind": "sell2", "dt": _d(6),
                                              "confirmed_dt": _d(confirmed), "price": 101.0}],
                                         "third_points": [
                                             # No confirmed_dt: never registered.
                                             {"kind": "buy3", "dt": _d(7), "price": 99.0},
                                             # No buy/sell direction: never registered.
                                             {"kind": "watch", "dt": _d(7),
                                              "confirmed_dt": _d(confirmed), "price": 99.0}],
                                     }}]}},
    }


def test_extract_skips_unconfirmed_undirected_and_future_points():
    points = extract_f1_points(_payload())
    assert [(p["category"], p["kind"]) for p in points] == [
        ("first_points", "buy1"), ("second_points", "sell2")]
    assert all(p["direction"] in (1, -1) for p in points)
    # Confirmed after the payload cutoff: a future confirmation is skipped.
    assert extract_f1_points(_payload(confirmed=12, cutoff=10)) == []


def test_register_is_idempotent_and_summary_counts(tmp_path):
    repo = _repo(tmp_path)
    assert register_points(repo, SYMBOL, _payload(), START + timedelta(days=10), observed_on=START + timedelta(days=10)) == 2
    assert register_points(repo, SYMBOL, _payload(), START + timedelta(days=10), observed_on=START + timedelta(days=10)) == 0
    assert register_points(repo, SYMBOL, _payload(), START + timedelta(days=11), observed_on=START + timedelta(days=11)) == 0
    out = summary(repo)
    assert out["registered"] == 2 and out["pending"] == 2
    assert out["resolved"] == {"h5": 0, "h10": 0, "h20": 0}
    assert summary(_repo(tmp_path / "empty"))["registered"] == 0


def test_backfill_resolves_horizons_as_they_mature(tmp_path):
    repo = _repo(tmp_path)
    register_points(repo, SYMBOL, _payload(), START + timedelta(days=10), observed_on=START + timedelta(days=10))
    closes = [100.0] * 9 + [100.0 + (i - 8) for i in range(9, 40)]
    bars = _bars(closes)

    def loader(_repo, _symbol, _start, _end):
        return [b for b in bars if _start <= b["date"] <= _end], "qfq"

    calls = []
    def counted(*args):
        calls.append(args[1:])
        return loader(*args)

    as_of = START + timedelta(days=15)
    out = backfill(repo, as_of, load_bars=counted)
    assert len(calls) == 1
    assert out == {"examined": 2, "resolved": {"h5": 2, "h10": 0, "h20": 0}, "errors": {}}
    # Buy entry rises (hit), sell entry falls in signed terms (miss).
    result = summary(repo)
    assert result["resolved"] == {"h5": 2, "h10": 0, "h20": 0}
    assert result["hits"] == {"h5": 1, "h10": 0, "h20": 0}
    assert result["pending"] == 2
    # Full window: every horizon resolves, and a repeat backfill adds nothing.
    out = backfill(repo, START + timedelta(days=39), load_bars=loader)
    assert out["resolved"] == {"h5": 0, "h10": 2, "h20": 2}
    result = summary(repo)
    assert result["pending"] == 0
    assert result["resolved"] == {"h5": 2, "h10": 2, "h20": 2}
    assert result["hits"]["h20"] == 1
    assert backfill(repo, START + timedelta(days=39), load_bars=loader)["resolved"] == {
        "h5": 0, "h10": 0, "h20": 0}


def test_backfill_skips_entries_confirmed_after_as_of(tmp_path):
    repo = _repo(tmp_path)
    register_points(repo, SYMBOL, _payload(), START + timedelta(days=10), observed_on=START + timedelta(days=10))
    bars = _bars([100.0] * 40)

    def loader(_repo, _symbol, _start, _end):
        return [b for b in bars if _start <= b["date"] <= _end], "qfq"
    assert backfill(repo, START + timedelta(days=5), load_bars=loader)["examined"] == 2
    assert summary(repo)["resolved"] == {"h5": 0, "h10": 0, "h20": 0}


def test_screen_projection_carries_f1_points_for_registration():
    from app.services.three_theories import _screen_projection

    payload = {"symbol": SYMBOL, "period": "day",
               "cutoff": (START + timedelta(days=10)).isoformat(),
               "latest_bar": {}, "daily_coverage": {}, "provenance": {},
               "chan": _payload()["chan"], "elliott": [],
               "elliott_grammar": None, "elliott_cross_period": {},
               "gann": {}, "gann_calendar_replay": {}, "forecast": {}}
    projected = _screen_projection(payload)
    assert projected["section"] == "screen"
    assert [(p["category"], p["kind"]) for p in projected["f1_points"]] == [
        ("first_points", "buy1"), ("second_points", "sell2")]
    assert "next_level_points" not in projected
    assert extract_f1_points(projected) == extract_f1_points(payload)


def test_register_screen_payload(tmp_path):
    repo = _repo(tmp_path)
    payload = _payload()
    projected = {"section": "screen", "cutoff": payload["cutoff"],
                 "f1_points": extract_f1_points(payload)}
    assert register_points(repo, SYMBOL, projected, START + timedelta(days=10), observed_on=START + timedelta(days=10)) == 2
    assert summary(repo)["registered"] == 2


def test_historical_registration_and_profile_version_isolation(tmp_path):
    repo = _repo(tmp_path)
    cutoff = START + timedelta(days=10)
    assert register_points(repo, SYMBOL, _payload(), cutoff, observed_on=cutoff + timedelta(days=1)) == 0
    assert register_points(repo, SYMBOL, _payload(), cutoff, observed_on=cutoff, algorithm="A") == 2
    assert summary(repo, algorithm="A")["registered"] == 2
    assert summary(repo, algorithm="B")["registered"] == 0
    from app.services.theory_forward_ledger import DEFAULT_PROFILE
    assert summary(repo, algorithm="A", settings={**DEFAULT_PROFILE, "bi_standard": "106"})["registered"] == 0


def test_never_backfills_before_actual_observation(tmp_path):
    repo = _repo(tmp_path)
    cutoff = START + timedelta(days=10)
    register_points(repo, SYMBOL, _payload(), cutoff, observed_on=cutoff)
    bars = _bars([100.0] * 40)
    def loader(repo, symbol, start, end):
        assert start == cutoff
        return [b for b in bars if start <= b["date"] <= end], "qfq"
    assert backfill(repo, cutoff + timedelta(days=4), load_bars=loader)["resolved"]["h5"] == 0
    assert backfill(repo, cutoff + timedelta(days=5), load_bars=loader)["resolved"]["h5"] == 2


def test_basis_conflict_remains_pending(tmp_path):
    repo = _repo(tmp_path)
    cutoff = START + timedelta(days=10)
    register_points(repo, SYMBOL, _payload(), cutoff, observed_on=cutoff)
    out = backfill(repo, cutoff + timedelta(days=30), load_bars=lambda *a: (_bars([100.0]*31, start=cutoff), "raw"))
    assert out["errors"] and summary(repo)["backfill_pending"]
    assert summary(repo)["resolved"]["h5"] == 0


def test_daily_bars_stops_on_unexplained_gap_but_skips_confirmed_suspension(tmp_path, monkeypatch):
    from app.services import three_theories
    from app.services.theory_forward_ledger import _daily_bars, DEFAULT_PROFILE
    import json

    repo = _repo(tmp_path)
    repo.resolve_asset_type = lambda symbol: "stock"
    sessions = [START + timedelta(days=i) for i in range(8)]
    bars = [bar for i, bar in enumerate(_bars([100.0] * 8)) if i not in (2, 4)]
    monkeypatch.setattr(three_theories, "_prepare_history", lambda *a: three_theories.PreparedTheoryHistory(
        *a[1:], sessions, {sessions[2]: {}}, bars, [], bars, {}, "qfq", ()))
    profile = json.dumps([DEFAULT_PROFILE[k] for k in ("asset_type", "period", "price_basis", "bi_standard")])
    rows, basis = _daily_bars(repo, SYMBOL, START, sessions[-1], profile)
    assert basis == "qfq"
    assert [row["date"] for row in rows] == [sessions[i] for i in (0, 1, 3)]


def test_missing_daily_sessions_are_not_registered_as_confirmed_f1(tmp_path):
    repo = _repo(tmp_path)
    cutoff = START + timedelta(days=10)
    full = _payload()
    points = extract_f1_points(full)
    assert len(points) == 2
    coverage = {"status": "truncated_at_missing_session"}
    partial = {**full, "daily_coverage": coverage}
    legacy_projection = {"section": "screen", "cutoff": full["cutoff"], "f1_points": points,
                         "daily_coverage": coverage}
    for observation in (partial, legacy_projection):
        assert register_points(repo, SYMBOL, observation, cutoff, observed_on=cutoff) == 0
    assert summary(repo)["registered"] == 0
    assert register_points(repo, SYMBOL, {**full, "daily_coverage": {"status": "checked"}},
                           cutoff, observed_on=cutoff) == 2


def test_new_release_advances_old_horizons_without_mixing_versions(tmp_path):
    from app.services.theory_forward_ledger import DEFAULT_PROFILE, pending_versions
    repo = _repo(tmp_path)
    cutoff = START + timedelta(days=10)
    register_points(repo, SYMBOL, _payload(), cutoff, observed_on=cutoff, algorithm="old")
    def loader(*args):
        return _bars([100.0]*21, start=cutoff), "qfq"
    backfill(repo, cutoff, algorithm="old", load_bars=lambda *a: (_bars([100.0], start=cutoff), "qfq"))
    later = cutoff + timedelta(days=20)
    register_points(repo, SYMBOL, _payload(), later, observed_on=later, algorithm="new")
    assert set(pending_versions(repo, DEFAULT_PROFILE)) == {"old", "new"}
    backfill(repo, later, algorithm="old", load_bars=loader)
    now = summary(repo, algorithm="new")
    assert now["pending"] == 2
    assert now["previous_versions"] == [{"algorithm": "old", "registered": 2, "pending": 0}]
