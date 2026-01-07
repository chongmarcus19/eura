"""
Response formatting for Mira controller.
Converts method output data structures into conversational text.
"""

from typing import Dict, List, Optional


def format_rating_response(score_result: Dict) -> str:
    """
    Convert outfit rating data to conversational response.
    
    Args:
        score_result: Output from score_outfit_from_photo() or score_outfit_from_items()
            {
                'score': float,
                'reasoning': str,
                'strengths': List[str],
                'improvements': List[str]
            }
    
    Returns:
        Natural language response for TTS/chat
        
    Example:
        Input: {'score': 7, 'reasoning': 'Colors work well...', 'strengths': ['Good fit']}
        Output: "I'd give this a 7 out of 10! Colors work well... Some things I like: Good fit."
    """
    score = score_result.get('score', 0)
    reasoning = score_result.get('reasoning', '').strip()
    strengths = score_result.get('strengths', [])
    improvements = score_result.get('improvements', [])
    
    # Build response
    response = f"I'd give this outfit a {score} out of 10! "
    
    if reasoning:
        response += reasoning
    
    # Add strengths if available (max 2)
    if strengths:
        response += f" Some things I really like: {', '.join(strengths[:2])}."
    
    return response.strip()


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
        Input: {'items': [{'category': 'upper_clothes', 'semantic_data': {'semantics': {'primary_color': 'grey'}}}], 'score': 7.5}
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
        Input: ('add', True, {'category': 'upper_clothes', 'semantic_data': {'semantics': {'primary_color': 'grey'}}})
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
