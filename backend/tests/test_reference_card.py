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


def test_sentence_boundary_does_not_turn_chelsea_boots_into_a_verb():
    reply = (
        "Charcoal slim trousers, a cream ribbed crewneck, and dark leather Chelsea boots. "
        "The tonal contrast keeps it quiet but considered. Finish it with a simple silver watch; "
        "that neckline and those boots earn one clean piece of metal."
    )
    assert extract_garments(reply) == [
        "charcoal slim trousers",
        "cream ribbed crewneck",
        "dark leather chelsea boots",
        "simple silver watch",
    ]


def test_overcoat_is_an_outer_layer_not_an_unknown_full_body_piece():
    assert slot_of("camel overcoat") == "outer"


def test_comparative_suit_is_not_extracted_as_a_recommended_full_look():
    reply = "Navy trousers, a white oxford, camel blazer, and loafers keep it from looking like a suit."
    assert extract_garments(reply) == ["navy trousers", "white oxford", "camel blazer", "loafers"]


def test_monochrome_direction_reads_the_user_request_and_respects_negation():
    assert rc._outfit_monochrome_requested(
        "Charcoal from top to bottom. Add a merino crewneck and wool trousers.",
        "Create a minimal monochrome outfit.",
    )
    assert not rc._outfit_monochrome_requested(
        "Use contrasting colors.",
        "Keep it less monochrome this time.",
    )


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


def test_the_cap_is_a_real_number_and_bounds_the_strip():
    """BOTH BOUNDS NOW (2026-08-26). The lower one is the original: a full outfit is three or
    four slots and cutting it short turns an outfit into a fragment.

    The upper one is new, and it is CD's finding from the validation wave — `celebrity_decode`
    f75e9257 shipped SIX cards on turn 1 and five on turn 2, eleven pictures against two
    spoken sentences. Six was the ceiling and she reached it; nothing bounded volume. An
    illustration is glanced at rather than shopped, and a screen with six photographs on one
    sentence is its own failure whatever it is selling."""
    assert MAX_REFERENCE_CARDS >= 4, "a full outfit is three or four slots"
    assert MAX_REFERENCE_CARDS <= 4, "six pictures on one spoken sentence is its own failure"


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


# ---------------------------------------------------------------------------
# 9. A GARMENT SHE NAMED IS NOT A GARMENT SHE RECOMMENDED (2026-08-26).
#
# Four ways a card ended up illustrating the OPPOSITE of the sentence beside it. Three are
# extraction (she told him to omit it, she said he already owns it, the word is a description
# of another piece) and one is memory (the same photograph three turns running). Every case
# below was measured against the live extractor before the fix, and the ownership one is turn
# 4 of run coach-directness-warm-e1608fe5: "do i need to buy anything" -> "Nothing. You've got
# the white oxford, the navy polo, brown loafers." and three cards.
#
# THE FALSE-POSITIVE LIST COMES FIRST, per house policy. Suppressing a real recommendation is
# the failure that matters here — the visual channel is thin already, and a rule that eats good
# cards is worse than the defect it fixes.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reply,expected",
    [
        # NEGATION — she told him to leave it off.
        ("Lose the blazer. The shirt is doing the work.", ["shirt"]),
        ("Skip the watch.", []),
        ("Not the blazer for this one.", []),
        ("Don't wear the tie.", []),
        ("No blazer. A chore coat instead.", ["chore coat"]),
        # The comma does NOT end a verb-cued negation: all three are off.
        ("Lose the blazer, the tie and the pocket square.", []),
        # ATTRIBUTED OWNERSHIP — she said it is already his. Every item in the list, not just
        # the one next to the cue: the possessive lookback only ever reached the first.
        ("Nothing. You've got the white oxford, the navy polo, brown loafers.", []),
        ("You already own a navy blazer.", []),
        # A POSTMODIFIER, which a rightward span cannot see at all.
        ("The chore coat in your closet works here.", []),
        ("The navy blazer that you own is the move.", []),
        # A DESCRIPTION OF ANOTHER PIECE — same clause, same body slot, across a copula.
        ("Boots are the natural shoe for all of it.", ["boots"]),
        ("A loafer is the right shoe here.", ["loafer"]),
    ],
)
def test_a_garment_she_named_is_not_always_one_she_recommended(reply, expected):
    assert extract_garments(reply) == expected


