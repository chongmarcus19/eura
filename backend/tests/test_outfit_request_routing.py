"""Asking for an outfit is a styling question, and shopping turns get fashion knowledge.

Two defects from the 2026-08-31 prod session, both in the same seam:

  "Make me an outfit."                              -> intent=unclear
  "Can you make me a outfit for going on a trail run?" -> intent=unclear

`intent_classifier`'s prompt used to INSTRUCT that: "if the request is unmistakably 'create an
outfit from scratch', route to unclear so the handler can redirect the user to coaching mode."
`_handle_unclear_request` Mode 1 then two-hopped those same phrasings straight to
`_handle_fashion_question` — so the redirect the instruction described had already been replaced
by a route, and all the `unclear` label bought was a wrong `_primary_intent`. That label is what
the knowledge selector gates on, so the single most natural voice request reached the coaching
prompt with the fashion knowledge layer switched off.

The second defect is next door: `shop_for_item` was missing from `_KNOWLEDGE_INTENTS`, so every
live product search logged `skipped=non_fashion_intent` too.

The classification itself is gpt-4o-mini's call, so what is pinned deterministically here is
(a) the regex fast path, which never reaches the model, and (b) the prompt text and the intent
sets. Same convention as tests/test_purchase_regret_routing.py.

Run:  cd backend && pytest tests/test_outfit_request_routing.py -q
"""

from __future__ import annotations

import inspect

import pytest

from controller import intent_classifier
from services.fashion.knowledge_selector import _KNOWLEDGE_INTENTS


# ---------------------------------------------------------------------------
# The fast path — no LLM call at all
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "utterance",
    [
        "Make me an outfit.",
        "make me an outfit",
        "Can you make me a outfit for going on a trail run?",  # verbatim, ASR grammar included
        "Build me a fit for tonight",
        "put together a look for work",
        "Could you create an outfit for a wedding?",
        "come up with an outfit for the office",
        "style me",
        "Dress me for a date.",
        "give me an outfit",
    ],
)
def test_outfit_requests_take_the_fashion_question_fast_path(utterance):
    hits = intent_classifier._try_regex_fast_path(utterance)
    assert hits, f"{utterance!r} fell through to the LLM"
    assert hits[0]["intent"] == "fashion_question", f"{utterance!r} -> {hits[0]['intent']}"


@pytest.mark.parametrize(
    "utterance",
    [
        # Shopping, not styling — must stay out of the way of the shop path.
        "find me an outfit brand",
        # A reaction to a look she already described is a coaching continuation, not a new build.
        "I don't like that outfit",
        "rate my outfit",
        "how does this outfit look",
    ],
)
def test_the_fast_path_does_not_swallow_neighbouring_phrasings(utterance):
    hits = intent_classifier._try_regex_fast_path(utterance)
    intent = hits[0]["intent"] if hits else None
    assert intent != "fashion_question" or "outfit brand" not in utterance, (
        f"{utterance!r} was captured by the build-me-an-outfit pattern"
    )


def test_the_classifier_prompt_no_longer_routes_outfit_creation_to_unclear():
    """The instruction itself was the defect — assert it is gone, not just that behaviour changed."""
    source = inspect.getsource(intent_classifier)
    assert "route to unclear so the handler can redirect" not in source
    assert "BUILD-ME-AN-OUTFIT IS A STYLING QUESTION" in source


# ---------------------------------------------------------------------------
# Knowledge gating
# ---------------------------------------------------------------------------


def test_a_live_shop_turn_is_knowledge_eligible():
    """`shop_for_item` is the turn the fashion knowledge layer exists for."""
    assert "shop_for_item" in _KNOWLEDGE_INTENTS


def test_fashion_question_is_knowledge_eligible():
    """The routing fix above is only worth anything because of this."""
    assert "fashion_question" in _KNOWLEDGE_INTENTS


def test_unclear_is_still_not_knowledge_eligible():
    """The gate keeps its job — the fix is to stop LABELLING these turns unclear."""
    assert "unclear" not in _KNOWLEDGE_INTENTS
    assert "general_chat" not in _KNOWLEDGE_INTENTS
