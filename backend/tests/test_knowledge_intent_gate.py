"""A shopping turn must not lose the fashion knowledge layer (prod 2026-09-01).

    USER: Yes find me some
    [PIPELINE] stage=knowledge_select | entries=0 | skipped=non_fashion_intent | intent=general_chat
    [TextMode] shop cards attached | products=5

Five products narrated with the fashion layer switched off. The classification is deliberate —
the bare-confirm intercept routes "Yes find me some" to `general_chat` so the general-chat handler
answers and social mode stays armed — but `general_chat` is not in `_KNOWLEDGE_INTENTS`.

The fix is a SECOND context key read only by the selector. `_primary_intent` also drives the
`not_an_outfit_turn` prompt section, the read-delivery gate, density mode and the assembly
telemetry, so these pin that it does not move.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.mira_controller import MiraController
from services.fashion.knowledge_selector import select_knowledge


def _ctl(intent, params=None, pending_shop=None):
    c = object.__new__(MiraController)
    c._pipeline_metrics = {"intent": intent, "params": params or {}}
    c._pending_shop = pending_shop
    return c


def test_a_shop_confirm_classified_social_still_selects_knowledge():
    """The exact prod turn: general_chat carrying the classifier's shop intercept."""
    c = _ctl("general_chat", {"shop_offer_confirm": True})
    assert c._knowledge_intent() == "shop_for_item"


def test_a_bridge_followup_counts_too():
    c = _ctl("general_chat", {"bridge_followup": True})
    assert c._knowledge_intent() == "shop_for_item"


def test_a_turn_that_actually_fired_a_search_counts_whatever_the_classifier_said():
    """The load-bearing tell. However a turn was labelled, one that ran a product search is a
    turn about clothes."""
    c = _ctl("general_chat", {}, pending_shop={"query": "hoodies"})
    assert c._knowledge_intent() == "shop_for_item"


def test_a_genuinely_social_turn_is_left_alone():
    """Social mode is separately load-bearing — "I love you" must not become a shopping turn."""
    c = _ctl("small_talk", {})
    assert c._knowledge_intent() == "small_talk"


def test_an_ordinary_coaching_intent_passes_through_unchanged():
    c = _ctl("fashion_question", {})
    assert c._knowledge_intent() == "fashion_question"


# A transcript is required for the selector to have anything to match on — with an empty context
# it returns [] whatever the intent, so a test without one would pass for the wrong reason.
_CTX = {"transcript": "find me streetwear hoodies"}


def test_the_selector_honours_the_override():
    """End of the wire: the gate that returned [] in prod now returns entries."""
    ctx = {**_CTX, "_primary_intent": "general_chat", "knowledge_intent": "shop_for_item"}
    assert select_knowledge(ctx) != [], "the knowledge layer is still off on a shopping turn"


def test_the_selector_still_skips_a_real_social_turn():
    """Same transcript, no override — proves the previous test passed on the override and not on
    the transcript."""
    ctx = {**_CTX, "_primary_intent": "general_chat", "knowledge_intent": "general_chat"}
    assert select_knowledge(ctx) == []


def test_without_the_override_that_same_turn_is_still_skipped():
    """The prod state, pinned: this is what shipped five products with the layer off."""
    ctx = {**_CTX, "_primary_intent": "general_chat"}
    assert select_knowledge(ctx) == []


def test_the_override_does_not_touch_primary_intent():
    """`_primary_intent` drives the not_an_outfit_turn section, the read-delivery gate and density
    mode. Rewriting it to fix the selector would have moved all three."""
    c = _ctl("general_chat", {"shop_offer_confirm": True})
    assert c._pipeline_metrics["intent"] == "general_chat"
