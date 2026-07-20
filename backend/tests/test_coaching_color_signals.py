"""Coaching prompt renders BOTH color signals, kept distinct (eura-board #42->#43).

Color is two axes that can legitimately diverge:
  (A) ANALYSIS   — users.color_palette (undertone/season/best_colors): what FLATTERS him.
  (B) PREFERENCE — user_style_dna.color_preferences.gravitates_toward: what he LIKES.

Before this change the coaching prompt saw neither cleanly. It must now render both as
SEPARATE, labeled lines and never collapse one into the other.

Pure — no DB, no network (build_coaching_prompt tolerates a minimal context).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.eura_coaching_system import build_coaching_prompt

_ANALYSIS_LABEL = "Colors that flatter him (color analysis):"
_PREFERENCE_LABEL = "Colors he gravitates toward (stated preference):"


def _line_after(prompt: str, label: str) -> str:
    for line in prompt.splitlines():
        if label in line:
            return line
    raise AssertionError(f"label not found: {label!r}")


def test_both_color_lines_present_and_distinct():
    prompt = build_coaching_prompt(
        {
            # A: analysis — cool-season user
            "color_palette": {"season": "winter", "undertone": "cool", "best_colors": ["navy", "charcoal"]},
            # B: preference — warm colors he LIKES (intentionally divergent from A)
            "color_preferences": {"gravitates_toward": ["rust", "camel"], "avoids": ["neon"]},
        }
    )
    analysis_line = _line_after(prompt, _ANALYSIS_LABEL)
    preference_line = _line_after(prompt, _PREFERENCE_LABEL)

    # Analysis line carries the analysis colors + metadata, NOT the preference colors.
    assert "navy" in analysis_line and "charcoal" in analysis_line
    assert "winter season" in analysis_line and "cool undertone" in analysis_line
    assert "rust" not in analysis_line and "camel" not in analysis_line

    # Preference line carries the preference colors, NOT the analysis colors.
    assert "rust" in preference_line and "camel" in preference_line
    assert "navy" not in preference_line and "charcoal" not in preference_line


def test_analysis_present_preference_absent():
    prompt = build_coaching_prompt({"color_palette": {"season": "autumn", "best_colors": ["olive"]}})
    assert "olive" in _line_after(prompt, _ANALYSIS_LABEL)
    # No preference signal -> the preference line still renders, as "not stated yet".
    assert "not stated yet" in _line_after(prompt, _PREFERENCE_LABEL)


def test_preference_present_analysis_absent():
    prompt = build_coaching_prompt({"color_preferences": {"gravitates_toward": ["forest green"]}})
    assert "forest green" in _line_after(prompt, _PREFERENCE_LABEL)
    assert "unknown" in _line_after(prompt, _ANALYSIS_LABEL)


def test_no_color_context_renders_both_lines_safely():
    prompt = build_coaching_prompt({})
    assert "unknown" in _line_after(prompt, _ANALYSIS_LABEL)
    assert "not stated yet" in _line_after(prompt, _PREFERENCE_LABEL)


def test_malformed_color_context_does_not_crash():
    # Non-dict color values must degrade gracefully, not raise.
    prompt = build_coaching_prompt({"color_palette": "winter", "color_preferences": ["rust"]})
    assert _ANALYSIS_LABEL in prompt and _PREFERENCE_LABEL in prompt


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
