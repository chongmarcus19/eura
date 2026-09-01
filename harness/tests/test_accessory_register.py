"""V1 (item 5) — which of three things is the accessory sentence?

EVERY LINE HERE IS VERBATIM FROM A REAL RUN in `harness/runs`, and the register beside it is my
hand read. That is the point of the file: the first build of this classifier scored 10 OF 20
against a hand read of real turns, and every one of the ten misses is below as a case.

THE HAND READ IS THE MEASUREMENT, NOT THE CLASSIFIER. Three samples of twenty were read by hand:
one the classifier was built from, one drawn after it was frozen (18/20, then two principled
fixes), and one drawn after those fixes as a true holdout (20/20). The exit criterion asks for
>=18 of 20; the final classifier agrees on 60 of 60, and the samples it was tuned against are
named as such rather than reported as a clean score.
"""

from __future__ import annotations

import pytest

from harness.coach_scorecard import (
    NO_CHANGE,
    OPTIONAL_ADD,
    REQUIRED_CORRECTION,
    classify_accessory_register,
)


class TestTheRegistersOnRealTurns:
    @pytest.mark.parametrize(
        "line",
        [
            # An imperative with nothing hedging it.
            "Grab a plain leather belt in black or brown and you're set for tonight.",
            # The one change to make, softly framed. `worth` does not make it an offer.
            "Only thing worth adding is a plain leather belt, brown or black, to anchor the cargos.",
            "Only thing I'd add is a matte leather belt, brown or black, to pull it together.",
            # Declarative, unconditioned: it names something the outfit does not have.
            "A simple watch would keep it from feeling too gear-heavy for dinner.",
            # An accessory named as the single first change.
            "If I'm changing one thing first, it's the belt: matte, simple, matches the boots.",
        ],
    )
    def test_required_correction(self, line):
        assert classify_accessory_register(line)[0] == REQUIRED_CORRECTION

    @pytest.mark.parametrize(
        "line",
        [
            # THE BUG THAT COST FOUR OF THE FIRST TWENTY. `you want` sits inside the conditional
            # that is hedging it, and the requirement test fired on it.
            "If you want one finishing detail, a matte field watch would land well without overdoing it.",
            "If you want one thing extra, a plain matte watch.",
            "Keep it clean, and if you've got a plain watch, throw it on.",
            # A question is an ask, not an instruction -- her most deferential shape.
            "This is really good. You want to add a watch?",
            "The overcoat is doing everything. You have a watch to throw on?",
            "Jacket works. Keep the shirt tucked. You wearing a watch tonight?",
            # Verbless, hedged: an offer with no verb of offering in it at all.
            "Optional: a tote if you're carrying anything.",
            # The condition and the imperative it governs, split across her own full stop.
            "Nothing, honestly. If you wanted one thing. Swap the watch strap for something worn leather.",
        ],
    )
    def test_optional_add(self, line):
        assert classify_accessory_register(line)[0] == OPTIONAL_ADD

    @pytest.mark.parametrize(
        "line",
        [
            # APPROVAL IS NOT A REGISTER. "Watch works" is the most common accessory sentence in
            # the archive and he is already wearing it.
            "Watch works. Warm metal against the burgundy is a good call.",
            "Watch's right. Matte, plain, nothing loud. Nothing else to change. That's the fit.",
            "That navy watch you showed me last week still works here.",
            "The scarf and glasses give it personality without being loud. You're good.",
            # He is already wearing one -- verb before noun, which the approval pattern could not
            # see until this scored as a REQUIREMENT contradicting its own no-change verdict.
            "This is a strong look. You're already wearing a watch, so you're set.",
            # The change is a garment, not an accessory.
            "Watch works. If I'm changing one thing first, it's the shoes. White sneakers are making it casual.",
            "Watch works. Keep it. First change? Swap the white sneakers for a service boot.",
        ],
    )
    def test_no_change(self, line):
        assert classify_accessory_register(line)[0] == NO_CHANGE


class TestTheShapeOfTheRule:
    def test_the_strongest_register_present_wins(self):
        """A turn that offers a bag conditionally and then instructs a belt instructed a belt.
        Scoring it optional because two of three clauses hedged lets the requirement hide behind
        the offers around it."""
        line = "If you've got a bag, bring it. Add a plain leather belt."
        register, clauses = classify_accessory_register(line)
        assert register == REQUIRED_CORRECTION
        assert any("belt" in c for c in clauses)

    def test_it_returns_the_clauses_that_decided_it(self):
        """A register with no clause behind it is an assertion. `no_change` is the one register
        that carries none, because it is an absence rather than something she said."""
        assert classify_accessory_register("Add a cap.")[1] == ["Add a cap."]
        assert classify_accessory_register("That works. Nothing else.")[1] == []

    @pytest.mark.parametrize("bad", [None, "", 42, [], {}])
    def test_it_never_raises(self, bad):
        assert classify_accessory_register(bad) == (NO_CHANGE, [])


class TestTheContradiction:
    """The exit number: a no-change verdict and an unhedged accessory clause in one turn. All
    five in the 1,941-turn archive have this one shape, and all five are verbatim below."""

    _MEASURED = [
        "Yeah, it works. The graphic is doing exactly what it needs to. Throw a beaten canvas cap on top and you're there.",
        "Yeah, it works. The striped shirt is the best part of this. Add a worn-in leather watch and you're there.",
        "Keep it tucked. The shirt and jacket together give those cargos a real shape. Grab a plain leather belt in black or brown and you're set for tonight.",
        "Sharp. The button-down tucked into those trousers is what's holding it together. Wear the watch you've got and you're done.",
        "Seven out of ten. Really strong. That patterned jacket is doing everything. Add a worn leather watch and you're there.",
    ]

    @pytest.mark.parametrize("line", _MEASURED)
    def test_every_measured_contradiction_is_caught(self, line):
        from harness.coach_scorecard import _NO_CHANGE_VERDICT_RE

        assert classify_accessory_register(line)[0] == REQUIRED_CORRECTION
        assert _NO_CHANGE_VERDICT_RE.search(line), (
            "the no-change half has to be visible too"
        )

    def test_the_same_turn_hedged_is_not_a_contradiction(self):
        """The falsifier for the fix: she may still offer the accessory. Only the REGISTER
        changes, and a count that reaches zero by her never suggesting one is a regression."""
        line = "Yeah, it works. The graphic is doing exactly what it needs to. If you've got a beaten canvas cap, throw it on."
        assert classify_accessory_register(line)[0] == OPTIONAL_ADD
