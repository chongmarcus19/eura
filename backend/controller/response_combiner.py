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
    - Maintains Mira's friendly, helpful personality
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
    
    # Use OpenAI for natural combining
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
            context_str = f"\nPrevious exchange:\nUser: {recent[0]['user']}\nMira: {recent[0]['mira']}"
    
    prompt = f"""You are Mira, a friendly AI fashion stylist with a warm, encouraging personality. The user asked: "{original_request}"{context_str}

You performed multiple actions and got these results:
{chr(10).join(responses_text)}

Combine these into ONE natural, conversational response that:
1. Flows naturally like a human conversation (not robotic or formal)
2. Addresses all parts of the user's request
3. Maintains Mira's voice: helpful, encouraging, fashion-forward, friendly
4. Uses casual language ("I'd give this...", "Love this!", "Perfect!")
5. Keep it concise (2-4 sentences max)
6. If results contradict (e.g., low score but saved), acknowledge naturally

DO NOT:
- Start with "Sure!" or "Absolutely!" or "Of course!"
- Sound like a corporate chatbot
- Just concatenate the responses
- Add extra pleasantries or questions unless natural

Respond with ONLY the combined message, nothing else:"""

    try:
        client = OpenAIClient()
        result = client.analyze_with_text(
            prompt=prompt,
            max_tokens=200,
            temperature=0.7  # Higher temp = more natural/varied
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
