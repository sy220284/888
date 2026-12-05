"""Elliott wave degree ladder, notation and relative degree assignment.

Clean-room implementation from the Frost & Prechter degree canon (the nine
degrees from Grand Supercycle down to Subminuette and their label styles).
No external Elliott codebase surveyed for this work (see
licenses/elliott-external-survey.md) had a degree system that could be
ported into this architecture, so the ladder is implemented directly from
the published theory and this repository's own framework document
(docs/research/three-theories/elliott/framework.md, sections 2 and 5.2).

Degree here is RELATIVE, never an absolute claim about a chart: the
framework warns that a monthly chart is not automatically Cycle degree.
`degree_index_for` therefore anchors a *root* candidate by its observation
period (an engineering convention, declared in every output as
``basis="period_anchor_plus_nesting"``) and moves one degree finer per
nesting level (recursion depth inside one period, or one step down the
month -> week -> day cross-period chain).  Two structures at the same
relative degree are comparable; the anchor itself carries no claim that
the market "is" at that degree in an absolute historical sense.
"""

# (name, chinese name, motive-wave label style, corrective label style)
# Label styles follow the Frost & Prechter notation cycle:
# circled roman capitals are rendered with parentheses where Unicode
# circles are impractical; the styles below are the conventional print
# forms: Supercycle (I), Cycle I, Primary [1], Intermediate (1), Minor 1,
# Minute i, Minuette (i), Subminuette [i].  Grand Supercycle uses the
# double-parenthesised roman capitals as its distinguishing print form.
DEGREES = (
    ("Grand Supercycle", "大超级循环级", "((I))", "((A))"),
    ("Supercycle", "超级循环级", "(I)", "(A)"),
    ("Cycle", "循环级", "I", "A"),
    ("Primary", "基本级", "[1]", "[A]"),
    ("Intermediate", "中型级", "(1)", "(A)"),
    ("Minor", "小型级", "1", "A"),
    ("Minute", "细级", "i", "a"),
    ("Minuette", "微级", "(i)", "(a)"),
    ("Subminuette", "次微级", "[i]", "[a]"),
)

DEGREE_COUNT = len(DEGREES)

# Engineering anchor: the relative degree of a root candidate first seen
# on a given observation period.  Finer periods anchor finer degrees so
# that the month -> week -> day chain steps one degree per period, the
# same step a parent wave's subdivision takes.
PERIOD_ANCHORS = {"month": 2, "week": 3, "day": 4, "minute": 6}

_ROMAN = ("I", "II", "III", "IV", "V")
_LETTERS = ("A", "B", "C", "D", "E")


def degree_index_for(period: str | None, nesting: int = 0) -> int | None:
    """Relative degree index (0 = largest) for a root at `period`.

    `nesting` counts subdivision levels below the root (recursion depth
    or cross-period steps).  Returns None when the period is unknown, so
    callers can leave degree unassigned instead of inventing one.
    """
    anchor = PERIOD_ANCHORS.get(period or "")
    if anchor is None:
        return None
    return max(0, min(DEGREE_COUNT - 1, anchor + max(0, nesting)))


def degree_name(index: int | None) -> str | None:
    if index is None or not 0 <= index < DEGREE_COUNT:
        return None
    return DEGREES[index][0]


def wave_label(index: int | None, position: int, *, corrective: bool = False) -> str | None:
    """Notation for the `position`-th wave (1-based) at a degree.

    Motive positions use 1..5 (roman where the degree style is roman);
    corrective positions use A..E.  The style templates in DEGREES carry
    the first wave's label; the rest are derived by substitution, which
    keeps every degree's labels internally consistent.
    """
    if index is None or not 0 <= index < DEGREE_COUNT:
        return None
    template = DEGREES[index][3] if corrective else DEGREES[index][2]
    base = next((ch for ch in template if ch.isalnum()), "")
    if corrective:
        if not 1 <= position <= len(_LETTERS):
            return None
        token = _LETTERS[position - 1]
        token = token.lower() if base.islower() else token
    elif base in ("I", "i"):
        if not 1 <= position <= len(_ROMAN):
            return None
        token = _ROMAN[position - 1]
        token = token.lower() if base.islower() else token
    else:  # numeric style
        if not 1 <= position <= 5:
            return None
        token = str(position)
    return template.replace(base, token, 1)


def describe_degree(period: str | None, nesting: int = 0) -> dict | None:
    """Degree descriptor attached to candidates; None when unanchored."""
    index = degree_index_for(period, nesting)
    if index is None:
        return None
    return {"index": index, "name": DEGREES[index][0], "name_zh": DEGREES[index][1],
            "basis": "period_anchor_plus_nesting", "anchor_period": period,
            "nesting": max(0, nesting)}


_COMBINATION_ROLES = {3: ("W", "X", "Y"), 5: ("W", "X1", "Y", "X2", "Z")}


def combination_degree_accounting(family, legs, period=None, roles=None):
    """Degree accounting for a proven W/X/Y(/X/Z) combination.

    Framework 5.3: the components of a combination each sit ONE degree
    below the combination itself, and their own A/B/C sit TWO below.
    This is a bookkeeping check over an already-proven cross-period
    reconciliation, reported as review evidence only -- it never
    rejects a candidate (grammar remains the single hard-rule judge).
    A component proven as a combination in its own right breaks the
    accounting: that component's A/B/C would land three degrees below
    the parent instead of two, so the chain is flagged `overdepth` for
    human review.  Components are proven on the finer period axis, so
    their descriptor anchors at `period` and their A/B/C one nesting
    deeper on the same axis.
    """
    if family not in ("MZ", "CMB"):
        return None
    roles = tuple(roles) if roles else _COMBINATION_ROLES.get(len(legs))
    if roles is None or len(roles) != len(legs):
        return None
    rows = []
    for role, leg in zip(roles, legs, strict=True):
        chosen = leg.get("chosen")
        if chosen is None:
            rows.append({"role": role, "family": None, "status": "unproven",
                         "reason": "component_not_proven"})
        elif chosen.get("family") in ("MZ", "CMB"):
            rows.append({"role": role, "family": chosen["family"], "status": "overdepth",
                         "reason": "combination_component_pushes_its_abc_to_plus_3"})
        else:
            rows.append({"role": role, "family": chosen.get("family"),
                         "status": "accounted", "reason": None})
    return {"family": family,
            "status": "consistent" if all(row["status"] == "accounted" for row in rows)
                      else "review",
            "expected_offsets": {"components": 1, "grandchildren": 2},
            "component_degree": describe_degree(period, 0),
            "grandchild_degree": describe_degree(period, 1),
            "components": rows,
            "basis": "framework_5_3_degree_accounting_review_only"}
