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


def test_voice_format_uses_eura_voice_when_present():
    entry = {
        "eura_voice": "Wide-leg pants — tuck it.",
        "guidance": "Long-form guidance that should NOT be used in voice mode.",
    }
    out = format_for_voice(entry)
    assert out == "- Wide-leg pants — tuck it."


def test_voice_format_falls_back_to_first_sentence_of_guidance():
    entry = {
        "guidance": "First sentence here. Second sentence here. Third.",
    }
    out = format_for_voice(entry)
    assert out.startswith("- First sentence here.")
    assert "Second sentence" not in out


def test_voice_format_includes_first_exception_in_parens():
    entry = {
        "eura_voice": "Tuck the shirt.",
        "exceptions": ["Oversized intentional looks.", "Knit jersey."],
    }
    out = format_for_voice(entry)
    assert "(Exception: Oversized intentional looks.)" in out
    assert "Knit jersey" not in out, "second exception should be dropped in voice mode"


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
        {"eura_voice": "Rule A."},
        {"eura_voice": "Rule B."},
    ]
    out = render_section_body(entries, modality="voice")
    assert out == "- Rule A.\n- Rule B."


def test_render_section_body_empty_list_returns_empty_string():
    """Caller (build_coaching_prompt) uses this to gate the section — empty
    body means drop the section entirely."""
    assert render_section_body([], modality="voice") == ""


def test_render_section_body_picks_text_formatter_for_text_mode():
    entry = {"guidance": "Full text. Second sentence."}
    voice_out = render_section_body([entry], modality="voice")
    text_out = render_section_body([entry], modality="text")
    # Text mode includes "Second sentence." since it uses full guidance
    assert "Second sentence." in text_out
    assert "Second sentence." not in voice_out


def test_estimate_tokens_returns_positive_integer():
    entry = {"eura_voice": "Wide-leg pants — tuck the shirt.", "exceptions": []}
    tokens_voice = estimate_rendered_tokens(entry, "voice")
    tokens_text = estimate_rendered_tokens(entry, "text")
    assert isinstance(tokens_voice, int) and tokens_voice >= 1
    assert isinstance(tokens_text, int) and tokens_text >= 1
