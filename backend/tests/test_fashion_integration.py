"""
End-to-end Phase 2 integration tests.

Exercise the full pipeline: store load → selector → formatter → injection
into build_coaching_prompt. No API calls.

Key invariants asserted:
- Fashion knowledge appears AFTER the SESSION CONTEXT marker (volatile region,
  preserves Phase 1 caching)
- Section drops cleanly when no entries match (no orphan template)
- Phase 1 cache marker survives unchanged
- Substitution tokens never leak to the rendered prompt
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import services.fashion.knowledge_store as ks
from prompts.eura_coaching_system import build_coaching_prompt
from prompts.fashion_reasoning import format_for_text, format_for_voice

_CORPUS_PATH = (
    Path(__file__).parent.parent / "services" / "fashion" / "data" / "entries.jsonl"
)


def _base_context(**overrides) -> dict:
    """Minimum context to exercise build_coaching_prompt without crashes."""
    ctx = {
        "current_state": "COACHING_CLOTHING",
        "transcript": "",
        "modality": "voice",
    }
    ctx.update(overrides)
    return ctx


def test_voice_mode_outfit_check_injects_knowledge():
    """Fashion-relevant context + COACHING_CLOTHING + rate_outfit intent →
    seed proportion entry surfaces in the assembled prompt."""
    ctx = _base_context(
        intent="rate_outfit",
        camera_active=True,
        transcript="how do these wide-leg pants look",
    )
    prompt = build_coaching_prompt(ctx)
    assert "RELEVANT STYLING KNOWLEDGE" in prompt
    # Seed entry's eura_voice content should be present
    assert "tuck" in prompt.lower() or "wide-leg" in prompt.lower()


def test_section_appears_in_volatile_region_below_session_context_marker():
    """The architectural commitment: knowledge lives BELOW the SESSION CONTEXT
    marker so the cached prefix stays byte-identical across turns. Failing this
    means Phase 1 caching is being invalidated by Phase 2."""
    ctx = _base_context(
        intent="rate_outfit",
        camera_active=True,
        transcript="wide-leg pants",
    )
    prompt = build_coaching_prompt(ctx)
    section_idx = prompt.index("RELEVANT STYLING KNOWLEDGE")
    marker_idx = prompt.index("SESSION CONTEXT")
    assert section_idx > marker_idx, (
        f"section_idx={section_idx} must be > marker_idx={marker_idx}; "
        "section landed in cached prefix and will invalidate Phase 1 caching"
    )


def test_style_exploration_about_corridor_surfaces_real_seed_entry():
    """Reviewer regression: 'tell me about corridor' derives style_exploration,
    which only allows education / cultural_context / planning actionability.
    seed_005 (Corridor) was previously labeled actionability_level=shopping
    which silently filtered it out of every style_exploration query about
    the brand. After the seed fix, the entry must surface for this canonical
    user phrasing.

    This test goes through the REAL seed file (not a fixture), so it locks
    the data-shape contract in addition to the selector behavior."""
    ctx = _base_context(
        intent="fashion_question",
        current_state="IDLE",
        transcript="tell me about corridor",
    )
    prompt = build_coaching_prompt(ctx)
    assert "RELEVANT STYLING KNOWLEDGE" in prompt, (
        "seed_005 should surface for a style_exploration query about Corridor"
    )
    # The seed entry's eura_voice content references "interesting-without-loud"
    # / "camp collars". Either signature confirms seed_005 was picked.
    lowered = prompt.lower()
    assert "corridor" in lowered or "camp collar" in lowered or "interesting" in lowered


def test_no_matching_entries_drops_section_silently():
    """User says something with no fashion content + no coaching state →
    selector returns [] → section absent from assembled prompt."""
    ctx = _base_context(
        current_state="IDLE",
        transcript="hi how are you",
        intent="general_chat",
    )
    prompt = build_coaching_prompt(ctx)
    assert "RELEVANT STYLING KNOWLEDGE" not in prompt
    # But the rest of the prompt still assembles
    assert "PERSONALITY" in prompt
    assert "SESSION CONTEXT" in prompt


def test_missing_entries_file_graceful_degradation(tmp_path, monkeypatch):
    """If entries.jsonl is missing, get_entries() returns [], selector returns [],
    section drops, coaching prompt still assembles. Production never goes silent
    over a missing knowledge file."""
    missing = tmp_path / "nonexistent.jsonl"
    monkeypatch.setattr(ks, "_data_path", lambda: missing)
    ks.reload_entries()

    ctx = _base_context(
        intent="rate_outfit",
        camera_active=True,
        transcript="wide-leg pants",
    )
    prompt = build_coaching_prompt(ctx)
    # Section absent
    assert "RELEVANT STYLING KNOWLEDGE" not in prompt
    # Coaching prompt still assembles
    assert "PERSONALITY" in prompt
    assert "SESSION CONTEXT" in prompt

    # Restore the real entries file for any tests that run after
    monkeypatch.undo()
    ks.reload_entries()


def test_selector_exception_does_not_break_coaching(monkeypatch):
    """If select_knowledge raises, build_coaching_prompt catches it and
    falls back to no section. The knowledge layer NEVER breaks coaching."""

    def boom(*args, **kwargs):
        raise RuntimeError("selector blew up")

    monkeypatch.setattr(
        "prompts.eura_coaching_system.select_knowledge",
        boom,
    )

    ctx = _base_context(
        intent="rate_outfit",
        camera_active=True,
        transcript="wide-leg pants",
    )
    # Should NOT raise
    prompt = build_coaching_prompt(ctx)
    assert "RELEVANT STYLING KNOWLEDGE" not in prompt
    assert "PERSONALITY" in prompt


def test_substitution_tokens_never_leak_to_final_prompt():
    """Phase 1 invariant: no curly-brace placeholders survive in the final
    rendered prompt. Includes the new fashion_knowledge_entries placeholder."""
    ctx = _base_context(
        intent="rate_outfit",
        camera_active=True,
        transcript="wide-leg pants",
        taste_identity={
            "confidence": 0.8,
            "synthesized_anchor": "clean and intentional",
            "user_phrasing": ["effortless"],
        },
    )
    prompt = build_coaching_prompt(ctx)
    assert "{synthesized_anchor}" not in prompt
    assert "{user_phrasing}" not in prompt
    assert "{fashion_knowledge_entries}" not in prompt


def test_phase_1_cache_marker_preserved():
    """Phase 1 invariant: the SESSION CONTEXT marker string is byte-identical
    to what PersonaClient splits on. Don't ever break this."""
    ctx = _base_context(
        intent="rate_outfit",
        camera_active=True,
        transcript="wide-leg pants",
    )
    prompt = build_coaching_prompt(ctx)
    assert "\n\n---\n\nSESSION CONTEXT" in prompt, (
        "Phase 1 cache marker missing — PersonaClient._anthropic_system_blocks "
        "will fall back to caching the whole prompt (no within-session hits)"
    )


