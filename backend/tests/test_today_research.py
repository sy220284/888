from datetime import date, datetime
from zoneinfo import ZoneInfo

import polars as pl

from app.services import today_research as research

CST = ZoneInfo("Asia/Shanghai")
FRIDAY = date(2026, 6, 5)
MONDAY = date(2026, 6, 8)
TUESDAY = date(2026, 6, 9)


def clock(hour, minute=0):
    return datetime(2026, 6, 8, hour, minute, tzinfo=CST)


def test_calendar_and_close_boundary():
    assert research.next_session(FRIDAY, "600000.SH", clock(9)) == MONDAY
    assert research.closed_through(clock(15, 34)) == date(2026, 6, 7)
    assert research.closed_through(clock(15, 35)) == MONDAY
    assert research.next_session(date(2026, 10, 8), "000001.SZ", clock(9)) == date(2026, 10, 9)


def test_followup_is_exact_and_never_uses_a_later_bar():
    watch = {"due": MONDAY.isoformat(), "direction": "above", "threshold": 11}
    assert research.evaluate(watch, 12, FRIDAY)["status"] == "pending"
    assert research.evaluate(watch, None, TUESDAY)["status"] == "missing"
    assert research.evaluate(watch, 11, MONDAY)["status"] == "hit"
    assert research.evaluate(watch, 10.99, MONDAY)["status"] == "miss"
    assert research.evaluate({**watch, "direction": "below"}, 10.99, MONDAY)["status"] == "hit"


def test_prices_skip_missing_invalid_and_later_dates():
    class Repo:
        def get_backtest_raw_daily(self, symbols, start, end):
            assert symbols == ["600000.SH", "600001.SH"]
            return pl.DataFrame({
                "symbol": ["600000.SH", "600000.SH", "600001.SH"],
                "date": [FRIDAY, TUESDAY, FRIDAY],
                "raw_close": [10.0, 100.0, float("nan")],
            })

    got = research.read_prices(Repo(), ["600001.SH", "600000.SH"], FRIDAY, MONDAY)
    assert got == {("600000.SH", FRIDAY): 10.0}


def test_store_is_idempotent_and_can_delete(tmp_path):
    payload = {"symbol": "600000.SH", "as_of": str(FRIDAY), "due": str(MONDAY),
               "direction": "above", "threshold": 11, "note": "条件", "anchor_close": 10}
    row = research.save(tmp_path, payload)
    assert research.save(tmp_path, payload) == row
    assert research.list_items(tmp_path) == [row]
    assert research.delete(tmp_path, row["id"]) is True
    assert research.delete(tmp_path, row["id"]) is False
    assert research.list_items(tmp_path) == []


def test_candidate_returns_are_raw_and_missing_stays_visible():
    rows = [{"symbol": "600000.SH", "note": "行业观察"}, {"symbol": "600001.SH"}]
    prices = {("600000.SH", FRIDAY): 10, ("600000.SH", MONDAY): 11}
    actual = research.candidates(rows, prices, MONDAY, FRIDAY)
    assert actual[0]["change_pct"] == 10.0
    assert actual[0]["note"] == "行业观察"
    assert actual[1]["close"] is None
    assert actual[1]["change_pct"] is None


def test_http_create_and_verify_with_persisted_local_bars(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.api import today_research as routes
    from app.main import app
    from app.repository import DataStore, KlineRepository
    from app.services import auth, watchlist

    repo = KlineRepository(DataStore(tmp_path))
    monkeypatch.setattr(app.state, "repo", repo, raising=False)
    monkeypatch.setattr(auth, "is_configured", lambda: True)
    monkeypatch.setattr(auth, "is_valid_session", lambda value: value == "fixture-login")
    monkeypatch.setattr(watchlist, "list_symbols", lambda: [{"symbol": "600000.SH", "note": "研究"}])
    monkeypatch.setattr(routes, "market_overview", lambda request, day: {
        "breadth": {"total": 1, "up": 1, "down": 0, "flat": 0},
        "amount": {"total": 100}, "industry_rank": {"leading": []},
    })
    monkeypatch.setattr(routes, "cn_now", lambda: clock(10))
    client = TestClient(app, client=("127.0.0.1", 12345))
    path = "/api/today-research"
    assert client.get(path).status_code == 401
    client.cookies.set("tf_session", "fixture-login")

    def append(day, price):
        repo.append_daily(pl.DataFrame({
            "date": [day], "symbol": ["600000.SH"], "open": [price], "high": [price],
            "low": [price], "close": [price], "volume": [100.0], "amount": [1000.0],
        }))

    try:
        assert client.get(path).json()["as_of"] is None
        append(FRIDAY, 10.0)
        brief = client.get(path).json()
        assert brief["market"]["breadth"]["up"] == 1
        assert brief["candidates"][0]["close"] == 10.0
        payload = {"symbol": "600000.SH", "as_of": str(FRIDAY), "direction": "above", "threshold": 11}
        assert client.post(f"{path}/observations", json={**payload, "as_of": str(MONDAY)}).status_code == 409
        response = client.post(f"{path}/observations", json=payload)
        assert response.status_code == 200, response.text
        created = response.json()
        assert created["due"] == str(MONDAY)
        assert client.post(f"{path}/observations", json=payload).json()["id"] == created["id"]

        append(MONDAY, 11.0)
        assert client.get(path).json()["observations"][0]["status"] == "pending"
        monkeypatch.setattr(routes, "cn_now", lambda: clock(15, 5))
        assert client.post(f"{path}/observations", json=payload).status_code == 409
        monkeypatch.setattr(routes, "cn_now", lambda: clock(16))
        verified = client.get(path).json()["observations"][0]
        assert (verified["status"], verified["observed_close"]) == ("hit", 11.0)
        assert client.delete(f"{path}/observations/{created['id']}").json() == {"ok": True}
        assert client.get(path).json()["observations"] == []
    finally:
        repo.db.close()
