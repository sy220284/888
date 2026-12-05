from hashlib import sha256
import json
import pytest
from app.services.theory_label_review import freeze_labels


def test_frozen_case_rejects_changed_chart():
    bars = [{"date":"2024-06-28","close":10}]
    digest = sha256(json.dumps(bars, sort_keys=True, allow_nan=False).encode()).hexdigest()
    pack = {"archive_sha256":"a"*64,"price_basis":"qfq",
            "charts":{"c":{"bars":bars}},
            "cases":[{"case_id":"e","chart_id":"c","input_bars_sha256":digest,
                      "symbol":"600000.SH","period":"day","cutoff":"2024-06-28","theory":"chan"}]}
    submission = {"pack_sha256":"b"*64,"reviews":[{"case_id":"e","labels":["up"],"evidence":"manual"}]}
    a, b = ({**submission,"reviewer":name} for name in ("one","two"))
    assert freeze_labels(pack,"b"*64,a,b)[0]["input_bars_sha256"] == digest
    bars[0]["close"] = 11
    with pytest.raises(ValueError, match="摘要"):
        freeze_labels(pack,"b"*64,a,b)


def test_blind_pack_reserve_keeps_panel_priority_and_uses_lifecycle_not_prices():
    from datetime import date
    from app.services.theory_label_review import pack_sources

    first, last = date(2024, 6, 28), date(2026, 9, 30)
    instruments = {"BJ430017": [(first, last)], "BJ430047": [(first, last)],
                   "BJ920001": [(date(2025, 1, 1), last)],
                   "BJ920002": [(first, last)], "BJ430099": [(date(2010, 1, 1), date(2011, 1, 1))],
                   "SH600001": [(first, last)]}
    initial = ["BJ430047", "BJ430017", "SH600001"]
    result = pack_sources(instruments, initial, "BJ", [first, last])
    assert result[:2] == initial[:2]
    assert set(result[2:]) == {"BJ920001", "BJ920002"}
    assert pack_sources(dict(reversed(list(instruments.items()))), initial, "BJ", [first, last]) == result


def test_incomplete_real_pack_cannot_mint_formal_dual_review_receipt():
    pack = {"schema":"three-theory-blind-pack-v1", "archive_sha256":"a"*64,
            "price_basis":"qfq", "coverage_complete":False, "cases":[]}
    with pytest.raises(ValueError, match="覆盖"):
        freeze_labels(pack, "b"*64, {}, {})
