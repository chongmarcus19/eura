"""Reference cards: which pieces she named, and in what order they reach the phone.

The gate is the whole feature. Transport, contract and both renderers already existed for shop
cards — what is new is deciding that THIS coaching turn named pieces worth a picture, WHICH ones,
and what order they read in.

Every rejection here was found against real replies rather than reasoned about — the corpus of
288 Pass-7 transcripts for the gate shapes, and the 2026-08-19 production logs for the extraction
defects (a card is only as good as the phrase behind it).
"""

from __future__ import annotations

import re
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import utils.config as cfg
from controller.handlers.chat_handlers import ChatHandlersMixin
from services.mart import reference_card as rc
from services.mart.reference_card import (
    MAX_REFERENCE_CARDS,
    SLOT_ORDER,
    Outcome,
    extract_garments,
    recent_user_text,
    resolve_reference_cards,
    slot_of,
)

ROW = {
    "title": "Camp Collar Shirt in Sea Salt",
    "brand": "Taylor Stitch",
    "image_url": "https://cdn.example.com/camp-collar.jpg",
    "product_url": "https://www.taylorstitch.com/products/camp-collar",
}


def _img(title: str) -> str:
    """A row's image url derived from its title.

    THE CARD NO LONGER CARRIES `title` OR `brand` (2026-08-26): the label is Eura's own phrase,
    and the brand went entirely, so `item_name` can no longer tell you WHICH ROW selection
    picked. Every row-selection test below still needs to say that — gender, age, lane, the
    constraint fallback — so the picture, which is the one field left, carries the identity.
    """
    return "https://cdn.example.com/" + re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") + ".jpg"


def _row(title="Item", brand="Brand"):
    return {**ROW, "title": title, "brand": brand, "image_url": _img(title)}


def _picked(cards) -> list[str]:
    """The titles of the rows that won, read back off the pictures. See `_img`."""
    return [c["image_url"] for c in cards]


@pytest.fixture
def on(monkeypatch):
    """Flag on, index answering with one usable row per lookup unless a test overrides it."""
    monkeypatch.setattr(cfg, "EURA_VISUAL_CARDS_ENABLED", True, raising=False)
    monkeypatch.setattr(rc, "_spec_for", lambda phrase: object())

    def _rows(fn):
        monkeypatch.setattr("services.shopify.query.query_local_products", fn)

    _rows(lambda spec, **kw: [ROW])
    return _rows


# ---------------------------------------------------------------------------
# 1. MULTI-ITEM. A four-piece outfit answered with one card reads as broken.
# ---------------------------------------------------------------------------


def test_every_piece_she_names_is_extracted():
    """Prod, 2026-08-19: this exact reply produced ONE card. `_extract_offered_garment` returns a
    single noun because it arms a single shop search — the wrong shape for an outfit."""
    got = extract_garments("grey or black fitted tee, dark jeans or chinos, and a light jacket.")
    assert got == ["black fitted tee", "dark jeans", "chinos", "light jacket"]


def test_alternatives_are_kept_not_deduped():
    """ "jeans or chinos" is two options for one slot. Collapsing them throws away a choice she
    deliberately offered; the caller groups them instead."""
    assert extract_garments("Dark jeans or chinos work.") == ["dark jeans", "chinos"]


def test_the_same_piece_twice_is_one_card():
    got = extract_garments("A heavyweight tee — and keep the tee tucked in.")
    assert got == ["heavyweight tee"]


# ---------------------------------------------------------------------------
# 2. ORDER. Head-to-toe, alternatives for one slot adjacent.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "phrase,slot",
    [
        ("beanie", "head"),
        ("light jacket", "outer"),
        ("boxy knit", "mid"),
        ("black fitted tee", "base"),
        ("wide-leg trousers", "bottom"),
        ("suede loafer", "feet"),
        ("leather belt", "accent"),
    ],
)
def test_slot_of_places_a_garment_on_the_body(phrase, slot):
    assert slot_of(phrase) == slot


