"""Batch, deterministic visual retrieval for create-outfit boards.

This module deliberately sits between the final-response garment extractor and the
public reference-card contract. It matches evidence; it never changes what Eura said.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from services.mart.garment_vocab import canonical_garment, detected_colors, subtype_token
from services.shopify.normalize import extract_outfit_metadata

logger = logging.getLogger(__name__)

_CORE_SLOTS = frozenset({"outer", "mid", "base", "under", "bottom", "full", "feet"})
_VISUALLY_DEFINING_SUBTYPES = frozenset(
    {
        "loafer",
        "chelsea",
        "cargo",
        "blazer",
        "trench",
        "polo",
        "camp",
        "oxford",
        "derby",
        "sneaker",
        "turtleneck",
        "henley",
        "crewneck",
        "bomber",
        "graphic",
        "field",
    }
)
_FUNCTION_CRITICAL_TERMS = ("waterproof", "water-resistant", "water resistant", "waxed", "insulated")
_FOOTWEAR = frozenset({"shoe", "boot", "loafer", "sneaker", "sandal", "derby", "oxford", "chelsea"})
_PUBLIC_SLOT = {
    "outer": "outerwear",
    "mid": "top",
    "base": "top",
    "under": "top",
    "bottom": "bottom",
    "full": "full",
    "feet": "feet",
    "head": "accessory",
    "accent": "accessory",
}
_PUBLIC_ORDER = ("outerwear", "top", "full", "bottom", "feet", "accessory")


@dataclass(frozen=True)
class OutfitSlotRequest:
    index: int
    phrase: str
    body_slot: str
    canonical_category: str
    colors: tuple[str, ...] = ()
    subtype: str = ""
    materials: tuple[str, ...] = ()
    silhouettes: tuple[str, ...] = ()
    functional_terms: tuple[str, ...] = ()
    core: bool = True


@dataclass
class OutfitCandidate:
    request: OutfitSlotRequest
    row: dict[str, Any]
    score: int
    reasons: list[str] = field(default_factory=list)
    source: str = "reference"


@dataclass
class OutfitVisualResult:
    cards: list[dict[str, str]] = field(default_factory=list)
    outcomes: list[dict[str, Any]] = field(default_factory=list)
    local_query_ms: float = 0.0
    catalog_calls: int = 0
    catalog_ms: float = 0.0
    terminal_reason: str = "no_honest_matches"


def _tokens(value: str) -> set[str]:
    return set(re.findall(r"[a-z]+", str(value or "").lower()))


def build_slot_requests(
    phrases: list[str], *, palette: tuple[str, ...] = (), monochrome: bool = False
) -> list[OutfitSlotRequest]:
    """Convert already-gated garment phrases into structured requests once."""
    from services.mart.reference_card import slot_of_known

    out: list[OutfitSlotRequest] = []
    for index, phrase in enumerate(phrases):
        category = canonical_garment(phrase)
        body_slot = slot_of_known(phrase) or "full"
        if not category:
            continue
        metadata = extract_outfit_metadata(title=phrase)
        subtype = subtype_token(phrase)
        if not subtype:
            # Some meaningful subtypes modify an otherwise lossless family head:
            # "oxford shirt" still canonicalizes to shirt, but an oxford is what
            # the image must show. Keep the vocabulary intentionally tiny.
            subtype = next((token for token in _tokens(phrase) if token in _VISUALLY_DEFINING_SUBTYPES), "")
        phrase_lower = phrase.lower()
        colors = tuple(detected_colors(phrase))
        if not colors and monochrome:
            colors = tuple(palette)
        out.append(
            OutfitSlotRequest(
                index=index,
                phrase=phrase,
                body_slot=body_slot,
                canonical_category=category,
                colors=colors,
                subtype=subtype,
                materials=tuple(metadata["materials"]),
                silhouettes=tuple(metadata["silhouette_tags"]),
                functional_terms=tuple(term for term in _FUNCTION_CRITICAL_TERMS if term in phrase_lower),
                core=body_slot in _CORE_SLOTS,
            )
        )
    return out


def _row_values(row: dict[str, Any], name: str) -> set[str]:
    value = row.get(name) or []
    if isinstance(value, str):
        value = [value]
    return {str(item).lower() for item in value if str(item).strip()}


def _row_colors(row: dict[str, Any]) -> set[str]:
    colors = _row_values(row, "colors")
    if not colors:
        colors = {str(item).lower() for item in (row.get("extensions") or []) if str(item).strip()}
    return colors


def _public_slot(request: OutfitSlotRequest) -> str:
    return _PUBLIC_SLOT.get(request.body_slot, "full")


def _candidate_for(request: OutfitSlotRequest, row: dict[str, Any], style: Any) -> OutfitCandidate | None:
    """Return an eligible scored candidate; visible contradictions fail closed."""
    row = dict(row)
    title = str(row.get("title") or "")
    if not title or not str(row.get("image_url") or "").strip():
        return None
    if str(row.get("canonical_category") or request.canonical_category) != request.canonical_category:
        return None
    product_type = str(row.get("product_type") or "").strip()
    if product_type:
        try:
            from services.shopify.normalize import _resolve_category

            verified_category = _resolve_category(title, product_type, str(row.get("brand") or ""))
            # A stale row whose title/type no longer proves its stored category
            # is not board-safe. Unknown is a miss here, just like disagreement.
            if verified_category != request.canonical_category:
                return None
        except Exception:
            pass
    title_tokens = _tokens(title)
    colors = _row_colors(row)
    reasons: list[str] = []
    score = 0

    # An explicit color is immediately visible. A colorless catalog row is not
    # board-safe for a color-specific phrase, even if it might happen to be right.
    if request.colors:
        if not colors or not set(request.colors) & colors:
            return None
        color_images = row.get("color_image_urls") or {}
        if isinstance(color_images, dict) and color_images:
            selected_image = next(
                (str(color_images.get(color) or "") for color in request.colors if color_images.get(color)), ""
            )
            if not selected_image:
                return None
            row["image_url"] = selected_image
        elif len(colors) > 1:
            # A product-level color list does not prove which variant its first
            # image depicts. Multi-color ambiguity is a miss, not permission to guess.
            return None
        score += 40
        reasons.append("color_match")

    if request.subtype and request.subtype in _VISUALLY_DEFINING_SUBTYPES:
        if request.subtype not in title_tokens:
            return None
        score += 30
        reasons.append("subtype_match")

    if request.functional_terms:
        searchable_title = title.lower().replace("-", " ")
        if not all(term.replace("-", " ") in searchable_title for term in request.functional_terms):
            return None
        score += 18
        reasons.append("functional_match")

    row_materials = _row_values(row, "materials")
    if request.materials:
        wanted = set(request.materials)
        if wanted & row_materials:
            score += 14
            reasons.append("material_match")
        elif request.canonical_category in _FOOTWEAR and wanted & {"leather", "suede"}:
            return None
        else:
            score -= 10
            reasons.append("material_unknown")

    row_silhouettes = _row_values(row, "silhouette_tags")
    if request.silhouettes:
        wanted = set(request.silhouettes)
        if wanted & row_silhouettes:
            score += 18
            reasons.append("silhouette_match")
        else:
            score -= 15
            reasons.append("silhouette_unknown")

    taste_tags = set(getattr(style, "taste_tags", frozenset()) or ())
    row_aesthetic = _row_values(row, "aesthetic_tags")
    row_formality = _row_values(row, "formality_tags")
    if taste_tags & (row_aesthetic | row_formality):
        score += 10
        reasons.append("style_overlap")
    else:
        try:
            from services.mart.style_context import brand_taste_tags

            if taste_tags & set(brand_taste_tags(str(row.get("brand") or ""))):
                score += 8
                reasons.append("brand_style_overlap")
        except Exception:  # metadata ranker must not lose a visual to graph trouble
            pass
    score += min(max(int(row.get("image_quality") or 0), 0), 6)
    score += 1  # valid category/image baseline
    return OutfitCandidate(request=request, row=row, score=score, reasons=reasons)


def _combination_score(candidates: tuple[OutfitCandidate, ...]) -> int:
    score = sum(c.score for c in candidates)
    brands = [str(c.row.get("brand") or "") for c in candidates]
    titles = [str(c.row.get("title") or "").lower() for c in candidates]
    images = [str(c.row.get("image_url") or "") for c in candidates]
    if len(set(images)) != len(images) or len(set(titles)) != len(titles):
        return -10_000
    if max((brands.count(brand) for brand in brands), default=0) > 2:
        score -= 5
    formality_sets = [_row_values(c.row, "formality_tags") for c in candidates]
    for left, right in itertools.combinations(formality_sets, 2):
        if left and right and left & right:
            score += 2
    aesthetic_sets = [_row_values(c.row, "aesthetic_tags") for c in candidates]
    for left, right in itertools.combinations(aesthetic_sets, 2):
        if left and right and left & right:
            score += 2
    return score


def select_outfit(candidates_by_slot: dict[int, list[OutfitCandidate]]) -> list[OutfitCandidate]:
    """Pick a reproducible compatible combination from small per-slot pools."""
    grouped: dict[str, list[OutfitCandidate]] = {}
    for index in sorted(candidates_by_slot):
        for candidate in candidates_by_slot[index]:
            grouped.setdefault(_public_slot(candidate.request), []).append(candidate)
    for public_slot, candidates in tuple(grouped.items()):
        # One board slot cannot truthfully show two stacked tops. Prefer the
        # first successfully resolved phrase because Eura states the primary
        # layer before its under-layer ("linen shirt over a white tee"). A
        # later base layer is used only when the primary has no honest image.
        primary_index = min(candidate.request.index for candidate in candidates)
        grouped[public_slot] = [candidate for candidate in candidates if candidate.request.index == primary_index]
    pools: list[list[OutfitCandidate]] = []
    for public_slot in _PUBLIC_ORDER:
        if public_slot not in grouped:
            continue
        limit = 3 if public_slot == "accessory" else 5
        ranked = sorted(
            grouped[public_slot],
            key=lambda c: (-c.score, str(c.row.get("shopify_id") or c.row.get("product_id") or "")),
        )[:limit]
        if ranked:
            pools.append(ranked)
    if not pools:
        return []
    beam: list[tuple[OutfitCandidate, ...]] = [tuple()]
    for pool in pools:
        expanded = [(*partial, candidate) for partial in beam for candidate in pool]
        expanded = [combination for combination in expanded if _combination_score(combination) > -10_000]
        expanded.sort(
            key=lambda combination: (
                -_combination_score(combination),
                tuple(str(c.row.get("shopify_id") or c.row.get("product_id") or "") for c in combination),
            )
        )
        beam = expanded[:30]
        if not beam:
            return []
    return list(beam[0])


async def resolve_outfit_visuals(
    phrases: list[str],
    *,
    gender: str,
    style: Any,
    palette: tuple[str, ...] = (),
    monochrome: bool = False,
    seen_images: frozenset[str] = frozenset(),
) -> OutfitVisualResult:
    """Resolve eligible outfit phrases through one local batch query.

    External fill is intentionally owned by ``catalog_fill`` and is called only
    after this local pass fails to produce enough honest core slots.
    """
    from services.shopify.query import batch_query_local_products

    requests = build_slot_requests(phrases, palette=palette, monochrome=monochrome)
    result = OutfitVisualResult()
    if not requests:
        return result
    started = time.monotonic()
    rows_by_slot = await asyncio.to_thread(
        batch_query_local_products,
        [{"index": r.index, "canonical_category": r.canonical_category} for r in requests],
        gender=gender,
    )
    result.local_query_ms = round((time.monotonic() - started) * 1000, 1)
    by_index = {request.index: request for request in requests}
    candidates_by_slot: dict[int, list[OutfitCandidate]] = {}
    for index, rows in rows_by_slot.items():
        request = by_index[index]
        valid = []
        for row in rows:
            candidate = _candidate_for(request, row, style)
            if not candidate:
                continue
            if str(candidate.row.get("image_url") or "") in seen_images:
                continue
            valid.append(candidate)
        if valid:
            candidates_by_slot[index] = valid
            result.outcomes.append({"phrase": request.phrase, "outcome": "local_match", "candidates": len(valid)})
        else:
            result.outcomes.append({"phrase": request.phrase, "outcome": "local_miss"})
    selected = select_outfit(candidates_by_slot)
    core_count = len({_public_slot(candidate.request) for candidate in selected if candidate.request.core})
    # External discovery is a bounded, default-off fill for unresolved core slots.
    # It is deliberately attempted only after the one local query is exhausted.
    # A three-piece local result is not sufficient when Eura explicitly named an
    # outer layer: showing shirt/trousers/shoes as *the* look would silently
    # omit the jacket she just recommended. Fill any missing primary slot, not
    # merely the number needed to reach a three-slot board.
    primary_by_public: dict[str, OutfitSlotRequest] = {}
    for request in requests:
        if request.core:
            primary_by_public.setdefault(_public_slot(request), request)
    missing = [request for request in primary_by_public.values() if not candidates_by_slot.get(request.index)]
    if core_count < 3 or missing:
        import utils.config as cfg

        if getattr(cfg, "EURA_OUTFIT_CATALOG_FILL_ENABLED", False):
            if missing:
                from services.look_board.catalog_fill import fill_missing_slots

                fill_started = time.monotonic()
                external, diagnostics = await fill_missing_slots(
                    missing,
                    gender=gender,
                    style=style,
                    timeout_seconds=cfg.EURA_OUTFIT_CATALOG_FILL_TIMEOUT_SEC,
                    seen_images=seen_images,
                )
                result.catalog_ms = round((time.monotonic() - fill_started) * 1000, 1)
                result.catalog_calls = int(diagnostics.get("calls") or 0)
                candidates_by_slot.update(external)
                selected = select_outfit(candidates_by_slot)
                core_count = len({_public_slot(candidate.request) for candidate in selected if candidate.request.core})
                result.outcomes.append({"outcome": "catalog_fill", **diagnostics})
    result.cards = [
        {"item_name": candidate.request.phrase, "image_url": str(candidate.row.get("image_url") or "")}
        for candidate in selected
    ]
    if core_count >= 3:
        result.terminal_reason = "board_catalog_fill" if result.catalog_calls else "board_local"
    else:
        result.terminal_reason = "strip_insufficient_slots"
    return result


def candidate_for_external(request: OutfitSlotRequest, row: dict[str, Any], style: Any) -> OutfitCandidate | None:
    """Apply the identical local hard gates to a mapped Catalog candidate."""
    from services.shopify.normalize import board_image_presentation_score

    title = str(row.get("title") or "")
    material = extract_outfit_metadata(title=title)
    enriched = dict(row)
    image_urls = [str(url) for url in (row.get("image_urls") or []) if str(url).strip()]
    if image_urls:
        enriched["image_url"] = max(
            enumerate(image_urls),
            key=lambda pair: (board_image_presentation_score(pair[1]), -pair[0]),
        )[1]
    enriched.setdefault("canonical_category", request.canonical_category)
    title_colors = list(detected_colors(title))
    catalog_colors = [str(x).lower() for x in (row.get("extensions") or [])]
    enriched.setdefault("colors", title_colors or catalog_colors)
    # Catalog returns a concrete image for a concrete product title. When that
    # title names exactly one color, it is stronger image-binding evidence than
    # a product-level option list containing every available variant.
    if len(title_colors) == 1 and str(row.get("image_url") or "").strip():
        enriched.setdefault("color_image_urls", {title_colors[0]: str(enriched["image_url"])})
    enriched.update({key: enriched.get(key) or value for key, value in material.items()})
    enriched.setdefault("image_quality", 4)
    return _candidate_for(request, enriched, style)
