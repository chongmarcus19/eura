"""Unit tests for the budget-floor secondhand routing rule (board commerce P5).

Pure prompt assembly — no LLM, no DB. Pins that the budget-floor secondhand
rule lives inside the always-on `commerce_active` section: present whenever
commerce is enabled, absent on the commerce_ban (flag-off) branch. The rule +
few-shots are what drive behavior in v1 (the handler's secondhand_recommended
flag is telemetry only and is NOT rendered into the prompt).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from prompts import eura_coaching_system as ecs
from prompts.eura_coaching_system import build_coaching_prompt

# A distinctive line that only appears in the P5 budget-floor rule.
_FLOOR_MARKER = "Budget-floor → lead with secondhand"
# The normal commerce_active header (the rule is additive inside it).
_ACTIVE_MARKER = "SHOPPING — WHEN COMMERCE IS ACTIVE"


def test_floor_rule_present_when_shop_enabled(monkeypatch):
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    p = build_coaching_prompt({})
    assert _FLOOR_MARKER in p
    assert _ACTIVE_MARKER in p
    # The three board few-shots ride along in the same section.
    assert "Depop or Poshmark" in p
    assert "Levi's 501s or Uniqlo straight-fit" in p
    assert "Search Poshmark for Patagonia or North Face" in p
    # Negative case few-shot ($80 jeans -> search new, don't route secondhand).
    assert "Find me jeans around $80" in p


def test_floor_rule_absent_on_commerce_ban(monkeypatch):
    # Flag-off branch renders commerce_ban, not commerce_active — the rule is gone.
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: False)
    p = build_coaching_prompt({})
    assert _FLOOR_MARKER not in p
    assert _ACTIVE_MARKER not in p
