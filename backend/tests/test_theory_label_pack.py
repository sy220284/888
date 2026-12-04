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
