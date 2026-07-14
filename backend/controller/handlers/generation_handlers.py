"""
Generation handler mixin — outfit generation, multi-gen, fast refine, refine.
Covers single/multi outfit creation, refinement, and fast-refine swap.
"""

import asyncio
import logging
import random

import numpy as np

from controller.constants import CATEGORY_KEYWORDS, GENERATION_COMPARISON_KEYWORDS
from controller.handlers import attach_display_images
from controller.response_formatter import (
    format_error_response,
    format_outfit_generation_response,
)
from controller.session_state import ConversationFlow
from methods.generation import create_outfit
from methods.retrieval import get_closet_items, get_matching_items

logger = logging.getLogger(__name__)


def _cold_start_fallback_line(occasion: str | None) -> str:
    """Last-resort phrasing when the coaching LLM fails in cold-start generation.
    Phase A §1.6: no prescriptive hardcoded outfit. When occasion is unset (or
    is the default 'casual' placeholder), ask for it. When occasion is known,
    apologize softly and keep the conversation moving so we don't pretend the
    user didn't already tell us what they're doing."""
    if not occasion or occasion.strip().lower() == "casual":
        return "Tell me the occasion and I'll build from there — wedding, dinner, office is a different read each time."
    return f"Let me try that {occasion} read again — any colors or pieces you're drawn to?"


