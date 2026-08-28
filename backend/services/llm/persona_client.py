"""
PersonaClient — task-routed LLM client for coaching/persona turns.

Wraps `services.llm.model_router.get_route()` to pick provider + model per task,
and exposes the same `analyze_with_text_async()` signature as OpenAIClient so
handlers can swap `self.llm_client.analyze_with_text_async` → `self.persona_llm.analyze_with_text_async`
without touching call-site shapes.

Supported providers:
  - openai     (default)
  - mistral    (OpenAI-compatible endpoint)
  - google     (Gemini OpenAI-compat endpoint, thinking disabled by default)
  - anthropic  (native SDK, ephemeral prompt-cache on system prompt prefix)

Thinking-token handling for Gemini:
  Gemini 2.5 models burn 200-500 "thinking" tokens before emitting visible
  output — both latency and cost tax. This client injects
  `thinking_config.thinking_budget=0` on every Gemini request so max_tokens
  maps 1:1 to visible output.

Prompt caching for Anthropic:
  The coaching system prompt is ~16-22K characters. The stable prefix (the
  personality core, conditional sections, taste identity) is identical across
  turns within a session; only the SESSION CONTEXT block at the bottom varies
  per turn (transcript, items_mentioned_this_session, etc.). PersonaClient
  splits the system prompt at the "SESSION CONTEXT" boundary and applies
  cache_control: ephemeral to the stable prefix block. Turn 1 pays 1.25x input
  on the prefix (cache write); turns 2+ pay 0.10x on cache reads. ~75% input
  cost reduction across a 10-turn session.

  That stable prefix carries a SECOND breakpoint at the core/conditional
  boundary (docs/analysis/PROMPT_CACHE_THRASH.md, Option A). It is not one
  block that is either warm or cold: `build_coaching_prompt()` appends all of
  `_CORE_SECTIONS` before any conditional section, so the prefix is already
  shaped [stable core][volatile tail] — 72% / 28% by tokens. With one
  breakpoint, a section flip (camera opens, FSM leaves a coaching_ state) or a
  reworded taste anchor rewrote all ~17.9k tokens; with two, it rewrites only
  the 28% tail. Measured over a 15-session arc: 20% miss rate, $0.53 of thrash
  per arc, of which this removes ~$0.38. Nothing moves — the rendered prompt is
  byte-identical, only the marker placement changes, so recency weighting
  (which is a property of token order) is untouched.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from typing import Any

from openai import AsyncOpenAI

from services.llm.model_router import PROVIDERS, call_openai_adaptive, get_route, reasoning_tokens_from
from services.llm.model_router import provider_for_model as _provider_for_model
from services.observability import turn_record

logger = logging.getLogger(__name__)

_REQUEST_TIMEOUT = 30.0

# Marker that separates the stable system-prompt prefix from the per-turn
# SESSION CONTEXT block in build_coaching_prompt(). Used by the Anthropic
# branch to split the system prompt for prefix caching.
_SESSION_CONTEXT_MARKER = "\n\n---\n\nSESSION CONTEXT"

# Separator build_coaching_prompt() joins prompt sections with. The core/conditional
# breakpoint is derived by re-joining _CORE_SECTIONS the same way and matching that
# string against the head of the cached prefix, so this has to stay in step with
# `prompts.eura_coaching_system.build_coaching_prompt`.
_SECTION_SEPARATOR = "\n\n---\n\n"

# Label per cache_control block, keyed by how many blocks carry one. Two is the
# coaching shape (core + conditional tail); one is the fallback. Anything else gets
# positional labels — see _cache_prefix_hashes.
_CACHE_BLOCK_LABELS = {1: ("prefix",), 2: ("core", "tail")}

# Chars of sha256 kept per block on the [PIPELINE] line. 8 hex chars is plenty to
# tell "this block changed" from "it didn't" across one arc.
_PREFIX_HASH_CHARS = 8

# Last coaching LLM call, for the harness. The ONE place the system message and the user
# message are both in scope: the system prompt is captured by eura_persona.LAST_PROMPT_CAPTURE
# on the way out of get_system_prompt, but the handlers build the user message AFTERWARDS, and
# that is where FOLLOW_UP_RULE / CHOOSE_RULE / LEAD_RULE actually land. Without this the content
# that most constrains the reply is invisible to Phase 1 and Phase 2.
#
# Mirrors the LAST_PROMPT_CAPTURE discipline (controller/taste_context.py:25 cites it as the
# pattern): module global, written on the live path, read by nothing on it.
LAST_CALL_CAPTURE: dict | None = None

#: Monotonic per-call counter, stamped into every capture.
#:
#: WHY A SEQUENCE AND NOT A CLEAR. `begin_rewrite_capture` runs AFTER the coaching call — it
#: takes the model's response as its argument — and it used to null this global to stop a
#: CANNED turn (no coaching call) reporting the previous turn's numbers. Correct intent,
#: wrong mechanism: it destroyed the very call data it wanted to report, so `llm_resp_chars`
#: and `llm_finish_reason` have read None in every harness artifact since I2 shipped.
#:
#: The sequence separates the two cases without destroying either: a capture whose seq the
#: reader has not seen before is THIS turn's, and one it has already consumed is stale.
LAST_CALL_SEQ: int = 0


class PersonaClient:
    """Task-routed LLM client. One instance per task.

    Usage:
        persona = PersonaClient("persona_response")
        result = await persona.analyze_with_text_async(
            prompt="...",
            system_message="...",
            max_tokens=180,
        )
    """

    def __init__(self, task: str, model: str | None = None, provider: str | None = None):
        """task picks the route; `model` OVERRIDES it for an A/B probe (board #549).

        The route stays the source of truth for production — an override is something a caller asks
        for explicitly, per call, and never a default. When `model` is given and `provider` is not,
        the provider is inferred from the model name, so a caller says `model="gpt-5.6-terra"` and
        does not also have to know which SDK speaks to it.

        Symmetrical with call_verdict_llm's override on THE READ (#547), so both taste-bearing and
        taste-blind layers are probed the same way rather than through two different mechanisms.
        """
        self.task = task
        route = get_route(task)
        self.provider = route["provider"]
        self.model = route["model"]
        if model:
            self.model = model
            self.provider = provider or _provider_for_model(model)
        # 2026-05-26: [PIPELINE] last coaching-call latency (ms), read by
        # MiraController for the per-turn summary line. None until first call.
        self.last_call_ms: float | None = None

        provider_cfg = PROVIDERS[self.provider]
        api_key = os.getenv(provider_cfg["api_key_env"])
        if not api_key:
            raise ValueError(f"Missing {provider_cfg['api_key_env']} for provider={self.provider} task={task}")

        if self.provider == "anthropic":
            from anthropic import AsyncAnthropic  # lazy import — keeps module loadable when SDK absent

            self._client = AsyncAnthropic(api_key=api_key, timeout=_REQUEST_TIMEOUT)
        elif provider_cfg["openai_compatible"]:
            kwargs: dict[str, Any] = {"api_key": api_key, "timeout": _REQUEST_TIMEOUT}
            if provider_cfg["base_url"]:
                kwargs["base_url"] = provider_cfg["base_url"]
            self._client = AsyncOpenAI(**kwargs)
        else:
            raise NotImplementedError(
                f"PersonaClient does not support provider={self.provider} for task={task}. "
                f"Add a branch in __init__ + analyze_with_text_async."
            )

        logger.info(f"PersonaClient[{task}] → {self.provider}:{self.model}")

    def _gemini_extra_body(self) -> dict | None:
        """Disable thinking for Gemini 2.5 models — maps max_tokens 1:1 to output."""
        if self.provider != "google":
            return None
        return {"extra_body": {"google": {"thinking_config": {"thinking_budget": 0}}}}

    @staticmethod
    def _core_section_body() -> str:
        """The `_CORE_SECTIONS` half of a coaching prompt, joined exactly as the
        prompt module joins it. "" when it can't be derived.

        This is the one place `persona_client` reaches into the prompt module's
        private names. It is a deliberate trade: the alternative — having
        `build_coaching_prompt()` emit a marker constant at the boundary — is
        cleaner but edits `prompts/eura_coaching_system.py`, which is on the
        do-not-modify list because its section ORDER is load-bearing for recency
        weighting. Reading the names costs nothing at the prompt module's end;
        writing to it risks what she says.

        The coupling's failure mode is quiet, which is the real hazard: rename
        `_CORE_SECTIONS`, and this returns "" — the caller falls back to today's
        single breakpoint, no error, no test failure, cost silently back to the
        20%-miss baseline. `tests/test_persona_client_cache_split.py` is what
        makes that loud; it asserts the split actually lands, not merely that the
        code path is reachable.
        """
        try:
            from prompts.eura_coaching_system import _CORE_SECTIONS, _PROMPT_SECTIONS
        except Exception:  # pragma: no cover — import-time breakage, not a runtime path
            logger.warning("cache split: prompts.eura_coaching_system core names unavailable")
            return ""
        return _SECTION_SEPARATOR.join(_PROMPT_SECTIONS[s] for s in _CORE_SECTIONS if s in _PROMPT_SECTIONS)

    @staticmethod
    def _anthropic_system_blocks(system_message: str) -> list[dict]:
        """Split the system prompt into cached block(s) + a per-turn suffix.

        build_coaching_prompt() concatenates the stable personality content
        and a per-turn SESSION CONTEXT block separated by the marker
        "\\n\\n---\\n\\nSESSION CONTEXT". Splitting there lets us mark only
        the stable prefix as cacheable — the per-turn suffix changes every
        turn (transcript, items_mentioned_this_session, etc.) and would
        invalidate the cache if included in the cached block.

        The stable prefix is then split AGAIN at the core/conditional boundary,
        so the three blocks are [always-on core][conditional tail][per-turn].
        A conditional flip — camera opens and voice_mode drops, the FSM leaves a
        coaching_ state, the taste anchor is reworded at session end — rewrites
        the tail only; the 72% core stays warm. Both cached blocks are read
        points, and a breakpoint only caches what is ABOVE it, so the core
        breakpoint has to sit first. 2 of Anthropic's 4 breakpoints/request.

        Two fallbacks, both degrading to today's behaviour rather than to
        something worse:
        - marker absent (non-coaching system prompt) → cache the whole thing.
        - core body not a literal prefix of the stable half (a reorder, a rename,
          a substitution that landed above the boundary) → one cached block, as
          before. Never a mis-split.
        """
        if _SESSION_CONTEXT_MARKER not in system_message:
            return [
                {"type": "text", "text": system_message, "cache_control": {"type": "ephemeral"}},
            ]

        stable, volatile = system_message.split(_SESSION_CONTEXT_MARKER, 1)
        volatile_block = {"type": "text", "text": _SESSION_CONTEXT_MARKER + volatile}

        core = PersonaClient._core_section_body()
        # `len(stable) > len(core)` guards the degenerate case where nothing
        # conditional rendered: a second block would be empty, and an empty text
        # block is rejected by the API.
        if core and stable.startswith(core) and len(stable) > len(core):
            return [
                {"type": "text", "text": core, "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": stable[len(core) :], "cache_control": {"type": "ephemeral"}},
                volatile_block,
            ]

        return [
            {"type": "text", "text": stable, "cache_control": {"type": "ephemeral"}},
            volatile_block,
        ]

    @staticmethod
    def _cache_prefix_hashes(system_blocks: list[dict] | None) -> str:
        """`core:1a2b3c4d,tail:5e6f7a8b` — sha256[:8] per cache_control block.

        The instrument the analysis deferred (PROMPT_CACHE_THRASH.md §2): one
        write in the measured arc (+2,136 tok) was unattributable because no
        prefix hash was emitted anywhere. A hash that changed AND a non-zero
        cache_write on the same line says which block was rebuilt and therefore
        what moved it. With two blocks it has to be per-block — otherwise the
        second breakpoint makes the system cheaper and less debuggable at once.
        """
        if not system_blocks:
            return ""
        cached = [b for b in system_blocks if b.get("cache_control")]
        if not cached:
            return ""
        labels = _CACHE_BLOCK_LABELS.get(len(cached)) or tuple(f"b{i}" for i in range(len(cached)))
        return ",".join(
            f"{label}:{hashlib.sha256((b.get('text') or '').encode('utf-8')).hexdigest()[:_PREFIX_HASH_CHARS]}"
            for label, b in zip(labels, cached)
        )

    # 2026-05-27: Fix 14 — temperature variation. Coaching responses at 0.7
    # were nearly identical across sessions ("That's actually the sweet spot"
    # appeared verbatim three sessions in a row). The temperature sweep
    # harness (tests/test_temperature_variation.py) at 4 inputs x 6 temps x
    # 3 runs found 0.9 hits the highest variation (avg 0.64 pairwise edit
    # distance vs 0.57 at 0.7) with zero coherence issues, stable length,
    # and well inside Anthropic's safe range. Override happens here so the
    # ~10 chat_handlers callers that pass `temperature=0.7` explicitly all
    # get the bump without changing each call site. Other PersonaClient
    # tasks (intent classification doesn't route here; combiner uses its
    # own path) are unaffected.
    PERSONA_RESPONSE_TEMPERATURE: float = 0.9

    # 2026-05-27: Fix 19b — coaching response hard ceiling. Three rounds of
    # prompt-based density rules failed on knowledge-heavy turns; combining
    # the Fix 19a entry reduction (knowledge_selector default 5 → 3) with a
    # structural max_tokens cap gives Haiku no room to overshoot. Task-scoped:
    # only persona_response gets the cap, so taste extraction / distillation /
    # clarification continue with their existing larger budgets. Applied as
    # min(caller_value, ceiling) so a caller that explicitly requests LESS
    # still wins.
    #
    # 2026-05-27 Fix 21: dropped 250 → 150 — 250 tokens ≈ 900 chars never bound,
    # responses still ran 300-430 chars. 150 tokens ≈ 110 words ≈ 550 chars ≈
    # 2-3 sentences, which is the actual length we want.
    PERSONA_RESPONSE_MAX_TOKENS: int = 150

    async def analyze_with_text_async(
        self,
        prompt: str,
        max_tokens: int = 500,
        temperature: float = 0.7,
        system_message: str | None = None,
        model: str | None = None,
        response_format: dict | None = None,
        bypass_response_ceiling: bool = False,
    ) -> dict:
        """Drop-in replacement for OpenAIClient.analyze_with_text_async.

        Returns dict with `response` (text or parsed JSON keys), `_finish_reason`,
        and (Anthropic only) cache usage telemetry under `_cache`.
        """
        # 2026-05-26: [PIPELINE] Stage 7 — time the coaching LLM call. last_call_ms
        # is read back by MiraController for the per-turn summary line; the
        # stage=coaching_llm log line gives the per-call number + provider/model
        # directly (no session/user in scope here — correlate via the summary line).
        _t0 = time.monotonic()
        # Capture both messages for the harness (see LAST_CALL_CAPTURE). Read-only, guarded,
        # and first so a later raise still leaves the inputs of the failing call inspectable.
        try:
            global LAST_CALL_CAPTURE, LAST_CALL_SEQ
            LAST_CALL_SEQ += 1
            LAST_CALL_CAPTURE = {
                "seq": LAST_CALL_SEQ,
                "task": self.task,
                "system_message": system_message,
                "prompt": prompt,
            }
        except Exception:
            pass  # instrumentation must never break a coaching call
        # Fix 14 — task-scoped temperature override (see PERSONA_RESPONSE_TEMPERATURE
        # docstring above). Single source of truth; the override is invisible to
        # callers and won't drift if someone later patches a default elsewhere.
        # DEBUG-level log when the override actually changed the caller's value
        # so a future maintainer hunting for "why did temp=0.5 become 0.9" has
        # a breadcrumb.
        if self.task == "persona_response" and temperature != self.PERSONA_RESPONSE_TEMPERATURE:
            logger.debug(
                f"PersonaClient[{self.task}] temperature override: {temperature} → {self.PERSONA_RESPONSE_TEMPERATURE}"
            )
            temperature = self.PERSONA_RESPONSE_TEMPERATURE
        # Fix 19b — task-scoped max_tokens ceiling. Caps the caller's value
        # to PERSONA_RESPONSE_MAX_TOKENS via min() so a caller that
        # intentionally requests fewer tokens still wins.
        #
        # R4 Pass 3 (Problem 9): bypass_response_ceiling lets commerce product
        # narration opt out. That path already sizes its budget per requested
        # item count (180 / 320) and enforces its own density via prompt rules
        # ("keep each pick to one tight line"), so the 150 coaching ceiling was
        # silently truncating multi-item narration (e.g. 5 picks clipped to 4).
        # The flag is intent-agnostic — the caller declares its budget is
        # authoritative; this client stays ignorant of commerce/intent.
        if (
            self.task == "persona_response"
            and not bypass_response_ceiling
            and max_tokens > self.PERSONA_RESPONSE_MAX_TOKENS
        ):
            logger.debug(
                f"PersonaClient[{self.task}] max_tokens ceiling: {max_tokens} → {self.PERSONA_RESPONSE_MAX_TOKENS}"
            )
            max_tokens = self.PERSONA_RESPONSE_MAX_TOKENS

        # Per-turn record (board #127): capture the coaching prompt HERE, at the
        # last point before it goes on the wire, so the stored hash describes what
        # the model actually saw rather than what an assembler intended.
        # Provider-agnostic (outside the anthropic branch) so it survives a route
        # change. No-op when no turn is open: a pure dict write, no I/O.
        #
        # NOT scoped to task="persona_response". Every PersonaClient in the system
        # is a coaching call — `MiraController._build_persona_client` is the only
        # constructor and it is called for exactly two tasks, persona_response and
        # coaching_read. Extraction, distillation and clarification do not route
        # here at all. So a task filter buys no noise reduction and costs a blind
        # spot: a coaching_read turn would record no prompt and no LLM telemetry,
        # indistinguishable from a turn where no model ran. `task` is recorded in
        # the payload, so nothing becomes ambiguous by widening this.
        turn_record.record_prompt(system_message)

        if self.provider == "anthropic":
            kwargs: dict[str, Any] = {
                "model": model or self.model,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "messages": [{"role": "user", "content": prompt}],
            }
            system_blocks = self._anthropic_system_blocks(system_message) if system_message is not None else None
            if system_blocks is not None:
                kwargs["system"] = system_blocks
            # response_format is OpenAI-specific (e.g. {"type": "json_object"}).
            # Anthropic has no 1:1 equivalent on this client, so silently
            # falling through to plaintext parsing breaks the "drop-in
            # replacement" contract for any caller that depended on
            # structured-output guarantees. Fail loudly instead.
            if response_format:
                raise NotImplementedError(
                    f"PersonaClient[{self.task}]: response_format is not supported on the "
                    f"anthropic provider (response_format={response_format!r}). Coaching "
                    f"tasks don't use it; if a JSON-output caller is being routed here, "
                    f"either move that task to OpenAIClient or implement an Anthropic "
                    f"JSON-mode equivalent in this client."
                )
            try:
                response = await self._client.messages.create(**kwargs)
            except Exception as e:
                logger.error(f"PersonaClient[{self.task}] call failed: {type(e).__name__}: {e}")
                raise

            finish_reason = response.stop_reason
            if finish_reason == "max_tokens":
                logger.warning(
                    f"PersonaClient[{self.task}] response truncated (stop=max_tokens). "
                    f"Consider raising max_tokens (current={max_tokens})."
                )
            # Anthropic returns content as a list of typed blocks (text, tool_use, ...).
            # Coaching only emits text blocks; concatenate any present.
            content = "".join(getattr(b, "text", "") or "" for b in response.content)
            # Fix 21b — persona_response truncation cleanup. The 150-token cap
            # (PERSONA_RESPONSE_MAX_TOKENS) is binding, so when Haiku overshoots
            # 2 sentences it gets cut mid-thought. Trim to the last terminal
            # punctuation so the user sees a complete (if shorter) response
            # instead of a fragment. Only fires on actual truncation; normal
            # responses pass through untouched. Other tasks have higher caps
            # and may legitimately end without terminal punctuation.
            if finish_reason == "max_tokens" and self.task == "persona_response" and content:
                last_terminal = max(content.rfind("."), content.rfind("?"), content.rfind("!"))
                if last_terminal > 0:
                    content = content[: last_terminal + 1]

            usage = getattr(response, "usage", None)
            cache_info = (
                {
                    "cache_read": getattr(usage, "cache_read_input_tokens", 0) or 0,
                    "cache_write": getattr(usage, "cache_creation_input_tokens", 0) or 0,
                    "input": getattr(usage, "input_tokens", 0) or 0,
                    "output": getattr(usage, "output_tokens", 0) or 0,
                }
                if usage
                else None
            )

            self.last_call_ms = (time.monotonic() - _t0) * 1000
            # cache_read/cache_write were already computed above and then dropped on the floor.
            # They are the difference between a cheap turn and an expensive one: the cached prefix
            # is ~15k tokens, so a miss re-reads all of it at 1.25x write cost. Any claim about
            # prompt-cache thrash — e.g. that a mid-session section flip (voice_mode disappearing
            # when the camera opens) rebuilds the prefix — is unfalsifiable without these two.
            _cache = (
                f" | cache_read={cache_info['cache_read']} | cache_write={cache_info['cache_write']}"
                f" | input_tok={cache_info['input']}"
                if cache_info
                else ""
            )
            # Sits next to cache_write on purpose: the pair is the attribution. A
            # non-zero write with a changed hash names the block that was rebuilt;
            # a non-zero write with BOTH hashes unchanged means the cache expired
            # rather than being invalidated, which is a different fix.
            prefix_hashes = self._cache_prefix_hashes(system_blocks)
            _hashes = f" | prefix_hash={prefix_hashes}" if prefix_hashes else ""
            # I2 — the raw generation length as DATA, not only as a log line. The empty
            # spoken turns in the 2026-08-20 batch were hypothesised to be zero-length
            # generations; settling that needs resp_chars on the turn record a reviewer
            # reads, next to what the rewriter then did to it. (It was not the model.)
            try:
                if isinstance(LAST_CALL_CAPTURE, dict):
                    LAST_CALL_CAPTURE["resp_chars"] = len(content)
                    LAST_CALL_CAPTURE["finish_reason"] = finish_reason
                    # A3 (board #19). The cache pair went ONLY to `turn_record.record_llm_call`
                    # below, and the harness reads LAST_CALL_CAPTURE — so `rewrite_snapshot`
                    # forwarded a key nothing ever wrote and A3 came back n=0 on all 80 reps.
                    # That reads as a fact about caching and is a fact about plumbing.
                    #
                    # WRITTEN AT BOTH SITES, and at the same place as resp_chars, because the
                    # two sinks having different contents is what made this invisible: the
                    # numbers were demonstrably present in the logs the whole time.
                    if cache_info:
                        LAST_CALL_CAPTURE["cache_read"] = cache_info["cache_read"]
                        LAST_CALL_CAPTURE["cache_write"] = cache_info["cache_write"]
            except Exception:
                pass
            logger.info(
                f"[PIPELINE] stage=coaching_llm | task={self.task} | provider={self.provider} | "
                f"model={model or self.model} | resp_chars={len(content)} | "
                f"finish={finish_reason} | latency_ms={self.last_call_ms:.0f}{_cache}{_hashes}"
            )
            # The same numbers onto the turn record. cache_write next to the
            # per-turn prefix hash is the pair that proves or kills the mid-session
            # cache-thrash theory: a hash that changed AND a non-zero write means
            # the 15.4k-token prefix was rebuilt on that turn.
            turn_record.record_llm_call(
                {
                    "provider": self.provider,
                    "model": model or self.model,
                    "task": self.task,
                    "latency_ms": round(self.last_call_ms, 1),
                    "finish_reason": finish_reason,
                    "resp_chars": len(content),
                    **({"prefix_hash": prefix_hashes} if prefix_hashes else {}),
                    **(
                        {
                            "cache_read": cache_info["cache_read"],
                            "cache_write": cache_info["cache_write"],
                            "input_tok": cache_info["input"],
                            "output_tok": cache_info["output"],
                        }
                        if cache_info
                        else {}
                    ),
                }
            )
            return self._parse_text_or_json(content, finish_reason, cache_info)

        # OpenAI-compatible path (openai, mistral, google)
        messages = []
        if system_message is not None:
            messages.append({"role": "system", "content": system_message})
        messages.append({"role": "user", "content": prompt})

        kwargs = {
            "model": model or self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if response_format:
            kwargs["response_format"] = response_format

        extra = self._gemini_extra_body()
        if extra:
            kwargs["extra_body"] = extra

        try:
            # ADAPTIVE (#549): a model override can point this at a family that rejects
            # max_tokens / temperature / response_format. Shared with THE READ's path so both
            # answer the same complaints the same way.
            response = await call_openai_adaptive(self._client.chat.completions.create, **kwargs)
        except Exception as e:
            logger.error(f"PersonaClient[{self.task}] call failed: {type(e).__name__}: {e}")
            raise

        finish_reason = response.choices[0].finish_reason
        if finish_reason == "length":
            logger.warning(
                f"PersonaClient[{self.task}] response truncated (finish=length). "
                f"Consider raising max_tokens (current={max_tokens})."
            )
        content = response.choices[0].message.content or ""

        self.last_call_ms = (time.monotonic() - _t0) * 1000
        # I2 — the raw generation length as DATA, not only as a log line. The empty
        # spoken turns in the 2026-08-20 batch were hypothesised to be zero-length
        # generations; settling that needs resp_chars on the turn record a reviewer
        # reads, next to what the rewriter then did to it. (It was not the model.)
        try:
            if isinstance(LAST_CALL_CAPTURE, dict):
                LAST_CALL_CAPTURE["resp_chars"] = len(content)
                LAST_CALL_CAPTURE["finish_reason"] = finish_reason
                # NO CACHE KEYS HERE, and that is deliberate — see the note beside
                # `usage_info` below. This is the OpenAI branch; prompt caching is the
                # Anthropic mechanism, and absent keys are what let a reader tell "no cache on
                # this provider" from "the cache missed". Reporting 0 here would be the
                # wrong-default mistake #588 named. (My first draft wrote them here anyway,
                # from a variable defined thirty lines further down — a NameError straight into
                # the bare except above, which is the same silent-failure shape twice over.)
        except Exception:
            pass
        logger.info(
            f"[PIPELINE] stage=coaching_llm | task={self.task} | provider={self.provider} | "
            f"model={model or self.model} | resp_chars={len(content)} | "
            f"finish={finish_reason} | latency_ms={self.last_call_ms:.0f}"
        )
        # TOKEN COUNTS ON THE OPENAI-COMPATIBLE PATH — board #621/#623.
        #
        # This branch returned NO usage at all, and the consequence was measured rather than
        # theorised: THE TASTE has run on gpt-5.6-terra since the #553 flip, reads its counts out of
        # this dict, and has therefore recorded tokens_in=0, tokens_out=0 on EVERY PhaseRun since.
        # `phase_runs` is described in its own docstring as "the cost graph for free" — for one of
        # the four phases it has been a row of zeroes, and a zero reads as free rather than as
        # unmeasured. Verified live: PhaseRun(phase='fit', model='gpt-5.6-terra', tokens_in=0,
        # tokens_out=0) on a real fit call.
        #
        # THE CACHE KEYS STAY ABSENT, DELIBERATELY. Prompt caching is the anthropic branch's
        # mechanism, and the original note here is right that absent keys let a reader tell "no
        # cache on this provider" from "cache missed". Reporting cache_read=0 would be the same
        # wrong-default mistake #588 named, one layer over. So: the token counts we DO have, and no
        # invented ones.
        usage = getattr(response, "usage", None)
        usage_info = (
            {
                "input": int(getattr(usage, "prompt_tokens", 0) or 0),
                "output": int(getattr(usage, "completion_tokens", 0) or 0),
                # A reasoning model spends part of its completion thinking. On THE TASTE that share
                # is invisible without this, exactly as it was on THE READ (#621).
                "reasoning": reasoning_tokens_from(usage),
            }
            if usage is not None
            else None
        )
        turn_record.record_llm_call(
            {
                "provider": self.provider,
                "model": model or self.model,
                "task": self.task,
                "latency_ms": round(self.last_call_ms, 1),
                "finish_reason": finish_reason,
                "resp_chars": len(content),
                **({"input_tok": usage_info["input"], "output_tok": usage_info["output"]} if usage_info else {}),
                **({"reasoning_tok": usage_info["reasoning"]} if usage_info and usage_info["reasoning"] else {}),
            }
        )
        return self._parse_text_or_json(content, finish_reason, cache_info=usage_info)

    @staticmethod
    def _parse_text_or_json(
        content: str,
        finish_reason: str | None,
        cache_info: dict | None = None,
    ) -> dict:
        """Match OpenAIClient._parse_json_response shape across providers.

        Returns parsed JSON when the content is JSON (handlers using
        response_format=json_object rely on this), otherwise returns
        {"response": content}. Both forms include `_finish_reason` and,
        when present, `_cache` telemetry.
        """
        cleaned = content.strip()
        if cleaned.startswith("```json"):
            cleaned = cleaned.replace("```json", "").replace("```", "").strip()
        elif cleaned.startswith("```"):
            cleaned = cleaned.replace("```", "").strip()
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                parsed["_finish_reason"] = finish_reason
                if cache_info is not None:
                    parsed["_cache"] = cache_info
                return parsed
        except json.JSONDecodeError:
            pass
        result: dict[str, Any] = {"response": content, "_finish_reason": finish_reason}
        if cache_info is not None:
            result["_cache"] = cache_info
        return result

    async def close(self):
        """Close the underlying connection pool."""
        await self._client.close()
