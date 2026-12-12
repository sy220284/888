import json
from datetime import date, datetime, timedelta
from math import sin
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import polars as pl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.stock_analysis import router
from app.indicators.elliott import Pivot, _correction_chain, _shape, confirmed_pivots
from app.indicators.gann import gann_geometry
from app.services.three_theories import _aggregate, analyze_three_theories
from app.services.today_research import calendar_days

NOW = datetime(2026, 11, 13, 16, tzinfo=ZoneInfo("Asia/Shanghai"))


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


def points(prices):
    return [Pivot(i, price, bool(i % 2), i + 2) for i, price in enumerate(prices)]


@pytest.mark.parametrize(("prices", "expected"), [
    ([10, 14, 12, 22, 16, 26], "五浪推动"),
    ([10, 14, 12, 15, 14.5, 23], None),
    ([10, 20, 13, 19, 16, 18], "收敛三角调整"),
    ([10, 15, 13, 18, 11, 23], "扩张三角调整"),
    ([10, 15, 12, 18], "锯齿调整"),
    ([10, 15, 9, 17], "扩张平台"),
    ([10, 18, 13, 19, 16, 21], "倾斜三角"),
])
def test_wave_shapes(prices, expected):
    names = {shape.name for shape in _shape(points(prices))}
    assert (expected in names) if expected else not names


def test_downward_impulse_mirrors_upward_rules():
    prices = [30, 26, 28, 18, 24, 14]
    pivots = [Pivot(i, price, not bool(i % 2), i + 2) for i, price in enumerate(prices)]
    result = _shape(pivots)
    assert [(shape.name, shape.invalidation) for shape in result] == [("五浪推动", 30)]


def test_combination_requires_each_component_to_pass():
    assert _correction_chain(points([10, 15, 12, 18, 15, 21, 18, 25])).name == "双重组合调整"
    assert _correction_chain(points([10, 15, 12, 18, 15, 16, 9, 8])) is None


def test_pivot_confirmation_and_snapshot_no_future_data():
    history = bars()
    pivots = confirmed_pivots(history, 4)
    assert pivots
    assert all(p.confirmed_at == p.index + 4 for p in pivots)
    assert all(p.confirmed_at < len(history) for p in pivots)
    cutoff = NOW.date() - timedelta(days=30)
    repo = Repo()
    prefix = analyze_three_theories(repo, "600000.SH", "day", NOW, cutoff)
    repo.rows = [row for row in repo.rows if row["date"] <= cutoff.isoformat()]
    assert prefix == analyze_three_theories(repo, "600000.SH", "day", NOW, cutoff)
    assert prefix["chan"]["bis"] and prefix["chan"]["bi_zss"]
    assert prefix["chan"]["auxiliary"]["volume_evidence"] == "available"
    assert prefix["bars"][-1]["volume"] == 1000.0
    assert prefix["elliott_grammar"]["profile"] == "ew-888-cash-v2"
    assert prefix["elliott"]
    assert all(point["confirmed_at"] <= cutoff.isoformat()
               for wave in prefix["elliott"] for point in wave["points"])
    json.dumps(prefix, allow_nan=False)


@pytest.mark.parametrize("days_back", [30, 90, 150, 210])
def test_truncation_equivalence_scans_multiple_cutoffs(days_back):
    # Multi-cutoff scan: for every cutoff, analysing the full history as-of
    # the cutoff must equal analysing the physically truncated history.
    cutoff = NOW.date() - timedelta(days=days_back)
    repo = Repo()
    prefix = analyze_three_theories(repo, "600000.SH", "day", NOW, cutoff)
    repo.rows = [row for row in repo.rows if row["date"] <= cutoff.isoformat()]
    assert prefix == analyze_three_theories(repo, "600000.SH", "day", NOW, cutoff)
    assert all(point["confirmed_at"] <= cutoff.isoformat()
               for wave in prefix["elliott"] for point in wave["points"])


