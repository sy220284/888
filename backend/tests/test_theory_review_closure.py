from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.market_time import CN_TZ
from app.services import today_research as research, theory_screener as screen


def test_first_observation_outcome_is_immutable_and_revisions_are_versioned(tmp_path):
    prior = datetime(2025, 1, 3, 16, tzinfo=CN_TZ)
    due = date(2025, 1, 6)
    seed = {"symbol": "600000.SH", "threshold": 10., "direction": "above",
            "due": due.isoformat(), "kind": "theory_close_before_open_v1"}
    new = research.save(tmp_path, {**seed, "verification_policy": "freeze_first_raw_close_v1"}, created_at=prior)
    old = research.save(tmp_path, seed, created_at=prior)
    now = datetime(2025, 1, 6, 16, tzinfo=CN_TZ)
    def display(price, at):
        prices = {} if price is None else {(seed["symbol"], due): price}
        return {r["id"]:r for r in research.evaluate_observations(tmp_path, research.list_items(tmp_path), prices, at)}

    assert display(None, now)[new["id"]]["status"] == "missing"
    first = display(10.01, now)[new["id"]]
    next_view = display(9.99, now + timedelta(minutes=1))
    revised = next_view[new["id"]]
    assert (revised["status"], revised["observed_close"]) == ("hit", 10.01)
    assert revised["verification"] == first["verification"]
    assert revised["latest_revision"]["status"] == "miss"
    assert revised["latest_revision"]["sequence"] == 2
    assert display(9.99, now + timedelta(minutes=2))[new["id"]]["latest_revision"] == revised["latest_revision"]
    assert display(None, now + timedelta(minutes=3))[new["id"]]["status"] == "hit"
    assert next_view[old["id"]]["status"] == "unrecorded"
    assert next_view[old["id"]]["current_recalculation"]["status"] == "miss"


@pytest.mark.parametrize("complete", [True, False])
def test_screen_chart_api_preserves_verified_coordinate_and_refuses_revision(monkeypatch, complete):
    from app.api import stock_analysis as api
    cutoff = "2025-01-06"
    symbol = "600000.SH"
    proof = {key: "f"*64 for key in screen.screen_proof({})}
    snapshot = {"as_of": cutoff, "complete": complete, "done": True, "error": None, "source_version": "original",
                "settings": {"asset_type": "stock", "period": "week", "price_basis": "qfq", "bi_standard": "106"},
                "rows": [{"symbol": symbol, "chart_proof": proof, "evaluable": True}]}
    source = {"version":"original"}
    monkeypatch.setattr(screen, "result", lambda repo,task: snapshot if task == "example" else None)
    monkeypatch.setattr(screen, "source_identity", lambda *args: source["version"])
    requests = []
    def analyze(repo, s, period, now, **kw):
        requests.append((s, period, kw))
        return {"provenance": proof, "analysis_status": "evaluable"}
    monkeypatch.setattr(api, "analyze_three_theories", analyze)
    monkeypatch.setattr(api, "theory_response_section", lambda payload, section: payload)
    app = FastAPI()
    app.state.repo = SimpleNamespace(resolve_asset_type=lambda s:"stock")
    app.include_router(api.router)
    client = TestClient(app)
    params = {"symbol": symbol, "period": "week", "as_of": cutoff,
              "price_basis": "qfq", "bi_standard": "106", "screen_task": "example"}
    response = client.get("/api/stock-analysis/theories", params=params)
    assert response.status_code == 200, response.text
    assert requests[0][:2] == (symbol,"week")
    assert requests[0][2]["as_of"] == date.fromisoformat(cutoff)
    assert client.get("/api/stock-analysis/theories", params={**params,"price_basis":"raw"}).status_code == 409
    assert client.get("/api/stock-analysis/theories", params={**params,"screen_task":"expired"}).status_code == 409
    source["version"] = "revised"
    assert client.get("/api/stock-analysis/theories", params=params).status_code == 409
    assert len(requests) == 1
    source["version"] = "original"
    monkeypatch.setattr(api,"analyze_three_theories",lambda *a,**k: {"provenance":{**proof,"input_bars_sha256":"different"}})
    assert client.get("/api/stock-analysis/theories", params=params).status_code == 409


def test_screen_refuses_different_direction_with_same_input_proof(monkeypatch):
    day = date(2025, 1, 6)
    proof = {key: "f"*64 for key in screen.screen_proof({})}
    stored = {"evaluable": True, "chart_proof": proof, "elliott": 1, "signal_evidence": {}}
    payload = {"analysis_status": "evaluable", "provenance": proof, "forecast": {
        "status": "available", "observed_at": str(day), "origin_date": str(day),
        "selected": {"elliott": {"direction": "down", "evidence_known_at": str(day), "observed_at": str(day)}}}}
    monkeypatch.setattr(screen, "check_screen_source", lambda *args: None)
    with pytest.raises(screen.ScreenSnapshotError, match="方向"):
        screen.check_screen_chart(None, {}, stored, day, payload)