def test_slot_order_is_head_to_toe():
    i = SLOT_ORDER.index
    assert i("head") < i("outer") < i("mid") < i("base") < i("bottom") < i("feet") < i("accent")


@pytest.mark.asyncio
async def test_cards_come_back_head_to_toe_with_alternatives_adjacent(monkeypatch):
    """The ordering requirement, end to end: she names the BOTTOMS FIRST and the strip still
    reads top-down, with the two bottoms sitting next to each other.

    The list order IS the contract — no slot field rides on the wire — so this asserts the order
    itself. The fake echoes the spec's query back as the title, making each card traceable to the
    garment that produced it.
    """
    monkeypatch.setattr(cfg, "EURA_VISUAL_CARDS_ENABLED", True, raising=False)
    monkeypatch.setattr(
        "services.shopify.query.query_local_products",
        lambda spec, **kw: [{**ROW, "title": spec.query}],
    )
    reply = "Dark jeans or chinos on the bottom, a fitted tee up top, and a light jacket."
    assert [slot_of(p) for p in extract_garments(reply)] == ["bottom", "bottom", "base", "outer"], (
        "precondition: she named the bottoms first"
    )

    cards = await resolve_reference_cards(reply, "what should i wear")
    assert [c["item_name"] for c in cards] == ["light jacket", "fitted tee", "dark jeans", "chinos"]


@pytest.mark.asyncio
async def test_the_cap_never_splits_a_slot(on, monkeypatch):
    """Showing "jeans" without the "chinos" she offered beside it turns a choice into an
    instruction. If a whole slot will not fit under the cap, the slot is dropped, not halved."""
    monkeypatch.setattr(rc, "MAX_REFERENCE_CARDS", 3)
    on(lambda spec, **kw: [_row()])
    cards = await resolve_reference_cards(
        "A light jacket, a fitted tee, and dark jeans or chinos or trousers.",
        "dress me",
    )
    # jacket + tee = 2; the three-strong bottom slot would make 5, so it is dropped whole.
    assert len(cards) == 2


# ---------------------------------------------------------------------------
# 3. Defects found in the 2026-08-19 production logs.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reply,expected,why",
    [
        ("Casual works — dark jeans or chinos.", "dark jeans", "em dash is a modifier boundary"),
        ("Here's a direction: dark trousers.", "dark trousers", "colon is a modifier boundary"),
        ("Dive bar is easy — jeans work.", "jeans", "no modifier survives the dash"),
    ],
)
def test_punctuation_ends_a_modifier_run(reply, expected, why):
    """Prod produced `works dark jeans` and `direction dark trousers` — a word she never used as
    a modifier, polluting the title match. Sentence terminators alone were not enough."""
    assert extract_garments(reply)[0] == expected, why


def test_dress_code_is_not_a_dress():
    """Prod, twice, on a men's wedding thread: "do you know the dress code?" extracts `dress`.
    Only the interrogative gate stopped a man being shown a dress — luck, not design."""
    assert extract_garments("September wedding — do you know the dress code?") == []


def test_a_position_word_is_not_a_piece():
    """She ends almost every outfit reply with "and something on top". `top` is in GARMENT_NOUNS
    but names nothing here, and carding it showed a random shirt."""
    assert extract_garments("A fitted tee and something on top.") == ["fitted tee"]


def test_a_swap_cards_the_replacement_not_the_replaced():
    """ "Swap the sneakers for a loafer" — the sneakers are what he is already wearing, and no
    possessive marks them."""
    assert extract_garments("Swap the sneakers for a loafer.") == ["loafer"]


def test_a_garment_he_owns_is_skipped_but_its_neighbours_are_not():
    got = extract_garments("Your navy knit works — pair it with dark jeans.")
    assert got == ["dark jeans"]


# ---------------------------------------------------------------------------
# 4. The gates, per garment.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_recap_of_his_own_fit_cards_nothing(on):
    cards = await resolve_reference_cards(
        "Perfect. That's your fit — graphic tee, wide cargos, chunky sneakers.",
        "i've got a graphic tee and some wide cargos",
    )
    assert cards == []


