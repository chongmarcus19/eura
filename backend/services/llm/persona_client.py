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
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

from openai import AsyncOpenAI

from services.llm.model_router import PROVIDERS, get_route
from services.observability import turn_record

logger = logging.getLogger(__name__)

_REQUEST_TIMEOUT = 30.0

# Marker that separates the stable system-prompt prefix from the per-turn
# SESSION CONTEXT block in build_coaching_prompt(). Used by the Anthropic
# branch to split the system prompt for prefix caching.
_SESSION_CONTEXT_MARKER = "\n\n---\n\nSESSION CONTEXT"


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

    def __init__(self, task: str):
        self.task = task
        route = get_route(task)
        self.provider = route["provider"]
        self.model = route["model"]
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
    def _anthropic_system_blocks(system_message: str) -> list[dict]:
        """Split the system prompt into a cached prefix + per-turn suffix.

        build_coaching_prompt() concatenates the stable personality content
        and a per-turn SESSION CONTEXT block separated by the marker
        "\\n\\n---\\n\\nSESSION CONTEXT". Splitting there lets us mark only
        the stable prefix as cacheable — the per-turn suffix changes every
        turn (transcript, items_mentioned_this_session, etc.) and would
        invalidate the cache if included in the cached block.

        Falls back to caching the whole prompt if the marker isn't present
        (caller used a non-coaching system prompt; cache hits are unlikely
        but we don't lose the no-cache baseline).
        """
        if _SESSION_CONTEXT_MARKER in system_message:
            stable, volatile = system_message.split(_SESSION_CONTEXT_MARKER, 1)
            return [
                {"type": "text", "text": stable, "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": _SESSION_CONTEXT_MARKER + volatile},
            ]
        return [
            {"type": "text", "text": system_message, "cache_control": {"type": "ephemeral"}},
        ]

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
            if system_message is not None:
                kwargs["system"] = self._anthropic_system_blocks(system_message)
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
            logger.info(
                f"[PIPELINE] stage=coaching_llm | task={self.task} | provider={self.provider} | "
                f"model={model or self.model} | resp_chars={len(content)} | "
                f"finish={finish_reason} | latency_ms={self.last_call_ms:.0f}{_cache}"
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
            response = await self._client.chat.completions.create(**kwargs)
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
        logger.info(
            f"[PIPELINE] stage=coaching_llm | task={self.task} | provider={self.provider} | "
            f"model={model or self.model} | resp_chars={len(content)} | "
            f"finish={finish_reason} | latency_ms={self.last_call_ms:.0f}"
        )
        # No cache telemetry on the OpenAI-compatible providers — prompt caching
        # is the anthropic branch's mechanism. Absent keys, not zeroed ones, so a
        # reader can tell "no cache on this provider" from "cache missed".
        turn_record.record_llm_call(
            {
                "provider": self.provider,
                "model": model or self.model,
                "task": self.task,
                "latency_ms": round(self.last_call_ms, 1),
                "finish_reason": finish_reason,
                "resp_chars": len(content),
            }
        )
        return self._parse_text_or_json(content, finish_reason, cache_info=None)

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
