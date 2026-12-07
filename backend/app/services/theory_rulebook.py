"""Re-export shim: the canonical registry lives in the indicators layer
so engines can import rule IDs without a services dependency."""
from app.indicators.theory_rulebook import (  # noqa: F401
    EW,
    EW_RULE_IDS,
    RULEBOOK_VERSION,
    RULES,
    Rule,
    rulebook_provenance,
)
