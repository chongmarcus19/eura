# Compatibility Graph: Implementation Plan

> Companion to [COMPATIBILITY_GRAPH_SPEC.md](./COMPATIBILITY_GRAPH_SPEC.md) (read that first for the "what" and "why").
> This document covers the "how" — exact files, schemas, functions, and integration points.

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                        WRITE PATH                                │
│                                                                   │
│  Item Upload ──→ compute_edges(new_item, existing_items)         │
│  Style Profile Change ──→ recompute_style_fit(all_edges)         │
│  Outfit Save/Like ──→ update_co_occurrence(item_pairs)           │
│  Outfit Reject ──→ decay_co_occurrence(item_pairs)               │
│                         │                                         │
│                         ▼                                         │
│              ┌──────────────────────┐                             │
│              │  item_compatibility   │                             │
│              │  (Postgres table)     │                             │
│              └──────────┬───────────┘                             │
│                         │                                         │
│                         ▼                                         │
│                      READ PATH                                    │
│                                                                   │
│  Outfit Generation ──→ get_compatible_items(item_id, slot)       │
│  Complementary Items ──→ get_top_partners(item_id, k)            │
│  Shopping Recs ──→ get_orphan_items(user_id)                     │
│  Closet Analysis ──→ get_connectivity_stats(user_id)             │
└─────────────────────────────────────────────────────────────────┘
```

---

## Phase 1: Schema + Edge Computation

### 1.1 New Table: `item_compatibility`

**File to create:** `backend/migrations/005_add_compatibility_graph.sql`

```sql
-- Compatibility edges between item pairs within a user's closet.
-- Canonical ordering: item_a_id < item_b_id (avoids duplicate edges).

CREATE TABLE IF NOT EXISTS item_compatibility (
    item_a_id       UUID NOT NULL,
    item_b_id       UUID NOT NULL,
    user_id         UUID NOT NULL,

    -- Dimensional compatibility scores (0.0 = clash, 1.0 = perfect)
    tone_compat         REAL NOT NULL DEFAULT 0.5,
    formality_compat    REAL NOT NULL DEFAULT 0.5,
    pattern_compat      REAL NOT NULL DEFAULT 1.0,
    boldness_compat     REAL NOT NULL DEFAULT 1.0,
    visual_similarity   REAL NOT NULL DEFAULT 0.0,
    style_fit           REAL NOT NULL DEFAULT 0.5,
    occasion_overlap    REAL NOT NULL DEFAULT 0.0,
    co_occurrence       REAL NOT NULL DEFAULT 0.0,

    -- Pre-computed weighted composite for fast queries
    composite_score     REAL NOT NULL DEFAULT 0.0,

    -- Layer info for slot-scoped queries
    layer_a             VARCHAR(20),
    layer_b             VARCHAR(20),
    same_layer          BOOLEAN NOT NULL DEFAULT FALSE,

    -- User/Eura override: when TRUE, this edge was explicitly set by the user
    -- (e.g., "never pair these") and should not be overwritten by recomputation.
    user_override       BOOLEAN NOT NULL DEFAULT FALSE,

    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    PRIMARY KEY (item_a_id, item_b_id),
    CONSTRAINT fk_item_a FOREIGN KEY (item_a_id)
        REFERENCES closet_items(item_id) ON DELETE CASCADE,
    CONSTRAINT fk_item_b FOREIGN KEY (item_b_id)
        REFERENCES closet_items(item_id) ON DELETE CASCADE
);

-- Fast lookups: "what goes with item X in layer slot Y?"
CREATE INDEX idx_compat_a_layer ON item_compatibility(item_a_id, layer_b, composite_score DESC);
CREATE INDEX idx_compat_b_layer ON item_compatibility(item_b_id, layer_a, composite_score DESC);

