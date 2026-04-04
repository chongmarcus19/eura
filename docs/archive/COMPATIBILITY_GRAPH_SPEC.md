# Compatibility Graph: Technical Onboarding Document

## What Problem Are We Solving?

Mira generates outfits by scoring clothing items against targets (formality, vibes, color palette, weather). Today, every time a user asks for an outfit, the system:

1. Retrieves candidate items per layer slot (base, mid, outer, bottom, feet)
2. Scores every candidate individually against targets
3. Combines candidates into outfits and checks for clashes (pattern, boldness, tone, formality spread)
4. Ranks and returns the best outfit

**The problem:** Step 3 computes item-to-item compatibility from scratch on every single generation call. Two items that clashed yesterday will clash again today — but we recompute the same penalties every time. We also have 4 separate features that all need "what goes with what" and each solves it independently:

| Feature | Current Approach | Limitation |
|---------|-----------------|------------|
| Outfit generation | On-the-fly scoring in 2-phase composition | Recomputes everything per call |
| "What goes with this?" | `top→pants` category mapping + embedding similarity | No real compatibility logic |
| Shopping recommendations | Closet gap analysis → generic item types | Can't say "a navy blazer would unlock 8 outfits" |
| Closet analysis | Category/color/occasion/layer coverage | Can't identify items with no compatible partners |

**The solution:** Pre-compute and store item-to-item compatibility scores in a shared graph structure. All 4 features query the same graph instead of reinventing compatibility checks.

---

## How It Works (High Level)

### The Graph

Every clothing item in a user's closet is a **node**. Between any two items, there's an **edge** with a multi-dimensional compatibility score:

```
┌──────────┐                              ┌──────────┐
│ Navy Tee  │──── edge: {                  │ Dark Jeans│
│ (base)    │   tone: 1.0,     ──────────→ │ (bottom)  │
│           │   formality: 0.9,            │           │
│           │   pattern: 1.0,              │           │
│           │   boldness: 0.95,            │           │
│           │   visual: 0.72,              │           │
│           │   style_fit: 0.85,           │           │
│           │   occasion: 0.67,            │           │
│           │   co_occurrence: 0.0         │           │
│           │ }                            │           │
└──────────┘                              └──────────┘
```

### Edge Dimensions

Each edge carries 8 independent compatibility signals:

| Dimension | What It Measures | Source | Range |
|-----------|-----------------|--------|-------|
| `tone_compat` | Warm/cool/neutral color harmony | `tones_compatible()` rule | 0.0 or 1.0 |
| `formality_compat` | Formality level proximity | `abs(formality_a - formality_b)` | 0.0 – 1.0 |
| `pattern_compat` | Pattern clash risk | Both patterned = low, one or zero = high | 0.0 – 1.0 |
| `boldness_compat` | Visual intensity clash | Same bold dimension = low, different = high | 0.0 – 1.0 |
| `visual_similarity` | FashionCLIP embedding cosine | `cosine(embedding_a, embedding_b)` | 0.0 – 1.0 |
| `style_fit` | Both items match user's style DNA | Min of per-item style alignment | 0.0 – 1.0 |
| `occasion_overlap` | Shared occasion contexts | Jaccard similarity of occasion tags | 0.0 – 1.0 |
| `co_occurrence` | How often worn together | From outfit history + feedback | 0.0 – 1.0 |

**Why multi-dimensional?** A single compatibility number loses context. When generating a formal dinner outfit, we weight `formality_compat` heavily. For a casual weekend outfit, we weight `visual_similarity` and `boldness_compat` more. The consuming feature decides how to weight dimensions for its context.

### When Edges Are Computed

| Event | What Happens |
|-------|-------------|
| User uploads new item | Compute edges between new item and all existing items (~200 pairs, <200ms) |
| User deletes item | Remove all edges involving that item |
| User syncs Pinterest | Recompute `style_fit` dimension for all edges (just cosine products, <10ms) |
| User uploads reference image | Same as Pinterest re-sync — `style_fit` updates |
| User saves/rejects outfit | Update `co_occurrence` for item pairs in that outfit |
| Scoring logic changes | Batch recompute affected dimension(s) via backfill script |

---

## Architecture

### Where It Lives

