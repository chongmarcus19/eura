"""
Brand graph — load brand_graph.jsonl, expose lookup + adjacency queries.

Separate from `entries.jsonl` because brands are relational data (slugs,
adjacencies, price tiers) with different access patterns than coaching
entries. Powers coaching brand suggestions and (Phase 4) Mart filtering.

Per Phase 2 plan §3.3:
- Class wrapper; module-level singleton via get_brand_graph().
- Case-insensitive slug lookup; brands keyed by lowercased slug.
- Missing adjacency targets dropped silently (debug-log) so incremental
  population doesn't crash callers.
- Missing file -> empty graph + warning (never raises).
"""

from __future__ import annotations

import json
import logging
import re
from collections import deque
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# Module-level singleton. None = not yet loaded. Initialized lazily by get_brand_graph().
_singleton: BrandGraph | None = None

# Capture two integers separated by either an ASCII hyphen or a Unicode en-dash
# (U+2013). Accepting both because Phase 3 sourcing came from mixed-source
# content where price_range strings carry either character.
_PRICE_RANGE_RE = re.compile("\\$?\\s*(\\d+)\\s*[-\u2013]\\s*\\$?\\s*(\\d+)")


def _normalize_lookup_key(value: str) -> str:
    """Collapse spaces, hyphens, and underscores to a single underscore so
    "Alex Mill", "alex-mill", "alex_mill" and "ALEX  MILL" all hash the same.
    Used for both the slug index and the alias index."""
    return re.sub(r"[\s_-]+", "_", value.strip().lower()).strip("_")


