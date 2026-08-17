"""Purchase-regret framing must reach the knowledge layer, not small_talk.

A cashmere-pilling question phrased as a complaint routed to small_talk, and because
small_talk is not in `_KNOWLEDGE_INTENTS` the selector's gate returned before scoring —
knowledge did not rank badly, it never ran. Measured 2026-08-18: 6 of 6 purchase-regret
phrasings misrouted while 4 of 4 explicitly-interrogative controls on the same topic
routed correctly.

The routing itself is decided by gpt-4o-mini, so the behavioural check is a live one and
is recorded in the commit rather than run here. What this file pins is everything that
CAN be asserted deterministically:

  1. The counter-rule and its guard are still in the classification prompt. Deleting or
     rewording them away is the realistic regression, and it would be silent.
  2. None of these phrasings are handled by the regex fast path. That was verified when
     the fix was scoped, and it is what makes a prompt rule the correct instrument. A
     future regex over bought/paid/spent would fire on "I bought a house" and on live
     shopping turns, so this test also exists to make that a deliberate choice rather
     than an accident.
"""

import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from controller.intent_classifier import _try_regex_fast_path, classify_intents
from services.fashion.knowledge_selector import _KNOWLEDGE_INTENTS

# The exact phrasings measured as misrouting before the fix.
REGRET_PHRASINGS = [
    "did I get ripped off",
    "I think this shirt is cheap quality",
    "was this jacket worth what I paid",
    "I keep buying stuff that falls apart",
    "this wool feels scratchy, is something wrong with it",
    "I spent $200 on this and it looks terrible after one wash",
]

# A purchase with no problem in it is genuinely small talk. These guard the other
# direction — the rule must not swallow ordinary conversation.
POSITIVE_PURCHASE_PHRASINGS = [
    "just bought a new coat",
    "I love this jacket I got",
    "I bought a house last week",
]


def _classifier_prompt_source() -> str:
    return inspect.getsource(classify_intents)


def test_purchase_regret_rule_is_present_in_the_prompt():
    """The rule is the entire fix. If it is edited away, routing silently regresses."""
    src = _classifier_prompt_source()
    assert "PURCHASE REGRET IS A QUESTION, NOT VENTING" in src, (
        "the purchase-regret counter-rule is gone from the classification prompt; "
        "complaint-framed garment questions will route to small_talk and skip knowledge entirely"
    )


def test_purchase_regret_rule_keeps_its_problem_requirement():
    """Without the guard the rule over-fires and eats ordinary purchase small talk."""
    src = _classifier_prompt_source()
    assert "REQUIRES A PROBLEM" in src, (
        "the purchase-regret rule lost its problem requirement; 'just bought a new coat' "
        "and other complaint-free purchase reports will be pulled into fashion_question"
    )


def test_emotion_wins_rule_still_present():
    """The counter-rule is scoped against this one. If EMOTION WINS is removed the pair
    no longer reads as a pair, and event-framed emotion has no rule routing it."""
    src = _classifier_prompt_source()
    assert "EMOTION WINS OVER IMPLICIT OCCASION" in src


@pytest.mark.parametrize("text", REGRET_PHRASINGS + POSITIVE_PURCHASE_PHRASINGS)
def test_purchase_phrasings_are_not_handled_by_regex(text):
    """This is a prompt fix, and it has to stay one.

    A regex over bought/paid/spent/worth cannot work here: the fast path has no topic
    context, so it cannot tell "I bought a cashmere sweater and it pills" from "I bought
    a house", and it would also fire mid-shopping-flow. If someone later adds such a
    pattern this test fails and forces the tradeoff to be argued explicitly.
    """
    assert _try_regex_fast_path(text) is None, (
        f"{text!r} is now matched by the regex fast path, which bypasses the "
        f"classification prompt where the purchase-regret rule lives"
    )


def test_small_talk_is_not_a_knowledge_intent():
    """Why the misroute was total rather than partial.

    `select_knowledge` gates on `_primary_intent` being in this set and returns an empty
    list otherwise, so a small_talk classification skips selection entirely — the entry
    that answers the question is never scored, let alone ranked.
    """
    assert "small_talk" not in _KNOWLEDGE_INTENTS
    assert "fashion_question" in _KNOWLEDGE_INTENTS
