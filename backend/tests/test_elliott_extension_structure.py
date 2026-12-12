from app.indicators.elliott import _extension_evidence


def record(subdivision):
    # Wave 3 log length is > 1.618x waves 1 and 5: an amplitude candidate.
    prices = [100.0, 110.0, 105.0, 140.0, 135.0, 142.0]
    return {"extension_leg": 3, "subdivision": subdivision,
            "points": [{"price": price} for price in prices]}


def leg(label, pattern, status="细分符合"):
    return {"leg": label, "status": status, "pattern": pattern, "children": []}


def test_extension_confirmed_only_with_motive_subdivision():
    out = _extension_evidence(record([leg("3", "五浪推动")]))
    assert out["leg"] == 3
    assert out["basis"] == "subdivision_confirmed"
    assert out["status"] == "confirmed"
    assert out["amplitude_ratio"] > 1.618


def test_amplitude_alone_stays_unverified():
    out = _extension_evidence(record([leg("3", "锯齿调整")]))
    assert out["basis"] == "amplitude_only"
    assert out["status"] == "unverified_no_subdivision_evidence"
    out = _extension_evidence(record([leg("3", "五浪推动", status="细分待确认")]))
    assert out["basis"] == "amplitude_only"


def test_no_amplitude_candidate_no_extension():
    rec = record([])
    rec["extension_leg"] = None
    assert _extension_evidence(rec) is None
