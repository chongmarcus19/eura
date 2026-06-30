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


def test_empty_section_renders_after_commerce_active(monkeypatch):
    # When both render (shop enabled + empty), the empty rule must come AFTER the
    # normal commerce_active offer language so its "don't narrate located products"
    # instruction is the recency-weighted override, not the "want me to find you
    # one?" offer. Pins ordering against a reshuffle of _CONDITIONAL_SECTIONS.
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    p = build_coaching_prompt({"shop_search_empty": True})
    assert p.index(_EMPTY_MARKER) > p.index(_ACTIVE_MARKER)


def test_empty_section_keeps_its_few_shot_examples(monkeypatch):
    # The behavioral teeth are the Wrong/Right few-shots, not the header. Guard
    # against a body truncation that leaves the header (and the marker tests)
    # passing while the examples — what actually steers narration — are gone.
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    p = build_coaching_prompt({"shop_search_empty": True})
    assert "Worth checking their sites directly." in p  # a Right example
    assert "Drake's and Kent Wang are worth checking" in p  # a Right example
