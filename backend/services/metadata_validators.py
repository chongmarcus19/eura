"""
Metadata Validators for Tracking Endpoints

Whitelists for JSONB metadata fields to prevent data pollution
and ensure consistent structure across tracking data.
"""

from typing import Dict, Any, Optional, Set
import logging

logger = logging.getLogger(__name__)


# Whitelisted metadata fields for each tracking type
MART_EVENT_METADATA_WHITELIST: Set[str] = {
    "price",              # Product price at time of event
    "category",           # Product category
    "position",           # Position in feed (for impression events)
    "session_duration",   # How long user has been browsing
    "view_duration_ms",   # How long user viewed product
    "scroll_position",    # Feed scroll position
    "source",             # Where product was shown (feed, search, recommendations)
    "search_query",       # If from search
    "recommendation_type" # If from recommendations
}

OUTFIT_GENERATION_METADATA_WHITELIST: Set[str] = {
    "generation_method",  # "ai" | "manual" | "shuffle"
    "constraints",        # Filters applied (weather, occasion, etc.)
    "weather",            # Weather conditions if provided
    "occasion",           # Occasion if specified
    "temperature",        # Temperature if available
    "generation_time_ms", # How long generation took
    "alternatives_count", # Number of alternatives generated
    "model_version"       # AI model version if applicable
}

GAP_RESOLUTION_METADATA_WHITELIST: Set[str] = {
    "purchase_source",    # "mart" | "external" | "gift"
    "price_paid",         # Actual purchase price
    "original_price",     # Original price if different
    "discount_pct",       # Discount percentage
    "purchase_location",  # Store/website
    "fulfillment_type",   # "online" | "in_store"
    "payment_method",     # "credit_card" | "paypal" | etc
    "recommendation_id"   # ID of recommendation that led to purchase
}

STYLE_DNA_SNAPSHOT_METADATA_WHITELIST: Set[str] = {
    "drift_breakdown",    # Drift calculation details
    "auto_generated",     # Whether snapshot was auto-created
    "items_analyzed",     # Number of items in analysis
    "trigger_reason",     # Specific reason for snapshot
    "user_notes",         # Optional user-provided context
    "significant_changes" # List of notable changes detected
}


def validate_and_filter_metadata(
    metadata: Optional[Dict[str, Any]],
    whitelist: Set[str],
    tracking_type: str
) -> Dict[str, Any]:
    """
    Validate and filter metadata against whitelist.
    
    Args:
        metadata: User-provided metadata dict
        whitelist: Set of allowed field names
        tracking_type: Type of tracking (for logging)
    
    Returns:
        Filtered metadata dict with only whitelisted fields
    """
    if not metadata:
        return {}
    
    filtered = {}
    rejected_fields = []
    
    for key, value in metadata.items():
        if key in whitelist:
            filtered[key] = value
        else:
            rejected_fields.append(key)
    
    if rejected_fields:
        logger.warning(
            f"[{tracking_type}] Rejected non-whitelisted metadata fields: {rejected_fields}"
        )
    
    return filtered


def validate_mart_event_metadata(metadata: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Validate and filter Mart event metadata"""
    return validate_and_filter_metadata(
        metadata,
        MART_EVENT_METADATA_WHITELIST,
        "MartEvent"
    )


def validate_outfit_generation_metadata(metadata: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Validate and filter outfit generation metadata"""
    return validate_and_filter_metadata(
        metadata,
        OUTFIT_GENERATION_METADATA_WHITELIST,
        "OutfitGeneration"
    )


def validate_gap_resolution_metadata(metadata: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Validate and filter gap resolution metadata"""
    return validate_and_filter_metadata(
        metadata,
        GAP_RESOLUTION_METADATA_WHITELIST,
        "GapResolution"
    )


def validate_style_dna_metadata(metadata: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Validate and filter Style DNA snapshot metadata"""
    # Style DNA snapshots are created internally, so we're more lenient
    # but still filter out unexpected fields
    return validate_and_filter_metadata(
        metadata,
        STYLE_DNA_SNAPSHOT_METADATA_WHITELIST,
        "StyleDNASnapshot"
    )
