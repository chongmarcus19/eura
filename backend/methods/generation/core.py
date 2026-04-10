"""Core outfit generation — create_outfit() and create_outfit_options()."""

import asyncio
import json
import logging
import os
from datetime import datetime, timedelta

from methods.retrieval import (
    count_active_items,
    get_item_by_id,
    get_matching_items,
    get_semantic_candidates,
    get_user_outfits,
)
from services.computer_vision import generate_text_embedding
from services.styling_profile.scoring import adjust_targets_with_dials
from utils.perf import PerfTimer, perf_logger

from .anchor import (
    calculate_item_boldness,
    calculate_tension_score,
    classify_anchor_type,
    determine_anchor,
    determine_anchor_direction,
    get_candidates_for_layer,
    get_overall_boldness,
    resolve_anchor_with_layers,
    resolve_pick_one,
)
from .composition import (
    build_gaps_detected,
    cross_product_required,
    get_flex_candidates,
)
from .profiles import (
    _build_taste_prior,
    _get_preferred_styles_for_occasion,
    calculate_item_recency_penalty,
    compute_adaptive_half_life,
    weighted_sample,
)
from .scoring import (
    _ENABLE_SCORECARD_AUDIT,
    _SLOT_FETCH_CONCURRENCY,
    MAX_LLM_SCORING_CANDIDATES,
    SKIP_LLM_SCORING_LIVE,
    _adaptive_blend,
    _apply_deterministic_scores,
    _hard_exclude,
    _should_skip_llm_scoring,
    get_fashionclip_model,
    score_item_against_targets,
    score_outfit_against_targets,
    score_outfits_batch,
)
from .targets import (
    filter_candidates_with_scorecard,
    infer_outfit_targets,
)

logger = logging.getLogger(__name__)
quality_logger = logging.getLogger("eura.quality")


