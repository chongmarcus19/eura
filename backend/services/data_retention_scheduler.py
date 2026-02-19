"""
Data Retention Policy Scheduler

Background service that periodically cleans up old tracking data to prevent
database bloat and comply with data retention policies.
"""

import logging
from datetime import datetime, timezone, timedelta
from typing import Dict, Optional
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from services.storage.closet_db import ClosetDatabase


logger = logging.getLogger(__name__)


class DataRetentionScheduler:
    """Manages automatic cleanup of old tracking data"""
    
    # Retention periods (in days)
    MART_EVENTS_RETENTION = 90        # 3 months - enough for seasonal patterns
    OUTFIT_GENERATIONS_RETENTION = 180  # 6 months - track longer-term preferences
    GAP_RESOLUTIONS_RETENTION = 365   # 1 year - ROI metrics
    STYLE_DNA_SNAPSHOTS_RETENTION = None  # Never delete - historical journey
    
    def __init__(self, db: ClosetDatabase):
        self.db = db
        self.scheduler = BackgroundScheduler()
        self._running = False
    
    def start(self, run_at_hour: int = 3):
        """
        Start the scheduler.
        
        Args:
            run_at_hour: Hour of day (0-23) to run cleanup (default: 3 AM)
        """
        if self._running:
            logger.warning("Data retention scheduler already running")
            return
        
        # Schedule daily cleanup at specified hour
        self.scheduler.add_job(
            func=self._cleanup_old_data,
            trigger=CronTrigger(hour=run_at_hour, minute=0),
            id='data_retention_cleanup',
            name='Clean up old tracking data',
            replace_existing=True
        )
        
        self.scheduler.start()
        self._running = True
        logger.info(f"Data retention scheduler started (runs daily at {run_at_hour}:00)")
    
    def stop(self):
        """Stop the scheduler"""
        if self._running:
            self.scheduler.shutdown()
            self._running = False
            logger.info("Data retention scheduler stopped")
    
    def cleanup_now(self) -> Dict[str, int]:
        """
        Manually trigger cleanup (for testing or admin use).
        
        Returns:
            Dict with counts of deleted records per table
        """
        return self._cleanup_old_data()
    
    def _cleanup_old_data(self) -> Dict[str, int]:
        """
        Delete old tracking data based on retention policies.
        
        Returns:
            Dict with counts of deleted records
        """
        logger.info("Starting data retention cleanup...")
        
        try:
            deleted_counts = {}
            
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                
                # 1. Clean up old Mart events (90 days)
                if self.MART_EVENTS_RETENTION:
                    cutoff_date = datetime.now(timezone.utc) - timedelta(days=self.MART_EVENTS_RETENTION)
                    
                    cursor.execute("""
                        DELETE FROM mart_events
                        WHERE created_at < %s
                    """, (cutoff_date,))
                    
                    deleted_counts['mart_events'] = cursor.rowcount
                    logger.info(f"Deleted {cursor.rowcount} old mart_events (older than {self.MART_EVENTS_RETENTION} days)")
                
                # 2. Clean up old outfit generations (180 days)
                if self.OUTFIT_GENERATIONS_RETENTION:
                    cutoff_date = datetime.now(timezone.utc) - timedelta(days=self.OUTFIT_GENERATIONS_RETENTION)
                    
                    cursor.execute("""
                        DELETE FROM outfit_generations
                        WHERE shown_at < %s
                    """, (cutoff_date,))
                    
                    deleted_counts['outfit_generations'] = cursor.rowcount
                    logger.info(f"Deleted {cursor.rowcount} old outfit_generations (older than {self.OUTFIT_GENERATIONS_RETENTION} days)")
                
                # 3. Clean up old gap resolutions (365 days)
                if self.GAP_RESOLUTIONS_RETENTION:
                    cutoff_date = datetime.now(timezone.utc) - timedelta(days=self.GAP_RESOLUTIONS_RETENTION)
                    
                    cursor.execute("""
                        DELETE FROM gap_resolution_events
                        WHERE resolved_at < %s
                    """, (cutoff_date,))
                    
                    deleted_counts['gap_resolution_events'] = cursor.rowcount
                    logger.info(f"Deleted {cursor.rowcount} old gap_resolution_events (older than {self.GAP_RESOLUTIONS_RETENTION} days)")
                
                # 4. Style DNA snapshots - NEVER DELETE (kept forever for historical journey)
                deleted_counts['style_dna_snapshots'] = 0
                logger.info("Style DNA snapshots retained permanently (no deletion)")
                
                conn.commit()
            
            total_deleted = sum(deleted_counts.values())
            logger.info(f"Data retention cleanup complete: {total_deleted} total records deleted")
            
            return deleted_counts
            
        except Exception as e:
            logger.error(f"Error during data retention cleanup: {e}", exc_info=True)
            return {}
    
    def get_data_sizes(self) -> Dict[str, Dict[str, int]]:
        """
        Get current size of tracking tables.
        
        Returns:
            Dict with row counts and oldest/newest timestamps per table
        """
        try:
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                
                stats = {}
                
                # Mart events
                cursor.execute("""
                    SELECT 
                        COUNT(*) as total,
                        MIN(created_at) as oldest,
                        MAX(created_at) as newest
                    FROM mart_events
                """)
                row = cursor.fetchone()
                stats['mart_events'] = {
                    'total_rows': row['total'],
                    'oldest_record': row['oldest'],
                    'newest_record': row['newest']
                }
                
                # Outfit generations
                cursor.execute("""
                    SELECT 
                        COUNT(*) as total,
                        MIN(shown_at) as oldest,
                        MAX(shown_at) as newest
                    FROM outfit_generations
                """)
                row = cursor.fetchone()
                stats['outfit_generations'] = {
                    'total_rows': row['total'],
                    'oldest_record': row['oldest'],
                    'newest_record': row['newest']
                }
                
                # Gap resolutions
                cursor.execute("""
                    SELECT 
                        COUNT(*) as total,
                        MIN(resolved_at) as oldest,
                        MAX(resolved_at) as newest
                    FROM gap_resolution_events
                """)
                row = cursor.fetchone()
                stats['gap_resolution_events'] = {
                    'total_rows': row['total'],
                    'oldest_record': row['oldest'],
                    'newest_record': row['newest']
                }
                
                # Style DNA snapshots
                cursor.execute("""
                    SELECT 
                        COUNT(*) as total,
                        MIN(snapshot_at) as oldest,
                        MAX(snapshot_at) as newest
                    FROM style_dna_snapshots
                """)
                row = cursor.fetchone()
                stats['style_dna_snapshots'] = {
                    'total_rows': row['total'],
                    'oldest_record': row['oldest'],
                    'newest_record': row['newest']
                }
                
                return stats
                
        except Exception as e:
            logger.error(f"Error getting data sizes: {e}")
            return {}


# Global scheduler instance
_retention_scheduler_instance: Optional[DataRetentionScheduler] = None


def get_retention_scheduler(db: Optional[ClosetDatabase] = None) -> DataRetentionScheduler:
    """Get or create the global retention scheduler instance"""
    global _retention_scheduler_instance
    
    if _retention_scheduler_instance is None:
        if db is None:
            db = ClosetDatabase()
        _retention_scheduler_instance = DataRetentionScheduler(db)
    
    return _retention_scheduler_instance


def start_retention_scheduler(db: Optional[ClosetDatabase] = None, run_at_hour: int = 3):
    """Convenience function to start the scheduler"""
    scheduler = get_retention_scheduler(db)
    scheduler.start(run_at_hour)
    return scheduler


def stop_retention_scheduler():
    """Convenience function to stop the scheduler"""
    global _retention_scheduler_instance
    if _retention_scheduler_instance:
        _retention_scheduler_instance.stop()
        _retention_scheduler_instance = None