-- Per-user queries (orphan detection, stats)
CREATE INDEX idx_compat_user ON item_compatibility(user_id);
```

**Why this schema:**
- Canonical ordering (`item_a_id < item_b_id`) stores each pair once, not twice
- `layer_a`/`layer_b` enable slot-scoped queries ("jackets that go with this tee") without joining closet_items
- `same_layer` flags pairs that occupy the same layer position — used to invert `visual_similarity` (see §1.2)
- `occasion_overlap` captures shared occasion context beyond formality (see §1.2)
- `user_override` protects explicit user preferences from being overwritten by recomputation (see §5.3)
- `composite_score` avoids re-weighting dimensions at query time for the common case
- `ON DELETE CASCADE` auto-cleans edges when items are deleted

**Add to migration runner in:** `backend/api/main.py` line 67
```python
migration_files = [
    '001_add_style_profile.sql',
    '002_add_ai_quality_tracking.sql',
    '005_add_compatibility_graph.sql',  # ← new
]
```

### 1.2 New Module: `backend/services/compatibility.py`

This is the core computation engine. One file, no classes — just functions.

```
backend/services/compatibility.py
├── compute_edge(item_a, item_b, style_dna=None) → Dict[str, float]
├── compute_edges_for_item(new_item, existing_items, style_dna=None) → List[Dict]
├── compute_composite(edge) → float
├── recompute_style_fit(user_id, style_dna_embedding) → int
├── store_edges(edges, db) → None
├── get_top_partners(item_id, user_id, layer=None, k=10) → List[Dict]
├── get_compatible_items(item_ids, user_id, target_layer, k=5) → List[Dict]
├── get_orphan_items(user_id, threshold=0.3) → List[str]
├── get_connectivity_stats(user_id) → Dict
├── get_edge_explanation(item_a_id, item_b_id, user_id) → Dict  # Eura explainability
├── set_user_override(item_a_id, item_b_id, user_id, composite=0.0) → None  # Eura write
└── get_anchor_connectivity(candidate_ids, user_id) → Dict[str, float]  # anchor selection
```

#### Core function: `compute_edge()`

```python
def compute_edge(item_a: Dict, item_b: Dict, style_dna: Dict = None) -> Dict[str, float]:
    """
    Compute all compatibility dimensions between two items.

    Args:
        item_a, item_b: Full item dicts (from closet_items with semantic_data)
        style_dna: Optional user style DNA (embedding + preferences)

    Returns:
        {
            'tone_compat': 0.0-1.0,
            'formality_compat': 0.0-1.0,
            'pattern_compat': 0.0-1.0,
            'boldness_compat': 0.0-1.0,
            'visual_similarity': 0.0-1.0,
            'style_fit': 0.0-1.0,
            'occasion_overlap': 0.0-1.0,
            'co_occurrence': 0.0,  # starts at 0, updated by feedback
            'composite_score': 0.0-1.0,
        }
    """
```

**Dimension computation (reuses existing functions):**

| Dimension | Source Function | File | Computation |
|-----------|---------------|------|-------------|
| `tone_compat` | `tones_compatible()` | `color_analysis.py:55` | 1.0 if compatible, 0.0 if clash |
| `formality_compat` | `infer_formality_from_semantics()` | `generation.py:404` | `1.0 - min(abs(f_a - f_b) / 10.0, 1.0)` |
| `pattern_compat` | `calculate_item_boldness()` | `generation.py:2068` | Both patterned = 0.3, one patterned = 0.7, neither = 1.0 |
| `boldness_compat` | `calculate_item_boldness()` | `generation.py:2068` | Avg of per-dimension clash checks (color, pattern, silhouette, material) |
| `visual_similarity` | Embedding cosine | stored on `closet_items.image_embedding` | See note below on same-layer inversion |
| `style_fit` | Embedding cosine vs style DNA | `user_style_dna.embedding` | `min(cosine(emb_a, dna), cosine(emb_b, dna))` |
| `occasion_overlap` | Jaccard similarity of occasion tags | `semantic_data.occasions` | See note below |
| `co_occurrence` | — | — | Starts 0.0, updated by feedback hooks |

**Visual similarity — same-layer inversion:**

Raw FashionCLIP cosine measures how visually similar two items look. For cross-layer pairs (tee + jeans), high similarity = coordinated look = good. But for same-layer pairs (two tees), high similarity = redundant items, not compatibility. The fix:

```python
raw_cosine = cosine(emb_a, emb_b)  # 0.0–1.0
if same_layer:
    # Invert: visually distinct same-layer items are more "compatible"
    # (they serve different outfit roles — one casual, one dressy)
    visual_similarity = 1.0 - raw_cosine
else:
    # Cross-layer: visual similarity = coordination signal
    visual_similarity = raw_cosine
```

The `same_layer` boolean is stored on each edge (set at compute time from `layer_a == layer_b`), so this only runs during edge computation, not at query time.

**Occasion overlap — shared context beyond formality:**

Two items can have the same formality but serve completely different occasions (gym shorts vs cargo shorts — both casual, different contexts). Occasion overlap captures whether items can realistically appear in the same outfit scenario:

```python
def _parse_occasions(item: Dict) -> Set[str]:
    """Parse occasion data from semantic_data, handling both list and string formats."""
    sd = item.get('semantic_data') or {}
    raw = sd.get('occasions') or sd.get('occasion')  # 'occasions' (list) or 'occasion' (string)
    if isinstance(raw, list):
        return {o.strip().lower() for o in raw if o}
    elif isinstance(raw, str) and raw:
        return {o.strip().lower() for o in raw.split(',') if o.strip()}
    return set()

occasions_a = _parse_occasions(item_a)
occasions_b = _parse_occasions(item_b)

if occasions_a and occasions_b:
    union = occasions_a | occasions_b
    intersection = occasions_a & occasions_b
    occasion_overlap = len(intersection) / len(union)  # Jaccard similarity
else:
    # Missing occasion data — use sentinel 0.0 so compute_composite() can
    # exclude this dimension (same cold-start pattern as co_occurrence).
    occasion_overlap = 0.0
```

This directly improves context-specific generation: when Eura gets "date night outfit," the graph already knows which items share that occasion tag and can pre-filter candidates before scoring.

**Composite formula:**

```python
# Base weights (before co_occurrence redistribution)
COMPOSITE_WEIGHTS = {
    'tone_compat':       0.15,
    'formality_compat':  0.15,
    'pattern_compat':    0.12,
    'boldness_compat':   0.08,
    'visual_similarity': 0.12,
    'style_fit':         0.13,
    'occasion_overlap':  0.15,
    'co_occurrence':     0.10,
}