@pytest.mark.parametrize(
    "reply,expected",
    [
        # THE ADVERBIAL CUES STOP AT A COMMA, because they are ambiguous. "No question" is not
        # a negated question and must not swallow the clause after it.
        ("No question, the navy blazer works.", ["navy blazer"]),
        # "leave" is deliberately not a negation cue: these are instructions ABOUT a piece.
        ("Leave the jacket open.", ["jacket"]),
        # `drop` needs its determiner — without it, it matches inside a silhouette word.
        ("A drop-shoulder tee works here.", ["drop-shoulder tee"]),
        # A DIFFERENT BODY SLOT IS A DIFFERENT PIECE, which is what keeps the copula rule from
        # eating real recommendations.
        ("A tee is fine under the jacket.", ["tee", "jacket"]),
        ("Dark jeans and a chore coat are the base.", ["dark jeans", "chore coat"]),
        # A copula in a LATER clause is not a predicate about the first garment.
        ("The chore coat is your outer layer, and boots finish it.", ["chore coat", "boots"]),
        # The plain recommendation this whole feature exists for.
        ("A camp collar shirt would work here.", ["camp collar shirt"]),
        ("Wide-leg cargos and a graphic tee.", ["wide-leg cargos", "graphic tee"]),
        # The backward span stops at the comma, so a piece in the PRIOR clause survives.
        ("You need a jacket, and the chore coat in your closet works.", ["jacket"]),
    ],
)
def test_the_suppressions_do_not_eat_a_real_recommendation(reply, expected):
    assert extract_garments(reply) == expected


@pytest.mark.asyncio
async def test_a_picture_he_has_already_seen_is_not_shown_again(on):
    """The same photograph three turns running. There was no card memory on session state at
    all, so the per-turn gate could not have known."""
    on(lambda spec, **kw: [_row(title="Mariner Coat")])
    cards = await resolve_reference_cards(
        "A wool coat would work.",
        "cold out",
        recent_card_images=[[_img("Mariner Coat")]],
    )
    assert cards == []


@pytest.mark.asyncio
async def test_a_repeat_demotes_the_row_rather_than_silencing_the_garment(on):
    """Silencing the garment would punish the user for her recommending the same thing twice,
    which is often the correct advice. The next-best row carries the picture instead."""
    on(lambda spec, **kw: [_row(title="Mariner Coat"), _row(title="Mackinaw Coat")])
    cards = await resolve_reference_cards(
        "A wool coat would work.",
        "cold out",
        recent_card_images=[[_img("Mariner Coat")]],
    )
    assert _picked(cards) == [_img("Mackinaw Coat")]


@pytest.mark.asyncio
async def test_the_card_memory_window_is_three_turns_deep(on):
    """A picture from six turns ago is fair to show again — a session-long memory would empty a
    thin index on any conversation that circles back."""
    on(lambda spec, **kw: [_row(title="Mariner Coat")])
    stale = [[_img("Mariner Coat")], ["a"], ["b"], ["c"]]
    cards = await resolve_reference_cards("A wool coat would work.", "cold out", recent_card_images=stale)
    assert _picked(cards) == [_img("Mariner Coat")], "the fourth turn back no longer suppresses"


