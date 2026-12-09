"""批量概览只读存证投影：有存证给方向、无存证给不足、单只失败不整单作废。"""
from datetime import date, datetime, timedelta
from math import sin
from zoneinfo import ZoneInfo

import polars as pl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.stock_analysis import router
from app.services import theory_overview
from app.services import three_theories as svc

NOW = datetime(2026, 11, 13, 16, tzinfo=ZoneInfo("Asia/Shanghai"))
CUTOFF = NOW.date().isoformat()


def projection(symbol, selected):
    return {
        "symbol": symbol, "period": "day", "cutoff": CUTOFF, "latest_bar": CUTOFF,
        "daily_coverage": {"status": "complete", "calendar_prefix_unverified": False},
        "provenance": {}, "section": "screen",
        "overview": {"f1_count": 1, "elliott_count": 2, "cross_status": None, "adjacent_status": None},
        "forecast": {"status": "available", "observed_at": CUTOFF, "origin_date": CUTOFF,
                     "selected": selected, "agreement": {"directions": {}, "status": "partial_agreement"}},
    }


def selected(direction):
    if direction is None:
        return None
    return {"direction": direction, "evidence_known_at": CUTOFF, "observed_at": CUTOFF}


def stub_snapshot(monkeypatch, rows=None, state="current", errors=None):
    from types import SimpleNamespace
    repo = SimpleNamespace(resolve_asset_type=lambda s: "etf" if s.startswith("5") else "stock")
    calls = []
    def published(repo, req, *, now):
        calls.append(req)
        if errors and req.asset_type in errors:
            raise errors[req.asset_type]
        if rows is None:
            return None
        return {"as_of": CUTOFF, "snapshot_state": state, "rows": rows}
    monkeypatch.setattr(theory_overview.screen, "published", published)
    return repo, calls


def test_overview_batch_reads_one_snapshot_per_asset(monkeypatch):
    repo, calls = stub_snapshot(monkeypatch, [
        {"evaluable":True,"symbol":"600000.SH","chan":1,"elliott":-1,"gann":None,"latest_bar":CUTOFF},
        {"evaluable":True,"symbol":"000001.SZ","chan":-1,"elliott":None,"gann":1,"latest_bar":CUTOFF},
    ])
    result = theory_overview.overview_batch(repo, ["600000.SH","000001.SZ","000002.SZ"], NOW, as_of=NOW.date())
    assert result["items"][0]["chan_direction"] == "up"
    assert result["items"][1]["gann_direction"] == "up"
    assert result["items"][2]["evidence_status"] == "insufficient"
    assert len(calls)==1 and calls[0].as_of==NOW.date()
    assert calls[0].period=="day" and calls[0].price_basis=="qfq" and calls[0].bi_standard=="81"


@pytest.mark.parametrize("state", ["previous","source_changed"])
def test_overview_rejects_wrong_source(monkeypatch,state):
    repo, _ = stub_snapshot(monkeypatch,[{"evaluable":True,"symbol":"600000.SH","chan":1,"elliott":1,"gann":1,"latest_bar":CUTOFF}],state)
    assert theory_overview.overview_batch(repo,["600000.SH"],NOW)["items"][0]["evidence_status"]=="insufficient"


def test_overview_batch_without_evidence_is_insufficient(monkeypatch):
    repo, _ = stub_snapshot(monkeypatch)
    assert theory_overview.overview_batch(repo, ["600000.SH"], NOW)["items"][0]["evidence_status"] == "insufficient"


def test_overview_batch_one_asset_failure_does_not_void_others(monkeypatch):
    repo, calls = stub_snapshot(monkeypatch,[{"evaluable":True,"symbol":"600000.SH","chan":1,"elliott":1,"gann":-1,"latest_bar":CUTOFF}],
                                errors={"etf":ValueError("存证损坏")})
    result = theory_overview.overview_batch(repo,["600000.SH","510300.SH","510500.SH"],NOW)
    assert [i["evidence_status"] for i in result["items"]]==["ok","error","error"]
    assert len(calls)==2


