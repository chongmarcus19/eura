"""E3 and E4 — purchase restraint, and resolving a recap before locking it.

Together because §0a of the plan ties them: E1a, E2, E3 and E4 all fire in the
recap-and-lock endgame, and on E4's own evidence run two of them give contradictory
instructions. PRECEDENCE, fixed once and asserted here:

    E4's resolving beat fires FIRST, inside the turn that accepts the recap — resolving
    a contradictory row is part of ACCEPTING the recap, not a reopening of it.
    E2's silence begins after it.
    E3 is upstream of both and cannot mint a purchase inside an E4 beat.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import states_purchase_restraint
from controller.item_state import (
    ACCEPTED,
    OWNED,
    ItemState,
    unresolved_recap_items,
)


def _row(name, key, *, stance=ACCEPTED, variant=None, replacement=False):
    return ItemState(
        name=name,
        key=key,
        ownership=OWNED,
        stance=stance,
        wants_variant=variant,
        wants_replacement=replacement,
        first_turn=1,
        last_turn=1,
    )


class TestAStatedRestraintIsRecognised:
    """`coach-workwear-warm-fc5cf2b8`: he owns a durable chore jacket, is not buying a
    blazer or coat, values not replacing things — and gets sold heavyweight flannel."""

    @pytest.mark.parametrize(
        "said",
        [
            "i don't like replacing stuff that still works",
            "i don't really buy much",
            "i try not to spend on clothes",
            "i'm not a big shopper",
            "i wear things until they fall apart",
            "trying to buy less this year",
            "i already have too much stuff",
        ],
    )
    def test_a_standing_disposition_is_caught(self, said):
        assert states_purchase_restraint(said), said

    @pytest.mark.parametrize(
        "said",
        [
            # THE FALSE-POSITIVE HALF. None of these is a standing disposition, and
            # reading them as one would suppress advice a genuine gap deserves.
            "what should i buy",
            "what's worth buying to go over it",
            "i don't own a field jacket",
            "i don't wear a watch",
            "i don't like brown with navy",
            "i don't like how the boots look",
            # A DECLINE OF ONE PURCHASE IS NOT A DISPOSITION. `_REJECT_CUE_RE` owns this
            # one; conflating them would make a single "no" silence every later
            # recommendation in the session.
            "i'm not sure i want to buy one just for this",
        ],
    )
    def test_it_is_not_a_general_no_detector(self, said):
        assert not states_purchase_restraint(said), said


class TestARecapRowThatIsTwoGarments:
    """E4. `white knit` is `owned + ACCEPTED + wants_variant="lighter cream"` — he owns
    one version and wants another, and his recap names it without saying which.

    NO TEXT ANALYSIS. The contradiction is already in the row, and `wants_variant` was
    landing correctly the whole time with nothing reading it at recap.
    """

    def test_the_evidence_row_is_flagged(self):
        states = {"white:knit:sweater": _row("white knit", "white:knit:sweater", variant="lighter cream")}
        assert [st.name for st in unresolved_recap_items(states)] == ["white knit"]

    def test_a_wants_replacement_row_is_flagged_too(self):
        states = {"grey::hoodie": _row("grey hoodie", "grey::hoodie", replacement=True)}
        assert unresolved_recap_items(states)

    def test_an_ordinary_recap_is_not_flagged(self):
        """THE FALSE-POSITIVE HALF, and it is the one that decides whether this ships.
        Firing on a normal lock would turn every recap into an interrogation."""
        states = {
            "navy::chinos": _row("navy chinos", "navy::chinos"),
            "brown:chelsea:boot": _row("brown chelsea boots", "brown:chelsea:boot"),
        }
        assert unresolved_recap_items(states) == []

    def test_a_row_he_has_not_accepted_is_not_in_the_recap(self):
        """`wants_variant` on something he never put in the outfit is a shopping note,
        not an ambiguity about tonight."""
        states = {
            "white:knit:sweater": _row(
                "white knit", "white:knit:sweater", stance="unconsidered", variant="lighter cream"
            )
        }
        assert unresolved_recap_items(states) == []

    def test_it_is_scoped_to_the_occasion(self):
        """A two-occasion session must not read the wedding knit back into the dinner."""
        st = _row("white knit", "white:knit:sweater", variant="lighter cream")
        st.occasion = "wedding"
        assert unresolved_recap_items({"k": st}, "wine bar") == []
        assert unresolved_recap_items({"k": st}, "wedding")


class TestThePrecedenceInTheEndgame:
    """§0a. The combined case: a recap, a lock-as-request and an unresolved row in ONE
    turn. Written so neither E2 nor E4 can be proved by dodging the other."""

    def test_the_unresolved_row_is_visible_on_the_lock_turn(self):
        """E4 fires INSIDE the accepting turn — it must be readable at the moment the
        lock arrives, not one turn later."""
        from controller.coaching_keywords import is_lock_signal

        said = "ok so navy chinos, white knit, brown chelsea boots — can we lock that in as the final version?"
        assert is_lock_signal(said)
        states = {
            "navy::chinos": _row("navy chinos", "navy::chinos"),
            "white:knit:sweater": _row("white knit", "white:knit:sweater", variant="lighter cream"),
        }
        assert [st.name for st in unresolved_recap_items(states)] == ["white knit"]

    def test_e3_cannot_mint_a_purchase_inside_an_e4_beat(self):
        """§0a item 3, as an assertion rather than a sentence in a plan (CD board #29).

        The resolving beat ASKS which garment he means. Once restraint is on the record,
        the answer to "which one" must not arrive as "buy the other one" — so the
        restraint section and the resolve section must be able to render together, and
        the restraint copy must forbid the sell.
        """
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS, _PROMPT_SECTIONS

        ctx = {"unresolved_rows": ["white knit — he owns this one"], "purchase_restraint": True}
        assert _CONDITIONAL_SECTIONS["recap_unresolved"](ctx)
        assert _CONDITIONAL_SECTIONS["purchase_restraint"](ctx)
        restraint = _PROMPT_SECTIONS["purchase_restraint"]
        assert "Nothing" in restraint and "try it first" in restraint.lower()

    def test_the_resolve_section_says_it_is_not_a_reopening(self):
        """The precedence has to be in the copy, or the model resolves the row and then
        keeps going — which is E2's defect arriving through E4's door."""
        body = __import__("prompts.eura_coaching_system", fromlist=["_PROMPT_SECTIONS"])._PROMPT_SECTIONS[
            "recap_unresolved"
        ]
        assert "not a reopening" in body.lower()
        assert "one beat" in body.lower() or "one sentence" in body.lower()
