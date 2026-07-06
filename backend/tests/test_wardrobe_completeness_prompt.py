"""Unit test for the wardrobe-completeness probe rule (board R2 Problem 10).

Pure prompt assembly — no LLM, no DB. Pins that the rule lives inside the
always-on `core_coaching` section: present regardless of the shop gate, because
"known_facts is a partial wardrobe, not a full inventory" is a coaching behavior,
not a commerce-framing rule.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from prompts import eura_coaching_system as ecs
from prompts.eura_coaching_system import build_coaching_prompt

# Distinctive lead-in that only appears in the new rule.
_MARKER = "WARDROBE COMPLETENESS — PROBE BEFORE ASSUMING GAPS"


def test_wardrobe_completeness_rule_present_when_shop_enabled(monkeypatch):
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    p = build_coaching_prompt({})
    assert _MARKER in p
    # The commerce-trigger skip clause keeps "find me some pants" routing to shop.
    assert "is a commerce trigger, not a coaching probe moment" in p
    # The BAD/GOOD example pair is the load-bearing anti-pattern from the S6 failure.
    assert '"Dark jeans and chinos will only take you so far.' in p


def test_wardrobe_completeness_rule_present_when_shop_disabled(monkeypatch):
    """core_coaching is always-on: the rule must survive the flag-off branch too,
    since it is a coaching behavior, not a commerce rule."""
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: False)
    p = build_coaching_prompt({})
    assert _MARKER in p