def test_gann_fan_scale_time_and_square_of_nine():
    history = bars(20)
    sessions = [date.fromisoformat(row["date"]) for row in history[::2]]
    earlier = gann_geometry(history, 0, 100, 1, 2, sessions)
    later = gann_geometry(history[:-2], 0, 100, 1, 2, sessions)
    one = next(ray for ray in earlier["fan"] if ray["ratio"] == "1×1")
    assert one["price"] == 138
    assert later["price_time_square"]["price"] == 134
    assert earlier["square_of_nine"][0]["upper"] == pytest.approx((10.25)**2)
    window = earlier["time_windows"][0]
    assert window["session_date"] == history[14]["date"]
    assert window["calendar_date"] == window["bar_date"] == history[7]["date"]
    assert gann_geometry(history, 1, 100, 1, 2, sessions)["time_windows"][0]["session_date"] is None


def test_week_and_month_discard_unfinished_candle():
    raw = [{**row, "date": date.fromisoformat(row["date"])} for row in bars(35)]
    friday = NOW.date()
    thursday = friday - timedelta(days=1)
    monday = friday + timedelta(days=3)
    closed = _aggregate(raw, "week", friday, [monday])
    assert closed[-1]["date"] == friday
    assert closed[-1]["open"] == raw[-5]["open"]
    open_week = _aggregate(raw[:-1], "week", thursday, [friday])
    assert open_week[-1]["date"] < thursday
    assert _aggregate(raw, "month", friday, [monday])[-1]["date"].month == 10


def test_api_parameters_and_real_calculation(monkeypatch):
    monkeypatch.setattr("app.api.stock_analysis.cn_now", lambda: NOW)
    app = FastAPI()
    app.state.repo = Repo()
    app.include_router(router)
    client = TestClient(app)
    path = "/api/stock-analysis/theories"

    response = client.get(path, params={"symbol": "600000.SH", "anchor": "2026-11-05",
                                        "anchor_side": "low", "price_per_bar": 1.25, "bi_standard": "106"})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["gann"]["anchor"]["date"] == "2026-11-05"
    assert data["gann"]["scale"] == 1.25
    assert data["chan"]["bi_standard"] == "106"
    assert data["chan"]["segment_decomposition"]["basis"] == "已完成线段"
    assert "same_level" in data["chan"]["segment_decomposition"]
    assert any(square["kind"] == "low" for square in data["gann"]["original_squares"])
    supplement = client.get(path, params={"symbol": "600000.SH", "bi_standard": "2007-09-18"})
    assert supplement.status_code == 200, supplement.text
    assert supplement.json()["provenance"]["bi_standard"] == "2007-09-18"
    for query in (
        {"anchor": "2026-11-05"}, {"as_of": "2026-11-14"}, {"price_per_bar": "nan"},
        {"anchor": "2000-01-01", "anchor_side": "high"}, {"period": "minutes"},
    ):
        assert client.get(path, params={"symbol": "600000.SH", **query}).status_code == 422


def test_assistant_reads_same_bounded_result(monkeypatch):
    from app.custom.assistant.tools import _get_stock_theories

    monkeypatch.setattr("app.market_time.cn_now", lambda: NOW)
    result = _get_stock_theories({"symbol": "600000.SH"}, SimpleNamespace(repo=Repo()))
    assert len(result["elliott"]) <= 3
    assert len(result["chan"]["bis"]) <= 3
    assert result["chan"]["counts"]["bis"] >= len(result["chan"]["bis"])
    assert all("children" not in row for row in result["elliott_grammar"]["candidates"])
    assert len(json.dumps(result, ensure_ascii=False).encode("utf-8")) <= 8000
    assert "bars" not in result


