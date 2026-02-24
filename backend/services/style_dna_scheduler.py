"""
Style DNA Auto-Snapshot Scheduler

Background service that periodically checks if users need new Style DNA snapshots.
Uses drift detection to only snapshot when meaningful changes occur.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import List, Dict, Optional
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.triggers.cron import CronTrigger

from services.style_drift_calculator import StyleDriftCalculator
from services.storage.closet_db import ClosetDatabase


logger = logging.getLogger(__name__)


class StyleDNAScheduler:
    """Manages automatic Style DNA snapshot creation based on drift detection"""
    
    def __init__(self, db: ClosetDatabase):
        self.db = db
        self.drift_calculator = StyleDriftCalculator()
        self.scheduler = BackgroundScheduler()
        self._running = False
    
    def start(self, check_interval_hours: int = 12):
        """
        Start the scheduler.
        
        Args:
            check_interval_hours: How often to check for snapshots (default: every 12 hours)
        """
        if self._running:
            logger.warning("Style DNA scheduler already running")
            return
        
        # Schedule the check to run every X hours
        self.scheduler.add_job(
            func=self._check_all_users,
            trigger=IntervalTrigger(hours=check_interval_hours),
            id='style_dna_auto_snapshot',
            name='Check for Style DNA snapshots',
            replace_existing=True
        )
        
        self.scheduler.start()
        self._running = True
        logger.info(f"Style DNA scheduler started (checking every {check_interval_hours}h)")
    
    def stop(self):
        """Stop the scheduler"""
        if self._running:
            self.scheduler.shutdown()
            self._running = False
            logger.info("Style DNA scheduler stopped")
    
    def check_user(self, user_id: str, force: bool = False) -> Dict:
        """
        Check if a specific user needs a style DNA snapshot.
        
        Args:
            user_id: User's UUID
            force: If True, skip drift check and snapshot anyway
        
        Returns:
            Dict with result:
            {
                "snapshotted": bool,
                "reason": str,
                "drift_score": float,
                "drift_breakdown": dict,
                "snapshot_id": str (if snapshotted)
            }
        """
        try:
            # Get current wardrobe
            current_items = self.db.get_active_items(user_id)
            
            if not current_items:
                return {
                    "snapshotted": False,
                    "reason": "empty_wardrobe",
                    "drift_score": 0.0
                }
            
            # Get last snapshot
            last_snapshot = self._get_last_snapshot(user_id)
            
            # Calculate drift
            drift_score, drift_breakdown = self.drift_calculator.calculate_drift(
                current_items,
                last_snapshot
            )
            
            # Decide if snapshot needed
            last_snapshot_date = None
            if last_snapshot:
                last_snapshot_date = last_snapshot.get('snapshot_at')
            
            should_snapshot, reason = self.drift_calculator.should_snapshot(
                drift_score,
                last_snapshot_date
            )
            
            result = {
                "snapshotted": False,
                "reason": reason,
                "drift_score": drift_score,
                "drift_breakdown": drift_breakdown
            }
            
            # Create snapshot if needed (or forced)
            if force or should_snapshot:
                snapshot_id = self._create_snapshot(user_id, current_items, drift_breakdown)
                result.update({
                    "snapshotted": True,
                    "snapshot_id": snapshot_id
                })
                logger.info(
                    f"Auto-snapshot created for user {user_id[:8]}... "
                    f"(drift={drift_score:.1f}, reason={reason})"
                )
            
            return result
            
        except Exception as e:
            logger.error(f"Error checking user {user_id}: {e}", exc_info=True)
            return {
                "snapshotted": False,
                "reason": f"error: {str(e)}",
                "drift_score": 0.0
            }
    
    def _check_all_users(self):
        """Check all users who might need snapshots (runs on schedule)"""
        logger.info("Starting scheduled Style DNA snapshot check...")
        
        try:
            # Get users who have closet items
            users_to_check = self._get_active_users()
            
            snapshots_created = 0
            for user_id in users_to_check:
                result = self.check_user(user_id)
                if result["snapshotted"]:
                    snapshots_created += 1
            
            logger.info(
                f"Snapshot check complete: {snapshots_created} snapshots created "
                f"for {len(users_to_check)} users checked"
            )
            
        except Exception as e:
            logger.error(f"Error in scheduled snapshot check: {e}", exc_info=True)
    
    def _get_active_users(self) -> List[str]:
        """
        Get list of user IDs who have closet items.
        Only check users with active wardrobes.
        """
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT DISTINCT user_id
                FROM closet_items
                WHERE lifecycle_state = 'ACTIVE'
            """)
            return [row['user_id'] for row in cursor.fetchall()]
    
    def _get_last_snapshot(self, user_id: str) -> Optional[Dict]:
        """Get most recent Style DNA snapshot for user"""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT *
                FROM style_dna_snapshots
                WHERE user_id = %s
                ORDER BY snapshot_at DESC
                LIMIT 1
            """, (user_id,))
            
            result = cursor.fetchone()
            return dict(result) if result else None
    
    def _create_snapshot(
        self,
        user_id: str,
        current_items: List[Dict],
        drift_breakdown: Dict
    ) -> str:
        """
        Create a new Style DNA snapshot.
        
        Args:
            user_id: User's UUID
            current_items: Current wardrobe items
            drift_breakdown: Drift calculation details
        
        Returns:
            Snapshot ID
        """
        # Build snapshot data
        snapshot_data = self._build_snapshot_data(current_items)
        
        # For now, we'll store rich data in style_dials as JSONB
        # since the table structure uses style_dials, color_palette, colors_i_like
        style_dials_data = {
            "total_items": snapshot_data["total_items"],
            "category_distribution": snapshot_data["category_distribution"],
            "avg_formality": snapshot_data["avg_formality"],
            "drift_breakdown": drift_breakdown,
            "auto_generated": True
        }
        
        color_palette_data = {
            "color_distribution": snapshot_data["color_distribution"]
        }
        
        colors_i_like_data = {
            "top_brands": snapshot_data["top_brands"]
        }
        
        # Insert into database
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            
            # Import Json for JSONB serialization
            from psycopg2.extras import Json
            
            cursor.execute("""
                INSERT INTO style_dna_snapshots 
                (user_id, style_dials, color_palette, colors_i_like, trigger_event, items_count, outfits_created)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id
            """, (
                user_id,
                Json(style_dials_data),
                Json(color_palette_data),
                Json(colors_i_like_data),
                'weekly',  # Auto-generated snapshots use 'weekly' trigger
                len(current_items),
                0  # We don't track outfits count here
            ))
            
            snapshot_id = cursor.fetchone()['id']
            conn.commit()
            
            return snapshot_id
    
    def _build_snapshot_data(self, items: List[Dict]) -> Dict:
        """
        Build style_snapshot JSONB data from current wardrobe.
        Same format as manual snapshots.
        """
        from collections import Counter
        
        total_items = len(items)
        
        # Category distribution
        categories = Counter(item.get('category', 'unknown') for item in items)
        category_dist = {k: v / total_items for k, v in categories.items()}
        
        # Color distribution
        colors = Counter(item.get('color', 'unknown') for item in items)
        color_dist = {k: v / total_items for k, v in colors.items()}
        
        # Top brands (top 10)
        brands = [item.get('brand') for item in items if item.get('brand')]
        brand_counts = Counter(brands)
        top_brands = [brand for brand, _ in brand_counts.most_common(10)]
        
        # Average formality
        formality_scores = [
            item.get('formality', 5) 
            for item in items 
            if item.get('formality') is not None
        ]
        avg_formality = sum(formality_scores) / len(formality_scores) if formality_scores else 5.0
        
        return {
            "total_items": total_items,
            "category_distribution": category_dist,
            "color_distribution": color_dist,
            "top_brands": top_brands,
            "avg_formality": round(avg_formality, 2),
            "snapshot_date": datetime.now(timezone.utc).isoformat()
        }


# Global scheduler instance
_scheduler_instance: Optional[StyleDNAScheduler] = None


def get_scheduler(db: Optional[ClosetDatabase] = None) -> StyleDNAScheduler:
    """Get or create the global scheduler instance"""
    global _scheduler_instance
    
    if _scheduler_instance is None:
        if db is None:
            db = ClosetDatabase()
        _scheduler_instance = StyleDNAScheduler(db)
    
    return _scheduler_instance


def start_scheduler(db: Optional[ClosetDatabase] = None, check_interval_hours: int = 12):
    """Convenience function to start the scheduler"""
    scheduler = get_scheduler(db)
    scheduler.start(check_interval_hours)
    return scheduler


def stop_scheduler():
    """Convenience function to stop the scheduler"""
    global _scheduler_instance
    if _scheduler_instance:
        _scheduler_instance.stop()
        _scheduler_instance = None