@pytest.mark.asyncio
async def test_a_recap_with_a_typographic_apostrophe_is_still_a_recap(on):
    """Eura's output uses U+2019. The first cut of this gate matched nothing in 288 replies."""
    cards = await resolve_reference_cards(
        # The U+2019 here is the ENTIRE POINT — do not "fix" it to an ASCII quote.
        "You’re all set then — graphic tee, wide cargos, chunky sneakers.",  # noqa: RUF001
        "sounds good",
    )
    assert cards == []


@pytest.mark.asyncio
async def test_a_question_about_his_wardrobe_cards_nothing(on):
    assert await resolve_reference_cards("What shoes are you working with?", "flannel and jeans") == []


@pytest.mark.asyncio
async def test_the_gate_is_per_garment_not_per_reply(on):
    """He named chinos, so those are his — but the loafer beside them is still a recommendation.
    A single reply-level verdict would have thrown the loafer away with the chinos."""
    cards = await resolve_reference_cards(
        "Those chinos work — add a suede loafer.",
        "what goes with my chinos",
    )
    assert len(cards) == 1


@pytest.mark.asyncio
async def test_a_recommendation_survives_a_recap_phrase_in_another_sentence(on):
    cards = await resolve_reference_cards("That's the base. Add a leather belt.", "flannel and jeans")
    assert len(cards) == 1


@pytest.mark.asyncio
async def test_flag_off_is_a_hard_stop(monkeypatch):
    monkeypatch.setattr(cfg, "EURA_VISUAL_CARDS_ENABLED", False, raising=False)

    def _explode(*a, **kw):
        raise AssertionError("looked up a product with the flag off")

    monkeypatch.setattr("services.shopify.query.query_local_products", _explode)
    assert await resolve_reference_cards("A polo would work.", "hi") == []


@pytest.mark.asyncio
async def test_a_reply_naming_nothing_never_touches_the_database(on):
    def _explode(*a, **kw):
        raise AssertionError("queried the index for a reply with no garment in it")

    on(_explode)
    assert await resolve_reference_cards("Layering is about proportion, not bulk.", "how do i layer") == []


