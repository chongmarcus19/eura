"""
Response combining for Mira controller.
Uses OpenAI to naturally combine multiple handler responses into coherent conversation.
"""

import logging
from typing import List, Dict, Optional
from pathlib import Path
import sys

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from services.llm import OpenAIClient

logger = logging.getLogger(__name__)

# Singleton client — avoids creating/destroying httpx connection pools per call.
# Thread-safety: safe under single-event-loop async (FastAPI/uvicorn default).
# See intent_classifier.py for rationale.
_combiner_client = None

def _get_combiner_client() -> OpenAIClient:
    global _combiner_client
    if _combiner_client is None:
        _combiner_client = OpenAIClient(model="gpt-4o-mini")
    return _combiner_client


def _close_combiner_client():
    """Shutdown hook: close the singleton's httpx connection pools."""
    global _combiner_client
    if _combiner_client is not None:
        try:
            _combiner_client.client.close()
        except Exception:
            pass
        _combiner_client = None


# Common multi-intent combos that don't need an LLM call to merge.
# Keys are sorted intent tuples; values are format strings where {0}, {1}
# correspond to the handler responses in intent order.
_COMBINATION_TEMPLATES = {
    ("add_to_closet", "rate_outfit"): "{1} And I've saved it to your closet.",
    ("add_to_closet", "analyze_outfit"): "{1} I've added it to your closet too.",
    ("generate_outfit", "schedule_outfit"): "{0} I've scheduled it for you.",
    ("rate_outfit", "suggest_improvements"): "{0} {1}",
    ("analyze_outfit", "suggest_improvements"): "{0} {1}",
    ("general_chat", "generate_outfit"): "{0}\n\nOn the outfit front — {1}",
    ("generate_outfit", "small_talk"): "{1}\n\nOn the outfit front — {0}",
}


def _try_template_combine(
    responses: List[Dict],
    intents: List[Dict],
) -> Optional[str]:
    """Return a templated combination if the intent pair has a known template."""
    if len(responses) != 2:
        return None

    intent_names = [i["intent"] for i in intents]
    key = tuple(sorted(intent_names))

    template = _COMBINATION_TEMPLATES.get(key)
    if template is None:
        return None

    # Map {0} → first intent in sorted order, {1} → second
    sorted_pairs = sorted(zip(intent_names, responses), key=lambda p: p[0])
    try:
        texts = [(pair[1] or {}).get("response") or "" for pair in sorted_pairs]
        texts = [t.strip() for t in texts]
    except (TypeError, AttributeError):
        return None  # malformed input — fall through to LLM/simple combine

    # Strip trailing period from first response if template concatenates
    if texts[0].endswith("."):
        texts[0] = texts[0][:-1]

    combined = template.format(*texts)
    logger.info(f"Template-combined intents {key}")
    return combined


async def combine_responses(
    responses: List[Dict],
    intents: List[Dict],
    original_request: str,
    conversation_history: Optional[List[Dict]] = None
) -> str:
    """
    Combine multiple handler responses into one natural, conversational reply.
    
    Uses OpenAI to create a coherent response that:
    - Flows naturally (not robotic)
    - Addresses all parts of the user's request
    - Maintains Eura's voice and personality
    - Handles contradictions gracefully
    
    Args:
        responses: List of handler results
            [
                {'response': str, 'data': dict},
                ...
            ]
        intents: List of intent data (for context)
            [
                {'intent': str, 'params': dict, 'priority': int},
                ...
            ]
        original_request: User's original input
        conversation_history: Recent exchanges (optional)
    
    Returns:
        Combined conversational response
    
    Examples:
        Input responses:
        - "I'd give this a 7/10. The colors work well."
        - "I've added it to your closet."
        
        Output:
        "I'd give this a solid 7 out of 10 - the colors really work together! 
        And I've saved it to your closet for you."
    """
    
    # Single response - no combining needed
    if len(responses) == 1:
        return responses[0]['response']
    
    logger.info(f"Combining {len(responses)} responses with OpenAI")

    # Try deterministic template first — avoids LLM call for common combos
    templated = _try_template_combine(responses, intents)
    if templated is not None:
        return templated

    # Fall back to OpenAI for natural combining
    try:
        return await _openai_combine(responses, intents, original_request, conversation_history)
    except Exception as e:
        logger.error(f"OpenAI combining failed: {e}, falling back to simple combine")
        return _simple_combine(responses)


async def _openai_combine(
    responses: List[Dict],
    intents: List[Dict],
    original_request: str,
    conversation_history: Optional[List[Dict]] = None
) -> str:
    """
    Use OpenAI to naturally combine responses.
    """
    
    # Build context for OpenAI
    responses_text = []
    for response_data, intent_data in zip(responses, intents):
        intent = intent_data['intent']
        response = response_data['response']
        responses_text.append(f"[{intent}]: {response}")
    
    # Build conversation context if provided
    context_str = ""
    if conversation_history:
        recent = conversation_history[-1:]  # Just last exchange
        if recent:
            context_str = f"\nPrevious exchange:\nUser: {recent[0]['user']}\nEura: {recent[0]['mira']}"

    from controller.eura_persona import get_combiner_voice
    system_msg = get_combiner_voice()

    prompt = f"""The user asked: "{original_request}"{context_str}

You performed multiple actions and got these results:
{chr(10).join(responses_text)}

Combine these into ONE natural message. Respond with ONLY the combined message, nothing else:"""

    try:
        client = _get_combiner_client()
        result = await client.analyze_with_text_async(
            prompt=prompt,
            max_tokens=200,
            temperature=0.7,
            system_message=system_msg,
        )
        
        combined = result.get('response', '').strip()
        
        # Fallback if OpenAI returns empty
        if not combined:
            logger.warning("OpenAI returned empty response, using simple combine")
            return _simple_combine(responses)
        
        logger.info(f"Successfully combined with OpenAI: {combined[:50]}...")
        return combined
        
    except Exception as e:
        logger.error(f"OpenAI combining error: {e}")
        raise


def _simple_combine(responses: List[Dict]) -> str:
    """
    Fallback: Simple concatenation of responses.
    Used when OpenAI combining fails.
    
    Args:
        responses: List of handler results
    
    Returns:
        Simple concatenation with proper punctuation
    """
    logger.info("Using simple response combination")
    
    texts = [r['response'].strip() for r in responses if r.get('response')]
    
    if not texts:
        return "I processed your request!"
    
    # Join with space, ensure proper punctuation
    combined = " ".join(texts)
    
    return combined
