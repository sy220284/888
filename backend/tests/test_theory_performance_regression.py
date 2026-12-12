from scripts.compare_theory_performance import BEHAVIOR, IDENTITY, METRICS, compare
import pytest


def report(ms):
    return {**{k: "fixed" for k in (*IDENTITY,*BEHAVIOR)},
            **{k: ms if k.endswith("_ms") else {"elapsed_ms":ms} for k in METRICS},
            "next_bar_full_mismatches":[]}


def test_same_runner_repeated_regression_and_noise():
    assert compare([report(100),report(100)],[report(110),report(111)])["regressions"] == list(METRICS)
    assert not compare([report(100),report(100)],[report(104),report(112)])["regressions"]
    assert not compare([report(100),report(100)],[report(95),report(93)])["regressions"]


def test_same_runner_rejects_different_behavior_and_append():
    old=[report(100),report(100)]
    changed=report(10)
    changed[BEHAVIOR[0]]="different"
    with pytest.raises(ValueError,match="筛选行为"):
        compare(old,[changed,report(10)])
    changed=report(10)
    changed["next_bar_full_mismatches"]=[{"symbol":"x"}]
    with pytest.raises(ValueError,match="独立重算"):
        compare(old,[changed,report(10)])


def test_profile_stage_aggregation_distinguishes_inclusive_and_self_time():
    from scripts.benchmark_theory_batch import profile_stages
    stats = {("/x/repository.py",10,"_read_raw_daily_window"):(1,3,.003,.080,{}),
             ("/x/repository.py",20,"_scan_raw_daily_files"):(1,1,.002,.050,{}),
             ("/x/other.py",30,"_read_raw_daily_window"):(1,1,.1,.1,{})}
    stages = profile_stages(stats)
    assert stages["raw_window"] == {"calls":3,"self_ms":3.0,"inclusive_ms":80.0}
    assert stages["raw_parquet_scan"]["inclusive_ms"] == 50.0
    assert stages["wave_grammar"]["calls"] == 0


def test_behavior_diff_names_the_changed_security():
    rows = [{"symbol": "A", "signal": "buy", "chart_proof": {"algorithm_sha256": "old"}},
            {"symbol": "B", "signal": "sell", "chart_proof": {"algorithm_sha256": "old"}}]
    baseline = {**report(100), "first_screen_rows": rows}
    current = {**report(100), BEHAVIOR[0]: "changed", "first_screen_rows": [
        {**rows[0], "chart_proof": {"algorithm_sha256": "new"}},
        {**rows[1], "signal": "buy"}]}
    with pytest.raises(ValueError, match="差异证券 1: B"):
        compare([baseline, baseline], [current, current])


def test_audit_keeps_both_dates_per_field_and_speed_even_on_failure(tmp_path):
    import json
    from scripts.compare_theory_performance import audit, main
    old = report(100)
    old.update(first_screen_rows=[{"symbol": "A", "wave": {"direction": -1}}],
               next_screen_rows=[{"symbol": "B", "f1": 1}])
    new = report(120)
    new.update(first_screen_rows=[{"symbol": "A", "wave": {"direction": 1}}],
               next_screen_rows=[{"symbol": "B", "f1": 0}])
    for key in BEHAVIOR:
        new[key] = "new"
    result = audit([old, old], [new, new])
    assert result["regressions"] == list(METRICS)
    assert len(result["errors"]) == 2
    assert result["behavior"][BEHAVIOR[0]]["baseline-1:current-1"]["differences"] == [
        {"symbol": "A", "fields": [{"path": "wave.direction", "before": -1, "after": 1}]}]
    assert result["behavior"][BEHAVIOR[1]]["baseline-2:current-2"]["differences"][0]["symbol"] == "B"
    for name, value in (("baseline", old), ("current", new)):
        for i in (1, 2):
            (tmp_path / f"{name}-{i}.json").write_text(json.dumps(value))
    with pytest.raises(SystemExit):
        main(tmp_path)
    assert json.loads((tmp_path / "comparison.json").read_text()) == result


