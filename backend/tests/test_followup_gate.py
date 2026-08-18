"""The held read reaches FOLLOW-UP turns only (board #3 item 1, CD's rulings at board #17).

(d2)/#478 injected the held reasoner read into every general-chat and fashion-question turn once a
photo had landed, because the gate asked only "does a verdict exist". The verdict is session-lived
and frames stopped ageing, so that is EVERY such turn for the rest of the session. CD's smoke caught
the full structured outfit analysis — plus "You ALREADY gave him this read" — landing on "what should
I get my brother for his birthday".

Two conditions now. (1) she actually voiced the read for THIS photo, which also closes a separate
defect: FOLLOW_UP_RULE's opening sentence is FALSE on a turn where nothing was delivered. (2) the
turn continues from it, by naming something she assessed or by being a subject-free reply adjacent
to the read.

The positive cases below are CD's actual smoke transcript (board #12), not invented ones.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import is_anaphoric_followup, read_tokens, references_read

# The outfit from CD's T1: white sneakers at a client dinner, olive flannel.
_VERDICT = {
    "perception": {
        "garments": [
            {"role": "shoes", "description": "white leather sneakers", "colors": ["white"]},
            {"role": "top", "description": "olive flannel shirt", "colors": ["olive"]},
        ]
    }
}


def _continues(text: str, *, adjacent: bool = False) -> bool:
    """The gate's condition (2), as chat_handlers composes it."""
    return references_read(text, _VERDICT) or (adjacent and is_anaphoric_followup(text))


# --- CD's smoke transcript, the cases that decided the design ------------------------------


def test_smoke_t2_pushback_on_the_suggestion_continues():
    assert _continues("why not, I think the sneakers are fine for this", adjacent=True)


def test_smoke_t3_unrelated_question_does_not_continue():
    """THE OVER-FIRE. Non-adjacent AND naming nothing in the read — and it must not fire even when
    adjacent, because the read cannot answer it."""
    gift = "what should I get my brother for his birthday"
    assert not _continues(gift)
    assert not _continues(gift, adjacent=True)


def test_smoke_t4_returning_to_the_outfit_continues():
    assert _continues("going back to the dinner outfit, convince me the sneakers are wrong")


# --- the fixtures agreed at board id 4 ----------------------------------------------------


def test_bare_why_not_continues_only_next_to_the_read():
    """The case no word list can reach, and the reason adjacency is paired with it: the same string
    three turns into an unrelated tangent is not about the outfit."""
    assert _continues("why not?", adjacent=True)
    assert not _continues("why not?", adjacent=False)


def test_what_about_the_shoes_continues_at_any_distance():
    """Content beats proximity (CD's ruling A). Five turns later it is still a follow-up."""
    assert _continues("what about the shoes?", adjacent=False)


def test_is_the_colour_okay_continues():
    """Names no garment and is not anaphoric — it names an AXIS the read judges on. Sourced from the
    reasoner's Mechanic literal, so this is not a clothing vocabulary creeping back in."""
    assert _continues("is the colour okay", adjacent=False)


def test_whats_for_dinner_does_not_continue():
    assert not _continues("what's for dinner", adjacent=True)


def test_topic_change_then_a_return_to_the_outfit():
    """The sequence, end to end: the tangent goes silent and the return fires."""
    assert not _continues("my brother is getting married in June and I need a gift", adjacent=True)
    assert _continues("anyway — do the sneakers really not work?")


# --- description matching (CD's ruling B: role PLUS description words) ---------------------


def test_description_words_count_not_just_role():
    """Role-only would miss "the flannel", which is a real follow-up. CD ruled description words in."""
    assert _continues("what about the flannel?")
    assert _continues("the olive one works though")
    assert "flannel" in read_tokens(_VERDICT) and "olive" in read_tokens(_VERDICT)


def test_generic_words_are_not_references():
    """`outfit`, `fit`-as-noun-of-clothing, `look`, `nice` appear in descriptions and mean nothing
    about whether he is continuing. Without the stoplist every turn would reference the read."""
    tokens = read_tokens(_VERDICT)
    for w in ("outfit", "look", "nice", "the", "one"):
        assert w not in tokens


def test_matching_is_whole_word_not_substring():
    """ "tee" must not fire on "between", "top" must not fire on "stopped" — the naive `in` check that
    would make this the coin flip test_d2_followup_verdict.py:109 warned about."""
    v = {"perception": {"garments": [{"role": "top", "description": "black tee"}]}}
    assert not references_read("stopped between the two", v)
    assert references_read("the tee though", v)


# --- degradation --------------------------------------------------------------------------


def test_a_verdict_with_no_perception_falls_back_to_the_anaphoric_half():
    """An artifact carrying no garments yields no tokens, so references_read is False and the
    anaphoric half decides. It must not raise and must not fire on an unrelated turn."""
    for empty in (None, {}, {"perception": None}, {"perception": {"garments": "not a list"}}):
        assert read_tokens(empty) == frozenset()
        assert references_read("what about the shoes?", empty) is False
        assert is_anaphoric_followup("why not?") is True


def test_a_long_sentence_that_merely_opens_like_a_continuation_is_not_one():
    assert not is_anaphoric_followup("why not just buy a whole new wardrobe for my brother's wedding in June, honestly")


# --- the gate is wired, and both conditions are present -----------------------------------


def test_both_conditions_are_in_the_gate():
    import inspect

    from controller.handlers.chat_handlers import ChatHandlersMixin

    src = inspect.getsource(ChatHandlersMixin._fork_followup_context)
    assert "read_voiced_frame" in src, "condition (1) missing: the read-was-voiced check"
    assert "references_read" in src and "is_anaphoric_followup" in src, "condition (2) missing"
    assert "adjacent" in src, "the anaphoric half must be paired with adjacency"


def test_the_narrator_stamps_the_mark_the_gate_reads():
    """The two halves live in different files; if the stamp is renamed the gate silently stops
    firing and every follow-up loses its read. Asserted so that cannot happen quietly."""
    import inspect

    from controller.handlers import rating_handlers

    assert 'in_session_state["read_voiced_frame"]' in inspect.getsource(rating_handlers)
    assert 'in_session_state["read_voiced_turn"]' in inspect.getsource(rating_handlers)
