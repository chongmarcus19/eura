"""Unit tests for the empty-search narration rule (board commerce P3).

Pure prompt assembly — no LLM, no DB. Pins that the `commerce_empty_search`
section is injected into the coaching prompt ONLY when the last shop search
came back empty (shop_search_empty=True) AND commerce is active, and that it's
absent otherwise so normal commerce narration is unchanged.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from prompts import eura_coaching_system as ecs
from prompts.eura_coaching_system import build_coaching_prompt

# A distinctive line that only appears in the empty-search section.
_EMPTY_MARKER = "EMPTY SEARCH — YOUR LAST SHOP SEARCH FOUND NOTHING"
# A line that only appears in the normal commerce_active section.
_ACTIVE_MARKER = "SHOPPING — WHEN COMMERCE IS ACTIVE"


def test_empty_section_present_when_flag_true_and_shop_enabled(monkeypatch):
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    p = build_coaching_prompt({"shop_search_empty": True})
    assert _EMPTY_MARKER in p
    # Normal commerce narration still present — the empty rule is additive.
    assert _ACTIVE_MARKER in p


def test_empty_section_absent_when_flag_false(monkeypatch):
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    p = build_coaching_prompt({"shop_search_empty": False})
    assert _EMPTY_MARKER not in p
    assert _ACTIVE_MARKER in p  # normal commerce turn unchanged


def test_empty_section_absent_when_flag_missing(monkeypatch):
    # Defaults to False when the key isn't supplied.
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    p = build_coaching_prompt({})
    assert _EMPTY_MARKER not in p


def test_empty_section_absent_when_shop_disabled(monkeypatch):
    # commerce_ban branch — the empty rule requires commerce to be active, so it
    # must not leak in even with the flag set.
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: False)
    p = build_coaching_prompt({"shop_search_empty": True})
    assert _EMPTY_MARKER not in p
    assert _ACTIVE_MARKER not in p


def test_full_prompt_constant_excludes_empty_section():
    # The backwards-compat EURA_COACHING_PROMPT blob reflects the default
    # (non-empty) state, so the presence-signal section must not be baked in.
    assert _EMPTY_MARKER not in ecs.EURA_COACHING_PROMPT