def test_section_header_instructs_silent_application():
    """The section header text is load-bearing — it tells Gemini to apply
    knowledge silently rather than reciting it. Don't drop this."""
    ctx = _base_context(
        intent="rate_outfit",
        camera_active=True,
        transcript="wide-leg pants",
    )
    prompt = build_coaching_prompt(ctx)
    if "RELEVANT STYLING KNOWLEDGE" in prompt:
        assert "apply silently" in prompt or "apply naturally" in prompt


# Corpus integrity — regression guard for edits to entries.jsonl.
# The loader (knowledge_store.get_entries) SILENTLY drops any line that is
# malformed JSON, has an unknown type, or has an empty body field
# (guidance/insight). A bad corpus edit therefore shrinks the served corpus
# with no error. These two tests pin the real shipped file, not synthetic
# fixtures (which test_knowledge_store.py already covers).


def test_real_corpus_every_line_is_servable():
    """Every non-blank line in the real entries.jsonl must survive the loader.
    Catches a corpus edit that produces malformed JSON or an empty
    guidance/insight body — both of which get silently skipped."""
    raw_lines = sum(1 for line in _CORPUS_PATH.open(encoding="utf-8") if line.strip())
    served = len(ks.get_entries())
    assert served == raw_lines, (
        f"{raw_lines - served} corpus line(s) were silently dropped by the loader "
        "— likely malformed JSON or an empty guidance/insight body introduced by an edit"
    )


def test_real_corpus_every_entry_renders_nonempty():
    """Every served entry must produce non-empty voice AND text renders — an
    entry whose body is whitespace-only would load but inject nothing."""
    empty = []
    for entry in ks.get_entries():
        body_v = format_for_voice(entry).strip()
        body_t = format_for_text(entry).strip()
        if not body_v or not body_t:
            empty.append(entry.get("rule"))
    assert not empty, f"entries render empty in voice/text: {empty}"