def test_the_outcome_record_does_not_leak_between_turns():
    """A mutable default on a ContextVar is ONE SHARED LIST for every context that never calls
    `.set()`, so it accumulates forever. Found in self-review, and the blast radius today is
    nil — `resolve_reference_cards` is `extract_garments`'s only production caller and it
    resets — which is exactly why it would have gone unnoticed until something else called the
    extractor and started poisoning the next real turn's record.
    """
    import contextvars

    from services.mart.reference_card import _CARD_OUTCOMES, card_outcomes

    # Clear the AMBIENT var first. `copy_context()` copies whatever the current context holds,
    # and an earlier test in this file has already run the resolver — so without this the
    # first "turn" inherits that test's record and the assertion measures the wrong thing.
    _CARD_OUTCOMES.set(None)

    def one_turn(text):
        ctx = contextvars.copy_context()
        return ctx.run(lambda: (extract_garments(text), card_outcomes())[1])

    assert [o["outcome"] for o in one_turn("Lose the blazer.")] == ["negated"]
    assert [o["outcome"] for o in one_turn("Skip the watch.")] == ["negated"], "turn B must not carry turn A's record"
    assert one_turn("A camp collar shirt works.") == [], "and a clean turn is clean"


@pytest.mark.asyncio
async def test_every_suppression_says_why_on_the_turn_record(on):
    """A gate that silently declines is indistinguishable from a feature that is switched off —
    the module docstring's own rule, now readable from the artifact rather than only from
    Railway. Five suppression rules landed this round; an unattributable silence would make
    every one of them unreadable."""
    from services.mart.reference_card import card_outcomes

    on(lambda spec, **kw: [])
    await resolve_reference_cards("Lose the blazer. A camp collar shirt would work here.", "drinks")
    outcomes = [o["outcome"] for o in card_outcomes()]
    assert "negated" in outcomes, "the blazer was declined, and the record says why"
    assert "index_miss" in outcomes, "the shirt reached the index and found nothing"


@pytest.mark.parametrize(
    "reply,expected",
    [
        # CD's validation wave, celebrity_decode f75e9257 — all three of these reached the
        # index or the gate log as garment phrases. Every one was suppressed downstream so
        # nothing shipped, and that IS the finding: the suppressions were covering for the
        # extraction rather than the extraction being right, and a phrase this noisy reaches
        # the index as a query nobody can debug.
        (
            "For you, that's black cargos, a heavyweight tee in cream or olive, and your bomber.",
            ["black cargos", "cream heavyweight tee"],
        ),
        ("Do you have anything wider than the cargos, or is that the gap?", []),
        ("Do you have anything in cream or olive up top, or are you working all black?", []),
    ],
)
def test_the_extractor_does_not_lift_contractions_or_comparatives(reply, expected):
    assert extract_garments(reply) == expected


@pytest.mark.parametrize(
    "reply,expected",
    [
        # THE SECOND RUN'S VERSION OF THE SAME DEFECT, which is why the stop list was
        # completed over function words rather than extended again. "that's" and "than" came
        # from celebrity_decode f75e9257; 38c7f8e1 then carded "built around oversized
        # blazers". Prepositions, auxiliaries and participles are a CLOSED class and are now
        # finished; garment modifiers are open and stay defaulted.
        ("Built around Oversized blazers.", ["oversized blazers"]),
        ("Built around Oversized tees.", ["oversized tees"]),
        ("Anchored on a chore coat.", ["chore coat"]),
        ("Paired with dark jeans.", ["dark jeans"]),
    ],
)
def test_the_extractor_stops_at_function_words(reply, expected):
    assert extract_garments(reply) == expected


