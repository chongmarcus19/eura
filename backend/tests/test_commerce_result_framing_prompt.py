"""Unit tests for the commerce result-framing + high-count narration rules
(board R2 Problems 9 + 11 + 12).

Pure prompt assembly — no LLM, no DB. Pins that both new rules live inside the
always-on `commerce_active` section: present whenever commerce is enabled, absent
on the commerce_ban (flag-off) branch. These rules are what drive behavior in v1.

- Problems 9 + 11: RESULT FRAMING — Eura must never dismiss her own search
  results as a batch ("none of these are right for you").
- Problem 12: HIGH-COUNT NARRATION — 4-5 picks narrated one-per-beat, not a wall.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from prompts import eura_coaching_system as ecs
from prompts.eura_coaching_system import build_coaching_prompt

# Distinctive lead-ins that only appear in the two new rules.
_RESULT_FRAMING_MARKER = "RESULT FRAMING — NEVER BACKTRACK ON YOUR OWN SEARCH"
_HIGH_COUNT_MARKER = "HIGH-COUNT NARRATION (4-5 picks)"
# The normal commerce_active header (the rules are additive inside it).
_ACTIVE_MARKER = "SHOPPING — WHEN COMMERCE IS ACTIVE"


def test_result_framing_rules_present_when_shop_enabled(monkeypatch):
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    p = build_coaching_prompt({})
    assert _ACTIVE_MARKER in p
    assert _RESULT_FRAMING_MARKER in p
    assert _HIGH_COUNT_MARKER in p
    # The banned dismissal phrases are enumerated verbatim in RULE 1.
    assert '"none of these are right for you,"' in p
    # Case A / Case B split rides in the same rule.
    assert "Case A — off-taste results" in p
    assert "Case B — thrift-preference user with NO stated budget floor" in p
    # RULE 2 caps narration at the top 3, then offers the rest in one line.
    assert "narrate the top 3 one item per beat" in p
    assert '"I have a couple more if you want them."' in p


def test_count_rule_agrees_with_high_count_narration(monkeypatch):
    """The count-rule few-shot + prose (lines 639/644) were the load-bearing edit
    for P12: they must agree with RULE 2's top-3+offer shape, not contradict it.
    Guards against a reversion to 'narrate 5', which is exactly the collision that
    re-breaks the wall-of-names / ceiling-breach failure."""
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    p = build_coaching_prompt({})
    # The 5-option few-shot must offer the rest, not dump all five.
    assert 'narrate your top 3 with brand + reason + price, then "I have a couple more if you want them."' in p
    # The count-rule prose must route 4-5 to the top-3+offer shape.
    assert "If they ask for 4 or 5, narrate your top 3 and offer the rest in one line" in p
    # The ceiling clause + >5 pushback are preserved alongside the new shape.
    assert "never surface more than 5 in one turn" in p
    assert "you are a stylist who curates, not a search engine that dumps a list" in p
    # The old 'narrate 5' few-shot that collided with RULE 2 must be gone.
    assert "narrate 5, each with brand" not in p


def test_result_framing_rules_absent_on_commerce_ban(monkeypatch):
    # Flag-off branch renders commerce_ban, not commerce_active — the rules are gone.
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: False)
    p = build_coaching_prompt({})
    assert _ACTIVE_MARKER not in p
    assert _RESULT_FRAMING_MARKER not in p
    assert _HIGH_COUNT_MARKER not in p
