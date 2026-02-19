"""
AI Quality Tracking Routes

Endpoints for logging Mart interactions and outfit generations
to improve personalization and recommendation quality.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from typing import Dict, Any, Optional
from datetime import datetime, timedelta
import logging
from psycopg2.extras import Json

from api.auth import get_current_user
from models.tracking_models import (
    MartEventCreate,
    MartEventResponse,
    MartEventBatchCreate,
    MartEventBatchResponse,
    OutfitGenerationCreate,
    OutfitGenerationUpdate,
    OutfitGenerationResponse,
    MartAnalytics,
    OutfitGenerationAnalytics,
    MartEventType,
    OutfitAction,
    # Style DNA models
    StyleDNASnapshotCreate,
    StyleDNASnapshotResponse,
    StyleDNAHistory,
    StyleDNATrigger,
    StyleDNADiff,
    # Gap resolution models
    GapResolutionCreate,
    GapResolutionResponse,
    GapResolutionAnalytics,
    GapResolutionType
)
from services.storage.closet_db import ClosetDatabase
from services.metadata_validators import (
    validate_mart_event_metadata,
    validate_outfit_generation_metadata,
    validate_gap_resolution_metadata
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/tracking", tags=["AI Quality Tracking"])

# Initialize database
db = ClosetDatabase()


# ============================================================================
# Mart Event Tracking
# ============================================================================

@router.post("/mart/events", response_model=MartEventResponse)
async def log_mart_event(
    event: MartEventCreate,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Log a Mart interaction event.
    
    Tracks user interactions with product recommendations for personalization:
    - impression: Product shown to user in feed
    - card_click: User tapped product card
    - modal_open: User opened product detail modal
    - like: User liked the product
    - unlike: User unliked the product
    - buy_click: User clicked "Shop" button
    """
    user_id = current_user["user_id"]
    
    # Validate and filter metadata
    validated_metadata = validate_mart_event_metadata(event.metadata)
    
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            
            cursor.execute("""
                INSERT INTO mart_events (
                    user_id, event_type, product_id, gap_id, 
                    session_id, metadata, created_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, NOW())
                RETURNING event_id, user_id, event_type, product_id, gap_id, 
                          session_id, metadata, created_at
            """, (
                user_id,
                event.event_type.value,
                event.product_id,
                event.gap_id,
                event.session_id,
                Json(validated_metadata) if validated_metadata else None
            ))
            
            result = cursor.fetchone()
            conn.commit()
            cursor.close()
        
        logger.info(f"[Mart Event] User {user_id}: {event.event_type} on {event.product_id}")
        
        return {
            "id": str(result['event_id']),
            "user_id": str(result['user_id']),
            "event_type": result['event_type'],
            "product_id": result['product_id'],
            "gap_id": result['gap_id'],
            "session_id": result['session_id'],
            "metadata": result['metadata'] or {},
            "created_at": result['created_at']
        }
        
    except Exception as e:
        logger.error(f"Error logging mart event: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to log event: {str(e)}"
        )