@pytest.mark.parametrize(
    "reply,expected",
    [
        # THE FALSE-POSITIVE HALF. Completing a stop list can only cost real modifiers, and
        # these are the shapes that would show it: multi-word modifier runs, a trailing
        # colour, and an alternative pair.
        ("A camp collar shirt would work here.", ["camp collar shirt"]),
        ("A cropped heavyweight overshirt in olive.", ["olive cropped heavyweight overshirt"]),
        ("Try the black fitted tee.", ["black fitted tee"]),
        ("Wide-leg cargos and a graphic tee.", ["wide-leg cargos", "graphic tee"]),
        (
            "Dark jeans or chinos on the bottom, a fitted tee up top, and a light jacket.",
            ["dark jeans", "chinos", "fitted tee", "light jacket"],
        ),
    ],
)
def test_completing_the_stop_list_did_not_cost_a_real_modifier(reply, expected):
    assert extract_garments(reply) == expected


class _PhotoProbe(ChatHandlersMixin):
    """A probe whose session carries a verdict and whose controller has a live frame."""

    def __init__(self, *, verdict_hash=None, frame_hash=None):
        self.state = types.SimpleNamespace(
            shop_pending_offered=False,
            shop_pending_item=None,
            conversation_history=[],
            get_verdict_frame_hash=lambda: verdict_hash,
        )
        self._tier1_memory = {"known_facts": {"clothing_gender": "men"}}
        self.__frame = frame_hash

    def _frame_hash(self):
        return self.__frame


@pytest.mark.asyncio
async def test_no_card_while_his_own_photo_is_the_primary_visual(on):
    """C9 (ruled by Marcus 2026-08-29) — a stock illustration competes with his actual photo."""
    cards = await _PhotoProbe(verdict_hash="abc123", frame_hash="abc123")._maybe_reference_cards(
        "A fitted tee and dark jeans.", "how does this look"
    )
    assert cards == []


@pytest.mark.asyncio
async def test_a_verdict_held_from_a_different_photo_does_not_suppress(on):
    """The turn has moved on to another frame; the old read must not gate this one's cards."""
    cards = await _PhotoProbe(verdict_hash="abc123", frame_hash="def456")._maybe_reference_cards(
        "A fitted tee and dark jeans.", "drinks tonight"
    )
    assert len(cards) == 2


@pytest.mark.asyncio
async def test_no_photo_at_all_does_not_suppress(on):
    """THE ONE THAT MATTERS, and the one the first version of this gate got wrong.

    Its predicate was `rating_handlers._verdict_matches_frame`, which FAILS OPEN on purpose --
    both hashes unknown returns True so an unstamped harness verdict does not switch that path
    to prod. Correct there, exactly inverted here: on every text turn both hashes are None, so
    "no fingerprint" read as "his photo is on screen" and the gate suppressed every card in the
    product rather than the ones on photo turns. A guard that cannot decline to fire has retired
    the rule beside it.
    """
    cards = await _PhotoProbe()._maybe_reference_cards("A fitted tee and dark jeans.", "drinks tonight")
    assert len(cards) == 2


class _ShopProbe(ChatHandlersMixin):
    """A1/A11 — a controller holding a read, for the shop handler's frame-blindness."""

    def __init__(self, *, verdict=None, verdict_hash=None, frame_hash=None):
        self.state = types.SimpleNamespace(
            get_verdict_frame_hash=lambda: verdict_hash,
            get_verdict=lambda: verdict,
        )
        self.__frame = frame_hash

    def _frame_hash(self):
        return self.__frame


def _read(*descriptions):
    return {"perception": {"garments": [{"role": "top", "description": d} for d in descriptions]}}


