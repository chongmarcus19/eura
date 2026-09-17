"""First-class outfit creation on the current coaching stack.

This intentionally does not import the routing-severed generation package. Eura
commits to one natural-language look with one coaching-model call; the existing
reference-card path resolves its visuals after speech is ready.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime

from controller.session_state import ConversationFlow

logger = logging.getLogger(__name__)

_BROAD_REQUEST_RE = re.compile(
    r"^(?:(?:hey|so|okay|ok|please|can you|could you|would you)\s+)*"
    r"(?:(?:make|build|create|give|style|dress|put together)\s+)"
    r"(?:me\s+)?(?:a|an|one|some)?\s*(?:outfit|fit|look|ensemble|me)?[?.!]*$",
    re.IGNORECASE,
)

_DATE_RE = re.compile(r"\b(?:first\s+)?date\b", re.IGNORECASE)
_DATE_SETTING_RE = re.compile(
    r"\b(?:coffee|cafe|brunch|lunch|dinner|drinks?|bar|pub|restaurant|rooftop|"
    r"museum|gallery|concert|show|theater|theatre|walk|park|picnic|beach|club|"
    r"casual\s+(?:place|spot)|nice(?:r)?\s+(?:place|spot)|upscale|fancy|formal)\b",
    re.IGNORECASE,
)


class OutfitCreationHandlersMixin:
    """Focused create-outfit behavior with lightweight continuity."""

    def _created_look_turn_id(self) -> str:
        state = getattr(self, "state", None)
        return f"{getattr(state, 'session_id', 'session')}:{getattr(state, 'turns_elapsed', 0) + 1}"

    def _record_created_look(self, look: dict) -> None:
        state = getattr(self, "state", None)
        if state is None:
            return
        prior = [
            item
            for item in (getattr(state, "created_look_history", None) or [])
            if item.get("turn_id") != look.get("turn_id")
        ]
        state.active_created_look = dict(look)
        state.created_look_history = [*prior, dict(look)][-5:]

    @staticmethod
    def _look_title(occasion: str | None) -> str:
        if not occasion:
            return "Your look"
        clean = re.sub(r"\s+", " ", str(occasion)).strip(" .,!?:;")
        return clean[:48].capitalize() if clean else "Your look"

    async def _handle_create_outfit(self, params: dict, user_input: str, context: dict) -> dict:
        """Create one decisive, extractable 3-5-piece look with one model call."""

        state = getattr(self, "state", None)
        fsm = getattr(self, "fsm", None)
        pending = str(getattr(state, "pending_create_outfit_request", None) or "").strip()
        clarification = str((params or {}).get("clarification") or "").strip()
        refinement = str((params or {}).get("refinement") or "").strip()
        occasion = str(getattr(fsm, "occasion", None) or "").strip() or None

        if pending and clarification:
            request_text = f"{pending}. The user clarified: {clarification}"
            if state is not None:
                state.pending_create_outfit_request = None
            occasion = occasion or clarification
        elif refinement and getattr(state, "active_created_look", None):
            prior = state.active_created_look
            request_text = (
                f"{prior.get('request_text') or user_input}. Create a genuinely different option. "
                f"The user's new direction is: {refinement}. Avoid repeating the previous formula: "
                f"{prior.get('final_response') or ''}"
            )
            occasion = occasion or prior.get("occasion")
        else:
            request_text = user_input

        # One useful question for a genuinely context-free command.
        if not pending and not refinement and not occasion and _BROAD_REQUEST_RE.match(user_input.strip()):
            if state is not None:
                state.pending_create_outfit_request = user_input
                state.set_flow(ConversationFlow.GENERATION, clear_history=False)
            return {
                "response": "What are you dressing for?",
                "data": {"question": user_input, "create_outfit_clarification": True},
            }

        # A date is an occasion, but not enough of a dress-code signal by itself:
        # coffee, drinks, and an upscale dinner produce meaningfully different
        # outfits. Ask before committing unless the user already supplied that
        # setting. This keeps the clarification selective rather than turning
        # every outfit request into a questionnaire.
        if not pending and not refinement and _DATE_RE.search(user_input) and not _DATE_SETTING_RE.search(user_input):
            if state is not None:
                state.pending_create_outfit_request = user_input
                state.set_flow(ConversationFlow.GENERATION, clear_history=False)
            return {
                "response": "What's the spot like—casual, drinks, or somewhere nicer?",
                "data": {"question": user_input, "create_outfit_clarification": True},
            }

        try:
            from controller.eura_persona import get_system_prompt

            if state is not None:
                state.set_flow(ConversationFlow.GENERATION, clear_history=False)

            taste_block = await asyncio.to_thread(self._get_taste_context_block)
            coaching_ctx = await self._build_coaching_context(request_text)
            system_msg = get_system_prompt(
                "fashion_question",
                self.modality,
                user_context_block=taste_block,
                coaching_context=coaching_ctx,
            )
            prior_line = ""
            if getattr(state, "active_created_look", None):
                prior_line = (
                    "\nThis is an iteration. Make the new direction visibly different while "
                    "preserving any constraints the user did not change."
                )
            prompt = (
                f'The user asked you to create an outfit: "{request_text[:2400]}"\n'
                "Commit to ONE coordinated look of 3 to 5 wearable pieces. Name one specific "
                "garment per body slot—no alternatives or slash-separated choices. Attach the "
                "color, silhouette/fit, and useful material or detail directly to each garment. "
                "Every attribute must be decided: never write choices like 'olive or black', "
                "'either', or 'maybe'. Pick one color, one garment, and one direction per slot. "
                "Explain in one short sentence why the pieces work together. Do not invent what "
                "the user owns, do not lead with brands or prices, and ask at most one brief "
                "reaction question. Keep the whole answer conversational and concise."
                f"{prior_line}\n\nYour response:"
            )
            result = await self.persona_llm.analyze_with_text_async(
                prompt=prompt,
                max_tokens=250,
                temperature=0.72,
                system_message=system_msg,
            )
            response_text = str(result.get("response") or "").strip()
            if not response_text:
                raise ValueError("empty outfit response")

            turn_id = self._created_look_turn_id()
            title = self._look_title(occasion)
            look = {
                "turn_id": turn_id,
                "request_text": request_text,
                "final_response": response_text,
                "occasion": occasion,
                "direction": refinement or None,
                "slots": [],
                "created_at": datetime.now().isoformat(),
            }
            self._record_created_look(look)

            # Production voice defers this call and the scheduler preserves the
            # outfit mode after the final rewrite. Text and no-phone harness turns
            # resolve inline, so they must receive the same mode here or live MCP
            # validation silently exercises the legacy per-garment resolver.
            cards = await self._maybe_reference_cards(
                response_text,
                user_input,
                visual_mode="outfit",
            )
            marker = getattr(self, "_deferred_card_input", None)
            if isinstance(marker, dict):
                known_facts = (getattr(self, "_tier1_memory", None) or {}).get("known_facts") or {}
                known_gender = str(known_facts.get("clothing_gender") or "").strip()
                marker.update(
                    {
                        "surface": "look_board",
                        "turn_id": turn_id,
                        "title": title,
                        "presentation_scope": known_gender or "men",
                        "presentation_source": "known" if known_gender else "launch_default",
                    }
                )

            data: dict = {"question": user_input, "created_look": look}
            if cards:
                data["reference_cards"] = cards
            data["reference_card_outcomes"] = self._reference_card_outcomes()
            return {"response": response_text, "data": data}
        except Exception as exc:
            logger.error("Create outfit handler failed: %s", exc, exc_info=True)
            # A FAILURE MUST LOOK LIKE A FAILURE. This arm used to answer ANY exception with a
            # hardcoded outfit — navy overshirt, white crewneck, charcoal trousers, dark leather
            # sneakers — presented as advice, with nothing in the text marking it as canned.
            #
            # WHAT THAT COST, measured: in the bakeoff it shipped ten times across ten unrelated
            # packs and four personas, and in the `floor` pack it recommended DARK LEATHER
            # SNEAKERS FOR A FUNERAL SERVICE, tripping the rewriter's own T3_BELOW_FLOOR_PROPOSAL
            # warning on the way out. It also made a token-budget bug read as catastrophic model
            # collapse for a whole analysis pass, because the same sentences recurring across
            # unrelated scenarios is exactly what mode collapse looks like.
            #
            # TWO THINGS ARE WRONG WITH A PLAUSIBLE FALLBACK. It asserts an outfit for an occasion
            # it has not read — the floor case is not an edge case, it is the predictable one —
            # and it is INVISIBLE to `infra_fallback_rate`, which recognises the canned lines by
            # text. A degraded turn that scores as coaching is worse than a degraded turn.
            #
            # So: the api_error line the formatter already owns, verbatim, because the harness
            # knows that string and will book this turn as degraded instead of grading a
            # fabrication. Model-independent — any timeout on the Sonnet path reaches here too.
            fallback = "I'm having a temporary hiccup. Can you try that again in a moment?"
            return {"response": fallback, "data": {"question": user_input, "created_look_fallback": True}}
