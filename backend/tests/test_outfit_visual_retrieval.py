"""Deterministic coverage for the create-outfit batch visual resolver."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.look_board.retrieval import (
    OutfitSlotRequest,
    _candidate_for,
    candidate_for_external,
    resolve_outfit_visuals,
    select_outfit,
)
from services.shopify.normalize import extract_color_image_urls, extract_outfit_metadata


def _request(index: int, phrase: str, category: str, *, colors=(), subtype="", materials=(), silhouettes=()):
    body_slot = (
        "bottom"
        if category in {"pant", "pants", "trousers", "chino", "jeans", "shorts"}
        else "feet"
        if category in {"shoe", "boot", "loafer", "sneaker", "sandal", "derby", "oxford"}
        else "outer"
        if category in {"blazer", "jacket", "coat", "parka", "trench"}
        else "base"
    )
    return OutfitSlotRequest(
        index=index,
        phrase=phrase,
        body_slot=body_slot,
        canonical_category=category,
        colors=tuple(colors),
        subtype=subtype,
        materials=tuple(materials),
        silhouettes=tuple(silhouettes),
    )


def _row(title: str, category: str, *, colors=(), materials=(), silhouettes=(), image="https://img/x.jpg", ident=1):
    return {
        "shopify_id": ident,
        "title": title,
        "canonical_category": category,
        "colors": list(colors),
        "materials": list(materials),
        "silhouette_tags": list(silhouettes),
        "formality_tags": ["business-casual"],
        "aesthetic_tags": ["classic"],
        "image_quality": 5,
        "image_url": image,
        "brand": "Test Brand",
    }


def test_explicit_colour_and_visually_defining_subtype_fail_closed():
    request = _request(
        0, "white cotton oxford shirt", "shirt", colors=("white",), subtype="oxford", materials=("cotton",)
    )
    assert (
        _candidate_for(
            request,
            _row("Blue Oxford Shirt", "shirt", colors=("blue",), materials=("cotton",)),
            SimpleNamespace(taste_tags=frozenset()),
        )
        is None
    )
    assert (
        _candidate_for(
            request,
            _row("White Poplin Shirt", "shirt", colors=("white",), materials=("cotton",)),
            SimpleNamespace(taste_tags=frozenset()),
        )
        is None
    )
    assert _candidate_for(
        request,
        _row("White Cotton Oxford Shirt", "shirt", colors=("white",), materials=("cotton",)),
        SimpleNamespace(taste_tags=frozenset()),
    )


def test_function_critical_leather_footwear_requires_material_evidence():
    request = _request(
        0, "dark brown leather loafers", "loafer", colors=("brown",), subtype="loafer", materials=("leather",)
    )
    assert (
        _candidate_for(
            request, _row("Dark Brown Loafer", "loafer", colors=("brown",)), SimpleNamespace(taste_tags=frozenset())
        )
        is None
    )
    assert _candidate_for(
        request,
        _row("Dark Brown Leather Loafer", "loafer", colors=("brown",), materials=("leather",)),
        SimpleNamespace(taste_tags=frozenset()),
    )


def test_multicolor_product_requires_an_image_bound_to_requested_color():
    request = _request(0, "white oxford shirt", "shirt", colors=("white",), subtype="oxford")
    ambiguous = _row("Oxford Shirt", "shirt", colors=("white", "blue"))
    assert _candidate_for(request, ambiguous, SimpleNamespace(taste_tags=frozenset())) is None
    bound = {**ambiguous, "color_image_urls": {"white": "https://img/white.jpg", "blue": "https://img/blue.jpg"}}
    candidate = _candidate_for(request, bound, SimpleNamespace(taste_tags=frozenset()))
    assert candidate is not None
    assert candidate.row["image_url"] == "https://img/white.jpg"


def test_external_title_color_binds_concrete_catalog_image():
    request = _request(0, "white cotton oxford shirt", "shirt", colors=("white",), subtype="oxford")
    candidate = candidate_for_external(
        request,
        {
            "product_id": "catalog-1",
            "title": "The Classic Cotton Oxford Shirt | White",
            "image_url": "https://img/white-oxford.jpg",
            "extensions": ["Light Blue", "Navy", "White"],
            "brand": "Test",
        },
        SimpleNamespace(taste_tags=frozenset()),
    )
    assert candidate is not None
    assert candidate.row["image_url"] == "https://img/white-oxford.jpg"


def test_stale_local_category_is_revalidated_from_explicit_product_type():
    request = _request(0, "charcoal knit", "knit", colors=("charcoal",))
    mislabeled_shoe = _row("Royale Knit 2.0", "knit", colors=("charcoal",))
    mislabeled_shoe["product_type"] = "Footwear"
    assert _candidate_for(request, mislabeled_shoe, SimpleNamespace(taste_tags=frozenset())) is None


def test_unverifiable_stale_accessory_category_fails_closed():
    request = _request(0, "simple silver watch", "watch")
    mislabeled_gloves = _row("WATCH GLOVES", "watch")
    mislabeled_gloves["product_type"] = "HATS/GLOVES/SCARVES - U"
    assert _candidate_for(request, mislabeled_gloves, SimpleNamespace(taste_tags=frozenset())) is None


def test_monochrome_palette_binds_uncolored_phrases():
    from services.look_board.retrieval import build_slot_requests

    request = build_slot_requests(["straight-leg wool trousers"], palette=("charcoal", "black"), monochrome=True)[0]
    assert request.colors == ("charcoal", "black")
    assert (
        _candidate_for(
            request,
            _row("Sand Straight Wool Trouser", "trousers", colors=("sand",), materials=("wool",)),
            SimpleNamespace(taste_tags=frozenset()),
        )
        is None
    )


def test_oatmeal_is_a_visible_color_constraint():
    from services.look_board.retrieval import build_slot_requests

    request = build_slot_requests(["loose oatmeal linen shirt"])[0]
    assert request.colors == ("oatmeal",)
    assert (
        _candidate_for(
            request,
            _row("Indigo Work Shirt", "shirt", colors=("indigo",), materials=("canvas",)),
            SimpleNamespace(taste_tags=frozenset()),
        )
        is None
    )


def test_function_critical_outerwear_fails_closed_without_title_evidence():
    from services.look_board.retrieval import build_slot_requests

    request = build_slot_requests(["waxed cotton field jacket"])[0]
    assert request.functional_terms == ("waxed",)
    assert (
        _candidate_for(
            request,
            _row("Cotton Field Jacket", "jacket", materials=("cotton",)),
            SimpleNamespace(taste_tags=frozenset()),
        )
        is None
    )


def test_field_jacket_does_not_resolve_to_generic_waxed_jacket():
    request = _request(
        0,
        "waxed cotton field jacket",
        "jacket",
        subtype="field",
        materials=("cotton",),
    )
    request = OutfitSlotRequest(**{**request.__dict__, "functional_terms": ("waxed",)})
    assert (
        _candidate_for(
            request,
            _row("Men's Waxed Cotton Jacket", "jacket", materials=("cotton",)),
            SimpleNamespace(taste_tags=frozenset()),
        )
        is None
    )


def test_selector_rejects_duplicate_image_even_when_individual_score_is_high():
    request_a = _request(0, "white tee", "tee", colors=("white",))
    request_b = _request(1, "black jeans", "jeans", colors=("black",))
    style = SimpleNamespace(taste_tags=frozenset())
    a = _candidate_for(
        request_a, _row("White Tee", "tee", colors=("white",), image="https://img/shared.jpg", ident=1), style
    )
    b_bad = _candidate_for(
        request_b, _row("Black Jeans", "jeans", colors=("black",), image="https://img/shared.jpg", ident=2), style
    )
    b_good = _candidate_for(
        request_b, _row("Black Jeans", "jeans", colors=("black",), image="https://img/jeans.jpg", ident=3), style
    )
    selected = select_outfit({0: [a], 1: [b_bad, b_good]})
    assert [candidate.row["shopify_id"] for candidate in selected] == [1, 3]


def test_selector_prefers_primary_layer_over_higher_scoring_underlayer():
    style = SimpleNamespace(taste_tags=frozenset())
    shirt = _candidate_for(
        _request(0, "oatmeal linen shirt", "shirt", materials=("linen",)),
        _row("Linen Shirt", "shirt", materials=(), ident=1),
        style,
    )
    tee = _candidate_for(
        _request(1, "white tee", "tee", colors=("white",)),
        _row("White Tee", "tee", colors=("white",), ident=2),
        style,
    )
    selected = select_outfit({0: [shirt], 1: [tee]})
    assert [candidate.request.phrase for candidate in selected] == ["oatmeal linen shirt"]


def test_resolver_uses_one_batch_call_and_returns_public_card_fields(monkeypatch):
    import services.shopify.query as query

    calls = []

    def fake_batch(slots, *, gender, per_slot_limit=40):
        calls.append((slots, gender, per_slot_limit))
        return {
            0: [
                _row(
                    "White Oxford Shirt",
                    "shirt",
                    colors=("white",),
                    materials=("cotton",),
                    image="https://img/shirt.jpg",
                    ident=1,
                )
            ],
            1: [
                _row(
                    "Camel Wool Blazer",
                    "blazer",
                    colors=("camel",),
                    materials=("wool",),
                    image="https://img/blazer.jpg",
                    ident=2,
                )
            ],
            2: [
                _row(
                    "Dark Brown Leather Loafer",
                    "loafer",
                    colors=("brown",),
                    materials=("leather",),
                    image="https://img/loafer.jpg",
                    ident=3,
                )
            ],
        }

    monkeypatch.setattr(query, "batch_query_local_products", fake_batch)
    result = asyncio.run(
        resolve_outfit_visuals(
            ["white cotton oxford shirt", "camel wool blazer", "dark brown leather loafers"],
            gender="men",
            style=SimpleNamespace(taste_tags=frozenset()),
        )
    )
    assert len(calls) == 1
    assert result.terminal_reason == "board_local"
    assert len(result.cards) == 3
    assert all(set(card) == {"item_name", "image_url"} for card in result.cards)


def test_later_underlayer_does_not_hide_missing_primary_top(monkeypatch):
    import services.look_board.catalog_fill as fill
    import services.shopify.query as query
    import utils.config as cfg

    def fake_batch(_slots, *, gender, per_slot_limit=40):
        del gender, per_slot_limit
        return {
            1: [_row("White Tee", "tee", colors=("white",), image="https://img/tee.jpg", ident=1)],
            2: [_row("Charcoal Trouser", "trousers", colors=("charcoal",), image="https://img/pant.jpg", ident=2)],
        }

    captured = []

    async def fake_fill(requests, **_kwargs):
        captured.extend(request.phrase for request in requests)
        return {}, {"calls": 0, "cache_hits": 0, "reason": "probe"}

    monkeypatch.setattr(query, "batch_query_local_products", fake_batch)
    monkeypatch.setattr(fill, "fill_missing_slots", fake_fill)
    monkeypatch.setattr(cfg, "EURA_OUTFIT_CATALOG_FILL_ENABLED", True)
    asyncio.run(
        resolve_outfit_visuals(
            ["oatmeal linen shirt", "white tee", "charcoal trousers"],
            gender="men",
            style=SimpleNamespace(taste_tags=frozenset()),
        )
    )
    assert "oatmeal linen shirt" in captured


def test_catalog_fill_attempts_missing_outerwear_even_with_three_local_core_slots(monkeypatch):
    import services.look_board.catalog_fill as fill
    import services.shopify.query as query
    import utils.config as cfg

    def fake_batch(_slots, *, gender, per_slot_limit=40):
        del gender, per_slot_limit
        return {
            1: [_row("White Oxford Shirt", "shirt", colors=("white",), image="https://img/shirt.jpg", ident=1)],
            2: [_row("Navy Trouser", "trousers", colors=("navy",), image="https://img/pants.jpg", ident=2)],
            3: [
                _row(
                    "Brown Leather Loafer",
                    "loafer",
                    colors=("brown",),
                    materials=("leather",),
                    image="https://img/shoes.jpg",
                    ident=3,
                )
            ],
        }

    captured = []

    async def fake_fill(requests, **_kwargs):
        captured.extend(request.phrase for request in requests)
        return {}, {"calls": 0, "cache_hits": 0, "reason": "probe"}

    monkeypatch.setattr(query, "batch_query_local_products", fake_batch)
    monkeypatch.setattr(fill, "fill_missing_slots", fake_fill)
    monkeypatch.setattr(cfg, "EURA_OUTFIT_CATALOG_FILL_ENABLED", True)
    asyncio.run(
        resolve_outfit_visuals(
            ["camel blazer", "white oxford shirt", "navy trousers", "brown leather loafers"],
            gender="men",
            style=SimpleNamespace(taste_tags=frozenset()),
        )
    )
    assert captured == ["camel blazer"]


def test_normalizer_extracts_closed_visual_metadata_only():
    metadata = extract_outfit_metadata(
        title="Relaxed Merino Wool Blazer", product_type="Tailored Jackets", tags=["minimal", "not-a-real-material"]
    )
    assert metadata["materials"] == ["merino", "wool"]
    assert metadata["silhouette_tags"] == ["relaxed"]
    assert metadata["aesthetic_tags"] == ["minimal"]
    unrelated = extract_outfit_metadata(title="Oxford Shirt", tags=["related:leather-boots"])
    assert unrelated["materials"] == []


def test_normalizer_binds_variant_colors_to_their_images():
    product = {
        "options": [{"name": "Color", "position": 1, "values": ["White", "Blue"]}],
        "variants": [
            {"id": 10, "option1": "White"},
            {"id": 20, "option1": "Blue"},
        ],
        "images": [
            {"src": "https://img/white.jpg", "variant_ids": [10]},
            {"src": "https://img/blue.jpg", "variant_ids": [20]},
        ],
        "title": "Oxford Shirt",
        "tags": [],
    }
    assert extract_color_image_urls(product) == {
        "white": "https://img/white.jpg",
        "blue": "https://img/blue.jpg",
    }


def test_catalog_candidate_prefers_isolated_front_image_over_model_image():
    request = _request(0, "graphic tee", "tee")
    candidate = candidate_for_external(
        request,
        {
            "product_id": "catalog-images",
            "title": "Graphic Tee",
            "image_url": "https://img/model-lookbook.jpg",
            "image_urls": [
                "https://img/model-lookbook.jpg",
                "https://img/graphic-tee-front.jpg",
            ],
            "brand": "Test",
        },
        SimpleNamespace(taste_tags=frozenset()),
    )
    assert candidate is not None
    assert candidate.row["image_url"] == "https://img/graphic-tee-front.jpg"