class TestTheShopHandlerCanSeeWhatSheIsLookingAt:
    """A0 fired five shopping-camera packs and the shop handler asked the user to name the piece
    on three of them, while a successful read of that piece sat in session state.

        he : where can i get this      [product page screenshot, reasoner ran 9058ms]
        her: What are you hunting for? Name the piece and I'll pull some options.

    That deflection is `chat_handlers.py`'s no-searchable-query branch, and it was unreachable
    from the read because `_handle_shop_for_item` had no path to `current_frame` or
    `latest_verdict` at all. The fourth mechanism A0 pre-registered, and the only one of the
    four that reproduced.
    """

    def test_the_query_comes_from_the_read(self):
        probe = _ShopProbe(
            verdict=_read("grey pocket tee", "dark denim jeans"),
            verdict_hash="abc",
            frame_hash="abc",
        )
        assert probe._query_from_held_read() == "grey pocket tee dark denim jeans"

    def test_descriptions_not_roles(self):
        """ "grey pocket tee" is a query; "top" is not."""
        probe = _ShopProbe(
            verdict={"perception": {"garments": [{"role": "top", "description": ""}]}},
            verdict_hash="abc",
            frame_hash="abc",
        )
        assert probe._query_from_held_read() == ""

    def test_a_stale_read_never_drives_a_paid_search(self):
        """BOTH HASHES PRESENT AND EQUAL, not `_verdict_matches_frame`, which fails open.

        Same correction as the C9 card gate: on a text turn both hashes are None, and a
        fail-open predicate would let a verdict from any earlier photo drive a live product
        search. A stale read spending money is worse than a deflection.
        """
        assert (
            _ShopProbe(verdict=_read("grey pocket tee"), verdict_hash="abc", frame_hash="def")._query_from_held_read()
            == ""
        )

    def test_no_photo_at_all_yields_nothing(self):
        assert _ShopProbe(verdict=_read("grey tee"))._query_from_held_read() == ""

    def test_a_broken_read_costs_the_enrichment_and_not_the_turn(self):
        probe = _ShopProbe(verdict="not-a-dict", verdict_hash="abc", frame_hash="abc")
        assert probe._query_from_held_read() == ""

    def test_the_deflection_consults_the_read_before_firing(self):
        """Source-level, because the ORDER is the fix: checked before the deflection, not after.

        Reversing them would leave the deflection shipping first and the read used only on
        turns that never needed it.
        """
        import inspect

        src = inspect.getsource(ChatHandlersMixin._handle_shop_for_item)
        assert "_query_from_held_read()" in src, (
            "the shop handler is frame-blind again, which is the mechanism A0 confirmed"
        )
        assert src.index("_query_from_held_read()") < src.index("What are you hunting for?"), (
            "the read is consulted after the deflection has already been returned"
        )


class TestEveryDeclineIsAttributable:
    """The module's docstring says EVERY PATH LOGS ITS OUTCOME, and three did not.

    `_maybe_reference_cards` declines on three conditions BEFORE `resolve_reference_cards` is
    called -- a shop turn owning the surface, a look that forbids claims, and the user's own
    photo being the primary visual. None of them recorded an outcome, so the strip came back
    empty with no reason attached, which is the exact three-indistinguishable-silences problem
    the outcome channel exists to prevent.

    Found by CD asking which channel the wave-3 shopping products came through. The answer was
    in the artifact and unreadable: reference_card_outcomes was empty on all twenty turns, and
    an empty outcome list cannot distinguish "the flag is off" from "a gate declined" from
    "the turn never reached the gate".

    I introduced one of the three and copied the pattern from the other two, so the fix is the
    class rather than my line.
    """

    @pytest.mark.asyncio
    async def test_the_photo_primary_decline_records_a_reason(self, on):
        from services.mart.reference_card import card_outcomes

        probe = _PhotoProbe(verdict_hash="abc", frame_hash="abc")
        assert await probe._maybe_reference_cards("A fitted tee.", "how does this look") == []
        assert any(o["outcome"] == "user_photo_primary" for o in card_outcomes()), card_outcomes()

    @pytest.mark.asyncio
    async def test_the_shop_decline_records_a_reason(self, on):
        from services.mart.reference_card import card_outcomes

        probe = _Probe(pending=True)
        assert await probe._maybe_reference_cards("A fitted tee.", "drinks") == []
        assert any(o["outcome"] == "shop_owns_surface" for o in card_outcomes()), card_outcomes()

    def test_the_tokens_are_grep_stable(self):
        """Same contract as the outcomes beside them: these are read off Railway by grep, so
        they are values rather than internal names."""
        from services.mart.reference_card import Outcome

        assert (
            Outcome.SHOP_OWNS_SURFACE,
            Outcome.LOOK_FORBIDS_CLAIMS,
            Outcome.USER_PHOTO_PRIMARY,
        ) == ("shop_owns_surface", "look_forbids_claims", "user_photo_primary")


