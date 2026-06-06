"""Deterministic tests for the Round 4 Step 0 / 2a prompt-capture diagnostics
(eura_mcp/diagnostics: prompt_snapshot / reset_prompt_capture / _has_prior_session).

No LLM / no DB. Two layers:
  1. Pure prompt_snapshot logic — patch eura_persona.LAST_PROMPT_CAPTURE with synthetic
     prompts and assert the presence bools / brevity / excerpt / passthrough fields.
  2. Marker-drift guard — drive the REAL get_system_prompt() with a populated coaching
     context and assert prompt_snapshot detects the content. If a header literal is
     copy-edited in eura_coaching_system.py (read-only) or eura_persona.py, layer 2
     fails — the substring detection's single point of failure, pinned by a test.

The content-awareness matters: the prior-session and episodic HEADERS are static
template text (emitted on every coaching prompt), so a bare header match would read
True on every turn and silently defeat the 1B usage/retrieval fork.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_BACKEND = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

import controller.eura_persona as ep  # noqa: E402
from controller.eura_persona import _BREVITY_ROOMY, _BREVITY_TIGHT, get_system_prompt  # noqa: E402
from eura_mcp import diagnostics  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_capture():
    """Snapshot + restore the process-wide capture global so each test is hermetic."""
    saved = ep.LAST_PROMPT_CAPTURE
    ep.LAST_PROMPT_CAPTURE = None
    try:
        yield
    finally:
        ep.LAST_PROMPT_CAPTURE = saved


def _snap(prompt: str | None, **extra):
    """Set the capture global to a synthetic dict and return prompt_snapshot()."""
    ep.LAST_PROMPT_CAPTURE = {"prompt": prompt, **extra}
    return diagnostics.prompt_snapshot()


# --------------------------------------------------------------------------- #
# Layer 1 — pure prompt_snapshot logic                                        #
# --------------------------------------------------------------------------- #


def test_cold_path_returns_uncaptured_sentinel():
    ep.LAST_PROMPT_CAPTURE = None
    s = diagnostics.prompt_snapshot()
    assert s["prompt_captured"] is False
    assert s["prompt_has_prior_session"] is False
    assert s["prompt_has_episodic_recall"] is False
    assert s["prompt_has_insession_history"] is False
    assert s["prompt_has_memory_fewshot"] is False
    assert s["prompt_has_coverage_hedge"] is False
    assert s["prompt_memory_excerpt"] is None
    assert s["brevity_directive"] is None
    assert s["_primary_intent"] is None
    assert s["_prior_substantive_turn"] is None


def test_non_dict_capture_returns_default():
    ep.LAST_PROMPT_CAPTURE = "not a dict"
    assert diagnostics.prompt_snapshot()["prompt_captured"] is False


def test_prior_session_content_is_true_empty_sentinel_is_false():
    # Static header is present in BOTH cases — only real content must read True.
    content = "Recent sessions (most recent first):\n  Last: dinner (outcome: felt great)\n"
    empty = "Recent sessions (most recent first):\nFirst session — no prior history\n"
    assert _snap(content)["prompt_has_prior_session"] is True
    assert _snap(empty)["prompt_has_prior_session"] is False


def test_episodic_recall_content_vs_empty():
    content = "Episodic recall (Tier 2): The user just referenced a past session. Matching recall(s):\n  • dinner"
    empty = "Episodic recall (Tier 2): None — this turn did not reference a past session."
    assert _snap(content)["prompt_has_episodic_recall"] is True
    assert _snap(empty)["prompt_has_episodic_recall"] is False


def test_insession_history_header_detected():
    with_block = "x\n---\nRECENT CONVERSATION (this session, oldest first — ref):\nUser: hi"
    without = "x\n---\njust the prompt"
    assert _snap(with_block)["prompt_has_insession_history"] is True
    assert _snap(without)["prompt_has_insession_history"] is False


def test_memory_fewshot_sentinel_detected():
    # Round 4 Step 1B gate-fired backstop: True iff the few-shot's sentinel opening
    # line is present. Built from the REAL constant so a reword of the block can't
    # silently desync this check (the whole point of the single-source-of-truth).
    with_block = "x\n---\n" + ep._MEMORY_FEWSHOT_SENTINEL + " above holds what you remember...):"
    without = "x\n---\njust the prompt, no memory few-shot"
    assert _snap(with_block)["prompt_has_memory_fewshot"] is True
    assert _snap(without)["prompt_has_memory_fewshot"] is False


def test_coverage_hedge_sentinel_detected():
    # Round 4 Step 5 backstop: True iff the coverage-gap hedge's sentinel opening
    # line is present. Built from the REAL constant so a reword of the directive
    # can't silently desync prompt_has_coverage_hedge (the single-source-of-truth).
    with_block = "x\n---\n" + ep._COVERAGE_GAP_SENTINEL + " for this ask):\n..."
    without = "x\n---\njust the prompt, no coverage hedge"
    assert _snap(with_block)["prompt_has_coverage_hedge"] is True
    assert _snap(without)["prompt_has_coverage_hedge"] is False


def test_brevity_directive_tight_roomy_none():
    assert _snap("...\n" + _BREVITY_TIGHT)["brevity_directive"] == "tight"
    assert _snap("...\n" + _BREVITY_ROOMY)["brevity_directive"] == "roomy"
    assert _snap("a prompt with no length directive")["brevity_directive"] is None


def test_routing_signals_passthrough_from_capture():
    s = _snap("p", primary_intent="suggest_improvements", prior_substantive_turn=True)
    assert s["_primary_intent"] == "suggest_improvements"
    assert s["_prior_substantive_turn"] is True


def test_excerpt_two_windows_cover_both_blocks():
    prompt = (
        "Recent sessions (most recent first):\n  Last: dinner (outcome: great)\n"
        + "FILLER " * 400  # push the in-session block well past one 700-char window
        + "\n---\nRECENT CONVERSATION (this session, oldest first — ref):\nUser: hey"
    )
    ex = _snap(prompt)["prompt_memory_excerpt"]
    assert "Recent sessions (most recent first):" in ex
    assert "RECENT CONVERSATION (this session, oldest first" in ex


def test_excerpt_covers_insession_when_prior_absent():
    # The interesting 1B branch: no prior-session content, but in-session present.
    prompt = (
        "SESSION CONTEXT\n" + "FILLER " * 400 + "\n---\n"
        "RECENT CONVERSATION (this session, oldest first — ref):\nUser: hey"
    )
    ex = _snap(prompt)["prompt_memory_excerpt"]
    assert "RECENT CONVERSATION (this session, oldest first" in ex


def test_excerpt_respects_1500_char_cap():
    ex = _snap("Recent sessions (most recent first):\n" + "z" * 5000)["prompt_memory_excerpt"]
    assert len(ex) <= 1501  # 1500 + the single trailing ellipsis char


def test_empty_prompt_yields_none_excerpt():
    assert _snap("")["prompt_memory_excerpt"] is None


def test_reset_round_trips_to_uncaptured():
    ep.LAST_PROMPT_CAPTURE = {"prompt": "something"}
    diagnostics.reset_prompt_capture()
    assert ep.LAST_PROMPT_CAPTURE is None
    assert diagnostics.prompt_snapshot()["prompt_captured"] is False


# --------------------------------------------------------------------------- #
# Layer 2 — marker-drift guard against the REAL assembled prompt               #
# --------------------------------------------------------------------------- #


def _full_ctx(*, recent_sessions, recalled_sessions, recent_conversation, primary_intent, prior_substantive):
    """Minimal-but-complete coaching_context for get_system_prompt (no LLM/DB)."""
    return {
        "transcript": "test",
        "modality": "voice",
        "current_state": "idle",
        "taste_identity": {},
        "camera_active": False,
        "occasion": None,
        "weather": None,
        "current_season": "unknown",
        "user_color_season": None,
        "cv_output": [],
        "aesthetic_fingerprint": {},
        "escalation_offered": [],
        "escalation_declined": [],
        "items_mentioned_this_session": [],
        "decisions_made": [],
        "open_questions": [],
        "wardrobe_knowledge": [],
        "known_facts": {},
        "recent_sessions": recent_sessions,
        "recalled_sessions": recalled_sessions,
        "tier2_attempted": bool(recalled_sessions),
        "taste_ledger": "empty",
        "recent_conversation": recent_conversation,
        "_primary_intent": primary_intent,
        "_prior_substantive_turn": prior_substantive,
    }


def test_real_prompt_populated_memory_is_detected():
    # Drive the real assembly with prior session + episodic recall + in-session history
    # + a first substantive turn. Pins every marker against the live prompt text.
    ctx = _full_ctx(
        recent_sessions=[{"occasion": "dinner downtown", "outcome": "felt great", "items_worn": ["navy blazer"]}],
        recalled_sessions=[{"occasion": "that interview", "items_worn": ["grey suit"], "outcome": "nailed it"}],
        recent_conversation="User: hey\nEura: hi",
        primary_intent="fashion_question",
        prior_substantive=False,
    )
    get_system_prompt("fashion_question", "voice", coaching_context=ctx)
    s = diagnostics.prompt_snapshot()
    assert s["prompt_captured"] is True
    assert s["prompt_has_prior_session"] is True
    assert s["prompt_has_episodic_recall"] is True
    assert s["prompt_has_insession_history"] is True
    # 1B: context-present → the memory-usage few-shot must have appended.
    assert s["prompt_has_memory_fewshot"] is True
    assert s["brevity_directive"] == "roomy"
    assert s["_primary_intent"] == "fashion_question"
    assert s["_prior_substantive_turn"] is False


def test_real_prompt_empty_memory_reads_false():
    # No prior session, no recall, no in-session history → content bools all False
    # even though the static headers are present. Pins the empty-sentinel behavior.
    ctx = _full_ctx(
        recent_sessions=[],
        recalled_sessions=[],
        recent_conversation="",
        primary_intent="small_talk",
        prior_substantive=False,
    )
    get_system_prompt("small_talk", "voice", coaching_context=ctx)
    s = diagnostics.prompt_snapshot()
    assert s["prompt_captured"] is True
    assert s["prompt_has_prior_session"] is False
    assert s["prompt_has_episodic_recall"] is False
    assert s["prompt_has_insession_history"] is False
    # 1B over-correction guard (structural half): cold context (no sessions, no
    # recall, no in-session history) → gate omits the few-shot, so it can't prime
    # fabrication. This is the Reg-1 cold-turn-1 case, pinned against real assembly.
    assert s["prompt_has_memory_fewshot"] is False
    assert s["brevity_directive"] is None  # small_talk is non-substantive


def test_real_prompt_tight_turn_classifies_tight_not_roomy():
    # Round 4 Step 2b: the strengthened (longer, multi-line) _BREVITY_TIGHT must
    # still classify as "tight" through the REAL get_system_prompt → real
    # prompt_snapshot path — and must NOT trip the roomy marker. Detection checks
    # the tight marker first (elif roomy), so a tight block that accidentally
    # embedded "2-3 sentences, 65 words maximum" would mask nothing — but a tight
    # block that LOST its own marker would fall through to roomy. This pins both:
    # later-substantive turn → tight, and the roomy marker is absent from it.
    ctx = _full_ctx(
        recent_sessions=[{"occasion": "dinner", "outcome": "great", "items_worn": ["navy blazer"]}],
        recalled_sessions=[],
        recent_conversation="User: what about it?\nEura: ...",
        primary_intent="suggest_improvements",
        prior_substantive=True,  # later substantive turn → tight
    )
    get_system_prompt("general_chat", "voice", coaching_context=ctx)
    s = diagnostics.prompt_snapshot()
    assert s["brevity_directive"] == "tight"
    # the roomy marker must not be present in the real tight prompt (no collision)
    assert diagnostics._BREVITY_ROOMY_MARKER not in ep.LAST_PROMPT_CAPTURE["prompt"]
    # and the shape anchors actually reached the assembled prompt
    assert "Don't (rambling" in ep.LAST_PROMPT_CAPTURE["prompt"]
    assert "Do (one clean call)" in ep.LAST_PROMPT_CAPTURE["prompt"]
