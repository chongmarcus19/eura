"""
Selection handler mixin — select previous, reject item, swap, compatibility, improvements.
Covers outfit selection, item rejection/swap, compatibility checks, and complementary search.
"""

import asyncio
import base64
import logging

import numpy as np

from controller.constants import CATEGORY_KEYWORDS
from controller.handlers import attach_display_images
from controller.response_formatter import (
    format_complementary_response,
    format_error_response,
    format_outfit_generation_response,
)
from controller.session_state import ConversationFlow
from methods.generation import suggest_complementary_items
from methods.retrieval import get_closet_items, get_item_by_id

logger = logging.getLogger(__name__)


# THE GROOMING CLOSE — five hand-written variants, one per session (#776 ruling 3).
#
# WHY A POOL AND NOT A STRING. The first cut shipped one fixed line, which meant every
# important-occasion clean yes carried the same words forever. That is the C6 failure exactly:
# the founders' complaint was never question DENSITY, it was hearing the same phrasing again and
# again, and a short stock phrase is the easiest thing in the system to repeat.
#
# WHY NOT LET THE NARRATOR PHRASE IT. C6 tried that three times. A model handed an example copies
# it — "How's it feeling on you?" closed 10 of 120 draws when the instruction merely contained it —
# so a rephrasing narrator converges on one wording anyway, and drifts off the meaning while doing
# it. Authored variants cannot drift. This is why the line below is appended AFTER narration.
#
# WHY PER SESSION AND NOT PER TURN. Two different closes inside one conversation reads as a glitch;
# the same close in every conversation reads as a script. Keyed on session_id, so it is stable
# where a person would notice a change and varied where they would notice repetition.
_GROOMING_CLOSES: tuple[str, ...] = (
    "Clothes are done. What's left is the shave and whatever you put on — that's the part people stand close enough to notice.",
    "Nothing more on the outfit. Just turn up clean-shaven and smelling like you meant it.",
    "The fit's handled. Sort the stubble and pick a scent you'd want to be remembered by.",
    "That's the hard part over. All that's left is a fresh shave and something on your neck.",
    "Outfit's right. Finish it at the mirror — tidy the edges, then something that lingers.",
)


def _grooming_line(state) -> str:
    """One close per session, chosen without random so a session repeats itself identically.

    Hashed rather than random.choice: a retry of the same turn must not swap her wording, and a
    test must be able to assert WHICH line a session gets. Falls back to the first entry when
    there is no session id — a missing id is not a reason to say nothing.
    """
    session_id = str(getattr(state, "session_id", "") or "")
    if not session_id:
        return _GROOMING_CLOSES[0]
    return _GROOMING_CLOSES[sum(session_id.encode()) % len(_GROOMING_CLOSES)]


def _may_send_off(user_input: str, state=None) -> bool:
    """W3 (board #25) — may this turn end with a farewell?

    TWO CONDITIONS, and the plan's exit criteria are exactly these: session-ending language
    fires only on a closure signal in the user's own speech, and at most once per session.

    `is_closure_signal` is the shared predicate — it already refuses to fire when a live
    question is present, and it already carries three documented false-closure shapes, so
    reusing it is what keeps this from becoming a fourth notion of "he is finished".

    ONCE PER SESSION is tracked on the session rather than inferred from the transcript,
    because a farewell repeated on a later turn is the defect `photo_cold` recorded: closure
    fired at turn 3 and the identical line fired again at turn 4 in answer to a new question.

    Never raises. An unreadable state loses the send-off, which is the safe direction: a
    verdict with no farewell is a decisive turn, and a farewell with no closure is the bug.
    """
    try:
        from controller.coaching_keywords import is_closure_signal

        if not is_closure_signal(user_input or ""):
            return False
        if state is not None and getattr(state, "sent_off_this_session", False):
            logger.info("[W3_SENDOFF] suppressed | reason=already_sent_off_this_session")
            return False
        if state is not None:
            state.sent_off_this_session = True
        return True
    except Exception:  # noqa: BLE001 — losing a farewell must not cost the turn
        logger.debug("send-off gate skipped", exc_info=True)
        return False


def _selection_lead(user_input: str, verdict: dict, state=None) -> str:
    """W2 (board #25) — the lead for a selection turn, from what he actually asked.

    The same computation the fork rating narrator does, on the path the crossed replay showed
    the failing acts take. Never raises: a lead is a hint, and losing it must cost the hint
    rather than the turn.
    """
    try:
        from controller.coaching_keywords import classify_act, focal_surface, occasion_scope
        from prompts.reasoner_advisor import compute_lead
        from services.reasoner.config import EURA_COACHING_LEAD

        if not EURA_COACHING_LEAD:
            return ""
        from .rating_handlers import _asked_a_question_last_turn

        return compute_lead(
            verdict,
            act=classify_act(user_input),
            focal=focal_surface(user_input),
            occasion=occasion_scope(user_input),
            asked_last_turn=_asked_a_question_last_turn(state),
        )
    except Exception:  # noqa: BLE001 — a lead hint must never cost the turn
        logger.debug("selection lead skipped", exc_info=True)
        return ""


def _followup_scope_repair(state, user_input: str) -> str:
    """The scope check, on the FOLLOW-UP door.

    `_scope_repair` in `rating_handlers` asks the same question of the rating narrator. This is
    not a second implementation: it delegates to that function, because the question — does the
    held look contain the region he just asked about — is identical and two spellings of one
    answer are how three defects reached production last round.

    It exists as a separate call site rather than a shared decorator because the two doors
    return different shapes: the narrator returns a string, this one returns a handler dict.
    """
    try:
        from .rating_handlers import _scope_repair

        return _scope_repair(state, user_input)
    except Exception:  # noqa: BLE001 — a scope check must never cost the turn
        logger.debug("follow-up scope check skipped", exc_info=True)
        return ""