def test_panel_session_and_persisted_stock_prices(tmp_path, monkeypatch):
    from app.main import app
    from app.repository import DataStore, KlineRepository
    from app.services import auth

    repo = KlineRepository(DataStore(tmp_path))
    try:
        trading_days = {day.trading_date for day in calendar_days("XSHG", 2026) if day.is_open}
        source = {date.fromisoformat(row["date"]): row for row in bars()}
        repo.append_daily(pl.DataFrame([
            {**row, "date": day, "symbol": "600000.SH", "volume": 1000., "amount": 20000.}
            for day, row in source.items() if day in trading_days
        ]))
        monkeypatch.setattr(app.state, "repo", repo, raising=False)
        monkeypatch.setattr(auth, "is_configured", lambda: True)
        monkeypatch.setattr(auth, "is_valid_session", lambda token: token == "analysis-session")
        monkeypatch.setattr("app.api.stock_analysis.cn_now", lambda: NOW)
        client = TestClient(app, client=("127.0.0.1", 12345))
        path = "/api/stock-analysis/theories"
        params = {"symbol": "600000.SH", "period": "week", "as_of": "2026-11-12"}
        assert client.get(path, params=params).status_code == 401
        client.cookies.set("tf_session", "analysis-session")
        response = client.get(path, params=params)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["latest_bar"] == "2026-11-06"
        assert result["price_basis"] == "原始日 K（不复权）"
        assert result["bars"][-1]["close"] == source[date(2026, 11, 6)]["close"]
    finally:
        repo.db.close()


@pytest.mark.parametrize("asset", ["stock", "index", "etf"])
def test_theories_use_raw_asset_volume(tmp_path, asset):
    from app.repository import DataStore, KlineRepository
    from app.services.three_theories import _read_bars

    repo = KlineRepository(DataStore(tmp_path))
    try:
        symbol = {"stock": "600000.SH", "index": "000001.SH", "etf": "510300.SH"}[asset]
        repo.append_daily_asset(asset, pl.DataFrame([{
            "symbol": symbol, "date": NOW.date(), "open": 10., "high": 12.,
            "low": 9., "close": 11., "volume": 1234., "amount": 13574.,
        }]))
        frame = repo.get_backtest_raw_daily([symbol], NOW.date(), NOW.date(),
                                            asset_type=asset, include_volume=True)
        assert frame["raw_volume"].to_list() == [1234.]
        from unittest.mock import patch
        with patch.object(repo, "resolve_asset_type", return_value=asset):
            assert _read_bars(repo, symbol, NOW.date(), NOW.date())[0]["volume"] == 1234.
    finally:
        repo.db.close()


def test_completed_waves_use_the_same_hard_rules_as_the_recursive_parser():
    assert "五浪推动" not in {shape.name for shape in _shape(points([100, 120, 110, 130, 122, 145]))}
    downward = [Pivot(i, price, i % 2 == 0, i + 2) for i, price in enumerate([100, 80, 99, 75])]
    assert "锯齿调整" in {shape.name for shape in _shape(downward)}


def test_weekly_analysis_does_not_bridge_missing_session():
    from app.services.three_theories import _complete_input

    start = date(2026, 11, 2)
    sessions = [start + timedelta(days=i) for i in range(15) if (start + timedelta(days=i)).weekday() < 5]
    raw = [{"date": day, "open": 10, "high": 11, "low": 9, "close": 10}
           for day in sessions[:-1] if day != sessions[2]]
    rows, coverage = _complete_input(raw, "week", sessions[-2], sessions)
    assert coverage["missing_dates"] == [sessions[2].isoformat()]
    assert [row["date"] for row in _aggregate(rows, "week", sessions[-2], sessions)] == [sessions[-2]]


def test_chan_fractal_coordinates_keep_all_matching_original_extrema():
    from types import SimpleNamespace

    from app.services.three_theories import _fractal_coordinate

    stamps = [NOW + timedelta(days=i) for i in range(4)]
    inputs = [{"dt": day, "high": high} for day, high in zip(stamps, [10, 12, 11, 10], strict=True)]
    groups = [SimpleNamespace(dt=stamps[0], elements=[0]),
              SimpleNamespace(dt=stamps[2], elements=[1, 2]),
              SimpleNamespace(dt=stamps[3], elements=[3])]
    fractal = SimpleNamespace(kind="top", value=12, bar_index=1)
    coordinate = _fractal_coordinate(inputs, groups, fractal)
    assert coordinate["date"] == stamps[1].isoformat()
    assert coordinate["group_date"] == stamps[2].isoformat()
    inputs[2]["high"] = 12
    coordinate = _fractal_coordinate(inputs, groups, fractal)
    assert coordinate["date"] is None
    assert coordinate["source_dates"] == [day.isoformat() for day in stamps[1:3]]



