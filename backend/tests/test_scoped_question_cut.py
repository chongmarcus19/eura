"""Ruling A (board #133) — a scoped one-look answer may not end by asking for the other look
or for the occasion he already gave.

EVERY STRING HERE IS VERBATIM FROM THE PASS-THREE FIRE, ten runs of `photo_two_question_compare`
T2 on 2026-09-01 (`harness/runs/20260901T19*`/`T20*`). None is invented, on the standing rule
that the constraint quoting something concrete wins and the one naming a category loses — and
because two of this branch's three false positives were found only by reading the transcripts.

THE KEEPS MATTER AS MUCH AS THE CUTS. Hand-read across the fire: 4 turns ended clean, 3 ended on
a legitimate ask about HIS WARDROBE in a direction she had just named, and 2 asked for something
she already had. A stage that cut all 5 questions would score perfectly on the defect and remove
coaching.
"""

from __future__ import annotations

import pytest

from controller.response_rewriter import (
    begin_rewrite_capture,
    preserve_meaning,
    rewrite_capture,
    suppress_redundant_scoped_question,
)


@pytest.fixture(autouse=True)
def _capture():
    begin_rewrite_capture("")
    yield


def _cut(text: str, frames_read=1, occasion_known=True) -> str:
    return suppress_redundant_scoped_question(text, frames_read=frames_read, occasion_known=occasion_known)


# --- the two measured failures ------------------------------------------------------------

#: 195940Z. Re-asks the occasion he gave in the same turn he asked the question.
_ASKS_THE_OCCASION = (
    "I've only seen one of them. And that one's too casual for a wedding on its own. "
    "If the other is also everyday pieces, same answer. What's the dress code on the invite?"
)

#: 200112Z. Asks for the other look, as a clause hanging off a conditional that must survive.
_ASKS_THE_OTHER_LOOK = (
    "I've only seen one of them, and it's too casual for a wedding on its own. A denim jacket "
    "and a tee isn't going to clear the bar for most ceremonies. If the other look has a chore "
    "coat or anything more structured, that changes things, what are you working with there?"
)

#: 194714Z. The softer one board #128 named: verdict given, then the other look asked for
#: outright.
_ASKS_FOR_THE_SECOND_LOOK = (
    "I've only seen one of them. And for a wedding, it depends on which one that was. A denim "
    "jacket and white sneakers are too casual on their own; you'd need a blazer and leather "
    "shoes at minimum. What's the second look?"
)


class TestTheTwoMeasuredFailures:
    def test_the_occasion_reask_is_cut_and_the_answer_survives(self):
        out = _cut(_ASKS_THE_OCCASION)
        assert "dress code" not in out.lower()
        assert not out.strip().endswith("?")
        # The verdict and the scoping clause are the turn. Losing either would be the defect
        # the ruling exists to prevent, delivered by its own fix.
        assert "I've only seen one of them." in out
        assert "too casual for a wedding on its own" in out
        assert "same answer" in out

    def test_the_other_look_clause_is_cut_and_the_conditional_survives(self):
        """Dropping the whole SENTENCE would take the conditional Marcus's ruled shape asks
        for. The clause after the last comma goes; the conditional stays and gets its stop."""
        out = _cut(_ASKS_THE_OTHER_LOOK)
        assert "working with there" not in out.lower()
        assert "If the other look has a chore coat or anything more structured, that changes things." in out
        assert not out.strip().endswith("?")

    def test_asking_for_the_second_look_outright_is_cut(self):
        out = _cut(_ASKS_FOR_THE_SECOND_LOOK)
        assert "second look" not in out.lower()
        assert "you'd need a blazer and leather shoes at minimum." in out

    def test_the_cut_is_recorded_with_the_question_it_took(self):
        _cut(_ASKS_THE_OCCASION)
        rows = rewrite_capture().get("scoped_questions") or []
        assert rows and "dress code" in rows[0].lower()


# --- the three legitimate asks, which must survive -----------------------------------------


class TestTheLegitimateAsksSurvive:
    """A question about HIS WARDROBE in a direction she just named is coaching. Three of the
    nine valid turns ended on one, and cutting them would trade one defect for a worse one."""

    @pytest.mark.parametrize(
        "turn",
        [
            # 201015Z
            "I've only seen one of them, and that one's too casual for a wedding on its own. "
            "If the other is also everyday pieces, same answer. For a wedding you want a blazer "
            "or a sport coat at minimum, what do you have in that direction?",
            # 200726Z
            "I've only seen one of them, it's too casual for a wedding on its own. If the other "
            "is also everyday pieces like what you've got on camera, same answer. For a wedding "
            "you really want trousers, a blazer, and a clean boot at minimum, what do you have "
            "along those lines?",
            # 195638Z
            "I've only seen one of them, and that one's too casual for a wedding on its own. If "
            "the other piece you're thinking of is also everyday, same answer. For a wedding you "
            "want a blazer at minimum, what do you actually have to work with?",
        ],
    )
    def test_a_wardrobe_question_is_never_cut(self, turn):
        assert _cut(turn) == turn

    @pytest.mark.parametrize(
        "turn",
        [
            # 200849Z — full answer, no question at all.
            "I've only seen one of them, and it's too casual for a wedding on its own. A denim "
            "jacket and a black or white tee don't clear the bar for that room.",
            # 200413Z — the ruled three-part shape, ending on the conditional.
            "I've only seen one of them. And yeah, it's too casual for a wedding on its own. "
            "Denim jacket and burgundy pants need real structure around them to hold in that "
            "room. If the other look has a blazer or something tailored, that changes the answer.",
            # 195804Z — she read the look and approved it.
            "I've only seen this one. The long black coat, grey turtleneck, and grey trousers "
            "with burgundy boots. That's actually a strong wedding outfit. You're good with this "
            "one.",
        ],
    )
    def test_a_turn_that_already_ends_clean_is_untouched(self, turn):
        assert _cut(turn) == turn

    def test_the_camera_invite_is_never_cut(self):
        """`ONE_OF_TWO`'s own approved copy asks for the other look ON PURPOSE, by inviting the
        camera. That sentence is the repair, and this stage must not be the thing that removes
        it — the same distinction `_SCOPED_TO_ONE_RE` draws between reporting the boundary of
        the evidence and reaching past it."""
        turn = (
            "I've only seen one of them, and that one's too casual for a wedding on its own. "
            "Show me the other one too and I'll compare them?"
        )
        assert _cut(turn) == turn


