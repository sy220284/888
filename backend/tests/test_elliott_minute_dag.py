import pytest

from app.indicators.elliott import Pivot, pivot_events
from app.indicators.elliott_minute_dag import audit_simple_children
from app.indicators.elliott_minute_ties import scan_simple_geometry


@pytest.mark.parametrize("mirror", [False, True])
def test_geometry_exports_all_witnesses_without_changing_receipt(mirror):
    values = [99, 100, 94, 90, 93, 95, 85, 88]
    if mirror:
        values = [200 - p for p in values]
    chart = [{"date": str(i), "open": p, "low": p, "high": p, "close": p} for i, p in enumerate(values)]
    start, end = Pivot(1, values[1], not mirror, 2), Pivot(6, values[6], mirror, 7)
    events = tuple(pivot_events(chart, 1))
    witnesses = []
    report = scan_simple_geometry(chart, events, start, end, ("Z", "F"), 50,
                                  on_witness=lambda kind, path: witnesses.append((kind, path)))
    assert report == scan_simple_geometry(chart, events, start, end, ("Z", "F"), 50)
    assert [(kind, [p.index for p in path]) for kind, path in witnesses] == [("Z", [1, 3, 5, 6])]
    assert scan_simple_geometry(chart, events, start, end, ("F",), 50)["families"] == {}


def paths():
    # Same high and confirmation after the plateau, different actual starts.
    x, y = Pivot(1, 100, True, 3), Pivot(2, 100, True, 3)
    a, b, c = Pivot(4, 90, False, 5), Pivot(8, 95, True, 9), Pivot(15, 85, False, 16)
    return [("Z", (start, a, b, c)) for start in (x, y)]


@pytest.mark.parametrize(("middle", "expected"), [
    ("supported", "verified_at_declared_pivot_grain"),
    ("absent", "no_child_on_tested_axis"),
    ("bounded", "unresolved"),
])
def test_shared_work_is_run_once_when_complete_and_unknown_is_never_rejected(middle, expected):
    calls = []
    def resolve(families, start, end, cap):
        calls.append((start.index, end.index, cap))
        status = middle if start.index == 4 else "supported"
        return dict(status=status, spent=1)
    receipt = audit_simple_children(paths(), resolve, budget=32)
    assert receipt["references"] == 6 and receipt["unique_jobs"] == 4
    assert receipt["spent"] == len(calls) <= 32
    assert all(row["status"] == expected for row in receipt["witnesses"])
    assert sum((a, b) == (4, 8) for a, b, _ in calls) == (2 if middle == "bounded" else 1)
    if middle == "absent":
        assert len(calls) == 1  # shared disproof kills both before private legs


def test_unrun_jobs_and_changed_confirmation_are_explicit():
    before, after = paths()
    kind, (x, a, b, c) = after
    after = (kind, (x, Pivot(a.index, a.price, a.high, a.confirmed_at + 1), b, c))
    audit = audit_simple_children([before, after], lambda *args: pytest.fail("called with no budget"), budget=0)
    assert audit["unique_jobs"] == 5
    assert audit["spent"] == 0
    assert all(row["status"] == "unresolved" for row in audit["witnesses"])
    assert all(job["status"] == "not_searched" for job in audit["jobs"])


@pytest.mark.parametrize("mirror", [False, True])
def test_real_parser_audits_ties_without_electing_a_timestamp(mirror):
    from datetime import date, datetime, timedelta

    from app.indicators.elliott_minute_ties import compare_tied_child

    values = [119, 120, 120, 114, 117, 100, 107, 90, 100, 95, 106, 97, 102, 82, 91, 70, 75]
    if mirror:
        values = [200 - p for p in values]
    times = [datetime(2021, 4, 30, 10) + timedelta(minutes=i)
             if i <= 7 else datetime(2021, 5, 6, 10) + timedelta(minutes=i)
             for i in range(len(values))]
    chart = [{"date": t.isoformat(), "open": p, "low": p, "high": p, "close": p}
             for t, p in zip(times, values, strict=True)]
    result = compare_tied_child(chart, date(2021, 4, 30), "low" if mirror else "high", date(2021, 5, 6),
                                ("Z",), minutes=1, budget=1000, audit_child_legs=True, sparse_partitions=True)
    assert result["status"] == "conditional_child_leg_audit"
    assert result["pairs_total"] == 2
    assert not result["unique_time"] and "invariant_family" not in result
    assert result["spent"] <= result["limit"]
    proof = result["child_job_audit"]
    assert (proof["references"], proof["unique_jobs"]) == (24, 16)
    assert sum(row["status"] == "verified_at_declared_pivot_grain" for row in proof["witnesses"]) == 2
    starts = [j["start"] for j in proof["jobs"] if j["start"]["index"] < 3]
    assert [p["known_from"] for p in starts] == [times[3].isoformat()] * len(starts)


def test_prioritizing_shared_retry_can_resolve_paths_within_unchanged_limit():
    def resolve(families, start, end, cap):
        if (start.index, end.index) == (4, 8) and cap >= 12:
            return {"status": "absent", "spent": 12}
        return {"status": "bounded", "spent": cap}

    old = audit_simple_children(paths(), resolve, budget=64)
    new = audit_simple_children(paths(), resolve, budget=64, prioritize_shared=True)
    assert all(row["status"] == "unresolved" for row in old["witnesses"])
    assert all(row["status"] == "no_child_on_tested_axis" for row in new["witnesses"])
    assert new["spent"] <= old["spent"] <= 64
