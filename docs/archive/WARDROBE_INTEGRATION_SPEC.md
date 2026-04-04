# Wardrobe Integration Logic — Implementation Specification

**Version:** 1.1
**Date:** February 7, 2026
**Status:** Ready for Implementation
**Last Updated:** After design review addressing thresholds, 2-item limitation, prototypes, and caching

---

## Executive Summary

This feature transforms Mira from an outfit generator into a **holistic wardrobe advisor**. Instead of treating items in isolation, Mira will understand how items work together as a **system**, answering:

1. **"Can I make 5+ outfits with this item?"** (shopping use case)
2. **"Which items in my closet are underused?"** (orphan detection)
3. **"What should I buy to unlock the most new outfits?"** (strategic gap recommendations)

This aligns with the business goal **"shop less, buy better"** and integrates with:
- **In-person shopping:** Point Mira at an item → see what you can wear it with
- **Online shopping:** Upload screenshots → same analysis
- **Mira Mart:** Each product shows integration score + outfit previews

---

## Business Context

### Problem
Users buy items that become **orphans** — pieces with nothing to pair with. Current outfit generation treats the closet as isolated items rather than a coordinated system.

### Solution
Wardrobe Integration Logic treats the closet **holistically**:
- Scores items by how many outfits they enable
- Detects underused pieces and suggests rescue pairings
- Shows outfit unlock projections for gap recommendations

### Key Constraint
**No LLM calls in the hot path.** All scoring is deterministic using existing pure-Python functions. This keeps latency <100ms for in-store shopping scenarios.

---

## Architecture

### Core Components

```
┌─────────────────────────────────────────────────────────┐
│           Wardrobe Integration System                    │
├─────────────────────────────────────────────────────────┤
│                                                           │
│  ┌──────────────────┐  ┌──────────────────┐            │
│  │ IntegrationScorer│  │  OrphanDetector  │            │
│  │                  │  │                  │            │
│  │ • Pair candidate │  │ • Count outfit   │            │
│  │   with closet    │  │   appearances    │            │
│  │ • Score outfits  │  │ • Find rescue    │            │
│  │ • Return viable  │  │   pairings       │            │
│  │   count          │  │                  │            │
│  └──────────────────┘  └──────────────────┘            │
│                                                           │
│  ┌──────────────────────────────────────────────────┐   │
│  │      StrategicGapRecommender                      │   │
│  │                                                    │   │
│  │ • Take existing gaps from ClosetGapAnalyzer      │   │
│  │ • Build hypothetical prototype items             │   │
│  │ • Score integration with IntegrationScorer       │   │
│  │ • Attach outfit unlock counts to gaps            │   │
│  └──────────────────────────────────────────────────┘   │
│                                                           │
└─────────────────────────────────────────────────────────┘
                              │
                              ▼
                ┌─────────────────────────────┐
                │  Existing Infrastructure    │
                ├─────────────────────────────┤
                │ • score_outfit_against_     │
                │   targets() [generation.py] │
                │ • score_item_against_       │
                │   targets() [generation.py] │
                │ • ClosetGapAnalyzer         │
                │   [closet_analysis.py]      │
                └─────────────────────────────┘
```

### Reused Infrastructure

All scoring uses **existing deterministic functions** (no LLM calls):