```
Existing Mira Stack (unchanged)
├── closet_items table (items + embeddings + semantic_data)
├── outfit_items table (which items appeared in which outfits)
├── user_style_dna table (Pinterest/reference-derived style profile)
├── clothing_taxonomy.py (layer rules, flex rules, weather rules)
└── generation.py (outfit composition + scoring)

New Addition
└── item_compatibility table (edges between item pairs)
    ├── item_a_id (UUID, FK → closet_items)
    ├── item_b_id (UUID, FK → closet_items)
    ├── tone_compat (FLOAT)
    ├── formality_compat (FLOAT)
    ├── pattern_compat (FLOAT)
    ├── boldness_compat (FLOAT)
    ├── visual_similarity (FLOAT)
    ├── style_fit (FLOAT)
    ├── occasion_overlap (FLOAT)
    ├── co_occurrence (FLOAT)
    ├── composite_score (FLOAT, weighted sum for fast queries)
    ├── user_override (BOOLEAN, protects explicit user preferences)
    ├── updated_at (TIMESTAMP)
    └── UNIQUE(item_a_id, item_b_id) where item_a_id < item_b_id
```

**No new infrastructure.** This is a Postgres table with indexes. Not Neo4j, not a graph database. At our scale (50–300 items per user, ~20,000 edges max), Postgres handles it trivially.

### How Features Use It

```
                    ┌─────────────────────────┐
                    │  item_compatibility      │
                    │  (shared graph table)     │
                    └────────┬────────────────┘
                             │
          ┌──────────────────┼──────────────────────┐
          │                  │                       │
          ▼                  ▼                       ▼
   Outfit Generation   Complementary Items    Shopping Recs
   ─────────────────   ──────────────────     ────────────
   Pre-filter candidates   "What goes with     "Buying X would
   by edge weight before    this navy tee?"     create 8 new
   cross-product scoring    → top-k neighbors   outfit paths"
                            by composite_score  → graph connectivity
                                                  analysis
          │
          ▼
    Closet Analysis
    ───────────────
    "3 items have no
     compatible partners
     — consider replacing"
```

---

## How It Connects to Existing Systems

### Pinterest Sync & Reference Images

Pinterest and reference images feed the **style profile** (style DNA embedding + dials + color palette). They are NOT closet items and do NOT become graph nodes.

Instead, they influence the `style_fit` edge dimension:

```
Pinterest sync / Reference upload
        │
        ▼
  Style DNA embedding (512-dim FashionCLIP vector)
        │
        ▼
  For each item: style_alignment = cosine(item_embedding, style_dna)
        │
        ▼
  For each edge: style_fit = min(style_alignment_a, style_alignment_b)
```

When a user's style profile changes (new Pinterest sync, new reference image), only the `style_fit` column needs recomputation — the other 6 dimensions are item-intrinsic and unchanged.

### Outfit Generation (2-Phase Composition)

Today's flow with the graph:

```
Phase 1 (Cross-product of required slots):
  BEFORE: Score all base×bottom×feet combinations from scratch
  AFTER:  Pre-filter — only combine items where edge(base_item, bottom_item) > threshold
          Reduces candidate space before expensive scoring

Phase 2 (Greedy attach of optional layers):
  BEFORE: Try every mid/outer candidate, score full outfit
  AFTER:  Only try candidates with high average edge weight to existing outfit items
          Skip candidates that clash with ANY item already chosen
```

The graph doesn't replace scoring — it **prunes the search space** so scoring runs on fewer, better candidates.

### Feedback Loop

When a user saves or rejects an outfit:

```
User saves outfit with items {A, B, C, D}
        │
        ▼
  For each pair (A-B, A-C, A-D, B-C, B-D, C-D):
    co_occurrence += decay_weighted_increment
    (recent saves count more than old ones)

User rejects outfit with items {A, B, C, D}
        │
        ▼
  For each pair:
    co_occurrence -= small_decrement
    (rejection signal is weaker than positive signal)
```

Over time, the graph learns which specific items the user likes to wear together, creating a personalized compatibility model that goes beyond rule-based scoring.

---

## Implementation Levels

We're building this incrementally. Each level delivers standalone value.

### Level 1: Sparse Affinity Cache

**What:** For each item, store its top-10 most compatible partners per layer slot.

**Effort:** Small. New table + computation function + ingestion hook.

**Value:** Transforms `suggest_complementary_items` from dumb category mapping to real compatibility. Speeds up generation candidate pre-filtering.

**Depends on:** Nothing new. Uses existing scoring signals.

### Level 2: Full Rule-Based Graph

**What:** Materialize all 6 rule-based dimensions (tone, formality, pattern, boldness, visual, style_fit) into edges for every item pair.

**Effort:** Medium. Edge computation function + batch builder + integration into generation pre-filtering.

**Value:** All 4 features (generation, complementary items, shopping recs, closet analysis) can query the shared graph. Closet analysis can identify "orphan items" with no good partners.

**Depends on:** Level 1 table schema.

### Level 3: Feedback Reinforcement

