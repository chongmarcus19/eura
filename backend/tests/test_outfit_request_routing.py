"""Outfit creation has a first-class route and retains fashion knowledge.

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
        "put together one outfit for going out",
        "build me one outfit for dinner",
    ],
)
def test_outfit_requests_take_the_create_outfit_fast_path(utterance):
    hits = intent_classifier._try_regex_fast_path(utterance)
    assert hits, f"{utterance!r} fell through to the LLM"
    assert hits[0]["intent"] == "create_outfit", f"{utterance!r} -> {hits[0]['intent']}"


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
    assert intent != "create_outfit", f"{utterance!r} was captured by the build-me-an-outfit pattern"


def test_the_classifier_prompt_no_longer_routes_outfit_creation_to_unclear():
    """The instruction itself was the defect — assert it is gone, not just that behaviour changed."""
    source = inspect.getsource(intent_classifier)
    assert "route to unclear so the handler can redirect" not in source
    assert "BUILD-ME-AN-OUTFIT IS FIRST-CLASS" in source
    assert "-> create_outfit" in source


# ---------------------------------------------------------------------------
# Knowledge gating
# ---------------------------------------------------------------------------


def test_a_live_shop_turn_is_knowledge_eligible():
    """`shop_for_item` is the turn the fashion knowledge layer exists for."""
    assert "shop_for_item" in _KNOWLEDGE_INTENTS


def test_fashion_question_is_knowledge_eligible():
    """The routing fix above is only worth anything because of this."""
    assert "fashion_question" in _KNOWLEDGE_INTENTS


def test_create_outfit_is_knowledge_eligible():
    assert "create_outfit" in _KNOWLEDGE_INTENTS


@pytest.mark.parametrize("utterance", ["another option", "more casual", "swap the shoes"])
def test_generation_followups_route_back_to_create_outfit(utterance):
    hits = intent_classifier._try_regex_fast_path(utterance, current_flow="generation")
    assert hits and hits[0]["intent"] == "create_outfit"


def test_generation_followup_does_not_hijack_idle_turn():
    hits = intent_classifier._try_regex_fast_path("another option", current_flow="idle")
    assert not hits or hits[0]["intent"] != "create_outfit"


def test_create_outfit_flag_rolls_back_to_fashion_question(monkeypatch):
    import utils.config as cfg

    monkeypatch.setattr(cfg, "EURA_CREATE_OUTFIT_ENABLED", False)
    hits = intent_classifier._try_regex_fast_path("make me an outfit")
    assert hits and hits[0]["intent"] == "fashion_question"


def test_unclear_is_still_not_knowledge_eligible():
    """The gate keeps its job — the fix is to stop LABELLING these turns unclear."""
    assert "unclear" not in _KNOWLEDGE_INTENTS
    assert "general_chat" not in _KNOWLEDGE_INTENTS


# ---------------------------------------------------------------------------
# Scope: she dresses people for whatever they are about to do
# ---------------------------------------------------------------------------
#
# Device session 2026-08-31:
#
#   user: "I'm about to go to the gym."
#   eura: "Gym outfit's a bit outside my lane. I'm all about what you wear after."
#
# Nobody authored that. There is no gym / athletic / activewear scope rule in the coaching prompt,
# the persona, the knowledge corpus or any doc — and the documented product decision is the
# opposite: docs/fashion_knowledge/archetypes.md has an authored "Athleisure / Elevated Gym"
# archetype, and the original fashion-analysis spec said "GYM requests MUST have sporty vibes, low
# formality", which is a requirement that they be SERVED.
#
# She improvised it, in the exact register of the one canned deflection that does live in the code
# (chat_handlers' off-topic list, whose second line is "That's a bit outside my lane! I'm all about
# style") — seeded by a prompt that authorised "one short redirect" for off-topic without ever
# saying what off-topic means.


def _prompt_source() -> str:
    """The coaching prompt as one line. These are wrapped prose strings, so a phrase that reads
    contiguously to a human spans a newline plus indentation in the source."""
    import re

    from prompts import eura_coaching_system as coaching

    return re.sub(r"\s+", " ", inspect.getsource(coaching))


def test_off_topic_is_defined_not_enumerated():
    """A LIST would just re-fence at a wider radius — the next refusal is a costume party.

    The definition is the fix; the examples are illustrative and the prompt has to say so.
    """
    src = _prompt_source()
    assert "OFF-TOPIC MEANS NOT ABOUT GETTING DRESSED OR HOW SOMEONE LOOKS" in src
    assert "If a person puts clothes on to do it, it is yours" in src
    assert "You may not decline them." in src


def test_the_gym_refusal_is_named_so_it_cannot_be_reintroduced():
    """Naming the actual shipped line is what stops it coming back as a plausible improvisation."""
    src = _prompt_source()
    assert "gym outfit's a bit outside my lane" in src
    assert "there is no such lane" in src


def test_a_half_sentence_gets_answered_not_bounced():
    """The rule already existed ("treat it as 'I don't know' and keep going") and she broke it
    twice in one session. An abstract instruction was not binding; the example is."""
    src = _prompt_source()
    assert "Sounds like the message got cut off" in src, "the wrong answer must be shown as wrong"
    assert "Answer what you DID get" in src


def test_the_knowledge_conditions_do_not_read_as_a_scope_fence():
    from prompts import fashion_reasoning

    src = inspect.getsource(fashion_reasoning)
    assert "Applies when:" not in src, "the old wording read as a limit on the turn"
    assert "not a limit on what you cover" in src