@router.post("/mart/events/batch", response_model=MartEventBatchResponse)
async def log_mart_events_batch(
    batch: MartEventBatchCreate,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Log multiple Mart interaction events at once (mobile optimization).
    
    Allows clients to buffer events locally and submit in bulk to reduce
    network requests and improve performance on mobile devices.
    
    All events are inserted in a single transaction for atomicity.
    """
    user_id = current_user["user_id"]
    
    if not batch.events:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No events provided in batch"
        )
    
    if len(batch.events) > 100:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Batch size exceeds limit of 100 events"
        )
    
    try:
        event_ids = []
        
        with db.get_connection() as conn:
            cursor = conn.cursor()
            
            # Insert all events in one transaction
            for event in batch.events:
                # Validate and filter metadata for each event
                validated_metadata = validate_mart_event_metadata(event.metadata)
                
                cursor.execute("""
                    INSERT INTO mart_events (
                        user_id, event_type, product_id, gap_id, 
                        session_id, metadata, created_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, NOW())
                    RETURNING event_id
                """, (
                    user_id,
                    event.event_type.value,
                    event.product_id,
                    event.gap_id,
                    event.session_id,
                    Json(validated_metadata) if validated_metadata else None
                ))
                
                result = cursor.fetchone()
                event_ids.append(str(result['event_id']))
            
            conn.commit()
            cursor.close()
        
        logger.info(f"[Mart Batch] User {user_id}: Logged {len(batch.events)} events")
        
        return {
            "events_logged": len(batch.events),
            "event_ids": event_ids
        }
        
    except Exception as e:
        logger.error(f"Error logging mart event batch: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to log batch: {str(e)}"
        )


@router.get("/mart/analytics", response_model=MartAnalytics)
async def get_mart_analytics(
    days: int = 30,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Get Mart interaction analytics for current user.
    
    Returns funnel metrics and engagement patterns.
    """
    user_id = current_user["user_id"]
    
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            
            # Get event counts by type
            cursor.execute("""
                SELECT 
                    event_type,
                    COUNT(*) as count
                FROM mart_events
                WHERE user_id = %s 
                AND created_at >= NOW() - (INTERVAL '1 day' * %s)
                GROUP BY event_type
            """, (user_id, days))
            
            event_counts = {row['event_type']: row['count'] for row in cursor.fetchall()}
            
            total_impressions = event_counts.get('impression', 0)
            total_clicks = event_counts.get('card_click', 0)
            total_likes = event_counts.get('like', 0)
            total_buy_clicks = event_counts.get('buy_click', 0)
            
            # Calculate rates (avoid division by zero)
            ctr = (total_clicks / total_impressions * 100) if total_impressions > 0 else 0
            like_rate = (total_likes / total_clicks * 100) if total_clicks > 0 else 0
            buy_rate = (total_buy_clicks / total_clicks * 100) if total_clicks > 0 else 0
            
            # Get top products by engagement
            cursor.execute("""
                SELECT 
                    product_id,
                    COUNT(*) FILTER (WHERE event_type = 'impression') as impressions,
                    COUNT(*) FILTER (WHERE event_type = 'card_click') as clicks,
                    COUNT(*) FILTER (WHERE event_type = 'like') as likes
                FROM mart_events
                WHERE user_id = %s 
                AND created_at >= NOW() - (INTERVAL '1 day' * %s)
                GROUP BY product_id
                ORDER BY clicks DESC, likes DESC
                LIMIT 10
            """, (user_id, days))
            
            top_products = [
                {
                    "product_id": row['product_id'],
                    "impressions": row['impressions'],
                    "clicks": row['clicks'],
                    "likes": row['likes']
                }
                for row in cursor.fetchall()
            ]
            
            cursor.close()
        
        return {
            "total_impressions": total_impressions,
            "total_clicks": total_clicks,
            "total_likes": total_likes,
            "total_buy_clicks": total_buy_clicks,
            "click_through_rate": round(ctr, 2),
            "like_rate": round(like_rate, 2),
            "buy_click_rate": round(buy_rate, 2),
            "top_products": top_products
        }
        
    except Exception as e:
        logger.error(f"Error getting mart analytics: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get analytics: {str(e)}"
        )


# ============================================================================
# Outfit Generation Tracking
# ============================================================================

@router.post("/outfits/generations", response_model=OutfitGenerationResponse)
async def log_outfit_generation(
    generation: OutfitGenerationCreate,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Log when an outfit is generated and shown to user.
    
    Tracks every outfit presented (even if not saved) to learn
    which combinations resonate with users.
    """
    user_id = current_user["user_id"]
    
    # Validate and filter metadata
    validated_metadata = validate_outfit_generation_metadata(generation.outfit_metadata)
    
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            
            # user_action + saved_outfit_id can be supplied inline to make the
            # record atomic (avoids a second PATCH call from the client)
            action_value = generation.user_action.value if generation.user_action else None
            
            cursor.execute("""
                INSERT INTO outfit_generations (
                    user_id, outfit_items, generation_context,
                    outfit_metadata, shown_at,
                    user_action, action_at, saved_outfit_id
                )
                VALUES (%s, %s, %s, %s, NOW(),
                        %s, CASE WHEN %s IS NOT NULL THEN NOW() ELSE NULL END, %s)
                RETURNING id, user_id, outfit_items, generation_context,
                          outfit_metadata, shown_at, user_action,
                          action_at, saved_outfit_id
            """, (
                user_id,
                Json(generation.outfit_items),
                Json(generation.generation_context) if generation.generation_context else None,
                Json(validated_metadata) if validated_metadata else None,
                action_value,
                action_value,  # repeated for the CASE expression
                generation.saved_outfit_id,
            ))
            
            result = cursor.fetchone()
            conn.commit()
            cursor.close()
        
        logger.info(f"[Outfit Gen] User {user_id}: Generated outfit with {len(generation.outfit_items)} items")
        
        return {
            "id": str(result['id']),
            "user_id": str(result['user_id']),
            "outfit_items": result['outfit_items'] or [],
            "generation_context": result['generation_context'] or {},
            "outfit_metadata": result['outfit_metadata'] or {},
            "shown_at": result['shown_at'],
            "user_action": result['user_action'],
            "action_at": result['action_at'],
            "saved_outfit_id": str(result['saved_outfit_id']) if result['saved_outfit_id'] else None
        }
        
    except Exception as e:
        logger.error(f"Error logging outfit generation: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to log generation: {str(e)}"
        )


@router.patch("/outfits/generations/{generation_id}", response_model=OutfitGenerationResponse)
async def update_outfit_generation(
    generation_id: str,
    update: OutfitGenerationUpdate,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Update outfit generation with user action (saved/dismissed/worn).
    
    Called when user takes action on a generated outfit.
    """
    user_id = current_user["user_id"]
    
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            
            # Build update query - only update saved_outfit_id if provided
            if update.saved_outfit_id:
                cursor.execute("""
                    UPDATE outfit_generations
                    SET 
                        user_action = %s,
                        action_at = NOW(),
                        saved_outfit_id = %s
                    WHERE id = %s AND user_id = %s
                    RETURNING id, user_id, outfit_items, generation_context,
                              outfit_metadata, shown_at, user_action, 
                              action_at, saved_outfit_id
                """, (
                    update.user_action.value,
                    update.saved_outfit_id,
                    generation_id,
                    user_id
                ))
            else:
                cursor.execute("""
                    UPDATE outfit_generations
                    SET 
                        user_action = %s,
                        action_at = NOW()
                    WHERE id = %s AND user_id = %s
                    RETURNING id, user_id, outfit_items, generation_context,
                              outfit_metadata, shown_at, user_action, 
                              action_at, saved_outfit_id
                """, (
                    update.user_action.value,
                    generation_id,
                    user_id
                ))
            
            result = cursor.fetchone()
            
            if not result:
                cursor.close()
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Generation not found"
                )
            
            conn.commit()
            cursor.close()
        
        logger.info(f"[Outfit Gen] User {user_id}: {update.user_action} generation {generation_id}")
        
        return {
            "id": str(result['id']),
            "user_id": str(result['user_id']),
            "outfit_items": result['outfit_items'] or [],
            "generation_context": result['generation_context'] or {},
            "outfit_metadata": result['outfit_metadata'] or {},
            "shown_at": result['shown_at'],
            "user_action": result['user_action'],
            "action_at": result['action_at'],
            "saved_outfit_id": str(result['saved_outfit_id']) if result['saved_outfit_id'] else None
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating outfit generation: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update generation: {str(e)}"
        )


@router.post("/outfits/{outfit_id}/wear", response_model=OutfitGenerationResponse)
async def log_outfit_worn(
    outfit_id: str,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Log when user wears a generated outfit.
    
    This is the ULTIMATE quality signal - generated → saved → actually worn.
    If someone saves 10 outfits but only wears 2, the 2 they wore are ground truth.
    """
    user_id = current_user["user_id"]
    
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            
            cursor.execute("""
                UPDATE outfit_generations
                SET 
                    user_action = 'worn',
                    action_at = NOW()
                WHERE id = %s AND user_id = %s
                RETURNING id, user_id, outfit_items, generation_context,
                          outfit_metadata, shown_at, user_action, 
                          action_at, saved_outfit_id
            """, (outfit_id, user_id))
            
            result = cursor.fetchone()
            
            if not result:
                cursor.close()
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Outfit not found"
                )
            
            conn.commit()
            cursor.close()
        
        logger.info(f"[Outfit Worn] User {user_id}: Wore outfit {outfit_id} - ULTIMATE QUALITY SIGNAL!")
        
        return {
            "id": str(result['id']),
            "user_id": str(result['user_id']),
            "outfit_items": result['outfit_items'] or [],
            "generation_context": result['generation_context'] or {},
            "outfit_metadata": result['outfit_metadata'] or {},
            "shown_at": result['shown_at'],
            "user_action": result['user_action'],
            "action_at": result['action_at'],
            "saved_outfit_id": str(result['saved_outfit_id']) if result['saved_outfit_id'] else None
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error logging outfit worn: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to log wear event: {str(e)}"
        )


@router.get("/outfits/analytics", response_model=OutfitGenerationAnalytics)
async def get_outfit_generation_analytics(
    days: int = 30,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Get outfit generation analytics for current user.
    
    Returns save rates and popular item combinations.
    """
    user_id = current_user["user_id"]
    
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            
            # Get action counts
            cursor.execute("""
                SELECT 
                    user_action,
                    COUNT(*) as count
                FROM outfit_generations
                WHERE user_id = %s 
                AND shown_at >= NOW() - (INTERVAL '1 day' * %s)
                AND user_action IS NOT NULL
                GROUP BY user_action
            """, (user_id, days))
            
            action_counts = {row['user_action']: row['count'] for row in cursor.fetchall()}
            
            # Get total generated
            cursor.execute("""
                SELECT COUNT(*) as count
                FROM outfit_generations
                WHERE user_id = %s 
                AND shown_at >= NOW() - (INTERVAL '1 day' * %s)
            """, (user_id, days))
            
            total_generated = cursor.fetchone()['count']
            
            total_saved = action_counts.get('saved', 0)
            total_dismissed = action_counts.get('dismissed', 0)
            total_ignored = total_generated - total_saved - total_dismissed
            
            # Calculate rates
            save_rate = (total_saved / total_generated * 100) if total_generated > 0 else 0
            dismiss_rate = (total_dismissed / total_generated * 100) if total_generated > 0 else 0
            
            # Get popular combinations (items that appear together in saved outfits)
            cursor.execute("""
                SELECT 
                    outfit_items,
                    COUNT(*) as times_saved
                FROM outfit_generations
                WHERE user_id = %s 
                AND shown_at >= NOW() - (INTERVAL '1 day' * %s)
                AND user_action = 'saved'
                GROUP BY outfit_items
                ORDER BY times_saved DESC
                LIMIT 10
            """, (user_id, days))
            
            popular_combinations = [
                {
                    "items": row['outfit_items'],
                    "times_saved": row['times_saved']
                }
                for row in cursor.fetchall()
            ]
            
            cursor.close()
        
        return {
            "total_generated": total_generated,
            "total_saved": total_saved,
            "total_dismissed": total_dismissed,
            "total_ignored": total_ignored,
            "save_rate": round(save_rate, 2),
            "dismiss_rate": round(dismiss_rate, 2),
            "popular_combinations": popular_combinations
        }
        
    except Exception as e:
        logger.error(f"Error getting outfit analytics: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get analytics: {str(e)}"
        )


# ============================================================================
# Style DNA Snapshots (Taste Evolution Tracking)
# ============================================================================

@router.post("/style-dna/snapshots", response_model=StyleDNASnapshotResponse)
async def create_style_dna_snapshot(
    snapshot: StyleDNASnapshotCreate,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Create a snapshot of user's current style DNA.
    
    Used to track taste evolution over time for "style journey" features
    and to detect when user preferences shift.
    """
    user_id = current_user["user_id"]
    
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            
            cursor.execute("""
                INSERT INTO style_dna_snapshots (
                    user_id, style_dials, color_palette, colors_i_like,
                    trigger_event, items_count, outfits_created, notes
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, user_id, style_dials, color_palette, colors_i_like,
                          trigger_event, items_count, outfits_created, 
                          snapshot_at, notes
            """, (
                user_id,
                Json(snapshot.style_dials),
                Json(snapshot.color_palette) if snapshot.color_palette else None,
                Json(snapshot.colors_i_like) if snapshot.colors_i_like else None,
                snapshot.trigger_event.value,
                snapshot.items_count,
                snapshot.outfits_created,
                snapshot.notes
            ))
            
            result = cursor.fetchone()
            conn.commit()
            cursor.close()
        
        logger.info(f"[Style DNA] User {user_id}: Snapshot created ({snapshot.trigger_event})")
        
        return {
            "id": str(result['id']),
            "user_id": str(result['user_id']),
            "style_dials": result['style_dials'],
            "color_palette": result['color_palette'],
            "colors_i_like": result['colors_i_like'],
            "trigger_event": result['trigger_event'],
            "items_count": result['items_count'],
            "outfits_created": result['outfits_created'],
            "snapshot_at": result['snapshot_at'],
            "notes": result['notes']
        }
        
    except Exception as e:
        logger.error(f"Error creating style DNA snapshot: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create snapshot: {str(e)}"
        )


@router.get("/style-dna/history", response_model=StyleDNAHistory)
async def get_style_dna_history(
    limit: int = 50,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Get historical style DNA snapshots for current user.
    
    Returns timeline of taste evolution.
    """
    user_id = current_user["user_id"]
    
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            
            cursor.execute("""
                SELECT 
                    id, user_id, style_dials, color_palette, colors_i_like,
                    trigger_event, items_count, outfits_created, 
                    snapshot_at, notes
                FROM style_dna_snapshots
                WHERE user_id = %s
                ORDER BY snapshot_at DESC
                LIMIT %s
            """, (user_id, limit))
            
            snapshots = [
                {
                    "id": str(row['id']),
                    "user_id": str(row['user_id']),
                    "style_dials": row['style_dials'],
                    "color_palette": row['color_palette'],
                    "colors_i_like": row['colors_i_like'],
                    "trigger_event": row['trigger_event'],
                    "items_count": row['items_count'],
                    "outfits_created": row['outfits_created'],
                    "snapshot_at": row['snapshot_at'],
                    "notes": row['notes']
                }
                for row in cursor.fetchall()
            ]
            
            # Get summary stats
            cursor.execute("""
                SELECT 
                    COUNT(*) as total,
                    MIN(snapshot_at) as earliest,
                    MAX(snapshot_at) as latest
                FROM style_dna_snapshots
                WHERE user_id = %s
            """, (user_id,))
            
            stats = cursor.fetchone()
            cursor.close()
        
        return {
            "snapshots": snapshots,
            "total_count": stats['total'],
            "earliest_snapshot": stats['earliest'],
            "latest_snapshot": stats['latest']
        }
        
    except Exception as e:
        logger.error(f"Error getting style DNA history: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get history: {str(e)}"
        )


@router.get("/style-dna/diff", response_model=StyleDNADiff)
async def compare_style_dna_snapshots(
    from_snapshot_id: str,
    to_snapshot_id: str,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Compare two Style DNA snapshots to visualize taste evolution.
    
    Shows what changed between two points in time:
    - Category distribution shifts
    - Color preference changes
    - Brand discovery
    - Formality level drift
    
    Query params:
    - from_snapshot_id: Earlier snapshot UUID
    - to_snapshot_id: Later snapshot UUID
    
    Returns detailed comparison with quantified changes.
    """
    user_id = current_user["user_id"]
    
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            
            # Get both snapshots
            cursor.execute("""
                SELECT id, user_id, style_dials, color_palette, colors_i_like,
                       items_count, snapshot_at
                FROM style_dna_snapshots
                WHERE id IN (%s, %s) AND user_id = %s
                ORDER BY snapshot_at ASC
            """, (from_snapshot_id, to_snapshot_id, user_id))
            
            snapshots = cursor.fetchall()
            cursor.close()
            
            if len(snapshots) != 2:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="One or both snapshots not found"
                )
            
            from_snap = snapshots[0]
            to_snap = snapshots[1]
            
            # Extract data
            from_style_dials = from_snap['style_dials'] or {}
            to_style_dials = to_snap['style_dials'] or {}
            
            from_color_palette = from_snap['color_palette'] or {}
            to_color_palette = to_snap['color_palette'] or {}
            
            from_colors_i_like = from_snap['colors_i_like'] or {}
            to_colors_i_like = to_snap['colors_i_like'] or {}
            
            # Calculate changes
            items_change = to_snap['items_count'] - from_snap['items_count']
            items_change_pct = (items_change / from_snap['items_count'] * 100) if from_snap['items_count'] > 0 else 0
            
            # Category distribution changes
            from_categories = from_style_dials.get('category_distribution', {})
            to_categories = to_style_dials.get('category_distribution', {})
            
            category_changes = {}
            all_categories = set(from_categories.keys()) | set(to_categories.keys())
            for cat in all_categories:
                from_pct = from_categories.get(cat, 0) * 100
                to_pct = to_categories.get(cat, 0) * 100
                category_changes[cat] = {
                    "from": round(from_pct, 1),
                    "to": round(to_pct, 1),
                    "change": round(to_pct - from_pct, 1)
                }
            
            # Color distribution changes
            from_colors = from_color_palette.get('color_distribution', {})
            to_colors = to_color_palette.get('color_distribution', {})
            
            color_changes = {}
            all_colors = set(from_colors.keys()) | set(to_colors.keys())
            for color in all_colors:
                from_pct = from_colors.get(color, 0) * 100
                to_pct = to_colors.get(color, 0) * 100
                color_changes[color] = {
                    "from": round(from_pct, 1),
                    "to": round(to_pct, 1),
                    "change": round(to_pct - from_pct, 1)
                }
            
            # Brand discovery
            from_brands = set(from_colors_i_like.get('top_brands', []))
            to_brands = set(to_colors_i_like.get('top_brands', []))
            
            new_brands = list(to_brands - from_brands)
            lost_brands = list(from_brands - to_brands)
            
            # Formality shift
            from_formality = from_style_dials.get('avg_formality', 5.0)
            to_formality = to_style_dials.get('avg_formality', 5.0)
            formality_change = to_formality - from_formality
            
            # Time between snapshots
            time_diff = (to_snap['snapshot_at'] - from_snap['snapshot_at']).days
            
            return {
                "from_snapshot": {
                    "id": str(from_snap['id']),
                    "date": from_snap['snapshot_at'],
                    "items_count": from_snap['items_count']
                },
                "to_snapshot": {
                    "id": str(to_snap['id']),
                    "date": to_snap['snapshot_at'],
                    "items_count": to_snap['items_count']
                },
                "time_difference_days": time_diff,
                "wardrobe_growth": {
                    "items_added": items_change,
                    "growth_percentage": round(items_change_pct, 1)
                },
                "category_changes": category_changes,
                "color_changes": color_changes,
                "brand_changes": {
                    "new_brands": new_brands,
                    "lost_brands": lost_brands,
                    "new_brand_count": len(new_brands),
                    "lost_brand_count": len(lost_brands)
                },
                "formality_shift": {
                    "from": round(from_formality, 1),
                    "to": round(to_formality, 1),
                    "change": round(formality_change, 1),
                    "direction": "more_formal" if formality_change > 0.5 else ("more_casual" if formality_change < -0.5 else "stable")
                }
            }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error comparing style DNA snapshots: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to compare snapshots: {str(e)}"
        )


# ============================================================================
# Gap Resolution Events (Mart ROI Tracking)
# ============================================================================

@router.post("/gaps/resolutions", response_model=GapResolutionResponse)
async def log_gap_resolution(
    resolution: GapResolutionCreate,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Log when a closet gap is resolved.
    
    Measures whether recommendations actually drive purchases.
    This is the Mart's ROI metric.
    """
    user_id = current_user["user_id"]
    
    # Validate and filter metadata
    validated_metadata = validate_gap_resolution_metadata(resolution.metadata)
    
    try:
        # Calculate days to resolve if gap_identified_at provided
        days_to_resolve = None
        if resolution.gap_identified_at:
            delta = datetime.now() - resolution.gap_identified_at
            days_to_resolve = delta.days
        
        with db.get_connection() as conn:
            cursor = conn.cursor()
            
            cursor.execute("""
                INSERT INTO gap_resolution_events (
                    user_id, gap_id, gap_category, gap_context,
                    product_id, resolution_type, mart_event_id,
                    gap_identified_at, days_to_resolve, metadata
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, user_id, gap_id, gap_category, gap_context,
                          product_id, resolution_type, mart_event_id,
                          gap_identified_at, resolved_at, days_to_resolve, metadata
            """, (
                user_id,
                resolution.gap_id,
                resolution.gap_category,
                Json(resolution.gap_context) if resolution.gap_context else None,
                resolution.product_id,
                resolution.resolution_type.value,
                resolution.mart_event_id,
                resolution.gap_identified_at,
                days_to_resolve,
                Json(validated_metadata) if validated_metadata else None
            ))
            
            result = cursor.fetchone()
            conn.commit()
            cursor.close()
        
        logger.info(f"[Gap Resolution] User {user_id}: {resolution.gap_category} via {resolution.resolution_type}")
        
        return {
            "id": str(result['id']),
            "user_id": str(result['user_id']),
            "gap_id": str(result['gap_id']) if result['gap_id'] else None,
            "gap_category": result['gap_category'],
            "gap_context": result['gap_context'] or {},
            "product_id": result['product_id'],
            "resolution_type": result['resolution_type'],
            "mart_event_id": str(result['mart_event_id']) if result['mart_event_id'] else None,
            "gap_identified_at": result['gap_identified_at'],
            "resolved_at": result['resolved_at'],
            "days_to_resolve": result['days_to_resolve'],
            "metadata": result['metadata'] or {}
        }
        
    except Exception as e:
        logger.error(f"Error logging gap resolution: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to log resolution: {str(e)}"
        )


@router.get("/gaps/analytics", response_model=GapResolutionAnalytics)
async def get_gap_resolution_analytics(
    days: int = 90,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Get gap resolution analytics for current user.
    
    Returns conversion metrics and ROI data.
    """
    user_id = current_user["user_id"]
    
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            
            # Total resolutions and breakdown by type
            cursor.execute("""
                SELECT 
                    resolution_type,
                    COUNT(*) as count
                FROM gap_resolution_events
                WHERE user_id = %s 
                AND resolved_at >= NOW() - (INTERVAL '1 day' * %s)
                GROUP BY resolution_type
            """, (user_id, days))
            
            resolution_by_type = {row['resolution_type']: row['count'] for row in cursor.fetchall()}
            total_gaps_resolved = sum(resolution_by_type.values())
            
            # Average days to resolve
            cursor.execute("""
                SELECT AVG(days_to_resolve) as avg_days
                FROM gap_resolution_events
                WHERE user_id = %s 
                AND resolved_at >= NOW() - (INTERVAL '1 day' * %s)
                AND days_to_resolve IS NOT NULL
            """, (user_id, days))
            
            avg_result = cursor.fetchone()
            avg_days_to_resolve = float(avg_result['avg_days']) if avg_result['avg_days'] else 0.0
            
            # Most common gap categories
            cursor.execute("""
                SELECT 
                    gap_category,
                    COUNT(*) as count
                FROM gap_resolution_events
                WHERE user_id = %s 
                AND resolved_at >= NOW() - (INTERVAL '1 day' * %s)
                GROUP BY gap_category
                ORDER BY count DESC
                LIMIT 10
            """, (user_id, days))
            
            most_common_gaps = [
                {
                    "category": row['gap_category'],
                    "count": row['count']
                }
                for row in cursor.fetchall()
            ]
            
            # Mart conversion rate
            mart_resolutions = resolution_by_type.get('mart_purchase', 0)
            mart_conversion_rate = (mart_resolutions / total_gaps_resolved * 100) if total_gaps_resolved > 0 else 0
            
            cursor.close()
        
        return {
            "total_gaps_resolved": total_gaps_resolved,
            "resolution_by_type": resolution_by_type,
            "avg_days_to_resolve": round(avg_days_to_resolve, 1),
            "most_common_gaps": most_common_gaps,
            "mart_conversion_rate": round(mart_conversion_rate, 2)
        }
        
    except Exception as e:
        logger.error(f"Error getting gap analytics: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to get analytics: {str(e)}"
        )


# ===========================
# STYLE DNA AUTO-SNAPSHOT
# ===========================

@router.post("/style-dna/check-snapshot")
async def check_style_dna_snapshot(
    force: bool = False,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Manually trigger style DNA snapshot check for current user.
    
    Uses drift detection to determine if snapshot is needed.
    Set force=true to snapshot regardless of drift.
    
    Query params:
    - force: If true, create snapshot regardless of drift score
    
    Returns:
    {
        "snapshotted": bool,
        "reason": str,
        "drift_score": float,
        "drift_breakdown": {
            "total_drift": float,
            "category_drift": float,
            "color_drift": float,
            "brand_drift": float,
            "formality_drift": float,
            "items_added": int,
            "current_item_count": int,
            "snapshot_item_count": int
        },
        "snapshot_id": str (if snapshotted)
    }
    """
    user_id = current_user["user_id"]
    
    try:
        from services.style_dna_scheduler import get_scheduler
        
        scheduler = get_scheduler(db)
        result = scheduler.check_user(user_id, force=force)
        
        return result
        
    except Exception as e:
        logger.error(f"Error checking Style DNA snapshot: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to check snapshot: {str(e)}"
        )
