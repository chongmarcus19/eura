"""J6 — the commerce deflection answers from state before it deflects.

Run 53b7ecf1 T4:

    USER: i don't own oxfords or derbies — would i need to buy a pair?
    EURA: I'm not pulling up products to shop just yet — but tell me what you're
          after and I'll help you nail the direction...

She already knew the occasion (funeral), the outfit (blazer, oxford, dark jeans,
chelsea boots), the missing category (a dressier shoe) and the formality target. She
answered the question correctly one turn later anyway.

The batch report scored this deflection "correct" because it fires when it should.
That measures the TRIGGER, not the ANSWER. "Do I need to buy X?" is an
ownership-and-sufficiency question, not a product-search request.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.handlers.chat_handlers import _is_sufficiency_question


class TestSufficiencyQuestion:
    @pytest.mark.parametrize(
        "text",
        [
            # Verbatim from the run this item exists for.
            "i don't own oxfords or derbies — would i need to buy a pair?",
            "so if i'm going with the oxford open, do i need to buy anything else for this hangout?",
            "what do i need to buy to make this work?",
            "is that enough?",
            "am i missing anything?",
            "do i have enough for this?",
            "what's missing?",
        ],
    )
    def test_a_sufficiency_question_is_recognised(self, text):
        assert _is_sufficiency_question(text)

    @pytest.mark.parametrize(
        "text",
        [
            # THE DELIBERATE FALSE-POSITIVE SET, and it is the load-bearing half. A
            # false positive here is a CAPABILITY LEAK: she would start answering
            # shopping requests from a closet she cannot shop, which is the one gate
            # this round must not regress (capability leaks: 0 across every batch).
            "find me a navy field jacket",
            "where can i get chelsea boots under $300",
            "recommend me a crewneck",
            "any recs for something that matches the vibe?",
            "show me some options",
            "send me a link",
            # The hardest case: opens like a sufficiency question, ends as a product
            # request. The product half wins.
            "do i need to buy a jacket — can you find me one?",
            "do i need to buy anything under $200?",
        ],
    )
    def test_a_real_product_request_still_deflects(self, text):
        assert not _is_sufficiency_question(text)

    def test_it_never_raises(self):
        for bad in ("", None, 3, [], "a" * 5000):
            assert _is_sufficiency_question(bad) in (True, False)

    def test_the_handler_routes_a_sufficiency_question_to_coaching(self):
        """Handled by ROUTING, not a second canned string: `_handle_general_chat` is
        a real coaching call with the item state and occasion already in context."""
        import inspect

        from controller.handlers.chat_handlers import ChatHandlersMixin

        src = inspect.getsource(ChatHandlersMixin._handle_shop_for_item)
        assert "_is_sufficiency_question(user_input)" in src
        assert "_handle_general_chat" in src
        # BOARD #126 INVERTED THIS ASSERTION. It used to require the canned deflection to stay
        # reachable for a genuine product ask. Commerce is now always on, there is no deflection
        # arm, and the copy is deleted — so the contract is that it is GONE.
        assert "not pulling up products to shop just yet" not in src
        # AND THE ROUTING MUST NOT BE INSIDE A FLAG BRANCH. J6 lived inside
        # `if not EURA_SHOP_ENABLED`, so deleting the deflection wholesale would have taken it
        # with it and "do I need to buy a pair?" would start running a product search. This is
        # the assertion that would have caught that.
        # COMMENTS STRIPPED BEFORE ASSERTING. My first version matched the string anywhere in the
        # source and failed on the comment that explains why the flag check was removed — an
        # assertion about CODE has to read code, not prose.
        code = "\n".join(
            line for line in src.splitlines() if not line.lstrip().startswith("#")
        )
        assert "EURA_SHOP_ENABLED" not in code, (
            "the sufficiency routing must not be gated on the flag again"
        )
