from app.indicators.elliott_degree import (
    DEGREES,
    degree_index_for,
    degree_name,
    describe_degree,
    wave_label,
)
from app.indicators.elliott_top_down import top_down_analysis


def test_ladder_is_the_nine_canonical_degrees():
    assert [row[0] for row in DEGREES] == [
        "Grand Supercycle", "Supercycle", "Cycle", "Primary", "Intermediate",
        "Minor", "Minute", "Minuette", "Subminuette",
    ]


def test_relative_anchor_steps_one_degree_per_period_and_nesting():
    assert degree_index_for("month") == 2
    assert degree_index_for("week") == 3
    assert degree_index_for("day") == 4
    assert degree_index_for("day", 1) == 5  # one subdivision level finer
    assert degree_index_for("month", 2) == degree_index_for("day")
    assert degree_index_for("unknown") is None
    assert degree_index_for(None) is None
    assert degree_index_for("day", 99) == 8  # clamped at Subminuette


def test_notation_follows_frost_prechter_styles():
    assert wave_label(3, 1) == "[1]" and wave_label(3, 5) == "[5]"      # Primary
    assert wave_label(3, 2, corrective=True) == "[B]"
    assert wave_label(2, 3) == "III" and wave_label(2, 1, corrective=True) == "A"  # Cycle
    assert wave_label(1, 2) == "(II)"                                    # Supercycle
    assert wave_label(4, 4) == "(4)"                                     # Intermediate
    assert wave_label(5, 3) == "3" and wave_label(5, 3, corrective=True) == "C"  # Minor
    assert wave_label(6, 5) == "v" and wave_label(6, 1, corrective=True) == "a"  # Minute
    assert wave_label(7, 2) == "(ii)"                                    # Minuette
    assert wave_label(8, 1) == "[i]"                                     # Subminuette
    assert wave_label(None, 1) is None and wave_label(3, 6) is None


def test_descriptor_declares_relative_basis():
    row = describe_degree("week", 1)
    assert row == {"index": 4, "name": "Intermediate", "name_zh": "中型级",
                   "basis": "period_anchor_plus_nesting", "anchor_period": "week",
                   "nesting": 1}
    assert degree_name(row["index"]) == "Intermediate"
    assert describe_degree("unknown") is None


def test_top_down_counts_carry_degree_chain():
    empty = {"month": [], "week": [], "day": []}
    result = top_down_analysis(empty)
    degrees = {row["period"]: row["wave_degree"]["name"] for row in result["counts"]}
    assert degrees == {"month": "Cycle", "week": "Primary", "day": "Intermediate"}