def test_audit_detects_rows_despite_equal_digest_and_repeatability():
    from scripts.compare_theory_performance import audit
    old = {**report(100), "first_screen_rows": [{"symbol": "A", "value": 1}]}
    new = {**old, "first_screen_rows": [{"symbol": "A", "value": 2}]}
    result = audit([old, old], [old, new])
    assert result["behavior"][BEHAVIOR[0]]["current-1:current-2"]["kind"] == "repeatability"
    assert result["errors"]


def test_regression_review_deduplicates_repeats_but_keeps_dates():
    from scripts.audit_theory_regressions import changed_cases
    fields = [{"path": "elliott", "before": 1, "after": -1}]
    change = {"symbol": "A", "fields": fields}
    pair = {"kind": "cross_version", "differences": [change]}
    comparison = {"behavior": {key: {
        "baseline-1:current-1": pair, "baseline-2:current-2": pair,
        "current-1:current-2": {"kind": "repeatability", "differences": [{"symbol": "B"}]},
    } for key in BEHAVIOR}}
    cases = list(changed_cases(comparison))
    assert [(key, symbol) for key, symbol, _ in cases] == [(key, "A") for key in BEHAVIOR]
    assert all(len(changes) == 2 for _, _, changes in cases)


def test_regression_blind_pack_is_prefix_only_and_can_use_existing_review_gate(monkeypatch):
    from datetime import date
    from hashlib import sha256
    import json
    from types import SimpleNamespace
    from app.services import three_theories
    from app.services.theory_label_review import freeze_labels
    from scripts.audit_theory_regressions import build_regression_blind_pack

    cutoff = date(2026, 12, 1)
    bars = [{"date": cutoff.isoformat(), "open": 10., "close": 11., "high": 11., "low": 10.}]
    def prepare(repo, symbol, start, end, now, basis):
        assert end == repo.cutoff == cutoff
        assert all(row["date"] <= cutoff for row in repo.rows)
        return SimpleNamespace(chart=lambda period: SimpleNamespace(bars=bars))
    monkeypatch.setattr(three_theories, "_prepare_history", prepare)
    archive = SimpleNamespace(load=lambda symbol: ([{"date": cutoff}, {"date": date(2026, 12, 2)}], []))
    review = {"cases": [{"symbol": "600000.SH", "cutoff": cutoff.isoformat(), "actual": "ENGINE_RESULT"}]}
    pack = build_regression_blind_pack(review, archive, "a"*64)
    assert len(pack["cases"]) == 3
    assert "ENGINE_RESULT" not in json.dumps(pack)
    digest = sha256(json.dumps(pack, sort_keys=True).encode()).hexdigest()
    def submission(reviewer):
        return {"reviewer": reviewer, "pack_sha256": digest,
                "reviews": [{"case_id": case["case_id"], "labels": ["test"], "evidence": "synthetic"}
                            for case in pack["cases"]]}
    assert len(freeze_labels(pack, digest, submission("test-1"), submission("test-2"))) == 1


def test_replay_flags_review_only_c_and_future_evidence_independently():
    from datetime import date
    from scripts.audit_theory_regressions import wave_vote_errors

    cutoff = date(2026, 12, 2)
    vote = {"method": "active_C", "scope": "active_conditional", "direction": "down",
            "origin_close": 103, "invalidation": 105, "targets": [91],
            "anchor_date": "2026-11-30", "evidence_known_at": cutoff.isoformat(),
            "points": [{"date": f"2026-11-{i}", "confirmed_at": "2026-12-01", "price": p}
                       for i, p in zip((10, 20, 30), (100, 88, 105), strict=True)]}
    forecast = {"selected": {"elliott": vote}, "agreement": {"directions": {"elliott": "down"}}}
    assert wave_vote_errors(forecast, cutoff) == ["review_only_c"]
    vote["targets"] = [86]
    assert wave_vote_errors(forecast, cutoff) == []
    vote["points"][-1]["confirmed_at"] = "2026-12-03"
    assert wave_vote_errors(forecast, cutoff) == ["confirmation_order"]
