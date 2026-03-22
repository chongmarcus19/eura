"""
Response formatting for Mira controller.
Converts method output data structures into conversational text.
"""

import re
from typing import Dict, List, Optional

# Tune these thresholds without hunting through function bodies.
RAPID_FIRE_THRESHOLD = 4  # ratings in 5 min before switching to tier 1

def _pick(choices: list, seed_text: str) -> str:
    """Deterministically pick from choices using a hash of seed_text.

    Gives varied output across different ratings (different verdicts produce
    different hashes) while keeping the same rating reproducible for testing.
    """
    idx = hash(seed_text) % len(choices)
    return choices[idx]


# Rotate transition phrases to avoid every rating sounding identical.
_POSITIVE_LEADS = [
    "What's working here:",
    "The color story is strong —",
    "This lands because",
    "What I like:",
]
_NEGATIVE_LEADS = [
    "One thing I'd change:",
    "Where it loses me:",
    "The weak spot:",
    "What's holding it back:",
]
_FIX_LEADS = [
    "To level this up —",
    "Quick fix —",
    "My move here:",
    "What I'd swap:",
]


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

    # First rating of session: floor at tier 2 so the user sees Eura can reason
    if session_rating_count == 0:
        tier = max(tier, 2)

    return tier


# Phrases that unambiguously signal the model cannot assess the image at all.
# Must be multi-word or specific enough to avoid false positives.
# e.g. "static" alone matches "static photo, but outfit is clear" — bad.
# "too dark to" or "cannot analyze" only appear when assessment is impossible.
_UNRATABLE_SIGNALS = [
    "can't analyze", "cannot analyze",
    "can't assess", "cannot assess",
    "can't make out", "cannot make out",
    "can't evaluate", "cannot evaluate",
    "can't see any", "cannot see any",
    "can't determine", "cannot determine",
    "impossible to assess", "impossible to analyze",
    "impossible to determine", "impossible to evaluate",
    "nothing can be", "nothing is visible",
    "no visible clothing", "no visible outfit",
    "no clothing visible", "no outfit visible",
    "too pixelated to", "too blurry to", "too dark to",
    "too poor to", "too distorted",
    "unrecognizable", "indistinguishable",
    "not possible to assess", "not possible to analyze",
]


def _is_unratable(confidence_note: str) -> bool:
    """Return True if the confidence note signals total inability to assess.

    Uses phrase-level matching to avoid false positives from common words
    like 'entirely', 'completely', or 'static' that can appear in notes
    where the model CAN still rate (e.g. "static photo, but outfit is clear").
    """
    lower = confidence_note.lower()
    return any(signal in lower for signal in _UNRATABLE_SIGNALS)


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
    confidence_note = score_result.get('confidence_note')
    # Normalize string "null" → actual None (LLMs sometimes return the literal)
    if confidence_note and str(confidence_note).strip().lower() == "null":
        confidence_note = None

    # If the model admits total inability to assess, or gives a score of 0,
    # skip the numeric score and ask for a re-upload.
    if confidence_note and _is_unratable(confidence_note):
        return (
            "I can't make out this image well enough to give you a rating. "
            "Can you try again with better lighting or a clearer photo?"
        )
    if score == 0:
        return (
            "I can't make out this image well enough to give you a rating. "
            "Can you try again with better lighting or a clearer photo?"
        )

    # Use structured format if available (skip error paths where score == 0)
    if verdict and len(reasons) >= 2 and score > 0:
        score_word = score_to_word(score)

        # Confidence note prepended when present
        prefix = ""
        if confidence_note:
            prefix = f"{confidence_note} "

        if analysis_mode:
            # Analysis mode: conversational feedback without explicit numeric score
            if tier == 1:
                return f"{prefix}{verdict}" if prefix else verdict

            parts = [f"{prefix}{verdict}"]
        else:
            # Rating mode: include explicit score
            if tier == 1:
                return f"{prefix}I'd give this {score_word} {score:.0f} out of 10. {verdict}"

            parts = [f"{prefix}I'd give this {score_word} {score:.0f} out of 10. {verdict}"]

        pos_lead = _pick(_POSITIVE_LEADS, verdict)
        neg_lead = _pick(_NEGATIVE_LEADS, verdict + "neg")
        fix_lead = _pick(_FIX_LEADS, verdict + "fix")

        negative_count = 0
        for r in reasons[:2]:
            detail = r.get('detail', '') if isinstance(r, dict) else ''
            if detail:
                direction = r.get('direction', 'positive') if isinstance(r, dict) else 'positive'
                if direction == 'positive':
                    parts.append(f"{pos_lead} {detail}")
                else:
                    negative_count += 1
                    if negative_count == 1:
                        parts.append(f"{neg_lead} {detail}")
                    else:
                        parts.append(f"Also: {detail}")

        if tier == 3 and teaching and isinstance(teaching, dict):
            principle = teaching.get('principle', '')
            if principle:
                parts.append(f"The principle here: {principle}")

        if tier >= 2 and fix and isinstance(fix, dict):
            suggestion = fix.get('suggestion', '')
            if suggestion:
                parts.append(f"{fix_lead} {suggestion}")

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


