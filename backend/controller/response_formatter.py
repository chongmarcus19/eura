"""
Response formatting for Mira controller.
Converts method output data structures into conversational text.
"""

from typing import Dict, List, Optional

# Tune these thresholds without hunting through function bodies.
RAPID_FIRE_THRESHOLD = 4  # ratings in 5 min before switching to tier 1


def score_to_word(score: float) -> str:
    """Map numeric score to a natural-language descriptor."""
    if score >= 8.5:
        return "a strong"
    elif score >= 7.0:
        return "a solid"
    elif score >= 5.0:
        return "an okay"
    else:
        return "a rough"


def select_reasoning_tier(
    score: float,
    recent_rating_count: int = 0,
    user_asked_why: bool = False,
    session_rating_count: int = -1,
) -> int:
    """
    Select response depth tier based on context.

    Tier 1 (quick): score >= 8.5, or rapid-fire session with score >= 5
    Tier 2 (standard): default for scores 5-8.5; rapid-fire with score < 5; first-rating floor
    Tier 3 (deep teach): score < 5 (non-rapid-fire), or user asked "why"/"explain"

    session_rating_count: total ratings this session (0 = first rating).
        -1 means unknown/not provided (no first-rating floor applied).
    """
    if user_asked_why:
        return 3
    if score >= 8.5:
        tier = 1
    elif recent_rating_count >= RAPID_FIRE_THRESHOLD:
        # Rapid-fire: tier 1 for decent outfits, tier 2 for bad ones
        # (bad outfits still deserve reasons + fix even during try-on)
        tier = 1 if score >= 5.0 else 2
    elif score < 5.0:
        tier = 3
    else:
        tier = 2

    # First rating of session: floor at tier 2 so the user sees Mira can reason
    if session_rating_count == 0:
        tier = max(tier, 2)

    return tier


def format_rating_response(score_result: Dict, tier: int = 2, analysis_mode: bool = False) -> str:
    """
    Convert outfit rating data to conversational response with tier-based depth.

    Args:
        score_result: Output from score_outfit_from_photo() or score_outfit_from_items()
        tier: Response depth (1=quick, 2=standard, 3=deep teach)
        analysis_mode: If True, omit explicit numeric score from voice output.
            Used when the user asked "what do you think?" rather than "rate my outfit".
            The score is still available in the data dict for the mobile app.

    Returns:
        Natural language response for TTS/chat
    """
    score = score_result.get('score', 0)
    verdict = score_result.get('verdict', '')
    reasons = score_result.get('reasons', [])
    teaching = score_result.get('teaching_moment')
    fix = score_result.get('fix')

    # Use structured format if available (skip error paths where score == 0)
    if verdict and len(reasons) >= 2 and score > 0:
        score_word = score_to_word(score)

        if analysis_mode:
            # Analysis mode: conversational feedback without explicit numeric score
            if tier == 1:
                return verdict

            parts = [verdict]
        else:
            # Rating mode: include explicit score
            if tier == 1:
                return f"I'd give this {score_word} {score:.0f} out of 10. {verdict}"

            parts = [f"I'd give this {score_word} {score:.0f} out of 10. {verdict}"]

        negative_count = 0
        for r in reasons[:2]:
            detail = r.get('detail', '') if isinstance(r, dict) else ''
            if detail:
                direction = r.get('direction', 'positive') if isinstance(r, dict) else 'positive'
                if direction == 'positive':
                    parts.append(f"What's working: {detail}")
                else:
                    negative_count += 1
                    if negative_count == 1:
                        parts.append(f"One thing I'd flag: {detail}")
                    else:
                        parts.append(f"Also: {detail}")

        if tier == 3 and teaching and isinstance(teaching, dict):
            principle = teaching.get('principle', '')
            if principle:
                parts.append(f"Style tip to remember: {principle}")

        if tier >= 2 and fix and isinstance(fix, dict):
            suggestion = fix.get('suggestion', '')
            if suggestion:
                parts.append(f"To take this up a notch — {suggestion}")

        return " ".join(parts)

    # Fallback: old format (backward compat)
    reasoning = score_result.get('reasoning', '').strip()
    strengths = score_result.get('strengths', [])

    if analysis_mode:
        response = ""
        if reasoning:
            response = reasoning
        elif strengths:
            response = f"Some things I really like: {', '.join(strengths[:2])}."
        else:
            response = "That outfit looks good on you!"
    else:
        response = f"I'd give this outfit a {score} out of 10! "
        if reasoning:
            response += reasoning
        if strengths:
            response += f" Some things I really like: {', '.join(strengths[:2])}."

    return response.strip()