class TestAShopRecommendationIsExemptFromPhotoSuppression:
    """Marcus, ruling 1 (2026-08-30). The re-examination I flagged at the wave-0 boundary,
    arriving one wave early off CD's question about which channel the wave-3 products came
    through.

    Same logic as the condition 9 narrowing that produced the gate: a card that REINFORCES A
    RECOMMENDATION is the feature working. A shopping answer over a product photo is exactly
    that, and suppressing it is the defect rather than the fix.

    KEYED ON PRODUCTS IN PLAY, NOT ON THE INTENT, because the turn that most needs the exemption
    is the FOLLOW-UP. "does anyone have it under two hundred" classifies as fashion_question and
    is still about the five products she just returned -- and fashion_question is one of the
    three handlers that actually reaches the card path, which shop_for_item is not.
    """

    def _probe(self, *, products):
        probe = _PhotoProbe(verdict_hash="abc", frame_hash="abc")
        probe.state.last_shop_products = products
        return probe

    @pytest.mark.asyncio
    async def test_a_live_shop_recommendation_keeps_its_cards(self, on):
        cards = await self._probe(products=[{"title": "Roamknit Hoodie"}])._maybe_reference_cards(
            "A fitted tee and dark jeans.", "where can i get this"
        )
        assert cards, "a card reinforcing a shop recommendation was suppressed"

    @pytest.mark.asyncio
    async def test_an_ordinary_photo_turn_is_still_suppressed(self, on):
        """The rule the exemption must not retire. She is coaching the fit he is wearing, and a
        catalogue photo is a worse picture of his own jacket."""
        cards = await self._probe(products=[])._maybe_reference_cards(
            "A fitted tee and dark jeans.", "how does this look"
        )
        assert cards == []
        from services.mart.reference_card import card_outcomes

        assert any(o["outcome"] == "user_photo_primary" for o in card_outcomes())