@pytest.mark.asyncio
async def test_one_failing_lookup_does_not_cost_the_others(on):
    """Lookups run concurrently; one raising must not take the strip down with it."""
    calls = {"n": 0}

    def _flaky(spec, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("pool exhausted")
        return [ROW]

    on(_flaky)
    cards = await resolve_reference_cards("A fitted tee and dark jeans.", "dress me")
    assert len(cards) == 1, "the survivor still cards"


# ---------------------------------------------------------------------------
# 5. Supply and shape.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_card_carries_exactly_the_whitelisted_fields(on):
    cards = await resolve_reference_cards("A camp collar shirt would work here.", "drinks")
    assert set(cards[0]) == {"item_name", "image_url"}, "the internal slot key must not survive onto the card"
    assert "price" not in cards[0] and "source" not in cards[0]
    # THE OFFER FIELDS, asserted absent by name rather than only by the set equality above, so
    # a future field addition cannot quietly re-open the storefront (2026-08-26, CD board 13).
    assert "product_url" not in cards[0], "the card is a picture, never an offer"
    assert "brand" not in cards[0], "a visible brand on every card is a mismatch waiting to happen"
    # And the label is HER phrase, not the SKU title — the title is where the brand lives.
    assert cards[0]["item_name"] == "camp collar shirt"


@pytest.mark.asyncio
async def test_an_empty_index_is_no_card_not_an_empty_one(on):
    on(lambda spec, **kw: [])
    assert await resolve_reference_cards("A camp collar shirt works.", "hi") == []


@pytest.mark.asyncio
async def test_rows_with_no_image_card_nothing(on):
    """The picture IS the card."""
    on(lambda spec, **kw: [{**ROW, "image_url": ""}])
    assert await resolve_reference_cards("A camp collar shirt works.", "hi") == []


@pytest.mark.asyncio
async def test_the_subtype_is_asked_for_first_then_dropped(on):
    """`canonical_category` is a FAMILY — "camp collar shirt" and "work shirt" are both `shirt` —
    so without a title filter the row is whichever shirt sorted first. But an over-specific
    subtype must degrade to the right family rather than to silence."""
    calls: list[list[str] | None] = []

    def _q(spec, **kw):
        calls.append(kw.get("title_tokens"))
        return [] if kw.get("title_tokens") else [ROW]

    on(_q)
    cards = await resolve_reference_cards("A camp collar shirt would work.", "drinks")
    assert calls == [["camp", "collar"], None], "narrow first, then wide"
    assert len(cards) == 1, "degraded to the family rather than to silence"


def test_best_row_prefers_the_title_that_carries_her_modifiers():
    rows = [
        {"title": "Work Shirt // Indigo", "image_url": "https://a/1.jpg"},
        {"title": "Blue Chambray Camp Collar Shirt", "image_url": "https://a/2.jpg"},
    ]
    assert rc._best_row(rows, "camp collar shirt")["title"] == "Blue Chambray Camp Collar Shirt"


def test_the_spec_carries_an_explicit_colour_to_the_query():
    assert rc._spec_for("olive trousers").constraints.get("color") == "olive"
    assert rc._spec_for("trousers").constraints == {}


# ---------------------------------------------------------------------------
# 6. The novelty window and the handler seam.
# ---------------------------------------------------------------------------


def test_recent_user_text_includes_the_current_turn():
    """add_to_history runs AFTER the handler, so this turn is not in history yet."""
    assert "chinos" in recent_user_text("what goes with my chinos", [])


def test_recent_user_text_reads_only_the_user_side():
    """Her own prior turns are excluded: she may have suggested the piece last turn and be
    elaborating now, and folding her words in would gate the feature on itself."""
    text = recent_user_text("ok", [{"user": "i have jeans", "mira": "try a camp collar shirt"}])
    assert "jeans" in text and "camp collar" not in text


def test_outcome_tokens_are_stable():
    """Grep keys in Railway, not internal names — the only instrument that can size v2."""
    assert (Outcome.CARDED, Outcome.NOT_NOVEL, Outcome.NO_GARMENT) == ("carded", "not_novel", "no_garment")


class _Probe(ChatHandlersMixin):
    def __init__(self, *, pending=False, gender="men", history=None):
        self.state = types.SimpleNamespace(
            shop_pending_offered=pending, shop_pending_item=None, conversation_history=history or []
        )
        self._tier1_memory = {"known_facts": {"clothing_gender": gender}}


@pytest.mark.asyncio
async def test_the_seam_returns_the_strip(on):
    cards = await _Probe()._maybe_reference_cards("A fitted tee and dark jeans.", "drinks tonight")
    assert len(cards) == 2


@pytest.mark.asyncio
async def test_the_seam_stands_down_when_a_shop_turn_owns_the_surface(on):
    def _explode(*a, **kw):
        raise AssertionError("looked up a product while a shop offer was armed")

    on(_explode)
    assert await _Probe(pending=True)._maybe_reference_cards("A knit would work.", "hi") == []


@pytest.mark.asyncio
async def test_the_seam_normalises_the_profile_gender(on):
    """An unnormalized 'female' would be dropped downstream and silently serve the men's lane."""
    seen: dict = {}

    def _capture(spec, **kw):
        seen.update(kw)
        return [ROW]

    on(_capture)
    await _Probe(gender="female")._maybe_reference_cards("A knit would work here.", "hi")
    assert seen.get("gender") == "women"


@pytest.mark.asyncio
async def test_the_seam_uses_the_history_for_novelty(on):
    probe = _Probe(history=[{"user": "i already have a camp collar shirt", "mira": "noted"}])
    assert await probe._maybe_reference_cards("A camp collar shirt would work.", "what else") == []


@pytest.mark.asyncio
async def test_the_seam_swallows_everything(on, monkeypatch):
    """A card must never cost the answer. This is the outermost guard on the coaching path."""

    async def _boom(*a, **kw):
        raise RuntimeError("resolver exploded")

    monkeypatch.setattr(rc, "resolve_reference_cards", _boom)
    assert await _Probe()._maybe_reference_cards("A knit would work.", "hi") == []


@pytest.mark.asyncio
async def test_the_seam_survives_a_controller_with_no_state(on):
    probe = _Probe()
    probe.state = None
    assert len(await probe._maybe_reference_cards("A knit would work here.", "hi")) == 1


def test_the_cap_is_a_real_number():
    assert MAX_REFERENCE_CARDS >= 4, "a full outfit is three or four slots plus an alternative"


# ---------------------------------------------------------------------------
# 7. The card has to make sense for what she SAID, not just for the garment family.
#    Both of these were found by testing situations rather than mechanics.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_wide_fallback_will_not_contradict_her_modifiers(on):
    """ "insulated parka" returned a LIGHTWEIGHT field parka and "merino knit" returned a SHORT
    SLEEVE knit — on a snow trip. The narrow pass AND-s every modifier so it misses often, and the
    fallback used to take whatever sorted first in the family. A card that contradicts the advice
    it illustrates is worse than no card."""
    on(lambda spec, **kw: [] if kw.get("title_tokens") else [_row(title="Lightweight Field Parka")])
    assert await resolve_reference_cards("You'll want an insulated parka.", "snow trip") == []


@pytest.mark.asyncio
async def test_the_wide_fallback_keeps_a_partial_modifier_match(on):
    """The rule is at least ONE modifier, not all of them — otherwise "black fitted tee" loses its
    card to a title that says black but not fitted, which is a perfectly good illustration."""
    on(lambda spec, **kw: [] if kw.get("title_tokens") else [_row(title="Pocket T-Shirt ~ Black")])
    cards = await resolve_reference_cards("A black fitted tee works.", "drinks")
    assert _picked(cards) == [_img("Pocket T-Shirt ~ Black")]


@pytest.mark.asyncio
async def test_a_bare_garment_still_takes_any_row_in_the_family(on):
    """With no modifiers there is nothing to contradict, so any trouser illustrates "trousers"."""
    on(lambda spec, **kw: [_row(title="Officer Trousers")])
    assert len(await resolve_reference_cards("Trousers would work.", "dinner")) == 1


@pytest.mark.asyncio
async def test_a_womens_product_never_reaches_a_mens_profile(on):
    """546 of 9,903 men/unisex rows in the live index are titled "Women's" — stores that tag
    nothing inherit the brand default for their whole catalogue. Showing a man a "Women's Wool
    Cruiser Coat" is the most obviously wrong card this feature can produce."""
    on(lambda spec, **kw: [_row(title="Women's Wool Long Cruiser Coat"), _row(title="Mariner Coat")])
    cards = await resolve_reference_cards("A wool coat would work.", "cold out")
    assert _picked(cards) == [_img("Mariner Coat")]


@pytest.mark.asyncio
async def test_an_all_womens_result_cards_nothing_for_a_man(on):
    on(lambda spec, **kw: [_row(title="Women's Wool Cruiser Coat")])
    assert await resolve_reference_cards("A wool coat would work.", "cold out") == []


@pytest.mark.asyncio
async def test_the_gender_guard_runs_the_other_way_too(on):
    """ "Women's" contains "men's" as a substring — a naive men pattern would strip every women's
    row from a women's profile."""
    on(lambda spec, **kw: [_row(title="Women's Wool Cruiser Coat"), _row(title="Men's Mackinaw")])
    cards = await resolve_reference_cards("A wool coat would work.", "cold out", gender="women")
    assert _picked(cards) == [_img("Women's Wool Cruiser Coat")]


# ---------------------------------------------------------------------------
# 8. The shelf has to match the lane, and the modifier rule has to tell a constraint
#    from a silhouette. Both found on the phone, not in a unit test.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "mods,must",
    [
        (["chunky"], []),
        (["oversized", "boxy"], []),
        (["wide-leg"], []),
        (["insulated"], ["insulated"]),
        (["merino"], ["merino"]),
        (["waterproof"], ["waterproof"]),
        (["black"], ["black"]),
        (["leather"], ["leather"]),
        (["dark", "chunky"], ["dark"]),
    ],
)
def test_a_constraint_is_not_a_silhouette(mods, must):
    """ "insulated parka" answered with a LIGHTWEIGHT parka argues against the advice. "chunky
    sneaker" answered with an ordinary sneaker is merely less specific — and requiring the word
    dropped it entirely, because no title in the index says "chunky"."""
    assert rc.constraint_modifiers(mods) == must