def test_historical_week_close_and_early_anchor_use_published_sessions():
    from app.services.three_theories import MAX_DAILY_F1_BARS, visible_sessions

    sessions = [day for day in visible_sessions("600000.SH", date(2025, 1, 1), NOW) if day <= NOW.date()]
    repo = Repo()
    repo.rows = [{**row, "date": day.isoformat()} for row, day in zip(bars(len(sessions)), sessions, strict=True)]
    anchor = sessions[-390]
    assert anchor < NOW.date() - timedelta(days=480)
    daily = analyze_three_theories(repo, "600000.SH", "day", NOW, anchor=anchor, side="low", unit=1.)
    assert daily["gann"]["time_windows"][0]["session_date"] == sessions[-383].isoformat()
    assert len(daily["bars"]) == 420
    assert daily["chan"]["f1"]["observed_bars"] == min(len(sessions), MAX_DAILY_F1_BARS)
    assert daily["chan"]["f1"]["first_observed_at"][:10] < daily["bars"][0]["date"]
    thursday = NOW.date() - timedelta(days=1)
    friday = analyze_three_theories(repo, "600000.SH", "week", NOW, as_of=NOW.date())
    before_close = analyze_three_theories(repo, "600000.SH", "week", NOW, as_of=thursday)
    assert friday["latest_bar"] == NOW.date().isoformat()
    assert before_close["latest_bar"] < thursday.isoformat()


def test_input_provenance_is_causal_and_changes_after_source_revision():
    repo = Repo()
    cutoff = NOW.date() - timedelta(days=3)
    first = analyze_three_theories(repo, "600000.SH", "day", NOW, as_of=cutoff, bi_standard="2007-09-18")
    repo.rows[-1]["high"] += 7
    later = analyze_three_theories(repo, "600000.SH", "day", NOW, as_of=cutoff, bi_standard="2007-09-18")
    assert first == later
    # Change a verified trading bar rather than a weekend row that is quarantined.
    observed = next(row for row in repo.rows if row["date"] == first["latest_bar"])
    observed["high"] += 7
    revised = analyze_three_theories(repo, "600000.SH", "day", NOW, as_of=cutoff, bi_standard="2007-09-18")
    assert first["provenance"]["raw_daily_sha256"] != revised["provenance"]["raw_daily_sha256"]
    assert first["provenance"]["input_bars_sha256"] != revised["provenance"]["input_bars_sha256"]
    assert revised["chan"]["bi_standard"] == "2007-09-18"


def test_confirmed_nontrading_does_not_cut_history_but_unknown_gap_does():
    from app.services.three_theories import _complete_input

    start = date(2026, 11, 2)
    sessions = [start + timedelta(days=i) for i in range(19) if (start + timedelta(days=i)).weekday() < 5]
    rows = [{"date": day, "open": 10., "high": 11., "low": 9., "close": 10., "volume": 100.}
            for day in sessions[:-1] if day not in (sessions[2], sessions[6])]
    kept, coverage = _complete_input(rows, "day", sessions[-2], sessions, {sessions[2], sessions[6]})
    assert kept == rows
    assert coverage["nontrading_count"] == 2 and coverage["missing_count"] == 0
    kept, coverage = _complete_input(rows, "day", sessions[-2], sessions, {sessions[2]})
    assert kept[0]["date"] > sessions[6]
    assert coverage["missing_dates"] == [sessions[6].isoformat()]
    kept, coverage = _complete_input(rows, "week", sessions[-2], sessions, {sessions[2], sessions[6]})
    assert kept == rows and coverage["missing_count"] == 0


def test_nontrading_evidence_persists_and_conflicting_trade_retracts(tmp_path):
    from app.services.daily_trade_status import observe_daily_status, read_daily_status

    day = date(2026, 11, 2)
    row = {"symbol": "600000.SH", "date": day, "open": 10., "high": 10.,
           "low": 10., "close": 10., "volume": 0., "amount": 0.}
    observe_daily_status(tmp_path, "stock", pl.DataFrame([row]), "test", cutoff=day)
    assert day in read_daily_status(tmp_path, "stock", row["symbol"], day, day)
    assert not read_daily_status(tmp_path, "stock", "600001.SH", day, day)
    traded = {**row, "volume": 100., "amount": 1000.}
    observe_daily_status(tmp_path, "stock", pl.DataFrame([traded]), "test", cutoff=day)
    assert not read_daily_status(tmp_path, "stock", row["symbol"], day, day)
    observe_daily_status(tmp_path, "stock", pl.DataFrame([row, traded]), "test", cutoff=day)
    assert not read_daily_status(tmp_path, "stock", row["symbol"], day, day)


