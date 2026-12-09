from datetime import date
from fractions import Fraction
from hashlib import sha256
import json

import pytest

from app.indicators.elliott_grammar import allowed_parent, compound_identity, valid_children
from app.indicators.gann_original import calibrated_chart_cell, calibrated_chart_price, chart_cell, chart_value
from app.indicators.theory_search_budget import SearchBudget, SearchLedger
from app.services.theory_label_review import check_receipt, freeze_labels, main as freeze_main
from app.services.theory_market_benchmark import load_labels


def test_search_ledger_counts_cost_under_each_reserved_lane():
    ledger = SearchLedger(600)
    grammar, subdivisions = ledger.reserve("grammar", 200), ledger.reserve("subdivision:week", 400)
    grammar.record(192)
    grammar.stop("limit")
    subdivisions.record(380)
    assert ledger.snapshot() == {
        "budget": 600, "spent": 572, "exhausted": True, "stopped_by": ["limit"], "sub_limited": 0, "child_limits": {},
        "stages": {"grammar": {"budget": 200, "spent": 192, "exhausted": True, "stopped_by": ["limit"], "sub_limited": 0, "child_limits": {}},
                   "subdivision:week": {"budget": 400, "spent": 380, "exhausted": False, "stopped_by": [], "sub_limited": 0, "child_limits": {}}},
    }
    with pytest.raises(ValueError, match="总预算"):
        ledger.reserve("cross", 1)
    with pytest.raises(ValueError, match="超出"):
        grammar.record(9)
    budget = SearchBudget(1)
    assert budget.charge() and not budget.charge()
    assert budget.snapshot() == {"budget": 1, "spent": 1, "exhausted": True, "stopped_by": ["limit"], "sub_limited": 0, "child_limits": {}}


@pytest.mark.parametrize(("size", "profile"), [
    (19, "m402-spiral-v1"), (9, "m403-column9-v1"), (19, "m405-column19-v1"), (12, "m400-master12-v1"),
])
def test_original_charts_invert_all_cells_without_extrapolation(size, profile):
    for number in range(1, size * size + 1):
        point = chart_cell(profile, number)
        assert chart_value(profile, point["x"], point["y"]) == number
    assert chart_value(profile, size, 0) is None
    assert chart_cell(profile, size * size + 1)["status"] == "out_of_domain"


def test_explicit_gann_calibration_does_not_round():
    options = {"origin_price": "5.00", "price_per_cell": "0.25"}
    cell = calibrated_chart_cell("m402-spiral-v1", "7.00", **options)
    # Manual oracle: second full odd square is 9; at x=-1, y=-1.
    assert (cell["value"], cell["x"], cell["y"]) == (9, -1, -1)
    assert calibrated_chart_price("m402-spiral-v1", -1, -1, **options) == Fraction(7)
    assert calibrated_chart_cell("m402-spiral-v1", "7.01", **options)["status"] == "between_cells"
    assert calibrated_chart_cell("m402-spiral-v1", "4.75", **options)["status"] == "out_of_domain"


def test_distinct_compound_structure_validates_x_roles():
    assert compound_identity("MZ", 3) == {"structure_id": "zigzag_double", "child_roles": ["W", "X", "Y"]}
    assert compound_identity("MZ", 5)["structure_id"] == "zigzag_triple"
    assert compound_identity("CMB", 5)["child_roles"] == ["W", "X1", "Y", "X2", "Z"]
    assert valid_children("MZ", ["Z", "F", "Z", "T", "Z"])
    assert not valid_children("MZ", ["Z", "T", "Z", "F", "Z"])
    assert not valid_children("MZ", ["F", "Z", "Z"])
    assert allowed_parent("T", "MZ.X2") and not allowed_parent("T", "MZ.X1")


