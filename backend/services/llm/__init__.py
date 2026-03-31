"""
LLM Services for Mira
OpenAI API integration
"""

import logging
from .openai_client import OpenAIClient, CircuitOpenError, async_call_with_retry

# Model-keyed client cache: avoids re-creating clients while supporting
# different default models (e.g. gpt-4o for generation, gpt-4o-mini for rating).
# Bounded to prevent unbounded growth under unexpected model diversity.
_client_cache: dict = {}
_CLIENT_CACHE_MAX = 10


def get_openai_client(model: str = "gpt-4o") -> OpenAIClient:
    """Get a cached OpenAIClient for the given model."""
    if model not in _client_cache:
        if len(_client_cache) >= _CLIENT_CACHE_MAX:
            oldest_key = next(iter(_client_cache))
            del _client_cache[oldest_key]
            logging.getLogger(__name__).warning(
                f"LLM client cache full ({_CLIENT_CACHE_MAX}), evicted '{oldest_key}'"
            )
        _client_cache[model] = OpenAIClient(model=model)
    return _client_cache[model]


__all__ = ['OpenAIClient', 'CircuitOpenError', 'async_call_with_retry', 'get_openai_client']
