"""
Tests for prompts/fashion_reasoning.py — voice/text formatters + section template.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.fashion_reasoning import (
    FASHION_KNOWLEDGE_SECTION_TEMPLATE,
    estimate_rendered_tokens,
    format_for_text,
    format_for_voice,
    render_section_body,
)


def test_section_template_has_single_placeholder():
    assert FASHION_KNOWLEDGE_SECTION_TEMPLATE.count("{fashion_knowledge_entries}") == 1
    assert "RELEVANT STYLING KNOWLEDGE" in FASHION_KNOWLEDGE_SECTION_TEMPLATE
    assert "apply silently" in FASHION_KNOWLEDGE_SECTION_TEMPLATE


# 2026-05-29 Round 11 — format_for_voice no longer injects eura_voice.
# The recitation A/B harness (tests/test_knowledge_recitation_ab.py) confirmed
# Haiku reads the pre-baked finished sentence back near-verbatim. The new
# format renders rule + guidance (logic) + conditions + exceptions +
# anti_chatgpt. eura_voice is intentionally IGNORED in voice mode now.


def test_voice_format_renders_rule_and_logic_and_ignores_eura_voice():
    entry = {
        "rule": "tuck_as_wide_leg_counterbalance",
        "guidance": "Wide-leg trousers create lower-body volume. Tuck to anchor the waist.",
        "eura_voice": "This pre-baked sentence MUST NOT appear — Round 11.",
    }
    out = format_for_voice(entry)
    assert "- Rule: tuck as wide leg counterbalance" in out
    assert "Logic: Wide-leg trousers create lower-body volume." in out
    # The recitation-target sentence must not survive.
    assert "MUST NOT appear" not in out


def test_voice_format_uses_full_guidance_not_first_sentence():
    entry = {"rule": "x", "guidance": "First sentence here. Second sentence here. Third."}
    out = format_for_voice(entry)
    # Full guidance is included — recitation risk lives in finished sentences,
    # not multi-sentence decision logic.
    assert "First sentence here. Second sentence here. Third." in out


def test_voice_format_includes_up_to_two_exceptions_semicolon_separated():
    entry = {
        "rule": "x",
        "guidance": "Tuck the shirt.",
        "exceptions": ["Oversized intentional looks.", "Knit jersey.", "Third exception."],
    }
    out = format_for_voice(entry)
    assert "Exceptions: Oversized intentional looks. ; Knit jersey." in out
    assert "Third exception." not in out, "third exception should be dropped"


def test_voice_format_includes_conditions_when_present():
    entry = {
        "rule": "x",
        "guidance": "Some logic.",
        "conditions": {"occasion": ["casual"], "taste_direction": ["minimalist"]},
    }
    out = format_for_voice(entry)
    # "Written for", not "Applies when". The old wording read as a scope fence: on a gym turn all
    # three selected entries were stamped occasion=[casual, smart-casual, business-casual], that
    # list was the only occasion signal in the prompt, and she declined the turn ("gym outfit's a
    # bit outside my lane") against a documented product decision that gym IS covered.
    assert "Written for:" in out
    assert "not a limit on what you cover" in out, "the qualifier is the whole point of the rename"
    assert "occasion=['casual']" in out
    assert "taste_direction=['minimalist']" in out


def test_voice_format_includes_anti_chatgpt_when_present():
    """anti_chatgpt is differentiation guidance (what ChatGPT misses), not a
    finished sentence — safe to inject without recitation risk."""
    entry = {
        "rule": "x",
        "guidance": "Logic body.",
        "anti_chatgpt": "ChatGPT treats this as preference; the actual trigger is geometric.",
    }
    out = format_for_voice(entry)
    assert "Differentiation:" in out
    assert "ChatGPT treats this as preference" in out


def test_voice_format_handles_empty_entry():
    assert format_for_voice({}) == ""
    assert format_for_voice({"eura_voice": ""}) == ""


def test_text_format_uses_full_guidance():
    entry = {
        "guidance": "First sentence. Second sentence. Third.",
    }
    out = format_for_text(entry)
    assert "First sentence." in out
    assert "Second sentence." in out
    assert "Third." in out


def test_text_format_includes_up_to_two_exceptions():
    entry = {
        "guidance": "Rule.",
        "exceptions": ["First exception.", "Second exception.", "Third exception."],
    }
    out = format_for_text(entry)
    assert "Exceptions:" in out
    assert "First exception." in out
    assert "Second exception." in out
    assert "Third exception." not in out


def test_text_format_no_exceptions_section_when_empty():
    entry = {"guidance": "Just the rule.", "exceptions": []}
    out = format_for_text(entry)
    assert "Exceptions:" not in out


def test_render_section_body_joins_with_newlines():
    entries = [
        {"rule": "rule_a", "guidance": "Logic for A."},
        {"rule": "rule_b", "guidance": "Logic for B."},
    ]
    out = render_section_body(entries, modality="voice")
    # Each entry is multi-line under Round 11 (rule + logic + ...); section
    # body must separate entries clearly so the model doesn't merge them.
    assert "- Rule: rule a" in out
    assert "- Rule: rule b" in out
    assert "Logic for A." in out
    assert "Logic for B." in out


def test_render_section_body_empty_list_returns_empty_string():
    """Caller (build_coaching_prompt) uses this to gate the section — empty
    body means drop the section entirely."""
    assert render_section_body([], modality="voice") == ""


def test_render_section_body_picks_text_formatter_for_text_mode():
    """Text-mode rendering remains a single "- guidance Exceptions: ..." line
    (format_for_text unchanged); voice-mode is now multi-line decision logic
    (format_for_voice — Round 11). The picker dispatch must continue to route
    each modality to the right formatter."""
    entry = {"rule": "x", "guidance": "Full text body.", "exceptions": ["only exc"]}
    voice_out = render_section_body([entry], modality="voice")
    text_out = render_section_body([entry], modality="text")
    # Text-mode is one-line per entry; voice-mode is the new multi-line layout.
    assert "- Rule:" in voice_out
    assert "- Rule:" not in text_out
    # Both must surface the underlying guidance/logic content.
    assert "Full text body." in voice_out
    assert "Full text body." in text_out


def test_estimate_tokens_returns_positive_integer():
    entry = {"eura_voice": "Wide-leg pants — tuck the shirt.", "exceptions": []}
    tokens_voice = estimate_rendered_tokens(entry, "voice")
    tokens_text = estimate_rendered_tokens(entry, "text")
    assert isinstance(tokens_voice, int) and tokens_voice >= 1
    assert isinstance(tokens_text, int) and tokens_text >= 1