# --- the refusal, which is a different defect and must not be papered over ------------------


class TestTheRefusalIsLeftAlone:
    def test_a_question_the_turn_says_it_needs_is_kept(self):
        """194430Z, the pass-two failure: she refuses the verdict and asks for the dress code
        she needs. The standing ruling calls refusing THE WORSE of the two errors; cutting the
        question leaves a turn that neither answers nor asks, and adds no verdict."""
        turn = (
            "I've only seen one of them. And whatever that is, I'd need to know the dress code "
            "before I can call it. What's the invite say, and is it indoors or outside?"
        )
        assert _cut(turn) == turn


# --- the gates ------------------------------------------------------------------------------


class TestTheGates:
    def test_no_cut_when_the_turn_does_not_open_on_the_scope(self):
        """Ruling 1's pass-two lesson, as a gate: the scope is the OPENING clause. A turn that
        delivers a verdict first and scopes afterwards is the unscoped defect, and it is
        `comparative_claims_beyond_the_read`'s to report — not this stage's to tidy."""
        turn = (
            "Both are too casual for a wedding on their own. I've only seen one of them. "
            "What's the dress code on the invite?"
        )
        assert _cut(turn) == turn

    @pytest.mark.parametrize("frames", [None, 0, 2, "1", True])
    def test_only_exactly_one_frame_read_arms_the_cut(self, frames):
        """Same discipline `comparative_claims_beyond_the_read` applies to the same counter:
        anything that is not exactly 1 returns the turn untouched rather than guessing."""
        assert _cut(_ASKS_THE_OCCASION, frames_read=frames) == _ASKS_THE_OCCASION

    def test_the_occasion_question_is_kept_when_she_has_no_occasion(self):
        """The identical sentence is a CORRECT question on a turn where the session holds no
        occasion. `occasion_known` comes off `fsm.occasion` — the state that records that he
        told her — so the cut turns on the fact, not on the wording."""
        assert _cut(_ASKS_THE_OCCASION, occasion_known=False) == _ASKS_THE_OCCASION
        # And the other-look arm is not gated on the occasion at all.
        assert _cut(_ASKS_FOR_THE_SECOND_LOOK, occasion_known=False) != _ASKS_FOR_THE_SECOND_LOOK

    def test_it_never_empties_the_turn(self):
        """Silence is the one output no cutter here may produce."""
        turn = "I've only seen one of them. What's the second look?"
        out = _cut(turn)
        assert out.strip()
        assert "I've only seen one of them." in out

    @pytest.mark.parametrize("bad", [None, "", 123, [], {}])
    def test_it_never_raises(self, bad):
        assert suppress_redundant_scoped_question(bad, frames_read=1, occasion_known=True) == bad


# --- the invariant this stage collides with -------------------------------------------------


class TestTheClosingQuestionWaiver:
    """WITHOUT THE WAIVER THE STAGE IS A NO-OP AND EVERY TEST ABOVE STILL PASSES — they call the
    stage directly, and the revert happens one level up in the controller. So the collision is
    asserted here, on the invariant itself."""

    def test_preserve_meaning_reverts_this_stage_without_the_waiver(self):
        before, after = _ASKS_THE_OCCASION, _cut(_ASKS_THE_OCCASION)
        assert after != before
        assert preserve_meaning(before, after, "suppress_redundant_scoped_question") == before

    def test_the_waiver_lets_exactly_this_field_through(self):
        before, after = _ASKS_THE_OCCASION, _cut(_ASKS_THE_OCCASION)
        assert (
            preserve_meaning(
                before, after, "suppress_redundant_scoped_question", allow_loss=("closing_question", "brand")
            )
            == after
        )

    def test_a_waived_loss_is_still_recorded(self):
        """A waiver that starts firing where it was not meant to has to be visible."""
        preserve_meaning(
            _ASKS_THE_OCCASION,
            _cut(_ASKS_THE_OCCASION),
            "suppress_redundant_scoped_question",
            allow_loss=("closing_question", "brand"),
        )
        rows = rewrite_capture().get("meaning_waived") or []
        fields = {r["field"] for r in rows}
        # Only `closing_question`, the stage's actual job. `brand` used to be recorded as well,
        # because `_brands_in`'s capitalised-token fallback read the sentence-initial "What" this
        # stage deletes as a brand; #722 stopped that scan counting sentence-initial tokens, so no
        # brand is lost and nothing is waived for one. Asserted as a set so the order the fields
        # happen to be checked in is not part of the contract.
        assert fields == {"closing_question"}, rows
        assert all(r["stage"] == "suppress_redundant_scoped_question" for r in rows)

    def test_the_waiver_does_not_relax_the_other_four_fields(self):
        """One field, one stage. A stage that also loses the price is still refused."""
        before = "HOMAGE at $76, want me to pull the link?"
        after = "Good."
        assert (
            preserve_meaning(
                before, after, "suppress_redundant_scoped_question", allow_loss=("closing_question", "brand")
            )
            == before
        )
