"""Canonical rule registry (kernel layer).

Engines import rule IDs from here; the services module of the same name is a
re-export shim. Published rule families, including legacy research and engineering profiles.

The original theory versions remain distinct. Profiles describe actual terms
and scopes; callers must not infer a universal formula from a display label.
"""
from dataclasses import asdict, dataclass
from typing import Literal


@dataclass(frozen=True)
class Rule:
    id: str
    theory: str
    version: str
    kind: Literal["hard", "guideline", "definition", "engineering"]
    measure: str
    source: str


RULEBOOK_VERSION = "theory-rulebook-v6"
RULES = (
    Rule("CN-VISIBILITY", "shared", "2", "engineering", "exchange_calendar_and_closed_session",
         "docs/three-theories-acceptance.md"),
    Rule("CHAN-PEN", "chan", "3", "definition", "selected_stroke_profile",
         "docs/research/three-theories/chan/framework.md"),
    Rule("CHAN-EXIT", "chan", "1", "definition", "first_completed_reverse_against_frozen_center",
         "docs/research/three-theories/chan/framework.md"),
    Rule("CL-CENTER-20-EXTENSION", "chan", "1", "definition", "same_level_center_immutable_core",
         "docs/research/three-theories/chan/framework.md"),
    Rule("CL-CENTER-20-EXPANSION", "chan", "1", "definition", "higher_level_peripheral_overlap",
         "docs/research/three-theories/chan/framework.md"),
    Rule("CL-CENTER-69-NINE", "chan", "1", "definition", "nine_unit_three_group_overlap",
         "docs/research/three-theories/chan/framework.md"),
    Rule("EW-COMPOUND", "elliott", "1", "hard", "distinct_two_and_three_action_count_with_role_gates",
         "docs/research/three-theories/elliott/framework.md"),
    Rule("GANN-GRID-ADAPTER", "gann", "1", "engineering", "original_cell_number_round_trip_with_explicit_price_origin_and_step",
         "docs/research/three-theories/gann/framework.md"),
    Rule("CHAN-DIVERGENCE", "chan", "2", "definition", "exact_level_abc_macd_auxiliary_separate_from_proxy",
         "docs/research/three-theories/chan/framework.md"),
    Rule("EW-R01", "elliott", "2", "hard", "exact_log_amplitude_order",
         "docs/research/three-theories/elliott/framework.md"),
    Rule("EW-R05", "elliott", "2", "hard", "profile_default_b_price_distance_retracement",
         "docs/research/three-theories/elliott/framework.md"),
    Rule("EW-R02", "elliott", "2", "hard", "exact_log_amplitude_order",
         "docs/research/three-theories/elliott/framework.md"),
    Rule("EW-R03", "elliott", "2", "hard", "diagonal_overlap_and_wedge_geometry_exact_ratio_order",
         "docs/research/three-theories/elliott/framework.md"),
    Rule("EW-R04", "elliott", "2", "hard", "zigzag_b_origin_and_c_completion",
         "docs/research/three-theories/elliott/framework.md"),
    Rule("EW-R06", "elliott", "2", "hard", "triangle_and_combination_composition",
         "docs/research/three-theories/elliott/framework.md"),
    Rule("EW-R07", "elliott", "2", "hard", "parent_role_and_child_grammar",
         "docs/research/three-theories/elliott/framework.md"),
    Rule("EW-G", "elliott", "2", "hard", "recursive_child_grammar_proof",
         "docs/research/three-theories/elliott/framework.md"),
    Rule("GANN-ANGULATION", "gann", "2", "engineering", "explicit_chart_unit_or_engineering_swing_speed",
         "docs/research/three-theories/gann/framework.md"),
    Rule("GANN-ATR-FAN", "gann", "1", "engineering", "mean_true_range_frozen_at_confirmation_only_for_research",
         "docs/research/three-theories/gann/framework.md"),
    Rule("EW-CHANNEL", "elliott", "1", "guideline", "frost_prechter_1_3_then_2_4_frozen_on_bar_axis",
         "https://www.elliottwave.com/waveopedia/channeling/"),
    Rule("EW-DOUBLE-RETRACE", "elliott", "1", "guideline",
         "extended_fifth_origin_two_pass_tracking_after_subdivision_confirmed_extension",
         "docs/research/three-theories/elliott/framework.md"),
    Rule("GANN-1949-SWING", "gann", "1", "definition", "three_consecutive_extrema_and_separate_prior_swing_break",
         "docs/research/three-theories/gann/framework.md"),
    Rule("GANN-COUNT", "gann", "2", "definition", "anchor_excluded_cycles_and_ga29_inclusive_calendar",
         "docs/research/three-theories/gann/framework.md"),
)


def rulebook_provenance(stroke_profile: str) -> dict:
    return {"version": RULEBOOK_VERSION, "chan_stroke_profile": stroke_profile,
            "rules": [asdict(rule) for rule in RULES]}


class EW:
    """Elliott hard-rule IDs emitted by the grammar engine."""
    R01 = "EW-R01"
    R02 = "EW-R02"
    R03 = "EW-R03"
    R04 = "EW-R04"
    R05 = "EW-R05"
    R06 = "EW-R06"
    R07 = "EW-R07"
    G = "EW-G"
    COMPOUND = "EW-COMPOUND"


EW_RULE_IDS = (EW.R01, EW.R02, EW.R03, EW.R04, EW.R05, EW.R06, EW.R07, EW.G)

class CHAN:
    PEN = "CHAN-PEN"
    EXIT = "CHAN-EXIT"
    DIVERGENCE = "CHAN-DIVERGENCE"
    EXTENSION = "CL-CENTER-20-EXTENSION"
    EXPANSION = "CL-CENTER-20-EXPANSION"
    NINE = "CL-CENTER-69-NINE"


class GANN:
    GRID = "GANN-GRID-ADAPTER"
    ANGLE = "GANN-ANGULATION"
    FAN = "GANN-ATR-FAN"
    S1949 = "GANN-1949-SWING"
    COUNT = "GANN-COUNT"
