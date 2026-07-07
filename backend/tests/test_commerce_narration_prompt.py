"""Unit tests for R4 Pass 3 commerce-narration prompt rules (Problems 6 & 8).

Pure prompt assembly — no LLM, no DB. Pins two rendered-prompt behaviors:

- P6 (mechanism-exposing language ban): rides inside the always-on
  ``commerce_active`` section, so it renders on every shop-enabled turn
  regardless of modality, and is absent on the flag-off ``commerce_ban`` branch.
- P8 (text-mode product list formatting): a NEW section gated on
  ``_shop_enabled() and ctx["modality"] == "text"``. The first cut of this rule
  shipped with a dead gate — ``_build_coaching_context`` never set "modality" and
  ``get_system_prompt`` didn't thread its modality arg into the context — so the
  section never rendered. These tests pin the render-by-modality contract so that
  regression can't come back silently.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from prompts import eura_coaching_system as ecs
from prompts.eura_coaching_system import build_coaching_prompt

_MECHANISM_BAN_MARKER = "MECHANISM-EXPOSING LANGUAGE BAN"  # Problem 6
_TEXT_LIST_MARKER = "TEXT-MODE PRODUCT LIST FORMATTING"  # Problem 8


def test_mechanism_ban_present_in_commerce_active(monkeypatch):
    # P6 rides inside the always-on commerce_active section — renders on every
    # shop-enabled turn regardless of modality.
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    assert _MECHANISM_BAN_MARKER in build_coaching_prompt({"modality": "text"})
    assert _MECHANISM_BAN_MARKER in build_coaching_prompt({"modality": "voice"})


def test_mechanism_ban_absent_on_commerce_ban(monkeypatch):
    # Flag-off branch renders commerce_ban (no narration rules) — the ban is gone.
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: False)
    assert _MECHANISM_BAN_MARKER not in build_coaching_prompt({"modality": "text"})


def test_no_came_back_instruction_in_examples(monkeypatch):
    # P6 fixed two in-section examples that instructed the banned phrase. Guard
    # against them creeping back into the rendered commerce_active section.
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    p = build_coaching_prompt({"modality": "text"})
    assert 'say "only three came back."' not in p
    assert '"Only four came back"' not in p


def test_text_list_format_renders_only_in_text_mode(monkeypatch):
    # P8 is modality-gated. The gate reads ctx["modality"], so it must be present
    # AND == "text" for the section to render. Voice (a listener can't parse a
    # bulleted list) and a missing modality key both suppress it.
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)
    assert _TEXT_LIST_MARKER in build_coaching_prompt({"modality": "text"})
    assert _TEXT_LIST_MARKER not in build_coaching_prompt({"modality": "voice"})
    # Regression guard: no modality key -> section absent (the original dead-gate state).
    assert _TEXT_LIST_MARKER not in build_coaching_prompt({})


def test_text_list_format_absent_when_shop_disabled(monkeypatch):
    # P8 gate is `_shop_enabled() AND modality == "text"` — commerce off suppresses
    # it even in text mode.
    monkeypatch.setattr(ecs, "_shop_enabled", lambda: False)
    assert _TEXT_LIST_MARKER not in build_coaching_prompt({"modality": "text"})


def test_text_list_format_excluded_from_static_blob():
    # The modality-neutral backwards-compat blob must not carry a text-only rule.
    assert _TEXT_LIST_MARKER not in ecs.EURA_COACHING_PROMPT
