"""Executable receipt, admission, and rule emission contracts."""
import ast
from pathlib import Path
from datetime import date, timedelta

from app.indicators import elliott, elliott_cross_period
from app.indicators.theory_search_budget import SearchBudget, SearchLedger
from app.indicators.theory_rulebook import CHAN, GANN, EW, RULES
from app.indicators.elliott_grammar import geometry, validate_pattern
from app.indicators.gann import frozen_atr_fan, gann_geometry, gann_swing_indicator
from app.indicators.gann_original import calibrated_chart_cell
from app.indicators.chan_divergence import divergence_summary
from app.indicators.chan_center_exit import center_transitions, observe_center_exits
from chan import track_center_lineage

from test_three_theories import Repo, NOW, analyze_three_theories
from test_chan_center_exit import scenario


def test_search_receipt_semantics(monkeypatch):
    def parser(bars, *, budget, **kwargs):
        sub = SearchBudget(budget)
        sub.record(budget, exhausted=True)
        return {"partitions_examined": budget, "combinations_examined": 0,
                "budget_exhausted": True, "search_receipt": sub.snapshot(), "candidates": []}
    monkeypatch.setattr(elliott, "parse_wave_grammar", parser)
    record = {"points": [{"label": "W", "date": "a", "price": 10},
                         {"label": "X", "date": "b", "price": 5}]}
    ledger = SearchLedger(60000)
    lane = ledger.reserve("subdivision", 60000)
    proof = elliott._connector_evidence(record, [], lane, {}, {})
    assert proof[0]["status"] == "budget_exhausted"
    assert lane.spent == 512 and not lane.exhausted
    assert ledger.snapshot()["child_limits"] == {"connector:limit": 1}
    assert ledger.snapshot()["stopped_by"] == ["subquery_cap"]
    real = SearchBudget(400)
    elliott._connector_evidence(record, [], real, {}, {})
    assert real.exhausted and real.spent == 400 and not real.snapshot()["sub_limited"]


def test_gap_blocks_forecast(monkeypatch):
    from app.services import three_theories
    from app.services.theory_screener import screen_row
    repo = Repo()
    # Remove an actual open session, not a weekend.
    days = [d.trading_date for d in three_theories.calendar_days("XSHG", NOW.year)
            if d.is_open and d.trading_date < NOW.date()]
    existing = {r["date"] for r in repo.rows}
    missing = next(d.isoformat() for d in reversed(days[:-15]) if d.isoformat() in existing)
    repo.rows = [r for r in repo.rows if r["date"] != missing]
    def forbidden(*args, **kwargs):
        raise AssertionError("不完整行情不应进入任何理论引擎")
    monkeypatch.setattr(three_theories, "_calculate_prepared", forbidden)
    for period in ("day", "week", "month"):
        result = analyze_three_theories(repo, "600000.SH", period, NOW)
        assert result["analysis_status"] == "not_evaluable"
        assert result["forecast"]["status"] == "unavailable"
        assert result["latest_bar"] is None and not result["bars"]
        assert result["historical_preview"]["latest_bar"] < missing
        assert screen_row(result, NOW.date())["evaluable"] is False


def test_rulebook_emission():
    rows = [{"date": (date(2025, 1, 1) + timedelta(days=i)).isoformat(),
             "low": 10+i, "high": 12+i, "close": 11+i} for i in range(20)]
    geometry_result = gann_geometry(rows, 0, 10, 1, 1)
    chan = analyze_three_theories(Repo(), "600000.SH", "day", NOW)["chan"]
    units = scenario([108,100,110,104,118,108])
    exit_event = observe_center_exits(units, units[-1].confirmed_dt, "trend",
        track_center_lineage(units, units[-1].confirmed_dt, "trend"))["events"][-1]
    records = [chan["stroke_evidence"], divergence_summary(chan)["primary"], exit_event,
        calibrated_chart_cell("m402-spiral-v1", "7", origin_price="5", price_per_cell=".25"),
        geometry_result["fan_calibration"], geometry_result["time_windows"][0],
        frozen_atr_fan(rows, 0, 14, 10, 1), gann_swing_indicator(rows, 3)]
    expected = {CHAN.PEN, CHAN.EXIT, CHAN.DIVERGENCE, GANN.GRID, GANN.ANGLE, GANN.FAN, GANN.S1949, GANN.COUNT}
    assert {r["rule_id"] for r in records} == expected
    assert all(r["reason"].split(":")[0] == r["rule_id"] for r in records)
    # Hard-rule rejection paths are executed, not merely searched in source.
    checks = [
        geometry("I", [100,120,110,132,121,151]),
        validate_pattern("I", [100,120,109,144,130,140], ["I","Z","I","Z","E"], "I.1"),
        geometry("L", [100,120,109,144,130,150]),
        geometry("Z", [100,120,99,130]),
        geometry("F", [100,120,105,130]),
        geometry("T", [100,120,110,140,130,150]),
        validate_pattern("L", [100,130,109,136,120,140], ["Z"]*5, "I.3"),
        validate_pattern("I", [100,120,109,144,130,150], ["Z"]*5, "I.1"),
        validate_pattern("MZ", [100,80,89,72], ["Z","Z","Z"], "I.2"),
    ]
    assert {r["reason"].split(":")[0] for r in checks} == {
        EW.R01, EW.R02, EW.R03, EW.R04, EW.R05, EW.R06, EW.R07, EW.G, EW.COMPOUND}
    for prices in ([108,100,110,104,112,105,111],
                   [110,100,112,104,125,111,124,113,126,114],
                   [110,100,111,104,112,105,112,106,111,105]):
        units = scenario(prices)
        records.extend(center_transitions(track_center_lineage(units, units[-1].confirmed_dt, "middle", "upper")))
    emitted = {r["reason"].split(":")[0] for r in [*records, *checks]}
    assert {r.id for r in RULES if r.kind in ("hard", "definition")} <= emitted
    # Every rule must also have a real execution reference outside the registry.
    sources = Path(__file__).resolve().parents[1] / "app"
    referenced = set()
    namespaces = {"CHAN": CHAN, "EW": EW, "GANN": GANN}
    for path in sources.rglob("*.py"):
        if path.name == "theory_rulebook.py":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in namespaces:
                rule = getattr(namespaces[node.value.id], node.attr, None)
                if isinstance(rule, str):
                    referenced.add(rule)
    assert {r.id for r in RULES if r.kind in ("hard", "definition")} | expected <= referenced
