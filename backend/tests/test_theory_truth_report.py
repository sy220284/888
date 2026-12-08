import json
from types import SimpleNamespace

from app.services import theory_truth_report as svc


def report():
    return {"schema":3,"profile":svc.PROFILE,"stride":"day","algorithm_sha256":"current",
            "archive_sha256":"a"*64,"symbols":["SH600000"],"cutoffs":["2026-01-01","2026-01-02"],
            "coverage":{"symbols_attempted":1,"symbols_loaded":1,"load_error":0,"analysis_error":0,
                        "observations_evaluated":2,"ineligible_cutoffs":0,"stale_daily":0},
            "evaluated_by_segment":{"tuning":1,"holdout":1},
            "truth_fdr":{"threshold":0.05,"cells":[{"segment":"holdout","n":2,"q_value":0.5,"passes":False}]},
            "segments":{"tuning":{"rates":{}},"holdout":{"rates":{"elliott_rank_primary":{"eligible":2,"target_first_rate":0.5}}}}}


def test_only_current_complete_daily_report(tmp_path,monkeypatch):
    repo=SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(svc,"code_version",lambda:"current")
    path=tmp_path/"theory-truth-report.json"
    assert svc.current_report(repo)=={"status":"unavailable"}
    row=report()
    path.write_text(json.dumps(row))
    assert svc.current_report(repo)["segments"]["holdout"]["elliott_rank_primary"]=={"n":2,"rate":0.5}
    for key,value in (("algorithm_sha256","old"),("stride","month"),("archive_sha256","invalid"),
                      ("profile",{**svc.PROFILE,"price_basis":"raw"})):
        path.write_text(json.dumps({**row,key:value}))
        assert svc.current_report(repo)=={"status":"unavailable"}
    row["coverage"]["analysis_error"]=1
    path.write_text(json.dumps(row))
    assert svc.current_report(repo)=={"status":"unavailable"}
    path.write_text("{")
    assert svc.current_report(repo)=={"status":"unavailable"}


def test_publication_is_atomic_and_rejected_report_never_replaces_good(tmp_path, monkeypatch):
    from scripts.publish_truth_report import publish
    import pytest

    monkeypatch.setattr(svc, "code_version", lambda: "current")
    source = tmp_path / "source.json"
    dest = tmp_path / "data"
    source.write_text(json.dumps(report()))
    assert publish(source, dest)["status"] == "verified"
    original = (dest / "theory-truth-report.json").read_bytes()
    source.write_text(json.dumps({**report(), "algorithm_sha256": "old"}))
    with pytest.raises(ValueError, match="仅可发布"):
        publish(source, dest)
    assert (dest / "theory-truth-report.json").read_bytes() == original


def test_current_report_exposes_early_observations_and_matched_denominator(tmp_path, monkeypatch):
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(svc, "code_version", lambda: "current")
    row = report()
    path = tmp_path / "theory-truth-report.json"
    row["segments"]["holdout"]["rates"]["early_chan_watch"] = {
        "h5_n": 10, "h5_hit": 6, "h5_paired_n": 8,
        "h5_paired_signal_hit": 5, "h5_paired_momentum_hit": 3,
    }
    path.write_text(json.dumps(row))
    assert svc.current_report(repo)["segments"]["holdout"]["early_chan_watch_h5"] == {
        "n": 10, "rate": .6, "paired_n": 8, "paired_rate": .625, "baseline": .375,
    }
    row["segments"]["holdout"]["rates"]["early_chan_watch"]["h5_paired_n"] = 11
    path.write_text(json.dumps(row))
    assert svc.current_report(repo) == {"status": "unavailable"}