def format_reasoning_for_api(score_result: Dict) -> Dict:
    """Return structured reasoning dict for API/mobile consumption."""
    return {
        'score': score_result.get('score', 0),
        'verdict': score_result.get('verdict', ''),
        'reasons': score_result.get('reasons', []),
        'teaching_moment': score_result.get('teaching_moment'),
        'fix': score_result.get('fix'),
        'reasoning': score_result.get('reasoning', ''),
        'strengths': score_result.get('strengths', []),
        'improvements': score_result.get('improvements', []),
    }


def format_outfit_generation_response(outfit_result: Dict) -> str:
    """
    Convert outfit generation data to conversational response.
    
    Args:
        outfit_result: Output from create_outfit()
            {
                'items': List[Dict],
                'score': float,
                'reasoning': str,
                'context': Dict
            }
    
    Returns:
        Natural language response describing the outfit
        
    Example:
        Input: {'items': [{'category': 'top', 'semantic_data': {'semantics': {'primary_color': 'grey'}}}], 'score': 7.5}
        Output: "I'd suggest a grey upper clothes. I'd rate this combination a 7.5 out of 10..."
    """
    items = outfit_result.get('items', [])
    score = outfit_result.get('score', 0)
    reasoning = outfit_result.get('reasoning', '').strip()
    
    if not items:
        return "I couldn't find any items to create an outfit. Try adding some items to your closet first!"
    
    # Build item descriptions using display_name (concise for voice)
    item_descriptions = []
    for item in items:
        semantic = item.get('semantic_data', {})
        
        # Use display_name for concise, natural conversation
        display_name = semantic.get('display_name', '').strip()
        if display_name:
            item_descriptions.append(display_name)
        else:
            # Fallback: construct from color + base_type
            color = semantic.get('color', '')
            base_type = semantic.get('base_type', '')
            if color and base_type:
                item_descriptions.append(f"{color} {base_type}")
            elif base_type:
                item_descriptions.append(base_type)
            else:
                # Last resort: use category + color
                category = item.get('category', 'item').replace('_', ' ')
                color = item.get('color', '').strip()
                if color:
                    item_descriptions.append(f"{color} {category}")
                else:
                    item_descriptions.append(category)
    
    # Combine descriptions naturally
    if len(item_descriptions) == 1:
        outfit_desc = item_descriptions[0]
    elif len(item_descriptions) == 2:
        outfit_desc = f"{item_descriptions[0]} and {item_descriptions[1]}"
    else:
        outfit_desc = ", ".join(item_descriptions[:-1]) + f", and {item_descriptions[-1]}"
    
    # Build response - add context if match quality is poor
    match_quality = outfit_result.get('match_quality', 'good')
    match_notes = outfit_result.get('match_notes', [])
    
    if match_quality == 'poor':
        response = f"I don't have many items matching that request, but I'd suggest {outfit_desc}. "
    elif match_quality == 'partial' and 'color' in match_notes:
        response = f"I don't have that exact color in your closet, but I'd suggest {outfit_desc}. "
    else:
        response = f"I'd suggest {outfit_desc}. "
    
    # Don't automatically include rating - only provide if user asks
    # if reasoning:
    #     response += reasoning
    
    return response.strip()