class GenerationHandlersMixin:
    """Mixin providing outfit generation handler methods for MiraController."""

    def _voice_mode_vibe_already_asked(self) -> bool:
        if self.fsm is None:
            return False
        return bool(self.fsm.in_session_state.get("voice_mode_vibe_asked"))

    def _mark_voice_mode_vibe_asked(self) -> None:
        if self.fsm is not None:
            self.fsm.in_session_state["voice_mode_vibe_asked"] = True

    def _user_input_describes_full_outfit(self, user_input: str) -> bool:
        """Heuristic: the user has already described a specific outfit (≥2
        garment-category words in the same message). When true, don't ask
        the voice-mode vibe clarifier — the outfit is on the table, the
        user wants coaching on what they've said, not a lane question.

        Matches the Phase A validation catch where David said "Navy blazer,
        white shirt, charcoal trousers, brown oxfords. Board presentation
        today." and Eura responded "you leaning more polished or relaxed?"
        — the clarifier firing when the outfit and occasion are both stated.
        """
        if not user_input:
            return False
        lower = user_input.lower()
        # Non-exhaustive but covers the common garment categories. Matching
        # on word boundaries is important so "chinos" doesn't match "chi",
        # etc. — use split-and-check to keep the regex surface simple.
        categories = {
            "blazer",
            "suit",
            "jacket",
            "coat",
            "cardigan",
            "vest",
            "shirt",
            "button-down",
            "oxford",
            "polo",
            "tee",
            "t-shirt",
            "top",
            "crewneck",
            "sweatshirt",
            "hoodie",
            "sweater",
            "knit",
            "pants",
            "trousers",
            "slacks",
            "chinos",
            "jeans",
            "shorts",
            "cargos",
            "joggers",
            "sweatpants",
            "shoes",
            "sneakers",
            "loafers",
            "boots",
            "oxfords",
            "dunks",
            "heels",
            "flats",
            "sandals",
            "dress",
            "skirt",
            "jumpsuit",
            "romper",
            "hat",
            "cap",
            "belt",
            "tie",
            "scarf",
            "watch",
        }
        tokens = {w.strip(".,;:!?\"'()[]").lower() for w in lower.replace("/", " ").split()}
        return len(tokens & categories) >= 2

    async def _handle_outfit_generation(self, params: dict, user_input: str, context: dict) -> dict:
        """
        Handle: "Create a casual outfit"

        Workflow:
        1. Check for pending clarification response
        2. Check if clarification needed (vague request)
        3. Extract context from params
        4. Check for seed items
        5. Check for reference images
        6. Call create_outfit()
        7. Format response
        8. Store in state
        """

        try:
            # Check if this is a response to a pending clarification
            if self.state.pending_clarification == "fit_preference":
                return await self._handle_fit_preference_response(user_input)
            if self.state.pending_clarification:
                return await self._handle_clarification_response(user_input, params)

            # Voice Mode generation gate: before firing the pipeline, ask ONE
            # qualifying vibe question per session if the user hasn't given
            # a vibe signal. Mirrors rating_handlers._resolve_occasion so that
            # occasion alone ("going to dinner") isn't enough — "dinner" could
            # be smart casual, a nice spot, or a first date. Require formality
            # or style, or a prior vibe signal captured this session.
            in_session = self.fsm.in_session_state if self.fsm is not None else {}
            has_vibe = bool(
                params.get("formality") or params.get("style") or in_session.get("formality") or in_session.get("style")
            )
            # Skip the vibe gate when the user's message already describes
            # a specific outfit — they're asking for a read on what they've
            # said, not a lane question. This was the Phase A validation
            # regression where David described a full outfit + occasion and
            # Eura still asked "polished or relaxed?"
            already_described = self._user_input_describes_full_outfit(user_input)
            if already_described and self.fsm is not None:
                # Mark so downstream turns in the same session don't trip
                # the gate either — the vibe has been established.
                self._mark_voice_mode_vibe_asked()
            if (
                not self.camera_active
                and self.fsm is not None
                and not has_vibe
                and not self._voice_mode_vibe_already_asked()
                and not already_described
            ):
                logger.info("Voice Mode gen gate: asking vibe question before generation")
                self._mark_voice_mode_vibe_asked()
                return self._ask_clarifying_question("voice_mode_vibe", user_input, params)

            # Stash vibe signals on the FSM so the gate doesn't re-fire on
            # follow-up turns after the user has already told us the vibe.
            if self.fsm is not None:
                if params.get("formality"):
                    self.fsm.in_session_state["formality"] = params["formality"]
                if params.get("style"):
                    self.fsm.in_session_state["style"] = params["style"]

            # Check if we need to ask for more info (vague request)
            missing_field = self._needs_clarification(params, user_input)
            if missing_field:
                return self._ask_clarifying_question(missing_field, user_input, params)

            # Cold-start fallback: if the user has fewer than the pipeline's
            # minimum closet size, create_outfit() would return a hard-gate
            # error ("You need at least 3 active items..."). That's the wrong
            # first-session experience. Coach conversationally instead —
            # suggest pieces from general knowledge + known conversational
            # wardrobe mentions. Matches the coaching prompt's "Generation
            # Without Closet (Voice Mode)" block that's been dormant.
            from methods.retrieval import count_active_items

            _COLD_START_MIN = 3
            active_count = await asyncio.to_thread(count_active_items, self.user_id)
            if active_count < _COLD_START_MIN:
                logger.info(
                    f"Cold-start fallback: user has {active_count} closet items, "
                    f"coaching conversationally instead of pipeline generation"
                )
                return await self._coach_generate_without_closet(user_input, params)

            # Build prompt from user input + params
            prompt = user_input

            # Get seed items if specified
            seed_items = []
            if params.get("seed_item"):
                seed_name = params["seed_item"].lower()
                seed_cat = params.get("seed_category")
                seed_color = params.get("color")
                # Search closet by category + color, then fuzzy match name
                candidates = get_closet_items(
                    user_id=self.user_id,
                    category=seed_cat,
                    color=seed_color,
                    limit=20,
                )
                # Pick best name match
                for item in candidates:
                    item_name = (item.get("name") or "").lower()
                    item_cat = (item.get("category") or "").lower()
                    item_color = (item.get("color") or "").lower()
                    # Match if seed name appears in item name, or color+category match
                    if (
                        seed_name in item_name
                        or item_name in seed_name
                        or (item_color and item_color in seed_name and item_cat and item_cat in seed_name)
                    ):
                        seed_items.append(item["item_id"])
                        logger.info(f"Seed item matched: {item.get('name')} ({item['item_id'][:8]})")
                        break

            # Check for comparison/inspiration intent
            should_use_reference = any(kw in user_input.lower() for kw in GENERATION_COMPARISON_KEYWORDS)

            # NEW: Get usable references if requested
            references = None
            if should_use_reference and self.state.has_references():
                # Try outfit, inspiration, or any usable reference
                references = self.state.get_usable_references("outfit_generation")
                if not references:
                    references = self.state.get_usable_references("style_inspiration")
                if not references and self.state.reference_images:
                    # Use any reference if user explicitly said "like this"
                    references = [self.state.reference_images[0]]

                if references:
                    logger.info(f"Using {len(references)} reference(s) for outfit generation")

            # Fetch user profile (cached for session — includes dislikes + taste_profile)
            await self._ensure_user_profile_cached()
            user_profile = self._get_cached_user_profile()

            # Check if user has set a fit preference yet (deferred onboarding)
            fit_preference = user_profile.get("style_preferences", {}).get("fit_preference") if user_profile else None
            if fit_preference is None:
                # Save pending generation context in session state
                self.state.pending_clarification = "fit_preference"
                self.state.original_request = prompt
                self.state.clarification_context = {
                    "type": "fit_preference_prompt",
                    "generation_params": params,
                }

                return {
                    "response": "Before I put this together \u2014 how do you like your clothes to fit?",
                    "data": {
                        "type": "fit_preference_prompt",
                        "options": [
                            {
                                "value": "fitted",
                                "label": "Fitted",
                                "description": "Close to the body, defining your shape",
                            },
                            {
                                "value": "relaxed",
                                "label": "Relaxed",
                                "description": "Comfortable and easy, some room to breathe",
                            },
                            {
                                "value": "oversized",
                                "label": "Oversized",
                                "description": "Loose and flowy, extra room everywhere",
                            },
                            {"value": "varies", "label": "Depends", "description": "It depends on the piece"},
                        ],
                    },
                }

            # Detect multi-outfit request: "give me 3 options", "a few looks", "some outfits"
            multi_count = self._detect_multi_outfit_count(user_input)

            if multi_count and multi_count > 1:
                outfits = await self._generate_multiple_outfits(
                    prompt=prompt,
                    count=min(multi_count, 5),
                    user_profile=user_profile,
                    seed_items=seed_items,
                    references=references,
                )
                if not outfits:
                    return {
                        "response": "I couldn't generate any outfits right now. Want to try a different request?",
                        "data": None,
                    }
                # Use the first outfit as the "active" one, store all
                outfit_result = outfits[0]

                # Keep TTS response brief — the visuals show the details
                response_text = f"Here are {len(outfits)} outfit options for you. Take a look and let me know which one you like, or I can tweak any of them."

                # Store all in generation history
                if self.state.current_flow != ConversationFlow.GENERATION:
                    self.state.set_flow(ConversationFlow.GENERATION, clear_history=True)
                generation_params = {
                    "occasion": params.get("occasion"),
                    "formality": params.get("formality"),
                    "prompt": prompt,
                }
                for o in outfits:
                    self.state.add_to_generation_history(o, generation_params)

                return {"response": response_text, "data": {"outfits": outfits, "count": len(outfits)}}

            # Single outfit generation
            outfit_result = await create_outfit(
                user_id=self.user_id,
                user_prompt=prompt,
                seed_items=seed_items,
                top_n_candidates=3,
                reference_images=references,
                user_profile=user_profile,
            )

            # Check for errors
            if "error" in outfit_result:
                return {"response": outfit_result["error"], "data": None}

            # Add images to outfit items
            attach_display_images(self.db, outfit_result.get("items", []))

            # Format response — count fresh generations (non-rejected) for verbosity
            _fresh_gen_count = sum(1 for h in self.state.generation_history if not h.get("rejected"))
            response_text = format_outfit_generation_response(
                outfit_result,
                modality=self.modality,
                generation_count=_fresh_gen_count + 1,  # +1: current not in history yet
            )

            # Re-narrate through coaching prompt so the response uses Eura's voice,
            # strips raw slot names (e.g. "evening_event"), and respects brevity rules.
            # Single extra LLM call, ~1s latency. Worth it for coaching voice consistency.
            response_text = await self._narrate_outfit_coaching_voice(
                response_text, outfit_result, user_input, generation_count=_fresh_gen_count + 1
            )

            # Store in state (legacy field)
            self.state.last_suggested_outfit = outfit_result
            # Persist per-slot candidates for fast refinement/rejection
            self.state.last_generation_candidates = outfit_result.get("_layer_candidates", {})

            # Set conversation flow to GENERATION
            if self.state.current_flow != ConversationFlow.GENERATION:
                self.state.set_flow(ConversationFlow.GENERATION, clear_history=True)

            # Track generation in history (enables "something different", "go back to first")
            generation_params = {
                "occasion": params.get("occasion"),
                "formality": params.get("formality"),
                "weather": params.get("weather"),
                "prompt": prompt,
            }
            self.state.add_to_generation_history(outfit_result, generation_params)

            logger.info(f"Generation flow: {len(self.state.generation_history)} suggestions in history")

            # Narration already includes ONE reaction question per coaching prompt.
            # Text-modality callers still get the canned proactive hint / outcome
            # prompt so the legacy experience doesn't regress.
            _is_first_generation = len(self.state.generation_history) == 1
            _is_voice = self.modality == "voice"

            if _is_first_generation and not _is_voice:
                response_text = self._add_proactive_hint(response_text, "generation")

            # Surface a taste observation if conditions met (max 1 per session).
            # Skip on first generation — outcome prompt / narration already closes the turn.
            if not _is_first_generation:
                observation = await asyncio.to_thread(self._build_taste_observation)
                if observation:
                    response_text += f" {observation}"

            # Set awaiting_outcome flag for voice outcome tracking (state only — the
            # narrated reaction question already does the conversational work in voice).
            if self.state.last_suggested_outfit:
                outfit_items = self.state.last_suggested_outfit.get("items", [])
                if outfit_items:
                    self.state.awaiting_outcome = True
                    self.state.awaiting_outcome_turns = 0
                    self.state.awaiting_outcome_outfit_id = self.state.last_suggested_outfit.get("outfit_id")
                    if _is_first_generation and not _is_voice:
                        from controller.eura_persona import OUTCOME_PROMPTS

                        response_text += " " + random.choice(OUTCOME_PROMPTS)

            return {"response": response_text, "data": outfit_result}

        except Exception as e:
            logger.error(f"Outfit generation failed: {e}", exc_info=True)
            return {"response": format_error_response("api_error"), "data": None}

    async def _coach_generate_without_closet(self, user_input: str, params: dict) -> dict:
        """Cold-start fallback: build an outfit suggestion through the coaching
        prompt when the user has no (or few) closet items.

        The full generation pipeline requires ≥3 active closet items — without
        them it returns a hard-gate error. That's the wrong first-session
        experience: a new user mentions an occasion and gets a system message.
        This path generates a coherent spoken suggestion using:
          - occasion + formality from params (or the FSM)
          - known_facts (name, occupation)
          - any conversational wardrobe mentions captured in Tier 1
          - aesthetic fingerprint / color palette if onboarding happened
          - general styling knowledge

        Output is a natural-language description of an outfit (e.g. "a crisp
        white button-down with navy chinos and clean white sneakers") rather
        than specific closet items. No outfit data payload — this path does
        not produce a structured outfit since there's nothing to lock in.
        """
        from controller.eura_persona import get_system_prompt

        occasion = params.get("occasion") or (self.fsm.occasion if self.fsm else None) or "casual"
        formality = params.get("formality") or ""

        try:
            coaching_ctx = await self._build_coaching_context(user_input)
            system_msg = get_system_prompt(
                "generation",
                self.modality,
                user_context_block=self._get_taste_context_block(),
                coaching_context=coaching_ctx,
            )

            # Only allow possessive phrasing ("your navy blazer") when we have
            # ground-truth items — from Tier 1 wardrobe knowledge or items the
            # user mentioned this session. Without those, the coaching prompt
            # will invent ownership ("those dark-wash jeans you like") because
            # it's trying to sound warm. Force generic phrasing instead.
            known_items_count = len(coaching_ctx.get("wardrobe_knowledge") or []) + len(
                coaching_ctx.get("items_mentioned_this_session") or []
            )
            ownership_rule = (
                "You MAY reference items they've told you they own, but only "
                "ones that appear explicitly in the session context above."
                if known_items_count > 0
                else "They have NOT told you about any specific items yet. "
                "Phrase the suggestion generically — 'I'd go with a crisp "
                "white button-down…' or 'try a soft knit with dark wash "
                "jeans…'. Do NOT use 'your [item]' or imply ownership "
                "('those [items] you like', 'your favorite [item]'). "
                "Describe an outfit, don't claim they own it."
            )

            user_msg = (
                f'User said: "{user_input[:400]}"\n'
                f"Occasion: {occasion}. Formality: {formality or 'not specified'}.\n\n"
                "They have no closet uploaded yet — suggest items, don't recall items. "
                "Give them a coherent, specific outfit suggestion in plain language — "
                "name garment types and colors, not brands. "
                f"{ownership_rule} "
                "Use their aesthetic fingerprint if one is available. "
                "2-3 sentences, under 40 words. Commit to one suggestion. End with ONE "
                "short reaction question. Do NOT say 'you need to upload your closet' "
                "or apologize for missing data — just coach."
            )

            result = await self.coaching_read_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=160,
                temperature=0.7,
                system_message=system_msg,
            )
            response = (result.get("response", "") if isinstance(result, dict) else str(result)).strip().strip('"')
            if not response or len(response) < 10:
                # Phase A §1.6: no more hardcoded prescriptive fallback outfit.
                # If the LLM returned nothing usable, pick a fallback that
                # respects what we already know. When occasion is unset (only
                # the default "casual"), asking for it is honest. When occasion
                # IS set, asking again ignores the user and feels broken.
                response = _cold_start_fallback_line(occasion)

            self.state.set_flow(ConversationFlow.GENERATION)
            return {"response": response, "data": None}
        except Exception as e:
            logger.warning(f"Cold-start coaching fallback failed: {e}")
            return {
                "response": _cold_start_fallback_line(occasion),
                "data": None,
            }

    async def _narrate_outfit_coaching_voice(
        self,
        base_response: str,
        outfit_result: dict,
        user_input: str,
        generation_count: int,
    ) -> str:
        """Rewrite a generated outfit response in Eura's coaching voice.

        The formatter in response_formatter.py produces structured but sometimes
        leaky output (raw slot names like "evening_event", template-y phrasing
        like "I started with X — it's a great starting point for Y"). Running
        it through the coaching prompt as a final narration step gives us:
          - Eura's voice consistently
          - Slot-leak scrubbing ("evening_event" → "the evening")
          - Brevity enforcement from the coaching prompt
          - Voice/Camera Mode awareness (e.g., "let me see" vs blind coaching)

        Falls back to the base response on any error. One extra LLM call (~1s).
        """
        from controller.eura_persona import get_system_prompt

        try:
            items = outfit_result.get("items") or []
            if not items:
                return base_response

            # Build a compact item summary for the LLM — just enough for it to
            # narrate naturally without needing the full outfit_result dict.
            def _item_label(item: dict) -> str:
                semantics = item.get("semantics") or {}
                name = semantics.get("display_name") or item.get("display_name")
                if name:
                    return name
                color = semantics.get("color") or item.get("color") or ""
                category = item.get("category") or "item"
                return f"{color} {category}".strip()

            item_labels = ", ".join(_item_label(i) for i in items)
            score = outfit_result.get("score") or outfit_result.get("composite_score")

            coaching_ctx = await self._build_coaching_context(user_input)
            system_msg = get_system_prompt(
                "generation",
                self.modality,
                user_context_block=self._get_taste_context_block(),
                coaching_context=coaching_ctx,
            )

            first_generation = generation_count == 1
            verbosity_hint = (
                "This is the first outfit of the session — 2 sentences max: name the pieces, "
                "one reason it works for the occasion, then ONE short reaction question."
                if first_generation
                else "This is a follow-up generation — 1 sentence. Name the outfit, check in, move on."
            )

            user_msg = (
                f'User said: "{user_input[:500]}"\n\n'
                f"You put together this outfit: {item_labels}.\n"
                f"{verbosity_hint}\n\n"
                "STRICT RULES:\n"
                "- Never output raw slot names (anything with underscores like 'evening_event' "
                "or 'social_occasion'). Say 'the evening' or 'a party' instead.\n"
                "- Never say 'I started with X' — that's a template artifact.\n"
                "- Never mention a score or 'out of 10' — they didn't ask for one.\n"
                "- Do not list items with 'and a' or wrap in quotes — just name them naturally.\n"
                "- ONE reaction question maximum at the end. Never stack multiple phrasings "
                "of the same question (e.g., don't say 'How's that sound? Would you rock it? "
                "Be honest.'). Pick one and stop.\n"
                "- Respond as Eura, plain text, no preamble.\n"
            )

            result = await self.coaching_read_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=180,
                temperature=0.7,
                system_message=system_msg,
            )
            narrated = (result.get("response", "") if isinstance(result, dict) else str(result)).strip().strip('"')
            # Guard: if the LLM returns empty or something obviously broken, fall back.
            if not narrated or len(narrated) < 15:
                return base_response
            # Log both side-by-side at debug — useful while iterating on the prompt.
            logger.debug("Coaching narration:\n  BEFORE: %s\n  AFTER:  %s", base_response[:150], narrated[:150])
            # Preserve score metadata (optional outcome prompts etc.) by suffixing the
            # narrated version rather than fully replacing — but only if base had
            # trailing hint material ("Would you rock this?") that belongs on the end.
            # For now, full replacement; the caller adds outcome prompts separately.
            _ = score  # silence unused-warning; available if we later want to surface it
            return narrated
        except Exception as e:
            logger.warning(f"Coaching narration failed, using base response: {e}")
            return base_response

    async def _generate_multiple_outfits(
        self,
        prompt: str,
        count: int = 3,
        user_profile: dict | None = None,
        seed_items: list[str] | None = None,
        references: list[dict] | None = None,
    ) -> list[dict]:
        """
        Generate multiple distinct outfits in parallel using anchor diversity.

        Pre-selects N different hero items in the anchor category (top/pants),
        then runs N create_outfit calls concurrently, each forced to build around
        a different anchor. Non-anchor slots use the full closet freely.

        This guarantees perceptual distinctness: different tops with the same jeans
        reads as 3 different looks; same top with different jeans doesn't.

        Wall time: ~same as single outfit (~28-30s). LLM calls: 2xN.
        Returns list of outfit dicts (may be shorter than count).
        """
        from methods.generation import (
            determine_anchor,
            get_openai_client,
            infer_outfit_targets,
            score_item_against_targets,
        )
        from methods.retrieval import get_item_by_id
        from services.computer_vision import generate_text_embedding, load_fashionclip_model

        try:
            # Step 1: Infer targets (1 LLM call — shared across all outfits)
            llm_client = get_openai_client()
            context = {"user_id": self.user_id}  # 2.12: user_id in cache key
            if references:
                context["reference_images"] = [
                    {"type": ref.get("type"), "description": ref.get("description")} for ref in references
                ]
            targets = await infer_outfit_targets(
                user_profile=user_profile or {},
                request_text=prompt,
                context=context,
                llm_client=llm_client,
            )

            # Step 2: Determine anchor category
            anchor_result = determine_anchor(prompt, targets, user_profile)
            anchor_category = anchor_result["category"] if anchor_result else "top"
            logger.info(f"[MULTI-GEN] Anchor category: {anchor_category}")

            # Step 3: Get reference embedding for anchor retrieval
            if seed_items:
                seed_item = get_item_by_id(seed_items[0], include_embedding=True)
                reference_embedding = seed_item["image_embedding"] if seed_item else None
            else:
                model, processor = load_fashionclip_model()
                weather = targets.get("weather", "Mild")
                weather_terms = {
                    "Cold": "warm layered jacket sweater coat",
                    "Cool": "layered jacket sweater",
                    "Warm": "lightweight breathable",
                    "Hot": "light breathable summer",
                }
                weather_mod = weather_terms.get(weather, "")
                context_text = f"{weather_mod} {' '.join(targets['target_vibes'])} {targets['occasion']} outfit"
                if targets["target_palette"]:
                    context_text += f" in {', '.join(targets['target_palette'][:2])} colors"
                reference_embedding = generate_text_embedding(context_text, model, processor)
                if hasattr(reference_embedding, "tolist"):
                    reference_embedding = reference_embedding.tolist()

            # Step 4: Retrieve and score anchor candidates
            if reference_embedding is not None:
                anchor_candidates = get_matching_items(
                    user_id=self.user_id,
                    target_embedding=reference_embedding,
                    top_k=count * 3,
                    category=anchor_category,
                )
                # Score each candidate against targets
                for item in anchor_candidates:
                    ts = score_item_against_targets(item, targets, user_profile)
                    item["anchor_score"] = ts["composite_score"]
                anchor_candidates.sort(key=lambda x: x.get("anchor_score", 0), reverse=True)
            else:
                anchor_candidates = []

            # Step 5: Select top N distinct anchors
            selected_anchors = anchor_candidates[:count]
            logger.info(
                f"[MULTI-GEN] Selected {len(selected_anchors)} anchors in '{anchor_category}': "
                + ", ".join(f"{a['item_id'][:8]}({a.get('anchor_score', 0):.2f})" for a in selected_anchors)
            )

            if not selected_anchors:
                # Fallback: no viable anchors, run single generation
                logger.warning("[MULTI-GEN] No anchor candidates found, falling back to single outfit")
                outfit = await create_outfit(
                    user_id=self.user_id,
                    user_prompt=prompt,
                    seed_items=seed_items or [],
                    top_n_candidates=3,
                    reference_images=references,
                    user_profile=user_profile,
                )
                if "error" in outfit:
                    return []
                return [outfit]

            # Step 6: Dispatch parallel create_outfit calls, each with a forced anchor
            tasks = [
                create_outfit(
                    user_id=self.user_id,
                    user_prompt=prompt,
                    seed_items=seed_items or [],
                    anchor={"type": "item", "item_id": selected_anchors[i]["item_id"]},
                    top_n_candidates=3,
                    reference_images=references,
                    user_profile=user_profile,
                )
                for i in range(len(selected_anchors))
            ]
            results = await asyncio.gather(*tasks, return_exceptions=True)

            # Collect successful outfits, log overlap for monitoring
            outfits = []
            seen_item_ids: set = set()
            total_items = 0
            overlap_count = 0
            for i, result in enumerate(results):
                if isinstance(result, Exception):
                    logger.warning(f"[MULTI-GEN] Outfit {i + 1} failed: {result}")
                    continue
                if isinstance(result, dict) and "error" in result:
                    logger.warning(f"[MULTI-GEN] Outfit {i + 1} error: {result['error']}")
                    continue
                # Skip incomplete outfits (< 3 items = missing key pieces)
                if len(result.get("items", [])) < 3:
                    logger.warning(
                        f"[MULTI-GEN] Outfit {i + 1} incomplete ({len(result.get('items', []))} items), skipping"
                    )
                    continue
                outfit_item_ids = {item["item_id"] for item in result.get("items", []) if item.get("item_id")}
                overlap = outfit_item_ids & seen_item_ids
                if overlap:
                    overlap_count += len(overlap)
                total_items += len(outfit_item_ids)
                seen_item_ids.update(outfit_item_ids)
                outfits.append(result)

            if total_items > 0:
                overlap_pct = overlap_count / total_items * 100
                logger.info(f"[MULTI-GEN] Item overlap: {overlap_count}/{total_items} ({overlap_pct:.0f}%)")

            if not outfits:
                return []

            # Add display images to each outfit
            for outfit in outfits:
                attach_display_images(self.db, outfit.get("items", []))

            return outfits

        except Exception as e:
            logger.warning(f"[MULTI-GEN] Error: {e}")
            import traceback

            logger.warning(traceback.format_exc())
            return []

    async def _try_fast_refine(self, params: dict, user_input: str) -> dict | None:
        """Fast refinement: adjust targets, find weakest item, swap from stored candidates.

        Returns outfit result dict if succeeded, None if full regen needed.
        Fires for simple formality/vibe adjustments. Falls through for structural changes,
        missing state, composite degradation, or 3+ consecutive fast refinements.
        """
        prev_outfit = self.state.last_suggested_outfit
        candidates = self.state.last_generation_candidates
        if not prev_outfit or "targets" not in prev_outfit or not candidates:
            return None

        # Guard: fall through after 3 consecutive fast refinements
        _fast_count = self.state.fast_refine_count
        if _fast_count >= 3:
            self.state.fast_refine_count = 0
            logger.info("[FAST_REFINE] 3 consecutive fast refines, falling through to full regen")
            return None

        import copy

        targets = copy.deepcopy(prev_outfit["targets"])
        input_lower = user_input.lower()

        # Structural change -> full regen
        if any(
            kw in input_lower
            for kw in [
                "totally different",
                "completely different",
                "change everything",
                "start over",
                "something else entirely",
                "different style",
            ]
        ):
            return None

        # Apply formality/vibe delta
        formality_adj = params.get("formality_adjustment")
        if formality_adj == "more_casual" or "more casual" in input_lower or "less formal" in input_lower:
            targets["target_formality"] = max(1, targets.get("target_formality", 5) - 2)
            if "relaxed" not in targets.get("target_vibes", []):
                targets.setdefault("target_vibes", []).append("relaxed")
        elif formality_adj == "more_formal" or "more formal" in input_lower or "more dressy" in input_lower:
            targets["target_formality"] = min(10, targets.get("target_formality", 5) + 2)
            if "polished" not in targets.get("target_vibes", []):
                targets.setdefault("target_vibes", []).append("polished")
        elif "more colorful" in input_lower:
            targets["target_palette"] = ["red", "blue", "green", "yellow"]
            targets["risk_tolerance"] = min(1.0, targets.get("risk_tolerance", 0.2) + 0.3)
        else:
            return None  # Can't determine adjustment

        # Re-score existing items against adjusted targets
        from methods.generation import score_item_against_targets, score_outfit_against_targets

        items = prev_outfit.get("items", []) or prev_outfit.get("item_details", [])
        if not items or len(items) < 2:
            return None

        user_profile = self._get_cached_user_profile()
        new_scores = score_outfit_against_targets(items, targets, user_profile)

        # Guard: if composite dropped significantly, full regen is better
        orig_composite = prev_outfit.get("composite_score", 0) or prev_outfit.get("target_scores", {}).get(
            "composite_score", 0
        )
        if new_scores["composite_score"] < orig_composite - 0.1:
            logger.info(
                f"[FAST_REFINE] Composite dropped {orig_composite:.3f} -> "
                f"{new_scores['composite_score']:.3f}, falling through"
            )
            return None

        # Find weakest item under new targets and attempt swap from stored candidates
        item_scores = new_scores.get("item_scores", [])
        if item_scores and len(item_scores) == len(items):
            worst_idx = min(range(len(item_scores)), key=lambda i: item_scores[i].get("composite_score") or 1.0)
            worst_item = items[worst_idx]
            worst_slot = worst_item.get("layer_position", "")

            slot_candidates = candidates.get(worst_slot, [])
            current_ids = {it.get("item_id") for it in items}
            excluded = set(self.state.get_rejected_item_ids())

            best_swap = None
            best_swap_score = item_scores[worst_idx].get("composite_score") or 0
            for alt in slot_candidates:
                if alt["item_id"] in current_ids or alt["item_id"] in excluded:
                    continue
                alt_score = score_item_against_targets(alt, targets, user_profile or {})
                if alt_score["composite_score"] > best_swap_score:
                    best_swap = alt
                    best_swap_score = alt_score["composite_score"]

            if best_swap:
                items = list(items)
                items[worst_idx] = best_swap
                new_scores = score_outfit_against_targets(items, targets, user_profile)
                logger.info(
                    f"[FAST_REFINE] Swapped slot '{worst_slot}': "
                    f"{worst_item.get('item_id', '?')[:8]} -> {best_swap['item_id'][:8]} "
                    f"(score {item_scores[worst_idx].get('composite_score', 0):.3f} -> {best_swap_score:.3f})"
                )

        # Check if we actually changed anything
        prev_item_ids = {
            it.get("item_id") for it in (prev_outfit.get("items", []) or prev_outfit.get("item_details", []))
        }
        new_item_ids = {it.get("item_id") for it in items}
        if prev_item_ids == new_item_ids:
            # Same items — fast refine couldn't find alternatives, fall through to full regen
            logger.info("[FAST_REFINE] No item changes possible, falling through to full regen")
            return None

        # Build result in same shape as create_outfit() return
        result = copy.deepcopy(prev_outfit)
        result["items"] = items
        result["item_details"] = items
        result["targets"] = targets
        result["target_scores"] = new_scores
        result["composite_score"] = new_scores["composite_score"]
        result["final_score"] = new_scores["composite_score"]
        # Human-readable reasoning — sounds like Eura, not a debug log
        if "casual" in input_lower:
            result["reasoning"] = "I dialed down the formality and swapped in something more relaxed"
        elif "formal" in input_lower or "dressy" in input_lower:
            result["reasoning"] = "I took it up a notch \u2014 a bit more polished and put-together"
        elif "colorful" in input_lower:
            result["reasoning"] = "I brought in more color to liven things up"
        else:
            result["reasoning"] = ""
        result["_fast_refined"] = True

        self.state.fast_refine_count = _fast_count + 1
        logger.info(
            f"[FAST_REFINE] formality={targets['target_formality']}, "
            f"composite={new_scores['composite_score']:.3f}, fast_count={_fast_count + 1}"
        )
        return result

    async def _handle_refine_outfit(self, params: dict, user_input: str, context: dict) -> dict:
        """
        Handle: "Something different", "more casual", "try again",
                "keep the pants, change everything else"

        Uses conversation state to:
        1. Detect item locks ("keep the pants")
        2. Mark current outfit as rejected
        3. Adjust formality if requested
        4. Regenerate excluding rejected items, keeping locked items
        """

        # Detect item locking: "keep the pants", "keep those shoes"
        input_lower = user_input.lower()
        lock_patterns = ["keep the ", "keep those ", "keep my ", "love the ", "don't change the "]
        negated = any(neg in input_lower for neg in ["don't ", "do not ", "don\u2019t ", "not really ", "never "])
        current_outfit = self.state.last_suggested_outfit
        # When negation is present, only "don't change the" is a valid lock (it's already negative).
        # "I don't love the pants" should NOT lock the pants.
        has_lock = (not negated and any(p in input_lower for p in lock_patterns)) or (
            "don't change the " in input_lower or "do not change the " in input_lower
        )
        if current_outfit and has_lock:
            for cat, keywords in CATEGORY_KEYWORDS.items():
                if any(kw in input_lower for kw in keywords):
                    for item in current_outfit.get("items", []):
                        if item.get("category") == cat:
                            self.state.lock_items([item.get("item_id")])
                            logger.info(f"Locked {cat}: {item.get('name', item.get('item_id'))}")
                            break

        # Check if we're in an active generation flow
        if not self.state.has_active_generation():
            # No active generation - treat as new request
            logger.info("Refine requested but no active generation, treating as new request")
            return await self._handle_outfit_generation(params, user_input, context)

        # Fast refinement: adjust targets + swap weakest item from stored candidates
        fast_result = await self._try_fast_refine(params, user_input)
        if fast_result is not None:
            attach_display_images(self.db, fast_result.get("items", []))

            _fresh_gen_count = sum(1 for h in self.state.generation_history if not h.get("rejected"))
            response_text = format_outfit_generation_response(
                fast_result,
                modality=self.modality,
                generation_count=_fresh_gen_count + 1,
            )
            if _fresh_gen_count + 1 <= 3:
                response_text = f"Here's another option. {response_text}"

            self.state.last_suggested_outfit = fast_result
            self.state.add_to_generation_history(fast_result, {**params, "_fast_refined": True})

            return {"response": response_text, "data": fast_result}

        # Reset fast refine counter on full regen
        self.state.fast_refine_count = 0

        try:
            # Mark current outfit as rejected
            self.state.reject_current_outfit()
            logger.info("Marked current outfit as rejected")

            # Get last generation params and adjust if needed
            last_params = self.state.get_last_generation_params() or {}
            new_params = {**last_params, **params}  # Merge with any new params

            # Handle formality adjustments
            formality_adj = params.get("formality_adjustment")
            if formality_adj:
                current_formality = last_params.get("formality", "casual")
                formality_scale = ["very_casual", "casual", "smart_casual", "business_casual", "formal", "very_formal"]

                try:
                    current_idx = (
                        formality_scale.index(current_formality) if current_formality in formality_scale else 1
                    )
                except ValueError:
                    current_idx = 1

                if formality_adj == "more_casual" and current_idx > 0:
                    new_params["formality"] = formality_scale[current_idx - 1]
                elif formality_adj == "more_formal" and current_idx < len(formality_scale) - 1:
                    new_params["formality"] = formality_scale[current_idx + 1]

                logger.info(f"Adjusted formality: {current_formality} -> {new_params.get('formality')}")

            # Get items to exclude
            excluded_items = self.state.get_rejected_item_ids()
            logger.info(f"Excluding {len(excluded_items)} rejected items from regeneration")

            # Build enhanced prompt
            prompt = last_params.get("prompt", user_input)
            if formality_adj == "more_casual":
                prompt = f"{prompt} (more casual/relaxed)"
            elif formality_adj == "more_formal":
                prompt = f"{prompt} (more formal/dressy)"

            # Fetch user profile (cached for session — includes dislikes + taste_profile)
            await self._ensure_user_profile_cached()
            user_profile = self._get_cached_user_profile()

            # Use locked items as seeds so they're kept in the new outfit
            seed_items = list(self.state.locked_items) if self.state.locked_items else []

            # Regenerate with exclusions
            outfit_result = await create_outfit(
                user_id=self.user_id,
                user_prompt=prompt,
                seed_items=seed_items,
                top_n_candidates=3,
                reference_images=None,
                user_profile=user_profile,
                excluded_item_ids=excluded_items,
            )

            if "error" in outfit_result:
                return {"response": outfit_result["error"], "data": None}

            # Add images to outfit items
            attach_display_images(self.db, outfit_result.get("items", []))

            # Format response with refinement context
            _fresh_gen_count = sum(1 for h in self.state.generation_history if not h.get("rejected"))
            _gen_count = _fresh_gen_count + 1
            response_text = format_outfit_generation_response(
                outfit_result,
                modality=self.modality,
                generation_count=_gen_count,
            )
            # Prepend "Here's another option" unless verbosity is minimal (4+ gens)
            # — at that point the terse response already signals it's a new take
            if _gen_count <= 3:
                response_text = f"Here's another option. {response_text}"

            # Store in state
            self.state.last_suggested_outfit = outfit_result
            self.state.add_to_generation_history(outfit_result, new_params)

            iteration = len(self.state.generation_history)
            logger.info(f"Refinement complete, now at iteration {iteration}")

            # Add refinement hint after multiple rejections
            if iteration >= 3:
                response_text = self._add_refinement_hint(response_text, iteration)

            return {"response": response_text, "data": outfit_result}

        except Exception as e:
            logger.error(f"Outfit refinement failed: {e}", exc_info=True)
            return {"response": format_error_response("api_error"), "data": None}

    def _select_seed_item(self, processed_items: list[dict], seed_item_desc: str, seed_category: str | None) -> dict:
        """
        Select best seed item from frame using deterministic policy.

        Priority:
        1. Match seed_item text description using embedding similarity (if provided)
        2. Match seed_category (if provided as disambiguation)
        3. Pick dominant garment using category priority

        Args:
            processed_items: List of items extracted from frame
            seed_item_desc: User's description like "floral top" or "these jeans"
            seed_category: Expected category like "top" or "pants"

        Returns:
            Best matching item dict
        """
        from services.computer_vision import generate_text_embedding

        if not processed_items:
            raise ValueError("No items to select from")

        # Rule 1: Match seed_item text description using embeddings
        if seed_item_desc:
            self._ensure_cv_models_loaded()

            # Generate text embedding for user's description
            query_embedding = generate_text_embedding(
                seed_item_desc, self.fashionclip_model, self.fashionclip_processor
            )

            # Find item with highest cosine similarity
            best_match = None
            best_score = -1

            for item in processed_items:
                item_emb = np.array(item["text_embedding"])
                query_emb = np.array(query_embedding)

                # Cosine similarity
                similarity = np.dot(query_emb, item_emb) / (np.linalg.norm(query_emb) * np.linalg.norm(item_emb) + 1e-8)

                # Optionally gate by seed_category if provided
                if seed_category and item["semantics"].get("category") != seed_category:
                    similarity *= 0.5  # Penalize but don't exclude

                if similarity > best_score:
                    best_score = similarity
                    best_match = item

            if best_match and best_score > 0.3:  # Threshold for confidence
                logger.info(
                    f"Selected seed by text embedding: '{seed_item_desc}' -> {best_match['semantics'].get('display_name')} (score={best_score:.3f})"
                )
                return best_match

        # Rule 2: Filter by seed_category if provided (disambiguation)
        candidates = processed_items
        if seed_category:
            # Normalize category names
            category_mapping = {
                "pants": "pants",
                "jeans": "pants",
                "trousers": "pants",
                "shirt": "top",
                "jacket": "top",
                "coat": "top",
                "top": "top",
            }
            normalized_category = category_mapping.get(seed_category, seed_category)

            category_matches = [i for i in processed_items if i["semantics"].get("category") == normalized_category]
            if category_matches:
                candidates = category_matches
                logger.info(f"Filtered to {len(candidates)} items matching seed_category={seed_category}")

        # Rule 3: Pick dominant item using category priority
        category_priority = {"top": 1, "pants": 2, "dress": 1, "outerwear": 1, "shoes": 3, "accessories": 4}

        candidates.sort(key=lambda x: category_priority.get(x["semantics"].get("category", "accessories"), 999))

        selected = candidates[0]
        logger.info(
            f"Selected seed by priority: {selected['semantics'].get('display_name')} ({selected['semantics'].get('category')})"
        )
        return selected
