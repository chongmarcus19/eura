"""
Lightweight in-memory cache utilities with TTL + LRU.
Used for wardrobe integration scoring to avoid repeat DB work.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


class LRUCacheTTL:
    def __init__(self, max_items: int = 1000, ttl_seconds: int = 3600):
        self.max_items = max_items
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        # Monitoring: Track cache stats
        self._hits = 0
        self._misses = 0

    def get(self, key: str) -> Optional[Any]:
        now = time.time()
        with self._lock:
            if key not in self._store:
                self._misses += 1
                self._log_cache_stats()
                return None
            expires_at, value = self._store.get(key, (0, None))
            if expires_at < now:
                self._store.pop(key, None)
                self._misses += 1
                self._log_cache_stats()
                return None
            # LRU update
            self._store.move_to_end(key)
            self._hits += 1
            self._log_cache_stats()
            return value

    def set(self, key: str, value: Any) -> None:
        expires_at = time.time() + self.ttl_seconds
        with self._lock:
            self._store[key] = (expires_at, value)
            self._store.move_to_end(key)
            # Evict LRU
            while len(self._store) > self.max_items:
                self._store.popitem(last=False)
    
    def _log_cache_stats(self) -> None:
        """Log cache hit rate every 100 accesses."""
        total = self._hits + self._misses
        if total > 0 and total % 100 == 0:
            hit_rate = (self._hits / total) * 100
            logger.info(f"[Metrics] cache_hit_rate value={hit_rate:.1f}% hits={self._hits} misses={self._misses}")

    def delete_prefix(self, prefix: str) -> int:
        removed = 0
        with self._lock:
            keys_to_delete = [k for k in self._store.keys() if k.startswith(prefix)]
            for key in keys_to_delete:
                self._store.pop(key, None)
                removed += 1
        return removed


# Global cache instance for integration scoring
integration_cache = LRUCacheTTL(max_items=1000, ttl_seconds=3600)


# Closet version tracking for cache invalidation
_closet_versions: Dict[str, int] = {}
_version_lock = threading.Lock()


def get_closet_version(user_id: str) -> int:
    with _version_lock:
        return _closet_versions.get(user_id, 1)


def bump_closet_version(user_id: str) -> int:
    with _version_lock:
        _closet_versions[user_id] = _closet_versions.get(user_id, 1) + 1
        return _closet_versions[user_id]


def compute_item_hash(candidate_item: Dict[str, Any]) -> str:
    """Stable hash for integration scoring inputs."""
    semantic = candidate_item.get("semantic_data", {}) or {}
    payload = {
        "category": candidate_item.get("category"),
        "color": candidate_item.get("color"),
        "formality": semantic.get("formality"),
        "vibes": semantic.get("vibes"),
        "tone": semantic.get("tone"),
        "pattern": semantic.get("pattern"),
        "material": semantic.get("material"),
        "base_type": semantic.get("base_type"),
    }
    raw = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def build_integration_cache_key(user_id: str, item_hash: str, closet_version: int) -> str:
    return f"integration:{user_id}:{item_hash}:{closet_version}"