def bars(count=280):
    return [
        {"date": (NOW.date() - timedelta(days=count - index - 1)).isoformat(),
         "open": p, "high": p + .2, "low": p - .2, "close": p}
        for index in range(count)
        for p in [20 + 4 * sin(index / 4) + 3 * sin(index / 23) + index / 90]
    ]


class Repo:
    def __init__(self):
        self.rows = bars()

    def resolve_asset_type(self, symbol):
        return "stock"

    def get_backtest_raw_daily(self, symbols, start, end, *, asset_type="stock", include_volume=False):
        return pl.DataFrame([
            {"date": date.fromisoformat(row["date"]),
             **{f"raw_{key}": row[key] for key in ("open", "close", "high", "low")},
             **({"raw_volume": 1000.0} if include_volume else {})}
            for row in self.rows
        ])


def test_cached_screen_projection_miss_never_calculates(monkeypatch):
    svc._ANALYSIS_WORK.clear()
    monkeypatch.setattr(svc, "_calculate_prepared",
                        lambda *args, **kwargs: pytest.fail("cache_only 不得触发三理论计算"))
    with pytest.raises(svc.TheoryEvidenceUnavailable):
        svc.cached_screen_projection(Repo(), "600000.SH", "day", NOW)


def test_cached_screen_projection_reuses_analysis_cache():
    repo = Repo()
    full = svc.analyze_three_theories(repo, "600000.SH", "day", NOW)
    try:
        assert svc.cached_screen_projection(repo, "600000.SH", "day", NOW) == svc._screen_projection(full)
    finally:
        svc._ANALYSIS_WORK.clear()


def test_cached_screen_projection_reuses_screen_only_memory_cache(monkeypatch):
    repo = Repo()
    svc._ANALYSIS_WORK.clear()
    try:
        screen = svc._analyze_three_theories(repo, "600000.SH", "day", NOW, screen_only=True)
        monkeypatch.setattr(svc, "read_structure",
                            lambda *args, **kwargs: pytest.fail("内存命中无需访问磁盘"))
        assert svc.cached_screen_projection(repo, "600000.SH", "day", NOW) == screen
    finally:
        svc._ANALYSIS_WORK.clear()


def test_api_overview_batch_partial_and_validation(monkeypatch):
    monkeypatch.setattr("app.api.stock_analysis.cn_now", lambda: NOW)
    repo, calls = stub_snapshot(monkeypatch,[{"evaluable":True,"symbol":"600000.SH","chan":-1,"elliott":None,"gann":1,"latest_bar":CUTOFF}])
    app = FastAPI()
    app.state.repo = repo
    app.include_router(router)
    client = TestClient(app)
    path = "/api/stock-analysis/theories/overview-batch"

    response = client.post(path, json={"symbols": ["600000.SH", "000001.SZ", "600000.SH"], "as_of": CUTOFF})
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert [item["symbol"] for item in items] == ["600000.SH", "000001.SZ"]  # 去重保序
    assert items[0]["chan_direction"] == "down" and items[0]["gann_direction"] == "up"
    assert items[0]["elliott_direction"] is None and items[0]["evidence_status"] == "ok"
    assert items[1]["evidence_status"] == "insufficient"
    assert len(calls) == 1 and calls[0].as_of == NOW.date()
    assert client.post(path, json={"symbols": ["600000.SH"], "as_of": "2030-01-01"}).status_code == 422

    assert client.post(path, json={"symbols": ["600000"]}).status_code == 422
    assert client.post(path, json={"symbols": []}).status_code == 422
    too_many = [f"{600000 + i}.SH" for i in range(theory_overview.MAX_SYMBOLS + 1)]
    assert client.post(path, json={"symbols": too_many}).status_code == 422
