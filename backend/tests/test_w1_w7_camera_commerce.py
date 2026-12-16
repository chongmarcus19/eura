"""W1 + W7 — sourcing what she is looking at, and querying for what he asked for.

W1. When he shows her something and explicitly asks to source, price or identify it, she must not
answer as though he asked for an outfit check. `shop_on__shop_cam_source_it` T1: a product-page
screenshot plus "where can i get this", answered "I'm not seeing an outfit here. Show me what
you're wearing." Then at T4, after "ok, send me the link": "Still not sure what you're after. You
haven't named the piece yet." He named it by holding it up.

FOUR SEAMS, NOT THE TWO THE REPORT NAMED, and the two it missed fire FIRST:
  1. `_is_purchase_facilitation` force-routes "where can i get this" to general_chat whenever any
     prior turn narrated products -- before the regex table, regardless of flow state. "this" is
     in `_PURCHASE_OBJ`. The shop handler is never invoked at all.
  2. `_DEICTIC_RE` does not match a bare "this". So `_query_from_held_read` is unreachable for the
     exact phrasing the packs use -- which inverts the report's conclusion that the resolver "is
     correct and simply never gets control". With control, it still would not have fired.
  3. `shop_for_item` is flow_aware=False, so mid-flow it loses the deterministic path.
  4. `_camera_state_line` returns the NOT_CLOTHING repair 150 lines before dispatch, and
     `shop_for_item` is in neither exemption set.

W7. When commerce fires, the query must be constructed rather than scraped off the tail.
"clothing for client lunch" returned a chef's jacket, a Coolchecker chef shirt and black sesame
overalls to a PE associate; "clothing" returned an Affliction mystery bag.

AND THE ACCEPTANCE CRITERION IS NOT "EVERY QUERY HAS A GARMENT NOUN". That was the old floor and
it was removed deliberately (board id 8 P5) after deflecting four real prod requests the engine
answers well -- "some Sporty and Rich items", "skims tops", "just tops". Re-imposing it ships a
regression the team already paid for once. What replaces it: resolve from a garment phrase, a
brand, or the held read -- and when none resolve, DEFLECT rather than search the word "clothing".

ROUND 2 SHIPS BOTH UNCONDITIONALLY. Round 1 held them behind two coupled flags (W1 armed only
with W7, because W1 alone opens the camera-commerce path without the query fix that stops junk
cards). Marcus's rule is that a correction defaults on or has no flag, so the pair ships together
with no flag — the coupling is now structural: there is no configuration that runs one without
the other.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))


class TestNoFlagRemains:
    def test_the_round_1_flags_are_gone(self):
        from utils import config as c

        for name in ("EURA_CAM_INTENT_PRECEDENCE", "EURA_SHOP_QUERY_BUILD", "_CAM_INTENT_PRECEDENCE_REQUESTED"):
            assert not hasattr(c, name), f"{name} should have been removed with the flag"


class TestSeam2TheBareDemonstrative:
    """`where can i get this` has to reach the held read. It did not."""

    def test_the_phrasing_the_packs_use(self):
        from controller.handlers.chat_handlers import _BARE_DEICTIC_SOURCING_RE as R
        from controller.handlers.chat_handlers import _DEICTIC_RE as OLD

        for utterance in ("where can i get this", "how much is this", "what is this", "where can i buy it?"):
            assert R.search(utterance), utterance
            assert not OLD.search(utterance), f"{utterance!r} should have been the gap"

    def test_a_named_garment_does_not_take_this_path(self):
        """ "where can i get that jacket" NAMES its garment, so `_clean_shop_query` handles it and
        the held read is not needed. This path is only for when he names nothing."""
        from controller.handlers.chat_handlers import _BARE_DEICTIC_SOURCING_RE as R

        for utterance in ("where can i get that jacket", "what is that navy blazer", "where can i get this shirt"):
            assert not R.search(utterance), utterance

    def test_the_similarity_phrasing_still_belongs_to_the_old_expression(self):
        from controller.handlers.chat_handlers import _BARE_DEICTIC_SOURCING_RE as R
        from controller.handlers.chat_handlers import _DEICTIC_RE as OLD

        u = "find me something like this but cheaper"
        assert OLD.search(u) and not R.search(u)


class TestSeam4TheCameraStateExemption:
    def test_shop_for_item_is_exempt_and_the_read_intents_are_not(self):
        from controller.eura_controller import (
            _CAM_PRECEDENCE_EXEMPT,
            _CAMERA_STATE_HANDLED_BY_HANDLER,
        )

        assert "shop_for_item" in _CAM_PRECEDENCE_EXEMPT
        # Kept as a SEPARATE set: the other exempts the read intents; this exempts sourcing.
        assert "shop_for_item" not in _CAMERA_STATE_HANDLED_BY_HANDLER
        for intent in ("rate_outfit", "analyze_outfit", "coaching_read"):
            assert intent not in _CAM_PRECEDENCE_EXEMPT


class TestTheFifthSeamSourcingPhrasings:
    """Round 2 — the sourcing phrasings the shop table never covered, frame-gated."""

    @pytest.mark.parametrize(
        "said",
        [
            "how much is this",
            "who makes this",
            "where do i buy this",
            "what does this run",
            "is this worth it",
            "where would i find this one",
            "anything like this for less",
        ],
    )
    def test_with_a_frame_they_route_to_shop(self, said):
        from controller.intent_classifier import _try_regex_fast_path

        out = _try_regex_fast_path(said, frame_seen=True)
        assert out and out[0]["intent"] == "shop_for_item", said

    @pytest.mark.parametrize("said", ["how much is this", "is this worth it", "who makes this"])
    def test_without_a_frame_routing_is_unchanged(self, said):
        from controller.intent_classifier import _try_regex_fast_path

        out = _try_regex_fast_path(said, frame_seen=False)
        assert not (out and out[0]["intent"] == "shop_for_item"), said

    @pytest.mark.parametrize("said", ["how much is a good suit", "is it worth buying a trench"])
    def test_a_named_garment_is_not_this_seam(self, said):
        from controller.intent_classifier import _CAM_SOURCING_RE

        assert not _CAM_SOURCING_RE.search(said)


class TestW7QueryConstruction:
    @pytest.mark.parametrize(
        "utterance,expected",
        [
            # The two the report caught. Neither resolves to a garment or a brand, so neither
            # searches -- the deflection is the fix.
            ("clothing for client lunch", ""),
            ("clothing", ""),
            # Leading discourse markers are turn-taking, not search terms.
            ("now the boots", "boots"),
        ],
    )
    def test_the_reported_defects(self, utterance, expected):
        from controller.handlers.chat_handlers import _clean_shop_query

        assert _clean_shop_query(utterance) == expected

    @pytest.mark.parametrize(
        "utterance",
        ["skims tops", "just tops", "some Sporty and Rich items"],
    )
    def test_the_four_prod_requests_the_old_gate_deflected_still_search(self, utterance):
        """board id 8 P5. Re-imposing a garment-noun floor would break these again."""
        from controller.handlers.chat_handlers import _clean_shop_query

        assert _clean_shop_query(utterance).strip(), utterance

    def test_a_brand_that_opens_with_a_determiner_is_not_eaten(self):
        """ "the north face" is a brand. The determiner strip runs only after a discourse marker
        for exactly this reason."""
        from controller.handlers.chat_handlers import _clean_shop_query

        assert "north face" in _clean_shop_query("the north face jacket")

    def test_constraints_survive(self):
        from controller.handlers.chat_handlers import _clean_shop_query

        out = _clean_shop_query("find me a lightweight jacket for spring nothing over 200")
        assert "jacket" in out and "lightweight" in out

    def test_the_builder_returns_empty_rather_than_guessing(self):
        from controller.handlers.chat_handlers import _build_query_from_state

        assert _build_query_from_state("clothing for client lunch") == ""
        assert _build_query_from_state("now the boots") == "boots"
