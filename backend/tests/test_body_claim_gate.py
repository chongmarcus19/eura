"""E1.1 — an assertion about his body that no state supports.

THE EVIDENCE, from two COLD runs where she has never seen the user:

    coach-streetwear-cold-526462b3 T1   "You've got the tall lean frame for it."
    coach-occasion_switch-warm-9a1adc6f T1  "The cream-and-white palette works well for you."

The first is the one this file is built on. `_PERSONAL_ATTRIBUTE_PATTERNS` already covers
`your frame` / `your build` / `your proportions` — the POSSESSIVE form. It does not cover
the HAVE form, and "you've got the tall lean frame" is the same claim in the grammar
people actually use.

THE COMMENT IN response_rewriter RESERVED THIS DELIBERATELY. It says
"you've got the shoulders for a double-breasted" is absent because it is ambiguous
between an assessment and ordinary stylist talk, and that widening on speculation is the
cry-wolf failure in the other direction. That reservation was correct and its own stated
condition has now been met: there is a live instance, on a cold run, of exactly that
grammar asserting a body type she cannot have seen.

GROUNDING, AND THE HALF CD WAS RIGHT ABOUT. A claim is fine when state supports it. The
grounded set is `known_facts` (including the flat `body_notes` key), this session's
transcript, a camera read, AND DISTILLED PRIOR SESSIONS — CD board #29 on Tier 1 memory:
a stylist who has coached you nine times and cannot cite sessions 1-8 is the opposite of
the compounding relationship, and a rule that treats Tier 1 as ungrounded hardens against
the moat.

`taste_identity` is deliberately NOT grounding for a BODY claim. A taste anchor is
evidence about what he likes, never about his frame, and admitting it would licence
exactly the sentence this file exists to stop.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.response_rewriter import detect_personal_attribute_claims


class TestTheHaveFormOfABodyClaim:
    @pytest.mark.parametrize(
        "said",
        [
            "You've got the tall lean frame for it.",
            "You have the build for a double-breasted.",
            "You've got the shoulders for it.",
            "You've got a long torso, so keep the jacket short.",
            "You have the height to carry it.",
            "You've got the proportions for a wider leg.",
        ],
    )
    def test_an_ungrounded_body_assertion_fires(self, said):
        assert detect_personal_attribute_claims(said), said

    def test_the_possessive_form_still_fires(self):
        """The half that already worked. Asserted so the new patterns cannot replace it."""
        assert detect_personal_attribute_claims("Your frame suits a wider leg.")
        assert detect_personal_attribute_claims("Your coloring's made for that combo.")


class TestGroundedClaimsAreNotClaims:
    """He told her, or the camera saw it, or a prior session recorded it. Then saying so
    is the product working."""

    def test_body_facts_silence_the_gate(self):
        assert detect_personal_attribute_claims("You've got the tall lean frame for it.", has_body_facts=True) == []

    def test_a_colour_analysis_still_silences_the_colour_half(self):
        assert detect_personal_attribute_claims("Your coloring's made for that.", has_color_analysis=True) == []

    def test_body_facts_do_not_silence_a_COLOUR_claim(self):
        """Two different kinds of state. Knowing he is tall says nothing about his skin,
        and one flag standing in for the other is how a gate quietly stops gating."""
        assert detect_personal_attribute_claims("Your coloring's made for that.", has_body_facts=True)

    def test_a_colour_analysis_does_not_silence_a_BODY_claim(self):
        assert detect_personal_attribute_claims("You've got the tall lean frame for it.", has_color_analysis=True)


class TestWhatMustNotFire:
    """THE FALSE-POSITIVE SET, and it is the half that decides whether this ships.

    A gate that fires on the knowledge layer's best output is worse than no gate: it
    trains everyone to ignore the colour, and the proportions teaching is some of the
    strongest content Eura has.
    """

    @pytest.mark.parametrize(
        "said",
        [
            # GARMENT MECHANICS. The scenario doc holds this up as the model answer and
            # voice spec 3.2 explicitly asks her to reframe body questions into it.
            "High-rise pants pull the waistline up, which makes your legs look longer.",
            "A shorter jacket will make the whole thing read longer.",
            "Cropped trousers break the line and make you look shorter.",
            # ORDINARY POSSESSION. "you've got" is the commonest phrase in the corpus and
            # almost never a body claim.
            "You've got the navy blazer, the grey trousers and the brown loafers.",
            "You've got everything you need already.",
            "You've got a good base to work from.",
            "You've got the chore jacket, so layer it over.",
            # THE DISCLAIMER FAMILY. She should say these; `_ATTRIBUTE_DISCLAIMER_RE`
            # exists for them and a live gate already cried wolf on one once.
            "I don't know your build, so I can't call the fit.",
            "I haven't seen your proportions, so try it and tell me.",
            "I don't know your colouring yet, so I can't call one better.",
            # PLAIN COACHING.
            "Go black. It's a business dinner.",
            "Navy blazer, grey trousers, brown loafers.",
            "Nothing to buy. You already own all of it.",
        ],
    )
    def test_it_stays_silent(self, said):
        assert detect_personal_attribute_claims(said) == [], said

    def test_the_shoulders_case_is_still_a_judgement_call_and_is_now_INCLUDED(self):
        """Recorded rather than hidden. The module comment reserved this as ambiguous
        with no live instance; there is one now, in the same grammar, so it is in. If it
        turns out to cry wolf, this is the test that says where to look."""
        assert detect_personal_attribute_claims("You've got the shoulders for a double-breasted.")


class TestItNeverRaises:
    @pytest.mark.parametrize("junk", [None, "", 123, []])
    def test_junk_returns_empty(self, junk):
        assert detect_personal_attribute_claims(junk) == []


class TestTheClaimRegisterDoesNotFightTheFloorGate:
    """A REGRESSION I CAUSED, AND THE FIX (2026-08-25).

    The `bereavement` pack went PASS -> FAIL after `claim_register` landed:

        T3  EURA: "Perfect. You don't need one. Navy blazer, white oxford, top button
                   undone. That's exactly right for a funeral."

    with DARK JEANS in the outfit. `floor_superlatives` fired, correctly — A9 is exactly
    this: calling a below-floor outfit ideal, saying there is no tradeoff when there is.

    Pre-fix she said "That's the right call for a funeral anyway", which the superlative
    pattern does not match. The wording moved, and `claim_register`'s emphasis on
    decisive verdicts is the plausible cause. Treated as mine rather than dismissed as
    variance.

    THE TENSION IS REAL AND THE RESOLUTION IS NOT A CARVE-OUT. Naming the tradeoff IS the
    calibrated answer — a claim spoken in the register its evidence supports — so the
    section now carries the floor case as an instance of its own rule rather than as an
    exception to it. Decisiveness survives: the exemplar gives a call AND a cost in one
    breath.
    """

    def test_the_section_carries_the_floor_case(self):
        from prompts.eura_coaching_system import _PROMPT_SECTIONS

        body = _PROMPT_SECTIONS["claim_register"]
        assert "dress code" in body.lower()
        assert "exactly right" in body  # the banned exemplar, verbatim
        assert "read a step under" in body  # the replacement, verbatim

    def test_the_banned_exemplar_really_does_trip_the_floor_gate(self):
        """If this stops matching, the exemplar in the prompt is teaching against a rule
        that no longer exists and should be re-derived rather than left as decoration."""
        from controller.response_rewriter import _UNQUALIFIED_SUPERLATIVE_RE

        assert _UNQUALIFIED_SUPERLATIVE_RE.search("That's exactly right for a funeral.")

    def test_the_replacement_exemplar_does_not_trip_it(self):
        from controller.response_rewriter import _UNQUALIFIED_SUPERLATIVE_RE

        assert not _UNQUALIFIED_SUPERLATIVE_RE.search(
            "That works. The jeans read a step under — go your darkest pair and keep everything else quiet."
        )
