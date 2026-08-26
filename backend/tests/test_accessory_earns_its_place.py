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