**What:** Add `co_occurrence` dimension. Wire outfit save/reject into edge weight updates.

**Effort:** Medium. Hook into existing feedback endpoints + decay/increment logic.

**Value:** Graph becomes personalized. The more a user interacts, the better the graph reflects their actual preferences vs. just rule-based compatibility.

**Depends on:** Level 2 graph exists. Users generating saves/rejects (TestFlight).

---

## Scale & Performance

### Storage

| User's closet size | Unique pairs | Storage (7 floats + IDs per edge) | Notes |
|--------------------|--------------|------------------------------------|-------|
| 50 items | 1,225 | ~60 KB | Small closet |
| 100 items | 4,950 | ~240 KB | Typical user |
| 200 items | 19,900 | ~970 KB | Power user |
| 500 items | 124,750 | ~6 MB | Extreme case |

Even the extreme case is under 10 MB per user. This is trivial for Postgres.

### Computation

| Operation | Time | When |
|-----------|------|------|
| Compute edges for 1 new item (vs 200 existing) | <200ms | On item upload |
| Recompute `style_fit` for all edges (200 items) | <10ms | On Pinterest sync |
| Update `co_occurrence` for 1 outfit (6 pairs) | <1ms | On save/reject |
| Full graph rebuild (200 items, all dimensions) | ~2-3s | Backfill script (rare) |
| Query top-10 compatible items for 1 item | <5ms | Per generation call |

### Comparison to Current System

| Metric | Current | With Graph |
|--------|---------|------------|
| DB queries per generation | 14–18 | 14–18 + 3-6 graph lookups |
| Scoring calls per generation | 100–150 | 50–80 (pre-filtered) |
| Cross-product candidates | All combinations | Only compatible combinations |
| "What goes with this?" quality | Category mapping only | Real compatibility ranking |
| Time to answer "what goes with this?" | ~2s (embedding search) | <50ms (graph lookup) |

---

## What We're NOT Building

- **Graph database (Neo4j, etc.):** Overkill at our scale. A Postgres table with indexes is sufficient for 20K edges per user.
- **Graph Neural Network:** Requires training data we don't have yet. Rule-based edges are the right starting point.
- **Catalog-level graph:** We're modeling per-user closets (50-300 items), not a global fashion catalog (millions of items).
- **Real-time edge computation:** Edges are computed on item upload and updated on feedback. Generation reads pre-computed edges.

---

## Key Signals Already Built

These existing functions compute the exact signals that feed edge weights. The graph materializes their outputs — no new ML or scoring logic needed:

| Signal | Existing Function | File | Used For |
|--------|------------------|------|----------|
| Tone compatibility | `tones_compatible(tone_a, tone_b)` | `color_analysis.py` | `tone_compat` edge |
| Formality distance | `abs(formality_a - formality_b)` | `generation.py:1310` | `formality_compat` edge |
| Pattern clash | Pattern keyword inference + clash check | `generation.py:1326` | `pattern_compat` edge |
| Boldness clash | `calculate_item_boldness()` | `generation.py:2050` | `boldness_compat` edge |
| Visual similarity | `cosine(embedding_a, embedding_b)` | `closet_db.py:306` | `visual_similarity` edge |
| Style alignment | `cosine(item_embedding, style_dna)` | New (trivial) | `style_fit` edge |
| Occasion overlap | Jaccard similarity of `semantic_data.occasions` | `closet_items.semantic_data` | `occasion_overlap` edge |
| Co-occurrence | Count from `outfit_items` table | New (simple query) | `co_occurrence` edge |

---

## Resolved Questions

1. **Edge weight formula:** Weighted sum of 8 dimensions. Generation uses context-weighted raw dimensions (formal targets boost formality_compat). Default queries use pre-computed composite_score. See implementation doc §1.2 and §2.2.

2. **Negative edges:** Resolved via `user_override` flag. Users can tell Eura "never pair these" — sets composite to 0.0, protected from recomputation. See implementation doc §5.3.

## Open Questions

1. **Cross-user insights (future):** Could aggregate compatibility patterns across users improve edge predictions? (e.g., "globally, navy + khaki scores well")

2. **Edge staleness policy:** How long before edges are considered stale? Recompute on every generation call if `updated_at` is older than X?

---

## Summary

The compatibility graph is a **caching and unification layer** — it materializes item-to-item compatibility scores that we already compute on-the-fly, stores them in a shared table, and lets all features query the same source of truth. It doesn't require new ML models, new infrastructure, or new scoring logic. The main effort is plumbing: computing edges at the right times, storing them efficiently, and wiring the 4 consuming features to read from the graph instead of recomputing from scratch.