@pytest.mark.asyncio
async def test_a_silhouette_modifier_still_falls_back_to_the_family(on):
    on(lambda spec, **kw: [] if kw.get("title_tokens") else [_row(title="Basketball Sneaker")])
    cards = await resolve_reference_cards("A chunky sneaker finishes it.", "streetwear fit")
    assert _picked(cards) == [_img("Basketball Sneaker")]


@pytest.mark.asyncio
async def test_a_constraint_modifier_still_blocks_the_family(on):
    on(lambda spec, **kw: [] if kw.get("title_tokens") else [_row(title="Lightweight Field Parka")])
    assert await resolve_reference_cards("You want an insulated parka.", "snow trip") == []


@pytest.mark.asyncio
async def test_the_shelf_follows_the_stated_aesthetic(on):
    """The Belstaff miss. Both rows are tees and both match the word "graphic"; only one is on a
    streetwear shelf, and that is the half the user actually noticed."""
    on(
        lambda spec, **kw: [
            _row(title="Competition Momentum Graphic Tee", brand="Belstaff"),
            _row(title="Classic Logo Graphic Tee", brand="Kith"),
        ]
    )
    cards = await resolve_reference_cards("A graphic tee works.", "make me a streetwear outfit")
    assert _picked(cards) == [_img("Classic Logo Graphic Tee")], "the Kith row, on the streetwear shelf"