# =================================================================================================
# `note_suppressed` — the three declines that happen BEFORE the resolver runs
# =================================================================================================
class TestPreResolverSuppressionsAreRecorded:
    """Three declines in `_maybe_reference_cards` return before `resolve_reference_cards` is ever
    called, so for three rounds they produced an empty card strip with NO outcome attached — the
    "three indistinguishable silences" this module's docstring exists to prevent.

    `note_suppressed` is the fix and it had no test. That matters more than it looks: condition 16
    is measured entirely off this channel, and a silently-broken recorder would report a clean
    `user_photo_primary` count of ZERO on a wave where suppression fired 25 times. A zero from a
    dark recorder reads exactly like a zero from a feature that never fired.
    """

    def _fresh(self):
        from services.mart import reference_card as rc

        rc._CARD_OUTCOMES.set([])
        return rc

    def test_each_of_the_three_outcomes_lands_on_the_channel(self):
        rc = self._fresh()
        rc.note_suppressed(rc.Outcome.SHOP_OWNS_SURFACE)
        rc.note_suppressed(rc.Outcome.LOOK_FORBIDS_CLAIMS, "invalid_model_output")
        rc.note_suppressed(rc.Outcome.USER_PHOTO_PRIMARY)
        got = [row["outcome"] for row in rc.card_outcomes()]
        assert got == [
            "shop_owns_surface",
            "look_forbids_claims",
            "user_photo_primary",
        ]

    def test_the_reason_travels_with_the_outcome(self):
        """`look_forbids_claims` is the one that carries state. Without the reason a reader knows a
        card was withheld but not which of the four look failures withheld it, and those want
        different fixes."""
        rc = self._fresh()
        rc.note_suppressed(rc.Outcome.LOOK_FORBIDS_CLAIMS, "invalid_model_output")
        assert rc.card_outcomes()[0]["phrase"] == "invalid_model_output"

    def test_it_works_with_no_resolver_context_at_all(self):
        """THE WHOLE POINT: these callers never went through `resolve_reference_cards`, so the
        contextvar is None rather than an empty list. `_log` gives such a caller its own list; if
        that ever regressed to requiring a resolver-initialised list, all three suppressions would
        record nothing and the failure would be silent."""
        from services.mart import reference_card as rc

        rc._CARD_OUTCOMES.set(None)
        rc.note_suppressed(rc.Outcome.USER_PHOTO_PRIMARY)
        assert [r["outcome"] for r in rc.card_outcomes()] == ["user_photo_primary"]

    def test_the_three_constants_are_the_strings_the_scorer_counts(self):
        """The harness aggregates `card_gate_outcomes` by these exact strings. Renaming a constant
        without renaming the scorer's key is a silent zero, so the values are pinned here rather
        than only referenced through the enum."""
        rc = self._fresh()
        assert rc.Outcome.SHOP_OWNS_SURFACE == "shop_owns_surface"
        assert rc.Outcome.LOOK_FORBIDS_CLAIMS == "look_forbids_claims"
        assert rc.Outcome.USER_PHOTO_PRIMARY == "user_photo_primary"

    def test_every_pre_resolver_decline_in_the_handler_records_one(self):
        """Source-level, because the defect was a MISSING call and no behavioural test can see a
        decline that was never instrumented. Three early returns, three `note_suppressed` calls."""
        import inspect

        from controller.handlers.chat_handlers import ChatHandlersMixin

        src = inspect.getsource(ChatHandlersMixin._maybe_reference_cards)
        assert src.count("note_suppressed(") == 3, (
            "a pre-resolver decline was added or removed without its outcome; the card strip goes "
            "back to being empty for no stated reason"
        )


# ---------------------------------------------------------------------------
# The 2026-09-03 prod turn. A dark-academia answer carded a WHITE OXFORD SHIRT labelled
# "very oxford" -- lifted out of "Very Oxford common room" -- and the bogus card displaced the
# footwear she had actually recommended, because the strip caps by whole slot.
# ---------------------------------------------------------------------------

_DARK_ACADEMIA = (
    "Dark academia. Think deep burgundy, forest green, camel, and black. Lots of wool, tweed, "
    "and corduroy. Layered knits over collared shirts, wide-leg trousers, loafers or boots. "
    "Very Oxford common room, very old library."
)


def test_an_aesthetic_label_is_not_a_garment():
    """The exact prod reply. `oxford` is a garment noun and "Very Oxford" is a place."""
    got = extract_garments(_DARK_ACADEMIA)
    assert "very oxford" not in got
    assert not any("oxford" in g for g in got), got
    # ...and the pieces she DID recommend all survive, footwear included.
    assert got == ["layered knits", "collared shirts", "wide-leg trousers", "loafers", "boots"]


@pytest.mark.parametrize(
    "reply,expected",
    [
        # A degree adverb makes the noun a description, not a piece.
        ("That's very Oxford.", []),
        ("The vibe is very varsity, very letterman jacket.", []),
        # A one-letter token is a fragment, not a modifier: "1950s" tokenizes as ["1950", "s"]
        # to a letters-only regex, and the walk collected the "s".
        ("Think 1950s Oxford dons.", []),
        # REGRESSIONS. A determiner in front means she is naming a real piece and merely grading
        # an adjective of it, so these must all still card.
        ("That very oxford shirt would work.", ["oxford shirt"]),
        ("Go for a white oxford shirt.", ["white oxford shirt"]),
        ("Grab a camp collar shirt.", ["camp collar shirt"]),
        # `pretty` is stopped as a search token but is NOT a label word -- it is an ordinary
        # garment adjective, so the garment still cards (without the useless modifier).
        ("Try a pretty dress with the boots.", ["dress", "boots"]),
    ],
)
def test_degree_adverbs_and_fragments(reply, expected):
    assert extract_garments(reply) == expected


