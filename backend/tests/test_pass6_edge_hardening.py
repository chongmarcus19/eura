"""Pass 6 — edge-case hardening regression guard.

Pass 6 added five prompt-only directives to eura_coaching_system.py (6.1 sparse-user
question cap, 6.2 women's garment vocab, 6.3 weather->fabric gating, 6.4b multi-issue
camera verdict, 6.5 occupation hold-through). They live inside always-on core sections
and MUST render in the cached system-prompt prefix (above the SESSION CONTEXT marker)
on every turn.

The real failure mode for prompt-only work: a later section rename/move silently drops
a directive from the assembled prompt, or pushes it below the SESSION CONTEXT marker
(into the volatile, non-cached region) — both invisible without a structural pin.
These tests build the prompt with no DB/LLM (minimal context) and assert each directive
is present AND in the cached prefix, and that the prefix stays byte-identical across
turns that differ only in volatile context.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.eura_coaching_system import build_coaching_prompt
from services.llm.persona_client import _SESSION_CONTEXT_MARKER

# A unique, load-bearing phrase from each Pass 6 directive. If any of these stops
# appearing, the corresponding directive was dropped or reworded out of existence.
PASS6_DIRECTIVES = {
    "6.1 sparse-user": "one question per turn, hard",
    "6.2 women's vocab": "Same coaching structure, women's vocabulary",
    "6.3 weather->fabric": "name the heat once",
    "6.4b camera verdict": "Two issues max in a single read",
    "6.5 occupation": "standing calibration, not a one-turn read",
}


def _cached_prefix(prompt: str) -> str:
    """The stable system-prompt block above the SESSION CONTEXT marker — the part
    persona_client tags with cache_control: ephemeral."""
    assert _SESSION_CONTEXT_MARKER in prompt, "SESSION CONTEXT marker missing from prompt"
    return prompt.split(_SESSION_CONTEXT_MARKER)[0]


def test_pass6_directives_render_in_cached_prefix():
    """All five directives must be present and live in the cached prefix, not the
    volatile SESSION CONTEXT tail."""
    prompt = build_coaching_prompt({"weather": "80°F, clear", "occasion": "casual"})
    prefix = _cached_prefix(prompt)
    for label, phrase in PASS6_DIRECTIVES.items():
        assert phrase in prompt, f"{label}: directive dropped from prompt entirely"
        assert phrase in prefix, f"{label}: directive fell below the SESSION CONTEXT marker (not cached)"


def test_pass6_directives_render_with_empty_context():
    """Core sections are always-on: the directives render even with no weather,
    occasion, taste identity, or known facts supplied."""
    prefix = _cached_prefix(build_coaching_prompt({}))
    for label, phrase in PASS6_DIRECTIVES.items():
        assert phrase in prefix, f"{label}: missing from cached prefix under empty context"


def test_cached_prefix_byte_identical_across_turns():
    """The cached prefix must not vary with volatile per-turn context (weather,
    occasion) — otherwise the prompt-cache breaks and every turn pays full input cost."""
    p_hot = build_coaching_prompt({"weather": "80°F, clear", "occasion": "casual"})
    p_mild = build_coaching_prompt({"weather": "mild", "occasion": "date night"})
    assert _cached_prefix(p_hot) == _cached_prefix(p_mild)