class SelectionHandlersMixin:
    """Mixin providing selection/rejection/complementary handler methods for MiraController."""

    async def _fork_improvement_answer(self, user_input: str) -> dict | None:
        """Y2 (fable review, board #497): answer "what would you change?" from the FORK's ranked fix
        when the fork owns the read for the outfit in hand.

        Returns a handler result, or None to fall through to the prod-scorer path (flag off, no
        verdict, a verdict for a different photo, or nothing voiceable in it).

        Gated exactly like the rating narrator and the d2 chat path — flag on, verdict present, photo
        fingerprint matching the frame in hand (#484 Q1). The frame guard matters here for the same
        reason it does on a follow-up: there is no level or fix in this reply to look wrong, so a read
        for the previous outfit would answer confidently and invisibly.

        Voiced through the SAME selection narrator prod uses, so the register, density and persona are
        untouched (#438) — only the brain behind the answer changes.
        """
        try:
            from prompts.eura_coaching_system import verdict_present
            from prompts.reasoner_advisor import compose_follow_up_rule, render_advisor_block

            from .rating_handlers import _verdict_matches_frame

            coaching_ctx = await self._build_coaching_context(user_input)
            if not verdict_present(coaching_ctx):
                return None
            # F1 — GATE THE FOLLOW-UP DOOR TOO.
            #
            # The first Phase D wave closed the closet substitution and left the unscoped claim
            # standing, and this is why: `_look_repair` and the phantom-recapture check gate
            # `_narrate_rating_coaching`, and this door is not gated at all. On the re-fire she
            # answered "what about swapping to the boots" with a current-look verdict on
            # footwear the frame does not contain, and then said the boots were "already on
            # camera" — a false claim about the EVIDENCE, on a frame with footwear occluded 60
            # of 60 times.
            #
            # NOT IN THIS FRAME already reaches this prompt through `render_advisor_block` and
            # the model overrode it. That is W1's original lesson arriving a second time: every
            # constraint written as a prompt rule failed on the fixture, and every one moved
            # into code held.
            _scoped = _followup_scope_repair(getattr(self, "state", None), user_input)
            if _scoped:
                logger.info("[LOOK_STATE] follow-up scope repair | %s", user_input[:60])
                return {"response": _scoped, "data": None}
            frame_hash = self._frame_hash() if hasattr(self, "_frame_hash") else None
            if not _verdict_matches_frame(coaching_ctx.get("verdict_frame_hash"), frame_hash):
                logger.info("[REASONER_IMPROVEMENTS] skipped | reason=verdict_is_for_another_frame")
                return None

            verdict = coaching_ctx.get("verdict") or {}
            fixes = ((verdict.get("fit_block") or {}).get("fixes")) or []
            top = fixes[0] if fixes and isinstance(fixes[0], dict) else {}
            handed = (top.get("fix") or "").strip()
            block = render_advisor_block(verdict)
            if not block:
                return None
            if not handed:
                # A clean 'yes' with no fixes, answered HERE (F-021).
                #
                # This used to fall through on the reasoning that "prod's branch below phrases
                # it". Prod's branch only phrases it when the scorer RETURNS — and on the first
                # live review run the scorer errored, so the best outcome in the product served
                # "I'm having a temporary hiccup. Can you try that again in a moment?" to a man
                # whose outfit was working. The fallthrough was betting on a path that can fail,
                # to say something the fork already knows.
                return await self._answer_a_clean_yes(user_input, verdict, block)

            logger.info("[REASONER_IMPROVEMENTS] answered from the fork's ranked fix")
            response = await self._narrate_selection_coaching(
                f"The one thing I'd change: {handed}",
                user_input,
                {
                    "kind": "improvements",
                    "issues": [handed],
                    "held_read": block,
                    "rule": compose_follow_up_rule(user_input, getattr(self, "state", None)),
                    "lead": _selection_lead(user_input, verdict, getattr(self, "state", None)),
                },
            )
            return {"response": response, "data": [handed]}
        except Exception:
            logger.debug("fork improvement answer skipped", exc_info=True)
            return None

    async def _answer_a_clean_yes(self, user_input: str, verdict: dict, block: str) -> dict | None:
        """What she says when there is nothing to fix.

        The one branch where a `yes` owed the user something and had nothing written for it, so
        it reached either a generic "looks great as is" or (when the scorer failed) an error.

        THE ELEVATION IS ALREADY IN THE ARTIFACT. On the very turn that produced the hiccup,
        `fit_block.enhancement` held "add a slim, unbranded leather card holder so the tailored
        trouser line stays clean" — computed, paid for, discarded. I2's elevation delivery and
        F-021's hiccup are not two items that meet; they are the same FIELD. Speaking it here is
        the whole of the elevation feature on this path.

        THE AFFIRMATION IS SPECIFIC, never a bare "looks good". The recognition field's own
        instruction is the rule this follows: do not write a line that would fit any outfit and
        any person, because a generic affirmation is worse than silence — it sounds like
        flattery. `whats_carrying_it` is B's single strongest element, so the praise names the
        actual garment in front of her.

        GROOMING AND SCENT ONLY IN A ROOM WITH A CODE. Wahab's direction: when it is an
        important event the checks left are how you smell and whether you shaved; when it is
        casual he does not need to hear any of that. The signal is a RESOLVED FLOOR rather than a
        formality test of my own — board #593 ruled that floors belong to rooms with a code and
        not to rooms with a convention, and phases.py drops every spec that does not fire, so a
        creative room ends with no floor at all. A floor existing IS "somebody is judging you
        against a standard". Inventing a second notion of formality beside that one is how the
        two drift apart.

        Returns None for anything that is not an approval — she must never affirm an outfit the
        reasoner did not actually approve, and prod's phrasing stays untouched there.
        """
        # Imported here, not at module scope, like _fork_improvement_answer does — the
        # reasoner prompt package is a heavy import and this module loads on every turn.
        from prompts.reasoner_advisor import compose_follow_up_rule

        if (verdict.get("derived") or {}).get("disposition") != "yes":
            return None

        verdict_block = verdict.get("verdict_block") or {}
        fit_block = verdict.get("fit_block") or {}

        carrying = str(verdict_block.get("whats_carrying_it") or "").strip()
        floor = verdict_block.get("occasion_floor") or {}
        room_has_a_code = bool(isinstance(floor, dict) and floor.get("resolved"))

        parts = [f"This works as it is — {carrying} is carrying it." if carrying else "This works as it is."]
        if room_has_a_code:
            # SHE FINISHES THE LOOK WITH WHAT HE OWNS. She does not pitch product (#776 ruling 1).
            # The first cut of this spoke `enhancement` here, and the live artifact's was "add a
            # slim, unbranded leather card holder" — a purchase, aimed at a man who asked how his
            # jacket looked. The right move on a big occasion is the practical one he can act on
            # while walking out the door.
            parts.append("Take a proper wallet or a bag — something that finishes it.")
            parts.append(_grooming_line(self.state))
        elif _may_send_off(user_input, self.state):
            # A casual turn gets the practical send-off and nothing to buy (#776 ruling 2, now a
            # standing taste decision — see DESIGN_LOG). No occasion floor means no room with a
            # code, so there is nothing left to check and he is simply done.
            #
            # W3 (board #25) — BUT ONLY IF HE IS ACTUALLY DONE. This was unconditional, and the
            # crossed replay caught it firing on every clean-yes turn: 15 of 15 rejections and
            # 9 of 9 change requests ended with a send-off, which is approve-and-close answering
            # a man who just said he wants to try something else.
            #
            # A DECISIVE VERDICT IS NOT A TERMINATED CONVERSATION. What survives when the
            # send-off is suppressed is the verdict itself — "This works as it is, the tucked
            # shirt is carrying it" — which is the decisive half, unchanged. That is the
            # directness control: the line she loses is the farewell, not the call.
            parts.append("You're good — grab your wallet and keys.")

        logger.info("[REASONER_IMPROVEMENTS] answered a clean yes | grooming=%s", room_has_a_code)
        close = parts.pop() if room_has_a_code else ""
        response = await self._narrate_selection_coaching(
            " ".join(parts),
            user_input,
            {
                "kind": "clean_yes",
                "held_read": block,
                "rule": compose_follow_up_rule(user_input, getattr(self, "state", None)),
                "lead": _selection_lead(user_input, verdict, getattr(self, "state", None)),
            },
        )
        # Appended, not narrated: an authored line handed to the narrator comes back rephrased,
        # and C6 established that rephrasing both converges and drifts (#776 ruling 3).
        return {"response": f"{response} {close}".strip() if close else response, "data": []}

    async def _narrate_selection_coaching(
        self,
        base_response: str,
        user_input: str,
        structured: dict,
    ) -> str:
        """Narrate a selection / complementary / compatibility result in Eura's voice.

        Takes the canned response the formatter produced and rewrites it through
        the coaching prompt so complementary searches and compatibility checks
        land in the friend-register ("Those navy chinos would clean this up")
        rather than retrieval-register ("I found these items that work well").

        Falls back to base_response on any error. One extra LLM call, ~1s.

        `structured` is a compact dict the helper formats into the user message:
          {"kind": "improvements"|"complementary"|"compatibility", ...fields}
        """
        from controller.eura_persona import get_system_prompt

        try:
            coaching_ctx = await self._build_coaching_context(user_input)
            system_msg = get_system_prompt(
                "selection",
                self.modality,
                user_context_block=self._get_taste_context_block(),
                coaching_context=coaching_ctx,
            )

            kind = structured.get("kind")
            if kind == "improvements":
                issues = structured.get("issues", [])
                issue_text = "; ".join(str(i) for i in issues[:3]) or "no specific issues"
                data_line = f"Rating feedback to translate: {issue_text}."
                length_hint = "1 sentence, under 25 words. Pick the ONE most important fix. Never list more than one."
                # Y2 (board #497): on a FORK turn the caller hands over the held read and the
                # follow-up rule, so this answer comes from the same brain that gave the verdict he is
                # following up on — and, like every other fork surface, declines to invent when the
                # read does not cover what he asked.
                _held = structured.get("held_read")
                if _held:
                    data_line = f"{data_line}\n\nWHAT YOU ALREADY WORKED OUT ABOUT THIS OUTFIT:\n{_held}"
                    _rule = structured.get("rule")
                    if _rule:
                        data_line = f"{data_line}\n\n{_rule}"
            elif kind == "complementary":
                items = structured.get("items", [])
                seed = structured.get("seed") or "the piece they mentioned"
                item_labels = ", ".join(str(i) for i in items[:3]) or "nothing in their closet"
                data_line = f"Seed piece: {seed}. Items retrieved: {item_labels}."
                length_hint = (
                    "1-2 sentences, under 30 words. Name ONE specific item from the retrieved list "
                    "that would work. Never list multiple."
                )
            elif kind == "compatibility":
                item_a = structured.get("item_a", "")
                item_b = structured.get("item_b", "")
                score = structured.get("score", 0)
                reasons = structured.get("reasons", [])
                reason_text = ". ".join(reasons[:1]) or ""
                data_line = f"Item A: {item_a}. Item B: {item_b}. Score: {score:.2f}. Top reason: {reason_text}"
                length_hint = (
                    "1 sentence, under 25 words. Give a verdict and stop. "
                    "Do NOT restate both item names back — the user said them."
                )
            elif kind == "clean_yes":
                # W2 ROUTING (board #25). THIS BRANCH DID NOT EXIST, and its absence is the whole
                # mechanism. `_answer_a_clean_yes` handed the narrator kind=clean_yes, nothing
                # matched, and control fell to `return base_response` below — so the handler's
                # authored strings went out VERBATIM, never narrated and never touched by the act.
                #
                # That is why the crossed replay found two strings at 37 occurrences each,
                # co-occurring on all 37 cells, and why change/reject scored 0 percent and focal
                # 7: every act routed here was answered with a canned endorsement regardless of
                # what was asked. The lead is what makes the difference, exactly as it does on the
                # fork rating narrator.
                data_line = "A clean read: there is nothing that needs fixing."
                length_hint = "1-2 sentences, under 30 words."
                _held = structured.get("held_read")
                if _held:
                    data_line = f"{data_line}\n\nWHAT YOU ALREADY WORKED OUT ABOUT THIS OUTFIT:\n{_held}"
                    _rule = structured.get("rule")
                    if _rule:
                        data_line = f"{data_line}\n\n{_rule}"
            else:
                return base_response

            # W2 — THE SPEECH ACT, on the path where change, focal and reject actually land.
            # `compute_lead` was wired into the fork rating narrator and the chat follow-up and
            # never into this one, so the acts that fail hardest were the acts it could not
            # reach. Appended LAST for the reason C1 gives: the tail is the one position this
            # codebase has found instructions reliably survive.
            _lead = structured.get("lead")
            if _lead:
                from prompts.reasoner_advisor import LEAD_RULE

                data_line = f"{data_line}\n\n{LEAD_RULE.format(lead=_lead)}"

            user_msg = (
                f'User said: "{user_input[:400]}"\n\n'
                f"{data_line}\n\n"
                f"{length_hint}\n"
                "Respond as Eura, plain text, no preamble, no quotes."
            )

            result = await self.persona_llm.analyze_with_text_async(
                prompt=user_msg,
                max_tokens=120,
                temperature=0.7,
                system_message=system_msg,
            )
            narrated = (result.get("response", "") if isinstance(result, dict) else str(result)).strip().strip('"')
            if not narrated or len(narrated) < 8:
                return base_response
            return narrated
        except Exception as e:
            logger.warning(f"Selection coaching narration failed, using base: {e}")
            return base_response

    async def _handle_select_previous(self, params: dict, user_input: str, context: dict) -> dict:
        """
        Handle: "The first one", "go back to option 2", "the previous suggestion"

        Retrieves a previous outfit from generation history.
        """

        if not self.state.has_active_generation():
            return {
                "response": "I don't have any previous suggestions to go back to. Would you like me to create an outfit for you?",
                "data": None,
            }

        # Determine which index to retrieve
        selection_index = params.get("selection_index")

        if selection_index is not None:
            # User specified an index (1-based)
            index = int(selection_index) - 1
        else:
            # "Previous one" or "go back" - get second to last
            index = len(self.state.generation_history) - 2

        # Validate index
        if index < 0:
            return {
                "response": "That was actually the first suggestion. Would you like something different instead?",
                "data": None,
            }

        # Retrieve the outfit
        outfit = self.state.get_generation_by_index(index)

        if outfit is None:
            total = len(self.state.generation_history)
            return {
                "response": f"I only have {total} suggestion{'s' if total != 1 else ''} in history. Which one would you like?",
                "data": None,
            }

        # Add images to outfit items
        attach_display_images(self.db, outfit.get("items", []))

        # Format response
        ordinal = ["first", "second", "third", "fourth", "fifth"][index] if index < 5 else f"#{index + 1}"
        response_text = f"Here's the {ordinal} suggestion again. "
        response_text += format_outfit_generation_response(
            outfit,
            modality=self.modality,
            generation_count=99,  # always minimal for re-show
        )

        # Update current suggestion reference
        self.state.last_suggested_outfit = outfit

        logger.info(f"Retrieved suggestion #{index + 1} from history")

        return {"response": response_text, "data": outfit}

    async def _handle_reject_item(self, params: dict, user_input: str, context: dict) -> dict:
        """
        Handle: "Not that shirt", "replace the blue shirt with a red one",
                "bring back the blue shirt", "try another shade of blue"

        Enhanced flow:
        1. Color/attribute-specific swap: search closet for matching replacement
        2. Undo support: "bring back the X" restores from swap history
        3. Records each swap for future undo
        """

        # Check if we have an outfit to modify (from generation OR rating)
        current_outfit = self.state.last_suggested_outfit

        # If no last_suggested_outfit, check if we're in generation flow with history
        if not current_outfit and self.state.generation_history:
            current_outfit = self.state.generation_history[-1].get("outfit")

        if not current_outfit:
            # Check if user meant closet removal, not outfit rejection
            _removal_keywords = ("remove", "delete", "get rid of", "toss", "throw away")
            if any(kw in user_input.lower() for kw in _removal_keywords):
                logger.info(
                    f"[MISROUTE_GUARD] reject_item -> remove_from_closet "
                    f"(no active outfit + removal language): '{user_input[:50]}'"
                )
                return await self._handle_closet_removal(params, user_input, context)
            return {
                "response": "I don't have an active outfit to modify. Would you like me to create one?",
                "data": None,
            }

        # If we were in RATING flow, switch back to GENERATION
        if self.state.current_flow != ConversationFlow.GENERATION:
            self.state.set_flow(ConversationFlow.GENERATION, clear_history=False)
            logger.info("Switched from RATING to GENERATION flow for item rejection")

        input_lower = user_input.lower()

        # --- Check for REDO request: "redo", "actually put it back", "nevermind" ---
        redo_keywords = ["redo", "actually put it back", "actually i liked", "nevermind undo"]
        is_redo = any(kw in input_lower for kw in redo_keywords)

        if is_redo:
            redo_swap = self.state.pop_redo()
            if redo_swap:
                return await self._apply_item_swap(
                    current_outfit,
                    redo_swap["category"],
                    redo_swap["new_item_id"],
                    redo_swap["new_item_name"],
                    is_undo=False,  # This is a forward action, not another undo
                )

        # --- Check for UNDO request: "bring back the blue", "undo", "go back" ---
        undo_keywords = ["bring back", "undo", "revert", "go back to the", "put back the", "restore"]
        is_undo = any(kw in input_lower for kw in undo_keywords)

        if is_undo and self.state.item_swap_history:
            # Try to find which category to undo
            undo_category = self._infer_rejected_category(params, input_lower)
            if undo_category:
                swap = self.state.get_last_swap_for_category(undo_category)
            else:
                # Undo most recent swap
                swap = self.state.item_swap_history[-1] if self.state.item_swap_history else None

            if swap:
                return await self._apply_item_swap(
                    current_outfit, swap["category"], swap["old_item_id"], swap["old_item_name"], is_undo=True
                )

        # --- Normal reject/swap flow ---
        rejected_category = self._infer_rejected_category(params, input_lower)

        if not rejected_category:
            return {
                "response": "Which item would you like me to change? The top, pants, or shoes?",
                "data": {"awaiting": "rejected_category"},
            }

        # Find the rejected item in current outfit.
        # For accessories, match by item_type/base_type to distinguish belt vs. sunglasses.
        rejected_item = None
        if rejected_category == "accessories":
            # Try to match the specific accessory type the user mentioned
            for item in current_outfit.get("items", []):
                if item.get("category") != "accessories":
                    continue
                item_type = (item.get("item_type") or "").lower()
                base_type = ((item.get("semantic_data") or {}).get("base_type") or "").lower()
                if any(kw in input_lower for kw in [item_type, base_type] if kw):
                    rejected_item = item
                    break
            # Fallback: if no specific match, take the first accessory
            if not rejected_item:
                for item in current_outfit.get("items", []):
                    if item.get("category") == "accessories":
                        rejected_item = item
                        break
        else:
            for item in current_outfit.get("items", []):
                if item.get("category") == rejected_category:
                    rejected_item = item
                    break

        if not rejected_item:
            return {"response": f"I don't see a {rejected_category} in the current outfit to swap.", "data": None}

        # Extract color/attribute hint for targeted search
        desired_color = params.get("color")

        # If user specified a color, try to find a matching item in closet
        if desired_color:
            candidates = get_closet_items(
                user_id=self.user_id,
                category=rejected_category,
                color=desired_color,
                limit=5,
            )
            # Exclude the rejected item and any previously rejected items
            excluded = set(self.state.get_rejected_item_ids())
            excluded.add(rejected_item.get("item_id"))
            candidates = [c for c in candidates if c.get("item_id") not in excluded]

            if candidates:
                replacement = candidates[0]
                return await self._apply_item_swap(
                    current_outfit,
                    rejected_category,
                    replacement["item_id"],
                    replacement.get("name", f"{desired_color} {rejected_category}"),
                    old_item=rejected_item,
                )

            # No exact match — fall through to regeneration with hint
            logger.info(f"No {desired_color} {rejected_category} found, falling back to regeneration")

        # --- Fast reject: swap from stored candidates without re-retrieving ---
        candidates = self.state.last_generation_candidates
        if candidates and rejected_item:
            slot = rejected_item.get("layer_position", "")
            # Derive slot from category if layer_position missing
            if not slot:
                from services.clothing_taxonomy import CATEGORY_LAYER_DEFAULTS

                slot = CATEGORY_LAYER_DEFAULTS.get(rejected_item.get("category", ""), "")
            slot_candidates = candidates.get(slot, [])
            current_ids = {it.get("item_id") for it in current_outfit.get("items", [])}
            excluded = set(self.state.get_rejected_item_ids())
            excluded.add(rejected_item.get("item_id"))

            # Find best alternative that isn't current or excluded
            alternatives = [
                c for c in slot_candidates if c.get("item_id") not in current_ids and c.get("item_id") not in excluded
            ]

            if alternatives:
                # Pick the highest-scoring alternative (guard against None scores)
                replacement = max(alternatives, key=lambda c: c.get("composite_score") or 0)
                logger.info(
                    f"[FAST_REJECT] Swapping {rejected_category} slot '{slot}': "
                    f"{rejected_item.get('item_id', '?')[:8]} -> {replacement['item_id'][:8]}"
                )

                # Derive display name — semantic_data may nest under 'semantics'
                _sem = replacement.get("semantic_data") or {}
                _inner_sem = _sem.get("semantics") or {}
                _name = (
                    _sem.get("display_name")
                    or _inner_sem.get("display_name")
                    or _inner_sem.get("base_type")
                    or f"{replacement.get('color', '')} {rejected_category}".strip()
                    or rejected_category
                )
                return await self._apply_item_swap(
                    current_outfit,
                    rejected_category,
                    replacement["item_id"],
                    _name,
                    old_item=rejected_item,
                )

            logger.info(f"[FAST_REJECT] No alternatives in stored candidates for slot '{slot}', falling through")

        # Mark the item as rejected and regenerate
        if rejected_item:
            self.state.reject_current_outfit([rejected_item.get("item_id")])
            logger.info(f"Rejected {rejected_category}: {rejected_item.get('name', rejected_item.get('item_id'))}")

        # Pass color hint through to regeneration
        if desired_color and "color" not in params:
            params["color"] = desired_color

        return await self._handle_refine_outfit(params, user_input, context)

    def _infer_rejected_category(self, params: dict, input_lower: str) -> str | None:
        """Infer which item category the user is referring to."""
        rejected_category = params.get("rejected_category")
        if rejected_category:
            return rejected_category

        for category, keywords in CATEGORY_KEYWORDS.items():
            if any(kw in input_lower for kw in keywords):
                return category
        return None

    async def _apply_item_swap(
        self,
        current_outfit: dict,
        category: str,
        new_item_id: str,
        new_item_name: str,
        old_item: dict | None = None,
        is_undo: bool = False,
    ) -> dict:
        """
        Swap a single item in the current outfit and return the updated outfit.
        Records the swap for undo capability.
        """
        # Find the old item if not provided
        if not old_item:
            for item in current_outfit.get("items", []):
                if item.get("category") == category:
                    old_item = item
                    break

        # Fetch the replacement item by ID
        try:
            replacement = get_item_by_id(new_item_id, include_image=True)
        except Exception as e:
            logger.warning(f"[swap_item] get_item_by_id({new_item_id}) raised unexpectedly: {e}")
            replacement = None

        if not replacement:
            return {
                "response": f"I couldn't find that item in your closet. Want me to try a different {category}?",
                "data": None,
            }

        # Build updated outfit
        updated_items = []
        for item in current_outfit.get("items", []):
            if item.get("category") == category and item.get("item_id") == (
                old_item.get("item_id") if old_item else None
            ):
                # Swap this item
                new_entry = {
                    "item_id": replacement.get("item_id"),
                    "category": replacement.get("category", category),
                    "name": replacement.get("name", new_item_name),
                    "color": replacement.get("color"),
                    "style": replacement.get("style"),
                    "semantic_data": replacement.get("semantic_data", {}),
                    "layer_position": replacement.get("layer_position"),
                    "role": "suggested",
                }
                # Add display image if available — prefer S3 URL, fall back to DB blob
                from utils.image_utils import get_image_bytes_from_item

                img_data = get_image_bytes_from_item(replacement)
                if img_data:
                    if isinstance(img_data, (bytes, memoryview)):
                        new_entry["image_base64"] = base64.b64encode(bytes(img_data)).decode("utf-8")
                updated_items.append(new_entry)
            else:
                updated_items.append(item)

        updated_outfit = {**current_outfit, "items": updated_items}

        # Record swap (undo pushes to redo stack, normal swap clears it)
        if old_item:
            self.state.record_item_swap(
                category=category,
                old_item_id=old_item.get("item_id", ""),
                new_item_id=new_item_id,
                old_item_name=old_item.get("name", ""),
                new_item_name=new_item_name,
                is_undo=is_undo,
            )

        # Update session state
        self.state.last_suggested_outfit = updated_outfit
        self.state.add_to_generation_history(updated_outfit, {"swap": True, "category": category})

        old_name = (
            (old_item.get("name") or old_item.get("semantic_data", {}).get("display_name") or category)
            if old_item
            else category
        )
        new_name = (
            replacement.get("name")
            or replacement.get("semantic_data", {}).get("display_name")
            or new_item_name
            or category
        )
        if is_undo:
            response_text = f"Done \u2014 I brought back the {old_name}. How's this version?"
        else:
            response_text = f"Swapped the {old_name} for your {new_name}. What do you think?"

        return {
            "response": response_text,
            "data": {
                "outfit": updated_outfit,
                "swapped_item": {
                    "category": category,
                    "old": old_name,
                    "new": new_name,
                },
            },
        }

    async def _maybe_reroute_shop_correction(self, params: dict, user_input: str, context: dict) -> dict | None:
        """Route a correction of the SHOWN PICKS back into search. None when this isn't one.

        TWO SHAPES, AND CONFLATING THEM INVERTS THE SIGNAL. Every correction observed in prod
        reads as `reassert(X)` — "that isn't streetwear", "I just want streetwear hoodies",
        "only streetwear" — and in all of them **X is what the user WANTS**. There is no rejected
        term in the sentence. Extracting X and pushing it into `mart_signals["away"]` would demote
        exactly the brands he is asking for (via `engine._names_a_brand`), and it would read as
        the aesthetic carry failing rather than as a sign flip.

        So the rejected lanes are derived from what came BACK — the taste directions the returned
        products actually carried, minus the one he is asserting. `reject(X)` is the other shape
        ("nothing technical", "I don't want merino"), where X genuinely is the thing to push away.

        Mirrors the precedent at `mira_controller._maybe_adjust_prior_query`'s call site, which
        already flips routable non-shop intents to `shop_for_item` when a prior query is live.
        """
        from services.mart.aesthetic_vocab import detect_aesthetic

        from controller.shop_correction import derive_away_attributes, derive_away_terms, read_correction

        state = self.state
        # The picks have to still be on screen AND still be recent. Without the first, there is
        # nothing to correct; without the second, a stale strip turns an unrelated "only navy"
        # into a re-search of a hunt the user finished ten turns ago.
        from controller.handlers.chat_handlers import _shop_context_is_fresh

        if not getattr(state, "last_shop_products", None) or not _shop_context_is_fresh(state):
            return None

        named = detect_aesthetic(user_input or "")
        shape = read_correction(user_input, named or None)
        if not shape:
            return None

        _products = getattr(state, "last_shop_products", None)
        if shape == "reassert":
            # He named the target. Carry it, and reject what the shelf actually served — on both
            # axes, because the lane axis is usually empty (the graph does not know open-web
            # brands) and the attribute axis is where the evidence actually is.
            if named:
                state.last_shop_aesthetic = named
            away = derive_away_terms(_products, named)
            attrs = derive_away_attributes(_products, named)
        else:
            # A genuine rejection: the named term IS the thing to push away, and the carried
            # aesthetic is left exactly as it was.
            away = [named] if named else []
            attrs = [named] if named else []

        for attr in attrs:
            if attr and attr not in state.shop_negative_attributes:
                state.shop_negative_attributes.append(attr)

        # Union rather than replace — a user who rejects two directions over two turns means both.
        for term in away:
            if term and term not in state.shop_negative_terms:
                state.shop_negative_terms.append(term)

        # THE INVARIANT, ENFORCED AT THE WRITE. `away` must never contain what he is asking for.
        # Cheap to check, and the failure it prevents is silent: the search simply returns worse
        # results and nobody can tell why.
        # BOTH LISTS, not just the lane one. The attribute axis is derived from product TITLES and
        # is the half with anything in it on open-web results, so leaving it unchecked would guard
        # the empty list and miss the populated one.
        _toward = {t for t in (named, getattr(state, "last_shop_aesthetic", None)) if t}
        for _field in ("shop_negative_terms", "shop_negative_attributes"):
            _bad = _toward & set(getattr(state, _field, []) or [])
            if not _bad:
                continue
            logger.error(
                "[SHOP] correction INVERTED — dropping %s from %s (toward=%s). This is a bug in "
                "the derivation, not a tuning problem.",
                sorted(_bad),
                _field,
                sorted(_toward),
            )
            setattr(state, _field, [t for t in getattr(state, _field) if t not in _bad])

        logger.info(
            "[PIPELINE] stage=reroute | from=suggest_improvements | to=shop_for_item | "
            "reason=shop_correction | shape=%s | toward=%s | away_lanes=%s | away_attrs=%s",
            shape,
            named or "-",
            ",".join(state.shop_negative_terms) or "-",
            ",".join(state.shop_negative_attributes) or "-",
        )
        # Hand the shop handler the prior query as the item. The utterance names an aesthetic, not
        # a garment, and re-extracting from it would deflect exactly as it did in prod.
        _params = dict(params or {})
        _params.setdefault("item", getattr(state, "last_shop_query", None) or "")
        return await self._handle_shop_for_item(_params, user_input, context)

    async def _handle_improvement_suggestions(self, params: dict, user_input: str, context: dict) -> dict:
        """
        Handle: "What would you change?"

        Uses rating from context if available, otherwise rates first.
        """

        # Y2 (fable review, board #497): THE FORK OWNS THIS ANSWER WHEN IT OWNS THE READ.
        #
        # Everything below sources `improvements` from the PROD scorer's last_rating. On a fork turn
        # that is a different brain answering the follow-up to the fork's own verdict — and they
        # disagree in a specific direction: prod is a yes-machine whose improvements skew cosmetic,
        # where the fork's fix is the one thing C ranked as mattering. "Almost — take the hem up an
        # inch" followed by "I'd add a watch" is not a second opinion, it is a contradiction the user
        # has no way to resolve. It also loses its data source entirely when the scorer is deleted.
        _fork_answer = await self._fork_improvement_answer(user_input)
        if _fork_answer is not None:
            return _fork_answer

        # A CORRECTION OF THE PICKS IS A SEARCH INSTRUCTION, NOT A COACHING QUESTION.
        #
        # Prod 2026-09-01, two turns eight seconds apart, both landing here:
        #
        #     USER: This isn't really streetwear anymore
        #     EURA: Yeah, the line blurs fast. You said "edgy" when you started. That's actually
        #           broader than streetwear...
        #     USER: I just want streetwear hoodies
        #     EURA: Fair enough. The Rockstar Original Mystery Hoodie at $15 is the low-commitment
        #           grab...  (the same pick he had just rejected)
        #
        # He was not asking what streetwear is. He was telling retrieval it had missed, twice, and
        # both times the `no_frame` reroute below sent him to `fashion_question` — which has no
        # search in it. An essay, then a re-pitch of the rejected item.
        #
        # Placed AHEAD of the rating fork because that fork asks "is there a frame to improve",
        # which is the wrong question entirely when the thing being corrected is a strip of
        # products. Gated on there actually being picks on screen and on them being recent, so a
        # genuine "what would you change about this outfit" is untouched.
        # getattr, because the shop suites drive this mixin with `SimpleNamespace` doubles that
        # carry only the attributes their case needs. A double without the reroute keeps the old
        # path exactly, which is what those cases are asserting.
        _reroute = getattr(self, "_maybe_reroute_shop_correction", None)
        if callable(_reroute):
            _correction = await _reroute(params, user_input, context)
            if _correction is not None:
                return _correction

        # Check if rating was just done
        if "rate_outfit" in context and context["rate_outfit"]["data"]:
            rating_data = context["rate_outfit"]["data"]
        elif self.state.last_rating:
            rating_data = self.state.last_rating
        else:
            # 2026-05-27: Fix 3 — no prior rating. If there's no usable camera frame
            # either, Eura isn't being shown anything and has no closet, so route to
            # coaching as a styling question rather than asking the user to turn the
            # camera on. Only rate first when a frame is actually present.
            if not (self.state.current_frame and not self.state.is_frame_stale()):
                logger.info(
                    "[PIPELINE] stage=reroute | from=suggest_improvements | to=fashion_question | reason=no_frame"
                )
                return await self._handle_fashion_question(params, user_input, context)
            rating_result = await self._handle_outfit_rating(params, user_input, context)
            rating_data = rating_result["data"]

        if not rating_data:
            # Rating produced nothing usable — reroute to coaching rather than the
            # no_frame "step in front of the camera" ghost (Fix 3).
            logger.info(
                "[PIPELINE] stage=reroute | from=suggest_improvements | to=fashion_question | reason=no_rating_data"
            )
            return await self._handle_fashion_question(params, user_input, context)

        # Extract improvements
        improvements = rating_data.get("improvements", [])

        if not improvements:
            # BOARD #80 — A CONSTANT THAT ASSERTS AN OUTFIT IS GREAT, WITHOUT CONSULTING
            # WHETHER THERE IS AN OUTFIT.
            #
            # Found by the board-75 diagnostic firing a close-up of a golden retriever:
            #
            #   he : what would you change about it
            #   her: This outfit looks great as is! I don't have any major suggestions.
            #
            # OBSERVATION returned no garments on any turn of that run. Same class as the black
            # frame, and NOT reachable by the same fix -- `_sight_context` gates what the PROMPT
            # asserts, and this line never goes through generation at all. It is emitted whole.
            #
            # THAT IS WHY TWO ROUNDS OF VOICE INSTRUMENTS MISSED IT. Every one of them samples
            # generated text. A behaviour that ships as a constant is dark to all of them, which
            # is a failure family in its own right and is now in the design log.
            #
            # THE BRANCH KEEPS ITS JOB. On a real outfit with a real read and genuinely nothing
            # to change, "nothing to change" is the correct answer and she should say it. What
            # it may not do is say it about a look she is not permitted to claim about, so the
            # gate is the same predicate the card path and `_sight_context` use.
            from controller.look_state import may_claim_outfit

            _ls = getattr(self.state, "look_state", None)
            if _ls is not None and not may_claim_outfit(_ls):
                logger.info("[SUGGEST] withheld the nothing-to-change line | reason=look_state=%s", _ls)
                return await self._handle_fashion_question(params, user_input, context)
            return {
                "response": "This outfit looks great as is! I don't have any major suggestions.",
                "data": improvements,
            }

        # Format suggestions — base response is the template; narrate through
        # coaching prompt so the user hears one punchy fix, not a list.
        base_response = "To improve it, I'd suggest: " + "; ".join(improvements[:2]) + "."
        response = await self._narrate_selection_coaching(
            base_response,
            user_input,
            {"kind": "improvements", "issues": improvements},
        )

        # If Eura proactively offered to shop a gap here, arm the pending-shop slot so a
        # follow-up "yeah" runs a real search instead of dead-ending in chat (Problem 6).
        self._maybe_arm_shop_offer(response)
        # A visual reference for the piece she just named as the fix.
        #
        # `data` on this handler is a LIST (the improvements) and a card can only ride a DICT,
        # since both doors read it as `data["reference_card"]`. So the shape switches — but only
        # on the turns that actually card, and the improvements are preserved under their own
        # key rather than dropped. CHECKED, not assumed: nothing reads this list. The two doors
        # both guard with `isinstance(response_data, dict)` (conversation.py:457, hume.py:827),
        # `_extract_outfit_payload` guards the same way, no test asserts the list, and the
        # frontend `improvements: string[]` in bridge.service.ts belongs to the separate bridge
        # outfit endpoint, not to this result.
        # `getattr`, not a direct call: `_maybe_reference_card` is defined on ChatHandlersMixin
        # and this is SelectionHandlersMixin — a CROSS-MIXIN reach, resolved only by
        # MiraController composing both. An AttributeError here would escape into the handler
        # and cost the user the whole answer over a decoration, which is exactly what a card is
        # never allowed to do. (Caught by test_improvement_suggestions_call_site_arms_offer,
        # whose fake controller composes one mixin and not the other.)
        _resolve = getattr(self, "_maybe_reference_cards", None)
        _cards = await _resolve(response, user_input) if _resolve else []
        if _cards:
            return {"response": response, "data": {"improvements": improvements, "reference_cards": _cards}}
        return {"response": response, "data": improvements}

    async def _handle_complementary_search(self, params: dict, user_input: str, context: dict) -> dict:
        """
        Handle: "What goes well with this?" or "What goes well with my black pants?"

        Workflow (Frame-First):
        1. Check if frame exists -> process frame (Scenario 1)
        2. If no frame -> search closet (Scenario 2 - fallback)
        3. Call suggest_complementary_items()
        4. Format response
        """

        try:
            seed_item_desc = params.get("seed_item", "")
            seed_category = params.get("category")  # Category of the seed item

            # Determine target category for complementary items
            # If seed is pants -> find top, and vice versa
            target_category = None
            if seed_category == "pants":
                target_category = "top"
            elif seed_category == "top":
                target_category = "pants"

            # SCENARIO 1: Frame exists - analyze what user is holding/wearing
            if self.state.current_frame and not self.state.is_frame_stale():
                logger.info("Using frame for complementary search (Scenario 1 - BATCHED)")

                # Step 1: BATCHED ANALYSIS - Single API call
                batched_analysis = await self._analyze_frame_batched(self.state.current_frame)
                image_type = batched_analysis.get("image_type", "worn")
                logger.info(f"Batched analysis: type={image_type}, items={batched_analysis.get('item_count', 0)}")

                # Step 2: Process based on type (using pre-computed data)
                if image_type == "handheld" or image_type == "laid_flat":
                    processed_items = await self._process_handheld_item_batched(
                        self.state.current_frame, batched_analysis
                    )
                else:  # worn
                    processed_items = await self._process_worn_items_batched(self.state.current_frame, batched_analysis)

                if not processed_items:
                    return {
                        "response": "I'm having trouble seeing the item clearly. Can you adjust the camera?",
                        "data": None,
                    }

                # Step 3: SEED SELECTION (deterministic, not just "first item")
                seed_scope = params.get("seed_scope", "item")
                semantic_warning = False

                if seed_scope == "outfit":
                    # Multi-seed: use all major garments (exclude accessories AND target category)
                    major_items = [
                        i
                        for i in processed_items
                        if i["semantics"].get("category") in ["top", "pants", "dress", "outerwear"]
                    ]

                    # CRITICAL: Exclude target category from seed (avoid bias)
                    # "Pants for this outfit" should seed from top/jacket, not existing pants
                    if target_category:
                        major_items = [i for i in major_items if i["semantics"].get("category") != target_category]

                    if not major_items:
                        # Fallback: use all processed items if filter removed everything
                        major_items = processed_items

                    # Compute combined embedding with normalization
                    seed_embeddings = []
                    for item in major_items:
                        emb = np.array(item["image_embedding"])
                        # L2 normalize each embedding
                        emb = emb / (np.linalg.norm(emb) + 1e-8)
                        seed_embeddings.append(emb)

                    # Weighted average (equal weights for now; could use bbox_area * confidence)
                    combined_embedding = np.mean(seed_embeddings, axis=0)
                    # L2 normalize final vector
                    combined_embedding = combined_embedding / (np.linalg.norm(combined_embedding) + 1e-8)

                    seed_item = {"image_embedding": combined_embedding.tolist()}
                    seed_type = None  # Don't pass "outfit" - use None for multi-seed
                    logger.info(f"Using outfit seed: {len(major_items)} items combined (excluding {target_category})")

                    # Check if any items had parsing failures
                    if any(i["semantics"].get("_parsing_failed") for i in major_items):
                        semantic_warning = True
                else:
                    # Single-seed: pick best matching item using policy
                    seed_item = self._select_seed_item(processed_items, seed_item_desc, seed_category)
                    seed_type = seed_item["semantics"].get("category", "top")

                    # Check for parsing failures
                    if seed_item.get("semantics", {}).get("_parsing_failed"):
                        # Check if we have a usable embedding despite parsing failure
                        if "image_embedding" not in seed_item or not seed_item["image_embedding"]:
                            return {
                                "response": "I'm having trouble analyzing the item. Try re-centering it in the frame or ensuring good lighting.",
                                "data": None,
                            }
                        # We have embedding - proceed but warn user
                        logger.warning("Proceeding with recommendation despite semantic parsing failure")
                        semantic_warning = True

                    logger.info(f"Using frame item: {seed_type} - {seed_item['semantics'].get('display_name')}")

                # Extract seed embedding
                seed_embedding = seed_item["image_embedding"]
                seed_item_category = (
                    seed_item.get("semantics", {}).get("category", "top") if seed_scope == "item" else None
                )
                seed_tone = seed_item.get("semantics", {}).get("tone", "neutral") if seed_scope == "item" else "neutral"

                # Determine target category if not already set
                if not target_category:
                    if seed_item_category:  # Single item seed
                        if seed_item_category == "pants":
                            target_category = "top"
                        elif seed_item_category == "top":
                            target_category = "pants"
                    # For outfit-level (seed_item_category is None), target_category stays None
                    # This finds items that match the overall vibe

                # Step 5: Call complementary search with embedding
                result = await asyncio.to_thread(
                    suggest_complementary_items,
                    seed_embedding=seed_embedding,
                    seed_category=seed_item_category,
                    seed_tone=seed_tone,
                    user_id=self.user_id,
                    category=target_category,
                    top_k=3,
                )

            # SCENARIO 2: No camera frame. Eura is taste-first, not closet-first —
            # there is no closet to search. Route to coaching as a styling /
            # recommendation question instead of the old closet lookup, which
            # produced "I don't see any X in your closet. Would you like to add
            # some?" ghosts (Fix 3). The user asking what pairs with / where to
            # get something is a fashion question, not an inventory query.
            else:
                logger.info(
                    "[PIPELINE] stage=reroute | from=find_complementary | to=fashion_question | reason=no_frame_no_closet"
                )
                return await self._handle_fashion_question(params, user_input, context)

            # Check for errors
            if "error" in result:
                return {"response": result["error"], "data": None}

            # Add images to suggestions
            attach_display_images(self.db, result.get("suggestions", []))

            # Format response — base_response is the template; re-narrate
            # through coaching prompt so we pick ONE item and commit rather
            # than listing "X, Y, or Z".
            base_response = format_complementary_response(result)

            suggestions_list = result.get("suggestions") or []
            suggestion_labels = []
            for item in suggestions_list[:3]:
                sem = item.get("semantic_data") or {}
                label = (
                    sem.get("display_name")
                    or f"{sem.get('color') or item.get('color', '')} {sem.get('base_type') or item.get('category', 'item')}".strip()
                )
                if label:
                    suggestion_labels.append(label)

            seed = result.get("seed_item") or {}
            seed_sem = seed.get("semantic_data") or {}
            seed_label = (
                seed_sem.get("display_name")
                or f"{seed.get('color', '')} {seed.get('category', '')}".strip()
                or "the piece"
            )

            response_text = await self._narrate_selection_coaching(
                base_response,
                user_input,
                {"kind": "complementary", "seed": seed_label, "items": suggestion_labels},
            )

            # Store in state
            self.state.last_suggested_items = suggestions_list

            # Set conversation flow to SEARCH
            self.state.set_flow(ConversationFlow.SEARCH)
            logger.info("Set conversation flow to SEARCH")

            return {"response": response_text, "data": result}

        except Exception as e:
            logger.error(f"Complementary search failed: {e}", exc_info=True)
            return {"response": format_error_response("api_error"), "data": None}

    async def _handle_check_compatibility(self, params: dict, user_input: str, context: dict) -> dict:
        """Handle: 'Do my navy blazer and white sneakers go together?'"""
        try:
            item_names = params.get("item_names", [])

            if len(item_names) < 2:
                # Round 1 Cole T3: the user often establishes the outfit across
                # prior turns and asks a one-item question ("brown boots or
                # should I look for something else?"). Counting only this turn's
                # named items bounced those with "I'd need at least two items".
                # Route to the coaching path — it has items_mentioned_this_session
                # + recent_conversation and reasons about the pairing in Eura's
                # voice (prompt_captured=true). Same exit already used below for
                # unresolved items.
                logger.info(
                    "[PIPELINE] stage=reroute | from=check_compatibility | "
                    "to=fashion_question | reason=insufficient_named_items"
                )
                return await self._handle_fashion_question(params, user_input, context)

            # Resolve item names to closet items
            resolved = await self._resolve_items_by_name(item_names[:2])

            item_a = resolved[0]
            item_b = resolved[1]

            # 2026-05-27: Fix 3 — Eura has no closet to resolve named items against.
            # If either item can't be resolved, answer the compatibility question
            # conversationally (Claude can reason about "do X and Y go together?"
            # from the names) instead of emitting an "I couldn't find X in your
            # closet" ghost.
            if not item_a or not item_b:
                logger.info(
                    "[PIPELINE] stage=reroute | from=check_compatibility | to=fashion_question | reason=items_unresolved"
                )
                return await self._handle_fashion_question(params, user_input, context)

            # Query compatibility graph
            from services.compatibility import get_edge_explanation

            explanation = get_edge_explanation(str(item_a["item_id"]), str(item_b["item_id"]), self.user_id, self.db)

            # Build item display names
            item_a_name = item_a.get("name") or f"{item_a.get('color', '')} {item_a.get('category', '')}".strip()
            item_b_name = item_b.get("name") or f"{item_b.get('color', '')} {item_b.get('category', '')}".strip()

            score = explanation.get("composite_score", 0)
            reasons = explanation.get("reasons", [])

            # I3 (2026-08-21) — THERE IS NO COMPATIBILITY DATABASE, so she must not
            # describe one. The `score <= 0` branch used to emit:
            #
            #   "I don't have compatibility data for your {a} and {b} yet.
            #    Try wearing them together and I'll learn!"
            #
            # verbatim, and the guard below deliberately skipped narration for it, so it
            # went out as raw template in no one's voice. Two fabrications in one line: a
            # store of pairing data she does not have, and a promise to learn from an
            # action she cannot observe -- there is no user-facing closet to record it in.
            # It survived into Round 2 on this exact path.
            #
            # A missing graph edge means the GRAPH is thin, not that Eura has nothing to
            # say. Whether a navy wool blazer goes with black leather Chelseas is a
            # question the fashion knowledge layer answers well, and that layer is the
            # product's center of gravity. So it takes the reroute the two guards above
            # already use, and she coaches the pairing instead of reporting on her
            # own storage.
            if score <= 0:
                logger.info(
                    "[PIPELINE] stage=reroute | from=check_compatibility | "
                    "to=fashion_question | reason=no_compatibility_edge"
                )
                return await self._handle_fashion_question(params, user_input, context)

            if reasons:
                reasons_text = ". ".join(reasons[:2])
            else:
                # Reached only on a SCORED pairing whose edge carries no stated reasons.
                # Phrased as her own read rather than as a data-coverage report.
                reasons_text = "They're close enough that it comes down to how you wear them"

            # Format natural response based on score — base verdict is the
            # template; run it through coaching prompt for friend-voice delivery.
            if score >= 0.7:
                verdict = f"Your {item_a_name} and {item_b_name} are a great match! {reasons_text}."
            elif score >= 0.5:
                verdict = f"Your {item_a_name} and {item_b_name} work reasonably well together. {reasons_text}."
            else:
                verdict = f"Your {item_a_name} and {item_b_name} might clash a bit. {reasons_text}."

            # Every surviving path is a scored one now (score <= 0 rerouted above), so the
            # narration is unconditional. It used to be gated on `score > 0` to skip the
            # "no data" template, on the grounds that its verdict was "already clean and
            # specific" -- it was specific, and it was about the wrong subject.
            verdict = await self._narrate_selection_coaching(
                verdict,
                user_input,
                {
                    "kind": "compatibility",
                    "item_a": item_a_name,
                    "item_b": item_b_name,
                    "score": score,
                    "reasons": reasons,
                },
            )

            # Encode images for frontend
            from utils.image_utils import get_image_bytes_from_item

            items_data = []
            for item in [item_a, item_b]:
                item_copy = dict(item)
                # Prefer S3 URL, fall back to DB blob
                display_img = get_image_bytes_from_item(item_copy)
                if display_img:
                    item_copy["image_base64"] = base64.b64encode(display_img).decode("utf-8")
                    item_copy.pop("display_image_data", None)
                item_copy.pop("image_data", None)
                item_copy.pop("image_embedding", None)
                item_copy.pop("text_embedding", None)
                items_data.append(item_copy)

            return {"response": verdict, "data": {"compatibility": explanation, "items": items_data}}

        except Exception as e:
            logger.error(f"Check compatibility handler failed: {e}")
            return {
                "response": "I had trouble checking that pairing. Could you try describing the items again?",
                "data": None,
            }
