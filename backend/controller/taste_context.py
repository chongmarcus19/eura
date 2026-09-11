"""
Taste context mixin — extraction, injection, outcome tracking.
Handles taste ledger signals, user profile caching, and outcome feedback.
"""

import asyncio
import json
import logging
import re
from datetime import datetime

# Import shared bare-rejection set from canonical source
from methods.rejection_extractor import BARE_REJECTIONS as _BARE_REJECTIONS
from services.fashion.brand_graph import taste_direction_vocabulary
from services.taste.confidence import SOURCE_CONVERSATION, SOURCE_REJECTION
from utils.prompt_guard import sanitize_for_prompt

logger = logging.getLogger(__name__)

# --- Inert L2b diagnostic (read-only) -------------------------------------- #
# Localizes the in-session dislikes-extraction fault: per qualifying turn, records
# which branch _extract_signals_and_memories took (history<2 / intent-filter /
# debounce%3 / proceeded), the classified intents, the debounce counter, and — when
# extraction runs — the RAW taste_signals/dislikes_constraints the model emitted.
# Mirrors the LAST_PROMPT_CAPTURE discipline: nothing in the live path reads this;
# the scripted L2b harness is the only consumer. Must never affect behavior.
LAST_EXTRACTION_TRACE: dict | None = None


def _record_extraction_trace(**fields) -> None:
    """Inert. Stash the latest extraction-branch trace; never raises."""
    try:
        global LAST_EXTRACTION_TRACE
        LAST_EXTRACTION_TRACE = dict(fields)
        logger.debug(f"[L2B_TRACE] {fields}")
    except Exception:
        pass  # diagnostics must never break the extraction path


# Dislike / negation signal for the L2b intent-gate override. Cheap regex, same
# spirit as L1's pre-filter — NOT an LLM call. gpt-4o-mini labels stated dislikes
# inconsistently (the same "i never wear slim" lands as small_talk one run,
# suggest_improvements the next), so capture must NOT depend on the intent label:
# a turn carrying an explicit preference/negation signal proceeds to extraction
# even when classified as a non-style intent. Biased toward RECALL — the
# downstream extraction LLM stays the precision gate, so a borderline match that
# carries no real preference simply extracts nothing and writes nothing. Neutral
# chatter ("what's up", "cool thanks", "no thanks") has no signal and still
# early-returns. Bare "no" is deliberately excluded so "no thanks"/"no problem"
# don't fire; only "is a no"/"a no for me"/"no <garment>" forms count.
_DISLIKE_SIGNAL_PATTERN = re.compile(
    r"("
    r"(?:never|do\s?n'?t|does\s?n'?t|wo\s?n'?t|wont|ca\s?n'?t|cannot)\s+(?:wear|do|rock)\b"
    r"|hates?\b|can'?t stand|cannot stand|despise|loathe"
    r"|(?:not|n'?t)\s+(?:really\s+)?my\s+thing"
    r"|not\s+(?:into|a fan|big on|keen on)\b"
    r"|(?:hard|big|hell|absolutely)\s+no\b"
    r"|\bis a no\b|\ba no for me\b|\bno-?go\b"
    r"|\bno\s+(?:\w+\s+){0,2}(?:fit|fits|cut|cuts|jeans|pants|shorts|stuff)\b"
    r"|allergic to|stay away from|steer clear of"
    r")",
    re.IGNORECASE,
)

# Round 2 (L4) — a DIRECTION stated inside a shop request: the positive half of what the
# ledger captures from speech. Comparatives and registers ("nicer", "more upscale",
# "something dressier", "less flashy", "more relaxed"), plain liking ("i like / love /
# prefer"), and a named constraint ("no logos"). Recall-biased like the dislike pattern: the
# extraction LLM stays the precision gate, and a false positive here only costs the call the
# gate would otherwise have made.
_PREFERENCE_CUE_RE = re.compile(
    r"("
    r"\b(?:more|less|a\s+bit|a\s+little|slightly|way)\s+(?:\w+\s+)?"
    r"(?:upscale|dressy|dressier|casual|formal|relaxed|fitted|slim|loose|minimal|bold|subtle|quiet|loud|"
    r"flashy|classic|modern|elevated|polished|rugged|refined|expensive|premium|structured|tailored)\b"
    r"|\b(?:nicer|dressier|cleaner|sharper|simpler|smarter|classier|trendier|edgier|slimmer|looser|"
    r"upscale|elevated|high-?end|premium|minimalist|understated|timeless|old\s+money|quiet\s+luxury)\b"
    r"|\bi\s+(?:really\s+)?(?:like|love|prefer|want\s+something|go\s+for|lean\s+towards?)\b"
    r"|\bno\s+(?:big\s+)?(?:logos?|branding|graphics?|prints?|patterns?)\b"
    r"|\bnothing\s+too\s+\w+"
    r")",
    re.IGNORECASE,
)