def format_complementary_response(suggestions_result: Dict) -> str:
    """
    Convert complementary items data to conversational response.
    
    Args:
        suggestions_result: Output from suggest_complementary_items()
            {
                'seed_item': Dict,
                'suggestions': List[Dict]
            }
    
    Returns:
        Natural language response listing suggestions
        
    Example:
        Input: {'suggestions': [{'category': 'pants', 'semantic_data': {'semantics': {'primary_color': 'black'}}}]}
        Output: "For matching items, I'd suggest these black pants..."
    """
    suggestions = suggestions_result.get('suggestions', [])
    seed_item = suggestions_result.get('seed_item')
    
    if not suggestions:
        # Get natural name for seed item (handle None case)
        if seed_item is None:
            return "I couldn't find that item in your closet. Try describing it differently!"
        seed_semantic = seed_item.get('semantic_data', {})
        seed_desc = seed_semantic.get('description', '').strip()
        if not seed_desc:
            seed_desc = seed_semantic.get('display_name') or seed_item.get('category', 'item').replace('_', ' ')
        return f"I couldn't find any items that match your {seed_desc}. Try adding more items to your closet!"
    
    # Build suggestions list using display_name (concise)
    suggestion_descriptions = []
    for item in suggestions[:3]:  # Max 3 suggestions
        semantic = item.get('semantic_data', {})
        
        # Use display_name for concise suggestions
        display_name = semantic.get('display_name', '').strip()
        if display_name:
            suggestion_descriptions.append(display_name)
        else:
            # Fallback: color + base_type
            color = semantic.get('color') or item.get('color', '')
            base_type = semantic.get('base_type', '')
            if color and base_type:
                suggestion_descriptions.append(f"{color} {base_type}")
            elif base_type:
                suggestion_descriptions.append(base_type)
            else:
                # Last resort: category + color
                category = item.get('category', 'item').replace('_', ' ')
                color_val = item.get('color', '').strip()
                if color_val:
                    suggestion_descriptions.append(f"{color_val} {category}")
                else:
                    suggestion_descriptions.append(category)
    
    # Build response
    if len(suggestion_descriptions) == 1:
        response = f"I'd suggest {suggestion_descriptions[0]}."
    elif len(suggestion_descriptions) == 2:
        response = f"I'd suggest {suggestion_descriptions[0]} or {suggestion_descriptions[1]}."
    else:
        response = f"I'd suggest {', '.join(suggestion_descriptions[:-1])}, or {suggestion_descriptions[-1]}."
    
    return response


def format_closet_action_response(action: str, success: bool, item_data: Optional[Dict] = None) -> str:
    """
    Convert closet action result to conversational response.
    
    Args:
        action: 'add' or 'remove'
        success: Whether action succeeded
        item_data: Optional item details
    
    Returns:
        Natural language confirmation or error
        
    Example:
        Input: ('add', True, {'category': 'top', 'semantic_data': {'semantics': {'primary_color': 'grey'}}})
        Output: "I've added that grey upper clothes to your closet!"
    """
    if not success:
        if action == 'add':
            return "I had trouble adding that to your closet. Can you try again?"
        else:
            return "I had trouble removing that from your closet. Can you try again?"
    
    # Success messages
    if action == 'add':
        if item_data and 'items_added' in item_data:
            # New format: multiple items
            count = item_data['items_added']
            items = item_data.get('items', [])
            
            if count == 1 and items:
                item = items[0]
                semantic = item.get('semantic_data', {})
                # Try display_name first
                item_name = semantic.get('display_name')
                if not item_name:
                    # Fallback
                    color = semantic.get('color', '')
                    base_type = semantic.get('base_type', '')
                    if color and base_type:
                        item_name = f"{color} {base_type}"
                    elif base_type:
                        item_name = base_type
                    else:
                        item_name = item.get('category', 'item').replace('_', ' ')
                return f"I've added that {item_name} to your closet!"
            elif count > 1:
                # Multiple items - show first item name
                first_item = items[0]
                first_semantic = first_item.get('semantic_data', {})
                first_name = first_semantic.get('display_name') or first_item.get('category', 'item').replace('_', ' ')
                return f"I've added {count} items to your closet, including that {first_name}!"
            else:
                return "I've added that to your closet!"
        elif item_data:
            # Single item
            semantic = item_data.get('semantic_data', {})
            item_name = semantic.get('display_name')
            if not item_name:
                color = semantic.get('color', '')
                base_type = semantic.get('base_type', '')
                if color and base_type:
                    item_name = f"{color} {base_type}"
                elif base_type:
                    item_name = base_type
                else:
                    item_name = item_data.get('category', 'item').replace('_', ' ')
            return f"I've added that {item_name} to your closet!"
        else:
            return "I've added that to your closet!"
    
    elif action == 'remove':
        if item_data:
            semantic = item_data.get('semantic_data', {})
            item_name = semantic.get('display_name') or item_data.get('category', 'item').replace('_', ' ')
            return f"I've removed that {item_name} from your closet."
        else:
            return "I've removed that from your closet."
    
    return "Done!"


