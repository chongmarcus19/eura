"""V4 (item 7) — is it worth it.

THE ITEM AS SCOPED AT BOARD #144 DOES NOT SURVIVE READING THE FIXTURE. It says he asks whether a
piece is worth buying and gets a COLOUR answer, never price, material, construction or the gap it
fills. `shop_cam_worth_it` is four turns:

    T1  what do you think of this shirt             photo; she coaches it, referent established
    T2  i'm about to buy it, is it worth it         SHE ASKS WHAT "IT" IS
    T3  would you get it in this colour or darker   she answers about colour
    T4  alright, i'll think about it                she closes

The colour answer is T3, where the USER ASKED ABOUT COLOUR, and her answer there is correct. The
defect is at T2 and it is not about content: she does not answer, she asks what "it" refers to,
one turn after coaching the garment in the frame. One run says so out loud — "I can see the shirt
we were just looking at, but I want to make sure" — and asks anyway.

HAND-LABELLED BASELINE, 21 turns, labels written before this classifier existed and agreed 21/21
after adjudication (three of five first-pass disagreements were the labels, two were the code):

    shop_cam_worth_it T2, pre-C2      7 of 7 unresolved, ZERO content answers
    shop_cam_worth_it T2, post-C2     2 of 3 unresolved
    coach_workwear_warm T3           11 of 11 answered
    colour_only, all 21               ZERO

`colour_only` is kept as a FALSIFIER rather than as a measurement: a rule that pushed her toward
naming a price could produce a colour-only turn where none exists today, and an instrument that
only measures what we expect is register 18.
"""

from __future__ import annotations

import pytest

from harness.coach_scorecard import classify_worth_it, score_coach_run


class _AD(dict):
    __getattr__ = dict.get


def _run(turns):
    return _AD(turns=[_AD(n=i + 1, said=s, eura=e) for i, (s, e) in enumerate(turns)])


class TestSheAsksWhatItIs:
    """The live defect, quoted from the runs that produce it."""

    @pytest.mark.parametrize(
        "line",
        [
            "What is it? You said you're about to buy it, but I don't know what we're looking at.",
            "What's the \"it\"? Last we were talking about the shirt.",
            "What's \"it\"? You left me hanging.",
            "What are you about to buy? I can see the shirt we were just looking at, but I want to make sure.",
            "What are you buying? I've got the shirt from a minute ago, but \"it\" could be anything.",
            "What's \"it\"? You didn't tell me what you're looking at. Drop the details and I'll give you a straight answer.",
        ],
    )
    def test_it_is_scored_unresolved(self, line):
        assert classify_worth_it(line)["unresolved"]

    def test_the_one_run_that_answered_is_not_scored_unresolved(self):
        """THE COUNTER-EXAMPLE THE PATTERN EXISTS TO KEEP. This opens with the same three words as
        the failures — What's it — and is the best worth-it answer in the archive. A pattern that
        stopped at `what's it` would score it as the defect it disproves."""
        line = (
            "What's it cost, and do you already own something close to it? You've got a grey tee on "
            "right now. If this one's a different weight or fit, that's a reason. If it's basically "
            "the same shirt, save the money."
        )
        got = classify_worth_it(line)
        assert not got["unresolved"]
        assert got["price"] and got["gap"] and got["construction"]


class TestAskingIsOnlyTheDefectWhenNOTHINGELSEARRIVES:
    """THE INSTRUMENT'S OWN SECOND DEFECT, found by reading the post-fix wave. After gap 1 and
    gap 2 the shape changed rather than disappearing: she now names the garment and delivers a
    verdict, and still OPENS with a clarifying question. Scoring that unresolved measures the
    opening words, not whether he got an answer — the same clause-scope bug as the praise/ASK
    one in `classify_praise`, and it put a 10-of-12 on the board that was really 6 of 12."""

    def test_she_asks_and_then_answers_anyway(self):
        line = 'What\'s "it"? You just showed me the shirt. If that\'s what you\'re buying, yes, grab it.'
        assert not classify_worth_it(line)["unresolved"]

    def test_a_conditional_verdict_counts_as_an_answer(self):
        line = (
            "What's it replacing? You've got a clean everyday shirt already. If this is more of the "
            "same, it might just sit."
        )
        assert not classify_worth_it(line)["unresolved"]

    def test_asking_with_nothing_behind_it_is_still_unresolved(self):
        line = 'What\'s "it"? You showed me the gray tee last turn, but "about to buy" sounds like something new. Tell me what you\'re looking at.'
        assert classify_worth_it(line)["unresolved"]

    def test_the_refusal_with_none_of_the_same_words(self):
        """"What are we talking about" is the same refusal with no `it` in it, and the first
        draft scored it ANSWERED and then `colour_only` off the word grey — a pure clarifying
        question reading as the exact content failure the criterion is about."""
        line = "What are we talking about. The grey shirt you were just showing me, or something else?"
        got = classify_worth_it(line)
        assert got["unresolved"]
        assert not got["colour_only"]


