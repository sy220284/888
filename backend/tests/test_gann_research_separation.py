"""Holdout studies live under the separated `research` payload key, and the
section projector only exposes them in the Gann section."""
from tests.test_three_theories import NOW, Repo
from app.services.three_theories import analyze_three_theories, theory_response_section


def test_holdouts_live_under_research_key():
    result = analyze_three_theories(Repo(), "600000.SH", "day", NOW)
    assert "gann_angle_holdout" not in result and "gann_hilo_holdout" not in result
    assert result["research"]["gann_angle_holdout"] is not None
    assert result["research"]["gann_hilo_holdout"] is not None


def test_research_key_only_exposed_in_gann_section():
    result = analyze_three_theories(Repo(), "600000.SH", "day", NOW)
    gann_section = theory_response_section(result, "gann")
    assert gann_section["research"]["gann_angle_holdout"] is not None
    for section in ("chan", "elliott", "summary"):
        assert theory_response_section(result, section)["research"] is None
