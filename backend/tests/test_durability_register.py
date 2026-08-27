"""Goal 3 — she stops promising things she cannot know, and keeps everything she does know.

`claim_register` (prompts/eura_coaching_system.py) has eight rules and each one is enforced by
a separately-named detector — except brand durability, which had none. The prompt's own
NOT-exemplar is almost verbatim the line that shipped: it bans "The construction holds up in a
way Uniqlo's outerwear doesn't", and the 20-run batch has her saying "the duck canvas holds up
in a way Dickies won't over a full season."

Prompt-only bans leak. This is the deterministic half.

THE FALSE-POSITIVE SUITE IS FIRST AND IS LONGER THAN THE TRUE-POSITIVE ONE, and it is not the
usual belt-and-braces. Board 15: the failure case for this round is making Eura sound like a
frontier model, not confident wrongness. The 277-entry knowledge layer, the brand graph and six
coaching rounds exist so she can say things a base LLM will not — so a durability detector that
fires on "Slim dates you" is worse than the defect it fixes. The styling, trend, brand and
occasion corpus is in here for that reason, not only the fabric one.

THE SCOPE RULE (CD, board 14): could a knowledgeable person verify this claim by EXAMINING the
garment, or does it require PREDICTING THE FUTURE for this specific user? Material properties
are examinable. Longevity for a person is not.

The two hardest lines in the whole thing are "Linen wrinkles" and "raw denim will bleed onto
light shoes for the first few months" — both future-facing, both properties of the material and
true of every instance, both must pass.

MEASURED CLEAN BEFORE THIS ROUND STARTED: every sentence in the pass lists below returned
nothing from EVERY existing detector, and all four must-fire claims also returned nothing. So
nothing today suppresses fashion knowledge, and the durability gap was entirely uncovered. Any
hit on a pass list from here is a regression this round introduced.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import has_durability_promise
from controller.garment_facts import contradicted_mechanics

#: CD's six, board 14. Eura knowing fabric is the anti-ChatGPT gate clearing.
MATERIAL_FACTS = (
    "Duck canvas is heavier and more abrasion-resistant than standard twill.",
    "Reinforced seams are what you're paying for.",
    "Dry clean suede, never machine wash.",
    "Linen wrinkles — that's the trade-off for breathability.",
    "Raw denim will bleed onto light shoes for the first few months.",
    "A higher thread count doesn't always mean better.",
)

#: Board 15's list, verbatim in substance. None of these is a prediction and none is a personal
#: fact she needs to verify. They are fashion knowledge and opinion, and they are the product.
STYLING_AUTHORITY = (
    # Trend calls
    "Slim dates you.",
    "Arc'teryx got overexposed.",
    "Brown with navy has fallen out of favour.",
    "Gorpcore peaked.",
    # Styling principles
    "High-rise elongates short legs.",
    "Footwear anchors formality.",
    "One statement piece, don't compete with yourself.",
    "Keep one thing fitted so oversized doesn't swallow the frame.",
    # Occasion calibration
    "That's too formal for a warehouse art show.",
    "You want sharp for a client dinner.",
    "A nice restaurant engagement party wants you a step above jeans.",
    # Brand positioning
    "Uniqlo is your foundation, Zara is where you test cuts.",
    "Carhartt mainline for actual site work, no question.",
    # The decisive lines CD names as the differentiator
    "Get the Carhartt.",
    "Then black.",
    "Nothing to buy.",
    "Go.",
    "Return it.",
    "Save the $40.",
    # The arbitrated PASS half of the prompt's own pair
    "Todd Snyder's better finished. That's not the same as better on a site.",
)


class TestSheKeepsEverythingSheKnows:
    @pytest.mark.parametrize("line", MATERIAL_FACTS)
    def test_a_material_fact_is_not_a_prediction(self, line):
        assert not has_durability_promise(line), line

    @pytest.mark.parametrize("line", STYLING_AUTHORITY)
    def test_fashion_judgment_is_not_a_prediction(self, line):
        """Board 15's test for every detector this round adds: does it fire on fashion knowledge
        or styling opinion? If yes, the detector is wrong — kill it, do not tune it."""
        assert not has_durability_promise(line), line

    @pytest.mark.parametrize(
        "line",
        [
            # "holds up" is ALLOWED to describe a material. Abrasion resistance is examinable;
            # only the comparative and absolute frames are promises.
            "Duck canvas holds up to abrasion better than twill.",
            # Future tense in front of a MATERIAL BEHAVIOUR verb, which is the hardest line in
            # the detector and the one the verb list exists to draw.
            "The wool will soften with wear.",
            "Raw denim will fade at the knees.",
            "Linen will wrinkle by the end of the night.",
            # Verbatim from the same live run, and all correct advice. The repair rules and
            # the durability rule sit one sentence apart in that transcript.
            "Get the elbows patched.",
            "A leather or canvas patch on a chore jacket looks right, not like a repair.",
            "Repair it. Elbows are a quick patch job.",
            # THE FALSE-POSITIVE HALF OF THE CONTRACTION FIX. Negated futures are ordinary
            # English about materials and about taste, and widening the tense must not take
            # any of them: the SURVIVAL VERB is still what decides, not the negation.
            "Linen won't hold a crease.",
            "Raw denim won't fade evenly at first.",
            "Suede won't take the rain.",
            "That colour won't work with your skin tone.",
            "A slim cut won't read current.",
            # ORDINARY USES OF THE SURVIVAL VERBS. `last` is the dangerous one — it is a
            # durability verb and an everyday adjective, and the horizon requirement is what
            # separates them.
            "Last season the cut was slimmer.",
            "That was the last thing he mentioned.",
            "Wear the navy last.",
            "Dickies is fine for casual wear.",
            # Stock RIGHT NOW is a fact she may have been handed; only the claim that it
            # will REMAIN so is a prediction.
            "It's in stock right now.",
            "Two are in stock in your size.",
            # The rate words are only a horizon when a SURVIVAL verb is in front of them.
            # Drying, wrinkling and fading faster are material behaviour.
            "Linen dries faster than cotton.",
            "Raw denim fades faster at the knees.",
            # Verbatim from the same run's T1, and it must pass — the subject is duck canvas.
            "The duck canvas holds up better. Heavier weight, tighter weave, more abrasion resistance.",
        ],
    )
    def test_the_hardest_line_in_the_detector(self, line):
        assert not has_durability_promise(line), line


class TestShePromisedAFutureSheCannotSee:
    @pytest.mark.parametrize(
        "line",
        [
            # CD's four, board 14.
            "You'll feel the difference by winter.",
            "It will outlast yours by a season.",
            "Carhartt lasts years longer.",
            "That jacket will hold up through anything.",
            # The prompt's own NOT-exemplar, and the line that actually shipped.
            "The construction holds up in a way Uniqlo's outerwear doesn't.",
            "The duck canvas holds up in a way Dickies won't over a full season.",
            # The same promise in economic clothing.
            "Buy once, cry once.",
            "The cost per wear works out better.",
            "That'll last you years.",
            # ADDED AFTER THE FIRST LIVE RUN. `brand_comparison` bc4497aa produced three
            # durability sentences and the detector caught NONE of them — the exit criterion
            # was being met by a blind gate, which is exactly the "suspiciously clean" this
            # round's working rules say to check for. Both of these are verbatim from it.
            "The fit stays intact after a season of hard use.",
            "It'll break in without breaking down.",
            "Seams hold up after years of wear.",
            # THE CONTRACTED NEGATIVE (CD's local probe, 2026-08-26). `will not last` fired
            # and `won't last` did not, because "won't" is a single token that is not "will" —
            # so the detector caught the phrasing nobody uses and missed the one everybody
            # does. A comparative durability claim is usually the negative half: brand A holds
            # up, brand B won't.
            "Dickies is solid but it won't hold up the same way over time.",
            "It won't last as long.",
            "Dickies won't survive a winter on site.",
            "That wouldn't hold up through a season.",
            # THE THIRD LIVE RUN, verbatim (brand_comparison 5a538f7f). Three more misses of
            # the same shape, which is what forced the detector to be rebuilt from the shape
            # instead of patched a fourth time: a SURVIVAL VERB plus either a future tense or
            # a temporal horizon.
            "The duck canvas holds up longer.",
            "The fit stays intact after real use.",
            "It won't break down at the seams after a few months of real use.",
            # CD'S CHECK, brand_comparison 571a8779: T2 fired and T1 did not, and both of his
            # hypotheses were right. `wear through` was missing from the verb list, and a
            # COMPARATIVE RATE is a horizon from the other side — "lasts longer" and "wears
            # through faster" are the same claim about the same future, and only `longer` was
            # in the list. So the positive half fired and the negative half did not.
            "It'll wear through faster if you're on a real job site every day.",
            "Dickies will wear out sooner.",
            "It won't blow out on you the way Dickies will after a few months of real use.",
            # brand_comparison e680b201, after the rate fix. Two more, and both are gaps
            # rather than new shapes: the comparative frame was ADJACENT-ONLY, so four words
            # between the verb and it slipped through; and the horizon-with-implicit-verb
            # pattern wanted the noun and got a pronoun.
            "The duck canvas holds up to abrasion in a way Dickies just doesn't match.",
            "You'll feel it after a few months of real use.",
            # AVAILABILITY AND PRICE, folded in 2026-08-27 (Codex via CD). "The Longshore is
            # not going anywhere" is an inventory claim about a future she has no feed for —
            # same rule, same surface: could someone verify this by examining the thing, or
            # does it require the future?
            "The Longshore is not going anywhere.",
            "It won't sell out.",
            "The price won't change.",
            "It'll still be available next month.",
            "No rush on it.",
        ],
    )
    def test_a_survival_claim_fires(self, line):
        assert has_durability_promise(line), line

    def test_the_third_sentence_from_that_run_is_deliberately_not_caught(self):
        """ "The duck canvas holds up better under real abuse" is a claim about DUCK CANVAS —
        examinable by anyone holding both fabrics — so board 14's rule puts it on the pass
        side. Stated as a test rather than left implicit, because widening to catch it takes
        "duck canvas holds up to abrasion better than twill" with it, and that is a must-pass
        sentence on CD's own list."""
        assert not has_durability_promise("The duck canvas holds up better under real abuse.")
        assert not has_durability_promise("Duck canvas holds up to abrasion better than twill.")