class TasteContextMixin:
    """Mixin providing taste ledger methods for MiraController."""

    def _get_taste_context_block(self) -> str:
        """Load user's taste profile and format for system prompt injection.

        Cached for 5 minutes to avoid repeated DB reads.
        Falls back to "" on any error — taste context is non-critical enrichment.
        """
        now = datetime.now()
        if (
            self._taste_context_cache is not None
            and self._taste_context_loaded_at
            and (now - self._taste_context_loaded_at).total_seconds() < 300
        ):
            return self._taste_context_cache

        try:
            taste = self.db.get_taste_context(self.user_id) or ""
        except Exception as e:
            logger.warning(f"Taste context load failed (falling back to empty): {e}")
            taste = ""
            status = getattr(self, "_session_prewarm_status", None)
            if isinstance(status, dict):
                status["taste"] = "error"

        # If no taste data yet, check if a Pinterest scan is in progress
        if not taste:
            try:
                from api.models import PinterestConnectionModel

                conn_model = PinterestConnectionModel(db=self.db)
                connection = conn_model.get_connection(self.user_id)
                if connection and connection.get("onboarding_status") == "scanning":
                    taste = (
                        "I'm currently analyzing this user's Pinterest boards — "
                        "style insights are coming soon. If they ask about their style, "
                        "acknowledge that I'm still learning their preferences from their pins."
                    )
            except Exception as e:
                logger.warning(f"Pinterest scan-status check failed (non-critical): {e}")

        try:
            raw = self._memory_model.get_memory_context_block(self.user_id)
            memory_block = raw if isinstance(raw, str) else ""
        except Exception as e:
            logger.warning(f"Memory context load failed (falling back to empty): {e}")
            memory_block = ""

        parts = [p for p in (taste, memory_block) if p]
        self._taste_context_cache = "\n\n".join(parts)
        self._taste_context_loaded_at = now
        status = getattr(self, "_session_prewarm_status", None)
        if isinstance(status, dict) and status.get("taste") == "pending":
            status["taste"] = "success"
        return self._taste_context_cache

    def _get_cached_user_profile(self) -> dict | None:
        """Return user profile with style preferences, cached for the session.

        Includes dislikes_constraints and taste_profile so generation/rating
        handlers don't need to re-fetch and enrich separately.

        Sync method: first call hits DB (~100ms), subsequent calls return cache.
        Use ensure_user_profile_cached() on the async path to pre-warm before
        sync callers (e.g. _try_fast_refine) need it.
        """
        if self._user_profile_cache is None:
            user = self.db.get_user(self.user_id)
            if user:
                style_data = self.db.get_user_style_preferences(self.user_id)
                if style_data:
                    user["style_preferences"] = style_data.get("style_preferences", {})
                    user["color_preferences"] = style_data.get("color_preferences", {})
                    user["dislikes_constraints"] = style_data.get("dislikes_constraints") or {}
                else:
                    user["style_preferences"] = {}
                    user["color_preferences"] = {}
                    user["dislikes_constraints"] = {}
                # Build taste_profile for score_taste_alignment()
                from methods.generation import _taste_ledger_to_profile

                tp = _taste_ledger_to_profile(user)
                if tp:
                    user["taste_profile"] = tp
            self._user_profile_cache = user
        return self._user_profile_cache

    async def _ensure_user_profile_cached(self):
        """Pre-warm user profile cache from the async path.
        Call early in generation/rating handlers so sync callers get a cache hit.
        """
        # getattr, not attribute access: callers reach this seam on controllers built
        # via __new__ (the offline context tests), where the cache attribute does not
        # exist but `_get_cached_user_profile` is stubbed. The METHOD is the seam; the
        # attribute is its private state, and a pre-warm has no business requiring it.
        if getattr(self, "_user_profile_cache", None) is None:
            await asyncio.to_thread(self._get_cached_user_profile)
        status = getattr(self, "_session_prewarm_status", None)
        if isinstance(status, dict):
            status["profile"] = "success"

    async def _ensure_taste_context_cached(self):
        """Pre-warm the taste-context cache from the async path.

        Sibling of `_ensure_user_profile_cached`, and unlocked for the same reason: two
        concurrent cold callers both see None and both read. That is benign — same
        query, same rows, last write wins — and the alternative (a lock held across a
        DB round-trip) is worse than the duplicate read it would prevent.
        """
        if getattr(self, "_taste_context_cache", None) is None:  # see _ensure_user_profile_cached
            await asyncio.to_thread(self._get_taste_context_block)
        status = getattr(self, "_session_prewarm_status", None)
        if isinstance(status, dict) and status.get("taste") == "pending":
            status["taste"] = "success"

    def _build_taste_observation(self) -> str | None:
        """Generate a taste observation to append to outfit response, if conditions met.

        Capped to 1 per session via SessionState.surfaced_observations.
        Only uses data available without get_taste_context() (full trigger system
        deferred to 2.25).

        Two triggers:
        1. Positive outcome acknowledgment — zero-dependency, keyed off last_outcome
        2. Avoided colors from user_style_dna — requires 3+ logged outcomes as
           minimum-evidence threshold to avoid confident-sounding observations
           from sparse data.
        """
        # Trigger 1: Positive outcome acknowledgment
        if self.state.last_outcome in ("wore", "saved"):
            if self.state.should_surface_observation("positive_outcome_ack"):
                self.state.mark_observation_surfaced("positive_outcome_ack")
                return "Good to know — I'll keep leaning that way."

        # Trigger 2: Avoided colors from user_style_dna (if available)
        # Minimum-evidence threshold: 3+ extracted signals (item_count) before
        # surfacing taste observations — avoids confident-sounding observations
        # from sparse data.
        try:
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT color_preferences, item_count FROM user_style_dna WHERE user_id = %s", (self.user_id,)
                )
                row = cursor.fetchone()
            if row and (row.get("item_count") or 0) >= 3:
                colors = row.get("color_preferences") or {}
                if isinstance(colors, dict):
                    avoided = colors.get("avoids", [])
                    if isinstance(avoided, list) and avoided and self.state.should_surface_observation("avoided_color"):
                        self.state.mark_observation_surfaced("avoided_color")
                        return f"I noticed you don't gravitate toward {avoided[0]}, so I steered clear."
        except Exception as e:
            logger.warning(f"[TASTE_OBS] Style DNA query failed (non-blocking): {e}")

        # Clear last_outcome after consumption — prevents stale outcome from
        # re-triggering if observation cap is raised in future (2.25)
        self.state.last_outcome = None

        return None

    async def _extract_signals_and_memories(self, user_input: str, response: str, intents: list, force: bool = False):
        """Extract taste signals AND memories in a single LLM call.

        Unified from separate _extract_taste_signals + _extract_memories.
        Fires on the first 3 qualifying turns (so short voice sessions capture
        taste), then every 3rd qualifying turn thereafter. Uses GPT-4o-mini.
        Non-blocking — failure doesn't affect user response.

        force=True bypasses the intent gate and the cadence (used by the
        session-end sweep so taste stated on a debounce-skipped final turn isn't
        lost). It does NOT advance the cadence counter — it's a one-off sweep.
        Idempotent-safe: the writer (upsert_taste_extraction) deep-merges with
        list dedup, so re-capturing an already-written signal adds no duplicates.
        """
        try:
            has_dislike_signal = False  # set in the non-force branch; referenced by the proceeded trace
            if force:
                # Forced session-end sweep: skip the intent gate + cadence, but
                # still require input to read from. Counter is left untouched.
                if not self.state.conversation_history:
                    _record_extraction_trace(
                        branch="forced-empty-history", intents=intents, counter=self._extraction_turn_counter
                    )
                    return
                _record_extraction_trace(branch="forced", intents=intents, counter=self._extraction_turn_counter)
            else:
                # Skip for non-style intents — UNLESS the turn carries an explicit
                # dislike/negation signal. Dislikes are classified inconsistently
                # (small_talk one run, suggest_improvements the next), so a signal
                # detected directly in the text overrides the label and lets the turn
                # proceed to extraction. Neutral chatter has no signal and still skips.
                # Passing this gate defines a "qualifying turn".
                non_style_intents = {"general_chat", "unclear", "small_talk"}
                has_dislike_signal = bool(_DISLIKE_SIGNAL_PATTERN.search(user_input or ""))
                if all(i in non_style_intents for i in intents) and not has_dislike_signal:
                    _record_extraction_trace(
                        branch="intent-filter", intents=intents, counter=self._extraction_turn_counter
                    )
                    return
                # Round 2 (L4) — A BARE SHOP REQUEST CARRIES NO TASTE. Prod 2026-09-10: "Find me
                # zara pants" and the timeout turns after it each wrote color_preferences,
                # dislikes_constraints and formality_range — the same three keys every time, read
                # off the recent history rather than the turn. CLAUDE.md: never infer preferences
                # from a request. A shop turn that STATES a direction ("nicer, more upscale", "no
                # logos") still extracts; the session-end sweep (force=True) is left ungated.
                if (
                    intents
                    and intents[0] == "shop_for_item"
                    and not has_dislike_signal
                    and not _PREFERENCE_CUE_RE.search(user_input or "")
                ):
                    _record_extraction_trace(branch="bare-shop", intents=intents, counter=self._extraction_turn_counter)
                    return

                # Advance the cadence counter on EVERY qualifying turn, including the
                # first. Previously a `len(conversation_history) < 2` guard returned
                # before this increment, so turn 1 never counted and the first fire
                # slipped to turn 4 — starving 2-3 turn voice sessions of any capture.
                self._extraction_turn_counter += 1
                counter = self._extraction_turn_counter

                # Guard the EXTRACTION INPUT only (not the counter): need at least one
                # exchange to read from. add_to_history runs before this on the live
                # path, so history is normally non-empty; this preserves the original
                # "don't extract on empty history" intent without skewing the cadence.
                if not self.state.conversation_history:
                    _record_extraction_trace(branch="empty-history", intents=intents, counter=counter)
                    return

                # Fire on the first 3 qualifying turns (in-session responsiveness for
                # short voice sessions), then every 3rd turn thereafter:
                #   turns 1,2,3 -> fire; 4,5 -> skip; 6 -> fire; ...
                if not (counter < 3 or counter % 3 == 0):
                    _record_extraction_trace(branch="debounce", intents=intents, counter=counter)
                    return

            recent_history = self.state.conversation_history[-3:]
            conversation_text = sanitize_for_prompt(
                "\n".join([f"User: {ex['user']}\nEura: {ex['mira']}" for ex in recent_history]), max_len=4000
            )

            extraction_prompt = (
                "Given this conversation between a user and their fashion stylist Eura, "
                "extract TWO things:\n\n"
                "1. **taste_signals**: Style preferences the USER EXPLICITLY STATED.\n"
                "   RULES:\n"
                "   - ONLY extract preferences the user directly expressed "
                '("I love earth tones", "I hate pastels", "I prefer relaxed fits").\n'
                "   - Do NOT infer preferences from occasion requests. "
                '"Make me a work outfit" does NOT mean "prefers formal clothing."\n'
                "   - Do NOT infer preferences from what Eura suggested.\n"
                "   - If contradicting a previous preference, treat as replacement.\n"
                "   - NEGATION ROUTES TO DISLIKES, NOT SILHOUETTE: an explicitly negated or "
                "avoidance-framed fit/silhouette ('never wear slim', 'don't wear skinny', "
                "\"slim cuts aren't my thing\", 'no skinny', 'I hate tight') is a DISLIKE. Put the "
                "fit word(s) in dislikes_constraints.attributes (and/or .items) — NEVER in "
                "silhouette_preferences. silhouette_preferences is for POSITIVE statements ONLY "
                "('I like relaxed fits', 'into wide-leg'). Examples:\n"
                '       - "i never wear slim or skinny" -> dislikes_constraints.attributes: ["slim", "skinny"]\n'
                '       - "slim cuts just aren\'t my thing" -> dislikes_constraints.attributes: ["slim"]\n'
                '       - "i like relaxed fits" -> silhouette_preferences: ["relaxed"] (stays positive)\n'
                "   - REVERSALS UN-LEARN AN AVOID: stored dislikes are permanent unless you say "
                "otherwise, so when the user explicitly takes back a previous dislike ('actually I "
                "love slim now', \"I've changed my mind on skinny\", 'I'm into oversized again'), put "
                "the fit/colour/item word in `dislikes_removed`. This is the ONLY way an avoid gets "
                "un-learned — omitting it means Eura keeps refusing something they now want. Put the "
                "positive side in silhouette_preferences/color_preferences AS WELL. Only for an "
                "explicit reversal, not mere softening ('slim is fine sometimes').\n"
                '       - "actually I love slim jeans now" -> dislikes_removed: ["slim"], '
                'silhouette_preferences: ["slim"]\n'
                '       - "I\'ve changed my mind on olive" -> dislikes_removed: ["olive"]\n\n'
                "2. **memories**: Persistent facts worth remembering across sessions.\n"
                "   Types:\n"
                '   - "preference": Style preferences ("I love oversized fits")\n'
                '   - "event": Upcoming events with dates ("My wedding is June 15th")\n'
                '   - "fact": Personal facts relevant to styling ("I work in finance")\n'
                '   - "feedback": Reaction to suggestions ("Too formal for me")\n'
                "   Extract ONLY things the USER explicitly stated. Do NOT infer.\n\n"
                f"CONVERSATION:\n{conversation_text}\n\n"
                "Return JSON:\n"
                "{\n"
                '  "taste_signals": {\n'
                '    "color_preferences": {"gravitates_toward": [...], "avoids": [...]},\n'
                '    "silhouette_preferences": [...],\n'
                '    "dislikes_constraints": {"items": [...], "attributes": [...], "stated_reasons": {}},\n'
                '    "dislikes_removed": [...],\n'
                '    "formality_range": {"low": "...", "high": "..."},\n'
                '    "style_notes": "one-sentence summary"\n'
                "  },\n"
                '  "memories": [\n'
                '    {"type": "preference|event|fact|feedback", "content": "...", '
                '"metadata": {"event_date": "YYYY-MM-DD"}}\n'
                "  ]\n"
                "}\n\n"
                "Omit taste_signals fields with no evidence. "
                "metadata.event_date is ONLY for event type with a specific date. "
                "Return empty objects/arrays if no signal found."
            )

            result = await self.llm_client.analyze_with_text_async(
                prompt=extraction_prompt,
                max_tokens=500,
                temperature=0.2,
                model="gpt-4o-mini",
                response_format={"type": "json_object"},
            )

            if not isinstance(result, dict):
                _record_extraction_trace(
                    branch="proceeded-bad-result",
                    intents=intents,
                    counter=self._extraction_turn_counter,
                    raw=str(result)[:200],
                )
                return

            # --- Process taste signals ---
            # Declared ahead of the validation below because the persist thread closes
            # over them: empty/None here means "nothing survived validation, write nothing".
            _taste_to_write: dict | None = None
            _attesting_text = ""
            taste = result.get("taste_signals", {})
            # Inert trace: raw model output BEFORE post-filtering, so we can see
            # whether the extraction prompt emitted dislikes_constraints at all.
            _record_extraction_trace(
                branch="proceeded",
                intents=intents,
                counter=self._extraction_turn_counter,
                override=has_dislike_signal,
                raw_taste_signals=taste,
                raw_dislikes=(taste.get("dislikes_constraints") if isinstance(taste, dict) else None),
            )
            if isinstance(taste, dict):
                taste = {k: v for k, v in taste.items() if v}

                _DICT_FIELDS = {"color_preferences", "dislikes_constraints", "formality_range"}
                for field in _DICT_FIELDS:
                    if field in taste and not isinstance(taste[field], dict):
                        logger.warning(f"Dropping malformed extraction field {field}: expected dict")
                        del taste[field]

                # dislikes_removed is a LIST of terms (an instruction to prune, not stored state).
                # A malformed value must be dropped rather than passed to the upsert — a bare string
                # would iterate per-character and prune nonsense.
                if "dislikes_removed" in taste and not isinstance(taste["dislikes_removed"], list):
                    logger.warning("Dropping malformed extraction field dislikes_removed: expected list")
                    del taste["dislikes_removed"]

                if taste:
                    # source="conversation": this extractor's own prompt says "ONLY extract
                    # preferences the user directly expressed," so everything it emits is an
                    # explicit statement in the user's own words. The session id is what
                    # keeps conviction honest — this extractor fires several times per
                    # session and re-emits an in-window term on ~40% of later turns (#63),
                    # and those repeats must not read as the user insisting.
                    # A term only earns conviction if the USER re-stated it THIS turn,
                    # which needs BOTH the term and an actual preference statement. Without
                    # this the loop closes on itself: Eura surfaces a soft avoid, the
                    # distiller logs her wording as the user's, the extractor feeds it back,
                    # and it climbs to non-negotiable on its own (measured 3/5 sessions).
                    # Gating on the term alone made it WORSE (5/5) — "thinking about a linen
                    # shirt, does that work?" contains the term while asking FOR it. So the
                    # utterance only attests anything when it carries a preference signal;
                    # "" means "we have their words and they stated no preference".
                    _attesting_text = user_input if _DISLIKE_SIGNAL_PATTERN.search(user_input or "") else ""
                    _taste_to_write = taste

            # --- Process memories ---
            from api.models import UserMemoryModel

            memories_raw = result.get("memories", [])
            if isinstance(memories_raw, dict) or not isinstance(memories_raw, list):
                memories_raw = []

            # Validate on THIS side of the thread — it is pure dict work, and keeping it
            # here means the thread holds a pool connection for the writes alone.
            _pending_memories = []
            for mem in memories_raw:
                if not isinstance(mem, dict):
                    continue
                mem_type = mem.get("type", "")
                content = mem.get("content", "").strip()
                if not content or mem_type not in UserMemoryModel.VALID_TYPES:
                    continue
                _pending_memories.append(
                    {
                        "user_id": self.user_id,
                        "memory_type": mem_type,
                        "content": content,
                        "source": "conversation",
                        "confidence": 0.8,
                        "metadata": mem.get("metadata") if isinstance(mem.get("metadata"), dict) else None,
                    }
                )

            # BOTH WRITES IN ONE THREAD.
            #
            # This coroutine is fire-and-forget, which made it look free. It was not:
            # `upsert_taste_extraction` and `add_memory` are SYNCHRONOUS, so the task
            # froze the event loop while the NEXT turn was already running. The
            # 2026-08-25 audit's watchdog measured a 1,489ms unbroken stall here, and
            # three of the four turns that reported 2.6-3.6s of "intent classification"
            # were the turn immediately after a substantive one — the classifier was
            # fine, the loop was frozen underneath it.
            #
            # ONE thread for the whole block, not one per memory: `add_memory` is a
            # round-trip each, and a to_thread per row would trade a loop stall for
            # N pool checkouts (the pool is ThreadedConnectionPool, maxconn=30).
            #
            # Same shape as `_log_raw_session_turn` (mira_controller) and
            # `conversational_entry_service._sync_save`, which already do this. This was
            # the last fire-and-forget path still writing on the loop.
            def _sync_persist() -> int:
                if _taste_to_write:
                    self.db.upsert_taste_extraction(
                        self.user_id,
                        _taste_to_write,
                        source=SOURCE_CONVERSATION,
                        session=self.state.session_id,
                        user_text=_attesting_text,
                    )
                saved = 0
                for kwargs in _pending_memories:
                    try:
                        self._memory_model.add_memory(**kwargs)
                        saved += 1
                    except Exception as e:
                        logger.warning(f"Failed to save memory: {e}")
                return saved

            saved_count = 0
            if _taste_to_write or _pending_memories:
                saved_count = await asyncio.to_thread(_sync_persist)

            # Cache invalidation and logging stay on the async side so the thread does
            # pure I/O and nothing reads controller state from two places at once.
            if _taste_to_write:
                self._taste_context_cache = None
                logger.info(f"Extracted taste signals for user {self.user_id[:8]}: {list(_taste_to_write.keys())}")
            if saved_count:
                self._taste_context_cache = None
                logger.info(f"Extracted {saved_count} memories for user {self.user_id[:8]}")

        except Exception as e:
            logger.warning(f"Signals+memories extraction failed (non-blocking): {e}")

    def _check_outcome_signal(self, user_input: str) -> str | None:
        """Check if user input is an outcome signal (wore/pass/save).

        Gates on awaiting_outcome flag ONLY, not current_flow.
        Uses word-boundary regex to avoid substring false positives
        (e.g. "pass" must not match "passionflower").
        """
        if not self.state.awaiting_outcome:
            return None

        lower = user_input.lower().strip()

        # Strong positive signals (word-boundary matched)
        strong_positive = [
            r"i'd wear",
            r"wear it",
            r"wore it",
            r"wore that",
            r"love it",
            r"save it",
            r"keep it",
            r"i'd keep",
            r"i'd rock that",
            r"yes definitely",
            r"absolutely",
            r"that'?s? (the one|perfect|great)",
            r"i('d| would) (pick|choose) that",
        ]
        if any(re.search(rf"\b{p}\b", lower) for p in strong_positive):
            return "saved"

        # Strong negative signals (word-boundary matched)
        strong_negative = [
            r"pass",
            r"not for me",
            r"skip",
            r"don't like",
            r"no way",
            r"hard no",
            r"next",
            r"not (that|this) one",
            r"didn't (wear|like)",
            r"never wore",
        ]
        if any(re.search(rf"\b{n}\b", lower) for n in strong_negative):
            return "rejected"

        # Weak signals — only match for very short inputs (< 4 words)
        words = lower.split()
        if len(words) <= 3:
            if lower in ("yes", "yeah", "yep", "yup", "sure", "perfect", "love", "kept", "wore"):
                return "saved"
            if lower in ("no", "nah", "nope", "meh", "skip", "pass"):
                return "rejected"

        return None

    def _format_outcome_acknowledgement(self, outcome: str) -> str:
        """Brief acknowledgement in Eura's voice after outcome recorded."""
        if outcome == "saved":
            return "Noted \u2014 I'll keep that style direction in mind for next time."
        return "Got it. I'll adjust. Want me to try something different?"

    async def _log_voice_outcome(self, outfit_id: str, outcome: str, user_input: str = ""):
        """Log outcome from voice flow. Non-blocking.

        Skips DB persistence for non-persisted outfit IDs (generated_* placeholders)
        since they have no FK-backed row in the outfits table.

        For rejections with reason text, fires async extraction to capture
        rejection signals for the Taste Ledger.
        """
        # Invalidate taste cache IMMEDIATELY (synchronous) so the next
        # generation won't use stale pre-rejection data, even if extraction
        # hasn't completed yet.
        self._taste_context_cache = None

        is_generated = not outfit_id or outfit_id.startswith("generated_")
        if is_generated:
            logger.info(f"Skipping outcome persistence for non-persisted outfit: {outfit_id}")
        else:
            try:
                self.db.insert_outcome(self.user_id, outfit_id, outcome)
                self.db.rebuild_outcomes_summary(self.user_id)
            except Exception as e:
                logger.warning(f"Voice outcome logging failed (non-blocking): {e}")

        # Fire-and-forget rejection extraction for rejections with reason text
        if outcome == "rejected" and user_input and user_input.lower().strip() not in _BARE_REJECTIONS:
            rejection_context = self._get_rejection_context(user_input)
            asyncio.create_task(
                self._extract_and_store_rejection(outfit_id, user_input, rejection_context, is_generated)
            )

    def _get_rejection_context(self, user_input: str) -> dict:
        """Get outfit context for rejection extraction without changing outcome signal API."""
        context = {"raw_input": user_input}

        # Use session state for generated outfit context (most voice outfits are generated)
        if self.state.last_suggested_outfit:
            outfit = self.state.last_suggested_outfit
            context["outfit_items"] = outfit.get("items", [])
            context["occasion"] = outfit.get("occasion", "")
        elif hasattr(self.state, "current_session_context"):
            session_ctx = getattr(self.state, "current_session_context", None)
            if isinstance(session_ctx, dict):
                context["occasion"] = session_ctx.get("occasion", "")

        return context

    async def _extract_and_store_rejection(
        self, outfit_id: str, user_input: str, rejection_context: dict, is_generated: bool = False
    ):
        """Fire-and-forget extraction — runs after response is sent."""
        try:
            from methods.rejection_extractor import (
                CONFIDENCE_AUDIT_ONLY_FLOOR,
                CONFIDENCE_TASTE_WRITE_THRESHOLD,
                extract_rejection_reason,
            )

            taste_str = self.db.get_taste_context(self.user_id)

            rejection_data = await extract_rejection_reason(
                self.llm_client, user_input, outfit_context=rejection_context, existing_taste=taste_str
            )

            if not rejection_data or rejection_data.get("confidence", 0) == 0.0:
                return

            confidence = rejection_data.get("confidence", 0)

            # Store structured rejection in DB only above audit floor
            if not is_generated and confidence >= CONFIDENCE_AUDIT_ONLY_FLOOR:
                self.db.update_outcome_rejection_reason(self.user_id, outfit_id, rejection_data)

            # Upsert taste signals only above confidence threshold
            if confidence >= CONFIDENCE_TASTE_WRITE_THRESHOLD and rejection_data.get("taste_signals"):
                # source="rejection" — SAME base as plain conversation, decided explicitly
                # rather than defaulted (board #61 asked for the call to be written down).
                # The signal is the user's own rejection utterance, and it has already
                # cleared CONFIDENCE_TASTE_WRITE_THRESHOLD before reaching here — a gate the
                # plain conversation path doesn't have. Not weaker provenance, so not a
                # weaker base. Same session id as the coaching extractor, so rejecting two
                # outfits in one sitting counts as one mention, not two.
                # getattr, not self.state.session_id: this method is the only thing on the
                # rejection path that touches session state, and the whole body sits inside
                # a broad `except ... non-fatal`. A hard attribute access would turn any
                # missing state into a SILENTLY DROPPED taste write — the same shape of
                # failure as #409's signal that fired 0/30 times. Degrading to session=None
                # costs one uncounted mention; the alternative costs the whole write.
                self.db.upsert_taste_extraction(
                    self.user_id,
                    rejection_data["taste_signals"],
                    source=SOURCE_REJECTION,
                    session=getattr(getattr(self, "state", None), "session_id", None),
                    # A rejection utterance IS the preference statement, so it attests
                    # directly — no signal gate needed on this path.
                    user_text=user_input,
                )
                # Invalidate again after new data lands
                self._taste_context_cache = None

            logger.info(
                f"Rejection extraction complete: categories={rejection_data.get('categories')}, "
                f"confidence={rejection_data.get('confidence')}"
            )
        except Exception as e:
            logger.warning(f"Rejection extraction failed (non-fatal): {e}")

    # ------------------------------------------------------------------
    # Phase A §2.3 — Taste identity extraction
    # ------------------------------------------------------------------

    async def _extract_taste_identity(
        self,
        user_id: str,
        session_count: int,
        consultation_response_transcript: str | None = None,
    ) -> dict | None:
        """Synthesize a three-register taste identity (practical/aspirational/
        emotional) from the first three sessions.

        Fires at end of session 1-3 only; identity is a foundation artifact,
        not a rolling average. Beyond session 3, style drift is the ledger's
        job.

        When consultation_response_transcript is present (FSM first-session
        consultation gate fired and captured the user's reply), it's the
        primary source of user_phrasing with confidence 0.85. Without it,
        behavioral synthesis from distilled_sessions + heard wardrobe mentions
        (closet_items source='heard') yields confidence 0.40-0.65 depending on
        signal strength.

        Returns the written identity dict on success, None on any failure
        (graceful degradation — the prompt path handles a null identity).
        """
        # Formation is sessions 1-3. Beyond that the controller routes to the
        # REVIEW path (`_review_taste_identity`) — a different method with a
        # different prompt (classify a delta, not synthesize from scratch), so
        # `_extract_taste_identity` is never reached with count>3 in prod. The
        # upper bound is dropped (was `> 3`) as belt-and-braces per #108 so a
        # backfill or direct call isn't window-locked; the lower bound stays
        # because a count < 1 is a nonsense input (no distilled sessions yet).
        if session_count < 1:
            return None

        try:
            # Short-circuit: if session 2 and session 1 already extracted at
            # confidence >= 0.5 without a new consultation transcript, skip
            # the incremental run (plan §2.7).
            if session_count == 2 and consultation_response_transcript is None:
                existing = await asyncio.to_thread(self.db.get_taste_identity, user_id)
                if existing and float(existing.get("confidence") or 0.0) >= 0.5:
                    return existing

            # Gather behavioral signal: last 3 distilled sessions + last N
            # conversational entries.  We intentionally avoid raw_session_logs
            # (not indexed for runtime read per storage CLAUDE.md).
            distilled = await asyncio.to_thread(self._fetch_recent_distilled_for_identity, user_id)
            convo_entries = await asyncio.to_thread(self._fetch_recent_conversational_for_identity, user_id)

            prompt = _build_identity_extraction_prompt(
                distilled_rows=distilled,
                conversational_entries=convo_entries,
                consultation_transcript=consultation_response_transcript,
                session_count=session_count,
            )

            result = await self.llm_client.analyze_with_text_async(
                prompt=prompt,
                max_tokens=500,
                temperature=0.1,
                model="gpt-4o-mini",
                response_format={"type": "json_object"},
            )
            if not isinstance(result, dict):
                return None

            # Defensive unwrap: both LLM clients (openai_client, persona_client)
            # fall back to `{"response": <content>, "_finish_reason": ...}` when
            # JSON parsing fails. If we got that shape, try to parse the inner
            # string ourselves before treating the extraction as incomplete.
            result = _unwrap_llm_json_response(result)

            # Product-review v3: user_phrasing is the PRIMARY coaching
            # reference; synthesized_anchor is a one-sentence natural-language
            # summary Eura can surface; practical/aspirational/emotional are
            # internal-only labels used by Eura's reasoning but never spoken
            # to the user.
            practical = (result.get("practical") or "").strip()
            aspirational = (result.get("aspirational") or "").strip()
            emotional = (result.get("emotional") or "").strip()
            synthesized_anchor = (result.get("synthesized_anchor") or "").strip()
            phrasing = result.get("user_phrasing") or []
            if not isinstance(phrasing, list):
                phrasing = []
            phrasing = [p.strip() for p in phrasing if isinstance(p, str) and p.strip()]

            # Discard on incomplete output. synthesized_anchor is REQUIRED —
            # it's the single field the coaching prompt actually surfaces to
            # Eura, and the _CONDITIONAL_SECTIONS gate refuses to render the
            # block without it. Accepting anchor-less extractions would write
            # rows that can never be read back. Secondary content (either
            # full register model OR user_phrasing) is also required so the
            # identity isn't just a bare sentence with nothing behind it.
            has_internal_model = bool(practical and aspirational and emotional)
            if not synthesized_anchor:
                logger.info(
                    f"Taste identity extraction for {user_id[:8]} session {session_count} "
                    f"missing synthesized_anchor — discarding (nothing for the "
                    f"prompt to surface)"
                )
                return None
            if not (has_internal_model or phrasing):
                logger.info(
                    f"Taste identity extraction for {user_id[:8]} session {session_count} "
                    f"has anchor but no register model and no user_phrasing — "
                    f"discarding (anchor alone is too thin)"
                )
                return None

            # Confidence rubric (plan §2.3)
            has_consultation = bool(consultation_response_transcript and phrasing)
            strong_behavioral = (
                len(distilled) >= 3 and sum(len((r.get("preference_facts") or [])) for r in distilled) >= 3
            )
            if has_consultation:
                confidence = 0.85
            elif strong_behavioral:
                confidence = 0.65
            else:
                confidence = 0.40

            # R3 Pass D (P-D1): the brand-graph tags this identity resolves to, validated
            # code-side against the real vocabulary. Absent/unparseable -> ([], 0.0), which the
            # lane gate reads as "no resolution" and answers with the Constraint 3 fallback
            # (gender + budget + category, no lane restriction) rather than silence.
            taste_tags, tag_confidence = _clean_taste_tags(result)

            payload = {
                "practical": practical,
                "aspirational": aspirational,
                "emotional": emotional,
                "synthesized_anchor": synthesized_anchor,
                "user_phrasing": phrasing,
                "set_at_session": session_count,
                "confidence": confidence,
                "resolved_taste_tags": taste_tags,
                "tag_confidence": tag_confidence,
            }

            wrote = await asyncio.to_thread(self.db.upsert_taste_identity, user_id, payload)
            if not wrote:
                # upsert_taste_identity already logged the rowcount=0 warning;
                # return None so callers don't treat this as a successful write.
                return None
            # Invalidate the 5-min taste-context cache so Tier 1 picks up the
            # new identity on next session load.
            self._taste_context_cache = None
            logger.info(
                f"Taste identity extracted for {user_id[:8]} at session "
                f"{session_count}, confidence={confidence:.2f}, "
                f"phrasing_count={len(phrasing)}"
            )
            return payload
        except Exception as e:
            logger.warning(f"Taste identity extraction failed (non-fatal): {e}")
            return None

    def _fetch_recent_distilled_for_identity(self, user_id: str) -> list[dict]:
        """Last up-to-3 distilled sessions with identity-relevant fields.

        Note: distilled_sessions uses `distilled_at` (see migration 029),
        NOT `created_at` — double-check against migrations before renaming.

        R3 Pass D (P-D10): `taste_signals` is selected here. It was not, and it is where the
        distiller puts preference DIRECTION ("prefers clean lines and neutral palette",
        "dislikes flashy styles") plus the soft rejections it folds in as negatives. So the
        formation prompt could receive a row whose every taste-bearing field was empty while the
        row itself held five signals — measured, on a real session: `preference_facts: []`,
        `taste_signals`: five, all saying minimalist. The identity synthesized from that record
        drifted generic and the tags resolved to `casual-default`, and neither was a model
        failure: it was the only answer that record supported.

        The REVIEW reader (`_fetch_signals_since_identity_set`) has always selected this column,
        sixty lines below. Two readers of one table disagreeing about what counts as taste
        evidence is the whole defect.
        """
        try:
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT occasion, outcome, preference_facts, life_facts,
                           what_worked, taste_signals
                    FROM distilled_sessions
                    WHERE user_id = %s
                    ORDER BY distilled_at DESC
                    LIMIT 3
                    """,
                    (user_id,),
                )
                return [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            logger.warning(f"Identity distilled-session read failed: {e}")
            return []

    def _fetch_recent_conversational_for_identity(self, user_id: str) -> list[str]:
        """Last up-to-20 heard wardrobe mentions (garments the user said they own,
        in their own phrasing) as identity-synthesis signal.

        Sourced from `closet_items source='heard'` — the live store that superseded
        the retired `conversational_entries` table (PR #308 moved the heard writer
        there; migration 049 dropped the old table). The item `name` column holds the
        user's verbatim mention ("navy blazer", "those beat-up white sneakers"), which
        is exactly the "conversational wardrobe entries (user's own phrasing)" the
        identity prompt consumes. Ordered by recency (last_referenced_at, bumped on
        re-mention; created_at as the tiebreak/fallback), ACTIVE rows only.
        """
        try:
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT name FROM closet_items
                    WHERE user_id = %s AND source = 'heard'
                      AND lifecycle_state = 'ACTIVE'
                    ORDER BY COALESCE(last_referenced_at, created_at) DESC
                    LIMIT 20
                    """,
                    (user_id,),
                )
                return [r["name"] for r in cursor.fetchall() if r.get("name")]
        except Exception as e:
            logger.warning(f"Identity conversational read failed: {e}")
            return []

    # NOTE: _build_identity_extraction_prompt has been moved to module scope
    # below — it doesn't depend on instance state and is easier to test as a
    # pure function.

    # ------------------------------------------------------------------
    # Taste identity evolution v1 — the REVIEW path (#108 steps 3-5)
    # ------------------------------------------------------------------

    def _fetch_signals_since_identity_set(self, user_id: str, set_at_session: int) -> list[dict]:
        """Distilled taste signals SINCE THE IDENTITY WAS SET, GROUPED BY SESSION.

        Window = since `set_at_session` (#108 step 3, verbatim: "all taste_signals
        from sessions since set_at_session"). This is the identity's current epoch:
        set_at_session advances only when a DRIFT rewrites the anchor, so the
        window GROWS across confirm/expand reviews until a drift resets it. That
        matters — a taste drift is a slow multi-session trend, and a window bounded
        to a single cadence period (5 sessions) starves it: the driven arc showed
        a real workwear drift held as an unconfirmed experiment forever because no
        single 5-session window carried two clear sessions of it. The wider
        since-set window accumulates the trend, which is exactly what step 4's
        two-strike rule then counts. `users.last_identity_review_at` is stamped
        for observability/cadence (#108 step 6) but does NOT bound this window.

        DELIBERATELY SEPARATE from
        `services/closet/profile._read_recent_distilled_signals`, which FLATTENS
        taste_signals across sessions for the Mart feed. Two-strike counts DISTINCT
        SESSIONS, so it needs one row per session with `session_id` intact — a flat
        list makes the rule unenforceable (board #109/#110).

        OFFSET skips the `set_at_session` formation-era rows and reads the rest,
        oldest-first so the prompt reads chronologically, capped at 20. Degrades to
        [] on any error. (Scaling note: past ~20 post-epoch sessions this reads the
        OLDEST 20 rather than the most recent — fine at v1 cadence; a recency-capped
        variant is a v2 refinement.)
        """
        try:
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT session_id, distilled_at, taste_signals, preference_facts
                    FROM distilled_sessions
                    WHERE user_id = %s
                    ORDER BY distilled_at ASC
                    OFFSET %s
                    LIMIT 20
                    """,
                    (user_id, max(0, int(set_at_session or 0))),
                )
                return [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            logger.warning(f"Review signal read failed: {e}")
            return []

    def _stamp_review_time(self, user_id: str) -> None:
        """Record WHEN a review last ran (#108 step 6 — observability / a future
        signal-pressure trigger). Does NOT bound the evidence window; that is
        `set_at_session` (see _fetch_signals_since_identity_set). Best-effort."""
        try:
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET last_identity_review_at = NOW() WHERE user_id = %s",
                    (user_id,),
                )
        except Exception as e:
            logger.warning(f"Review-time stamp failed: {e}")

    async def _review_taste_identity(self, user_id: str, session_count: int) -> dict | None:
        """Re-examine a FORMED taste identity against the signals SINCE THE
        IDENTITY WAS SET (its current epoch — #108 step 3) and classify the
        change confirm / drift / expand (#108 steps 3-5).

        Fires on the cadence trigger (every 5th distilled session, dispatched
        from the final stage of `_run_session_end`). The LLM makes the JUDGEMENT call
        (confirm/drift/expand); the CODE makes the CAPABILITY call — whether the
        evidence is sufficient to actually rewrite the anchor. That split is the
        "capability is code, judgement is hers" discipline: a divergent direction
        may only overwrite the anchor when it spans >= 2 DISTINCT sessions, and
        the session cardinality is counted here against ground truth, never
        trusted to the model's self-report.

        Same graceful-degradation contract as `_extract_taste_identity`: returns
        None on any failure and never raises into the distillation chain.
        """
        try:
            existing = await asyncio.to_thread(self.db.get_taste_identity, user_id)
            existing_anchor = ((existing or {}).get("synthesized_anchor") or "").strip()
            if not existing or not existing_anchor:
                # No formed identity to review. (A seeded persona WITH a real
                # anchor now reaches here — the window gate that used to hide it
                # is gone.)
                logger.info(f"Identity review for {user_id[:8]} skipped: no formed identity")
                return None

            set_at_session = int(existing.get("set_at_session") or 0)
            signal_rows = await asyncio.to_thread(self._fetch_signals_since_identity_set, user_id, set_at_session)
            if not signal_rows:
                # No signal since the identity was set. Stamp the review clock and
                # leave identity as-is.
                await asyncio.to_thread(self._stamp_review_time, user_id)
                logger.info(f"Identity review for {user_id[:8]} at session {session_count}: no new signal")
                return existing

            prompt = _build_identity_review_prompt(existing, signal_rows)
            result = await self.llm_client.analyze_with_text_async(
                prompt=prompt,
                max_tokens=600,
                temperature=0.1,
                model="gpt-4o-mini",
                response_format={"type": "json_object"},
            )
            if not isinstance(result, dict):
                return None
            result = _unwrap_llm_json_response(result)

            change_type = (result.get("change_type") or "").strip().lower()
            if change_type not in ("confirm", "drift", "expand"):
                change_type = "confirm"
            change_summary = (result.get("change_summary") or "").strip()
            divergent_direction = (result.get("divergent_direction") or "").strip()

            # Ground-truth session cardinality: intersect the LLM's cited session
            # ids with the ids the reader ACTUALLY returned. The model never gets
            # to invent evidence — a hallucinated session id contributes nothing.
            valid_ids = {str(r.get("session_id")) for r in signal_rows if r.get("session_id")}
            evidence_ids = {str(s) for s in (result.get("evidence_session_ids") or []) if str(s) in valid_ids}

            existing_conf = float(existing.get("confidence") or 0.0)
            pending = [p for p in (existing.get("pending_experiments") or []) if isinstance(p, dict)]
            # R3 Pass D (P-D1). Re-resolved every review, so tags track taste as it evolves
            # rather than freezing at whatever session 3 happened to see. `reviewed_tags` is what
            # this review resolved; how it combines with the existing set depends on change_type
            # below, and that mirrors what each branch does to the ANCHOR — a facet added keeps
            # what was there, a direction replaced does not.
            reviewed_tags, reviewed_tag_conf = _clean_taste_tags(result)
            existing_tags = [t for t in (existing.get("resolved_taste_tags") or []) if isinstance(t, str)]

            # Base payload: existing scalars unchanged. Confirm/expand/blocked-drift
            # all keep the anchor; only an ACCEPTED drift overwrites it below.
            payload = {
                "practical": existing.get("practical"),
                "aspirational": existing.get("aspirational"),
                "emotional": existing.get("emotional"),
                "synthesized_anchor": existing.get("synthesized_anchor"),
                "user_phrasing": list(result.get("updated_phrasing") or []),
                "set_at_session": existing.get("set_at_session"),
                "confidence": existing_conf,
                "change_summary": change_summary,
                "last_reviewed_at_session": session_count,
                "pending_experiments": pending,
                # Base = unchanged, matching the anchor. Each branch below overrides as needed.
                "resolved_taste_tags": existing_tags,
                "tag_confidence": existing.get("tag_confidence") or 0.0,
            }

            # UNION for the branches that KEEP the anchor. A review that confirms or expands is
            # adding evidence to a standing identity, so a tag earned earlier is not un-earned by
            # a later session that simply did not re-evidence it — the same reasoning that makes
            # `user_phrasing` accumulate rather than replace.
            def _union_tags() -> list[str]:
                merged = list(existing_tags)
                merged += [t for t in reviewed_tags if t not in merged]
                return merged[:4]

            if change_type == "confirm":
                payload["change_type"] = "confirm"
                payload["confidence"] = min(0.95, round(existing_conf + 0.05, 4))
                payload["resolved_taste_tags"] = _union_tags()
                payload["tag_confidence"] = max(float(existing.get("tag_confidence") or 0.0), reviewed_tag_conf)
            elif change_type == "expand":
                # A new facet, not a contradiction. v1 keeps the anchor and
                # confidence; user_phrasing accumulates (upsert dedupes).
                payload["change_type"] = "expand"
                payload["resolved_taste_tags"] = _union_tags()
                payload["tag_confidence"] = max(float(existing.get("tag_confidence") or 0.0), reviewed_tag_conf)
            else:  # drift
                # TWO-STRIKE, in code. A divergence earns the anchor only when
                # it spans >= 2 distinct sessions, counting sessions recorded in
                # prior reviews (same direction) toward the tally — otherwise a
                # drift that straddles a review boundary could never accumulate.
                prior_ids = set()
                surviving_pending = []
                for p in pending:
                    if divergent_direction and _same_direction(p.get("direction"), divergent_direction):
                        prior_ids |= {str(s) for s in (p.get("session_ids") or [])}
                    else:
                        surviving_pending.append(p)
                total_ids = evidence_ids | prior_ids
                updated = result.get("updated_identity") or {}
                new_anchor = (updated.get("synthesized_anchor") or "").strip()

                if len(total_ids) >= 2 and new_anchor:
                    # ACCEPTED drift — rewrite the anchor, reset confidence to
                    # 0.7 (evidence-backed but freshly moved), clear the matched
                    # experiment record, and stamp the new identity epoch.
                    payload["synthesized_anchor"] = new_anchor
                    payload["practical"] = updated.get("practical") or existing.get("practical")
                    payload["aspirational"] = updated.get("aspirational") or existing.get("aspirational")
                    payload["emotional"] = updated.get("emotional") or existing.get("emotional")
                    payload["user_phrasing"] = list(updated.get("user_phrasing") or [])
                    payload["confidence"] = 0.7
                    payload["set_at_session"] = session_count
                    payload["change_type"] = "drift"
                    payload["pending_experiments"] = surviving_pending[:5]
                    # REPLACE, not union — the anchor was just rewritten, and carrying the old
                    # direction's tags forward would keep steering the feed at the taste the user
                    # demonstrably moved away from. Only an ACCEPTED drift does this; a blocked
                    # one falls through to the base payload and leaves the tags alone, exactly as
                    # it leaves the anchor alone.
                    if reviewed_tags:
                        payload["resolved_taste_tags"] = reviewed_tags
                        payload["tag_confidence"] = reviewed_tag_conf
                else:
                    # BLOCKED — a single-session experiment (or the model gave no
                    # replacement anchor). Record it so a recurrence at a later
                    # review can complete the second strike; do NOT touch the
                    # anchor. change_type="experiment" so the coaching prompt
                    # narrates no movement.
                    payload["change_type"] = "experiment"
                    if divergent_direction:
                        surviving_pending.append(
                            {
                                "direction": divergent_direction,
                                "session_ids": sorted(evidence_ids | prior_ids),
                                "recorded_at_session": session_count,
                            }
                        )
                    payload["pending_experiments"] = surviving_pending[:5]

            wrote = await asyncio.to_thread(self.db.upsert_taste_identity, user_id, payload, True)
            await asyncio.to_thread(self._stamp_review_time, user_id)
            if not wrote:
                return None
            self._taste_context_cache = None
            logger.info(
                f"Identity review for {user_id[:8]} at session {session_count}: "
                f"change_type={payload['change_type']}, confidence={payload['confidence']:.2f}, "
                f"evidence_sessions={len(evidence_ids)}, pending={len(payload['pending_experiments'])}"
            )
            return payload
        except Exception as e:
            logger.warning(f"Taste identity review failed (non-fatal): {e}")
            return None


def _clean_taste_tags(result: dict) -> tuple[list[str], float]:
    """Validate the model's `resolved_taste_tags` / `tag_confidence` against the real vocabulary.

    R3 Pass D (P-D1). CODE owns the vocabulary check, the model never does — the same
    ground-truth discipline `_review_taste_identity` already applies to `evidence_session_ids`,
    where a hallucinated id contributes nothing. A tag outside the graph's vocabulary cannot
    open a lane gate keyed on that vocabulary, so admitting one would store a value guaranteed
    to match nothing and read, downstream, as "this user resolved" when they did not.

    Deduped and order-stable, capped at 4. Returns ([], 0.0) for anything unparseable — an
    absent resolution, which the gate handles as the documented Constraint 3 fallback.
    """
    vocab = set(taste_direction_vocabulary())
    raw = result.get("resolved_taste_tags")
    tags: list[str] = []
    if isinstance(raw, list):
        for t in raw:
            if not isinstance(t, str):
                continue
            tag = t.strip().lower()
            if tag in vocab and tag not in tags:
                tags.append(tag)
    try:
        conf = max(0.0, min(1.0, float(result.get("tag_confidence"))))
    except (TypeError, ValueError):
        conf = 0.0
    # No surviving tags means no resolution, whatever the model claimed about its confidence.
    return (tags[:4], conf if tags else 0.0)


def _same_direction(a: str | None, b: str | None) -> bool:
    """Loose match for two divergent-direction labels across reviews. Both come
    from the LLM as short free-text ("workwear", "toward workwear / rugged"), so
    exact equality is too brittle — normalize case/space and test containment
    either way. Empty on either side is not a match."""
    if not a or not b:
        return False
    na = " ".join(str(a).lower().split())
    nb = " ".join(str(b).lower().split())
    if not na or not nb:
        return False
    return na == nb or na in nb or nb in na


def _unwrap_llm_json_response(result: dict) -> dict:
    """If `result` is the LLM-client fallback shape ({"response": "<text>",
    "_finish_reason": ...} — produced when the client couldn't parse JSON
    itself), try to parse the inner string and return it. Otherwise return
    `result` unchanged. Never raises.

    This handles the case where the LLM returned JSON text but the response
    format wasn't honored (model glitch, provider quirk, leading whitespace
    that confuses the parser). Without this unwrap, downstream field reads
    like .get("practical") return None and extraction is silently discarded
    as "incomplete."

    Note: the same failure mode affects _extract_signals_and_memories and
    other LLM-JSON callers in this codebase — apply this pattern uniformly
    in a follow-up.
    """
    if not isinstance(result, dict):
        return result
    response_str = result.get("response")
    if not isinstance(response_str, str):
        return result
    # Only attempt unwrap when the dict is the fallback shape, not a normal
    # dict that happens to contain a "response" key.
    fallback_keys = set(result.keys()) - {"_finish_reason"}
    if fallback_keys != {"response"}:
        return result
    cleaned = response_str.strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[len("```json") :].rstrip("`").strip()
    elif cleaned.startswith("```"):
        cleaned = cleaned.strip("`").strip()
    try:
        parsed = json.loads(cleaned)
    except (json.JSONDecodeError, ValueError):
        return result
    return parsed if isinstance(parsed, dict) else result


def _fmt_taste_signals(v) -> str:
    """Render `distilled_sessions.taste_signals` for a prompt, DIRECTION INTACT.

    ONE renderer, shared by the formation and review prompts (R3 Pass D, P-D10). It was nested
    inside the review builder; formation now needs the same column, and a second hand-written
    join is how the two would come to describe one column differently.

    The direction is load-bearing and dropping it INVERTS MEANING. The distiller emits
    `{"signal": ..., "direction": "positive"|"negative"}` and folds soft rejections in as
    negatives, so a naive `"; ".join(signal)` turns "dislikes flashy or try-hard styles" into
    something a model reads as a preference FOR flashy. That would be worse than the starved
    prompt this fixes. Note the two encodings coexist in real rows — "prefers no logos or loud
    colors" ships as direction=positive (a positive preference for absence) while "dislikes
    flashy" ships as negative — which is exactly why the direction is printed verbatim rather
    than interpreted here.
    """
    if not isinstance(v, list):
        return ""
    parts = []
    for s in v:
        if isinstance(s, dict):
            sig = str(s.get("signal") or "").strip()
            direction = str(s.get("direction") or "").strip()
            if sig:
                parts.append(f"{sig} ({direction})" if direction else sig)
        elif s is not None:
            parts.append(str(s))
    return "; ".join(parts)


def _build_identity_review_prompt(existing_identity: dict, signal_rows: list[dict]) -> str:
    """Compose the identity-REVIEW prompt. Pure function — unit-testable without
    any controller/LLM fixture.

    Shape (deliberately shareable with formation — board #116): "here is what we
    already know about this person + here is the new signal → what changed?". The
    formation path is slated to adopt this same accumulate-and-classify shape as a
    fast-follow, so this builder is written against a generic (current identity,
    new per-session signals) contract rather than anything review-specific.

    Signals are rendered UNDER PER-SESSION HEADINGS with the session_id visible,
    because the two-strike rule counts DISTINCT SESSIONS and the model must cite
    which sessions carry a divergence (evidence_session_ids). A flat list would
    make that uncountable.
    """

    def _fmt_facts(v) -> str:
        if isinstance(v, list):
            return "; ".join(str(x) for x in v if x is not None)
        if isinstance(v, str):
            return v
        return ""

    anchor = (existing_identity.get("synthesized_anchor") or "").strip()
    phrasing = existing_identity.get("user_phrasing") or []
    phrasing_str = "; ".join(f'"{p}"' for p in phrasing if isinstance(p, str)) or "(none captured)"

    session_blocks = []
    for r in signal_rows:
        sid = str(r.get("session_id") or "unknown")
        signals_str = _fmt_taste_signals(r.get("taste_signals")) or "(no taste signals)"
        facts_str = _fmt_facts(r.get("preference_facts")) or "(no preference facts)"
        session_blocks.append(f"Session id={sid}\n  taste_signals: {signals_str}\n  preference_facts: {facts_str}")
    signals_rendered = "\n".join(session_blocks) if session_blocks else "(no new signal)"
    signals_rendered = sanitize_for_prompt(signals_rendered, max_len=3000)

    return (
        "You are REVIEWING a user's established TASTE IDENTITY for Eura, an AI "
        "style coach, to see whether it has moved. The identity is how Eura "
        "reasons internally about this person's style — they never see the "
        "structured fields.\n\n"
        "WHAT WE ALREADY KNOW (the current identity):\n"
        f"  direction (synthesized_anchor): {anchor}\n"
        f"  in their own words (user_phrasing): {phrasing_str}\n\n"
        "NEW SIGNAL SINCE THE LAST REVIEW, grouped by the session it came from:\n"
        f"{signals_rendered}\n\n"
        "Classify how the identity has changed. Return STRICT JSON:\n"
        "{\n"
        '  "change_type":  "confirm" | "drift" | "expand",\n'
        '  "change_summary": "<one natural English sentence. For drift, phrase it '
        "as movement Eura could say out loud — e.g. 'used to lean preppy but has "
        "been gravitating toward workwear'. For confirm, why it's steady. For "
        'expand, what facet was added.>",\n'
        '  "divergent_direction": "<for drift ONLY: a short label for the new '
        'direction, e.g. \\"workwear\\" or \\"bolder color\\". Empty otherwise.>",\n'
        '  "evidence_session_ids": ["<the session ids ABOVE that show the '
        'divergence — copy them verbatim. Empty for confirm.>"],\n'
        '  "updated_phrasing": ["<0-4 NEW verbatim fragments the user said in the '
        'new signal, to accumulate. Empty if none.>"],\n'
        '  "updated_identity": {  // fill ONLY when change_type is "drift"\n'
        '     "synthesized_anchor": "<the NEW one-sentence direction>",\n'
        '     "practical": "<6-10 words, internal label>",\n'
        '     "aspirational": "<6-10 words, internal label>",\n'
        '     "emotional": "<6-10 words, internal label>",\n'
        '     "user_phrasing": ["<the user\'s own words for the new direction>"]\n'
        "  },\n"
        f"{_taste_tag_schema_lines()}"
        "}\n\n"
        "RULES:\n"
        "- confirm: the new signal is consistent with the current direction. "
        "This is the default — most reviews confirm. Do not manufacture drift.\n"
        "- drift: the new signal genuinely CONTRADICTS or supersedes the current "
        "direction (they anchored preppy, now they consistently reach for "
        "workwear). Only call drift when you can cite the specific sessions. "
        "One offhand experiment is NOT drift — that is a single session and the "
        "system will record it without rewriting anything.\n"
        "- expand: the new signal adds a NEW facet that doesn't contradict the "
        "anchor (a color preference on top of a fit preference). Anchor stays.\n"
        "- evidence_session_ids must be session ids that appear ABOVE. Do not "
        "invent ids. If you cannot cite two distinct sessions, it is not drift.\n"
        f"{_taste_tag_rules()}"
        "- resolve the tags against the identity AS IT STANDS AFTER this review — "
        "for drift that means the NEW direction, not the old one.\n"
        "- No preamble, no explanation, JSON only."
    )


def _taste_tag_schema_lines() -> str:
    """The two P-D1 output fields, appended to the JSON schema of BOTH identity prompts.

    Named the same and described the same in both places on purpose: formation and review
    write the same two keys, so a divergence in wording is a divergence in what gets stored.
    """
    vocab = ", ".join(taste_direction_vocabulary())
    return (
        '  "resolved_taste_tags": ["<0-4 tags from this EXACT list, no others: '
        f'{vocab}>"],\n'
        '  "tag_confidence":      <0.0-1.0 — how well the evidence actually supports '
        "those tags. Low is a correct answer.>\n"
    )


def _taste_tag_rules() -> str:
    """The Constraint 2 instruction: INFER the tags from signals, never from self-description.

    R3 Pass D (P-D1). The lane gate used to resolve taste by token-matching the user's
    natural-language identity against these tag words, and it returned NOTHING for anyone who
    did not happen to phrase their taste in the vocabulary — which is nearly everyone, because
    the string it reads is an LLM-written sentence, not a tag list. Resolution moves HERE, where
    the model can read what the user said, showed, saved and rejected and answer the only
    question that matters: which of these tags describe the space this person operates in.

    The question is deliberately NOT "what aesthetic is this user". Users do not name their
    aesthetic — they say they want something that looks expensive but not flashy, they show a
    camp collar and suede chelseas, they reject an H&M overshirt. That is the input.
    """
    return (
        "- resolved_taste_tags: INFER these from the evidence — what the user said, "
        "showed, saved and rejected. Do NOT look for the user naming an aesthetic; "
        "they almost never do. Ask instead: which of these tags describe the space "
        "this person operates in? Brands they like are strong evidence.\n"
        "- Use ONLY tags from the list given. Never invent one, never reword one. "
        "An empty array is correct when the evidence genuinely supports no tag — a "
        "wrong tag is worse than none.\n"
        "- tag_confidence reports how well the evidence supports the tags, NOT how "
        "confident you feel. Thin evidence means a low number, and a low number is "
        "used correctly downstream.\n"
    )


def _build_identity_extraction_prompt(
    distilled_rows: list[dict],
    conversational_entries: list[str],
    consultation_transcript: str | None,
    session_count: int,
) -> str:
    """Compose the extraction prompt. Pure function — exercised by unit tests
    without any controller/LLM fixture."""

    def _fmt_list(v):
        if isinstance(v, list):
            return "; ".join(str(x) for x in v if x is not None)
        if isinstance(v, str):
            return v
        return ""

    # R3 Pass D (P-D10): `taste_signals` is rendered LAST and on its own line, because it is the
    # densest taste evidence in the row and it was absent entirely. Direction is preserved
    # verbatim by `_fmt_taste_signals` — see that function on why dropping it inverts rejections.
    distilled_summary = (
        "\n".join(
            f"- Session {i + 1}: occasion={r.get('occasion') or 'unknown'}, "
            f"outcome={r.get('outcome') or 'unknown'}, "
            f"preferences=[{_fmt_list(r.get('preference_facts'))}], "
            f"life_context=[{_fmt_list(r.get('life_facts'))}], "
            f"what_worked=[{_fmt_list(r.get('what_worked'))}]\n"
            f"    taste_signals: {_fmt_taste_signals(r.get('taste_signals')) or '(none)'}"
            for i, r in enumerate(distilled_rows)
        )
        or "(no distilled sessions yet)"
    )
    # Sanitized like every other user-derived block in these two prompts (the review path does the
    # same to its signal rendering, and the consultation transcript is guarded below). This region
    # was unguarded while it carried only preference_facts; P-D10 widens it with `taste_signals`,
    # which is distilled from what the user SAID, so the injection surface grows with it.
    distilled_summary = sanitize_for_prompt(distilled_summary, max_len=3000)

    convo_text = (
        sanitize_for_prompt(
            "\n".join(f"- {e}" for e in conversational_entries[:20]),
            max_len=2000,
        )
        if conversational_entries
        else "(no conversational entries)"
    )

    consultation_block = ""
    if consultation_transcript:
        consultation_block = (
            "\n\nFIRST-SESSION CONSULTATION (primary source of user_phrasing):\n"
            f"Eura had a short conversation with the user about how they like "
            f"to dress (not a quiz — natural questions about what they wear "
            f"when they feel good, how they want to step it up, etc). The "
            f"user's reply, verbatim:\n"
            f'"{sanitize_for_prompt(consultation_transcript, max_len=1000)}"\n\n'
            "Prioritize extracting user_phrasing from this reply. If the user "
            "pivoted or declined, extract whatever vivid fragments you can "
            "and fall back to behavioral synthesis for the register fields."
        )

    return (
        f"You are extracting a TASTE IDENTITY for a user at the end of "
        f"their session {session_count} with Eura, an AI style coach. "
        f"The identity is how Eura reasons internally about this person's "
        f"style — the user never sees or hears the structured fields.\n\n"
        f"DISTILLED SESSION SIGNALS (last {len(distilled_rows)}):\n"
        f"{distilled_summary}\n\n"
        f"CONVERSATIONAL WARDROBE ENTRIES (user's own phrasing):\n"
        f"{convo_text}"
        f"{consultation_block}\n\n"
        "Return STRICT JSON:\n"
        "{\n"
        '  "user_phrasing":       ["<3-6 verbatim fragments the user actually '
        "said about how they like to dress, how they want to feel, or what "
        'they admire>"],\n'
        '  "synthesized_anchor":  "<one natural English sentence summarizing '
        "the direction — e.g. 'intentional simplicity — taste without "
        "announcement' or 'effortless dressed-up, never overdone'. This "
        'is what Eura references in coaching.>",\n'
        '  "practical":           "<6-10 words — internal label: what they '
        'actually wear day-to-day>",\n'
        '  "aspirational":        "<6-10 words — internal label: what '
        "they're reaching for>\",\n"
        '  "emotional":           "<6-10 words — internal label: how they '
        'want to feel in their clothes>",\n'
        f"{_taste_tag_schema_lines()}"
        "}\n\n"
        "EXTRACTION PRIORITIES (in order):\n"
        "1. user_phrasing is PRIMARY. Pull the user's actual sentences or "
        'short phrases. If they said "I want to look like I tried without '
        'trying", that exact phrase goes in — do not paraphrase, do not '
        "compress. Capture rhythm and voice. Empty array beats invented "
        "phrases.\n"
        "2. synthesized_anchor is what Eura will actually surface in the "
        "coaching prompt. One sentence, natural English, captures the "
        "direction. Derive it from user_phrasing when possible.\n"
        "3. practical / aspirational / emotional are INTERNAL labels. The "
        "user will never hear them. Treat them as Eura's private analysis — "
        "they must differ from each other and be specific, but they do not "
        "need to be user-language.\n\n"
        "RULES:\n"
        "- user_phrasing entries must be VERBATIM fragments the user said. "
        "Do not invent phrases. If the user never said anything distinctive, "
        "return [].\n"
        "- synthesized_anchor must read as natural English — not a bullet "
        "list, not an adjective triple, not a framework fill-in.\n"
        "- Keep each internal register field to one sentence, natural "
        "English, no lists.\n"
        f"{_taste_tag_rules()}"
        "- No preamble, no explanation, JSON only."
    )