class BrandGraph:
    """In-memory brand lookup table.

    Brands keyed by lowercased slug. Stores parsed numeric price bounds
    alongside the original `price_range` string so filter queries don't
    re-parse per call.

    Secondary `aliases` index maps normalized alternate names (and
    `full_name`) back to canonical slugs so user phrasing like "Alex Mill"
    or "the row" resolves without forcing the speaker to use the slug.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.brands: dict[str, dict[str, Any]] = {}
        self.aliases: dict[str, str] = {}
        if path is None:
            path = Path(__file__).parent / "data" / "brand_graph.jsonl"
        self._load(path)

    def _load(self, path: Path) -> None:
        if not path.exists():
            logger.warning(f"brand_graph: {path} does not exist; graph is empty")
            return
        try:
            with path.open("r", encoding="utf-8") as f:
                for line_num, raw in enumerate(f, start=1):
                    line = raw.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError as e:
                        logger.warning(f"brand_graph: skipping malformed JSON at line {line_num}: {e}")
                        continue
                    if not isinstance(record, dict):
                        continue
                    slug = record.get("brand")
                    if not isinstance(slug, str) or not slug.strip():
                        logger.warning(f"brand_graph: line {line_num} missing brand slug; skipped")
                        continue
                    key = slug.strip().lower()
                    self._enrich(record)
                    self.brands[key] = record
                    self._index_aliases(record, key, line_num)
        except OSError as e:
            logger.warning(f"brand_graph: read failed for {path}: {e}; graph is empty")
            return
        logger.info(f"brand_graph: loaded {len(self.brands)} brands ({len(self.aliases)} aliases) from {path.name}")

    def _index_aliases(self, record: dict[str, Any], canonical_key: str, line_num: int) -> None:
        """Index `full_name` and every entry in `aliases` to the canonical slug.
        Conflicting aliases (same normalized form pointing to different brands)
        are skipped with a warning so the first brand to claim them wins —
        deterministic by file order, debuggable from logs."""
        candidates: list[str] = []
        full_name = record.get("full_name")
        if isinstance(full_name, str) and full_name.strip():
            candidates.append(full_name)
        raw_aliases = record.get("aliases")
        if isinstance(raw_aliases, list):
            candidates.extend(a for a in raw_aliases if isinstance(a, str) and a.strip())
        for candidate in candidates:
            norm = _normalize_lookup_key(candidate)
            if not norm or norm == canonical_key:
                continue
            existing = self.aliases.get(norm)
            if existing is not None and existing != canonical_key:
                logger.warning(
                    f"brand_graph: alias {candidate!r} (line {line_num}) already maps to "
                    f"{existing!r}; ignoring duplicate from {canonical_key!r}"
                )
                continue
            self.aliases[norm] = canonical_key

    @staticmethod
    def _enrich(record: dict[str, Any]) -> None:
        """Parse price_range string into price_min / price_max if not already
        provided. In-place mutation. Tolerates missing or malformed strings."""
        if "price_min" in record and "price_max" in record:
            return
        pr = record.get("price_range")
        if not isinstance(pr, str):
            return
        m = _PRICE_RANGE_RE.search(pr)
        if not m:
            return
        try:
            record["price_min"] = int(m.group(1))
            record["price_max"] = int(m.group(2))
        except (TypeError, ValueError):
            pass

    def get_brand(self, slug: str) -> dict[str, Any] | None:
        """Return the brand record by slug, full_name, or alias.

        Case-, whitespace-, and separator-insensitive: "alex_mill",
        "Alex Mill", "alex-mill", and "ALEX  MILL" all resolve to the same
        record. Falls through to the alias index when the direct slug lookup
        misses, so user phrasing like "the row" or "ami paris" resolves
        without forcing the speaker to use the canonical slug.
        """
        if not isinstance(slug, str):
            return None
        direct = self.brands.get(slug.strip().lower())
        if direct is not None:
            return direct
        norm = _normalize_lookup_key(slug)
        if not norm:
            return None
        # Try normalized form against the canonical slug index first
        # (handles "Alex Mill" → "alex_mill" canonical slug).
        canonical = self.brands.get(norm)
        if canonical is not None:
            return canonical
        # Then fall back to the alias index (handles full_name / aliases).
        alias_target = self.aliases.get(norm)
        if alias_target is not None:
            return self.brands.get(alias_target)
        return None

    def get_adjacencies(self, slug: str, depth: int = 1) -> list[dict[str, Any]]:
        """Return brands adjacent to `slug`. depth=1 returns direct adjacencies;
        depth>=2 returns adjacencies-of-adjacencies (transitively, deduped,
        excluding `slug` itself). Targets missing from the graph are dropped
        silently with a debug log.
        """
        depth = max(1, depth)
        start = self.get_brand(slug)
        if start is None:
            return []
        # Use the canonical slug from the resolved record, not the user input —
        # the input may be an alias or full_name ("Alex Mill") that doesn't
        # match self.brands' keys directly.
        start_key = str(start.get("brand", slug)).strip().lower()

        visited: set[str] = {start_key}
        queue: deque[tuple[str, int]] = deque([(start_key, 0)])
        results: list[dict[str, Any]] = []

        while queue:
            current_key, current_depth = queue.popleft()
            if current_depth >= depth:
                continue
            current_record = self.brands.get(current_key)
            if current_record is None:
                continue
            for adj_slug in current_record.get("adjacencies", []) or []:
                if not isinstance(adj_slug, str):
                    continue
                adj_key = adj_slug.strip().lower()
                if adj_key in visited:
                    continue
                visited.add(adj_key)
                adj_record = self.brands.get(adj_key)
                if adj_record is None:
                    logger.debug(
                        f"brand_graph: adjacency {adj_slug!r} listed by {current_key!r} not found in graph; skipped"
                    )
                    continue
                results.append(adj_record)
                queue.append((adj_key, current_depth + 1))

        return results

    def get_by_tier(self, tier: str) -> list[dict[str, Any]]:
        """All brands at a given tier (entry / accessible / premium / luxury / streetwear / outdoor)."""
        if not isinstance(tier, str):
            return []
        target = tier.strip().lower()
        return [b for b in self.brands.values() if str(b.get("tier", "")).lower() == target]

    def filter_for_user(
        self,
        taste_directions: list[str] | None = None,
        budget_max: int | None = None,
    ) -> list[dict[str, Any]]:
        """Filter brands by user taste + budget. Returns brands whose
        `taste_directions` overlap with the input list (case-insensitive)
        AND whose `price_min` is <= `budget_max`. Either filter is optional.
        """
        out: list[dict[str, Any]] = []
        taste_set = None
        if taste_directions:
            taste_set = {str(t).strip().lower() for t in taste_directions if isinstance(t, str)}
        for record in self.brands.values():
            if taste_set is not None:
                brand_directions = {
                    str(t).strip().lower() for t in record.get("taste_directions", []) or [] if isinstance(t, str)
                }
                if not (brand_directions & taste_set):
                    continue
            if budget_max is not None:
                price_min = record.get("price_min")
                if price_min is not None and price_min > budget_max:
                    continue
            out.append(record)
        return out


def get_brand_graph() -> BrandGraph:
    """Lazy singleton. First call loads from the default path."""
    global _singleton
    if _singleton is None:
        _singleton = BrandGraph()
    return _singleton