@pytest.mark.asyncio
async def test_the_shelf_follows_the_occasion_when_no_aesthetic_is_stated(on):
    on(
        lambda spec, **kw: [
            _row(title="Cargo Pant", brand="Stüssy"),
            _row(title="Officer Trouser", brand="Drake's"),
        ]
    )
    cards = await resolve_reference_cards("Dark trousers would work.", "what do I wear to a wedding")
    assert _picked(cards) == [_img("Officer Trouser")], "the Drake's row, for a wedding"


@pytest.mark.asyncio
async def test_a_turn_with_no_lane_keeps_the_querys_own_order(on):
    """Stating no lane must not invent one — the first row stands."""
    on(lambda spec, **kw: [_row(title="A", brand="Belstaff"), _row(title="B", brand="Kith")])
    cards = await resolve_reference_cards("A tee works.", "what should I wear tonight")
    assert _picked(cards) == [_img("A")], "the first row stands"


@pytest.mark.asyncio
async def test_the_lane_ranks_and_never_filters(on):
    """21 brands is a small index. A hard lane filter empties most categories, and an on-family
    off-lane card beats no card."""
    on(lambda spec, **kw: [{**ROW, "title": "Heritage Tee", "brand": "Belstaff"}])
    cards = await resolve_reference_cards("A graphic tee works.", "make me a streetwear outfit")
    assert len(cards) == 1, "off-lane is a demotion, not an exclusion"


@pytest.mark.asyncio
async def test_a_childrens_product_never_reaches_an_adult(on):
    """Prod served a "Kith Baby Sunset Palm Graphic Tee" to an adult asking for streetwear."""
    on(lambda spec, **kw: [_row(title="Kith Baby Sunset Palm Graphic Tee"), _row(title="Classic Tee")])
    cards = await resolve_reference_cards("A graphic tee works.", "streetwear fit")
    assert _picked(cards) == [_img("Classic Tee")]


def test_cargos_are_a_garment():
    """Streetwear vocabulary the shared noun set did not carry — "wide-leg cargos" extracted
    nothing at all, while "cargo pants" worked only because `pants` is the noun."""
    assert extract_garments("Wide-leg cargos and a graphic tee.") == ["wide-leg cargos", "graphic tee"]
