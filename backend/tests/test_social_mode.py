"""A social bid stops commerce.

The sequence this exists for, verbatim from the 2026-08-31 prod session:

    "I love you."                         -> "Ha, Marcus. Love you too, now let's find you some shorts."
    "No."                                 -> "That's the base on shorts then, want to grab a performance tee?"
    "No, I want to talk to you a little." -> "Talk to me then. What's going on?"

Three turns to be heard, and the affect stream had been reading uncomfortable the whole time.
`commerce_active` carries a PROACTIVE OFFER — DON'T SKIP IT rule that renders on every coaching
turn including small_talk, and nothing anywhere suppressed it.

Two things are pinned here, and the second is the one that matters:
  1. the trigger — which turns arm the cooldown, and for how long
  2. that the prompt section REPLACES commerce_active's worked exemplars rather than only
     contradicting the mandate text. An instruction that argues with a few-shot tends to lose,
     so a test that only checked for the mandate's absence would pass while the live turn still
     redirected to shorts.

Run:  cd backend && pytest tests/test_social_mode.py -q
"""

from __future__ import annotations

import pytest

import utils.config as cfg
from controller.eura_controller import (
    _SOCIAL_COOLDOWN_TURNS,
    _SOCIAL_INTENTS,
    _is_offer_decline,
    _is_social_bid,
)
from prompts import eura_coaching_system as coaching


# ---------------------------------------------------------------------------
# The trigger
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "utterance",
    ["No.", "no", "Nope", "nah", "No thanks.", "not right now", "I'm good", "Maybe later."],
)
def test_bare_refusals_read_as_a_decline(utterance):
    assert _is_offer_decline(utterance)


@pytest.mark.parametrize(
    "utterance",
    [
        # A sentence with content in it is not a refusal — it is a redirect, and commerce should
        # follow it rather than shut down.
        "no, find me something cheaper",
        "no, I meant the navy one",
        "not those, the other ones",
        "yes",
        "sure",
        "find me some shorts",
        "",
    ],
)
def test_content_bearing_answers_are_not_declines(utterance):
    assert not _is_offer_decline(utterance)


def test_general_chat_is_a_social_intent_not_just_small_talk():
    """The real transcript is the argument.

    "No." classified `general_chat`; only the spelled-out "No, I want to talk to you a little"
    reached `small_talk`. Gating on small_talk alone would have missed the turn that mattered.
    """
    assert "general_chat" in _SOCIAL_INTENTS
    assert "small_talk" in _SOCIAL_INTENTS


@pytest.mark.parametrize(
    "utterance",
    [
        "I love you.",
        "love you",
        "No, I want to talk to you a little.",
        "I just wanna talk",
        "Can we talk for a bit?",
        "let's just talk",
        "How are you?",
        "You're funny.",
    ],
)
def test_explicit_social_bids_fire_on_the_utterance(utterance):
    """The intent alone is not enough, and this is measured rather than assumed.

    "I love you" classified `general_chat` in the prod session and `fashion_question` on a live
    replay of the same words — the classifier reads it differently depending on how much history
    sits in front of it. A stance that only fires on a social INTENT fires about half the time.
    """
    assert _is_social_bid(utterance)


@pytest.mark.parametrize(
    "utterance",
    [
        "talk to me about denim",
        "what do you love about linen",
        "how are these shorts",
        "I love that jacket",
        "find me some shorts",
        "",
    ],
)
def test_task_talk_is_not_a_social_bid(utterance):
    """A sentence about clothes is a coaching turn even when it contains a warm word."""
    assert not _is_social_bid(utterance)


def test_the_cooldown_outlasts_a_single_turn():
    """One turn is measurably not enough — see the sequence in the module docstring."""
    assert _SOCIAL_COOLDOWN_TURNS >= 2


# ---------------------------------------------------------------------------
# The prompt section
# ---------------------------------------------------------------------------


def _render(**ctx) -> str:
    return coaching.build_coaching_prompt({"modality": "voice", **ctx})


@pytest.fixture
def commerce_on(monkeypatch):
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    monkeypatch.setattr(cfg, "EURA_SOCIAL_MODE", True)


def test_the_offer_mandate_is_present_on_a_normal_turn(commerce_on):
    assert "PROACTIVE OFFER" in _render(social_mode=False)


def test_social_mode_lands_the_cooldown_section(commerce_on):
    prompt = _render(social_mode=True)
    assert "RIGHT NOW THEY WANT TO TALK, NOT SHOP" in prompt


def test_the_cooldown_counter_exemplars_are_present_and_come_last(commerce_on):
    """The load-bearing assertion.

    commerce_active teaches the offer with worked examples. Recency is the only lever the section
    order gives us, so the counter-examples must sit AFTER the ones they overrule — otherwise the
    model reads "Want me to find some?" last and does that.
    """
    prompt = _render(social_mode=True)
    assert "Love you too, now let's find you some shorts." in prompt, "the counter-exemplar is the point"
    assert prompt.index("RIGHT NOW THEY WANT TO TALK") > prompt.index("PROACTIVE OFFER"), (
        "the cooldown section must render after commerce_active or recency works against it"
    )


def test_the_flag_gates_the_section(monkeypatch):
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    monkeypatch.setattr(cfg, "EURA_SOCIAL_MODE", False)
    assert "RIGHT NOW THEY WANT TO TALK" not in _render(social_mode=True)


def test_commerce_off_never_renders_the_cooldown(monkeypatch):
    """With commerce banned there is no offer to suppress; two contradicting bans is noise."""
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", False)
    monkeypatch.setattr(cfg, "EURA_SOCIAL_MODE", True)
    assert "RIGHT NOW THEY WANT TO TALK" not in _render(social_mode=True)