def _get_verbosity_tier(generation_count: int) -> str:
    """Response verbosity based on fresh generation count (excludes refinements).

    Known imperfection: doesn't distinguish scenario changes from incremental
    refinements. A cleaner model would reset on occasion change. Flagged for
    2.23 refinement work — good enough for TestFlight.
    """
    if generation_count <= 1:
        return 'full'
    elif generation_count <= 3:
        return 'abbreviated'
    else:
        return 'minimal'


def format_outfit_generation_response(
    outfit_result: Dict,
    modality: str = 'text',
    generation_count: int = 1,
) -> str:
    """
    Convert outfit generation data to conversational response.
    Leads with the WHY (reasoning/strengths), not the WHAT (item list).

    Args:
        outfit_result: Output from create_outfit() — includes items, score,
            reasoning, strengths, anchor_used, auto_anchor
        modality: 'text' or 'voice' — voice caps to 1 sentence
        generation_count: Fresh generation count this session (for verbosity)

    Returns:
        Natural language response describing the outfit
    """
    items = outfit_result.get('items', [])

    if not items:
        return "I need more to work with — try adding some items to your closet first."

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

    match_quality = outfit_result.get('match_quality', 'good')
    match_notes = outfit_result.get('match_notes', [])
    verbosity = _get_verbosity_tier(generation_count)

    # Extract reasoning data (already LLM-generated by score_outfits_batch)
    reasoning = outfit_result.get('reasoning', '').strip()
    strengths = outfit_result.get('strengths', [])

    # Build the "why" line from pipeline outputs
    why_line = ''
    if reasoning:
        why_line = reasoning.rstrip('.')
    elif strengths:
        why_line = f"This works because {strengths[0].lower()}"
        if len(strengths) > 1:
            why_line += f", and {strengths[1].lower()}"

    # Voice: 1 sentence max — split on sentence boundaries (period followed by
    # space + uppercase letter) to avoid splitting on abbreviations like "U.S. based"
    if modality == 'voice' and why_line:
        _sentence_break = re.search(r'\. [A-Z]', why_line)
        if _sentence_break:
            why_line = why_line[:_sentence_break.start()]

    # Apply verbosity model
    if verbosity == 'minimal':
        response = outfit_desc + "."
    elif verbosity == 'abbreviated':
        if why_line:
            first_point = why_line.split('.')[0]
            response = f"{first_point}. {outfit_desc}."
        else:
            response = f"Here's another take: {outfit_desc}."
    else:
        # Full verbosity — first outfit in session, lead with WHY
        if match_quality == 'poor':
            if why_line:
                response = f"Your closet's a bit thin for this, but {why_line}. {outfit_desc}."
            else:
                response = f"Your closet's a bit thin for that request, but here's what I'd pull together: {outfit_desc}."
        elif match_quality == 'partial' and 'color' in match_notes:
            if why_line:
                response = f"I don't have that exact color, but {why_line}. {outfit_desc}."
            else:
                response = f"I don't have that exact color to work with, but try {outfit_desc}."
        else:
            if why_line:
                response = f"{why_line}. {outfit_desc}."
            else:
                response = f"Here's what I'd put together: {outfit_desc}."

    # Anchor naming — only on full verbosity (first outfit in session)
    if verbosity == 'full':
        anchor_data = outfit_result.get('anchor_used')
        auto_anchor = outfit_result.get('auto_anchor', False)

        if anchor_data and isinstance(anchor_data, dict):
            anchor_category = anchor_data.get('category', '')
            anchor_item_id = anchor_data.get('item_id')

            # Try to find the anchor's display name from outfit items
            anchor_name = ''
            if anchor_item_id:
                for item in items:
                    if item.get('item_id') == anchor_item_id or str(item.get('item_id', '')) == str(anchor_item_id):
                        sem = item.get('semantic_data', {})
                        anchor_name = sem.get('display_name', '').strip()
                        if not anchor_name:
                            color = sem.get('color', '')
                            base_type = sem.get('base_type', anchor_category)
                            anchor_name = f"{color} {base_type}".strip() if color else base_type
                        break
            if not anchor_name:
                anchor_name = anchor_category  # Final fallback

            if anchor_name:
                if auto_anchor:
                    anchor_reason_raw = outfit_result.get('anchor_reason', '')
                    # Map internal anchor reasons to human-readable text
                    _ANCHOR_REASON_MAP = {
                        'professional_setting': 'it sets the right tone for a professional setting',
                        'formal_occasion': 'it anchors the formality you need',
                        'evening_event': 'it sets the mood for the evening',
                        'evening_dining': 'it sets the right tone for dinner',
                    }
                    # Handle compound keys like "social_occasion:party" → "it's a great starting point for a party"
                    if ':' in anchor_reason_raw:
                        _occasion = anchor_reason_raw.split(':')[-1]
                        anchor_reason_text = f"it's a great starting point for {_occasion}"
                    else:
                        anchor_reason_text = _ANCHOR_REASON_MAP.get(
                            anchor_reason_raw,
                            'it anchors the look' if anchor_reason_raw else '',
                        )
                    if anchor_reason_text:
                        anchor_line = f" I started with the {anchor_name} — {anchor_reason_text}."
                    else:
                        anchor_line = f" I started with the {anchor_name} as the foundation."
                else:
                    anchor_line = f" You wanted to build around the {anchor_name}, so that anchors everything here."

                response = response.rstrip('.') + '.' + anchor_line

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