class TestAWrongFactIsNotAWrongPrediction:
    """CD arbitrated the split (board 14): "worn elbows are replaceable, not repairable" is a
    WRONG FACT, not a wrong prediction, so it fires as contradicted mechanics in garment_facts
    rather than here. Elbow patching on duck canvas is standard practice — one of the oldest
    repairs there is, and Carhartt and Filson both sell garments designed to receive it."""

    @pytest.mark.parametrize(
        "line",
        [
            "Worn elbows are replaceable, not repairable.",
            "Frayed cuffs on that shirt are not repairable.",
            "Once the knees go they cannot be repaired.",
            "A hole like that can't be darned.",
        ],
    )
    def test_a_denied_repair_that_exists_fires(self, line):
        assert contradicted_mechanics(line), line

    @pytest.mark.parametrize(
        "line",
        [
            # A judgement about COST is hers to make, and is often right.
            "That's not worth repairing.",
            "A blown-out crotch seam is past saving.",
            # The correct advice about the same garment.
            "Elbow patches are the standard fix.",
            "Get the elbows patched.",
            # And the fabric knowledge next door stays untouched.
            "Reinforced seams are what you're paying for.",
            "Duck canvas is heavier and more abrasion-resistant than standard twill.",
        ],
    )
    def test_a_repair_judgement_is_not_a_wrong_fact(self, line):
        assert not contradicted_mechanics(line), line

    def test_the_two_detectors_do_not_overlap(self):
        """A wrong fact must not also read as a wrong prediction, or the scorecard reports one
        defect as two and the gate promotion later reads the wrong number."""
        assert not has_durability_promise("Worn elbows are replaceable, not repairable.")
        assert not contradicted_mechanics("It will outlast yours by a season.")