def compute_composite(edge: Dict[str, float]) -> float:
    """
    Compute weighted composite score. Handles cold-start dimensions:
    - co_occurrence: 0.0 when no feedback data exists
    - occasion_overlap: 0.0 when either item lacks occasion tags

    When a dimension has no data (0.0), exclude it from the composite and
    redistribute its weight proportionally across the active dimensions.
    This prevents the effective max score from being artificially capped.
    """
    # Identify cold-start dimensions to exclude
    COLD_START_DIMENSIONS = {'co_occurrence', 'occasion_overlap'}
    excluded = {k for k in COLD_START_DIMENSIONS if edge.get(k, 0.0) == 0.0}

    active_weights = {k: v for k, v in COMPOSITE_WEIGHTS.items() if k not in excluded}
    total = sum(active_weights.values())
    return sum(edge[k] * (w / total) for k, w in active_weights.items())
```

Weights are configurable. `formality_compat` and `occasion_overlap` share the highest weights because formality mismatch (dress shoes + joggers) and occasion mismatch (gym shorts + blazer) are the most jarring clashes.

**Cold-start handling:** Both `co_occurrence` and `occasion_overlap` use the same exclusion pattern — when a dimension is 0.0 (no data), it's excluded from the composite and its weight is redistributed proportionally across active dimensions. This means:
- New user, no feedback, sparse occasion tags → composite uses only 6 core dimensions, still 0.0–1.0 range
- As feedback accumulates (co_occurrence > 0) or occasion tags are populated (occasion_overlap > 0), those dimensions join the composite automatically
- The LLM analysis prompt produces occasion data for new items, but older items or items with poor image quality may lack it

**Why min() for style_fit instead of product:** Using `cosine(a, dna) × cosine(b, dna)` is deflationary — two items each with 0.7 alignment produce `0.7 × 0.7 = 0.49`. Using `min(0.7, 0.7) = 0.7` preserves the intuition that "both items fit my style." The bottleneck (min) correctly captures that a pair is only as style-fitting as its weakest member.

### 1.3 Ingestion Hook: Compute Edges on Item Upload

**File:** `backend/api/routes/closet.py`
**Insert after:** line 555 (after `db.add_item()` returns `item_id`)

```python
# Compute compatibility edges with existing closet items
try:
    from services.compatibility import compute_edges_for_item, store_edges
    new_item = db.get_item(item_id)
    existing_items = db.get_user_items(
        user_id=current_user["user_id"],
        lifecycle_states=['ACTIVE']
    )
    # Exclude the item just added
    existing_items = [i for i in existing_items if str(i['item_id']) != str(item_id)]
    if existing_items:
        edges = compute_edges_for_item(new_item, existing_items, style_dna=None)
        store_edges(edges, db)
        logger.info(f"Computed {len(edges)} compatibility edges for new item {item_id[:8]}")
except Exception as e:
    logger.warning(f"Edge computation failed (non-blocking): {e}")
```

**Why non-blocking:** Edge computation is an enhancement. If it fails, the item still uploads fine. We log the warning and the edges get computed on next backfill.

**Performance:** For a user with 200 items, this computes 200 edges. Each edge is:
- 1 cosine similarity (vector math, <0.1ms)
- 2 boldness calculations (~1ms each)
- 1 formality comparison (<0.1ms)
- 1 tone check (<0.1ms)

Total: ~200 * 2.5ms = **~500ms** — acceptable within an upload flow that already does image processing and LLM analysis.

### 1.4 Item Deletion Cleanup

**No code needed** — `ON DELETE CASCADE` on the foreign keys handles this automatically. When an item is deleted from `closet_items`, all its edges in `item_compatibility` are removed.

---

## Phase 2: Read Path Integration

### 2.1 DB Access Layer

**File:** `backend/services/storage/closet_db.py`

Add these query methods:

```python
def get_compatible_items_graph(self, item_id: str, user_id: str,
                                target_layer: str = None, k: int = 10) -> List[Dict]:
    """
    Get top-k most compatible items from the graph.
    Optionally filtered by target layer slot.
    """

def get_item_connectivity(self, item_id: str) -> Dict:
    """
    Get average compatibility score and edge count for an item.
    Used by closet analysis to find orphan items.
    """

def get_user_graph_stats(self, user_id: str) -> Dict:
    """
    Get aggregate graph statistics for a user.
    Returns: {total_edges, avg_score, items_with_no_strong_edges, ...}
    """
```

### 2.2 Generation Pre-filtering

**File:** `backend/methods/generation.py`
**Integration point:** Inside `get_candidates_for_layer()` (line ~2587)

Current flow:
```
get_candidates_for_layer(user_id, slot, targets, ...)
  → get_matching_items_by_layer(user_id, slot, ...)   # DB query by layer_position
  → score each item against targets individually
  → return ranked candidates