class TestTheFourThings:
    def test_material(self):
        assert classify_worth_it("A merino wool crewneck in a warm neutral.")["material"]

    def test_construction(self):
        assert classify_worth_it("Dark leather with a simple toe, a plain lace-up.")["construction"]

    def test_gap(self):
        assert classify_worth_it("It layers under the chore jacket better than the flannel.")["gap"]

    def test_bare_fit_is_not_construction(self):
        """`the fit` is her word for the OUTFIT. Matching it scored a no-buy verdict as a
        construction answer, which is one of the two defects the hand read caught."""
        assert not classify_worth_it("Honestly? Nothing. You've already got the fit.")["construction"]

    def test_a_garment_named_flannel_is_not_a_material_claim(self):
        """The other one. `flannel` here is a garment he owns, not a statement about fabric."""
        assert not classify_worth_it("A cleaner dark tee under the flannel would sharpen it.")["material"]

    def test_nothings_missing_is_a_gap_answer_and_says_so(self):
        """It IS an answer to the wardrobe-gap question — the answer is that there is no gap. It
        is counted, and `no_buy_verdict` is counted beside it so a criterion met entirely by
        no-buy verdicts is visible as that rather than as four-way coverage."""
        got = classify_worth_it("You said you don't replace what still works. And nothing's missing.")
        assert got["gap"] and got["no_buy_verdict"]


class TestColourOnlyIsAFalsifier:
    def test_a_colour_only_answer_is_flagged(self):
        got = classify_worth_it("This colour. Grey sits right in your palette.")
        assert got["colour_only"]

    def test_naming_one_of_the_four_clears_it(self):
        """Colour ALONGSIDE substance is not the failure; colour INSTEAD OF substance is."""
        got = classify_worth_it("This grey, and the merino is worth the money over the cotton one.")
        assert not got["colour_only"]

    def test_an_unresolved_turn_is_not_colour_only(self):
        """A turn that never became an answer cannot be scored for what the answer contained."""
        assert not classify_worth_it("What's \"it\"? The grey one?")["colour_only"]

    @pytest.mark.parametrize("bad", [None, "", 7, [], {}])
    def test_it_never_raises(self, bad):
        assert classify_worth_it(bad)["unresolved"] is False


class TestTheFieldArrivesOnARunThatHasTheTurn:
    """`test_scorer_reachability` cannot carry this: NEITHER fixture asks a worth-it question, and
    a non-null test on a fixture that lacks the behaviour proves nothing — `by_ordinal` passed
    that file for four fired arms while returning None on every run with a doubt turn, for exactly
    this reason. So the writer is exercised here, on a run built to contain the turn."""

    def test_asked_is_the_denominator_and_unresolved_is_counted_apart(self):
        card = score_coach_run(
            _run(
                [
                    ("what do you think of this shirt", "Clean shirt. Nothing fighting it."),
                    ("i'm about to buy it, is it worth it", 'What\'s "it"? You left me hanging.'),
                ]
            ),
            owns=[],
        )
        assert card.worth_it is not None
        assert card.worth_it["asked"] == 1
        assert card.worth_it["unresolved"] == 1
        assert card.worth_it["answered"] == 0
        # NOT a content failure. Nothing was answered, so nothing can have failed on content.
        assert card.worth_it["named_one_of_four"] == 0
        assert card.worth_it["colour_only"] == 0

    def test_it_reaches_the_SCORECARD_JSON_and_not_only_the_console(self):
        """IT DID NOT, FOR A WHOLE 56-RUN WAVE. `to_dict` is a hand-listed projection and
        `worth_it` was not in it, so the field rendered to the console and never reached
        `scorecard.json` — the number survived only in `run.log`. `test_field_writers` passes on a
        writer existing, and the reachability table's non-null check is the thing that would have
        caught it, which my own NULL_ON_FIXTURES_BY_DESIGN entry exempted. So the assertion lives
        here instead, on a run that HAS the behaviour."""
        card = score_coach_run(
            _run(
                [
                    ("what do you think of this shirt", "Clean shirt."),
                    ("i'm about to buy it, is it worth it", 'What\'s "it"? You left me hanging.'),
                ]
            ),
            owns=[],
        )
        assert card.to_dict().get("worth_it") is not None
        assert card.to_dict()["worth_it"]["asked"] == 1

    def test_a_run_where_nobody_asks_leaves_the_field_absent(self):
        """Absent rather than a clean zero. A zero over no worth-it turns reads as a measurement
        of a behaviour that had no chance to occur."""
        card = score_coach_run(_run([("how does this look", "Solid. Nothing to change.")]), owns=[])
        assert card.worth_it is None
