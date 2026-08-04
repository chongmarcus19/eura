"""
LLM Services for Mira
OpenAI API integration
"""

import logging

from .openai_client import CircuitOpenError, OpenAIClient, async_call_with_retry

# Model-keyed client cache: avoids re-creating clients while supporting
# different default models (e.g. gpt-4o for generation, gpt-4o-mini for rating).
# Bounded to prevent unbounded growth under unexpected model diversity.
_client_cache: dict = {}
_CLIENT_CACHE_MAX = 10


def get_openai_client(model: str = "gpt-4o", timeout: float | None = None) -> OpenAIClient:
    """Get a cached OpenAIClient for the given model (and timeout).

    timeout is IN THE CACHE KEY. Keying on model alone would hand the first caller's timeout to
    every later one -- so whichever of the reasoner or the voice path constructed the client first
    would silently set the ceiling for the other.
    """
    key = model if timeout is None else f"{model}@{timeout}"
    if key not in _client_cache:
        if len(_client_cache) >= _CLIENT_CACHE_MAX:
            oldest_key = next(iter(_client_cache))
            del _client_cache[oldest_key]
            logging.getLogger(__name__).warning(f"LLM client cache full ({_CLIENT_CACHE_MAX}), evicted '{oldest_key}'")
        _client_cache[key] = OpenAIClient(model=model, timeout=timeout)
    return _client_cache[key]


__all__ = ["CircuitOpenError", "OpenAIClient", "async_call_with_retry", "get_openai_client"]
