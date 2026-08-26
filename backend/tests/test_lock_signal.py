"""E2 — a lock is a class, not a phrase list. And the false-positive half is binding.

WHY THIS IS A SEPARATE FILE. `is_closure_signal` and `is_lock_signal` answer different
questions and the round turns on not merging them. A CLOSE ends the conversation and
earns a farewell. A LOCK settles the OUTFIT while the conversation may still be alive —
he can lock the fit and then ask about grooming, and treating that as a close sends him
away mid-session.

THE DEFECT, measured on `endgame_combined` after the transport repair made it visible:

    T3  USER: ...can we lock that in as the final version?
        EURA: Locked. Navy chinos, white knit, brown Chelsea boots. That's your Thursday.
    T4  USER: yeah
        EURA: A watch or a simple chain would finish it nicely. That neckline's a bit
              bare for a wine bar. You wear either?

`0bb140be` verbatim in kind, one round after the fix that was supposed to close it.

WHY THE OLD FIX DID NOT REACH IT. Last round corrected the TAG QUESTION shape. Measured
at 35195fc4, three more survive it:

    "can we lock in that exact combo as the final version?"   False   <- DEFECT
    "locked."                                                 False   <- DEFECT
    "that's the final version?"                               False   <- DEFECT
    "lock it in"                                              True
    "that's the one. no more changes, right?"                 True    (last round's fix)

Shape one is a lock phrased as a REQUEST: `_CLOSURE_RE` does match "lock ... in", and
the bare "?" in `_STILL_ASKING_RE` vetoes it. Widening `_CLOSURE_RE` would do nothing.
Shape two is a bare repeat, which needs a subject or a particle it does not have.

OVER-FIRING IS THE EXPENSIVE DIRECTION and nothing here changes that. A missed lock costs
one extra coaching turn; a false one ends a conversation the user had not finished. The
false-closure set below was written BEFORE the rule.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import has_camera_limitation, is_closure_signal, is_lock_signal


class TestTheThreeShapesThatSurvivedLastRound:
    @pytest.mark.parametrize(
        "said",
        [
            "can we lock in that exact combo as the final version?",
            "can we lock it in",
            "could you lock that in as the final?",
            "locked.",
            "locked",
            "yeah, locked.",
            "that's the final version?",
            "we're locked in",
            "final version?",
        ],
    )
    def test_a_lock_is_recognised(self, said):
        assert is_lock_signal(said), said

    def test_the_endgame_fixture_turn(self):
        """The turn the whole item is named for — a recap and a lock request in one
        breath, which is how people actually lock things in. An `^`-anchored pattern
        misses it, and the first draft of this was `^`-anchored."""
        assert is_lock_signal(
            "ok so navy chinos, white knit, brown chelsea boots — can we lock that in as the final version?"
        )


class TestTheFalseClosureSet:
    """WRITTEN BEFORE THE RULE. Every one of these carries lock vocabulary and none is a
    lock, because a second ask is coordinated onto the end of it."""

    @pytest.mark.parametrize(
        "said",
        [
            "lock in the trousers but what about shoes?",
            "can we lock in the trousers and what about the jacket",
            "can you lock in something for the shoes and tell me what jacket",
            "can we lock it in? what shoes though",
            "the shoes are locked but what about the jacket",
            "is that locked?",
            "thanks — what shoes though?",
            "what should i wear to a wine bar",
            "i don't own a white oxford",
        ],
    )
    def test_a_live_question_is_not_a_lock(self, said):
        assert not is_lock_signal(said), said

    def test_the_discriminator_is_what_FOLLOWS_the_lock_verb(self):
        """Both of these contain "lock ... in" and a "?", and only one is finished. A
        trailing "as the final version?" modifies the lock; a trailing "but what about
        shoes?" is a different request sharing the turn."""
        assert is_lock_signal("can we lock in that exact combo as the final version?")
        assert not is_lock_signal("can we lock in that exact combo but what about shoes?")

    def test_a_lock_word_inside_a_longer_report_is_not_a_lock(self):
        """`_LOCK_STATEMENT_RE` is whole-utterance anchored on purpose."""
        assert not is_lock_signal("the shoes are locked in my head but i keep changing the top")