def format_error_response(error_type: str, context: Optional[Dict] = None) -> str:
    """
    Convert error types to friendly user messages with actionable guidance.
    
    Args:
        error_type: Type of error
            - 'no_frame': No camera frame available
            - 'stale_frame': Frame is too old
            - 'no_items': Closet is empty
            - 'item_not_found': Referenced item not found
            - 'api_error': External API failure
            - 'unknown': Generic error
        context: Optional context for error message
    
    Returns:
        Friendly error message with guidance on how to fix
    """
    error_messages = {
        'no_frame': "I can't see you right now. Can you step in front of the camera and make sure it's turned on?",
        'stale_frame': "That image is a bit old. Can you show me your outfit again? Make sure you're in good lighting.",
        'no_items': "Your closet is empty! To get started, show me an item you're wearing or holding, and I'll add it for you.",
        'item_not_found': "I couldn't find that item in your closet. Try describing it with color and type, like 'grey hoodie' or 'black jeans'.",
        'no_seed_item': "I need to know which item you're asking about. Try saying something like 'show me pants that match my grey hoodie'.",
        'api_error': "I'm having a temporary hiccup. Can you try that again in a moment?",
        'database_error': "I'm having trouble accessing your closet right now. Please try again in a moment.",
        'cv_error': "I'm having trouble seeing the clothing clearly. Can you try:\n• Better lighting\n• Holding the item closer to the camera\n• Making sure the whole item is visible",
        'detection_failed': "I couldn't detect the clothing item. Try:\n• Better lighting (avoid shadows)\n• Hold the item flat and fully visible\n• Move closer to the camera\n• Make sure the background is clear",
        'save_failed': "I detected the items but had trouble saving them. Please try again.",
        'unknown': "Something unexpected happened. Can you try that again?"
    }
    
    message = error_messages.get(error_type, error_messages['unknown'])
    
    # Add specific context if provided
    if context and 'detail' in context:
        message += f"\n\nTechnical note: {context['detail']}"
    
    return message


def format_general_chat_response(chat_type: str) -> str:
    """
    Generate responses for general chat (greetings, thanks, etc.)
    
    Args:
        chat_type: Type of chat
            - 'greeting': Hello, hi, hey
            - 'thanks': Thank you, thanks
            - 'goodbye': Bye, see you
            - 'confirmation': Yes, okay, sure
    
    Returns:
        Friendly response
    """
    responses = {
        'greeting': "Hi! I'm Mira, your personal stylist. How can I help you today?",
        'thanks': "You're welcome! Let me know if you need anything else.",
        'goodbye': "See you later! Feel free to come back anytime for style advice.",
        'confirmation': "Great! What would you like to do?",
        'unknown': "I'm here to help with your wardrobe! What would you like to do today?"
    }
    
    return responses.get(chat_type, responses['unknown'])
