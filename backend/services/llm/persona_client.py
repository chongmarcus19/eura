"""
PersonaClient — task-routed LLM client for coaching/persona turns.

Wraps `services.llm.model_router.get_route()` to pick provider + model per task,
and exposes the same `analyze_with_text_async()` signature as OpenAIClient so
handlers can swap `self.llm_client.analyze_with_text_async` → `self.persona_llm.analyze_with_text_async`
without touching call-site shapes.

Supported providers:
  - openai    (default)
  - mistral   (OpenAI-compatible endpoint)
  - google    (Gemini OpenAI-compat endpoint, thinking disabled by default)

Thinking-token handling for Gemini:
  Gemini 2.5 models burn 200-500 "thinking" tokens before emitting visible
  output — both latency and cost tax. This client injects
  `thinking_config.thinking_budget=0` on every Gemini request so max_tokens
  maps 1:1 to visible output.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from openai import AsyncOpenAI

from services.llm.model_router import PROVIDERS, get_route

logger = logging.getLogger(__name__)

_REQUEST_TIMEOUT = 30.0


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

        provider_cfg = PROVIDERS[self.provider]
        if not provider_cfg["openai_compatible"]:
            raise NotImplementedError(
                f"PersonaClient only supports OpenAI-compatible providers. "
                f"Got {self.provider} for task={task}."
            )

        api_key = os.getenv(provider_cfg["api_key_env"])
        if not api_key:
            raise ValueError(
                f"Missing {provider_cfg['api_key_env']} for provider={self.provider} task={task}"
            )

        kwargs: dict[str, Any] = {"api_key": api_key, "timeout": _REQUEST_TIMEOUT}
        if provider_cfg["base_url"]:
            kwargs["base_url"] = provider_cfg["base_url"]

        self._client = AsyncOpenAI(**kwargs)
        logger.info(f"PersonaClient[{task}] → {self.provider}:{self.model}")

    def _gemini_extra_body(self) -> dict | None:
        """Disable thinking for Gemini 2.5 models — maps max_tokens 1:1 to output."""
        if self.provider != "google":
            return None
        return {"extra_body": {"google": {"thinking_config": {"thinking_budget": 0}}}}

    async def analyze_with_text_async(
        self,
        prompt: str,
        max_tokens: int = 500,
        temperature: float = 0.7,
        system_message: str | None = None,
        model: str | None = None,
        response_format: dict | None = None,
    ) -> dict:
        """Drop-in replacement for OpenAIClient.analyze_with_text_async."""
        messages = []
        if system_message is not None:
            messages.append({"role": "system", "content": system_message})
        messages.append({"role": "user", "content": prompt})

        kwargs: dict[str, Any] = {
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

        # Match OpenAIClient._parse_json_response: return parsed JSON if the
        # content is JSON (handlers using response_format=json_object rely on
        # this), otherwise return {"response": content}.
        cleaned = content.strip()
        if cleaned.startswith("```json"):
            cleaned = cleaned.replace("```json", "").replace("```", "").strip()
        elif cleaned.startswith("```"):
            cleaned = cleaned.replace("```", "").strip()
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                parsed["_finish_reason"] = finish_reason
                return parsed
        except json.JSONDecodeError:
            pass
        return {"response": content, "_finish_reason": finish_reason}

    async def close(self):
        """Close the underlying connection pool."""
        await self._client.close()
