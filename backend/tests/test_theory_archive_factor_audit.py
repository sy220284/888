from datetime import date

from scripts.audit_theory_factor_evidence import audit_factor_steps, plateau_evidence


def test_source_audit_separates_baseline_small_steps_and_reference_days():
    dates = [date(2024, 1, d) for d in (2, 3, 4, 5, 6)]
    rows = [{"date": d, "close": 20.0} for d in dates]
    events = [{"trade_date": d, "ex_factor": f}
              for d, f in zip(dates, [1.0, 1.000004, 1.15, .999995, 1.1], strict=True)]
    audited = audit_factor_steps(rows, events, dates[-2], reference={dates[2]}, tick="0.01")
    assert audited["non_identity_steps"] == 3
    assert audited["under_10ppm"] == 2
    assert audited["under_10ppm_and_half_tick"] == 2
    assert audited["reference_dates_with_steps"] == [dates[2].isoformat()]
    assert audited["reference_dates_overlapping_small_steps"] == []
    assert audit_factor_steps(rows, events, dates[-2], reference=None, tick=None)[
        "reference_dates_with_steps"] is None
    assert audit_factor_steps(rows, events, dates[-2], tick=None)["under_10ppm_and_half_tick"] is None


def test_raw_tick_plateau_can_disagree_with_full_precision_qfq_without_changing_pivot():
    dates = [date(2024, 1, d) for d in (2, 3, 4, 5, 6)]
    raw = [{"date": d, "high": v} for d, v in zip(dates, [16, 17.4499993, 17.45000001, 17, 19], strict=True)]
    adjusted = [{"date": d, "high": v} for d, v in zip(dates, [16, 17.449943, 17.449922, 17, 19], strict=True)]
    ready = plateau_evidence(raw, adjusted, dates[2], "high", dates[3], tick="0.01")
    assert ready["status"] == "ambiguous_tick_plateau"
    assert ready["candidate_dates"] == [dates[1].isoformat(), dates[2].isoformat()]
    assert ready["confirmation_date"] == dates[3].isoformat()
    assert ready["adjusted_extreme_dates_within_run"] == [dates[1].isoformat()]
    assert plateau_evidence(raw, adjusted, dates[2], "high", dates[2], tick="0.01")["status"] == "waiting_for_right_flank"
    assert plateau_evidence(raw, adjusted, dates[2], "high", dates[3], tick=None)["status"] == "tick_unknown"
    non_extreme = [{**r, "high": 18} if r["date"] == dates[3] else r for r in raw]
    assert plateau_evidence(non_extreme, adjusted, dates[2], "high", dates[3], tick="0.01")["status"] == "no_tick_plateau"


def test_observed_equal_ticks_across_source_gap_are_not_confirmed_as_a_plateau():
    dates = [date(2024, 1, d) for d in (2, 3, 4, 5, 8)]
    raw = [
        {"date": dates[0], "low": 11.5},
        {"date": dates[1], "low": 10.5},
        {"date": dates[3], "low": 10.5},
        {"date": dates[4], "low": 11.5},
    ]
    assert plateau_evidence(raw, raw, dates[1], "low", dates[-1], tick=".01", sessions=dates)[
        "status"] == "nonconsecutive_source_sessions"
    continuous = plateau_evidence(raw, raw, dates[1], "low", dates[-1], tick=".01",
                                  sessions=[r["date"] for r in raw])
    assert continuous["candidate_dates"] == continuous["adjusted_extreme_dates_within_run"]