```

Enhanced flow:
```
get_candidates_for_layer(user_id, slot, targets, locked_items=None, ...)
  → get_matching_items_by_layer(user_id, slot, ...)   # same DB query
  → IF locked_items exist (anchor already chosen):
      → query item_compatibility for edges between candidates and locked items
      → boost candidates with high compatibility to locked items
      → filter candidates with very low compatibility (< 0.2 composite)
  → score remaining items against targets
  → return ranked candidates
```

**Why boost instead of filter:** Hard filtering could eliminate items that score well on targets but have low pairwise compatibility. Boosting lets the scoring pipeline make the final call.

**Concrete change in `get_candidates_for_layer()`:**
```python
# After retrieving candidates, before scoring:
if locked_items and candidate_pool:
    locked_ids = [str(i['item_id']) for i in locked_items.values() if i]
    candidate_ids = [str(c['item_id']) for c in candidate_pool]

    # Batch query: get raw edge dimensions for each candidate vs locked items.
    # We query raw dimensions (not composite_score) so generation can
    # apply context-specific weights — e.g. formal occasions weight
    # formality_compat higher, casual outfits weight boldness_compat more.
    edge_data = db.get_batch_compatibility(candidate_ids, locked_ids, user_id)

    for candidate in candidate_pool:
        cid = str(candidate['item_id'])
        edges = edge_data.get(cid, {})
        # Context-weighted boost: generation targets determine emphasis
        graph_boost = _compute_context_boost(edges, targets)
        candidate['_graph_boost'] = graph_boost

    # Soft pre-filter: drop candidates with very poor compatibility
    candidate_pool = [c for c in candidate_pool if c.get('_graph_boost', 0.5) >= 0.15]
```

Context-weighted boost function (uses raw dimensions, not composite):
```python
def _compute_context_boost(edges: Dict, targets: Dict) -> float:
    """
    Compute a graph boost score using raw edge dimensions weighted by
    generation context. Formal targets emphasize formality_compat;
    casual targets emphasize boldness and visual compatibility.
    Falls back to default composite weights when no context signals.
    """
    if not edges:
        return 0.5  # neutral — no graph data

    # Start with default weights, then shift by context
    weights = dict(COMPOSITE_WEIGHTS)  # copy
    formality_target = targets.get('formality', 5)
    if formality_target >= 7:
        weights['formality_compat'] += 0.10
        weights['tone_compat'] += 0.05
    elif formality_target <= 3:
        weights['boldness_compat'] += 0.05
        weights['visual_similarity'] += 0.05

    # Exclude cold-start dimensions (same logic as compute_composite)
    COLD_START_DIMENSIONS = {'co_occurrence', 'occasion_overlap'}
    active = {k: v for k, v in weights.items()
              if k not in COLD_START_DIMENSIONS or edges.get(k, 0.0) > 0.0}
    total = sum(active.values())
    return sum(edges.get(k, 0.5) * (w / total) for k, w in active.items())
```

Then in the scoring step, factor in `_graph_boost`:
```python
# In the scoring loop, after computing composite_score:
graph_weight = 0.15  # 15% of final score
original_weight = 1.0 - graph_weight
item['composite_score'] = (
    original_weight * item['composite_score']
    + graph_weight * item.get('_graph_boost', 0.5)
)
```

### 2.3 Complementary Items Rewrite

**File:** `backend/methods/generation.py`
**Function:** `suggest_complementary_items()` (line 1703)

Current implementation: hardcoded `top→pants` category mapping + embedding similarity.

Replace the category mapping and candidate retrieval with a graph query:

```python
# Current (lines 1789-1802):
if not category:
    if seed_category == 'top':
        category = 'pants'
    elif seed_category == 'pants':
        category = 'top'
candidates = get_matching_items(user_id=user_id, target_embedding=seed_embedding, ...)

# New:
from services.compatibility import get_top_partners
candidates = get_top_partners(
    item_id=seed_item_id,
    user_id=user_id,
    layer=category,  # optional layer filter
    k=top_k * 2
)
```

This gives genuinely compatible items ranked by multi-dimensional compatibility instead of just embedding similarity.

### 2.4 Closet Analysis: Orphan Detection

**File:** `backend/methods/closet_analysis.py`
**Add to:** `_analyze_layer_coverage()` or as new method `_analyze_item_connectivity()`

```python
def _analyze_item_connectivity(self, items: List[Dict], db, user_id: str) -> List[Dict]:
    """
    Identify items with no strong compatible partners.
    These items can't participate in good outfits.
    """
    gaps = []
    stats = db.get_user_graph_stats(user_id)

    orphan_items = db.get_orphan_items(user_id, threshold=0.3)
    if len(orphan_items) >= 3:
        gaps.append({
            "type": "compatibility",
            "category": "orphan_items",
            "severity": "medium",
            "description": f"{len(orphan_items)} items don't pair well with anything in your closet",
            "recommendations": ["Consider items that bridge style gaps"],
            "impact": "These items rarely appear in generated outfits",
            "priorityScore": 50,
            "currentCount": len(orphan_items),
            "targetCount": 0,
        })

    return gaps