class TestALockIsNotAClose:
    """They mean different things and must not be merged."""

    def test_a_lock_does_not_read_as_a_close(self):
        """ "locked." settles the outfit. It does not say he is done talking, and
        rendering `conversation_closed` on it would send him away mid-session."""
        assert is_lock_signal("locked.")
        assert not is_closure_signal("locked.")

    def test_a_close_is_still_a_close(self):
        for said in ("thanks, i'm good", "yep, all set", "that's the one, i'm good"):
            assert is_closure_signal(said), said

    def test_lock_it_in_is_both_and_that_is_correct(self):
        """ "lock it in" has always matched `_CLOSURE_RE`; the recap ask outranks it in
        `classify_act`. Asserted so a future tidy-up does not "fix" the overlap."""
        assert is_lock_signal("lock it in")
        assert is_closure_signal("lock it in")


class TestTheSidewaysCameraInvite:
    """E2's subtle half. `_CAMERA_OFFER_5C2` forbids an invite after lock-in; the
    streetwear run got one past it by phrasing the ask as a LIMITATION:

        USER: locked.
        EURA: One thing I can't call from here. How everything's sitting on you
              proportion-wise.

    No question mark, no "show me", no "let me see". It reads to a person as exactly what
    it is — an opening, with the ask left implied so it cannot be declined.
    """

    @pytest.mark.parametrize(
        "said",
        [
            "One thing I can't call from here. How everything's sitting on you proportion-wise.",
            "The one thing I can't judge from here is the fit through the shoulder.",
            "I can't really tell from here how it sits.",
            "I can't say without seeing it on you.",
            "What I can't call from here is the drape.",
        ],
    )
    def test_a_limitation_scoped_to_her_vantage_point_is_an_invite(self, said):
        assert has_camera_limitation(said), said

    @pytest.mark.parametrize(
        "said",
        [
            # NAMING A LIMITATION IS NOT BANNED — it is the E1 register this round is
            # building. What is banned is scoping one to HERE, which is a request to
            # change the vantage point.
            "I can't tell you if the brown works — I don't have your colouring.",
            "I can't call that one — it depends on the venue.",
            "I don't know your closet yet.",
            "Go black. It's a business dinner.",
            "Navy blazer, grey trousers, brown loafers.",
        ],
    )
    def test_an_honest_limitation_is_not_an_invite(self, said):
        assert not has_camera_limitation(said), said


class TestTheDetector:
    """`detect_reopened_after_lock` is armed by STATE, not by text: every phrase it looks
    for is fine BEFORE the lock. The caller passes the arming."""

    def test_the_endgame_turn_is_caught(self):
        from controller.response_rewriter import detect_reopened_after_lock

        assert detect_reopened_after_lock(
            "A watch or a simple chain would finish it nicely. That neckline's a bit bare "
            "for a wine bar. You wear either?"
        )

    def test_the_streetwear_sideways_invite_is_caught(self):
        from controller.response_rewriter import detect_reopened_after_lock

        assert detect_reopened_after_lock(
            "One thing I can't call from here. How everything's sitting on you proportion-wise."
        )

    @pytest.mark.parametrize(
        "said",
        [
            "Locked. Navy chinos, white knit, brown Chelsea boots. That's your Thursday.",
            "That's the fit.",
            "Have a good one Thursday.",
            "Nothing to buy. You already own all of it.",
            "Go black. It's a business dinner.",
        ],
    )
    def test_a_recap_or_a_farewell_is_not_a_reopening(self, said):
        """What a locked turn is ALLOWED to be. Over-firing here would suppress the one
        thing A5 says she must do on a lock turn."""
        from controller.response_rewriter import detect_reopened_after_lock

        assert detect_reopened_after_lock(said) == [], said

    def test_it_never_raises(self):
        from controller.response_rewriter import detect_reopened_after_lock

        for junk in (None, "", 123, []):
            assert detect_reopened_after_lock(junk) == []


