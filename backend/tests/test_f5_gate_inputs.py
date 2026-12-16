"""F5 — the card gates read pre-rewrite text; the user hears the post-rewrite line.

CONFIRMED INDEPENDENTLY OF D1. Handlers run at `eura_controller:1533`; `begin_rewrite_capture`
and the whole chain run at `:1573+`. `resolve_reference_cards` is called from inside the
handlers, so `_is_interrogative`, `_is_recap`, `_is_generic_rule` and `_is_novel` all evaluate
text the user may never hear — while `trim_incomplete_tail` and `reduce_em_dash_density` can
delete or re-punctuate the very sentence they keyed on. Run 3's puffer card is the case: the
event was classified `interrogative` on a trailing question that existed only in raw.

F5'S CONDITIONAL HALF IS VOID. It read "if the raw capture is sound, the rewriter is generating
new content, and run 6's premature closure originates after rewriting". D1 established that the
capture was STALE — `captured` was never reset, so three early-return paths reported the previous
turn's `resp_raw`. There was no verbatim duplication to substitute for. F5 is the gate-input
defect only, and this file is the whole of it.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.reference_card import reconcile_cards  # noqa: E402


class TestACardSurvivesOnlyIfItsGarmentDid:
    def test_the_trailing_question_case(self):
        """Run 3, in shape. The raw line carried a question naming the puffer; the chain cut
        the severed tail; the card stayed."""
        raw_cards = [{"item_name": "the puffer"}]
        shipped = "Really relaxed, and the stripe keeps it sharp."
        assert reconcile_cards(raw_cards, shipped) == []

    def test_a_garment_that_shipped_keeps_its_card(self):
        cards = [{"item_name": "the navy polo"}]
        shipped = "The navy polo is clean but the chinos are wide. Straight leg."
        assert reconcile_cards(cards, shipped) == cards

    def test_matching_is_on_the_head_noun_because_the_chain_rewords(self):
        """ "the navy polo" can ship as "that polo" and it is the same garment. Matching the
        whole phrase would drop a card for a garment she plainly named."""
        assert reconcile_cards([{"item_name": "the navy polo"}], "That polo is clean.")

    def test_plurals_match_either_way(self):
        assert reconcile_cards([{"item_name": "white sneakers"}], "The sneaker is the problem.")
        assert reconcile_cards([{"item_name": "a sneaker"}], "Those sneakers are the problem.")

    def test_an_unparseable_phrase_is_kept_not_dropped(self):
        """Under-firing is the chosen failure mode: dropping a card on a parse miss removes a
        visual the user was meant to see, and the gate cannot tell that from a real absence."""
        assert reconcile_cards([{"item_name": ""}], "Anything at all.") == [{"item_name": ""}]

    def test_an_empty_shipped_line_drops_everything(self):
        """A turn that shipped nothing cannot have named a garment, whatever the raw said."""
        assert reconcile_cards([{"item_name": "the puffer"}], "") == []
        assert reconcile_cards([{"item_name": "the puffer"}], "   ") == []

    def test_no_cards_is_not_an_error(self):
        assert reconcile_cards(None, "anything") == []
        assert reconcile_cards([], "anything") == []


class TestTheFloorAsksRatherThanApproves:
    """F2 — `eura_controller`'s empty-after-rewrite floor defaulted to "You're good.", an
    unconditional endorsement produced by the one code path that exists because everything else
    already went wrong. On a turn whose look failed that is the governing defect wearing the
    error boundary's clothes."""

    @staticmethod
    def _floor_code() -> str:
        """The floor block with COMMENTS STRIPPED. My first version scanned raw text and
        tripped on the comment explaining the change — a test that fails on its own
        documentation teaches people to delete the documentation."""
        src = (Path(__file__).parent.parent / "controller" / "eura_controller.py").read_text()
        block = src.split("stage=empty_after_rewrite")[0][-2200:]
        return "\n".join(line for line in block.splitlines() if not line.lstrip().startswith("#"))

    def test_the_endorsement_is_gone_from_the_floor(self):
        assert "You're good." not in self._floor_code(), (
            "the floor still ships an unconditional endorsement on a turn that emptied"
        )

    def test_the_recap_is_still_tried_first(self):
        """It is made of things HE told us, so it cannot invent a garment — that reasoning is
        unchanged and only the generic fallback moved."""
        floor = self._floor_code()
        assert "render_recap" in floor
        assert floor.index("render_recap") < floor.index("I didn't catch that")

    def test_a_failed_look_gets_the_repair_line_not_the_generic_ask(self):
        """The repair says what went wrong and carries [LOOK], so the ask is actionable. A
        generic "say it again" on a failed look is an ask the user cannot act on either."""
        floor = self._floor_code()
        assert "repair_line" in floor and "may_claim_outfit" in floor