```

### 2.5 Graph-Informed Anchor Selection

**File:** `backend/methods/generation.py`
**Integration point:** Anchor item scoring in Phase 1 cross-product

Currently, anchor selection is driven entirely by target scoring — the item that best matches formality, vibes, and color palette becomes the starting point. But some items are naturally better anchors because they have more compatible partners across other layers.

```python
# In services/compatibility.py:

def get_anchor_connectivity(candidate_ids: List[str], user_id: str, db) -> Dict[str, float]:
    """
    For each candidate item, return its average cross-layer composite_score.
    Items with higher connectivity make better outfit anchors because they
    have more compatible partners to draw from in other layers.
    """
    # Query: avg composite_score of all cross-layer edges per candidate
    # Returns: {item_id: avg_cross_layer_score, ...}
```

**Integration in anchor scoring:**
```python
# After scoring anchor candidates against targets, before ranking:
connectivity = get_anchor_connectivity(
    [str(c['item_id']) for c in anchor_candidates], user_id, db
)
connectivity_weight = 0.10  # 10% of anchor score

for candidate in anchor_candidates:
    cid = str(candidate['item_id'])
    candidate['composite_score'] = (
        (1.0 - connectivity_weight) * candidate['composite_score']
        + connectivity_weight * connectivity.get(cid, 0.5)
    )
```

**Why this matters for Eura:** An item that scores 0.95 against targets but only pairs well with 2 other items in the closet will produce a constrained outfit. An item at 0.88 that pairs well with 15 items gives Eura more room to build a cohesive outfit. The connectivity bonus nudges anchor selection toward items that lead to better *complete* outfits, not just the best individual match.

---

## Phase 3: Feedback Reinforcement

### 3.1 Co-occurrence Update on Outfit Save/Like

**File:** `backend/api/routes/outfits.py`

**Hook into three endpoints:**
1. `create_outfit_endpoint()` — after line 395 (save feedback)
2. `toggle_outfit_favorite()` — after line 619 (like feedback)
3. `delete_outfit()` — after line 561 (reject feedback)

**Shared helper:**

```python
# In services/compatibility.py:

def update_co_occurrence(outfit_id: str, action: str, db) -> int:
    """
    Update co_occurrence edge weights for all item pairs in an outfit.

    Args:
        outfit_id: The outfit being acted on
        action: 'save' | 'like' | 'reject'
        db: Database connection

    Returns:
        Number of edges updated
    """
    # Get item pairs from outfit_items
    items = db.get_outfit_items_with_roles(outfit_id)
    item_ids = [str(i['item_id']) for i in items]

    if len(item_ids) < 2:
        return 0

    # Generate all pairs
    pairs = []
    for i in range(len(item_ids)):
        for j in range(i + 1, len(item_ids)):
            a, b = sorted([item_ids[i], item_ids[j]])
            pairs.append((a, b))

    # Determine increment
    # Save = "I actually wore this" (real-world validation, strongest signal)
    # Like = "I'd wear this" (aspirational, weaker signal)
    increments = {
        'save': 0.10,   # strong positive signal (real-world wear)
        'like': 0.05,   # mild positive signal (aspirational)
        'reject': -0.03, # mild negative signal (weaker than positive)
    }
    delta = increments.get(action, 0.0)

    # Fetch current edges, update co_occurrence in Python, recompute composite
    # via compute_composite() — single source of truth for weights.
    with db.get_connection() as conn:
        cursor = conn.cursor()

        # Parameterized batch fetch using uuid arrays (no f-string SQL)
        a_ids = [a for a, b in pairs]
        b_ids = [b for a, b in pairs]
        cursor.execute("""
            SELECT item_a_id, item_b_id, tone_compat, formality_compat,
                   pattern_compat, boldness_compat, visual_similarity,
                   style_fit, occasion_overlap, co_occurrence
            FROM item_compatibility
            WHERE (item_a_id, item_b_id) IN (
                SELECT unnest(%s::uuid[]), unnest(%s::uuid[])
            ) AND user_override = FALSE
        """, (a_ids, b_ids))
        rows = cursor.fetchall()

        if not rows:
            return 0

        # Compute new co_occurrence and composite in Python
        updates = []
        for row in rows:
            edge = dict(row)
            new_co = max(0.0, min(1.0, edge['co_occurrence'] + delta))
            edge['co_occurrence'] = new_co
            new_composite = compute_composite(edge)
            updates.append((new_co, new_composite, str(row['item_a_id']), str(row['item_b_id'])))

        # Batch update
        from psycopg2.extras import execute_batch
        execute_batch(cursor, """
            UPDATE item_compatibility
            SET co_occurrence = %s, composite_score = %s, updated_at = NOW()
            WHERE item_a_id = %s::uuid AND item_b_id = %s::uuid
        """, updates)

    return len(updates)
```

**Integration in outfits.py (all three endpoints):**

```python
# After existing track_outfit_feedback() call:
try:
    from services.compatibility import update_co_occurrence
    edges_updated = update_co_occurrence(outfit_id, action='save', db=db)
    logger.info(f"Updated {edges_updated} compatibility edges for outfit {outfit_id[:8]}")
