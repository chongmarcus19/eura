"""
LLM Services for Mira
OpenAI API integration
"""

from .openai_client import OpenAIClient, CircuitOpenError, async_call_with_retry

# Model-keyed client cache: avoids re-creating clients while supporting
# different default models (e.g. gpt-4o for generation, gpt-4o-mini for rating).
_client_cache: dict = {}


def get_openai_client(model: str = "gpt-4o") -> OpenAIClient:
    """Get a cached OpenAIClient for the given model."""
    if model not in _client_cache:
        _client_cache[model] = OpenAIClient(model=model)
    return _client_cache[model]


__all__ = ['OpenAIClient', 'CircuitOpenError', 'async_call_with_retry', 'get_openai_client']