async def create_outfit(
    user_id: str,
    user_prompt: str,
    seed_items: list[str] | None = None,
    anchor: dict | None = None,
    top_n_candidates: int = 3,
    reference_images: list[dict] | None = None,
    user_profile: dict | None = None,
    excluded_item_ids: list[str] | None = None,
) -> dict:
    """
    Create a complete outfit based on user prompt and optional seed items.

    Uses a data-driven approach:
    1. Infer structured targets from user request (formality, vibes, palette, layers)
    2. Filter and retrieve items that match targets
    3. Score combinations deterministically against targets
    4. Use LLM only for final ranking refinement and explanations
    """
    # Import package-level constants
    from . import (
        ACCENT_DIP_TOLERANCE,
        MAX_TOP_K,
        OUTFIT_SCORING_MODEL,
        PHASE2_ATTACH_MIN_DELTA,
        PHASE2_CATEGORY_DELTAS,
        USE_OUTFIT_VARIABILITY,
        USE_SCORECARD_GENERATION,
        USE_STYLING_PROFILE,
        VARIABILITY_LOOKBACK_DAYS,
        _effective_accent_floor,
        _get_compat_db,
        get_openai_client,
    )

    seed_items = seed_items or []
    import time

    start_time = time.time()

    # Input validation
    if not user_prompt or not isinstance(user_prompt, str):
        return {"error": "user_prompt is required and must be a string"}

    if len(user_prompt) > 500:
        return {"error": "user_prompt must be 500 characters or less"}

    # Initialize exclusion set
    excluded_ids = set(excluded_item_ids) if excluded_item_ids else set()
    if excluded_ids:
        logger.info(f"[USER:{user_id[:8]}] Excluding {len(excluded_ids)} items from generation")

    if not user_id or not isinstance(user_id, str):
        return {"error": "user_id is required and must be a string"}

    # Minimum closet size check
    MIN_CLOSET_SIZE = 3
    active_count = count_active_items(user_id)
    if active_count < MIN_CLOSET_SIZE:
        return {
            "error": f"You need at least {MIN_CLOSET_SIZE} active items in your closet to generate outfits. You currently have {active_count}.",
            "success": False,
        }

    logger.info(f"[USER:{user_id[:8]}] Creating outfit for: '{user_prompt}'")
    _create_outfit_perf_start = time.monotonic()

    # Initialize LLM client (cached singleton)
    llm_client = get_openai_client()

    # Step 1: Infer structured targets from user request
    context = {"user_id": user_id}
    if reference_images:
        context["reference_images"] = [
            {"type": ref.get("type"), "description": ref.get("description")} for ref in reference_images
        ]

    # Run target inference (LLM call) concurrently with user outfit history fetch
    with PerfTimer("target_inference", user_id=user_id):
        targets, user_outfits = await asyncio.gather(
            infer_outfit_targets(
                user_profile=user_profile or {},
                request_text=user_prompt,
                context=context,
                llm_client=llm_client,
            ),
            asyncio.to_thread(get_user_outfits, user_id, 20),
        )

    # Phase 2: Post-process targets using user's style dials
    if USE_STYLING_PROFILE and user_profile and user_profile.get("style_dials"):
        color_palette = user_profile.get("color_palette")
        targets = adjust_targets_with_dials(targets, user_profile["style_dials"], color_palette=color_palette)
        logger.info(
            f"[USER:{user_id[:8]}] [STYLING_PROFILE] Dial-adjusted targets: "
            f"formality={targets['target_formality']}, "
            f"vibes={targets['target_vibes']}, "
            f"palette={targets['target_palette']}"
        )

    _taste_was_active = bool(_build_taste_prior(user_profile or {}, user_prompt))
    if targets.get("explicit_color_requested") and _taste_was_active:
        _original_f = targets.get("target_formality", 5)
        if _original_f < 5:
            targets["target_formality"] = 5
            logger.info(
                f"[USER:{user_id[:8]}] Formality reset {_original_f} → 5 "
                f"(explicit color request — taste formality prior suppressed)"
            )

    if user_profile and not targets.get("explicit_color_requested", False):
        _user_colors = (
            (user_profile.get("color_preferences") or {}).get("best_colors")
            or (user_profile.get("color_preferences") or {}).get("palette")
            or (user_profile.get("color_preferences") or {}).get("gravitates_toward")
            or []
        )
        if _user_colors:
            _llm_palette = targets.get("target_palette", [])
            _merged = []
            _seen = set()
            for _color_list in [_llm_palette[:2], _user_colors, _llm_palette[2:]]:
                for c in _color_list:
                    if not isinstance(c, str) or not c.strip():
                        continue
                    _cl = c.lower()
                    if _cl not in _seen:
                        _merged.append(c)
                        _seen.add(_cl)
            targets["target_palette"] = _merged[:6]

    logger.info(
        f"[USER:{user_id[:8]}] Targets: formality={targets['target_formality']}, "
        f"vibes={targets['target_vibes']}, palette={targets['target_palette']}"
    )

    # Step 1.4: Load outcome-based item scoring adjustments
    outcome_item_scores = {}
    try:
        outcome_item_scores = await asyncio.to_thread(
            _get_compat_db().get_item_outcome_scores, user_id, lookback_days=30, occasion=targets.get("occasion", "")
        )
        if outcome_item_scores:
            logger.info(f"[USER:{user_id[:8]}] Loaded outcome scores for {len(outcome_item_scores)} items")
    except Exception as e:
        logger.warning(f"[USER:{user_id[:8]}] Failed to load outcome scores: {e}")

    # Step 1.5: Auto-anchor determination
    auto_anchor = False
    anchor_reason = None
    anchor_confidence = None
    anchor_source = None

    if anchor is None:
        anchor_result = determine_anchor(user_prompt, targets, user_profile)
        if anchor_result:
            anchor = {"type": "category", "category": anchor_result["category"]}
            auto_anchor = True
            anchor_reason = anchor_result["reason"]
            anchor_confidence = anchor_result["confidence"]
            anchor_source = anchor_result["source"]
            logger.info(
                f"[USER:{user_id[:8]}] Auto-anchor: {anchor_result['category']} "
                f"(source={anchor_source}, confidence={anchor_confidence:.2f})"
            )

    # Step 2: Load FashionCLIP model (cached after first call)
    model, processor = await asyncio.to_thread(get_fashionclip_model)

    # Step 3: Get reference embedding for similarity search
    if seed_items:
        seed_item = await asyncio.to_thread(get_item_by_id, seed_items[0], False, True)
        if not seed_item:
            return {"error": "Seed item not found"}
        reference_embedding = seed_item["image_embedding"]
        logger.info(f"Using seed item embedding: {seed_item.get('category')}")
    else:
        weather = targets.get("weather", "Mild")
        weather_terms = {
            "Cold": "warm layered jacket sweater coat",
            "Cool": "layered jacket sweater",
            "Warm": "lightweight breathable",
            "Hot": "light breathable summer",
        }
        weather_modifier = weather_terms.get(weather, "")

        context_text = f"{weather_modifier} {' '.join(targets['target_vibes'])} {targets['occasion']} outfit"
        if targets["target_palette"]:
            context_text += f" in {', '.join(targets['target_palette'][:2])} colors"
        reference_embedding = await asyncio.to_thread(generate_text_embedding, context_text, model, processor)
        if hasattr(reference_embedding, "tolist"):
            reference_embedding = reference_embedding.tolist()
        logger.info(f"Generated embedding from targets: '{context_text}'")

    # Step 3.5: Anchor resolution
    locked_items = {}
    resolved_anchor_item_id = None
    resolved_anchor_category = None
    anchor_type = None

    if anchor:
        if anchor.get("type") == "item":
            anchor_item = get_item_by_id(anchor["item_id"])
            if anchor_item:
                anchor_type = classify_anchor_type(anchor_item, user_outfits)
                anchor_direction = determine_anchor_direction(targets, user_profile, anchor_type)
                anchor_item["direction"] = anchor_direction
                anchor_item["anchor_type"] = anchor_type
                category = anchor_item["category"]
                locked_items[category] = anchor_item
                resolved_anchor_item_id = anchor_item["item_id"]
                resolved_anchor_category = category
                logger.info(
                    f"[ANCHOR] Locked item {anchor['item_id'][:8]} in slot {category} (type: {anchor_type}, direction: {anchor_direction})"
                )
            else:
                logger.warning(f"[ANCHOR] Item {anchor['item_id']} not found, falling back to normal generation")

        elif anchor.get("type") == "category":
            anchor_category = anchor["category"]
            preferred_type = anchor.get("preferred_type")

            candidates = get_matching_items(
                user_id=user_id, target_embedding=reference_embedding, top_k=15, category=anchor_category
            )

            anchor_target_vibes = targets.get("target_vibes", [])
            anchor_occasion = targets.get("occasion", "")
            anchor_target_formality = targets.get("target_formality", 5)
            anchor_preferred_styles = _get_preferred_styles_for_occasion(anchor_occasion)

            anchor_semantic = get_semantic_candidates(
                user_id=user_id,
                category=anchor_category,
                styles=anchor_preferred_styles,
                vibes=anchor_target_vibes,
                formality_min=max(1, anchor_target_formality - 2),
                formality_max=min(10, anchor_target_formality + 2),
                limit=20,
            )

            clip_sims = sorted([c.get("similarity", 0) for c in candidates])
            anchor_median_sim = clip_sims[len(clip_sims) // 2] if clip_sims else 0.5
            seen_ids = {str(c.get("item_id", "")) for c in candidates}
            for item in candidates:
                item["_retrieval_source"] = "clip"
            semantic_new = 0
            for item in anchor_semantic:
                if str(item.get("item_id", "")) not in seen_ids:
                    item["similarity"] = anchor_median_sim
                    item["_retrieval_source"] = "semantic"
                    candidates.append(item)
                    seen_ids.add(str(item.get("item_id", "")))
                    semantic_new += 1

            logger.info(
                f"[ANCHOR-RETRIEVAL] {anchor_category}: {len(candidates) - semantic_new} clip + "
                f"{len(anchor_semantic)} semantic ({semantic_new} new) -> {len(candidates)} merged"
            )

            if excluded_ids and candidates:
                pre_filter = len(candidates)
                candidates = [c for c in candidates if str(c.get("item_id", "")) not in excluded_ids]
                if len(candidates) < pre_filter:
                    logger.info(f"[ANCHOR] Filtered {pre_filter - len(candidates)} excluded items from anchor pool")

            if candidates:
                for item in candidates:
                    item["anchor_type"] = classify_anchor_type(item, user_outfits)
                    target_score = score_item_against_targets(item, targets, user_profile)
                    item["anchor_score"] = target_score["composite_score"]

                try:
                    from services.compatibility import get_anchor_connectivity

                    candidate_ids = [str(c["item_id"]) for c in candidates]
                    db = _get_compat_db()
                    connectivity = get_anchor_connectivity(candidate_ids, user_id, db)
                    if connectivity:
                        graph_w = 0.10
                        base_w = 1.0 - graph_w
                        for item in candidates:
                            cid = str(item["item_id"])
                            conn_score = connectivity.get(cid, item.get("anchor_score", 0.5))
                            item["anchor_score"] = base_w * item["anchor_score"] + graph_w * conn_score
                        logger.debug(
                            f"[ANCHOR] Graph connectivity boost applied to "
                            f"{len(connectivity)} / {len(candidates)} candidates"
                        )
                except Exception as _ge:
                    logger.debug(f"[ANCHOR] Graph boost skipped (non-blocking): {_ge}")

                if preferred_type:
                    preferred_candidates = [c for c in candidates if c["anchor_type"] == preferred_type]
                    if preferred_candidates:
                        logger.info(f"[ANCHOR] Found {len(preferred_candidates)} {preferred_type} items, prioritizing")
                        candidates = preferred_candidates + [
                            c for c in candidates if c["anchor_type"] != preferred_type
                        ]

                _original_positions = {c["item_id"]: i for i, c in enumerate(candidates)}
                candidates.sort(key=lambda x: x.get("anchor_score", 0), reverse=True)

                _target_formality = targets.get("target_formality", 5)
                _risk = targets.get("risk_tolerance", 0.5)
                best_item = None
                for _ac in candidates:
                    _ac_type = _ac.get("anchor_type", "base")
                    _ac_formality = None
                    _ac_sem = _ac.get("semantic_data", {}) if isinstance(_ac.get("semantic_data"), dict) else {}
                    try:
                        _ac_formality = (
                            float(_ac_sem.get("formality")) if _ac_sem.get("formality") is not None else None
                        )
                    except (TypeError, ValueError):
                        pass

                    if _ac_type == "statement" and _target_formality >= 8:
                        logger.info(
                            f"[ANCHOR_GATE] Rejected statement anchor {_ac.get('item_id', '?')[:8]} "
                            f"for high-formality target ({_target_formality})"
                        )
                        continue
                    if _ac_type == "base" and _risk > 0.7:
                        logger.info(
                            f"[ANCHOR_GATE] Rejected base anchor {_ac.get('item_id', '?')[:8]} "
                            f"for high-risk request ({_risk})"
                        )
                        continue
                    if _ac_formality is not None and abs(_ac_formality - _target_formality) > 4:
                        logger.info(
                            f"[ANCHOR_GATE] Rejected anchor {_ac.get('item_id', '?')[:8]}: "
                            f"formality {_ac_formality} too far from target {_target_formality}"
                        )
                        continue
                    best_item = _ac
                    break

                if best_item is None:
                    best_item = candidates[0]
                    logger.warning(f"[ANCHOR_GATE] All {len(candidates)} candidates failed gate, using top as fallback")

                anchor_type = best_item.get("anchor_type", "base")
                anchor_direction = determine_anchor_direction(targets, user_profile, anchor_type)
                best_item["direction"] = anchor_direction

                locked_items[anchor_category] = candidates[:3]
                resolved_anchor_item_id = best_item["item_id"]
                resolved_anchor_category = anchor_category

                _orig_pos = _original_positions.get(best_item["item_id"], -1)
                _retrieval_source = best_item.get("_retrieval_source", "unknown")
                logger.info(
                    f"[ANCHOR] Soft anchor selected {best_item['item_id'][:8]} "
                    f"from {anchor_category} (type: {anchor_type}, direction: {anchor_direction}, "
                    f"score: {best_item.get('anchor_score', 0):.2f}, "
                    f"orig_pos={_orig_pos}/{len(candidates)}, source={_retrieval_source})"
                )
            else:
                logger.warning(f"[ANCHOR] No items found in category {anchor_category}, falling back")
                anchor_type = None

    # Step 4: Get candidate items per LAYER SLOT based on WEATHER_LAYER_RULES
    from services.clothing_taxonomy import WEATHER_LAYER_RULES as _WLR_STEP4

    _weather = targets.get("weather", "Mild")
    _rules = targets.get("weather_layer_rules", _WLR_STEP4.get(_weather, _WLR_STEP4["Mild"]))

    _required_slots = list(_rules.get("required", []))
    _suggested_slots = list(_rules.get("suggested", []))
    _optional_slots = list(_rules.get("optional", []))
    _pick_one_slots = list(_rules.get("pick_one", []))
    _excluded_slots = set(_rules.get("excluded", []))

    SMALL_WARDROBE_THRESHOLD = 10
    _use_variability = USE_OUTFIT_VARIABILITY and active_count >= SMALL_WARDROBE_THRESHOLD
    if not _use_variability and USE_OUTFIT_VARIABILITY:
        logger.info(f"[VARIABILITY] Small wardrobe ({active_count} items) — lookback disabled")

    recent_outfit_item_ids: set = set()
    if _use_variability and user_outfits:
        cutoff = datetime.now() - timedelta(days=VARIABILITY_LOOKBACK_DAYS)
        for _outfit in user_outfits:
            _created_at = _outfit.get("created_at")
            if not _created_at:
                continue
            if isinstance(_created_at, str):
                try:
                    _created_at = datetime.fromisoformat(_created_at.replace("Z", "+00:00"))
                except (ValueError, TypeError):
                    continue
            if hasattr(_created_at, "replace"):
                _created_at = _created_at.replace(tzinfo=None)
            if _created_at >= cutoff:
                for _item_id in _outfit.get("item_ids", []):
                    if _item_id:
                        recent_outfit_item_ids.add(str(_item_id))
        if recent_outfit_item_ids:
            logger.info(
                f"[VARIABILITY] Found {len(recent_outfit_item_ids)} items "
                f"from outfits in last {VARIABILITY_LOOKBACK_DAYS} days"
            )

    _all_active_slots = (
        set(_required_slots) | set(_suggested_slots) | set(_optional_slots) | set(_pick_one_slots)
    ) - _excluded_slots

    layer_candidates: dict[str, list[dict]] = {}

    _locked_layer_slots: set = set()
    for _cat, _locked in locked_items.items():
        _locked_list = _locked if isinstance(_locked, list) else [_locked]
        for _lk_item in _locked_list:
            _lk_slot = _lk_item.get("layer_position") or (
                "outer"
                if _cat == "outerwear"
                else "bottom"
                if _cat in ("pants", "skirt", "shorts")
                else "feet"
                if _cat == "shoes"
                else "base"
            )
            layer_candidates.setdefault(_lk_slot, [])
            if _lk_item not in layer_candidates[_lk_slot]:
                layer_candidates[_lk_slot].append(_lk_item)
            _locked_layer_slots.add(_lk_slot)

    _resolved_anchor_item = None
    if anchor and "item_id" in anchor and resolved_anchor_item_id:
        for _cat, _locked in locked_items.items():
            _locked_list = _locked if isinstance(_locked, list) else [_locked]
            for _lk in _locked_list:
                if str(_lk.get("item_id")) == str(resolved_anchor_item_id):
                    _resolved_anchor_item = _lk
                    break
            if _resolved_anchor_item:
                break

    if _resolved_anchor_item:
        layer_candidates, _rules = resolve_anchor_with_layers(_resolved_anchor_item, layer_candidates, _rules)
        _required_slots = list(_rules.get("required", []))
        _suggested_slots = list(_rules.get("suggested", []))
        _optional_slots = list(_rules.get("optional", []))
        _pick_one_slots = list(_rules.get("pick_one", []))
        _locked_layer_slots.add(_rules.get("_anchor_slot", "base"))

    _slots_to_fetch = _all_active_slots - _locked_layer_slots

    if "full" not in _locked_layer_slots and "full" not in layer_candidates:
        _slots_to_fetch.add("full")

    _raw_exc = targets.get("excluded_categories", [])
    _excluded_categories = {c.lower().replace("_", " ") for c in _raw_exc} if isinstance(_raw_exc, list) else set()
    _layering_requested = bool(targets.get("layering_requested", False))
    _raw_pref = targets.get("preferred_categories", [])
    _preferred_categories = {c.lower() for c in _raw_pref} if isinstance(_raw_pref, list) else set()

    if _layering_requested and "mid" not in _required_slots and "mid" not in _suggested_slots:
        _suggested_slots.append("mid")
        logger.info("[LAYERING] Promoted 'mid' to suggested slots (user requested layers)")

    _anchor_for_scoring = _resolved_anchor_item or anchor
    anchor_direction = _anchor_for_scoring.get("direction", "elevated") if anchor else "elevated"
    anchor_boldness = calculate_item_boldness(_anchor_for_scoring) if _resolved_anchor_item else None

    def _fetch_and_score_slot(_slot):
        """Fetch + score candidates for a single layer slot (thread-safe)."""
        pool = get_candidates_for_layer(
            user_id=user_id,
            layer_position=_slot,
            targets=targets,
            reference_embedding=reference_embedding,
            top_k=min(10 + len(excluded_item_ids or []), MAX_TOP_K),
            excluded_item_ids=excluded_item_ids,
            user_profile=user_profile,
            outcome_item_scores=outcome_item_scores,
        )

        if _excluded_categories and pool:
            _pre = len(pool)
            _cat_filtered = [
                c
                for c in pool
                if (c.get("category") or "").lower() not in _excluded_categories
                and ((c.get("semantic_data") or {}).get("base_type") or "").lower() not in _excluded_categories
            ]
            pool = _cat_filtered
            if len(pool) < _pre:
                logger.info(f"[LAYER:{_slot}] Category exclusion: {_pre} → {len(pool)}")

        if _preferred_categories and pool:
            for _item in pool:
                _cat = (_item.get("category") or "").lower()
                _bt = ((_item.get("semantic_data") or {}).get("base_type") or "").lower()
                if _cat in _preferred_categories or _bt in _preferred_categories:
                    _item["_pref_boost"] = round(min(1.0, _item.get("composite_score", 0.5) * 1.15), 4)
                else:
                    _item["_pref_boost"] = _item.get("composite_score", 0.5)
            pool.sort(key=lambda x: x.get("_pref_boost", x.get("composite_score", 0.0)), reverse=True)

        for _item in pool:
            _item["anchor_type"] = classify_anchor_type(_item, user_outfits)
            _item["dimensional_boldness"] = calculate_item_boldness(_item)
            _item["boldness"] = get_overall_boldness(_item["dimensional_boldness"])

        if anchor_type and anchor_direction == "safe":
            pool = [i for i in pool if i["boldness"] <= 0.3] or pool
        elif anchor_type and anchor_direction == "elevated" and anchor_boldness:
            anchor_bold_dims = {d for d, s in anchor_boldness.items() if s > 0.6}
            base_pool = [i for i in pool if i["anchor_type"] == "base"]
            elev_pool = [
                i
                for i in pool
                if {d for d, s in i["dimensional_boldness"].items() if s > 0.6}
                and not ({d for d, s in i["dimensional_boldness"].items() if s > 0.6} & anchor_bold_dims)
            ]
            pool = (base_pool + elev_pool[:3]) if (base_pool and elev_pool) else (base_pool or pool)
        elif anchor_type and anchor_direction == "experimental" and anchor_boldness:
            for _item in pool:
                _item["tension_score"] = calculate_tension_score(anchor_boldness, _item["dimensional_boldness"])
                _item["composite_score"] = round(_item.get("composite_score", 0.5) + 0.25 * _item["tension_score"], 4)
            pool.sort(key=lambda x: x.get("composite_score", 0.0), reverse=True)

        _target_formality = targets.get("target_formality", 5)
        if _target_formality >= 7 and _slot in ("feet", "outer"):
            _athletic_styles = {"athletic", "athleisure"}
            _formal_filtered = [
                i
                for i in pool
                if i.get("subcategory", "") not in ("athletic",)
                and not (
                    _athletic_styles & set(i["style"])
                    if isinstance(i.get("style"), list)
                    else i.get("style", "") in _athletic_styles
                )
            ]
            if _formal_filtered:
                pool = _formal_filtered

        if _use_variability and recent_outfit_item_ids:
            _adaptive_hl = compute_adaptive_half_life(user_outfits)
            for _item in pool:
                _penalty = calculate_item_recency_penalty(
                    _item.get("item_id", ""),
                    user_outfits,
                    half_life_days=_adaptive_hl,
                    max_penalty=0.15,
                )
                if _penalty > 0:
                    _item["composite_score"] = round(_item.get("composite_score", 0.5) - _penalty, 4)
                    _item["_recency_penalty"] = _penalty
            pool.sort(key=lambda x: x.get("composite_score", 0.0), reverse=True)

        if _slot == "accent":
            _preferred_subs = _rules.get("accent_preferred_subcategories", [])
            if _preferred_subs:
                _preferred = [c for c in pool if c.get("subcategory") in _preferred_subs]
                if _preferred:
                    pool = _preferred

            _target_f = targets.get("target_formality", 5)
            if _target_f >= 5:
                _cap_keywords = {"cap", "baseball", "beanie", "bucket hat", "snapback"}
                _no_caps = [
                    c
                    for c in pool
                    if not any(
                        kw in ((c.get("semantic_data") or {}).get("base_type") or "").lower()
                        or kw in (c.get("item_type") or "").lower()
                        for kw in _cap_keywords
                    )
                ]
                if _no_caps:
                    pool = _no_caps

            if _target_f >= 5:
                _jewelry_kw = {
                    "necklace",
                    "earring",
                    "earrings",
                    "bracelet",
                    "ring",
                    "pendant",
                    "chain",
                    "hoop",
                    "stud",
                }
                _has_jewelry = any(
                    any(kw in ((c.get("semantic_data") or {}).get("base_type") or "").lower() for kw in _jewelry_kw)
                    for c in pool
                )
                if not _has_jewelry:
                    try:
                        from methods.retrieval import get_closet_items

                        _all_accent = get_closet_items(user_id, category="accessories")
                        _jewelry = [
                            i
                            for i in _all_accent
                            if any(
                                kw
                                in ((i.get("semantic_data") or {}).get("base_type") or i.get("item_type") or "").lower()
                                for kw in _jewelry_kw
                            )
                        ]
                        if _jewelry:
                            for j in _jewelry:
                                j["target_score"] = score_item_against_targets(j, targets, user_profile or {})
                                j["composite_score"] = j["target_score"]["composite_score"]
                            _best_j = max(_jewelry, key=lambda x: x.get("composite_score", 0))
                            pool.append(_best_j)
                            logger.info(
                                f"[ACCENT] Injected jewelry: {_best_j.get('item_type', '?')} (score={_best_j['composite_score']:.2f})"
                            )
                    except Exception as e:
                        logger.debug(f"[ACCENT] Jewelry injection failed (non-blocking): {e}")

        if not pool:
            logger.warning(f"[GAP] No candidates for slot '{_slot}' — trying flex recovery")
            pool = get_flex_candidates(
                user_id,
                _slot,
                targets,
                reference_embedding,
                user_profile,
                outcome_item_scores=outcome_item_scores,
                excluded_item_ids=excluded_item_ids,
            )
            if not pool:
                logger.warning(f"[GAP] Slot '{_slot}' unresolvable — outfit may be missing this layer")

        if _slot != "accent" and len(pool) > 3:
            _diverse = [pool[0]]
            _seen_colors = {((pool[0].get("semantic_data") or {}).get("color") or "").lower()}
            _seen_types = {((pool[0].get("semantic_data") or {}).get("base_type") or "").lower()}

            for _c in pool[1:]:
                if len(_diverse) >= 3:
                    break
                _c_color = ((_c.get("semantic_data") or {}).get("color") or "").lower()
                _c_type = ((_c.get("semantic_data") or {}).get("base_type") or "").lower()
                if _slot == "feet":
                    if _c_type not in _seen_types:
                        _diverse.append(_c)
                        _seen_types.add(_c_type)
                        _seen_colors.add(_c_color)
                else:
                    if _c_color not in _seen_colors:
                        _diverse.append(_c)
                        _seen_colors.add(_c_color)
                        _seen_types.add(_c_type)

            for _c in pool[1:]:
                if len(_diverse) >= 3:
                    break
                if _c not in _diverse:
                    _diverse.append(_c)

            pool = _diverse + [c for c in pool if c not in _diverse]

        if _slot == "accent":
            result = pool[:3]
        elif _use_variability and len(pool) > 3:
            result = weighted_sample(pool[:7], k=3, score_key="composite_score")
        else:
            result = pool[:3]

        return _slot, result

    # Fetch all slots concurrently
    _slot_sem = asyncio.Semaphore(_SLOT_FETCH_CONCURRENCY)

    async def _fetch_slot_bounded(s):
        async with _slot_sem:
            return await asyncio.to_thread(_fetch_and_score_slot, s)

    with PerfTimer("layer_retrieval", user_id=user_id, slots=len(_slots_to_fetch)):
        _slot_results = await asyncio.gather(
            *[_fetch_slot_bounded(s) for s in sorted(_slots_to_fetch)],
            return_exceptions=True,
        )
        for _res in _slot_results:
            if isinstance(_res, Exception):
                logger.error(f"[SLOT_FETCH] Slot fetch failed: {_res}")
                continue
            _slot, _candidates = _res
            layer_candidates[_slot] = _candidates
            if _candidates:
                logger.info(
                    f"[LAYER:{_slot}] {len(_candidates)} candidates "
                    f"(top score: {_candidates[0].get('composite_score', 0):.3f})"
                )

    if _pick_one_slots:
        _winner = resolve_pick_one(_pick_one_slots, layer_candidates, targets)
        if _winner:
            for _losers in _pick_one_slots:
                if _losers != _winner:
                    layer_candidates.pop(_losers, None)
            if _winner not in _required_slots:
                _required_slots.append(_winner)
        else:
            _fallback = _pick_one_slots[0]
            if _fallback not in _required_slots:
                _required_slots.append(_fallback)
            logger.warning(
                f"[PICK_ONE] No winner from {_pick_one_slots} — promoted '{_fallback}' to required for gap signalling"
            )
        logger.info(f"[PICK_ONE] winner={_winner!r} from {_pick_one_slots}")

    _gap_slots = [s for s in _required_slots if not layer_candidates.get(s)]
    if _gap_slots:
        logger.warning(
            f"[GAP_SIGNAL] Required layer slots with no candidates: {_gap_slots}. "
            f"Consider adding {', '.join(_gap_slots)} items to your closet."
        )

    # Step 5: 2-Phase layer-aware composition
    _all_required_for_cross = _required_slots[:]

    def _compose_candidates():
        import time as _comp_time

        _comp_start = _comp_time.time()
        _composition_perf_start = time.monotonic()

        outfit_cores = cross_product_required(
            required_slots=_all_required_for_cross,
            layer_candidates=layer_candidates,
            targets=targets,
            user_profile=user_profile,
            max_per_slot=3,
        )
        _xprod_elapsed = _comp_time.time() - _comp_start

        if not outfit_cores and layer_candidates:
            _any_slot = next(iter(layer_candidates))
            _pool = layer_candidates[_any_slot]
            if _pool:
                outfit_cores = [
                    {
                        "items": [_pool[0]["item_id"]],
                        "item_details": [_pool[0]],
                        "layer_roles": {_pool[0]["item_id"]: _any_slot},
                        "composite_score": _pool[0].get("composite_score", 0.5),
                        "target_scores": {},
                        "_filled_slots": [_any_slot],
                        "_missing_slots": [s for s in _all_required_for_cross if s != _any_slot],
                    }
                ]

        top_cores = outfit_cores[:10]

        _attach_slots = [
            s
            for s in (_suggested_slots + _optional_slots)
            if s not in _locked_layer_slots and layer_candidates.get(s) and s not in _all_required_for_cross
        ]
        _suggested_slots_set = set(_suggested_slots)

        candidate_outfits: list[dict] = []
        for core in top_cores:
            current_items = list(core["item_details"])
            current_layer_roles = dict(core.get("layer_roles", {}))
            current_score = core["composite_score"]

            _occupied_positions: set = {
                item.get("layer_position") for item in current_items if item.get("layer_position")
            }

            for _slot in _attach_slots:
                if _slot == "accent" and "accent" not in _occupied_positions:
                    slot_pool = layer_candidates.get(_slot, [])
                    if slot_pool:
                        _best_accent = max(slot_pool, key=lambda x: x.get("composite_score", 0))
                        _accent_comp = _best_accent.get("composite_score", 0)
                        _floor = _effective_accent_floor(len(slot_pool))
                        logger.info(
                            f"[ACCENT] Pool: {len(slot_pool)} candidates, "
                            f"best={_accent_comp:.3f} (floor={_floor:.2f}), "
                            f"item={str(_best_accent.get('item_id', '?'))[:8]} "
                            f"cat={_best_accent.get('category')}/{_best_accent.get('subcategory')} "
                            f"color={_best_accent.get('color')}"
                        )
                        if _accent_comp >= _floor:
                            trial = current_items + [_best_accent]
                            trial_result = score_outfit_against_targets(trial, targets, user_profile)
                            _dip = current_score - trial_result["composite_score"]
                            if trial_result["composite_score"] >= current_score - ACCENT_DIP_TOLERANCE:
                                current_items.append(_best_accent)
                                current_layer_roles[_best_accent["item_id"]] = "accent"
                                current_score = trial_result["composite_score"]
                                _occupied_positions.add("accent")
                                logger.info(f"[ACCENT] ATTACHED: dip={_dip:.3f} (tolerance={ACCENT_DIP_TOLERANCE})")
                            else:
                                logger.info(
                                    f"[ACCENT] REJECTED: dip={_dip:.3f} exceeds tolerance={ACCENT_DIP_TOLERANCE}"
                                )
                        else:
                            logger.info(f"[ACCENT] SKIPPED: best score {_accent_comp:.3f} below floor {_floor:.2f}")
                    else:
                        logger.info("[ACCENT] No accent candidates in pool")
                    continue

                _delta = 0.01 if _slot in _suggested_slots_set else PHASE2_ATTACH_MIN_DELTA

                slot_pool = layer_candidates.get(_slot, [])
                best_addon: dict | None = None
                slot_delta = PHASE2_CATEGORY_DELTAS.get(_slot, _delta)
                best_addon_score: float = current_score + slot_delta
                for _addon in slot_pool:
                    _addon_pos = _addon.get("layer_position") or _addon.get("_flex_from")
                    if _addon_pos and _addon_pos in _occupied_positions:
                        continue
                    trial = current_items + [_addon]
                    trial_score = score_outfit_against_targets(trial, targets, user_profile)
                    if trial_score["composite_score"] > best_addon_score:
                        best_addon = _addon
                        best_addon_score = trial_score["composite_score"]
                if best_addon:
                    current_items.append(best_addon)
                    current_layer_roles[best_addon["item_id"]] = _slot
                    current_score = best_addon_score
                    _addon_pos = best_addon.get("layer_position") or best_addon.get("_flex_from")
                    if _addon_pos:
                        _occupied_positions.add(_addon_pos)

            final_score = score_outfit_against_targets(current_items, targets, user_profile)
            candidate_outfits.append(
                {
                    "items": [i["item_id"] for i in current_items],
                    "item_details": current_items,
                    "layer_roles": current_layer_roles,
                    "target_scores": final_score,
                    "composite_score": final_score["composite_score"],
                    "tones": "+".join((i.get("semantic_data") or {}).get("tone", "neutral") for i in current_items),
                    "_gap_slots": _gap_slots,
                }
            )

        _total_comp_elapsed = _comp_time.time() - _comp_start
        _greedy_elapsed = _total_comp_elapsed - _xprod_elapsed
        logger.info(
            f"[COMPOSITION] cross_product={len(outfit_cores)} cores in {_xprod_elapsed:.3f}s "
            f"greedy+gate={_greedy_elapsed:.3f}s total={_total_comp_elapsed:.3f}s "
            f"slots={len(_all_required_for_cross)} max_per_slot=3"
        )

        # --- Full-body (dress/jumpsuit) composition track ---
        if layer_candidates.get("full"):
            _tights_pool: list[dict] = []
            if _weather in ("Cool", "Cold") and layer_candidates.get("bottom"):
                _tights_pool = [
                    i
                    for i in layer_candidates["bottom"]
                    if (i.get("semantic_data") or {}).get("base_type", "") in ("tights", "stockings", "leggings")
                ]

            _top_outers = (
                sorted(layer_candidates.get("outer", []), key=lambda x: x.get("composite_score", 0), reverse=True)[:2]
                if layer_candidates.get("outer")
                else [None]
            )
            _top_feet = (
                sorted(layer_candidates.get("feet", []), key=lambda x: x.get("composite_score", 0), reverse=True)[:2]
                if layer_candidates.get("feet")
                else [None]
            )
            _best_accent = None
            if layer_candidates.get("accent"):
                _acc_sorted = sorted(
                    layer_candidates["accent"], key=lambda x: x.get("composite_score", 0), reverse=True
                )
                _dress_accent_floor = _effective_accent_floor(len(_acc_sorted))
                if _acc_sorted and _acc_sorted[0].get("composite_score", 0) >= _dress_accent_floor:
                    _best_accent = _acc_sorted[0]

            for _dress in layer_candidates["full"]:
                for _outer in _top_outers:
                    for _feet in _top_feet:
                        _dress_items: list[dict] = [_dress]
                        _dress_roles: dict[str, str] = {_dress["item_id"]: "full"}

                        if _outer is not None:
                            _dress_items.append(_outer)
                            _dress_roles[_outer["item_id"]] = "outer"

                        if _tights_pool:
                            _dress_items.append(_tights_pool[0])
                            _dress_roles[_tights_pool[0]["item_id"]] = "bottom_under"

                        if _feet is not None:
                            _dress_items.append(_feet)
                            _dress_roles[_feet["item_id"]] = "feet"

                        if _best_accent:
                            _score_with = score_outfit_against_targets(
                                _dress_items + [_best_accent], targets, user_profile
                            )
                            _score_without = score_outfit_against_targets(_dress_items, targets, user_profile)
                            if (
                                _score_with["composite_score"]
                                >= _score_without["composite_score"] - ACCENT_DIP_TOLERANCE
                            ):
                                _dress_items.append(_best_accent)
                                _dress_roles[_best_accent["item_id"]] = "accent"

                        _dress_final = score_outfit_against_targets(_dress_items, targets, user_profile)
                        candidate_outfits.append(
                            {
                                "items": [i["item_id"] for i in _dress_items],
                                "item_details": _dress_items,
                                "layer_roles": _dress_roles,
                                "target_scores": _dress_final,
                                "composite_score": _dress_final["composite_score"],
                                "tones": "+".join(
                                    (i.get("semantic_data") or {}).get("tone", "neutral") for i in _dress_items
                                ),
                                "_gap_slots": _gap_slots,
                                "_outfit_track": "full",
                            }
                        )
            logger.info(f"[LAYER:full] Added {len(layer_candidates['full'])} dress outfit(s) to candidate pool")

        perf_logger.info(
            json.dumps(
                {
                    "op": "composition",
                    "user": user_id[:8],
                    "ms": round((time.monotonic() - _composition_perf_start) * 1000, 1),
                }
            )
        )

        logger.info(
            f"[USER:{user_id[:8]}] {len(candidate_outfits)} layered outfit candidates "
            f"(weather={_weather}, required={_required_slots}, suggested={_suggested_slots}, "
            f"gaps={_gap_slots})"
        )
        return candidate_outfits

    candidate_outfits = await asyncio.to_thread(_compose_candidates)

    if not candidate_outfits:
        logger.warning("No compatible outfit combinations found")
        return {
            "error": "No compatible outfit combinations found",
            "targets": targets,
            "gap_slots": _gap_slots,
        }

    _sep_count = sum(1 for c in candidate_outfits if c.get("_outfit_track") != "full")
    _full_count = sum(1 for c in candidate_outfits if c.get("_outfit_track") == "full")
    quality_logger.info(
        json.dumps(
            {
                "metric": "track_split",
                "user": user_id[:8],
                "separates": _sep_count,
                "full": _full_count,
                "total": len(candidate_outfits),
            }
        )
    )

    candidate_outfits.sort(key=lambda x: x["composite_score"], reverse=True)

    anchor_item_ids = {resolved_anchor_item_id} if resolved_anchor_item_id else set()

    if USE_SCORECARD_GENERATION:
        logger.warning(f"[SCORECARD] Pre-filtering {len(candidate_outfits)} candidates...")
        _sc_kwargs = {}
        if active_count < SMALL_WARDROBE_THRESHOLD:
            _sc_kwargs = {"min_gate_cap": 2.5, "max_penalty": 5.0}

        with PerfTimer("scorecard_filter", user_id=user_id, candidates=len(candidate_outfits)):
            filtered_candidates = filter_candidates_with_scorecard(
                candidate_outfits,
                targets,
                recent_outfit_item_ids=recent_outfit_item_ids if _use_variability else None,
                anchor_item_ids=anchor_item_ids if _use_variability else None,
                **_sc_kwargs,
            )

        if len(filtered_candidates) < 3:
            logger.warning(
                f"[SCORECARD] Filter too aggressive ({len(filtered_candidates)} remaining), using top by embedding"
            )
            top_candidates = candidate_outfits[:top_n_candidates]
        else:
            logger.warning(f"[SCORECARD] Filtered to {len(filtered_candidates)} candidates")
            top_candidates = filtered_candidates[:top_n_candidates]

        _filter_fallback = len(filtered_candidates) < 3
        _effective_post = len(candidate_outfits) if _filter_fallback else len(filtered_candidates)
        quality_logger.info(
            json.dumps(
                {
                    "metric": "scorecard_filter",
                    "user": user_id[:8],
                    "pre_filter": len(candidate_outfits),
                    "post_filter": len(filtered_candidates),
                    "effective_post": _effective_post,
                    "filter_rate": round(1 - len(filtered_candidates) / len(candidate_outfits), 2)
                    if candidate_outfits
                    else 0,
                    "fallback": _filter_fallback,
                    "small_wardrobe": active_count < SMALL_WARDROBE_THRESHOLD,
                }
            )
        )
    else:
        logger.warning("[SCORECARD] DISABLED - skipping pre-filter")
        top_candidates = candidate_outfits[:top_n_candidates]

    _pre_llm_count = len(top_candidates)
    _filtered_for_llm = []
    for _outfit in top_candidates:
        _reason = _hard_exclude(_outfit, targets)
        if _reason:
            logger.info(f"[HARD_EXCLUDE] {_reason}")
        else:
            _filtered_for_llm.append(_outfit)

    if not _filtered_for_llm and top_candidates:
        logger.warning(
            f"[HARD_EXCLUDE] All {len(top_candidates)} candidates excluded, passing top candidate through as fallback"
        )
        _filtered_for_llm = [top_candidates[0]]

    if _pre_llm_count != len(_filtered_for_llm):
        logger.info(
            f"[HARD_EXCLUDE] Removed {_pre_llm_count - len(_filtered_for_llm)}/{_pre_llm_count} candidates pre-LLM"
        )

    top_candidates = _filtered_for_llm

    if len(top_candidates) > MAX_LLM_SCORING_CANDIDATES:
        logger.info(
            f"[USER:{user_id[:8]}] Reducing candidates from {len(top_candidates)} to {MAX_LLM_SCORING_CANDIDATES}"
        )
        top_candidates = top_candidates[:MAX_LLM_SCORING_CANDIDATES]

    _skip_gate_fired = _should_skip_llm_scoring(top_candidates)

    if _skip_gate_fired and SKIP_LLM_SCORING_LIVE:
        logger.info(f"[USER:{user_id[:8]}] Skipping LLM scoring (high-confidence, LIVE)")
        scored_outfits = _apply_deterministic_scores(top_candidates, targets)
    else:
        logger.info(f"[USER:{user_id[:8]}] LLM scoring top {len(top_candidates)} candidates")
        with PerfTimer("batch_scoring", user_id=user_id, candidates=len(top_candidates)):
            scored_outfits = await score_outfits_batch(
                candidates=top_candidates,
                occasion=targets.get("occasion", "Casual"),
                season=targets.get("season", "All seasons"),
                weather=targets.get("weather", "Mild"),
                targets=targets,
                user_profile=user_profile,
                model=OUTFIT_SCORING_MODEL,
            )

    if _skip_gate_fired and not SKIP_LLM_SCORING_LIVE:
        _det_top = max(top_candidates, key=lambda c: c.get("composite_score", 0))
        _llm_top = max(scored_outfits, key=lambda o: o.get("openai_score", 0))
        _det_pick_id = tuple(i["item_id"] for i in _det_top.get("item_details", []))
        _llm_pick_id = tuple(i["item_id"] for i in _llm_top.get("item_details", []))
        quality_logger.info(
            json.dumps(
                {
                    "metric": "skip_llm_shadow",
                    "user": user_id[:8],
                    "would_skip": True,
                    "det_composite": round(_det_top.get("composite_score", 0), 3),
                    "llm_agreed": _det_pick_id == _llm_pick_id,
                    "llm_top_score": round(_llm_top.get("openai_score", 0), 1),
                }
            )
        )

    _det_winner_idx = None
    _llm_winner_idx = None
    if len(scored_outfits) > 1:
        _det_winner_idx = max(
            range(len(scored_outfits)),
            key=lambda i: scored_outfits[i].get("target_scores", {}).get("composite_score", 0),
        )
        _llm_winner_idx = max(range(len(scored_outfits)), key=lambda i: scored_outfits[i].get("openai_score", 0))

    if USE_SCORECARD_GENERATION:
        for i, outfit in enumerate(scored_outfits):
            raw_llm_score = outfit.get("openai_score", 5.0)
            gate_cap = top_candidates[i].get("_gate_cap", 10.0)
            total_penalty = top_candidates[i].get("_total_penalty", 0.0)

            final_score = max(0, min(gate_cap, raw_llm_score - total_penalty))

            outfit["raw_llm_score"] = raw_llm_score
            outfit["openai_score"] = final_score
            outfit["scorecard_adjustment"] = {
                "gate_cap": gate_cap,
                "total_penalty": total_penalty,
                "delta": final_score - raw_llm_score,
            }

            logger.info(
                f"[SCORECARD] Outfit {i + 1}: raw={raw_llm_score:.1f} → final={final_score:.1f} "
                f"(cap={gate_cap:.1f}, penalty={total_penalty:.1f})"
            )

    for i, outfit in enumerate(scored_outfits):
        outfit["outfit_id"] = f"generated_{user_id}_{i}"
        outfit["targets"] = targets
        outfit["items"] = [
            {
                **item,
                "role": "anchor"
                if resolved_anchor_item_id and item["item_id"] == resolved_anchor_item_id
                else ("seed" if item["item_id"] in seed_items else "suggested"),
            }
            for item in outfit["item_details"]
        ]

    for outfit in scored_outfits:
        target_composite = outfit.get("target_scores", {}).get("composite_score", 0.5)
        llm_score = outfit.get("openai_score", 5) / 10.0
        outfit["final_score"] = _adaptive_blend(target_composite, llm_score)

    for _qi, _qo in enumerate(scored_outfits):
        _ts = _qo.get("target_scores", {})
        quality_logger.info(
            json.dumps(
                {
                    "metric": "candidate_scores",
                    "user": user_id[:8],
                    "idx": _qi,
                    "target_composite": round(_ts.get("composite_score") or 0, 3),
                    "formality": round(_ts.get("avg_formality_score") or 0, 3),
                    "vibe": round(_ts.get("avg_vibe_score") or 0, 3),
                    "palette": round(_ts.get("avg_palette_score") or 0, 3),
                    "weather": round(_ts.get("avg_weather_score") or 0, 3),
                    "profile": round(_ts.get("avg_profile_score") or 0, 3),
                    "coherence": round(_ts.get("coherence_score") or 0, 3),
                    "llm_score": _qo.get("openai_score", 0),
                    "final_score": round(_qo.get("final_score", 0), 3),
                    "track": _qo.get("_outfit_track", "separates"),
                }
            )
        )

    if _det_winner_idx is not None and len(scored_outfits) > 1:
        _det_scores = sorted(
            [o.get("target_scores", {}).get("composite_score", 0) for o in scored_outfits], reverse=True
        )
        _llm_scores = sorted([o.get("openai_score", 0) for o in scored_outfits], reverse=True)
        _final_winner_idx = max(range(len(scored_outfits)), key=lambda i: scored_outfits[i].get("final_score", 0))
        logger.info(
            f"[RERANK] det=#{_det_winner_idx + 1} "
            f"llm=#{_llm_winner_idx + 1} "
            f"final=#{_final_winner_idx + 1} "
            f"llm_changed_det={'Y' if _det_winner_idx != _llm_winner_idx else 'N'} "
            f"scorecard_changed_llm={'Y' if _llm_winner_idx != _final_winner_idx else 'N'} "
            f"det_top={_det_scores[0]:.3f} det_spread={_det_scores[0] - _det_scores[-1]:.3f} "
            f"llm_top={_llm_scores[0]:.1f} llm_spread={_llm_scores[0] - _llm_scores[-1]:.1f}"
        )

        quality_logger.info(
            json.dumps(
                {
                    "metric": "rerank_agreement",
                    "user": user_id[:8],
                    "n_candidates": len(scored_outfits),
                    "det_winner": _det_winner_idx,
                    "llm_winner": _llm_winner_idx,
                    "final_winner": _final_winner_idx,
                    "llm_changed_det": _det_winner_idx != _llm_winner_idx,
                    "det_top": round(_det_scores[0], 3),
                    "llm_top": round(_llm_scores[0], 1),
                }
            )
        )
    else:
        quality_logger.info(
            json.dumps(
                {
                    "metric": "rerank_agreement",
                    "user": user_id[:8],
                    "n_candidates": len(scored_outfits),
                    "det_winner": 0,
                    "llm_winner": 0,
                    "final_winner": 0,
                    "llm_changed_det": False,
                }
            )
        )

    if _use_variability and len(scored_outfits) > 1:
        sorted_outfits = sorted(scored_outfits, key=lambda x: x["final_score"], reverse=True)
        top_outfits = sorted_outfits[: min(3, len(sorted_outfits))]
        best_outfit = weighted_sample(top_outfits, k=1, score_key="final_score")[0]
        logger.info(f"[VARIABILITY] Selected outfit via weighted sampling (score: {best_outfit['final_score']:.2f})")
    else:
        best_outfit = max(scored_outfits, key=lambda x: x["final_score"])

    COMPOSITE_FLOOR = float(os.getenv("OUTFIT_COMPOSITE_FLOOR", "0.55"))
    _best_target_score = best_outfit.get("target_scores", {}).get("composite_score", 1.0)
    if _best_target_score < COMPOSITE_FLOOR and best_outfit.get("item_details"):
        logger.warning(
            f"[FLOOR] Outfit composite {_best_target_score:.3f} below floor {COMPOSITE_FLOOR}. "
            f"Attempting weakest-item swap."
        )
        _item_scores = best_outfit.get("target_scores", {}).get("item_scores", [])
        _details = best_outfit.get("item_details", [])

        if _item_scores and len(_item_scores) == len(_details):
            _worst_idx = -1
            _worst_comp = 1.0
            for _i, _iscore in enumerate(_item_scores):
                _iid = _details[_i].get("item_id", "")
                if _iid == resolved_anchor_item_id:
                    continue
                if _iscore.get("composite_score", 1.0) < _worst_comp:
                    _worst_comp = _iscore.get("composite_score", 1.0)
                    _worst_idx = _i

            if _worst_idx >= 0:
                _worst_item = _details[_worst_idx]
                _worst_layer = _worst_item.get("layer_position", "")
                _worst_id = _worst_item.get("item_id", "")

                _outfit_ids = {str(d.get("item_id", "")) for d in _details}
                _alts = [
                    c for c in layer_candidates.get(_worst_layer, []) if str(c.get("item_id", "")) not in _outfit_ids
                ]
                if _alts:
                    _alt = _alts[0]
                    _swapped_items = list(_details)
                    _swapped_items[_worst_idx] = _alt
                    _swap_score = score_outfit_against_targets(_swapped_items, targets, user_profile)
                    if _swap_score["composite_score"] > _best_target_score:
                        logger.info(
                            f"[FLOOR] Swap improved score: {_best_target_score:.3f} → "
                            f"{_swap_score['composite_score']:.3f} "
                            f"(replaced {_worst_layer} item {_worst_id[:8]})"
                        )
                        best_outfit["item_details"] = _swapped_items
                        best_outfit["target_scores"] = _swap_score
                        best_outfit["composite_score"] = _swap_score["composite_score"]
                        _existing_roles = best_outfit.get("layer_roles", {})
                        _existing_roles.pop(_worst_id, None)
                        _existing_roles[_alt.get("item_id", "")] = _worst_layer
                        best_outfit["layer_roles"] = _existing_roles
                        best_outfit["items"] = [
                            {
                                **item,
                                "role": "anchor"
                                if resolved_anchor_item_id and item["item_id"] == resolved_anchor_item_id
                                else ("seed" if item["item_id"] in seed_items else "suggested"),
                            }
                            for item in _swapped_items
                        ]
                        _llm_score = best_outfit.get("openai_score", 5) / 10.0
                        best_outfit["final_score"] = _adaptive_blend(_swap_score["composite_score"], _llm_score)
                        best_outfit["_floor_swap"] = True
                    else:
                        logger.info("[FLOOR] Swap did not improve score, keeping original")

    if _ENABLE_SCORECARD_AUDIT:
        try:
            from methods.outfit_scorecard import OutfitScorecard

            _sc = OutfitScorecard()
            _audit_items = best_outfit.get("item_details") or best_outfit.get("items", [])

            _audit_result = await _sc.evaluate(_audit_items, targets=targets)

            if _audit_result:
                quality_logger.info(
                    json.dumps(
                        {
                            "metric": "scorecard_audit",
                            "user": user_id[:8],
                            "track": best_outfit.get("_outfit_track", "separates"),
                            "target_composite": round(
                                best_outfit.get("target_scores", {}).get("composite_score", 0), 3
                            ),
                            "final_score": round(best_outfit.get("final_score", 0), 3),
                            "scorecard_overall": round(getattr(_audit_result, "overall", 0), 2),
                            "context_fit": round(getattr(_audit_result, "context_fit", 0), 2),
                            "silhouette_balance": round(getattr(_audit_result, "silhouette_balance", 0), 2),
                            "cohesion": round(getattr(_audit_result, "cohesion", 0), 2),
                            "item_count": len(_audit_items),
                            "occasion": targets.get("occasion", ""),
                            "floor_swap": best_outfit.get("_floor_swap", False),
                        }
                    )
                )
                logger.info(
                    f"[SCORECARD_AUDIT] overall={getattr(_audit_result, 'overall', 0):.1f} "
                    f"context_fit={getattr(_audit_result, 'context_fit', 0):.1f} "
                    f"silhouette={getattr(_audit_result, 'silhouette_balance', 0):.1f} "
                    f"cohesion={getattr(_audit_result, 'cohesion', 0):.1f}"
                )
        except Exception as e:
            logger.warning(f"[SCORECARD_AUDIT] Failed (non-blocking): {e}")

    best_outfit["anchor_used"] = None
    if anchor and resolved_anchor_item_id:
        best_outfit["anchor_used"] = {
            "type": anchor["type"],
            "item_id": resolved_anchor_item_id,
            "category": resolved_anchor_category,
            "anchor_type": anchor_type,
        }

    best_outfit["auto_anchor"] = auto_anchor
    if auto_anchor:
        best_outfit["anchor_reason"] = anchor_reason
        best_outfit["anchor_confidence"] = anchor_confidence
        best_outfit["anchor_source"] = anchor_source
        best_outfit["anchor_type"] = anchor_type
        best_outfit["anchor_direction"] = anchor.get("direction") if anchor else None

    target_score = best_outfit["target_scores"]["composite_score"]
    if target_score >= 0.7:
        best_outfit["match_quality"] = "good"
    elif target_score >= 0.5:
        best_outfit["match_quality"] = "partial"
        best_outfit["match_notes"] = []
        if best_outfit["target_scores"].get("palette_score", 1.0) < 0.5:
            best_outfit["match_notes"].append("color")
        if best_outfit["target_scores"].get("formality_score", 1.0) < 0.5:
            best_outfit["match_notes"].append("formality")
        if best_outfit["target_scores"].get("vibe_score", 1.0) < 0.5:
            best_outfit["match_notes"].append("style")
    else:
        best_outfit["match_quality"] = "poor"
        best_outfit["match_notes"] = ["Limited items in closet match this request"]

    elapsed = time.time() - start_time
    logger.info(
        f"[USER:{user_id[:8]}] ✓ Best outfit: target={best_outfit['target_scores']['composite_score']:.2f}, "
        f"llm={best_outfit['openai_score']}/10, final={best_outfit['final_score']:.2f} in {elapsed:.2f}s"
    )

    quality_logger.info(
        json.dumps(
            {
                "metric": "generation_summary",
                "user": user_id[:8],
                "winner_composite": round(best_outfit["target_scores"].get("composite_score") or 0, 3),
                "winner_llm": best_outfit.get("openai_score") or 0,
                "winner_final": round(best_outfit.get("final_score") or 0, 3),
                "winner_track": best_outfit.get("_outfit_track", "separates"),
                "match_quality": best_outfit.get("match_quality", "unknown"),
                "floor_swap": best_outfit.get("_floor_swap", False),
                "n_candidates": len(scored_outfits),
                "occasion": targets.get("occasion", ""),
            }
        )
    )

    _raw_gap_slots = best_outfit.get("_gap_slots", [])
    if _raw_gap_slots:
        best_outfit["gaps_detected"] = build_gaps_detected(
            gap_slots=_raw_gap_slots,
            weather=targets.get("weather", "Mild"),
        )
    else:
        best_outfit["gaps_detected"] = []

    perf_logger.info(
        json.dumps(
            {
                "op": "create_outfit_total",
                "user": user_id[:8],
                "ms": round((time.monotonic() - _create_outfit_perf_start) * 1000, 1),
            }
        )
    )

    best_outfit["_layer_candidates"] = {
        slot: [
            {
                k: c.get(k)
                for k in (
                    "item_id",
                    "category",
                    "subcategory",
                    "composite_score",
                    "target_score",
                    "semantic_data",
                    "color",
                    "style",
                    "layer_position",
                    "formality",
                )
            }
            for c in candidates_list
        ]
        for slot, candidates_list in layer_candidates.items()
    }

    return best_outfit


async def create_outfit_options(
    user_id: str,
    user_prompt: str,
    num_options: int = 3,
    seed_items: list[str] | None = None,
    filters: dict | None = None,
    user_profile: dict | None = None,
) -> list[dict]:
    """
    Generate multiple outfit options for user to choose from.
    """
    from . import (
        OUTFIT_SCORING_MODEL,
        get_openai_client,
    )
    from .anchor import (
        get_candidates_for_layer,
        resolve_pick_one,
    )
    from .composition import (
        build_gaps_detected,
        cross_product_required,
    )
    from .scoring import (
        _SLOT_FETCH_CONCURRENCY,
        MAX_LLM_SCORING_CANDIDATES,
        SKIP_LLM_SCORING_LIVE,
        _adaptive_blend,
        _apply_deterministic_scores,
        _hard_exclude,
        _should_skip_llm_scoring,
        get_fashionclip_model,
        score_outfit_against_targets,
        score_outfits_batch,
    )
    from .targets import infer_outfit_targets

    seed_items = seed_items or []
    import time

    start_time = time.time()

    if not user_prompt or not isinstance(user_prompt, str):
        return [{"error": "user_prompt is required and must be a string"}]

    if len(user_prompt) > 500:
        return [{"error": "user_prompt must be 500 characters or less"}]

    if not user_id or not isinstance(user_id, str):
        return [{"error": "user_id is required and must be a string"}]

    logger.info(f"[USER:{user_id[:8]}] Creating {num_options} outfit options for: '{user_prompt}'")

    if num_options < 1:
        num_options = 1
    elif num_options > 5:
        logger.warning(f"num_options={num_options} too high, capping at 5")
        num_options = 5

    llm_client = get_openai_client()

    with PerfTimer("target_inference", user_id=user_id):
        targets = await infer_outfit_targets(
            user_profile=user_profile or {},
            request_text=user_prompt,
            context={"user_id": user_id},
            llm_client=llm_client,
        )

    logger.info(
        f"[USER:{user_id[:8]}] Targets: formality={targets['target_formality']}, vibes={targets['target_vibes']}"
    )

    model, processor = await asyncio.to_thread(get_fashionclip_model)

    if seed_items:
        seed_item = await asyncio.to_thread(get_item_by_id, seed_items[0], False, True)
        if not seed_item:
            return [{"error": "Seed item not found"}]
        reference_embedding = seed_item["image_embedding"]
    else:
        context_text = f"{' '.join(targets['target_vibes'])} {targets['occasion']} outfit"
        if targets["target_palette"]:
            context_text += f" in {', '.join(targets['target_palette'][:2])} colors"
        reference_embedding = await asyncio.to_thread(generate_text_embedding, context_text, model, processor)
        if hasattr(reference_embedding, "tolist"):
            reference_embedding = reference_embedding.tolist()

    from services.clothing_taxonomy import WEATHER_LAYER_RULES as _WLR_OPT

    _opt_weather = targets.get("weather", "Mild")
    _opt_rules = targets.get("weather_layer_rules", _WLR_OPT.get(_opt_weather, _WLR_OPT["Mild"]))
    _opt_required = list(_opt_rules.get("required", ["base", "bottom", "feet"]))
    _opt_suggested = list(_opt_rules.get("suggested", []))
    _opt_optional = list(_opt_rules.get("optional", []))
    _opt_pick_one = list(_opt_rules.get("pick_one", []))
    _opt_excluded = set(_opt_rules.get("excluded", []))
    _opt_all_slots = (
        set(_opt_required) | set(_opt_suggested) | set(_opt_optional) | set(_opt_pick_one)
    ) - _opt_excluded

    items_per_category = max(6, num_options + 3)
    exclude_item_ids = set(filters.get("exclude_items", [])) if filters else set()
    exclude_colors = set(c.lower() for c in filters.get("exclude_colors", [])) if filters else set()

    layer_candidates_opt: dict[str, list[dict]] = {}

    def _fetch_opt_slot(slot):
        pool = get_candidates_for_layer(
            user_id=user_id,
            layer_position=slot,
            targets=targets,
            reference_embedding=reference_embedding,
            top_k=items_per_category * 2,
            excluded_item_ids=list(exclude_item_ids),
            user_profile=user_profile,
        )
        if exclude_colors:
            pool = [i for i in pool if i.get("color", "").lower() not in exclude_colors]
        pool.sort(key=lambda x: x.get("composite_score", 0.0), reverse=True)
        return slot, pool[:items_per_category]

    _opt_sem = asyncio.Semaphore(_SLOT_FETCH_CONCURRENCY)

    async def _fetch_opt_slot_bounded(slot):
        async with _opt_sem:
            return await asyncio.to_thread(_fetch_opt_slot, slot)

    _opt_slot_results = await asyncio.gather(
        *[_fetch_opt_slot_bounded(s) for s in sorted(_opt_all_slots)],
        return_exceptions=True,
    )
    for _res in _opt_slot_results:
        if isinstance(_res, Exception):
            logger.error(f"[SLOT_FETCH_OPT] Slot fetch failed: {_res}")
            continue
        _slot, _candidates = _res
        layer_candidates_opt[_slot] = _candidates

    if _opt_pick_one:
        _opt_winner = resolve_pick_one(_opt_pick_one, layer_candidates_opt, targets)
        if _opt_winner:
            for _sl in _opt_pick_one:
                if _sl != _opt_winner:
                    layer_candidates_opt.pop(_sl, None)
            if _opt_winner not in _opt_required:
                _opt_required.append(_opt_winner)
        else:
            _opt_fallback = _opt_pick_one[0]
            if _opt_fallback not in _opt_required:
                _opt_required.append(_opt_fallback)

    if "full" not in layer_candidates_opt:
        _full_pool_opt = get_candidates_for_layer(
            user_id=user_id,
            layer_position="full",
            targets=targets,
            reference_embedding=reference_embedding,
            top_k=5,
            excluded_item_ids=list(exclude_item_ids),
            user_profile=user_profile,
        )
        if _full_pool_opt:
            layer_candidates_opt["full"] = _full_pool_opt[:3]
            logger.info(f"[LAYER:full] {len(layer_candidates_opt['full'])} dress/jumpsuit candidates (options path)")

    _opt_gap_slots = [s for s in _opt_required if not layer_candidates_opt.get(s)]
    if _opt_gap_slots:
        logger.warning(f"[GAP_SIGNAL] Options path — required slots with no candidates: {_opt_gap_slots}")

    def _compose_opt_candidates():
        outfit_cores_opt = cross_product_required(
            required_slots=_opt_required,
            layer_candidates=layer_candidates_opt,
            targets=targets,
            user_profile=user_profile,
            max_per_slot=min(3, items_per_category),
        )

        _attach_opt = [
            s for s in (_opt_suggested + _opt_optional) if layer_candidates_opt.get(s) and s not in _opt_required
        ]

        candidate_outfits = []
        for _core in outfit_cores_opt[: max(num_options * 3, 12)]:
            _curr_items = list(_core["item_details"])
            _curr_roles = dict(_core.get("layer_roles", {}))
            _curr_score = _core["composite_score"]
            _occ_pos: set = {i.get("layer_position") for i in _curr_items if i.get("layer_position")}
            for _add_slot in _attach_opt:
                for _addon in layer_candidates_opt.get(_add_slot, []):
                    _addon_pos = _addon.get("layer_position") or _addon.get("_flex_from")
                    if _addon_pos and _addon_pos in _occ_pos:
                        continue
                    _trial = _curr_items + [_addon]
                    _ts = score_outfit_against_targets(_trial, targets, user_profile)
                    if _ts["composite_score"] > _curr_score:
                        _curr_items.append(_addon)
                        _curr_roles[_addon["item_id"]] = _add_slot
                        _curr_score = _ts["composite_score"]
                        if _addon_pos:
                            _occ_pos.add(_addon_pos)
                        break

            _final_score = score_outfit_against_targets(_curr_items, targets, user_profile)
            if _final_score["coherence_score"] < 0.5:
                continue
            candidate_outfits.append(
                {
                    "items": [i["item_id"] for i in _curr_items],
                    "item_details": _curr_items,
                    "layer_roles": _curr_roles,
                    "target_scores": _final_score,
                    "composite_score": _final_score["composite_score"],
                    "tones": "+".join((i.get("semantic_data") or {}).get("tone", "neutral") for i in _curr_items),
                }
            )

        # --- Full-body track (options path) ---
        if layer_candidates_opt.get("full"):
            _tights_pool_opt: list[dict] = []
            if _opt_weather in ("Cool", "Cold") and layer_candidates_opt.get("bottom"):
                _tights_pool_opt = [
                    i
                    for i in layer_candidates_opt["bottom"]
                    if (i.get("semantic_data") or {}).get("base_type", "") in ("tights", "stockings", "leggings")
                ]

            for _dress_opt in layer_candidates_opt["full"]:
                _do_items: list[dict] = [_dress_opt]
                _do_roles: dict[str, str] = {_dress_opt["item_id"]: "full"}

                if layer_candidates_opt.get("outer"):
                    _do_outer = max(layer_candidates_opt["outer"], key=lambda x: x.get("composite_score", 0))
                    _do_items.append(_do_outer)
                    _do_roles[_do_outer["item_id"]] = "outer"

                if _tights_pool_opt:
                    _do_items.append(_tights_pool_opt[0])
                    _do_roles[_tights_pool_opt[0]["item_id"]] = "bottom_under"

                if layer_candidates_opt.get("feet"):
                    _do_feet = max(layer_candidates_opt["feet"], key=lambda x: x.get("composite_score", 0))
                    _do_items.append(_do_feet)
                    _do_roles[_do_feet["item_id"]] = "feet"

                _do_final = score_outfit_against_targets(_do_items, targets, user_profile)
                if _do_final["coherence_score"] < 0.5:
                    continue
                candidate_outfits.append(
                    {
                        "items": [i["item_id"] for i in _do_items],
                        "item_details": _do_items,
                        "layer_roles": _do_roles,
                        "target_scores": _do_final,
                        "composite_score": _do_final["composite_score"],
                        "tones": "+".join((i.get("semantic_data") or {}).get("tone", "neutral") for i in _do_items),
                        "_outfit_track": "full",
                    }
                )

        logger.info(
            f"[USER:{user_id[:8]}] {len(candidate_outfits)} layered outfit options "
            f"(weather={_opt_weather}, required={_opt_required})"
        )
        return candidate_outfits

    candidate_outfits = await asyncio.to_thread(_compose_opt_candidates)

    if not candidate_outfits:
        logger.warning("No compatible outfit combinations found")
        return [{"error": "No compatible outfit combinations found", "targets": targets}]

    candidate_outfits.sort(key=lambda x: x["composite_score"], reverse=True)
    top_candidates = candidate_outfits[: min(num_options * 2, MAX_LLM_SCORING_CANDIDATES)]

    logger.info(f"[USER:{user_id[:8]}] Batch scoring top {len(top_candidates)} candidates")

    _pre_llm_opt = len(top_candidates)
    _filtered_opt = [o for o in top_candidates if not _hard_exclude(o, targets)]
    if not _filtered_opt and top_candidates:
        _filtered_opt = [top_candidates[0]]
    if _pre_llm_opt != len(_filtered_opt):
        logger.info(f"[HARD_EXCLUDE] options path: removed {_pre_llm_opt - len(_filtered_opt)}/{_pre_llm_opt}")
    top_candidates = _filtered_opt

    _skip_gate_fired_opt = _should_skip_llm_scoring(top_candidates)

    if _skip_gate_fired_opt and SKIP_LLM_SCORING_LIVE:
        logger.info(f"[USER:{user_id[:8]}] Skipping LLM scoring for options (high-confidence, LIVE)")
        scored_outfits = _apply_deterministic_scores(top_candidates, targets)
    else:
        with PerfTimer("batch_scoring", user_id=user_id, candidates=len(top_candidates), path="options"):
            scored_outfits = await score_outfits_batch(
                candidates=top_candidates,
                occasion=targets.get("occasion", "Casual"),
                season=targets.get("season", "All seasons"),
                weather=targets.get("weather", "Mild"),
                targets=targets,
                user_profile=user_profile,
                model=OUTFIT_SCORING_MODEL,
            )

    if _skip_gate_fired_opt and not SKIP_LLM_SCORING_LIVE:
        _det_top_opt = max(top_candidates, key=lambda c: c.get("composite_score", 0))
        _llm_top_opt = max(scored_outfits, key=lambda o: o.get("openai_score", 0))
        _det_pick_id_opt = tuple(i["item_id"] for i in _det_top_opt.get("item_details", []))
        _llm_pick_id_opt = tuple(i["item_id"] for i in _llm_top_opt.get("item_details", []))
        quality_logger.info(
            json.dumps(
                {
                    "metric": "skip_llm_shadow",
                    "user": user_id[:8],
                    "path": "options",
                    "would_skip": True,
                    "det_composite": round(_det_top_opt.get("composite_score", 0), 3),
                    "llm_agreed": _det_pick_id_opt == _llm_pick_id_opt,
                    "llm_top_score": round(_llm_top_opt.get("openai_score", 0), 1),
                }
            )
        )

    for i, outfit in enumerate(scored_outfits):
        outfit["outfit_id"] = f"option_{user_id}_{i}"
        outfit["targets"] = targets
        outfit["items"] = [
            {**item, "role": "seed" if item["item_id"] in seed_items else "suggested"}
            for item in outfit["item_details"]
        ]

        target_composite = outfit.get("target_scores", {}).get("composite_score", 0.5)
        llm_score = outfit.get("openai_score", 5) / 10.0
        outfit["final_score"] = _adaptive_blend(target_composite, llm_score)

    if filters and "min_score" in filters:
        min_score = filters["min_score"]
        scored_outfits = [o for o in scored_outfits if o.get("final_score", 0) >= min_score]
        logger.info(f"Filtered to {len(scored_outfits)} outfits with score >= {min_score}")

    scored_outfits.sort(key=lambda x: x.get("final_score", 0), reverse=True)

    final_options = []
    for outfit in scored_outfits:
        if len(final_options) >= num_options:
            break
        outfit_item_ids = {str(i.get("item_id", "")) for i in outfit.get("items", [])}
        too_similar = False
        for selected in final_options:
            selected_ids = {str(i.get("item_id", "")) for i in selected.get("items", [])}
            intersection = outfit_item_ids & selected_ids
            union = outfit_item_ids | selected_ids
            jaccard = len(intersection) / max(1, len(union))
            if jaccard > 0.4:
                too_similar = True
                break
        if not too_similar:
            final_options.append(outfit)

    if len(final_options) < num_options:
        for outfit in scored_outfits:
            if outfit not in final_options:
                final_options.append(outfit)
            if len(final_options) >= num_options:
                break

    _opt_gaps = (
        build_gaps_detected(
            gap_slots=_opt_gap_slots,
            weather=_opt_weather,
        )
        if _opt_gap_slots
        else []
    )
    for _opt in final_options:
        _opt["gaps_detected"] = _opt_gaps

    for _qi, _qo in enumerate(final_options):
        _ts = _qo.get("target_scores", {})
        quality_logger.info(
            json.dumps(
                {
                    "metric": "candidate_scores",
                    "user": user_id[:8],
                    "path": "options",
                    "idx": _qi,
                    "target_composite": round(_ts.get("composite_score") or 0, 3),
                    "formality": round(_ts.get("avg_formality_score") or 0, 3),
                    "vibe": round(_ts.get("avg_vibe_score") or 0, 3),
                    "palette": round(_ts.get("avg_palette_score") or 0, 3),
                    "weather": round(_ts.get("avg_weather_score") or 0, 3),
                    "profile": round(_ts.get("avg_profile_score") or 0, 3),
                    "coherence": round(_ts.get("coherence_score") or 0, 3),
                    "llm_score": _qo.get("openai_score", 0),
                    "final_score": round(_qo.get("final_score", 0), 3),
                    "track": _qo.get("_outfit_track", "separates"),
                }
            )
        )

    elapsed = time.time() - start_time
    logger.info(f"[USER:{user_id[:8]}] ✓ Returning {len(final_options)} outfit options in {elapsed:.2f}s")
    for i, opt in enumerate(final_options, 1):
        logger.info(
            f"[USER:{user_id[:8]}]   Option {i}: target={opt.get('target_scores', {}).get('composite_score', 0):.2f}, "
            f"llm={opt.get('openai_score', 0)}/10, final={opt.get('final_score', 0):.2f}"
        )

    return final_options