def test_blind_label_freeze_checks_disputes_and_pins_archive(tmp_path, monkeypatch):
    pack = {"archive_sha256": "a"*64, "price_basis": "qfq", "cases": [
        {"case_id": "A", "symbol": "518880.SH", "period": "day", "cutoff": "2024-06-28", "theory": "elliott"},
    ]}
    path = tmp_path/"pack"
    path.write_text(json.dumps(pack))
    pack_sha = sha256(path.read_bytes()).hexdigest()
    def submission(who, label):
        return {"reviewer": who, "pack_sha256": pack_sha, "reviews": [
            {"case_id": "A", "labels": [label], "evidence": "有来源的边界说明"}]}
    first, second = submission("Reviewer1", "五浪推动"), submission("Reviewer2", "平台")
    with pytest.raises(ValueError, match="仲裁"):
        freeze_labels(pack, pack_sha, first, second)
    with pytest.raises(ValueError, match="不同"):
        freeze_labels(pack, pack_sha, first, submission("reviewer1", "平台"))
    for name, doc in (("one", first), ("two", second), ("three", submission("Reviewer3", "五浪推动"))):
        (tmp_path/name).write_text(json.dumps(doc))
    labels, receipt = tmp_path/"labels", tmp_path/"receipt"
    monkeypatch.setattr("sys.argv", ["freeze", "--pack", str(path), "--review-1", str(tmp_path/"one"),
                                    "--review-2", str(tmp_path/"two"), "--adjudication", str(tmp_path/"three"),
                                    "--labels", str(labels), "--receipt", str(receipt)])
    freeze_main()
    assert load_labels(labels)[("518880.SH", "day", date(2024, 6, 28))] == {"elliott": {"五浪推动"}}
    assert json.loads(labels.read_text())["reviewed_cases"]["elliott"]["review_2"]["labels"] == ["平台"]
    assert check_receipt(labels, receipt, "a"*64) == sha256(receipt.read_bytes()).hexdigest()
    pack["schema"] = "three-theory-regression-blind-pack-v1"
    path.write_text(json.dumps(pack))
    pack_sha = sha256(path.read_bytes()).hexdigest()
    for name, doc in (("one", submission("Reviewer1", "五浪推动")),
                      ("two", submission("Reviewer2", "平台")),
                      ("three", submission("Reviewer3", "五浪推动"))):
        (tmp_path/name).write_text(json.dumps(doc))
    freeze_main()
    assert json.loads(receipt.read_text())["schema"] == "three-theory-regression-label-freeze-v1"
    with pytest.raises(ValueError, match="不一致"):
        check_receipt(labels, receipt, "a"*64)
    with pytest.raises(ValueError, match="不一致"):
        check_receipt(labels, receipt, "b"*64)
    labels.write_text("{}")
    with pytest.raises(ValueError, match="不一致"):
        check_receipt(labels, receipt, "a"*64)


def test_gann_grid_http_roundtrip_and_rejected_ambiguous_request():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api.stock_analysis import router

    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    url = "/api/stock-analysis/theories/gann-grid"
    payload = {"profile": "m402-spiral-v1", "origin_price": "5", "price_per_cell": "0.25"}
    point = client.post(url, json={**payload, "price": "6.50"}).json()
    assert (point["x"], point["y"], point["value"]) == (1, -1, 7)
    value = client.post(url, json={**payload, "x": 1, "y": -1}).json()
    assert value["price"] == "6.5"
    band = client.post(url, json={**payload, "price": "6.51"}).json()
    assert band["status"] == "between_cells"
    assert band["adjacent_cells"] == [{"value": 7, "x": 1, "y": -1, "price": "6.5"},
                                      {"value": 8, "x": 0, "y": -1, "price": "6.75"}]
    for price in ("4.99", "95.01"):
        assert client.post(url, json={**payload, "price": price}).json()["status"] == "out_of_domain"
    assert client.post(url, json={**payload, "price": "6.5", "x": 1, "y": -1}).status_code == 422
    assert client.post(url, json={**payload, "price_per_cell": "0", "price": "6.5"}).status_code == 422
    assert client.post(url, json={**payload, "price": "1e-1000000"}).status_code == 422


def test_research_atr_freezes_at_actual_confirmation_after_anchor():
    from app.indicators.gann import frozen_atr_fan

    bars = [{"date": str(i), "high": 12, "low": 10, "close": 11} for i in range(16)]
    bars[15] = {"date": "15", "high": 15, "low": 10, "close": 11}
    before = frozen_atr_fan(bars, 12, 15, 10, 1)
    assert before["known_at"] == "15" and before["unit"] == (13*2+5)/14
    later = frozen_atr_fan([*bars, {"date": "16", "high": 99, "low": 7, "close": 30}], 12, 15, 10, 1)
    assert later["unit"] == before["unit"]
    assert [(r["ratio"], r["slope"]) for r in later["fan"]] == [(r["ratio"], r["slope"]) for r in before["fan"]]
    assert frozen_atr_fan(bars, 12, 13, 10, 1)["status"] == "warmup"


def test_performance_gate_covers_all_periods_and_batch_even_if_daily_is_fast():
    from scripts.benchmark_theory_batch import production_performance_failures
    report = {
        "cold_day_query_median": {"met": True},
        "next_bar_day_query_median": {"met": True},
        "cold_all_periods_median": {"met": False},
        "next_bar_all_periods_median": {"met": True},
        "cold_market_screen": {"met": False},
    }
    assert production_performance_failures(report) == ["cold_all_periods_median", "cold_market_screen"]
    report["cold_day_query_median"]["met"] = False
    report["next_bar_day_query_median"]["met"] = False
    assert production_performance_failures(report) == [
        "cold_day_query_median", "next_bar_day_query_median",
        "cold_all_periods_median", "cold_market_screen"]
