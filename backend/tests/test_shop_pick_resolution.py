"""C2 — a purchase deictic resolves to a product, or asks once.

The motivating instance, `0ce28fd8` (`shop_cam_source_it`), in full, because the turn that ships
the wrong link is not the turn that lost the referent:

    T1  five hoodies shown; she asks "more graphic-forward, or keep it subtle like the Wrangler?"
    T2  "yeah that one -- does anyone have it under two hundred"
    T3  (a hiccup)
    T4  "ok, send me the link"
        -> "The Stussy motif hoodie is right there on your screen. $140, direct from Stussy."

The Stussy is `products[0]` in narration order. A user who meant the $63 Wrangler is handed a link
for a hoodie costing more than twice as much, in a sentence with no hedge in it.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.shop_pick import clarification_line, resolve_shop_pick  # noqa: E402

#: The stash exactly as `0ce28fd8` T1 narrated it, through `_compact_shop_products`.
_STASH = [
    {
        "brand": "Wrangler",
        "source": "Irvine Tack & Western Wear",
        "title": "Wrangler Men's Graphic Long Sleeve Hoodie - Burnt Olive",
        "price": "$63.00",
    },
    {"brand": "Stüssy", "source": "Stüssy", "title": "MOTIF PRINT HOODIE", "price": "$140.00"},
    {
        "brand": "Rockstar Original",
        "source": "Rockstar Original",
        "title": "Amina Heather Grey Distressed Graphic Hoodie",
        "price": "$35.00",
    },
]

_HER_TWO = "Stüssy at $140 is still your cleanest option. The Wrangler in burnt olive is $63. Which one's calling you?"


class TestTheGoverningInstance:
    def test_send_me_the_link_after_an_unresolved_deictic_is_ambiguous(self):
        """`0ce28fd8` T4. She named two rows and asked him to choose; he said "send me the link"
        without choosing. There is no product here, and shipping one is shipping a guess."""
        pick, ambiguous = resolve_shop_pick("ok, send me the link", _STASH, her_last_turn=_HER_TWO)
        assert ambiguous is True
        assert pick is None

    def test_the_clarification_names_brands_not_ordinals(self):
        """This is a voice product. "The first one" is a memory test over a list he heard thirty
        seconds ago; the brand is the handle people actually use."""
        line = clarification_line(_STASH)
        assert "Wrangler" in line and "Stüssy" in line
        assert "first" not in line.lower() and "second" not in line.lower()


class TestItDoesNotNagOnAResolvedReferent:
    """A clarification on a clear turn is worse than the defect it prevents -- it costs a turn on
    every legitimate purchase, and there are far more of those. Each of these resolved WRONGLY in
    the first draft of the rule, and each one is a phrasing a real user produces constantly."""

    def test_he_names_the_brand_himself(self):
        pick, ambiguous = resolve_shop_pick("send me the stussy link", _STASH, her_last_turn=_HER_TWO)
        assert ambiguous is False
        assert pick["brand"] == "Stüssy"  # unicode fold: he types "stussy", the row says "Stüssy"

    def test_she_named_exactly_one_row_last_turn(self):
        """The ordinary good path: she picks, he says yes. The possessive is why this failed at
        first -- "Wrangler's" tokenised as one word and never reached "Wrangler"."""
        pick, ambiguous = resolve_shop_pick(
            "ok, send me the link", _STASH, her_last_turn="The Wrangler's your pick, honestly."
        )
        assert ambiguous is False
        assert pick["brand"] == "Wrangler"

    def test_a_price_identifies_a_row(self):
        pick, _ = resolve_shop_pick("send me the link for the $63 one", _STASH, her_last_turn=_HER_TWO)
        assert pick["brand"] == "Wrangler"

    def test_a_stash_of_one_is_never_ambiguous(self):
        pick, ambiguous = resolve_shop_pick("send me the link", _STASH[:1])
        assert ambiguous is False and pick["brand"] == "Wrangler"

    def test_the_garment_word_resolves_nothing(self):
        """Five hoodies. "Send me the hoodie link" names the category, not a product -- and a
        resolver that took it as a hit would return the first row, which IS the defect."""
        _, ambiguous = resolve_shop_pick("send me the hoodie link", _STASH, her_last_turn=_HER_TWO)
        assert ambiguous is True

    def test_naming_two_is_ambiguous_not_first_match(self):
        _, ambiguous = resolve_shop_pick("wrangler or stussy?", _STASH, her_last_turn=_HER_TWO)
        assert ambiguous is True


class TestItNeverCostsThePurchase:
    def test_no_stash_is_not_ambiguity(self):
        """Nothing to resolve against is the pre-existing path and must stay exactly as it was."""
        assert resolve_shop_pick("send me the link", []) == (None, False)
        assert resolve_shop_pick("send me the link", None) == (None, False)

    def test_it_never_raises(self):
        assert resolve_shop_pick(None, [{"brand": None}, {"title": None}])[1] in (True, False)
        assert resolve_shop_pick("x", ["not a dict", 7]) == (None, False)


# ----------------------------------------------------------------------------------------------
# The routing half. The module above is a rule; this is the assertion that the rule RUNS on the
# turn it was written for. Every item in this round that shipped and did nothing had a green unit
# test beside it -- `_phantom_recapture_repair` was green for a whole phase with one caller the
# target turn never reached -- so a resolver without this test is a resolver with no evidence.
# ----------------------------------------------------------------------------------------------
import types  # noqa: E402

from controller.handlers.chat_handlers import ChatHandlersMixin  # noqa: E402


def _purchase_self(monkeypatch, stash, her_last, llm=None):
    import controller.eura_persona as eura_persona

    monkeypatch.setattr(eura_persona, "get_system_prompt", lambda *a, **k: "SYS")

    async def _llm(prompt, max_tokens, temperature, system_message):
        _llm.prompt = prompt
        return {"response": "The Stüssy motif hoodie is right there on your screen. $140."}

    async def _bcc(_):
        return ""

    me = types.SimpleNamespace()
    me.modality = "voice"
    me.persona_llm = types.SimpleNamespace(analyze_with_text_async=llm or _llm)
    me._build_coaching_context = _bcc
    me._get_taste_context_block = lambda: ""
    me.state = types.SimpleNamespace(
        shop_pending_item=None,
        shop_pending_offered=False,
        last_shop_products=stash,
        conversation_history=([{"user": "u", "mira": her_last}] if her_last else []),
        shop_pick_clarified=False,
    )
    me._handle_general_chat = ChatHandlersMixin._handle_general_chat.__get__(me)
    return me, (llm or _llm)


class TestTheResolverRunsOnTheTurn:
    async def test_the_governing_turn_asks_instead_of_guessing(self, monkeypatch):
        """`0ce28fd8` T4, through the handler. Pre-fix this returned the Stussy line; the assertion
        that it now asks is what makes this red on main rather than merely absent from it."""
        me, _ = _purchase_self(monkeypatch, _STASH, _HER_TWO)
        out = await me._handle_general_chat({"product_purchase_intent": True}, "ok, send me the link", {})
        assert "Wrangler" in out["response"] and "Stüssy" in out["response"]
        assert "$140" not in out["response"]  # no link, no price, no guess
        assert me.state.shop_pick_clarified is True

    async def test_it_asks_once_and_then_fails_open(self, monkeypatch):
        """A user who answers the question and still cannot be resolved needs a link, not a second
        question. The second pass lands on the pre-existing behaviour, which is where we started."""
        me, llm = _purchase_self(monkeypatch, _STASH, _HER_TWO)
        await me._handle_general_chat({"product_purchase_intent": True}, "ok, send me the link", {})
        out = await me._handle_general_chat({"product_purchase_intent": True}, "the link", {})
        assert "$140" in out["response"]  # she answers rather than asking again

    async def test_a_resolved_pick_is_named_to_the_model(self, monkeypatch):
        """The round's measured principle: a constraint handing the model something concrete from
        the artifact wins, one naming a category loses. "The product they mean" is a category."""
        me, llm = _purchase_self(monkeypatch, _STASH, "The Wrangler's your pick, honestly.")
        await me._handle_general_chat({"product_purchase_intent": True}, "ok, send me the link", {})
        assert "Wrangler" in llm.prompt and "$63.00" in llm.prompt

    async def test_the_fallback_uses_the_resolved_row_not_products_zero(self, monkeypatch):
        """`_purchase_fallback_line` reads `products[0]` positionally, so it has the same defect
        the LLM path had and needed the same fix.

        Resolved to the STUSSY here, deliberately, and not to the Wrangler: the Wrangler is row 0
        of this stash, so a Wrangler assertion would pass identically with the fix reverted and
        prove nothing. (Worth recording that this cuts against the transcript one way: on
        `0ce28fd8` the Wrangler WAS row 0 and she still said Stussy, so the shipped defect came
        from the model, not from this fallback. The fallback is fixed because it is the same bug
        one branch over, not because it caused that turn.)"""

        async def _dead(*a, **k):
            raise RuntimeError("LLM down")

        me, _ = _purchase_self(monkeypatch, _STASH, "The Stüssy is the one, honestly.", llm=_dead)
        out = await me._handle_general_chat({"product_purchase_intent": True}, "ok, send me the link", {})
        assert "Stüssy" in out["response"]
        assert "Irvine" not in out["response"] and "$63" not in out["response"]
