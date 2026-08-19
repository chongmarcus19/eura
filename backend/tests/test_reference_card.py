"""The reference-card gate: what Eura NAMED, and only when she was recommending it.

The gate is the whole feature. Transport, contract and both renderers already existed for shop
cards — what is new is deciding that THIS coaching turn named a piece worth showing a picture of.
Get that wrong in the permissive direction and the user is answered with a product while being
asked a question, which is the most visible way this can be wrong.

Three rejections carry the design, and each was found in calibration against 288 real replies in
planning/Pass7*_Transcripts.txt rather than reasoned about:

  RECAP          "That's your fit — graphic tee, wide cargos, chunky sneakers."   (his clothes)
  INTERROGATIVE  "What shoes are you working with?"                               (a question)
  NOT NOVEL      "Navy oxford and grey trousers is a solid foundation."           (his words)

The verb-allowlist design these replaced fired on 17% of garment-bearing turns and could not see
any of the three, because the difference is never in the verb.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import types

import utils.config as cfg
from controller.handlers.chat_handlers import ChatHandlersMixin
from services.mart import reference_card as rc
from services.mart.reference_card import Outcome, recent_user_text, resolve_reference_card

ROW = {
    "title": "Camp Collar Shirt in Sea Salt",
    "brand": "Taylor Stitch",
    "image_url": "https://cdn.example.com/camp-collar.jpg",
    "product_url": "https://www.taylorstitch.com/products/camp-collar",
}


@pytest.fixture
def on(monkeypatch):
    """Flag on, and the local index answering with one good row unless a test says otherwise."""
    monkeypatch.setattr(cfg, "EURA_VISUAL_CARDS_ENABLED", True, raising=False)

    def _rows(rows):
        monkeypatch.setattr(rc, "_spec_for", lambda phrase: object())
        monkeypatch.setattr(
            "services.shopify.query.query_local_products",
            lambda spec, **kw: list(rows),
        )
        return rows

    _rows([ROW])
    return _rows


# ---------------------------------------------------------------------------
# The three rejections the calibration was built around.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_recap_of_his_own_fit_is_not_a_recommendation(on):
    # The garments here are his — she is reading the assembled fit back to him.
    card = await resolve_reference_card(
        "tee",
        "Perfect. That's your fit — graphic tee, wide cargos, chunky sneakers. You're set.",
        "i've got a graphic tee and some wide cargos",
    )
    assert card is None


@pytest.mark.asyncio
async def test_a_recap_written_with_a_typographic_apostrophe_is_still_a_recap(on):
    """Eura's output uses U+2019, not ASCII. The first cut of this gate matched neither
    `you're all set` nor `that's your fit` anywhere in the corpus for exactly that reason —
    it was dead on every turn it existed for."""
    card = await resolve_reference_card(
        "tee",
        # The U+2019 here is the ENTIRE POINT of this test — do not "fix" it to an ASCII quote.
        "You’re all set then — graphic tee, wide cargos, chunky sneakers.",  # noqa: RUF001
        "sounds good",
    )
    assert card is None


@pytest.mark.asyncio
async def test_a_question_about_his_wardrobe_does_not_card(on):
    card = await resolve_reference_card("shoes", "What shoes are you working with?", "ok")
    assert card is None


@pytest.mark.asyncio
async def test_a_garment_he_just_named_himself_is_not_novel(on):
    card = await resolve_reference_card(
        "chinos",
        "Chinos with a knit would work well for that.",
        "what do i wear with my chinos",
    )
    assert card is None


@pytest.mark.asyncio
async def test_novelty_folds_singular_and_plural(on):
    """He said "chinos"; her "chino" is the same word and still his."""
    card = await resolve_reference_card("chino", "A chino would work here.", "my chinos are grey")
    assert card is None


# ---------------------------------------------------------------------------
# Scoping — both filters read the garment's OWN sentence, not the whole reply.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_recommendation_survives_a_recap_phrase_in_another_sentence(on):
    """ "That's the base" is about the fit he already has; the belt is the new suggestion."""
    card = await resolve_reference_card(
        "belt",
        "That's the base. Add a simple leather belt to finish it off.",
        "flannel and jeans",
    )
    assert card is not None
    assert card["item_name"] == ROW["title"]


@pytest.mark.asyncio
async def test_a_recommendation_survives_a_trailing_question_in_another_sentence(on):
    card = await resolve_reference_card(
        "belt",
        "Add a simple leather belt to finish it off. Want to show me how it's sitting?",
        "flannel and jeans",
    )
    assert card is not None


# ---------------------------------------------------------------------------
# Supply and shape.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_novel_recommendation_cards_the_whitelisted_fields(on):
    card = await resolve_reference_card(
        "camp collar shirt",
        "A camp collar shirt would work here.",
        "going for drinks",
    )
    assert card == {
        "item_name": ROW["title"],
        "image_url": ROW["image_url"],
        "product_url": ROW["product_url"],
        "brand": ROW["brand"],
    }
    # The omission IS the contract — this is a comprehension aid, not a storefront.
    assert "price" not in card and "source" not in card and "source_type" not in card


@pytest.mark.asyncio
async def test_an_empty_index_is_no_card_not_an_empty_one(on):
    on([])
    assert await resolve_reference_card("camp collar shirt", "A camp collar shirt works.", "hi") is None


@pytest.mark.asyncio
async def test_a_row_without_an_image_is_skipped_for_one_that_has_it(on):
    on([{**ROW, "image_url": ""}, ROW])
    card = await resolve_reference_card("camp collar shirt", "A camp collar shirt works.", "hi")
    assert card is not None and card["image_url"] == ROW["image_url"]


@pytest.mark.asyncio
async def test_rows_with_no_image_at_all_card_nothing(on):
    """The picture IS the card; a card without one is worse than no card."""
    on([{**ROW, "image_url": ""}])
    assert await resolve_reference_card("camp collar shirt", "A camp collar shirt works.", "hi") is None


@pytest.mark.asyncio
async def test_no_garment_phrase_cards_nothing(on):
    assert await resolve_reference_card("", "Layering is about proportion.", "hi") is None


@pytest.mark.asyncio
async def test_flag_off_is_a_hard_stop(monkeypatch):
    monkeypatch.setattr(cfg, "EURA_VISUAL_CARDS_ENABLED", False, raising=False)

    def _explode(*a, **kw):  # the index must not even be consulted
        raise AssertionError("looked up a product with the flag off")

    monkeypatch.setattr("services.shopify.query.query_local_products", _explode)
    assert await resolve_reference_card("polo", "A polo would work.", "hi") is None


@pytest.mark.asyncio
async def test_a_lookup_failure_is_no_card_not_an_exception(on, monkeypatch):
    """query_local_products is already fail-safe; this covers the import and spec build too.
    A card must never cost the answer, so every failure is a None and not a raise."""

    def _boom(*a, **kw):
        raise RuntimeError("pool exhausted")

    monkeypatch.setattr("services.shopify.query.query_local_products", _boom)
    assert await resolve_reference_card("polo", "A polo would work.", "hi") is None


# ---------------------------------------------------------------------------
# The novelty window.
# ---------------------------------------------------------------------------


def test_recent_user_text_includes_the_current_turn():
    """add_to_history runs AFTER the handler, so this turn is not in history yet — reading
    history alone would treat "what goes with my chinos" as no mention of chinos at all."""
    assert "chinos" in recent_user_text("what goes with my chinos", [])


def test_recent_user_text_reads_only_the_user_side():
    """Her own prior turns are excluded on purpose: she may have suggested the piece last turn
    and be elaborating now, and folding her words in would gate the feature on itself."""
    text = recent_user_text("ok", [{"user": "i have jeans", "mira": "try a camp collar shirt"}])
    assert "jeans" in text and "camp collar" not in text


def test_the_window_is_bounded():
    history = [{"user": f"turn {i} sneakers" if i == 0 else f"turn {i}"} for i in range(6)]
    assert "sneakers" not in recent_user_text("now", history)


def test_outcome_tokens_are_stable():
    """These are grep keys in Railway, not internal names — renaming one silently breaks the
    only instrument that can size the v2 SerpAPI fallback."""
    assert Outcome.CARDED == "carded"
    assert Outcome.NOT_NOVEL == "not_novel"
    assert Outcome.INTERROGATIVE == "interrogative"
    assert Outcome.RECAP == "recap"
    assert Outcome.INDEX_MISS == "index_miss"


# ---------------------------------------------------------------------------
# Refinement — three corrections found by running the gate against the live 10k-row index.
# Each one carded the WRONG GARMENT before the rule that fixes it existed.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "phrase,reply,expected,why",
    [
        ("sneakers", "Swap the sneakers for a loafer and it sharpens up.", "loafer", "swap direction"),
        ("tee", "Trade the tee out for a knit.", "knit", "swap direction, other verb"),
        ("knit", "Try a dark knit polo with those chinos.", "dark knit polo", "compound head is rightmost"),
        ("shirt", "A camp collar shirt would work here.", "camp collar shirt", "adjacent modifiers"),
        ("tee", "A heavyweight tee under the flannel would work.", "heavyweight tee", "adjacent modifiers"),
        ("chinos", "Dinner calls for chinos or trousers with a knit.", "chinos", "no false pairing"),
    ],
)
def test_refine_phrase_corrects_what_she_actually_recommended(phrase, reply, expected, why):
    assert rc.refine_phrase(phrase, reply) == expected, why


def test_refine_phrase_does_not_pair_a_modifier_across_a_preposition():
    """`reinject_modifiers` (the shop path's bag-of-words answer to the same problem) turned
    "chinos or trousers with a knit" into "knit chinos" — a garment she never named. Adjacency
    is the whole reason this is a separate function rather than a reuse."""
    assert "knit" not in rc.refine_phrase("chinos", "Dinner calls for chinos or trousers with a knit.")


@pytest.mark.asyncio
async def test_the_subtype_is_asked_for_first_then_dropped(on, monkeypatch):
    """Two passes, narrow then wide. `canonical_category` is a FAMILY — "camp collar shirt" and
    "work shirt" are both `shirt` — so without a title filter the row is whichever shirt sorted
    first. Showing a work shirt to someone asking what a camp collar shirt looks like is worse
    than showing nothing, but an over-specific subtype must still degrade to the right family
    rather than to silence."""
    calls: list[list[str] | None] = []

    def _q(spec, **kw):
        calls.append(kw.get("title_tokens"))
        return [] if kw.get("title_tokens") else [ROW]

    monkeypatch.setattr("services.shopify.query.query_local_products", _q)
    card = await resolve_reference_card("shirt", "A camp collar shirt would work.", "drinks")
    assert calls == [["camp", "collar"], None], "narrow first, then wide"
    assert card is not None, "degraded to the family rather than to silence"


@pytest.mark.asyncio
async def test_the_wide_pass_is_skipped_when_the_subtype_hits(on, monkeypatch):
    calls: list[list[str] | None] = []

    def _q(spec, **kw):
        calls.append(kw.get("title_tokens"))
        return [ROW]

    monkeypatch.setattr("services.shopify.query.query_local_products", _q)
    assert await resolve_reference_card("shirt", "A camp collar shirt would work.", "drinks")
    assert calls == [["camp", "collar"]], "no second round trip when the first one answered"


def test_best_row_prefers_the_title_that_carries_her_modifiers():
    rows = [
        {"title": "Work Shirt // Indigo Selvedge", "image_url": "https://a/1.jpg"},
        {"title": "Blue Chambray Camp Collar Shirt", "image_url": "https://a/2.jpg"},
    ]
    assert rc._best_row(rows, "camp collar shirt")["title"] == "Blue Chambray Camp Collar Shirt"


def test_best_row_falls_back_to_the_right_family_on_no_match():
    rows = [{"title": "Work Shirt", "image_url": "https://a/1.jpg"}]
    assert rc._best_row(rows, "camp collar shirt")["title"] == "Work Shirt"


def test_best_row_never_returns_an_imageless_row():
    rows = [{"title": "Camp Collar Shirt", "image_url": ""}, {"title": "Work Shirt", "image_url": "https://a/1.jpg"}]
    assert rc._best_row(rows, "camp collar shirt")["title"] == "Work Shirt"


def test_the_modifier_walk_stops_at_a_sentence_boundary():
    """`toks` is flat across the reply, so a naive left-walk reads back through a full stop and
    invents a garment: "Try a heavyweight knit. Chinos work too." became "heavyweight knit
    chinos". Adjacency in a token list is not adjacency in a sentence."""
    assert rc.refine_phrase("chinos", "Try a heavyweight knit. Chinos work too.") == "chinos"
    assert rc.refine_phrase("belt", "Go with a waxed chore jacket. Belt it if you want.") == "belt"


@pytest.mark.asyncio
async def test_the_gate_judges_the_refined_garment_not_the_extracted_one(on):
    """Refinement CAN change which noun we card — `_SWAP_RE` is the whole point of it — so the
    gate has to run after it. Gating on the pre-refinement noun let "Swap the sneakers for a
    loafer" pass novelty on 'sneakers' and then card a loafer the user had just said he owns."""
    owns_loafers = await resolve_reference_card("sneakers", "Swap the sneakers for a loafer.", "i love my loafers")
    assert owns_loafers is None, "carded a garment he already owns"

    owns_sneakers = await resolve_reference_card("sneakers", "Swap the sneakers for a loafer.", "my sneakers are tired")
    assert owns_sneakers is not None, "the loafer is novel and is the actual recommendation"


# ---------------------------------------------------------------------------
# The handler seam. `_maybe_reference_card` is where the coaching handlers meet this module,
# and it had no coverage — if it breaks, the feature does not fail loudly, it just never fires.
# ---------------------------------------------------------------------------


class _Probe(ChatHandlersMixin):
    """Enough controller for the seam: session state, tier-1 memory, nothing else."""

    def __init__(self, *, pending=False, gender="men", history=None):
        self.state = types.SimpleNamespace(
            shop_pending_offered=pending,
            shop_pending_item=None,
            conversation_history=history or [],
        )
        self._tier1_memory = {"known_facts": {"clothing_gender": gender}}


@pytest.mark.asyncio
async def test_the_seam_cards_a_novel_recommendation(on):
    card = await _Probe()._maybe_reference_card("A camp collar shirt would work here.", "drinks tonight")
    assert card is not None and card["item_name"] == ROW["title"]


@pytest.mark.asyncio
async def test_the_seam_stands_down_when_a_shop_turn_owns_the_surface(on, monkeypatch):
    """A shop turn's picks ARE the answer; a reference card under them is two answers to one
    question. The doors enforce this too, but declining here saves the lookup entirely."""

    def _explode(*a, **kw):
        raise AssertionError("looked up a product while a shop offer was armed")

    monkeypatch.setattr("services.shopify.query.query_local_products", _explode)
    assert await _Probe(pending=True)._maybe_reference_card("A knit would work.", "hi") is None


@pytest.mark.asyncio
async def test_the_seam_reads_the_gender_already_in_memory(on, monkeypatch):
    """Never trigger a tier-1 load for a decoration — and never silently drop a women's profile
    into the men's lane, which is what an unnormalized 'female' would do downstream."""
    seen: dict = {}

    def _capture(spec, **kw):
        seen.update(kw)
        return [ROW]

    monkeypatch.setattr("services.shopify.query.query_local_products", _capture)
    await _Probe(gender="female")._maybe_reference_card("A knit would work here.", "hi")
    assert seen.get("gender") == "women", "normalize_gender must run at the seam"


@pytest.mark.asyncio
async def test_the_seam_falls_back_to_men_when_the_profile_is_silent(on, monkeypatch):
    seen: dict = {}
    monkeypatch.setattr("services.shopify.query.query_local_products", lambda spec, **kw: (seen.update(kw), [ROW])[1])
    probe = _Probe()
    probe._tier1_memory = None  # never loaded this turn
    await probe._maybe_reference_card("A knit would work here.", "hi")
    assert seen.get("gender") == "men"


@pytest.mark.asyncio
async def test_the_seam_passes_the_conversation_history_into_the_novelty_window(on):
    """The window is the user's RECENT turns, not just this one — otherwise a garment he named
    two turns ago reads as novel and gets carded back at him."""
    probe = _Probe(history=[{"user": "i already have a camp collar shirt", "mira": "noted"}])
    assert await probe._maybe_reference_card("A camp collar shirt would work.", "what else") is None


@pytest.mark.asyncio
async def test_the_seam_swallows_everything(on, monkeypatch):
    """A card must never cost the answer. This is the outermost guard on the coaching path."""

    async def _boom(*a, **kw):
        raise RuntimeError("resolver exploded")

    monkeypatch.setattr(rc, "resolve_reference_card", _boom)
    assert await _Probe()._maybe_reference_card("A knit would work.", "hi") is None


@pytest.mark.asyncio
async def test_the_seam_survives_a_controller_with_no_state(on):
    """The improvements handler reaches this across mixins; a bare/partial controller must not
    raise into a coaching turn."""
    probe = _Probe()
    probe.state = None
    assert await probe._maybe_reference_card("A knit would work here.", "hi") is not None


def test_the_spec_carries_an_explicit_colour_to_the_query():
    """The only thing that makes "olive trousers" card an OLIVE pair. `query._explicit_color`
    reads `constraints["color"]` and nothing else, so if this stops being set the colour is
    silently dropped and the card is the right garment in the wrong colour."""
    assert rc._spec_for("olive trousers").constraints.get("color") == "olive"
    assert rc._spec_for("trousers").constraints == {}


def test_the_spec_does_not_smuggle_a_budget_or_a_taste_lane():
    """No price is displayed, so there is nothing to keep honest against a budget; and an empty
    user_context is what makes the lane gate resolve to 'no restriction' rather than zeroing the
    result when SHOPIFY_LANE_GATE_ENABLED is on."""
    spec = rc._spec_for("olive trousers")
    assert "budget_max" not in spec.constraints
    assert spec.user_context == {}
