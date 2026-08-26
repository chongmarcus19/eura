"""
Board Problem 7 — purchase facilitation.

When products were narrated on a PRIOR turn, an anaphoric purchase request ("how do I buy it",
"where can I get that", "link me that one") must route to general_chat (NOT fire a new search for
a product already on screen). Gated on products_shown; new-search language ("find me more options")
must still reach shop_for_item.

Covers: the classifier fast-path intercept + predicate, the state stash lifecycle (fire-time clear
/ non-empty write), and the commerce_purchase prompt section render + numbered-list injection.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from controller.intent_classifier import (
    _is_purchase_facilitation,
    _try_regex_fast_path,
)


# ----------------------------------------------------------------------------------------------
# Predicate — anaphoric purchase intent vs. new-search language
# ----------------------------------------------------------------------------------------------
class TestPurchaseIntentPredicate:
    @pytest.mark.parametrize(
        "text",
        [
            "how do I buy it",
            "how do i order this",
            "how can I get that",
            "where can I get that",
            "where do i buy this",
            "can you buy that for me",
            "could you order that one for me",
            "link me that one",
            "send me the link",
            "what's the link",
            "I'll take it",
            "i will take that",
            "I want the first one",
            "i want that one",
            "buy it for me",
            "cop that one",
            "add it to my cart",
        ],
    )
    def test_matches_purchase_intent(self, text):
        assert _is_purchase_facilitation(text) is True, f"{text!r} should be purchase intent"

    @pytest.mark.parametrize(
        "text",
        [
            "find me more options",
            "show me other ones",
            "what else is out there",
            "get me a similar one",
            "something different",
            "find me another jacket",
            "can you find me more like that",
            # bare new-search requests with no prior product reference
            "find me a jacket",
            "where can I get a good overshirt",
            "recommend me a crewneck",
        ],
    )
    def test_rejects_new_search_language(self, text):
        assert _is_purchase_facilitation(text) is False, f"{text!r} must stay a new search"


# ----------------------------------------------------------------------------------------------
# Fast-path intercept — gated on products_shown
# ----------------------------------------------------------------------------------------------
class TestPurchaseFastPath:
    @pytest.mark.parametrize(
        "text",
        [
            "how do I buy it",
            "where can I get that",
            "can you buy that for me",
            "link me that one",
            "I'll take it",
            "I want the first one",
        ],
    )
    def test_intercepts_to_general_chat_when_products_shown(self, text):
        result = _try_regex_fast_path(text, products_shown=True)
        assert result is not None, f"{text!r} should be intercepted when products_shown"
        assert result[0]["intent"] == "general_chat"
        assert result[0]["params"].get("product_purchase_intent") is True

    @pytest.mark.parametrize(
        "text",
        [
            "find me more options",
            "show me other ones",
            "what else is out there",
        ],
    )
    def test_new_search_not_intercepted_even_when_products_shown(self, text):
        # These must fall through the purchase intercept so they can still reach shop_for_item.
        result = _try_regex_fast_path(text, products_shown=True)
        got = result[0]["intent"] if result else None
        assert got != "general_chat" or not (result and result[0]["params"].get("product_purchase_intent")), (
            f"{text!r} must not be intercepted as purchase intent"
        )

    def test_where_can_i_get_that_is_a_new_search_without_products(self):
        # Regression guard: with nothing shown, "where can I get that" is NOT purchase
        # facilitation — it falls to the normal shop path (hits the shop_for_item regex).
        result = _try_regex_fast_path("where can I get that", products_shown=False)
        got = result[0]["intent"] if result else None
        assert got != "general_chat", "without products shown this should not intercept to general_chat"

    def test_purchase_phrase_not_intercepted_without_products(self):
        result = _try_regex_fast_path("how do I buy it", products_shown=False)
        # No products shown → the purchase intercept does not fire; "how do I buy it" is not a
        # shop regex match either, so the fast-path declines and the LLM decides.
        assert result is None or result[0]["params"].get("product_purchase_intent") is not True

    @pytest.mark.parametrize("text", ["how do I buy it", "where can I get that"])
    async def test_classify_intents_routes_purchase_via_snapshot(self, text):
        # Full classifier entry point (not just the regex helper): the products_shown snapshot key
        # must be threaded through classify_intents to the intercept. Fires pre-LLM, so no network.
        from controller.intent_classifier import classify_intents

        intents = await classify_intents(text, in_session_state={"products_shown": True})
        assert intents[0]["intent"] == "general_chat"
        assert intents[0]["params"].get("product_purchase_intent") is True


# ----------------------------------------------------------------------------------------------
# State stash lifecycle
# ----------------------------------------------------------------------------------------------
class TestStashLifecycle:
    def test_field_default_empty_and_reset_clears(self):
        from controller.session_state import SessionState

        s = SessionState(user_id="test-user")
        assert s.last_shop_products == []
        s.last_shop_products = [{"title": "x", "source": "Nordstrom", "price": "$90"}]
        s.clear_temporary_state()
        assert s.last_shop_products == []

    def test_compact_keeps_only_readback_fields(self):
        from controller.handlers.chat_handlers import _compact_shop_products

        # `source_type` joined _SHOP_STASH_FIELDS in 225920a (Problem 8 R2 FIX 2) so a later turn
        # can still frame a pick as secondhand — it rides along, None when the pick isn't resale.
        # `engine` joined it for the commerce batch (board NON-OUTFIT-SCENARIOS-2026-08-26 item 4):
        # which lane served the row, catalog or serpapi. Same shape — present, None when the
        # producer did not set it — because a stashed pick that cannot be attributed to a lane
        # cannot answer the first question anyone asks of a commerce artifact.
        raw = [
            {
                "title": "XX Chino",
                "brand": "Levi's",
                "source": "Nordstrom",
                "price": "$90",
                "product_url": "http://x",
                "image_url": "http://img",  # dropped
                "extra": "dropped",
            },
            {
                "title": "Vintage 501",
                "brand": "Levi's",
                "source": "Grailed",
                "source_type": "resale",
                "price": "$120",
                "product_url": "http://y",
                "image_url": "http://img2",  # dropped
            },
        ]
        out = _compact_shop_products(raw)
        assert out == [
            {
                "title": "XX Chino",
                "brand": "Levi's",
                "source": "Nordstrom",
                "source_type": None,
                "price": "$90",
                "product_url": "http://x",
                "engine": None,
            },
            {
                "title": "Vintage 501",
                "brand": "Levi's",
                "source": "Grailed",
                "source_type": "resale",
                "price": "$120",
                "product_url": "http://y",
                "engine": None,
            },
        ]

    def test_purchase_fallback_line_uses_stash(self):
        from controller.handlers.chat_handlers import _purchase_fallback_line

        line = _purchase_fallback_line([{"source": "Nordstrom", "price": "$90"}])
        assert "Nordstrom" in line and "$90" in line
        # Empty stash still yields a safe, non-empty hand-off.
        assert _purchase_fallback_line([]).strip() != ""
        assert _purchase_fallback_line(None).strip() != ""


# ----------------------------------------------------------------------------------------------
# Prompt — commerce_purchase section render + numbered list injection
# ----------------------------------------------------------------------------------------------
class TestCommercePurchasePrompt:
    def _ctx(self, **over):
        ctx = {"modality": "voice", "camera_active": False}
        ctx.update(over)
        return ctx

    def test_section_renders_only_when_products_shown_and_shop_enabled(self, monkeypatch):
        import prompts.eura_coaching_system as ecs

        monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)

        shown = self._ctx(
            products_shown=True,
            shop_products=[{"title": "XX Chino", "source": "Nordstrom", "price": "$90"}],
        )
        body_shown = ecs.build_coaching_prompt(shown, disable_knowledge_injection=True)
        assert "BUYING A PIECE YOU JUST SHOWED" in body_shown
        assert "1. XX Chino — Nordstrom, $90" in body_shown
        assert "{numbered_products}" not in body_shown  # token substituted

        absent = self._ctx(products_shown=False)
        body_absent = ecs.build_coaching_prompt(absent, disable_knowledge_injection=True)
        assert "BUYING A PIECE YOU JUST SHOWED" not in body_absent

    def test_section_suppressed_when_shop_disabled(self, monkeypatch):
        import prompts.eura_coaching_system as ecs

        monkeypatch.setattr(ecs, "_shop_enabled", lambda: False)
        ctx = self._ctx(products_shown=True, shop_products=[{"title": "x", "source": "y", "price": "$1"}])
        body = ecs.build_coaching_prompt(ctx, disable_knowledge_injection=True)
        assert "BUYING A PIECE YOU JUST SHOWED" not in body

    def test_numbered_formatter_shape(self):
        import prompts.eura_coaching_system as ecs

        out = ecs._format_shop_products_for_prompt(
            [
                {"title": "XX Chino Slim", "brand": "Levi's", "source": "Nordstrom", "price": "$90"},
                {"title": "Sid Pant", "brand": "Carhartt", "source": "Carhartt WIP", "price": "120"},
            ]
        )
        assert out.splitlines()[0] == "1. XX Chino Slim — Nordstrom, $90"
        assert out.splitlines()[1] == "2. Sid Pant — Carhartt WIP, ~120"
        # Degenerate inputs never raise.
        assert ecs._format_shop_products_for_prompt([]) == "(no products on screen)"
        assert ecs._format_shop_products_for_prompt(None) == "(no products on screen)"


# ----------------------------------------------------------------------------------------------
# Handler branch — _handle_general_chat with product_purchase_intent
#
# The classifier force-routes an anaphoric purchase turn to general_chat; the handler must answer
# from the stash WITHOUT firing a new search, and must not dead-end if the LLM is unavailable.
# Driven through a minimal fake `self` (the mixin only reaches a handful of attributes here).
# ----------------------------------------------------------------------------------------------
import types  # noqa: E402

from controller.handlers.chat_handlers import ChatHandlersMixin  # noqa: E402


def _purchase_chat_self(monkeypatch, llm):
    """Minimal mixin-self wired for the _handle_general_chat purchase branch: a controllable
    persona_llm, stubbed coaching-context/taste-block, a stash on state, and a recommend_products
    spy so a test can assert NO new search fires."""
    import controller.eura_persona as eura_persona
    import services.mart.recommend as rec_mod

    called = {"reco": False}

    async def _reco_spy(query, **kw):
        called["reco"] = True
        return []

    monkeypatch.setattr(eura_persona, "get_system_prompt", lambda *a, **k: "SYS")
    monkeypatch.setattr(rec_mod, "recommend_products", _reco_spy, raising=False)

    me = types.SimpleNamespace()
    me.modality = "voice"
    me.persona_llm = types.SimpleNamespace(analyze_with_text_async=llm)

    async def _bcc(_):
        return ""

    me._build_coaching_context = _bcc
    me._get_taste_context_block = lambda: ""
    me.state = types.SimpleNamespace(
        shop_pending_item=None,
        shop_pending_offered=False,
        last_shop_products=[{"title": "XX Chino", "source": "Nordstrom", "price": "$90"}],
        conversation_history=[],
    )
    me._handle_general_chat = ChatHandlersMixin._handle_general_chat.__get__(me)
    return me, called


class TestGeneralChatPurchaseBranch:
    async def test_answers_from_stash_without_new_search(self, monkeypatch):
        async def llm(prompt, max_tokens, temperature, system_message):
            # The handler must give the purchase branch more room than the 50-token chat cap.
            assert max_tokens > 50
            return {"response": "That one's on Nordstrom for about $90 — tap the card on your screen."}

        me, called = _purchase_chat_self(monkeypatch, llm)
        out = await me._handle_general_chat({"product_purchase_intent": True}, "how do I buy the first one?", {})

        assert "Nordstrom" in out["response"]
        assert out["data"] is None  # no product cards re-emitted
        assert called["reco"] is False  # CRITICAL: no new SerpAPI search fired

    async def test_llm_failure_falls_back_to_stash_line(self, monkeypatch):
        async def llm(prompt, max_tokens, temperature, system_message):
            raise RuntimeError("LLM down")

        me, called = _purchase_chat_self(monkeypatch, llm)
        out = await me._handle_general_chat({"product_purchase_intent": True}, "how do I buy it?", {})

        # Deterministic hand-off straight from the stash — never a dead end.
        assert "Nordstrom" in out["response"] and "$90" in out["response"]
        assert called["reco"] is False

    async def test_empty_llm_response_falls_back(self, monkeypatch):
        async def llm(prompt, max_tokens, temperature, system_message):
            return {"response": "   "}

        me, _ = _purchase_chat_self(monkeypatch, llm)
        out = await me._handle_general_chat({"product_purchase_intent": True}, "where can I get that?", {})
        assert out["response"].strip() != ""
        assert "Nordstrom" in out["response"]

    async def test_none_params_does_not_crash(self, monkeypatch):
        # Stage-1 hardening: params.get(...) is the first params deref in this handler; a None
        # params must not raise. A greeting short-circuits before the LLM, proving the guard alone.
        async def llm(*a, **k):
            return {"response": "unused"}

        me, _ = _purchase_chat_self(monkeypatch, llm)
        out = await me._handle_general_chat(None, "hello", {})
        assert isinstance(out, dict) and out.get("response")