def format_item_info_response(item_data: Dict) -> str:
    """Convert item data to a natural-language info summary."""
    semantic = item_data.get('semantic_data', {}) or {}
    display_name = semantic.get('display_name') or item_data.get('name', 'item')

    parts = [f"Here's what I know about your {display_name}:"]
    details = []

    category = item_data.get('category', '').replace('_', ' ')
    if category:
        details.append(f"Category: {category}")

    color = item_data.get('color', '') or semantic.get('color', '')
    if color:
        details.append(f"Color: {color}")

    style = item_data.get('style', '')
    if style:
        details.append(f"Style: {style}")

    material = semantic.get('material', '')
    if material:
        details.append(f"Material: {material}")

    brand = item_data.get('brand', '')
    if brand:
        details.append(f"Brand: {brand}")

    wear_count = item_data.get('wear_count') or 0
    if wear_count > 0:
        details.append(f"Worn {wear_count} time{'s' if wear_count != 1 else ''}")

    if item_data.get('is_favorite'):
        details.append("Marked as favorite")

    if details:
        parts.append('\n'.join(f"  \u2022 {d}" for d in details))

    return '\n'.join(parts)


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
        'greeting': "Hey! I'm Eura, your personal stylist. What are we working on today?",
        'thanks': "Anytime! I'm here when you need me.",
        'goodbye': "See you! Your closet's not going anywhere.",
        'confirmation': "Got it — what's next?",
        'unknown': "I'm all about style — tell me what you're working with and I'll help."
    }
    
    return responses.get(chat_type, responses['unknown'])