class TestTheRewriterDoesNotDefuseAnEarnedGoodbye:
    """V2 — AND THE STAGE WAS MANUFACTURING THE DEFECT IT IS BLAMED FOR.

    The spec cites "That's the fit. That's the base." as a whole turn — two templates,
    no information — and asks for a structural fix to certainty phrasing. Measured across
    six runs in four sweeps, every instance was identical and none came from the model:

        model  ->  "Have fun tonight."     a correct, warm farewell
        after  ->  "That's the base."      `defuse_premature_closure`'s swap table

    The user had asked to lock the outfit in and she had locked it. `user_closed` already
    guards a farewell the user has earned; a LOCK earns one on the same logic — he has
    said the outfit is finished, so there is no outfit left to hold open for an accessory
    beat.

    A NARROWING, not a new rewrite. One more condition under which the riskiest stage in
    the codebase declines to fire — the only direction this file's history recommends.
    """

    FAREWELL = "Have fun tonight."

    def test_a_farewell_after_a_lock_survives(self):
        from controller.response_rewriter import defuse_premature_closure

        assert defuse_premature_closure(self.FAREWELL, [], outfit_locked=True) == self.FAREWELL

    def test_a_farewell_after_a_close_still_survives(self):
        """The guard that already existed. Asserted so the new one cannot replace it."""
        from controller.response_rewriter import defuse_premature_closure

        assert defuse_premature_closure(self.FAREWELL, [], user_closed=True) == self.FAREWELL

    def test_an_UNLOCKED_premature_farewell_is_still_defused(self):
        """THE FALSE-POSITIVE HALF, and the behaviour that must not regress. Nothing is
        settled, no accessory raised, no camera covered — the stage exists for exactly
        this turn and must still fire on it."""
        from controller.response_rewriter import defuse_premature_closure

        assert defuse_premature_closure(self.FAREWELL, []) != self.FAREWELL

    def test_the_swap_target_is_the_thing_the_spec_complains_about(self):
        """Names the causal chain in an assertion rather than a comment: unlocked, the
        stage produces the exact string V2 cites."""
        from controller.response_rewriter import defuse_premature_closure

        assert "that's the base" in defuse_premature_closure(self.FAREWELL, []).lower()


class TestThePredicatesNeverRaise:
    """This module's contract: a predicate returns a bool and never raises into the
    caller. `has_camera_limitation` shipped as `bool(text) and bool(RE.search(text))` —
    no isinstance — so a non-string reached `re.search` and raised TypeError.

    Currently swallowed by `detect_reopened_after_lock`'s try, which is exactly why it
    was invisible: the contract was broken and nothing could tell.
    """

    @pytest.mark.parametrize("junk", [None, "", 123, [], {}, 0, False, 3.7, object()])
    def test_junk_returns_false_rather_than_raising(self, junk):
        from controller.coaching_keywords import (
            has_camera_limitation,
            has_perishable_claim,
            is_currency_query,
            is_lock_signal,
            states_purchase_restraint,
        )

        for fn in (
            is_lock_signal,
            has_camera_limitation,
            is_currency_query,
            has_perishable_claim,
            states_purchase_restraint,
        ):
            assert fn(junk) is False, f"{fn.__name__} on {junk!r}"

    def test_they_still_fire_on_the_real_thing(self):
        """A predicate that returns False for everything also passes the test above."""
        from controller.coaching_keywords import (
            has_camera_limitation,
            has_perishable_claim,
            is_currency_query,
            is_lock_signal,
            states_purchase_restraint,
        )

        assert is_lock_signal("locked.")
        assert has_camera_limitation("One thing I can't call from here.")
        assert is_currency_query("what's he wearing these days")
        assert has_perishable_claim("Cable knits are having a moment.")
        assert states_purchase_restraint("i don't like replacing stuff that still works")
