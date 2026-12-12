"""5a lazy-compute probe: a single-theory detail request must not invoke
the other theories' engines."""
import app.services.three_theories as svc
from tests.test_three_theories import NOW, Repo


def _counting(monkeypatch, name):
    calls = []
    original = getattr(svc, name)

    def wrapper(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(svc, name, wrapper)
    return calls


def test_chan_only_request_skips_elliott_and_gann_engines(monkeypatch):
    chan = _counting(monkeypatch, "_calculate_chan")
    waves = _counting(monkeypatch, "wave_scenarios")
    grammar = _counting(monkeypatch, "parse_wave_grammar")
    gann = _counting(monkeypatch, "_calculate_gann")
    result = svc.analyze_three_theories(Repo(), "600000.SH", "day", NOW, theory="chan")
    assert result["chan"]
    assert chan and not waves and not grammar and not gann


def test_gann_only_request_skips_chan_and_elliott_engines(monkeypatch):
    chan = _counting(monkeypatch, "_calculate_chan")
    waves = _counting(monkeypatch, "wave_scenarios")
    gann = _counting(monkeypatch, "_calculate_gann")
    result = svc.analyze_three_theories(Repo(), "600000.SH", "day", NOW, theory="gann")
    assert result["gann"]
    assert gann and not chan and not waves
