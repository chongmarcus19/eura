"""Unit tests for the search-pending narration rule (board commerce R2 P4 Fix A).

Pure prompt assembly — no LLM, no DB. Pins that the `commerce_search_pending`
section is injected into the coaching prompt ONLY when a fired product search
hasn't been narrated yet (shop_search_pending=True) AND commerce is active, and
that it's absent otherwise so normal commerce narration is unchanged. This is
the guardrail against confabulating search results on the follow-up turn after
the async bridge line, while the search is still in flight.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from prompts import eura_coaching_system as ecs
from prompts.eura_coaching_system import build_coaching_prompt

# A distinctive line that only appears in the search-pending section.
_PENDING_MARKER = "SEARCH STILL RUNNING — YOUR PRODUCT SEARCH HASN'T COME BACK YET"
# A line that only appears in the normal commerce_active section.
_ACTIVE_MARKER = "SHOPPING — WHEN COMMERCE IS ACTIVE"
# A line that only appears in the empty-search section (P3) — the two presence
# signals are independent and must not be conflated.
_EMPTY_MARKER = "EMPTY SEARCH — YOUR LAST SHOP SEARCH FOUND NOTHING"


def test_pending_section_present_when_flag_true_and_shop_enabled(monkeypatch):
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    p = build_coaching_prompt({"shop_search_pending": True})
    assert _PENDING_MARKER in p
    # Normal commerce narration still present — the pending rule is additive.
    assert _ACTIVE_MARKER in p


def test_pending_section_absent_when_flag_false(monkeypatch):
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    p = build_coaching_prompt({"shop_search_pending": False})
    assert _PENDING_MARKER not in p
    assert _ACTIVE_MARKER in p  # normal commerce turn unchanged


def test_pending_section_absent_when_flag_missing(monkeypatch):
    # Defaults to False when the key isn't supplied.
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    p = build_coaching_prompt({})
    assert _PENDING_MARKER not in p


def test_pending_section_absent_when_shop_disabled(monkeypatch):
    # commerce_ban branch — the pending rule requires commerce to be active, so it
    # must not leak in even with the flag set.
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: False)
    p = build_coaching_prompt({"shop_search_pending": True})
    assert _PENDING_MARKER not in p
    assert _ACTIVE_MARKER not in p


def test_full_prompt_constant_excludes_pending_section():
    # The backwards-compat EURA_COACHING_PROMPT blob reflects the default
    # (no-pending) state, so the presence-signal section must not be baked in.
    assert _PENDING_MARKER not in ecs.EURA_COACHING_PROMPT


def test_pending_section_renders_after_commerce_active(monkeypatch):
    # When both render (shop enabled + pending), the pending rule must come AFTER the
    # normal commerce_active narration language so its "don't narrate located products"
    # instruction is the recency-weighted override. Pins ordering against a reshuffle
    # of _CONDITIONAL_SECTIONS.
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    p = build_coaching_prompt({"shop_search_pending": True})
    assert p.index(_PENDING_MARKER) > p.index(_ACTIVE_MARKER)


def test_pending_section_keeps_its_few_shot_examples(monkeypatch):
    # The behavioral teeth are the Wrong/Right few-shots, not the header. Guard
    # against a body truncation that leaves the header (and the marker tests)
    # passing while the examples — what actually steers narration — are gone.
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    p = build_coaching_prompt({"shop_search_pending": True})
    assert "Still pulling those — give me a beat." in p  # a Right example
    assert "one more sec on the options" in p  # a Right example


def test_pending_and_empty_are_independent(monkeypatch):
    # The two presence signals fire on different states. Pending set / empty unset
    # must render pending only; empty set / pending unset must render empty only.
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)

    p_pending = build_coaching_prompt({"shop_search_pending": True, "shop_search_empty": False})
    assert _PENDING_MARKER in p_pending
    assert _EMPTY_MARKER not in p_pending

    p_empty = build_coaching_prompt({"shop_search_pending": False, "shop_search_empty": True})
    assert _EMPTY_MARKER in p_empty
    assert _PENDING_MARKER not in p_empty