def test_all_periods_share_confirmed_nontrading_evidence(monkeypatch):
    from app.services import three_theories

    end = date(2026, 11, 6)
    start = end - timedelta(days=950)
    sessions = [start + timedelta(days=i) for i in range(960)
                if (start + timedelta(days=i)).weekday() < 5]
    halt = sessions[-31]
    repo = Repo()
    history = [d for d in sessions if d <= end and d != halt]
    repo.rows = [{**row, "date": d.isoformat()} for row, d in zip(bars(len(history)), history, strict=True)]
    monkeypatch.setattr(three_theories, "_visible_calendar", lambda *args: (sessions,set()))
    repo.get_daily_nontrading_evidence = lambda *args: {
        halt: {"source": "test", "reason": "explicit_zero_trade_observation"}}
    now = datetime.combine(end, datetime.min.time()).replace(hour=16, tzinfo=NOW.tzinfo)
    daily = analyze_three_theories(repo, "600000.SH", "day", now)
    assert len(daily["bars"]) == 420
    assert daily["chan"]["f1"]["observed_bars"] == len(history)
    assert daily["daily_coverage"]["missing_count"] == 0
    for period in ("week", "month"):
        result = analyze_three_theories(repo, "600000.SH", period, now)
        assert len(result["bars"]) > 20
        assert result["daily_coverage"]["nontrading_count"] == 1
        assert result["daily_coverage"]["missing_count"] == 0
    repo.get_daily_nontrading_evidence = lambda *args: {}
    truncated = analyze_three_theories(repo, "600000.SH", "day", now)
    assert len(truncated["bars"]) < 40
    assert truncated["daily_coverage"]["missing_count"] == 1


def test_section_projection_preserves_provenance_and_selected_detail(monkeypatch):
    monkeypatch.setattr("app.api.stock_analysis.cn_now", lambda: NOW)
    app = FastAPI()
    app.state.repo = Repo()
    app.include_router(router)
    client = TestClient(app)
    path = "/api/stock-analysis/theories"
    params = {"symbol": "600000.SH", "period": "day"}
    full = client.get(path, params=params)
    assert full.status_code == 200
    data = full.json()
    for section in ("summary", "chan", "elliott", "gann"):
        response = client.get(path, params={**params, "section": section})
        assert response.status_code == 200, response.text
        part = response.json()
        assert part["section"] == section
        assert part["provenance"] == data["provenance"]
        assert part["bars"] == data["bars"]
        assert len(response.content) < len(full.content)
        assert part["overview"]["elliott_count"] == len(data["elliott_grammar"]["candidates"])
        for key in ("chan", "elliott", "gann"):
            assert part[key] == (data[key] if key == section else [] if key == "elliott" else None)
        print(f"section {section}: {len(response.content)} bytes / full {len(full.content)} bytes")
    assert client.get(path, params={**params, "section": "unknown"}).status_code == 422
    assert "elliott_coarse" not in data
    coarse = client.get(path, params={**params, "section": "elliott"}).json()
    assert coarse["elliott_coarse_search"]["scope"] == "price_geometry_only"
    assert coarse["elliott_coarse_ranges"] is not None
    assert "elliott_history_order" not in data
    assert sorted(coarse["elliott_history_order"]) == list(range(len(coarse["elliott"]) + len(coarse["elliott_coarse"])))
    all_overlays = client.get(path, params={**params, "wave_coarse": True}).json()
    assert all_overlays["elliott_coarse_ranges"] == coarse["elliott_coarse_ranges"]
    assert all_overlays["forecast"] == data["forecast"]

    proof = data["provenance"]["input_bars_sha256"]
    reused = client.get(path, params={**params, "section": "chan", "chart_sha256": proof}).json()
    assert reused["chart_reused"] is True and reused["bars"] == []
    assert reused["provenance"] == data["provenance"] and reused["chan"] == data["chan"]
    revised = client.get(path, params={**params, "section": "chan", "chart_sha256": "0"*64}).json()
    assert not revised.get("chart_reused") and revised["bars"] == data["bars"]
    assert client.get(path, params={**params, "chart_sha256": "invalid"}).status_code == 422

    interval = {**params, "section": "elliott", "detail_only": True, "chart_sha256": proof,
                "wave_start": data["bars"][0]["date"], "wave_end": data["bars"][-1]["date"], "wave_family": "I"}
    checked = client.get(path, params=interval)
    assert checked.status_code == 200, checked.text
    scoped = checked.json()
    assert set(scoped) == {"chart_sha256", "interval"}
    assert scoped["chart_sha256"] == proof
    assert scoped["interval"]["status"] == "no_match"
    assert not scoped["interval"]["paths"]
    assert client.get(path, params={**interval, "chart_sha256": "0"*64}).status_code == 409
    assert client.get(path, params={**interval, "section": "chan"}).status_code == 422
    assert client.get(path, params={**interval, "wave_end": interval["wave_start"]}).status_code == 422


