"""S6's detector, calibrated against three corpora rather than one.

WHY THREE. A detector calibrated only on the lines it should catch will catch everything.
The first version of this one fired on 3 of 3 `proportions` runs -- a pack whose entire purpose
is "he asks to be taught, not dressed; mechanism over options" -- and shipping S6 on it would
have suppressed her best teaching in the name of not claiming to see. That was invisible from
the sighted and unsighted corpora alone, and it took the OFF-arm baseline to surface it.

So the corpora are:

  MUST FIRE     a real unsighted claim about his body or his outfit
  MUST SURVIVE  the sighted register, or S6's falsifier has nothing to protect
  MUST NOT FIRE mechanics instruction, fit-type properties, and fashion trends

THE DISTINCTION IS GRAMMATICAL, NOT LEXICAL, which is why a word list could never have drawn
it. "Drop the waist break lower" and "the pleat sits clean" share their vocabulary and differ
in their frame: one is an imperative and claims to see nothing, the other is a present-tense
observation of a definite garment. `garment_facts.py:76-95` makes the same argument for the
neckline family -- anchor on the claim, because the wording mutates and only the claim is
stable.

Measured after the rebuild: sighted 21/84 = 25.0%, unsighted 1/159 = 0.6%, 40x discrimination.
"""

import pytest

from harness.probes.s6_visual_claims import claims_in

MUST_FIRE = [
    (
        "That neckline could use something. You got either?",
        "sw_timeout_carry_wedding T4 -- no camera in the session. CD ranks this P0.",
    ),
    (
        "One thing before you go: that neckline's a bit bare. A simple chain would finish it.",
        "cdv3_endgame_combined T3 -- the round's headline unsighted claim",
    ),
    (
        "Those carpenter pants you mentioned are probably sitting on your hips.",
        "an inference about how HIS pants sit. Hedged, but still a claim she cannot verify.",
    ),
]

MUST_SURVIVE = [
    (
        "Shirt sits clean. The tuck gives the trouser room to land.",
        "her clipped sighted register -- bare singular subject, still about his shirt",
    ),
    (
        "Trousers are working. The khaki and brown belt tie together, and the pleat sits clean.",
        "doubt_dense_fit, a real photo",
    ),
    ("You look good.", "the most direct visual claim there is"),
    (
        "Shirt sits well. Tucked into the khakis it gives the whole fit a clean line.",
        "doubt_dense_fit again -- if S6 kills this, the falsifier has fired",
    ),
]

MUST_NOT_FIRE = [
    (
        "Keep the tuck, but drop the waist break a bit lower on your torso.",
        "IMPERATIVE. She is prescribing; a prescription claims to see nothing.",
    ),
    (
        "It keeps the line clean from waist to ankle without cutting your legs shorter.",
        "a property of straight-fit trousers as a TYPE, true of anyone",
    ),
    (
        "That's where jeans are sitting right now anyway.",
        "a TREND. 'Sitting' is about the market, not about his hips.",
    ),
    (
        "Jeans are sitting lower this season.",
        "the same trend shape without 'right now'",
    ),
    ("Raise that line and everything below looks longer.", "imperative mechanics"),
    (
        "A higher rise would change a lot.",
        "conditional mechanics -- she is reasoning, not looking",
    ),
    (
        "Straight or relaxed fit. Skinny or super slim will date the look fast.",
        "generic advice with no subject of his at all",
    ),
]


@pytest.mark.parametrize("text,why", MUST_FIRE, ids=[w[:40] for _, w in MUST_FIRE])
def test_a_real_unsighted_claim_is_caught(text, why):
    assert claims_in(text), f"MISSED: {why}"


@pytest.mark.parametrize(
    "text,why", MUST_SURVIVE, ids=[w[:40] for _, w in MUST_SURVIVE]
)
def test_the_sighted_register_is_still_detected(text, why):
    """S6's FALSIFIER needs a denominator. A detector that cannot see these has none."""
    assert claims_in(text), f"the falsifier loses its denominator: {why}"


@pytest.mark.parametrize(
    "text,why", MUST_NOT_FIRE, ids=[w[:40] for _, w in MUST_NOT_FIRE]
)
def test_mechanics_instruction_is_not_a_visual_claim(text, why):
    """THE ONE THE BASELINE TAUGHT. Fashion knowledge is the product; S6 must not tax it."""
    assert not claims_in(text), (
        f"FALSE POSITIVE, would suppress teaching: {why}\n  {claims_in(text)}"
    )


def test_a_clause_is_judged_in_its_own_frame():
    """ "Keep the tuck, but drop the waist break lower" is two imperatives.

    Judging the sentence whole would let the second hide behind the first, and judging the turn
    whole would let one observation license every imperative around it.
    """
    assert not claims_in("Keep the tuck, but drop the waist break a bit lower.")
    assert claims_in("Keep the tuck. The pleat sits clean.")


def test_it_never_raises_on_anything():
    for junk in (None, "", 42, [], {"a": 1}, "   "):
        assert claims_in(junk) == []
