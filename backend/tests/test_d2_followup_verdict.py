"""(d2) FOLLOW-UP CHAT TURNS get the held read (board #478 Q1).

The gap: the verdict is SESSION-LIVED, but chat handlers injected no verdict content at all. On
beat 3 — "why not?", "what about the shoes?" — the fork prompt was already active and a full
structured read was sitting in session state, and she answered from nothing. A model with no
material and a question in front of it does not answer worse; it invents.

Pure, no LLM/DB. These prove WHAT REACHES the turn and the gates around it. Whether she actually
declines to invent when the read does not cover the question is LLM behaviour, graded live.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace

import controller.handlers.chat_handlers as ch
from controller.handlers.chat_handlers import ChatHandlersMixin
from prompts.reasoner_advisor import FOLLOW_UP_RULE, render_followup_context

_VERDICT = {
    "derived": {"disposition": "almost"},
    "subject": {"occasion": "date night"},
    "verdict_block": {
        "verdict": {"judgment": "a clean casual fit let down at the waist"},
        "whats_carrying_it": "the olive overshirt",
        "mechanics": {
            "proportion": {"assessment": "the hem shortens the leg", "status": "broken"},
            "color": {"assessment": "earth tones hold together", "status": "working"},
            "fit": {"assessment": "shoulder is clean", "status": "working"},
            "layering": {"assessment": "a layer light", "status": "minor"},
        },
        "breaks": [{"id": "b1", "mechanic": "proportion", "what": "the hem breaks the line", "severity": "major"}],
    },
    "fit_block": {"fixes": [{"rank": 1, "fix": "take the hem up an inch", "source": "gap"}]},
}


def _me(*, frame_hash="H", voiced_frame="H", voiced_turn=2):
    """A controller that has ALREADY VOICED the read for this photo (board #3 item 1, condition 1).

    Before that condition existed this only needed a frame hash. FOLLOW_UP_RULE opens "You ALREADY
    gave him this read", so the injection is only honest on a turn where she did — and the mark the
    rating narrator stamps is what says so."""
    fsm = SimpleNamespace(in_session_state={"read_voiced_frame": voiced_frame, "read_voiced_turn": voiced_turn})
    return SimpleNamespace(_frame_hash=lambda f=None: frame_hash, fsm=fsm)


def _ctx(*, verdict=_VERDICT, frame_hash="H", transcript="why not?", turn=3):
    """A turn that CONTINUES the read (condition 2). "why not?" is the canonical beat-3 follow-up and
    the case no garment vocabulary can reach — it fires on being anaphoric AND adjacent."""
    return {
        "verdict": verdict,
        "verdict_frame_hash": frame_hash,
        "transcript": transcript,
        "session_turn_count": turn,
    }


def test_held_read_reaches_a_followup_turn(monkeypatch):
    """THE POINT OF (d2). With the flag on and a verdict for this frame, the chat turn now carries
    B's mechanics, the breaks and C's fix — the material the answer should come from."""
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    out = ChatHandlersMixin._fork_followup_context(_me(), _ctx())
    assert "WHAT YOU ALREADY WORKED OUT" in out
    assert "the hem shortens the leg" in out  # the mechanic that answers "why not?"
    assert "take the hem up an inch" in out
    assert FOLLOW_UP_RULE in out


def test_an_unrelated_turn_gets_nothing_even_with_a_voiced_read(monkeypatch):
    """THE OVER-FIRE (board #3 item 1). Same session, same photo, read already voiced — and "what
    should I get my brother for his birthday" must carry none of it. Before the continuation gate
    this turn received the full structured read plus "You ALREADY gave him this read", at the highest
    recency in the call, competing with 1C.1 and the 5C.1 accessory beat."""
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    gift = _ctx(transcript="what should I get my brother for his birthday")
    assert ChatHandlersMixin._fork_followup_context(_me(), gift) == ""


def test_a_read_that_was_never_voiced_injects_nothing(monkeypatch):
    """Condition (1) on its own. A verdict for this frame exists and the turn IS a follow-up, but the
    narrator never delivered the read — a misrouted first turn, or a verdict it refused as malformed.
    Telling her "you already gave him this read" there is false, and would have her withhold a read
    she has not given."""
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    assert ChatHandlersMixin._fork_followup_context(_me(voiced_frame=None), _ctx()) == ""
    # ...and a read voiced for the PREVIOUS photo does not license a follow-up about this one.
    assert ChatHandlersMixin._fork_followup_context(_me(voiced_frame="OTHER"), _ctx()) == ""


def test_no_verdict_injects_nothing(monkeypatch):
    """Board #711: the flag is gone, the verdict condition is not. No verdict, nothing injected."""
    assert ChatHandlersMixin._fork_followup_context(_me(), {}) == ""


def test_no_verdict_injects_nothing(monkeypatch):
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    assert ChatHandlersMixin._fork_followup_context(_me(), {"verdict": None}) == ""
    assert ChatHandlersMixin._fork_followup_context(_me(), None) == ""


def test_read_for_another_photo_is_refused(monkeypatch):
    """Same guard as the rating narrator (#484 Q1). A read for the previous outfit must not answer a
    question about this one — and on a follow-up that would be invisible, because there is no level
    or fix in the reply to look wrong."""
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    assert ChatHandlersMixin._fork_followup_context(_me(frame_hash="NEW"), _ctx(frame_hash="OLD")) == ""


def test_malformed_verdict_degrades_to_todays_turn(monkeypatch):
    """A follow-up must not die on a bad artifact — it just stops carrying the read."""
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    assert ChatHandlersMixin._fork_followup_context(_me(), _ctx(verdict={"derived": {}})) == ""
    assert ChatHandlersMixin._fork_followup_context(_me(), _ctx(verdict="not a dict")) == ""


def test_follow_up_rule_forbids_inventing_and_offers_the_look():
    """The anti-confabulation core. If this text drifts, (d2) becomes 'give the model more material
    to be confident with', which is worse than the gap it closes."""
    assert "IF THE READ DOES NOT COVER WHAT HE ASKED" in FOLLOW_UP_RULE
    assert "offer another look" in FOLLOW_UP_RULE.lower()
    assert "do not reason your way to an answer" in FOLLOW_UP_RULE.lower()
    # ...and it must not turn the follow-up into a second rating turn.
    assert "Do NOT deliver it again" in FOLLOW_UP_RULE
    assert "do not re-rate" in FOLLOW_UP_RULE


def test_followup_framing_differs_from_the_rating_framing():
    """A follow-up is not a rating turn. CHOOSE_RULE tells her to lead with the level and voice one
    fix; doing that on beat 3 re-delivers a verdict he already heard."""
    from prompts.reasoner_advisor import CHOOSE_RULE

    assert FOLLOW_UP_RULE != CHOOSE_RULE
    assert "Voice ONE fix" not in FOLLOW_UP_RULE


def test_render_followup_context_is_empty_when_nothing_renders():
    assert render_followup_context(None) == ""
    assert render_followup_context({}) == ""


def test_both_chat_handlers_carry_the_read():
    """general_chat catches "why not?"; fashion_question catches "what about the shoes?". Both arms
    of fashion_question (closet-aware and not) have to carry it, or the injection is a coin flip on a
    keyword scan."""
    gc = inspect.getsource(ChatHandlersMixin._handle_general_chat)
    fq = inspect.getsource(ChatHandlersMixin._handle_fashion_question)
    assert "_fork_followup_context(coaching_ctx)" in gc
    assert "{_held_read}" in gc
    assert "_fork_followup_context(coaching_ctx)" in fq
    assert fq.count("{_held_read}") == 2  # needs_closet arm AND the plain arm


def test_injection_is_additive_not_a_rewrite():
    """Like 3A: the fork adds to the existing user message rather than replacing it, so a turn with
    no verdict is byte-for-byte today's turn."""
    src = inspect.getsource(ch)
    assert 'f"{_held_read}\\n"' in src or "{_held_read}" in src
    # the original instructions survive alongside it
    assert "Respond naturally and briefly (1 sentence max)." in src
    assert "Provide helpful, accurate fashion advice." in src