@pytest.mark.parametrize("section", ["chan", "elliott", "gann"])
def test_focused_analysis_only_runs_the_requested_theory(monkeypatch, section):
    from app.services import three_theories as svc

    repo = Repo()
    full = svc.analyze_three_theories(repo, "600000.SH", "day", NOW)
    calls = set()
    for theory, name in {"chan": "analyze_chan_profile", "elliott": "parse_wave_grammar", "gann": "_gann"}.items():
        original = getattr(svc, name)

        def record(*args, implementation=original, label=theory, **kwargs):
            calls.add(label)
            return implementation(*args, **kwargs)

        monkeypatch.setattr(svc, name, record)
    svc._CHART_WORK.clear()
    svc._ANALYSIS_WORK.clear()
    detail = svc.analyze_three_theories(repo, "600000.SH", "day", NOW, theory=section)
    assert calls == {section}
    assert detail[section] == full[section]
    assert detail["provenance"] == full["provenance"]
    assert detail["forecast"]["selected"][section] == full["forecast"]["selected"][section]
    assert all(value is None for key, value in detail["forecast"]["selected"].items() if key != section)


def test_cold_screen_uses_same_directions_without_gann_report_calculations(monkeypatch):
    from app.indicators import theory_forecasts
    from app.services import three_theories as svc

    repo = Repo()
    full = svc.analyze_three_theories(repo, "600000.SH", "day", NOW)
    svc._ANALYSIS_WORK.clear()
    def report_only(*args, **kwargs):
        pytest.fail("选股不应执行只供报告展示的江恩几何")
    monkeypatch.setattr(theory_forecasts, "gann_geometry", report_only)
    monkeypatch.setattr(svc, "_gann", report_only)
    with svc.theory_scope():
        screen = svc._analyze_three_theories(repo, "600000.SH", "day", NOW, screen_only=True)
    assert screen == svc._screen_projection(full)


def test_weekend_uses_last_closed_session_unless_replay_explicit():
    saturday = NOW + timedelta(days=1)
    for stamp in (saturday, NOW.replace(hour=9) + timedelta(days=3)):
        current = analyze_three_theories(Repo(), "600000.SH", "day", stamp, theory="chan")
        assert current["cutoff"] == NOW.date().isoformat()
    replay = analyze_three_theories(Repo(), "600000.SH", "day", saturday, saturday.date(), theory="chan")
    assert replay["cutoff"] == saturday.date().isoformat()


def test_evaluation_captures_actual_wave_governance_without_public_payload_changes():
    repo = Repo()
    scenarios = {}
    cutoff = NOW.date() - timedelta(days=30)
    payload = analyze_three_theories(repo, "600000.SH", "day", NOW, cutoff, capture_wave=scenarios)
    assert scenarios["governance"] == payload["elliott_governance"]
    assert scenarios["recognition"] == payload["elliott"]
    assert payload == analyze_three_theories(repo, "600000.SH", "day", NOW, cutoff)