@pytest.mark.asyncio
async def test_the_replys_palette_picks_the_card(on, monkeypatch):
    """She named four colours in one sentence and the garments in the next, so the phrase itself
    carries no colour and the strip came back white and navy. The palette is read from the WHOLE
    reply for exactly this reason."""
    rows = [
        {"title": "The Royale Knit 2.0 - White Navy", "image_url": "u1", "extensions": ["White", "Navy"]},
        {"title": "Shugart Knit Jumper Alpaca Wool", "image_url": "u2", "extensions": ["Burgundy"]},
    ]
    monkeypatch.setattr("services.shopify.query.query_local_products", lambda *a, **k: rows)
    cards = await resolve_reference_cards("Think deep burgundy and forest green. A knit works here.", "", gender="men")
    assert cards and cards[0]["image_url"] == "u2", cards
    # With no palette in the reply, the query's own ordering stands — scoring never reorders on
    # nothing, and a colourless reply must not silently prefer the second row.
    cards = await resolve_reference_cards("A knit works here.", "", gender="men")
    assert cards and cards[0]["image_url"] == "u1", cards


def test_styling_words_never_become_search_tokens():
    """ "Layered" describes how a piece is WORN, not what it is. As a search token it AND-ed
    `layered` against the knit family, matched zero rows, and dropped the lookup into the wide
    fallback — which, with no constraint modifier to enforce, took whichever row sorted first.
    That is how a dark-academia reply carded a white-and-navy knit."""
    from services.mart.reference_card import _search_tokens

    assert _search_tokens("layered knits") == []
    assert _search_tokens("tucked oxford shirt") == ["oxford"]
    # Held back on purpose — the catalogue uses these as product words, not instructions.
    # "Stacked Logo Tee" (9 titles), "Buttoned Polar Sweatshirt" (7), "Cuffed Short" (1).
    assert "stacked" in _search_tokens("stacked denim")
    # ...and a real attribute is untouched.
    assert _search_tokens("wide-leg trousers") == ["wide-leg"]
    assert _search_tokens("camp collar shirt") == ["camp", "collar"]


def test_detected_colors_returns_the_whole_palette():
    """`detected_color` returns the FIRST colour, which throws away three quarters of "deep
    burgundy, forest green, camel, and black". The card path scores against all of them."""
    from services.mart.garment_vocab import detected_color, detected_colors

    reply = "Think deep burgundy, forest green, camel, and black. Lots of wool and tweed."
    assert detected_color(reply) == "black"  # unchanged: first match, in COLOR_WORDS order
    assert set(detected_colors(reply)) == {"burgundy", "green", "camel", "black"}
    assert detected_colors("") == []
    assert detected_colors("no colour words here at all") == []


def test_palette_scoring_reads_the_indexed_colours_not_just_the_title():
    """`row_to_feed_dict` puts the indexed `colors` array into `extensions` precisely so a
    colour-less title can still be scored — 3,911 men/unisex rows carry no colour in the title."""
    from services.mart.reference_card import _matches_palette

    assert _matches_palette({"title": "Shugart Knit Jumper", "extensions": ["Burgundy"]}, ("burgundy",))
    assert _matches_palette({"title": "Burgundy Alpaca Knit", "extensions": []}, ("burgundy",))
    assert not _matches_palette({"title": "The Royale Knit", "extensions": ["White", "Navy"]}, ("burgundy",))
    # Word boundaries: "greenwich" is not "green".
    assert not _matches_palette({"title": "Greenwich Overshirt", "extensions": []}, ("green",))
