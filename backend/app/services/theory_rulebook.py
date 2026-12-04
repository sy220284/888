"""Published rule families, including legacy research and engineering profiles.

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


RULEBOOK_VERSION = "theory-rulebook-v1"
RULES = (
    Rule("CN-VISIBILITY", "shared", "2", "engineering", "exchange_calendar_and_closed_session",
         "docs/three-theories-acceptance.md"),
    Rule("CHAN-PEN", "chan", "3", "definition", "selected_stroke_profile",
         "docs/research/three-theories/chan/framework.md"),
    Rule("CHAN-EXIT", "chan", "1", "definition", "first_completed_reverse_against_frozen_center",
         "docs/research/three-theories/chan/framework.md"),
    Rule("CHAN-DIVERGENCE", "chan", "1", "definition", "macd_area_vs_explicit_research_proxy",
         "docs/research/three-theories/chan/framework.md"),
    Rule("EW-R01", "elliott", "2", "hard", "exact_log_amplitude_order",
         "docs/research/three-theories/elliott/framework.md"),
    Rule("EW-R05", "elliott", "2", "hard", "profile_default_b_price_distance_retracement",
         "docs/research/three-theories/elliott/framework.md"),
    Rule("GANN-ANGULATION", "gann", "2", "engineering", "explicit_chart_unit_or_engineering_swing_speed",
         "docs/research/three-theories/gann/framework.md"),
    Rule("GANN-COUNT", "gann", "2", "definition", "anchor_excluded_cycles_and_ga29_inclusive_calendar",
         "docs/research/three-theories/gann/framework.md"),
)


def rulebook_provenance(stroke_profile: str) -> dict:
    return {"version": RULEBOOK_VERSION, "chan_stroke_profile": stroke_profile,
            "rules": [asdict(rule) for rule in RULES]}
