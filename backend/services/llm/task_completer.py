"""Provider-agnostic async text completion, routed by task.

One `complete(task, prompt)` that works whether the task's model_router route points
at an OpenAI-compatible provider (openai / mistral / gemini — via get_client) or at
Anthropic (Claude — via the AsyncAnthropic SDK, which get_client doesn't return).

This consolidates the bespoke per-module `_default_completer`s (brand intake,
knowledge intake) so the Anthropic-vs-OpenAI plumbing lives in exactly one place: add
a frontier task route and any caller can use it without re-implementing the SDK split.
Callers keep their injectable `completer` seam for offline tests; this is just the
default path behind it.
"""

from __future__ import annotations

import os
from typing import Any

from services.llm.model_router import get_client, get_route

_DEFAULT_MAX_TOKENS = 4000
_TIMEOUT_SEC = 60.0


async def complete(
    task: str, prompt: str, *, max_tokens: int = _DEFAULT_MAX_TOKENS, temperature: float | None = None
) -> str:
    """Run `prompt` through the model routed for `task`; return the raw text.

    Anthropic routes go through AsyncAnthropic.messages; OpenAI-compatible routes go
    through the AsyncOpenAI chat.completions client get_client returns. Raises if the
    provider API key is missing (same contract as get_client)."""
    route = get_route(task)
    provider, model = route["provider"], route["model"]

    if provider == "anthropic":
        from anthropic import AsyncAnthropic

        api_key = os.getenv("ANTHROPIC_API_KEY", "")
        if not api_key:
            raise ValueError(f"Missing ANTHROPIC_API_KEY for task={task}")
        client = AsyncAnthropic(api_key=api_key, timeout=_TIMEOUT_SEC)
        # Current Anthropic models no longer use sampling parameters, and newer
        # SDKs reject temperature/top_p/top_k at the Python method boundary.
        # Keep accepting ``temperature`` in this provider-agnostic API because
        # OpenAI-compatible routes still use it, but deliberately omit it here.
        anthropic_kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        resp = await client.messages.create(**anthropic_kwargs)
        return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")

    # OpenAI-compatible providers (openai / mistral / gemini).
    client = get_client(task)  # AsyncOpenAI, raises NotImplementedError for non-compat
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
    }
    if temperature is not None:
        kwargs["temperature"] = temperature
    resp = await client.chat.completions.create(**kwargs)
    return resp.choices[0].message.content or ""
