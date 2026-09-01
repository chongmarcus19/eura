"""Post-calibration defect 5, prompt half — the post-acceptance accessory slot.

The occasion-switch run: the user ACCEPTS the gallery outfit (navy blazer, white
oxford, grey trousers, Chelseas) and Eura answers that a watch or a simple chain
would finish the neckline. Fifth live instance in four rounds, post-fix and
post-transport-repair.

Codex's diagnosis is the one that explains why detection keeps missing it: she
chooses the accessory first and generates a justification afterwards, so the
rationale is unconstrained by the garment and its wording mutates every time. The
detector half is in test_garment_facts.py; this is the half that matters more —
the order of operations, which is prompt-side.

The gate is the load-bearing part and is what these assert. Rendering this while a
look is still being BUILT would suppress accessory coaching that is good and wanted
(styling_knowledge 2e asks for it by name), so it must stay off until an outfit has
actually been accepted, and off again once the stricter sections take over.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS, _CORE_SECTIONS, _PROMPT_SECTIONS

GATE = _CONDITIONAL_SECTIONS["accessory_earns_its_place"]


def _ctx(accepted, **kw):
    return dict({"item_state": {"accepted": list(accepted)}}, **kw)


class TestGate:
    def test_renders_once_a_look_has_been_accepted(self):
        assert GATE(_ctx(["navy blazer", "white oxford", "grey trousers"]))

    @pytest.mark.parametrize("accepted", [[], ["navy blazer"], ["navy blazer", "white oxford"]])
    def test_silent_while_the_look_is_still_being_built(self, accepted):
        """One or two accepted pieces is a conversation in progress, not an outfit.

        Firing here would suppress the accessory coaching that is the right answer
        mid-build — explicitly not what this section touches.
        """
        assert not GATE(_ctx(accepted))

    @pytest.mark.parametrize("flag", ["outfit_locked", "user_closed"])
    def test_suppressed_once_a_stricter_section_owns_the_turn(self, flag):
        """`outfit_locked` and `conversation_closed` forbid strictly more than this.

        Two sections competing over the same turn is the failure `outfit_locked`'s
        own gate note warns about.
        """
        assert not GATE(_ctx(["a", "b", "c"], **{flag: True}))

    @pytest.mark.parametrize("ctx", ["not a dict", None, 17, {}, {"item_state": "junk"}])
    def test_never_raises_on_a_malformed_context(self, ctx):
        """A section gate runs on EVERY coaching turn and cannot assume its input types.

        An AttributeError inside prompt assembly becomes a generic api_error four
        frames away — the user hears "I'm having a temporary hiccup".
        """
        assert GATE(ctx) is False


class TestSection:
    def test_conditional_not_core(self):
        """The cached prefix is frozen; growth lands on the per-turn tail."""
        assert "accessory_earns_its_place" not in _CORE_SECTIONS
        assert "accessory_earns_its_place" in _CONDITIONAL_SECTIONS

    def test_says_name_the_deficiency_before_the_piece(self):
        body = _PROMPT_SECTIONS["accessory_earns_its_place"]
        assert "NAME THE DEFICIENCY FIRST" in body
        # Both halves of the exemplar pair — the justified addition and the reflexive
        # one. A rule with only the prohibition teaches her to say nothing.
        assert "45" in body  # no outerwear at 45 degrees — a real gap
        assert "finish the neckline" in body  # the reflexive one, verbatim from the run

    def test_does_not_ban_accessories_outright(self):
        body = _PROMPT_SECTIONS["accessory_earns_its_place"]
        assert "NOT A BAN ON ACCESSORIES" in body


class TestItRendersOnTheTurnsTheDefectActuallyFiredOn:
    """V1 (item 5) — THE COPY WAS NOT WRONG, IT WAS ABSENT.

    All five no-change contradictions in the 1,941-turn archive
    (`harness/tests/test_accessory_register.py` carries them verbatim) landed on turns with
    `accepted=0`: a photo verdict, nothing proposed and nothing agreed to, so the accepted-row
    count could never reach three and this section never rendered on a single turn where its
    defect fired. Three accepted rows and a read of a whole look are the same evidence — "I know
    what the outfit is" — arriving by two routes, and the gate only knew one of them.
    """

    #: The state on all five measured turns: a verdict delivered against THIS frame, nothing
    #: accepted yet. Frame hashes equal, because `is_read_delivery` is per-turn on purpose.
    _READ_TURN = {
        "item_state": {"accepted": []},
        "verdict": {"score": 7},
        "_primary_intent": "analyze_outfit",
        "verdict_frame_hash": "abc123",
        "current_frame_hash": "abc123",
    }

    def test_it_renders_on_a_read_delivery_with_nothing_accepted(self):
        assert GATE(dict(self._READ_TURN))

    def test_one_photo_does_not_switch_it_on_for_the_rest_of_the_session(self):
        """Board #2's C1/C2, and the reason this keys on `is_read_delivery` rather than on
        `verdict_present`: a verdict does not age, so a session-lived predicate would put every
        later turn — general chat included — into a section about the outfit he showed once."""
        stale = dict(self._READ_TURN, current_frame_hash="different")
        assert not GATE(stale)
        chatting = dict(self._READ_TURN, _primary_intent="general_chat")
        assert not GATE(chatting)

    @pytest.mark.parametrize("flag", ["outfit_locked", "user_closed"])
    def test_the_stricter_sections_still_win_on_a_read_turn(self, flag):
        assert not GATE(dict(self._READ_TURN, **{flag: True}))

    def test_a_text_turn_with_nothing_accepted_is_still_silent(self):
        """The mid-build suppression above is unchanged: widening the gate to a READ must not
        widen it to every turn, or it suppresses the accessory coaching 2e asks for by name."""
        assert not GATE(_ctx([]))


class TestTheThirdRegisterIsNamed:
    """The plan's behaviour half: three registers named explicitly in the sentence. The measured
    failing lines ship as NOT examples rather than invented ones — the sixth confirmation this
    round that the constraint quoting something concrete wins and the one naming a category
    loses."""

    #: Whitespace-normalised: the prompt wraps at ~78 columns, so a quoted line is split across
    #: newlines and an exact-substring assertion tests the wrapping rather than the copy.
    SECTION = " ".join(_PROMPT_SECTIONS["accessory_earns_its_place"].split())

    @pytest.mark.parametrize(
        "line",
        [
            "Throw a beaten canvas cap on top and you're there.",
            "Add a worn-in leather watch and you're there.",
            "Grab a plain leather belt in black or brown and you're set for tonight.",
        ],
    )
    def test_the_measured_failures_are_quoted_as_NOT_examples(self, line):
        assert line in self.SECTION

    def test_the_ruled_shape_ships_beside_them(self):
        """A NOT with no YES beside it is a ban she can obey by going silent, which is this
        item's own falsifier."""
        assert "If you've got a beaten canvas cap, throw it on." in self.SECTION

    def test_all_three_registers_are_named(self):
        for register in ("A CORRECTION", "AN OPTION", "NOTHING"):
            assert register in self.SECTION

    def test_it_still_does_not_ban_accessories(self):
        assert "THIS IS NOT A BAN ON ACCESSORIES" in self.SECTION