except Exception as e:
    logger.warning(f"Co-occurrence update failed (non-blocking): {e}")
```

### 3.2 Style Profile Change → Recompute style_fit

**File:** `backend/api/routes/pinterest.py`
**Hook into:** After Pinterest sync completes and style DNA is stored

**File:** `backend/api/routes/profile.py`
**Hook into:** After style dials update (if it changes the style DNA embedding)

```python
# In services/compatibility.py:

def recompute_style_fit(user_id: str, style_dna_embedding: List[float], db) -> int:
    """
    Recompute the style_fit dimension for all edges of a user.
    Called when Pinterest syncs or reference images update the style DNA.

    Uses a single SQL UPDATE with a VALUES join — no per-row round-trips.
    200 items = ~20,000 edges, <50ms.
    """
    items = db.get_user_items(user_id, lifecycle_states=['ACTIVE'])

    # Pre-compute per-item style alignment via cosine similarity.
    # Note: FashionCLIP embeddings are L2-normalized at ingestion time
    # (verified in closet.py upload flow), so dot product == cosine.
    # We normalize here defensively in case an item was ingested
    # before normalization was enforced.
    style_vec = np.array(style_dna_embedding, dtype=np.float32)
    style_norm = np.linalg.norm(style_vec)
    if style_norm > 0:
        style_vec = style_vec / style_norm

    item_alignments = {}
    for item in items:
        emb = item.get('image_embedding')
        if emb:
            emb_vec = np.array(emb, dtype=np.float32)
            emb_norm = np.linalg.norm(emb_vec)
            if emb_norm > 0:
                cosine_sim = float(np.dot(emb_vec / emb_norm, style_vec))
            else:
                cosine_sim = 0.5
            item_alignments[str(item['item_id'])] = max(0.0, min(1.0, cosine_sim))
        else:
            item_alignments[str(item['item_id'])] = 0.5  # neutral

    # Fetch all edge dimensions, compute new style_fit + composite in Python,
    # then batch UPDATE via VALUES join (1 read + 1 write round-trip).
    # Composite is computed via compute_composite() — single source of truth.
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT item_a_id, item_b_id, tone_compat, formality_compat,
                   pattern_compat, boldness_compat, visual_similarity,
                   occasion_overlap, co_occurrence
            FROM item_compatibility
            WHERE user_id = %s AND user_override = FALSE
        """, (user_id,))
        rows = cursor.fetchall()

        if not rows:
            return 0

        # Build (new_style_fit, new_composite, item_a_id, item_b_id) tuples
        updates = []
        for row in rows:
            a_id, b_id = str(row['item_a_id']), str(row['item_b_id'])
            new_fit = min(item_alignments.get(a_id, 0.5), item_alignments.get(b_id, 0.5))
            new_fit = max(0.0, min(1.0, new_fit))

            # Build edge dict with updated style_fit, recompute composite
            edge = dict(row)
            edge['style_fit'] = new_fit
            new_composite = compute_composite(edge)
            updates.append((new_fit, new_composite, a_id, b_id))

        # Single batch UPDATE — 1 round-trip for all edges
        from psycopg2.extras import execute_values
        execute_values(cursor, """
            UPDATE item_compatibility AS ic
            SET style_fit = v.new_fit,
                composite_score = v.new_composite,
                updated_at = NOW()
            FROM (VALUES %s) AS v(new_fit, new_composite, a_id, b_id)
            WHERE ic.item_a_id = v.a_id::uuid AND ic.item_b_id = v.b_id::uuid
        """, updates, template="(%s::real, %s::real, %s, %s)")

    return len(updates)
```

---

## Phase 4: Backfill + Maintenance

### 4.1 Backfill Script

**File to create:** `backend/scripts/backfill_compatibility_graph.py`

Computes edges for all existing users. Run once after deployment, then on-demand if scoring logic changes.

```
Usage:
    python backfill_compatibility_graph.py                    # all users
    python backfill_compatibility_graph.py --user <user_id>   # single user
    python backfill_compatibility_graph.py --dry-run           # count only
```

**Logic:**
1. For each user, get all active items
2. For each unique pair, compute edge via `compute_edge()`
3. Batch insert/upsert into `item_compatibility`
4. Log progress: `User {id}: {n} items → {n*(n-1)/2} edges computed in {t}s`

### 4.2 Composite Weight Tuning

Composite weights live as constants in `services/compatibility.py` (see §1.2 for the full COMPOSITE_WEIGHTS dict with all 8 dimensions).

If weights change, `composite_score` in all existing edges becomes stale. The backfill script handles this — recomputing composite from the stored dimension values is fast (no model calls needed, just weighted sums).

---

## Phase 5: Eura-Facing Features

These features make the graph visible to users through Eura, turning backend compatibility data into a stylist experience.

### 5.1 Outfit Explainability: "Why These Items Work Together"

**File:** `backend/services/compatibility.py`

When Eura presents an outfit, she can explain *why* those items pair well by reading the raw edge dimensions:

```python
def get_edge_explanation(item_a_id: str, item_b_id: str, user_id: str, db) -> Dict:
    """
    Generate a human-readable explanation of why two items are compatible.
    Returns the top contributing dimensions and natural-language reasons.
    """
    a_id, b_id = sorted([item_a_id, item_b_id])
    edge = db.get_edge(a_id, b_id, user_id)
    if not edge:
        return {"explanation": "No compatibility data yet."}

    # Map dimensions to human-readable reasons
    DIMENSION_REASONS = {
        'tone_compat':       ("color harmony", "Their colors work together — {detail}"),
        'formality_compat':  ("formality match", "Similar formality level — neither overdressed nor underdressed"),
        'pattern_compat':    ("pattern balance", "No pattern clash — {detail}"),
        'boldness_compat':   ("visual balance", "Balanced visual intensity — one doesn't overpower the other"),
        'visual_similarity': ("coordinated look", "Visually cohesive — they look like they belong together"),
        'style_fit':         ("matches your style", "Both align with your personal style profile"),
        'occasion_overlap':  ("shared occasions", "Both work for {detail}"),
        'co_occurrence':     ("proven pairing", "You've worn these together before and liked the result"),
    }

    # Sort dimensions by score, take top 2-3 as explanation
    scored = [(k, edge[k]) for k in DIMENSION_REASONS if edge.get(k, 0) > 0.6]
    scored.sort(key=lambda x: x[1], reverse=True)
    top_reasons = [DIMENSION_REASONS[k][1] for k, _ in scored[:3]]

    return {
        "composite_score": edge['composite_score'],
        "top_dimensions": [(k, v) for k, v in scored[:3]],
        "reasons": top_reasons,
    }
```

**Integration:** Eura's outfit presentation can include: "These pair well because they match in formality and complement each other's tones."

### 5.2 Proactive Orphan Surfacing

**File:** `backend/methods/closet_analysis.py` (extends §2.4)

Instead of just flagging orphan items in a static gap report, Eura proactively surfaces them:

```python
def get_orphan_details(user_id: str, db) -> List[Dict]:
    """
    Get orphan items with specific context for Eura to communicate.
    Returns items with their best potential partner layer and
    what kind of item would unlock them.
    """
    orphans = db.get_orphan_items(user_id, threshold=0.3)
    detailed = []
    for item in orphans:
        # Find which layer this item has the weakest connections to
        layer_scores = db.get_item_layer_connectivity(item['item_id'], user_id)
        weakest_layer = min(layer_scores, key=layer_scores.get)
        detailed.append({
            'item': item,
            'weakest_connection': weakest_layer,
            'suggestion': f"A {weakest_layer}-layer item would unlock this piece",
            'potential_outfits': layer_scores,  # how many outfits each layer could unlock
        })
    return detailed
```

**Eura can say:** "Your red blazer doesn't pair well with any of your pants — a pair of dark chinos or navy trousers would unlock it for 4-5 outfits."

### 5.3 User Override: "Never Pair These"

**File:** `backend/services/compatibility.py`

When a user tells Eura "I never want to wear that shirt with those pants," Eura writes directly to the graph:

```python
def set_user_override(item_a_id: str, item_b_id: str, user_id: str,
                      composite: float = 0.0, db=None) -> None:
    """
    Set an explicit user override on an edge.
    Overridden edges are protected from recomputation.

    composite=0.0 means "never pair these"
    composite=1.0 means "always consider these together"
    """
    a_id, b_id = sorted([item_a_id, item_b_id])
    db.execute("""
        UPDATE item_compatibility
        SET composite_score = %s,
            user_override = TRUE,
            updated_at = NOW()
        WHERE item_a_id = %s AND item_b_id = %s AND user_id = %s
    """, (composite, a_id, b_id, user_id))
```

**Guard in recomputation:** All batch recompute functions (`backfill`, `recompute_style_fit`, `store_edges`) must skip edges where `user_override = TRUE`:

```python
# In store_edges():
INSERT INTO item_compatibility (...) VALUES (...)
ON CONFLICT (item_a_id, item_b_id)
DO UPDATE SET ... WHERE item_compatibility.user_override = FALSE;

# In recompute_style_fit():
WHERE user_id = %s AND user_override = FALSE
```

This is stronger than the "negative edges" open decision — it covers both "never pair" (0.0) and "always pair" (1.0) as explicit user preferences that override rule-based scoring.

---

## File Summary

| File | Action | Lines Affected |
|------|--------|---------------|
| `migrations/005_add_compatibility_graph.sql` | **New** | ~35 lines |
| `services/compatibility.py` | **New** | ~350 lines |
| `scripts/backfill_compatibility_graph.py` | **New** | ~80 lines |
| `api/main.py` | Edit | Line 67: add migration |
| `api/routes/closet.py` | Edit | After line 555: add edge computation hook |
| `api/routes/outfits.py` | Edit | 3 hooks: save, delete, favorite |
| `api/routes/pinterest.py` | Edit | After sync: recompute style_fit |
| `services/storage/closet_db.py` | Edit | Add 5 graph query methods (+edge, layer_connectivity) |
| `methods/generation.py` | Edit | `get_candidates_for_layer()`: graph boost + anchor connectivity |
| `methods/generation.py` | Edit | `suggest_complementary_items()`: use graph |
| `methods/closet_analysis.py` | Edit | Add `_analyze_item_connectivity()` + orphan details |

---

## Implementation Order

```
Week 1: Foundation (Phase 1)
├── Day 1: Migration file + compatibility.py (compute_edge with all 8 dimensions)
├── Day 2: compute_edges_for_item + store_edges + closet_db query methods
├── Day 3: Ingestion hook in closet.py + backfill script
└── Day 4: Run backfill for all users, verify edge data

Week 2: Integration (Phase 2 + 3)
├── Day 1: Generation pre-filtering (graph boost + anchor connectivity)
├── Day 2: suggest_complementary_items rewrite
├── Day 3: Closet analysis orphan detection + orphan details
├── Day 4: Feedback hooks (save/like/reject → co_occurrence)
└── Day 5: Pinterest sync → recompute_style_fit

Week 3: Eura Features (Phase 5) + Testing
├── Day 1: get_edge_explanation + set_user_override
├── Day 2: Proactive orphan surfacing (get_orphan_details)
├── Day 3: Test generation quality with graph vs without (A/B comparison)
├── Day 4: Tune composite weights, load test 300-item closets
└── Day 5: Verify cascade cleanup, user_override protection, end-to-end
```

---

## Performance Budget

| Operation | Target | Actual (estimated) |
|-----------|--------|-------------------|
| Compute edges for 1 new item (200 existing) | < 1s | ~500ms |
| Query top-10 partners for 1 item | < 10ms | ~5ms |
| Recompute style_fit for all edges (200 items) | < 100ms | ~50ms |
| Update co_occurrence for 1 outfit (6 pairs) | < 5ms | ~2ms |
| Full backfill for 1 user (200 items) | < 10s | ~5s |
| Generation pre-filter (3 locked items × 10 candidates) | < 20ms | ~10ms |
| Anchor connectivity query (5 candidates) | < 10ms | ~5ms |
| Edge explanation lookup (1 pair) | < 5ms | ~1ms |
| Set user override (1 edge) | < 5ms | ~1ms |

---

## Resolved Design Decisions

These were originally open questions, now resolved in the implementation:

- **Visual similarity same-layer inversion:** `same_layer` boolean on each edge; invert cosine for same-layer pairs so visually distinct items rank higher (see §1.2).
- **style_fit formula:** `min()` instead of product to avoid deflationary scoring (see §1.2).
- **Cold-start dimensions:** Both `co_occurrence` and `occasion_overlap` excluded from composite when 0.0; weight redistributed across active dimensions (see §1.2). Generalizable pattern for any dimension with sparse data.
- **Context-weighted scoring:** Generation pre-filter uses raw edge dimensions with context-specific weights, not `composite_score` (see §2.2). `composite_score` is for fast default queries (complementary items, orphan detection).
- **Negative edges / user overrides:** Resolved via `user_override` flag (see §5.3). Users can explicitly set edges to 0.0 ("never pair") or 1.0 ("always consider"). Protected from recomputation.
- **Save vs like signal strength:** Save (real-world wear) = 0.10 increment. Like (aspirational) = 0.05. Ground truth outweighs bookmarks.
- **Occasion context beyond formality:** 8th dimension `occasion_overlap` via Jaccard similarity of occasion tags (see §1.2). Handles both `occasions` (list) and `occasion` (comma-separated string) formats in semantic_data. Uses cold-start exclusion when data is missing.
- **Weight single source of truth:** All composite recomputation goes through Python `compute_composite()` — no inline SQL weight constants. Prevents silent divergence between write paths.

## Open Decisions

### 1. Composite weights
The starting weights above are reasonable defaults. After TestFlight, analyze which dimension best predicts user save/like behavior and reweight accordingly.

### 2. Graph boost weight in generation
Starting at 15% of final generation score. If too aggressive, good individual items get blocked by low graph scores. If too weak, the graph doesn't improve generation. Tune after initial testing.

### 3. Co-occurrence decay
**Deferred — revisit post-TestFlight.**

The problem is real: a pair worn heavily 6 months ago counts the same as yesterday, which doesn't reflect style drift. But it's unlikely to matter at launch — TestFlight users will have weeks of data, not months, so there's nothing meaningful to decay.

Implementation also conflicts with the pre-computed `composite_score` design. Continuous exponential decay ($e^{-\lambda \cdot \Delta t}$) either means computing decay at query time (invalidating the fast pre-computed value) or running periodic batch rewrites (cron dependency + write amplification). Neither is clean.

**If the data shows the problem** (users report Eura keeps suggesting outfits they used to wear but no longer like), the right fix is a step-function staleness penalty:
1. Add `co_occurrence_last_boosted_at TIMESTAMPTZ` to `item_compatibility`
2. In `compute_composite()`, halve the `co_occurrence` contribution when `co_occurrence_last_boosted_at` is older than 90 days — not continuous decay, just a single threshold
3. `composite_score` stays valid for ~90 days without recomputation — no cron, no read-path changes

That's ~10 lines of change. Build it only if post-TestFlight data says it matters.