| Function | Location | Purpose |
|----------|----------|---------|
| `score_outfit_against_targets()` | [generation.py:1149](../backend/methods/generation.py#L1149) | Outfit coherence checks (formality spread, tone clash, pattern limit) |
| `score_item_against_targets()` | [generation.py:685](../backend/methods/generation.py#L685) | Per-item scoring (formality, vibe, palette, profile) |
| `infer_formality_from_semantics()` | [generation.py:343](../backend/methods/generation.py#L343) | Derive formality from item properties |
| `infer_vibes_from_semantics()` | [generation.py:389](../backend/methods/generation.py#L389) | Derive vibes from item properties |
| `tones_compatible()` | [color_analysis.py:55](../backend/services/computer_vision/color_analysis.py#L55) | Check warm/cool tone compatibility |

---

## Feature 1: Integration Scoring

### Use Cases

#### 1. Shopping In-Person
```
User → points Mira camera at item in store
     → computer vision extracts properties (category, color, formality)
     → IntegrationScorer tests against closet
     → shows: "You can make 12 outfits with this!"
     → displays top 5 outfit previews
```

#### 2. Online Shopping
```
User → uploads screenshot of product
     → same extraction + scoring
     → same outfit previews
```

#### 3. Closet Audit
```
User → selects existing closet item
     → "How versatile is this item?"
     → shows integration score + outfit count
```

#### 4. Mira Mart
```
Mart product card shows:
     → Integration Score: 0.85 (85%)
     → "Pairs with 14 items in your closet"
     → [Outfit preview thumbnails]
```

### Algorithm: `IntegrationScorer.score_item_integration()`

```python
def score_item_integration(
    candidate_item: Dict,       # Item to test
    user_id: str,
    db: ClosetDatabase,
    user_profile: Optional[Dict] = None,
    target_outfit_count: int = 5,    # "Can I make 5+ outfits?"
    max_pairs_to_test: int = 50      # Performance limit
) -> Dict
```

**Step-by-step:**

1. **Identify complementary categories**
   ```python
   candidate_category = candidate_item['category']  # e.g., "top"
   complementary = COMPLEMENTARY_CATEGORIES[candidate_category]  # ["pants", "skirt", "shorts"]
   ```

2. **Fetch complementary items**
   ```python
   # Lightweight query (no images/embeddings)
   partners = db.get_items_by_category(user_id, "pants", lifecycle_states=["ACTIVE"])
   # Sort by formality proximity (cheap heuristic for better early results)
   partners.sort(key=lambda p: abs(p.formality - candidate.formality))
   ```

3. **Generate neutral targets** (no LLM)
   ```python
   targets = {
       "target_formality": candidate.semantic_data.formality,
       "target_vibes": candidate.semantic_data.vibes,
       "target_palette": [candidate.color, "black", "white", "gray"],
       "occasion": infer_occasion_from_formality(candidate.formality),
       "season": "All seasons",
       "weather": "Mild"
   }
   ```

4. **Test pairs with quick filters**
   ```python
   viable_outfits = []
   for partner in partners[:max_pairs_to_test]:
       # Quick filter 1: Tone compatibility
       if candidate.tone == "warm" and partner.tone == "cool":
           continue  # Skip warm+cool clash

       # Quick filter 2: Formality spread
       if abs(candidate.formality - partner.formality) > 4:
           continue  # Skip mismatched formality

       # Full scoring (reuses existing function)
       outfit_score = score_outfit_against_targets(
           [candidate, partner], targets, user_profile
       )

       if outfit_score.composite_score >= 0.45 and outfit_score.coherence_score >= 0.5:
           viable_outfits.append({
               "items": [candidate, partner],
               "score": outfit_score.composite_score,
               "coherence": outfit_score.coherence_score
           })

       # Early termination
       if len(viable_outfits) >= target_outfit_count * 2:
           break
   ```

5. **Calculate integration score**
   ```python
   integration_score = min(1.0, len(viable_outfits) / target_outfit_count)
   # Examples:
   #   12 outfits / 5 target = 1.0 (capped)
   #   3 outfits / 5 target = 0.6
   #   0 outfits / 5 target = 0.0
   ```

6. **Return results**
   ```python
   return {
       "integrationScore": 0.8,
       "viableOutfitCount": 12,
       "targetMet": True,
       "viableOutfits": viable_outfits[:5],  # Top 5 previews
       "bestPairings": extract_top_3_partners(viable_outfits),
       "verdict": "Great addition! Pairs well with 12 items in your closet."
   }
   ```

### Performance Analysis

**Scenario:** 100-item closet, candidate is a top

- Complementary category: pants (~30 items)
- Quick filters eliminate ~40% → ~18 full scores
- Each `score_outfit_against_targets` call: ~0.1ms (pure math, no IO)
- Total scoring: ~2ms
- DB queries: ~50ms
- **Total latency: ~52ms** ✅ Well within in-store budget

### Design Considerations & Trade-offs

#### 1. **Two-Item Outfits Only**
**Current Limitation:** Algorithm tests `[candidate, partner]` pairs only — no third items (shoes, outerwear, accessories).

**Impact:**
- "12 outfits" means "12 two-piece combinations" (top + bottom)
- Integration scores will be lower than full 3-4 piece outfits
- Users might expect complete outfits

**Mitigation:**
- **UI Clarity:** Display "Pairs with 12 bottoms" instead of "Makes 12 outfits"
- **Future Expansion:** When `generation.py` adds support for shoes/outerwear (currently TODO line 2649), this algorithm naturally extends by adding a third scoring loop
- **Adjust Expectations:** Document in UI that integration score reflects 2-piece combinations

**Why This Is Acceptable:**
- Phase 1 focuses on core pairing logic (top↔bottom)
- Most outfit incompatibility stems from top+bottom mismatch
- Shoes/outerwear are often versatile (black shoes work with many outfits)

#### 2. **Scoring Thresholds**
```python
if outfit_score.composite_score >= 0.45 and outfit_score.coherence_score >= 0.5:
```

**Current Values:**
- `composite_score >= 0.45` — accepts outfits scoring 45%+ on formality, vibe, palette alignment
- `coherence_score >= 0.5` — requires 50%+ on tone compatibility, formality spread, pattern balance

**Rationale:**
- 0.45 composite is relatively permissive (allows some style flexibility)
- 0.5 coherence blocks obvious mismatches (warm+cool, gym+formal)

**Context-Dependent Adjustments:**
```python
# Shopping scenario: stricter (user buying new item)
min_composite = 0.50
min_coherence = 0.55

# Orphan rescue: more permissive (help underused items)
min_composite = 0.40
min_coherence = 0.45

# Seasonal items: lower bar (winter coats naturally have fewer pairings)
if item.season in ["winter", "summer"] and item.category == "outerwear":
    min_composite = 0.35
```

**Recommendation:** Start with 0.45/0.5, then adjust based on real user data and A/B testing.

#### 3. **Caching Strategy**
**Problem:** Same item integration could be scored multiple times (user refreshes, different sessions).

**Solution:**
```python
# Cache key format
cache_key = f"integration:{user_id}:{item_hash}:{closet_version}"

# item_hash = hash of (category, color, formality, vibes, tone)
# closet_version = incremented when user adds/removes items

# Cache TTL: 1 hour
# Invalidation: When user's closet changes (item added/removed/archived)
```

**Benefits:**
- Mart browsing: cached scores load instantly
- Multi-session use: shopping across days reuses cache
- Performance: Reduces DB load by 80%+ for repeat queries

**Implementation:** Use Redis or in-memory LRU cache with 1000-item limit per user.

#### 4. **Complementary Categories**
```python
COMPLEMENTARY_CATEGORIES = {
    "top": ["pants", "skirt", "shorts", "jeans"],
    "pants": ["top"],
    "skirt": ["top"],
    "shorts": ["top"],
    "jeans": ["top"],
    "dress": [],  # Dresses are standalone (no pairing needed for 2-item logic)
    # Future: Add when multi-item support lands
    # "outerwear": ["top", "dress"],  # Layering
    # "shoes": ["top", "pants", "dress"],  # Universal
}
```

**Dress Handling:**
- Current: Integration score = 0 (no complementary items)
- Alternative: Score dresses against outerwear/shoes if that data exists
- **Recommendation:** Return explicit message: "Dresses are standalone items — no pairing analysis needed"

#### 5. **Confidence Scores**
**Addition:** Indicate reliability of integration score based on closet size.

```python
def calculate_confidence(closet_item_count, complementary_count):
    """
    Low confidence: <15 total items or <5 complementary items
    Medium confidence: 15-40 items
    High confidence: 40+ items with 10+ complementary
    """
    if closet_item_count < 15 or complementary_count < 5:
        return "low"
    elif closet_item_count < 40:
        return "medium"
    else:
        return "high"
```

**Response:**
```json
{
    "integrationScore": 0.85,
    "confidence": "high",
    "confidenceReason": "Based on 45 items in your closet (12 pants)"
}
```

#### 6. **Negative Feedback for Low Scores**
**When integration_score < 0.5**, provide actionable guidance:

```json
{
    "integrationScore": 0.3,
    "viableOutfitCount": 2,
    "targetMet": false,
    "conflicts": [
        "Warm-toned item — most of your closet is cool-toned",
        "Very formal (8/10) — you have mostly casual items (3-5/10)"
    ],
    "alternatives": [
        "Try navy instead of burgundy → pairs with 8 more items",
        "Try a casual fit instead → matches your closet better"
    ],
    "verdict": "Limited versatility. Only pairs with 2 items in your closet."
}
```

**Implementation:** Add `_generate_conflict_reasons()` method that analyzes:
- Tone mismatch percentage (candidate vs. closet average)
- Formality gap (candidate vs. closet formality distribution)
- Color isolation (candidate color absent from closet palette)

### API Endpoint

```http
POST /closet/integration-score
Content-Type: application/json
Authorization: Bearer <token>

{
  // Option A: Existing item
  "itemId": "uuid-here",

  // Option B: Hypothetical item (shopping scenario)
  "category": "top",
  "color": "navy",
  "formality": 6,
  "vibes": ["classic", "polished"],
  "tone": "cool",
  "pattern": "solid",
  "material": "cotton",
  "baseType": "dress shirt",

  // Common
  "targetOutfitCount": 5
}
```

**Response:**
```json
{
  "success": true,
  "data": {
    "integrationScore": 0.85,
    "viableOutfitCount": 14,
    "targetMet": true,
    "viableOutfits": [
      {
        "items": [
          {"id": "...", "category": "top", "color": "navy", ...},
          {"id": "...", "category": "pants", "color": "gray", ...}
        ],
        "score": 0.78,
        "coherence": 0.85
      },
      // ... 4 more
    ],
    "bestPairings": [
      {"id": "...", "category": "pants", "color": "charcoal", "name": "Charcoal Dress Pants"},
      {"id": "...", "category": "pants", "color": "khaki", "name": "Khaki Chinos"},
      {"id": "...", "category": "jeans", "color": "indigo", "name": "Dark Wash Jeans"}
    ],
    "verdict": "Excellent choice! This item pairs well with 14 items in your closet."
  }
}
```

---

## Feature 2: Orphan Detection

### Use Case
Identify items that appear in fewer than 2 saved outfits and suggest "rescue" pairings.

### Algorithm: `OrphanDetector.detect_orphans()`

```python
def detect_orphans(
    user_id: str,
    db: ClosetDatabase,
    threshold: int = 2,                     # Items in <2 outfits are orphans
    include_rescue_suggestions: bool = True,
    max_rescue_per_item: int = 3,
    user_profile: Optional[Dict] = None
) -> Dict
```

**Step-by-step:**

1. **Query outfit appearance counts** (single SQL query)
   ```sql
   SELECT ci.item_id, ci.category, ci.color, ci.semantic_data,
          COUNT(oi.outfit_id) as outfit_count
   FROM closet_items ci
   LEFT JOIN outfit_items oi ON ci.item_id = oi.item_id
   LEFT JOIN outfits o ON oi.outfit_id = o.outfit_id AND o.user_id = %s
   WHERE ci.user_id = %s AND ci.lifecycle_state = 'ACTIVE'
   GROUP BY ci.item_id
   ORDER BY outfit_count ASC
   ```

2. **Filter orphans**
   ```python
   orphans = [item for item in items if item.outfit_count < threshold]
   ```

3. **Generate rescue suggestions** (optional)
   ```python
   for orphan in orphans:
       # Reuse IntegrationScorer logic
       rescue_outfits = score_item_integration(
           orphan, user_id, db, user_profile, target_outfit_count=3
       ).viable_outfits[:max_rescue_per_item]

       orphan['rescue_outfits'] = rescue_outfits
   ```

4. **Calculate health verdict**
   ```python
   orphan_percentage = (len(orphans) / total_items) * 100

   if orphan_percentage < 10:
       verdict = "Healthy closet! Most items are well-utilized."
   elif orphan_percentage < 25:
       verdict = f"{len(orphans)} items ({orphan_percentage:.0f}%) are underused — consider these outfit pairings"
   else:
       verdict = f"High orphan rate ({orphan_percentage:.0f}%) — review items for donation or try new pairings"
   ```

### API Endpoint

```http
GET /closet/orphans?includeRescue=true&threshold=2
Authorization: Bearer <token>
```

**Response:**
```json
{
  "success": true,
  "data": {
    "orphanCount": 5,
    "totalItems": 40,
    "orphanPercentage": 12.5,
    "healthVerdict": "5 items (12%) are underused — consider these outfit pairings",
    "orphans": [
      {
        "item": {
          "id": "...",
          "category": "top",
          "color": "burgundy",
          "name": "Burgundy Sweater"
        },
        "outfitCount": 0,
        "rescueOutfits": [
          {
            "items": [...],
            "score": 0.72
          },
          // ... 2 more
        ]
      },
      // ... 4 more orphans
    ]
  }
}
```

---

## Feature 3: Strategic Gap Recommendations

### Use Case
Extend existing gap analysis with **outfit unlock projections**:
> "You need versatile trousers — **would unlock 8 new outfits**"

### Algorithm: `StrategicGapRecommender.enrich_gaps_with_outfit_projections()`

```python
def enrich_gaps_with_outfit_projections(
    gap_report: Dict,           # Output from ClosetGapAnalyzer
    user_id: str,
    db: ClosetDatabase,
    user_profile: Optional[Dict] = None,
    max_gaps_to_enrich: int = 5
) -> Dict
```

**Step-by-step:**

1. **Take existing gap analysis**
   ```python
   # Use existing ClosetGapAnalyzer (already deployed)
   analyzer = ClosetGapAnalyzer()
   gap_report = analyzer.analyze_closet_gaps(user_id, db, style_dna, user_preferences)
   # Returns: {gaps: [...], overallScore: 75, ...}
   ```

2. **For each top gap, build hypothetical prototype**
   ```python
   # Example: "formal pants" gap
   gap = {
       "type": "subcategory",
       "category": "pants",
       "subcategory": "formal",
       "severity": "high",
       "description": "Only 0 formal pants - need 2 more"
   }

   # Look up prototype from predefined table
   prototype = GAP_PROTOTYPES[("pants", "formal")]
   # Returns:
   {
       "category": "pants",
       "color": "navy",
       "semantic_data": {
           "formality": 7,
           "vibes": ["polished", "classic", "professional"],
           "tone": "cool",
           "pattern": "solid",
           "material": "wool blend",
           "base_type": "dress pants"
       }
   }
   ```

3. **Score prototype integration**
   ```python
   integration_result = IntegrationScorer().score_item_integration(
       prototype, user_id, db, user_profile, target_outfit_count=10
   )
   # Returns: {integrationScore: 0.75, viableOutfitCount: 8, viableOutfits: [...]}
   ```

4. **Attach to gap**
   ```python
   gap["outfitUnlockCount"] = integration_result.viableOutfitCount  # 8
   gap["previewOutfits"] = integration_result.viableOutfits[:3]
   gap["integrationScore"] = integration_result.integrationScore    # 0.75
   ```

5. **Return enriched report**
   ```python
   # Original gap_report is modified in-place
   return gap_report
   ```

### Prototype Table (Comprehensive)

**Design Goal:** Conservative, versatile items that work with most closets. Neutral colors preferred.

```python
GAP_PROTOTYPES = {
    # ============ PANTS ============
    ("pants", "formal"): {
        "category": "pants",
        "color": "navy",
        "semantic_data": {
            "formality": 7,
            "vibes": ["polished", "classic", "professional"],
            "tone": "cool",
            "pattern": "solid",
            "material": "wool blend",
            "base_type": "dress pants"
        }
    },
    ("pants", "casual"): {
        "category": "pants",
        "color": "indigo",
        "semantic_data": {
            "formality": 4,
            "vibes": ["casual", "versatile", "everyday"],
            "tone": "cool",
            "pattern": "solid",
            "material": "denim",
            "base_type": "jeans"
        }
    },
    ("pants", "athletic"): {
        "category": "pants",
        "color": "black",
        "semantic_data": {
            "formality": 2,
            "vibes": ["athletic", "comfortable", "casual"],
            "tone": "neutral",
            "pattern": "solid",
            "material": "polyester blend",
            "base_type": "joggers"
        }
    },
    ("pants", "shorts"): {
        "category": "pants",
        "color": "khaki",
        "semantic_data": {
            "formality": 3,
            "vibes": ["casual", "summer", "relaxed"],
            "tone": "warm",
            "pattern": "solid",
            "material": "cotton",
            "base_type": "chino shorts"
        }
    },

    # ============ TOPS ============
    ("top", "shirts"): {
        "category": "top",
        "color": "white",
        "semantic_data": {
            "formality": 6,
            "vibes": ["classic", "versatile", "polished"],
            "tone": "neutral",
            "pattern": "solid",
            "material": "cotton",
            "base_type": "dress shirt"
        }
    },
    ("top", "tees"): {
        "category": "top",
        "color": "black",
        "semantic_data": {
            "formality": 3,
            "vibes": ["casual", "minimal", "versatile"],
            "tone": "neutral",
            "pattern": "solid",
            "material": "cotton",
            "base_type": "t-shirt"
        }
    },
    ("top", "tanks"): {
        "category": "top",
        "color": "white",
        "semantic_data": {
            "formality": 2,
            "vibes": ["casual", "athletic", "summer"],
            "tone": "neutral",
            "pattern": "solid",
            "material": "cotton",
            "base_type": "tank top"
        }
    },
    ("top", "knitwear"): {
        "category": "top",
        "color": "gray",
        "semantic_data": {
            "formality": 5,
            "vibes": ["cozy", "casual", "layered"],
            "tone": "neutral",
            "pattern": "solid",
            "material": "cotton blend",
            "base_type": "sweater"
        }
    },
    ("top", "outerwear"): {
        "category": "top",
        "color": "navy",
        "semantic_data": {
            "formality": 6,
            "vibes": ["polished", "professional", "classic"],
            "tone": "cool",
            "pattern": "solid",
            "material": "wool blend",
            "base_type": "blazer"
        }
    },

    # ============ DRESSES ============
    ("dress", "casual"): {
        "category": "dress",
        "color": "navy",
        "semantic_data": {
            "formality": 4,
            "vibes": ["casual", "feminine", "comfortable"],
            "tone": "cool",
            "pattern": "solid",
            "material": "cotton",
            "base_type": "sundress"
        }
    },
    ("dress", "formal"): {
        "category": "dress",
        "color": "black",
        "semantic_data": {
            "formality": 8,
            "vibes": ["elegant", "sophisticated", "classic"],
            "tone": "neutral",
            "pattern": "solid",
            "material": "polyester",
            "base_type": "cocktail dress"
        }
    },
    ("dress", "work"): {
        "category": "dress",
        "color": "charcoal",
        "semantic_data": {
            "formality": 7,
            "vibes": ["professional", "polished", "classic"],
            "tone": "cool",
            "pattern": "solid",
            "material": "ponte knit",
            "base_type": "sheath dress"
        }
    },

    # ============ SKIRTS ============
    ("skirt", "casual"): {
        "category": "skirt",
        "color": "denim",
        "semantic_data": {
            "formality": 3,
            "vibes": ["casual", "relaxed", "everyday"],
            "tone": "cool",
            "pattern": "solid",
            "material": "denim",
            "base_type": "denim skirt"
        }
    },
    ("skirt", "formal"): {
        "category": "skirt",
        "color": "black",
        "semantic_data": {
            "formality": 7,
            "vibes": ["professional", "polished", "classic"],
            "tone": "neutral",
            "pattern": "solid",
            "material": "wool blend",
            "base_type": "pencil skirt"
        }
    },

    # ============ SHOES ============
    ("shoes", "athletic"): {
        "category": "shoes",
        "color": "white",
        "semantic_data": {
            "formality": 2,
            "vibes": ["athletic", "casual", "comfortable"],
            "tone": "neutral",
            "pattern": "solid",
            "material": "synthetic",
            "base_type": "sneakers"
        }
    },
    ("shoes", "casual"): {
        "category": "shoes",
        "color": "brown",
        "semantic_data": {
            "formality": 4,
            "vibes": ["casual", "versatile", "everyday"],
            "tone": "warm",
            "pattern": "solid",
            "material": "leather",
            "base_type": "loafers"
        }
    },
    ("shoes", "formal"): {
        "category": "shoes",
        "color": "black",
        "semantic_data": {
            "formality": 8,
            "vibes": ["professional", "polished", "formal"],
            "tone": "neutral",
            "pattern": "solid",
            "material": "leather",
            "base_type": "dress shoes"
        }
    },
    ("shoes", "boots"): {
        "category": "shoes",
        "color": "brown",
        "semantic_data": {
            "formality": 5,
            "vibes": ["versatile", "classic", "layered"],
            "tone": "warm",
            "pattern": "solid",
            "material": "leather",
            "base_type": "ankle boots"
        }
    },

    # ============ SEASONAL GAPS ============
    ("top", "winter_outerwear"): {
        "category": "top",
        "color": "black",
        "semantic_data": {
            "formality": 5,
            "vibes": ["warm", "layered", "winter"],
            "tone": "neutral",
            "pattern": "solid",
            "material": "down",
            "base_type": "puffer coat",
            "season": "winter"
        }
    },
    ("top", "summer_light"): {
        "category": "top",
        "color": "white",
        "semantic_data": {
            "formality": 3,
            "vibes": ["light", "summer", "casual"],
            "tone": "neutral",
            "pattern": "solid",
            "material": "linen",
            "base_type": "linen shirt",
            "season": "summer"
        }
    },
}

# Fallback generic prototypes by category (when no specific subcategory match)
GENERIC_PROTOTYPES = {
    "pants": ("pants", "casual"),  # Default to jeans
    "top": ("top", "tees"),        # Default to basic tee
    "dress": ("dress", "casual"),
    "skirt": ("skirt", "casual"),
    "shoes": ("shoes", "casual"),
}
```

**Usage:**
1. Gap analyzer detects: `("pants", "formal")` gap
2. Lookup: `GAP_PROTOTYPES[("pants", "formal")]` → navy dress pants prototype
3. Score prototype integration: "Would pair with 8 tops"
4. Attach to gap: `gap["outfitUnlockCount"] = 8`

**Maintenance:**
- Add prototypes as new subcategories emerge from user data
- Adjust formality/vibes based on scoring performance
- Keep colors neutral (black/white/navy/gray) for broad compatibility

### API Endpoint

```http
GET /closet/gaps/enriched
Authorization: Bearer <token>
```

**Response:**
```json
{
  "success": true,
  "data": {
    "overallScore": 72,
    "summary": "Your closet is solid, but could use more formal pants",
    "gaps": [
      {
        "type": "subcategory",
        "category": "pants",
        "subcategory": "formal",
        "severity": "high",
        "description": "Only 0 formal pants - need 2 more",
        "recommendations": ["navy dress pants", "charcoal trousers"],
        "impact": "Missing formal pants limits outfit versatility",
        "priorityScore": 85,
        // NEW FIELDS:
        "outfitUnlockCount": 8,
        "integrationScore": 0.75,
        "previewOutfits": [
          {
            "items": [
              {"category": "pants", "color": "navy", "name": "Navy Dress Pants (prototype)"},
              {"id": "...", "category": "top", "color": "white", "name": "White Oxford Shirt"}
            ],
            "score": 0.82
          },
          // ... 2 more previews
        ]
      },
      // ... more gaps
    ],
    "strengths": ["Great top variety (5 types)", "Good color diversity (8 colors)"],
    "nextPurchases": ["Navy dress pants (formal occasions) — unlocks 8 outfits", ...]
  }
}
```

---

## Implementation Details

### File Structure

```
backend/
├── methods/
│   ├── wardrobe_integration.py      ← NEW: Core logic (3 classes)
│   ├── closet_analysis.py           ← Existing (reused)
│   └── generation.py                 ← Existing (scoring functions reused)
├── services/
│   └── storage/
│       └── closet_db.py              ← EXTEND: 2 new query methods
├── api/
│   ├── routes/
│   │   └── closet.py                 ← EXTEND: 3 new endpoints
│   └── schemas.py                    ← EXTEND: New request/response models
└── tests/
    └── test_wardrobe_integration.py  ← NEW: Test suite
```

### Database Changes

**New methods in `ClosetDatabase` class:**

```python
def get_item_outfit_counts(self, user_id: str) -> List[Dict]:
    """
    Get outfit appearance count for all items.
    Single SQL query with LEFT JOIN to include items with 0 appearances.

    Returns: [{"item_id": "...", "category": "...", "outfit_count": 3}, ...]
    """
    query = """
        SELECT ci.item_id, ci.category, ci.color, ci.semantic_data,
               COUNT(oi.outfit_id) as outfit_count
        FROM closet_items ci
        LEFT JOIN outfit_items oi ON ci.item_id = oi.item_id
        LEFT JOIN outfits o ON oi.outfit_id = o.outfit_id AND o.user_id = %s
        WHERE ci.user_id = %s AND ci.lifecycle_state = 'ACTIVE'
        GROUP BY ci.item_id, ci.category, ci.color, ci.semantic_data
        ORDER BY outfit_count ASC, ci.created_at DESC
    """

def get_items_by_category(
    self, user_id: str, category: str,
    lifecycle_states: List[str] = None
) -> List[Dict]:
    """
    Lightweight query for category filtering.
    Excludes image_data and embeddings for performance.

    Returns: [{"item_id": "...", "category": "...", "semantic_data": {...}}, ...]
    """
    query = """
        SELECT item_id, category, color, style, semantic_data, subcategory
        FROM closet_items
        WHERE user_id = %s AND category = %s
              AND lifecycle_state = ANY(%s)
        ORDER BY created_at DESC
    """
```

### API Schemas

**Request/Response models in `schemas.py`:**

```python
# ============================================
# WARDROBE INTEGRATION SCHEMAS
# ============================================

class IntegrationScoreRequest(BaseModel):
    """Request to score item integration."""
    # Option A: Existing item
    item_id: Optional[str] = Field(None, alias="itemId")
    # Option B: Hypothetical item (shopping)
    category: Optional[str] = None
    color: Optional[str] = None
    formality: Optional[int] = Field(None, ge=1, le=10)
    vibes: Optional[List[str]] = None
    tone: Optional[str] = None  # warm/cool/neutral
    pattern: Optional[str] = None
    material: Optional[str] = None
    base_type: Optional[str] = Field(None, alias="baseType")
    # Common
    target_outfit_count: int = Field(5, ge=1, le=20, alias="targetOutfitCount")

    class Config:
        populate_by_name = True

class ItemSummary(BaseModel):
    """Lightweight item for responses."""
    id: str
    category: str
    color: Optional[str]
    name: Optional[str]
    image_url: Optional[str] = Field(None, alias="imageUrl")
    formality: Optional[int]

    class Config:
        populate_by_name = True

class OutfitPreview(BaseModel):
    """Lightweight outfit preview."""
    items: List[ItemSummary]
    score: float
    coherence: float

class IntegrationScoreResponse(BaseModel):
    """Response for integration scoring."""
    integration_score: float = Field(alias="integrationScore")
    viable_outfit_count: int = Field(alias="viableOutfitCount")
    target_met: bool = Field(alias="targetMet")
    viable_outfits: List[OutfitPreview] = Field(alias="viableOutfits")
    best_pairings: List[ItemSummary] = Field(alias="bestPairings")
    verdict: str

    class Config:
        populate_by_name = True

class OrphanItem(BaseModel):
    """Orphan item with rescue suggestions."""
    item: ItemSummary
    outfit_count: int = Field(alias="outfitCount")
    rescue_outfits: List[OutfitPreview] = Field(default_factory=list, alias="rescueOutfits")

    class Config:
        populate_by_name = True

class OrphanDetectionResponse(BaseModel):
    """Response for orphan detection."""
    orphan_count: int = Field(alias="orphanCount")
    total_items: int = Field(alias="totalItems")
    orphan_percentage: float = Field(alias="orphanPercentage")
    orphans: List[OrphanItem]
    health_verdict: str = Field(alias="healthVerdict")

    class Config:
        populate_by_name = True

class EnrichedGapResponse(BaseModel):
    """Gap with outfit unlock projections."""
    # Existing fields from ClosetGapAnalyzer
    type: str
    category: str
    subcategory: Optional[str] = None
    severity: str
    description: str
    recommendations: List[str]
    impact: str
    priority_score: int = Field(alias="priorityScore")
    # NEW integration fields
    outfit_unlock_count: int = Field(0, alias="outfitUnlockCount")
    preview_outfits: List[OutfitPreview] = Field(default_factory=list, alias="previewOutfits")
    integration_score: float = Field(0.0, alias="integrationScore")

    class Config:
        populate_by_name = True
```

### API Endpoints

**Three new routes in `/closet`:**

```python
@router.post("/closet/integration-score", response_model=ApiResponse)
async def score_item_integration(
    body: IntegrationScoreRequest,
    current_user: dict = Depends(get_current_user)
):
    """Score how well an item integrates with closet."""
    if not USE_WARDROBE_INTEGRATION:
        raise HTTPException(status_code=404, detail="Feature not enabled")

    # Rate limiting
    if rate_limiter.is_rate_limited(f"integration:{current_user['user_id']}"):
        raise HTTPException(status_code=429)

    # Build candidate item from request
    if body.item_id:
        candidate = db.get_item(body.item_id)
    else:
        candidate = {
            "category": body.category,
            "color": body.color,
            "semantic_data": {
                "formality": body.formality,
                "vibes": body.vibes,
                "tone": body.tone,
                "pattern": body.pattern,
                "material": body.material,
                "base_type": body.base_type
            }
        }

    # Run scoring
    scorer = IntegrationScorer()
    result = await loop.run_in_executor(
        None,
        scorer.score_item_integration,
        candidate, current_user["user_id"], db, user_profile, body.target_outfit_count
    )

    return {"success": True, "data": result}


@router.get("/closet/orphans", response_model=ApiResponse)
async def get_orphan_items(
    include_rescue: bool = Query(True, alias="includeRescue"),
    threshold: int = Query(2, ge=1, le=10),
    current_user: dict = Depends(get_current_user)
):
    """Detect orphan items with rescue suggestions."""
    if not USE_WARDROBE_INTEGRATION:
        raise HTTPException(status_code=404)

    detector = OrphanDetector()
    result = await loop.run_in_executor(
        None,
        detector.detect_orphans,
        current_user["user_id"], db, threshold, include_rescue
    )

    return {"success": True, "data": result}


@router.get("/closet/gaps/enriched", response_model=ApiResponse)
async def get_enriched_gaps(
    current_user: dict = Depends(get_current_user)
):
    """Gap analysis with outfit unlock projections."""
    if not USE_WARDROBE_INTEGRATION:
        raise HTTPException(status_code=404)

    # Run existing gap analysis
    analyzer = ClosetGapAnalyzer()
    gap_report = analyzer.analyze_closet_gaps(
        current_user["user_id"], db, style_dna, user_preferences
    )

    # Enrich with outfit projections
    recommender = StrategicGapRecommender()
    enriched = await loop.run_in_executor(
        None,
        recommender.enrich_gaps_with_outfit_projections,
        gap_report, current_user["user_id"], db, user_profile
    )

    return {"success": True, "data": enriched}
```

---

## Feature Flag

```bash
# .env
USE_WARDROBE_INTEGRATION=false  # Default: disabled
```

When disabled, all three endpoints return 404.

---

## Implementation Phases

**Revised order:** Groups related functionality and defers most speculative work (prototypes) to later phases.

### Phase 1: Core Integration Scorer + DB Layer (Days 1-2)
- [ ] `closet_db.py` — Add `get_items_by_category()` and `get_item_outfit_counts()`
- [ ] `wardrobe_integration.py` — Implement `IntegrationScorer` class with:
  - Quick filters (tone compatibility, formality spread)
  - Integration scoring algorithm
  - Confidence calculation
  - Conflict detection for low scores
- [ ] Add caching layer (Redis or in-memory LRU)
- [ ] `schemas.py` — Add `IntegrationScoreRequest`/`Response` models with confidence fields
- [ ] `closet.py` — Add `POST /closet/integration-score` endpoint with rate limiting
- [ ] Error handling: Empty closet, no complementary items, DB failures
- [ ] Manual testing with Postman (test shopping + closet audit use cases)

### Phase 2: Orphan Detection (Days 3-4)
- [ ] `wardrobe_integration.py` — Implement `OrphanDetector` class (reuses `IntegrationScorer` for rescue)
- [ ] `schemas.py` — Add `OrphanDetectionResponse` model
- [ ] `closet.py` — Add `GET /closet/orphans` endpoint
- [ ] Add threshold configurability (query param: `threshold=2`)
- [ ] Error handling: Empty closet, no saved outfits
- [ ] Manual testing with closets containing mix of used/unused items

### Phase 3: Prototype Table + Gap Enrichment (Days 5-6)
- [ ] Build comprehensive `GAP_PROTOTYPES` table (25+ entries covering all subcategories)
- [ ] `wardrobe_integration.py` — Implement `StrategicGapRecommender` class
- [ ] Add `GENERIC_PROTOTYPES` fallback mapping
- [ ] `schemas.py` — Add `EnrichedGapResponse` model
- [ ] `closet.py` — Add `GET /closet/gaps/enriched` endpoint
- [ ] Error handling: Gap without prototype, integration scoring failure
- [ ] Manual testing with closets having various gap types

### Phase 4: Testing, Polish & Optimization (Days 7-9)
- [ ] `test_wardrobe_integration.py` — Full unit test suite
  - Integration scorer edge cases (dress handling, empty closet, seasonal items)
  - Orphan detection with various thresholds
  - Gap enrichment with missing prototypes
  - Caching behavior
- [ ] Integration tests with real user closet data (20-item, 50-item, 100-item closets)
- [ ] Performance profiling: Verify <100ms latency for 100-item closet
- [ ] A/B test threshold values (0.40/0.45 vs. 0.45/0.50 vs. 0.50/0.55)
- [ ] Add monitoring: Track integration score distribution, cache hit rate, latency P95
- [ ] Documentation: Update README with API examples, add to API docs site
- [ ] Feature flag testing: Ensure graceful 404 when disabled
- [ ] UI messaging: "Pairs with X bottoms" vs. "Makes X outfits"

### Phase 5: Future Enhancements (Post-Launch)
- [ ] Add third-item support when `generation.py` expands beyond top+bottom
- [ ] Computer vision integration for image-based item extraction
- [ ] Seasonal awareness (adjust thresholds for winter coats, etc.)
- [ ] User preference for target_outfit_count (minimalist vs. exploratory closet goals)
- [ ] Alternative suggestions for low-scoring items ("Try navy instead of burgundy")
- [ ] Mart integration: Show integration scores on product cards

---

## Testing Strategy

### Unit Tests (`test_wardrobe_integration.py`)

```python
class TestIntegrationScorer:
    def test_top_scores_against_pants(self):
        """Top item should find viable outfits with pants."""

    def test_neutral_targets_from_item_properties(self):
        """Targets derive from item's formality, vibes, color."""

    def test_coherence_filtering(self):
        """Pairs with tone clash or formality spread >4 filtered."""

    def test_early_termination(self):
        """Stops at target_outfit_count * 2 viable outfits."""

    def test_integration_score_calculation(self):
        """integration_score = min(1.0, viable_count / target)."""

class TestOrphanDetector:
    def test_items_in_zero_outfits_are_orphans(self):
        """Items never used in outfits flagged as orphans."""

    def test_threshold_logic(self):
        """Items in <threshold outfits are orphans."""

    def test_rescue_suggestions(self):
        """Rescue outfits pass coherence checks."""

class TestStrategicGapRecommender:
    def test_gap_enrichment(self):
        """Gaps get outfitUnlockCount and previewOutfits."""

    def test_prototype_lookup(self):
        """Hypothetical items built from GAP_PROTOTYPES."""

    def test_max_gaps_limit(self):
        """Only enriches top max_gaps_to_enrich gaps."""
```

### Integration Tests

```python
def test_end_to_end_integration_scoring():
    """
    1. Create test user with 20 tops, 15 pants
    2. Create hypothetical navy dress shirt
    3. Hit /closet/integration-score endpoint
    4. Verify viable_outfit_count > 5
    5. Verify all outfit previews pass coherence
    """

def test_orphan_detection_with_real_outfits():
    """
    1. Create user with 10 items
    2. Create outfits using only 6 items
    3. Hit /closet/orphans endpoint
    4. Verify 4 orphans detected
    5. Verify rescue suggestions provided
    """

def test_gap_enrichment_pipeline():
    """
    1. Create user with gaps (e.g., no formal pants)
    2. Hit /closet/gaps/enriched endpoint
    3. Verify gap has outfitUnlockCount > 0
    4. Verify previewOutfits are valid
    """
```

### Performance Tests

```python
def test_integration_scoring_latency():
    """Verify <100ms for 100-item closet."""
    start = time.time()
    result = scorer.score_item_integration(...)
    elapsed = (time.time() - start) * 1000
    assert elapsed < 100, f"Too slow: {elapsed}ms"
```

---

## Expandability

### Current: Item Properties Input
```python
{
  "category": "top",
  "color": "navy",
  "formality": 6,
  "vibes": ["classic", "polished"]
}
```

### Future Phase: Image Input
```python
{
  "image": "base64...",  # Computer vision extracts properties
  # Same scoring logic
}
```

### Future Phase: Mart Integration
```python
# Mart product schema
{
  "product_id": "...",
  "category": "top",
  "color": "navy",
  "price": 49.99,
  # Run integration scoring
  "integrationScore": 0.85,
  "outfitPreviews": [...]
}
```

---

## Success Metrics

### User Engagement
- **Orphan detection usage:** % of users who view orphan report monthly
- **Integration score usage:** % of shopping sessions that use integration scoring
- **Gap fill rate:** % of gap recommendations that lead to purchases

### Business Impact
- **Purchase regret reduction:** Track returns/re-donations of items bought via Mira recommendations
- **Mart conversion:** Conversion rate on products with high integration scores vs. low

### Technical Performance
- **Latency:** P95 latency for `/closet/integration-score` < 100ms
- **Accuracy:** User satisfaction with outfit preview accuracy (survey)

---

---

## Error Handling & Edge Cases

### 1. **Empty or Very Small Closet**
**Scenario:** User has <5 total items or <3 complementary items.

**Handling:**
```python
if closet_item_count < 5:
    return {
        "integrationScore": 0.0,
        "viableOutfitCount": 0,
        "targetMet": False,
        "confidence": "insufficient_data",
        "verdict": "Add more items to your closet for integration analysis (minimum 5 items needed)",
        "viableOutfits": [],
        "bestPairings": []
    }
```

### 2. **No Complementary Items**
**Scenario:** Candidate is a top, but user has zero pants/skirts/shorts.

**Handling:**
```python
if len(complementary_items) == 0:
    return {
        "integrationScore": 0.0,
        "viableOutfitCount": 0,
        "targetMet": False,
        "confidence": "low",
        "verdict": f"No {complementary_category} in your closet to pair with this {candidate_category}",
        "recommendation": f"Add some {complementary_category} to unlock outfit combinations",
        "viableOutfits": [],
        "bestPairings": []
    }
```

### 3. **Dress Category (Standalone Item)**
**Scenario:** User asks for integration score of a dress (no pairing needed).

**Handling:**
```python
if candidate_category == "dress":
    return {
        "integrationScore": 1.0,  # Perfect standalone
        "viableOutfitCount": 1,
        "targetMet": True,
        "confidence": "high",
        "verdict": "Dresses are standalone items — no pairing analysis needed",
        "note": "This dress can be worn on its own or with accessories/outerwear",
        "viableOutfits": [],
        "bestPairings": []
    }
```

### 4. **Database Query Failure**
**Scenario:** `get_items_by_category()` raises exception (connection timeout, etc.).

**Handling:**
```python
try:
    complementary_items = db.get_items_by_category(user_id, complementary_category)
except Exception as e:
    logger.error(f"DB query failed for user {user_id}: {e}")
    raise HTTPException(
        status_code=500,
        detail="Failed to retrieve closet items",
        headers={"X-Error-Code": "DB_QUERY_FAILED"}
    )
```

### 5. **Orphan Detection with No Saved Outfits**
**Scenario:** User has never saved an outfit.

**Handling:**
```python
if total_saved_outfits == 0:
    return {
        "orphanCount": 0,
        "totalItems": closet_item_count,
        "orphanPercentage": 0.0,
        "healthVerdict": "Save some outfits to track item usage patterns",
        "orphans": []
    }
```

### 6. **Gap Without Prototype**
**Scenario:** Gap analyzer detects `("accessories", "jewelry")` gap but no prototype exists.

**Handling:**
```python
prototype = GAP_PROTOTYPES.get((gap_category, gap_subcategory))
if not prototype:
    # Fall back to generic category prototype
    generic_key = GENERIC_PROTOTYPES.get(gap_category)
    if generic_key:
        prototype = GAP_PROTOTYPES[generic_key]
    else:
        # Skip enrichment for this gap
        logger.warning(f"No prototype for gap: {gap_category}/{gap_subcategory}")
        gap["outfitUnlockCount"] = 0
        gap["integrationScore"] = 0.0
        gap["previewOutfits"] = []
        continue
```

### 7. **Rate Limiting**
**Scenario:** User makes >20 integration score requests in 1 minute.

**Configuration:**
```python
# In closet.py endpoint
is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
    f"integration:{current_user['user_id']}",
    limit=20,
    window_seconds=60
)
if is_limited:
    raise HTTPException(
        status_code=429,
        detail=f"Rate limit exceeded. Try again in {reset_time - time.time():.0f}s",
        headers={
            "X-RateLimit-Remaining": "0",
            "X-RateLimit-Reset": str(reset_time),
            "Retry-After": str(int(reset_time - time.time()))
        }
    )
```

### 8. **Missing Semantic Data**
**Scenario:** Item has no `formality`, `vibes`, or `tone` fields.

**Handling:** Graceful fallbacks via existing inference functions:
```python
formality = item.semantic_data.get('formality') or infer_formality_from_semantics(item.semantic_data) or 5
vibes = item.semantic_data.get('vibes') or infer_vibes_from_semantics(item.semantic_data) or ['versatile']
tone = item.semantic_data.get('tone') or 'neutral'
```

### 9. **Cache Invalidation**
**Scenario:** User adds/removes item from closet — cached integration scores become stale.

**Handling:**
```python
# In add_item, delete_item, update_lifecycle_state endpoints
def invalidate_integration_cache(user_id):
    cache_pattern = f"integration:{user_id}:*"
    redis_client.delete_pattern(cache_pattern)
    logger.info(f"Invalidated integration cache for user {user_id}")
```

---

## Appendix: Key Design Decisions

### 1. Why no LLM in hot path?
**Reason:** In-store shopping requires <100ms latency. LLM calls add 500-2000ms. Deterministic scoring using existing `score_outfit_against_targets` achieves <50ms.

### 2. Why saved outfits only for orphan counting?
**Reason:** Generated-but-discarded outfits are ephemeral and don't indicate user intent. Only saved outfits show real usage patterns.

### 3. Why separate `/gaps/enriched` endpoint?
**Reason:** Backward compatibility. Existing `/closet/gaps` consumers (if any) continue working. New endpoint is opt-in.

### 4. Why prototype items for gap projections?
**Reason:** Users don't have specific products when viewing gaps. Conservative prototypes (neutral colors, typical formality) give realistic projections.

### 5. Why `COMPLEMENTARY_CATEGORIES` mapping?
**Reason:** Current outfit generation only pairs tops + pants (per `generation.py` line 2649). Mapping is expandable when dresses/shoes/outerwear support is added.

---

## References

- [Existing generation.py](../backend/methods/generation.py)
- [Existing closet_analysis.py](../backend/methods/closet_analysis.py)
- [API schemas](../backend/api/schemas.py)
- [Closet routes](../backend/api/routes/closet.py)
- [Plan document](/home/ubuntu/.claude/plans/staged-nibbling-perlis.md)

---

**End of Specification**
