"""Divergence calibre unification: one F1-partition primary verdict, three corroborators."""
from app.indicators.chan_divergence import divergence_summary


def _movement(move_id, low, high):
    return {"move_id": move_id, "low": low, "high": high}


def _scan_result(kind, status, reference_ids, leave_ids):
    return {"kind": kind, "status": status,
            "reference_ids": reference_ids, "leave_ids": leave_ids}


def _chan(*, scan_results=(), movements=(), trend_bc=(), pan_bc=(),
          ma_divergence=(), ma_average_divergence=()):
    levels = ([{"level": "L1", "movements": list(movements),
                "next_level_scan": {"results": list(scan_results)}}]
              if scan_results or movements else [])
    return {"trend_bc": list(trend_bc), "pan_bc": list(pan_bc),
            "auxiliary": {"ma_divergence_candidates": list(ma_divergence),
                          "ma_average_divergence_candidates": list(ma_average_divergence)},
            "f1": {"levels": levels}}


def test_primary_bc_with_all_three_corroborators_agreeing():
    chan = _chan(
        scan_results=[_scan_result("sell1", "bc", ("a", "b"), ("c",))],
        movements=[_movement("a", 0, 10), _movement("b", 0, 10), _movement("c", 0, 5)],
        trend_bc=[{"direction": "up"}],
        ma_divergence=[{"direction": "up"}])
    out = divergence_summary(chan)
    assert out["verdict"] == "divergence"
    assert out["primary"] == {"rule_id": "CHAN-DIVERGENCE", "reason": "CHAN-DIVERGENCE:divergence", "calibre": "f1_partition_macd_area", "verdict": "divergence",
                              "level": "L1", "evaluated": 1, "divergent": 1,
                              "directions": ["up"]}
    assert out["corroboration_count"] == 3
    assert out["corroboration_total"] == 3
    assert [row["agrees"] for row in out["corroboration"]] == [True, True, True]


def test_disagreeing_ma_area_does_not_override_primary():
    chan = _chan(
        scan_results=[_scan_result("sell1", "bc", ("a",), ("c",))],
        movements=[_movement("a", 0, 10), _movement("c", 0, 5)],
        trend_bc=[{"direction": "up"}])
    out = divergence_summary(chan)
    assert out["verdict"] == "divergence"
    assert out["corroboration_count"] == 2
    by_calibre = {row["calibre"]: row for row in out["corroboration"]}
    assert by_calibre["ma_area"]["verdict"] == "no_divergence"
    assert by_calibre["ma_area"]["agrees"] is False


def test_direction_mismatch_is_not_agreement():
    chan = _chan(
        scan_results=[_scan_result("sell1", "bc", ("a",), ("c",))],
        movements=[_movement("a", 0, 10), _movement("c", 0, 5)],
        trend_bc=[{"direction": "down"}],
        ma_divergence=[{"direction": "down"}])
    out = divergence_summary(chan)
    assert out["verdict"] == "divergence"
    assert out["corroboration_count"] == 1  # only travel agrees
    by_calibre = {row["calibre"]: row for row in out["corroboration"]}
    assert by_calibre["macd_area"]["agrees"] is False
    assert by_calibre["ma_area"]["agrees"] is False


def test_primary_no_divergence_when_scan_rejects_and_all_empty():
    chan = _chan(
        scan_results=[_scan_result("sell1", "rejected", ("a",), ("c",))],
        movements=[_movement("a", 0, 10), _movement("c", 0, 12)])
    out = divergence_summary(chan)
    assert out["verdict"] == "no_divergence"
    assert out["corroboration_count"] == 3
    assert [row["agrees"] for row in out["corroboration"]] == [True, True, True]


def test_primary_insufficient_without_scan_results():
    out = divergence_summary(_chan())
    assert out["verdict"] == "insufficient_evidence"
    assert out["primary"]["level"] is None
    assert out["corroboration_count"] == 0
    assert [row["agrees"] for row in out["corroboration"]] == [None, None, None]


def test_candidate_only_scan_is_insufficient():
    chan = _chan(
        scan_results=[_scan_result("sell1", "candidate", ("a",), ("c",))],
        movements=[_movement("a", 0, 10), _movement("c", 0, 5)])
    out = divergence_summary(chan)
    assert out["verdict"] == "insufficient_evidence"
    assert out["corroboration_count"] == 0


def test_travel_unresolvable_ids_are_unavailable_not_disagreeing():
    chan = _chan(
        scan_results=[_scan_result("sell1", "bc", ("missing",), ("c",))],
        movements=[_movement("c", 0, 5)],
        trend_bc=[{"direction": "up"}])
    out = divergence_summary(chan)
    by_calibre = {row["calibre"]: row for row in out["corroboration"]}
    assert by_calibre["unit_travel_proxy"]["verdict"] == "insufficient_evidence"
    assert by_calibre["unit_travel_proxy"]["agrees"] is None
    assert out["corroboration_count"] == 1


def test_empty_chan_is_insufficient():
    out = divergence_summary({})
    assert out["verdict"] == "insufficient_evidence"
    assert out["corroboration_total"] == 3
