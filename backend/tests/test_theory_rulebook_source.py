"""1.1 regression: the rulebook registry is the definition source for the
rule IDs the Elliott grammar emits, not a parallel descriptive list.
"""
import re
from pathlib import Path

from app.indicators.theory_rulebook import EW_RULE_IDS, RULES
from app.services.theory_rulebook import RULES as SERVICE_RULES


def test_services_rulebook_is_the_same_registry_object():
    assert SERVICE_RULES is RULES


def test_every_grammar_rule_id_is_registered():
    source = Path("app/indicators/elliott_grammar.py").read_text()
    emitted = set(re.findall(r"EW\.(R0\d|G)\b", source))
    assert emitted, "grammar no longer references rulebook constants"
    registered = {rule.id for rule in RULES if rule.theory == "elliott"}
    for name in emitted:
        assert f"EW-{name}" in registered


def test_registry_covers_all_emitted_ids():
    assert set(EW_RULE_IDS) <= {rule.id for rule in RULES}
    hard = {rule.id for rule in RULES if rule.kind == "hard"}
    assert set(EW_RULE_IDS) <= hard
