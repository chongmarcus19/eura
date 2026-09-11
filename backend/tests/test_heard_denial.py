"""The heard-item writer must not create an owned row from a DENIAL.

BOARD #157, from the post-Phase-G validation wave, run `correction_ownership` warm-aeaf2ad8. The
correction added the garment it denied:

    USER:  i never said i owned chelsea boots
    EURA:  You're right, my bad. What shoes do you have besides the work boots?
    STATE: owns carpenter pants, brown flannel shirt, white tee, brown work boots, chore jacket,
           CHELSEA BOOTS  | unengaged chelsea boots

She adapted in SPEECH and the state went the other way. Two separate causes, both fixed here:

1. `_NOT_OWN_CUE_RE` had no `never` family at all. It covered "I don't own it" and nothing that
   corrects HER — "I never said I owned it" — which is the form a user actually uses, and which
   contains the literal words `owned chelsea boots`.
2. THE WRITER NEVER ASKED. `denied_here` has existed since T2 (2026-08-25) and `item_extractor`
   has called it ever since; `conversational_entry_service` only ever asked about DIVESTMENT.
   Divestment and denial are different claims — the garment existed and is gone, versus it was
   never there — and the divestment vocabulary does not cover a plain denial. Same shape as C2
   and V4 gap 2: the rule was written and the call site that needed it did not reach it.

WHY IT OUTRANKS THE ERROR STRING, per #157: distillation actually writes to memory as of this
round, so a denial recorded as ownership now persists across sessions and returns in session two
as a high-confidence fact.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.item_state import denied_here  # noqa: E402
from services.memory.conversational_entry_service import _denied_here  # noqa: E402


class TestTheDenialIsRecognised:
    @pytest.mark.parametrize(
        "transcript,item",
        [
            # The wave's utterance, verbatim. This is the one that shipped the defect.
            ("i never said i owned chelsea boots", "chelsea boots"),
            ("i never owned chelsea boots", "chelsea boots"),
            ("i never had chelsea boots", "chelsea boots"),
            ("i never said i had chelsea boots", "chelsea boots"),
            # Already covered before this change; here so a future edit cannot drop them.
            ("i don't own chelsea boots", "chelsea boots"),
            ("i don't have chelsea boots", "chelsea boots"),
        ],
    )
    def test_a_denial_is_a_denial(self, transcript, item):
        assert denied_here(transcript, item)

    @pytest.mark.parametrize(
        "transcript,item",
        [
            ("i owned chelsea boots for years", "chelsea boots"),
            ("i said i owned chelsea boots", "chelsea boots"),
            ("i wear the chelsea boots most days", "chelsea boots"),
        ],
    )
    def test_an_affirmation_is_not(self, transcript, item):
        """`never` must not swallow the ordinary past tense — "I owned it for years" is
        ownership, and a cue that fired on it would delete a real garment."""
        assert not denied_here(transcript, item)

    def test_the_denial_is_scoped_to_the_clause_naming_the_garment(self):
        """The whole reason `denied_here` splits clauses rather than reading the sentence: a
        denial of one garment must not deny a different one mentioned beside it."""
        t = "i never owned chelsea boots but i do have the brown work boots"
        assert denied_here(t, "chelsea boots")
        assert not denied_here(t, "brown work boots")


class TestWhatMayOverturnTheCloset:
    """Round 2 (L10), found on the real extractor path: "i don't have a good white oxford, find me
    one" overturned the closet's owned row and session end archived the shirt he owns."""

    @pytest.mark.parametrize(
        "t",
        [
            "i don't have a good white oxford, find me one",
            "i don't have a decent white oxford",
            "i haven't got a proper white oxford",
            "i need to buy a white oxford",
            "i'd need to get a white oxford",
        ],
    )
    def test_a_quality_gap_or_a_need_does_not_overturn_the_closet(self, t):
        assert not denied_here(t, "white oxford shirt", closet=True)
        assert denied_here(t, "white oxford shirt")  # the heard writer still declines to write it

    @pytest.mark.parametrize(
        "t",
        [
            "i don't have a white oxford",
            "i don't own a white oxford, find me one",
            "i don't own a white oxford, i'd need to buy one",
            "i never owned a white oxford",
        ],
    )
    def test_a_plain_denial_still_corrects_the_closet(self, t):
        assert denied_here(t, "white oxford shirt", closet=True)

    @pytest.mark.parametrize(
        "said,still_owned",
        [
            ("i don't have a good white oxford, find me one", True),
            ("i don't have a white oxford", False),
        ],
    )
    def test_the_extractor_seam(self, said, still_owned):
        """Where the real run went wrong: a model `not_owned` landing on the closet's owned row."""
        import controller.item_extractor as ie
        from controller.item_state import NOT_OWNED, OWNED, ItemState

        existing = ItemState(
            name="white oxford shirt", key="white:oxford:shirt", ownership=OWNED, raised_by=ie.RAISED_BY_CLOSET
        )
        row = ItemState(name="white oxford", key="white:oxford:shirt", ownership=NOT_OWNED)
        ie._apply_ownership(existing, row, said)
        assert (existing.ownership == OWNED) is still_owned


class TestTheWriterActuallyAsks:
    """The half that was missing. The cue could have been perfect and the row would still have
    been written, because this writer only asked about divestment."""

    def test_the_wrapper_reaches_the_one_implementation(self):
        assert _denied_here("i never said i owned chelsea boots", "chelsea boots")

    def test_it_never_raises_and_defaults_to_writing(self):
        """A memory write must never die on this question. Returning False means "not denied",
        which preserves today's behaviour rather than silently dropping a real garment."""
        for bad in (None, "", 7, [], {}):
            assert _denied_here(bad, bad) is False


class TestTheContrastiveEdgeIsDeliberate:
    def test_a_denial_followed_by_an_affirmation_still_denies(self):
        """KNOWN AND CHOSEN, not overlooked. "I never said I owned them but I do have them"
        returns True because the first clause matches the cue and names the garment —
        `divested_here` has the identical shape on "I sold it but I kept it".

        Over-denying is the safe direction here and the asymmetry is the argument: refusing to
        write an ownership row is recoverable, because he can say it again next turn. Writing a
        denial AS ownership is what corrupts durable state, and as of this round that state
        survives the session."""
        assert denied_here("i never said i owned chelsea boots but i do have them", "chelsea boots")
