# Layering System — Implementation Plan

## The Problem

Eura treats "top" as a single slot. A blazer and a t-shirt both compete for the
same slot. The system can't compose layered outfits — no "thermal under a
flannel," no "tank under a distressed tee," no "camisole under a blazer."

This directly limits the core value: Eura should show users combinations they
wouldn't think of themselves. Layering multiplies outfit possibilities from the
same closet.

---

## Layer Positions

Every closet item gets a `layer_position` assigned at ingestion, derived from
its `(category, subcategory)`:

```
under    — undershirts, thermals, long-sleeve base layers, tights, tanks, camisoles
base     — t-shirts, polos, henleys, dress shirts, blouses, flannels
mid      — sweaters, hoodies, cardigans, vests
outer    — blazers, jackets, coats, parkas, puffers
bottom   — pants, jeans, chinos, shorts, skirts, joggers
full     — dresses, jumpsuits (replaces under + base + bottom)
feet     — all shoes
accent   — accessories, bags, jewelry, belts, scarves
```

### Layer Position Mapping

```python
LAYER_MAP = {
    # Tops — under (hidden base layers, worn underneath other tops)
    ('top', 'underlayers'): 'under',   # undershirts, thermals, long-sleeve bases
    ('top', 'tanks'):       'under',   # tank tops, camisoles, bodysuits

    # Tops — base (the primary visible top, standalone or under mid/outer)
    ('top', 'tees'):        'base',    # t-shirts, polos, henleys
    ('top', 'shirts'):      'base',    # dress shirts, blouses, flannels, button-downs

    # Tops — mid (layered over base, under outer)
    ('top', 'knitwear'):    'mid',     # sweaters, hoodies, cardigans

    # Tops — outer (always outermost)
    ('top', 'outerwear'):   'outer',   # blazers, jackets, coats, vests

    # Bottoms
    ('pants', 'formal'):    'bottom',
    ('pants', 'casual'):    'bottom',
    ('pants', 'athletic'):  'bottom',
    ('pants', 'shorts'):    'bottom',
    ('skirt', 'casual'):    'bottom',
    ('skirt', 'formal'):    'bottom',

    # Full body (replaces under + base + bottom)
    ('dress', 'casual'):    'full',
    ('dress', 'formal'):    'full',
    ('dress', 'work'):      'full',

    # Feet
    ('shoes', 'athletic'):  'feet',
    ('shoes', 'casual'):    'feet',
    ('shoes', 'boots'):     'feet',
    ('shoes', 'formal'):    'feet',

    # Accents
    ('bag', 'casual'):      'accent',
    ('bag', 'formal'):      'accent',
    ('bag', 'athletic'):    'accent',
    ('accessories', 'head'):   'accent',
    ('accessories', 'neck'):   'accent',
    ('accessories', 'hands'):  'accent',
    ('accessories', 'waist'):  'accent',
    ('accessories', 'other'):  'accent',
}
```

### Why shirts default to `base`, not `mid`

Shirts (dress shirts, flannels, blouses, button-downs) are worn standalone far
more often than as a mid-layer. A guy wearing a dress shirt with chinos — that's
a base item. A flannel on its own — base. Making `mid` the default would force
the system to flex shirts down to base in every warm-weather outfit.

Shirts flex UP when layering is active:
- Dress shirt under a sweater → shirt flexes to `under` role
- Flannel over a tee → flannel flexes to `mid` role
- Button-down under a blazer → shirt stays `base`, blazer is `outer`

The item's `layer_position = 'base'` stays the same. The `layer_role` in a
specific outfit records what it does in that combination.

### Why `under` and `base` are separate

This is the key design decision. Examples of `under` + `base/mid` layering:

| Under layer           | Visible layer on top    | Style          |
|-----------------------|-------------------------|----------------|
| Striped long sleeve   | Oversized graphic tee   | Streetwear     |
| Thermal henley        | Flannel shirt           | Casual fall    |
| Turtleneck            | Crewneck sweater        | Winter classic |
| Camisole/tank         | Blazer                  | Women's office |
| Long sleeve tee       | Short sleeve button-up  | Skater/casual  |
| Tights                | Skirt or dress          | Women's fall   |
| Dress shirt           | Crewneck sweater        | Preppy classic |

Without the `under` slot, the system can't compose any of these.

### Flexible items

Some items can function at multiple layers depending on context. Items flex
**up** (toward outer) or **down** (toward skin) from their default position:

| Item            | Default position | Flex direction | Flex to  | Example                         |
|-----------------|------------------|----------------|----------|---------------------------------|
| Tank top        | under            | up → base      | base     | Summer: tank + shorts           |
| Dress shirt     | base             | down → under   | under    | Preppy: shirt under sweater     |
| Dress shirt     | base             | up → mid       | mid      | Fall: tee + open flannel + jacket |
| Cardigan        | mid              | up → outer     | outer    | Spring: tee + cardigan (no jacket) |
| Vest            | outer            | down → mid     | mid      | Winter: shirt + vest + coat     |
| Turtleneck      | base             | down → under   | under    | Winter: turtleneck under sweater |

---

## Flex Item Handling — Concrete Rules

### When flexing happens

Flexing is triggered in two scenarios:

**Scenario A: Required slot has no candidates.**
If the `base` slot is required but the user has no tees or shirts, check if
an `under` item (tank) can flex up to fill `base`.

**Scenario B: Layering demands a slot shift.**
If weather is Cold and the system wants `under + base + mid + outer`, a dress
shirt (default `base`) can flex down to `under` to make room for a sweater
in `mid`, which enables putting a coat in `outer`.

### Flex rules (concrete)

```python
FLEX_RULES = {
    # default_position → [(flex_to, allowed_item_types, penalty)]
    'under': [
        ('base', {'tank_top', 'camisole', 'sleeveless_top', 'athletic_tank'}, 0.0),
        # Tanks as standalone base in hot weather — no penalty, this is natural
    ],
    'base': [
        ('under', {'dress_shirt', 'button_down', 'oxford_shirt', 'turtleneck',
                   'henley', 'long_sleeve_tee'}, 0.05),
        # Shirt under a sweater — small penalty, very common
        ('mid', {'flannel_shirt', 'casual_shirt', 'chambray_shirt'}, 0.10),
        # Open flannel over a tee — moderate penalty, less common as default
    ],
    'mid': [
        ('outer', {'cardigan', 'vest', 'waistcoat'}, 0.05),
        # Cardigan as outermost layer — small penalty, very natural in spring
        # NOTE: sweaters and hoodies CANNOT flex to outer — they don't work
        # as outerwear on their own
    ],
    'outer': [
        ('mid', {'vest', 'waistcoat'}, 0.10),
        # Vest under a heavier coat — moderate penalty, specific use case
        # NOTE: jackets and coats CANNOT flex to mid — a puffer under a
        # blazer doesn't make sense
    ],
}
```

### Scoring flexed items

```python
def score_flex_candidate(item, target_slot, targets, flex_penalty):
    """Score an item being used in a non-default layer slot."""
    # Start with the normal target alignment score
    base_score = score_item_against_targets(item, targets)

    # Apply flex penalty — discourages unnecessary flexing
    # The system will always prefer a native item over a flexed one
    final_score = base_score - flex_penalty

    return final_score
```

**Key constraint:** The flex penalty ensures a native `base` item (tee, score 0.8)
always beats a flexed `under` item (tank, score 0.8 - 0.0 = 0.8) by tie-breaking
on nativeness. A native `outer` item (jacket, score 0.7) always beats a flexed
`mid` item (cardigan, score 0.75 - 0.05 = 0.70).

### What CANNOT flex

Explicit blocklist prevents nonsensical combinations:

```python
# These items are locked to their default position
NO_FLEX = {
    # Sweaters/hoodies can't be outerwear
    'sweater', 'pullover', 'hoodie', 'sweatshirt',
    # Heavy outerwear can't be mid-layer
    'puffer_jacket', 'parka', 'overcoat', 'trench_coat', 'coat',
    'leather_jacket', 'bomber_jacket',
    # Blazers don't go under other things
    'blazer', 'sport_coat', 'suit_jacket',
}
```

---

## Schema Changes

### 1. Add `layer_position` to `closet_items`

```sql
ALTER TABLE closet_items
ADD COLUMN layer_position VARCHAR(20)
    CHECK (layer_position IN (
        'under', 'base', 'mid', 'outer',
        'bottom', 'full', 'feet', 'accent'
    ));

-- Index for layer-aware candidate fetching
CREATE INDEX idx_closet_items_layer
    ON closet_items(user_id, layer_position);
```

### 2. Add `layer_role` to `outfit_items`

```sql
ALTER TABLE outfit_items
ADD COLUMN layer_role VARCHAR(20)
    CHECK (layer_role IN (
        'under', 'base', 'mid', 'outer',
        'bottom', 'bottom_under', 'full', 'feet', 'accent'
    ));
```

`bottom_under` covers tights under a skirt — a bottom underlayer.

### 3. Backfill existing items

```sql
-- Backfill layer_position from (category, subcategory) for existing items
UPDATE closet_items SET layer_position = 'under'  WHERE category = 'top'   AND subcategory = 'tanks';
UPDATE closet_items SET layer_position = 'under'  WHERE category = 'top'   AND subcategory = 'underlayers';
UPDATE closet_items SET layer_position = 'base'   WHERE category = 'top'   AND subcategory = 'tees';
UPDATE closet_items SET layer_position = 'base'   WHERE category = 'top'   AND subcategory = 'shirts';
UPDATE closet_items SET layer_position = 'mid'    WHERE category = 'top'   AND subcategory = 'knitwear';
UPDATE closet_items SET layer_position = 'outer'  WHERE category = 'top'   AND subcategory = 'outerwear';
UPDATE closet_items SET layer_position = 'bottom' WHERE category = 'pants';
UPDATE closet_items SET layer_position = 'bottom' WHERE category = 'skirt';
UPDATE closet_items SET layer_position = 'full'   WHERE category = 'dress';
UPDATE closet_items SET layer_position = 'feet'   WHERE category = 'shoes';
UPDATE closet_items SET layer_position = 'accent' WHERE category = 'bag';
UPDATE closet_items SET layer_position = 'accent' WHERE category = 'accessories';
```

---

## Taxonomy Updates

### New items to add to `clothing_taxonomy.py`

```python
# Under 'top' > 'tanks' (already exists, add missing types):
'tanks': [
    'tank_top', 'sleeveless_top', 'athletic_tank', 'camisole', 'halter_top',
    'jersey',
    'bodysuit',           # NEW — base layer for women
]

# New subcategory under 'top':
'underlayers': [
    'undershirt', 'thermal_top', 'long_sleeve_tee',
    'compression_shirt', 'base_layer_top',
]

# Under 'pants' > 'athletic' (add tights explicitly):
'athletic': [
    'joggers', 'sweatpants', 'track_pants', 'athletic_pants',
    'leggings', 'yoga_pants', 'running_tights',
    'tights', 'stockings',  # NEW — bottom underlayers
]
```

### Updated layer map with new subcategory

```python
('top', 'underlayers'): 'under',   # undershirts, thermals, long-sleeve bases
('top', 'tanks'):       'under',   # tanks, camisoles, bodysuits
('top', 'tees'):        'base',    # t-shirts, polos, henleys
('top', 'shirts'):      'base',    # dress shirts, blouses, flannels
('top', 'knitwear'):    'mid',     # sweaters, hoodies, cardigans
('top', 'outerwear'):   'outer',   # jackets, coats, blazers
```

---

## Weather → Layer Rules

Weather determines which layer slots are required, suggested, or excluded.
**Layer depth is derived entirely from weather — no separate LLM output needed.**

```python
WEATHER_LAYER_RULES = {
    'Hot': {
        'required':  ['bottom', 'feet'],
        'pick_one':  ['under', 'base'],       # tank or tee, not both
        'optional':  [],
        'suggested': [],
        'excluded':  ['mid', 'outer'],         # no sweaters or jackets
    },
    'Warm': {
        'required':  ['base', 'bottom', 'feet'],
        'optional':  ['mid'],                  # light cardigan maybe
        'suggested': [],
        'excluded':  ['outer'],                # no heavy jackets
    },
    'Mild': {
        'required':  ['base', 'bottom', 'feet'],
        'optional':  ['under', 'mid', 'outer'],# any layer combo works
        'suggested': [],
        'excluded':  [],
    },
    'Cool': {
        'required':  ['base', 'bottom', 'feet'],
        'suggested': ['outer'],                # strongly recommend a layer
        'optional':  ['under', 'mid'],
        'excluded':  [],
    },
    'Cold': {
        'required':  ['base', 'outer', 'bottom', 'feet'],
        'suggested': ['mid', 'accent'],        # sweater under coat, scarf/gloves
        'optional':  ['under'],                # thermal underneath
        'excluded':  [],
    },
}
```

**How `pick_one` works:** In hot weather, you need EITHER an under layer (tank)
or a base layer (tee), not both — nobody layers in summer. The system picks
whichever scores best for the targets.

**How `suggested` works:** Not required, but the generation system will TRY to
include one if available. If no good outer layer exists in the closet for Cool
weather, the outfit still works without it — and emits a gap signal.

---

## Target Inference Changes

### Remove `layers` and `layer_depth` from LLM output

The current LLM prompt asks for:
```json
{
  "layers": { "top": true, "bottom": true, "outer": true, "shoes": true, "accessories": false }
}
```

Replace with just `weather` (which already exists in the schema):
```json
{
  "weather": "Cool"
}
```

**`WEATHER_LAYER_RULES` derives everything from weather deterministically.**
The LLM's only job is to classify the weather correctly. No `layer_depth`,
no `layers` object. One source of truth, no conflicts.

Remove from the LLM response schema:
- `layers` object (entire thing)
- Any `layer_depth` field

Keep:
- `weather` (already exists: Hot/Warm/Mild/Cool/Cold)
- `season` (already exists: Spring/Summer/Fall/Winter)

---

## Generation Changes

### Current flow (flat)

```python
# Step 4 in generate_outfit_with_targets (line 2775)
if targets['layers'].get('top', True):
    all_required_categories.add('top')
if targets['layers'].get('bottom', True):
    all_required_categories.add('pants')

# Step 5: compose as top × bottom × shoes — O(n³)
for upper in categories.get('top', []):
    for lower in categories.get('pants', []):
        candidate_outfits.append(...)
```

### New function: `get_candidates_for_layer`

The existing `get_matching_items` queries by `category` (top, pants, shoes).
The layering system needs a parallel function that queries by `layer_position`
instead. Same CLIP + semantic scoring pipeline underneath, different WHERE clause.

```python
def get_candidates_for_layer(
    user_id: str,
    layer_position: str,
    targets: Dict,
    reference_embedding: np.ndarray = None,
    top_k: int = 10,
    excluded_item_ids: set = None,
    item_types: set = None,  # Optional: filter to specific types (e.g., {'tights'})
) -> List[Dict]:
    """
    Fetch candidate items for a specific layer slot.

    Mirrors get_matching_items but filters on layer_position instead of category.
    Uses the same scoring pipeline: CLIP similarity + semantic pool injection
    + weather filtering + target alignment scoring.

    Args:
        user_id: User whose closet to search
        layer_position: One of 'under', 'base', 'mid', 'outer', 'bottom', 'feet', 'accent'
        targets: Target spec from infer_outfit_targets()
        reference_embedding: CLIP embedding for similarity search (optional)
        top_k: Max candidates to return
        excluded_item_ids: Items to exclude (for "show me something different")
        item_types: If set, only return items with these base_types
                    (e.g., {'tights', 'stockings'} for bottom_under)

    Returns:
        List of scored candidate items, sorted by combined_score descending
    """
    # 1. CLIP retrieval: SELECT * FROM closet_items
    #    WHERE user_id = %s AND layer_position = %s
    #    ORDER BY image_embedding <=> %s LIMIT %s
    clip_candidates = get_matching_items_by_layer(
        user_id=user_id,
        layer_position=layer_position,
        target_embedding=reference_embedding,
        top_k=top_k,
    )

    # 2. Semantic pool injection (same as existing)
    semantic_candidates = get_semantic_candidates_by_layer(
        user_id=user_id,
        layer_position=layer_position,
        styles=_get_preferred_styles_for_occasion(targets.get('occasion', '')),
        vibes=targets.get('target_vibes', []),
        formality_min=max(1, targets.get('target_formality', 5) - 2),
        formality_max=min(10, targets.get('target_formality', 5) + 2),
        limit=20,
    )

    # 3. Union, dedup, score against targets (same pipeline as today)
    candidates = merge_and_score_candidates(clip_candidates, semantic_candidates, targets)

    # 4. Optional: filter to specific item types
    if item_types:
        candidates = [c for c in candidates
                      if c.get('semantic_data', {}).get('base_type', '') in item_types]

    # 5. Optional: exclude items
    if excluded_item_ids:
        candidates = [c for c in candidates
                      if c.get('item_id') not in excluded_item_ids]

    return candidates[:top_k]
```

**Database layer change required:** `closet_db.py` needs new query methods
`get_matching_items_by_layer` and `get_semantic_candidates_by_layer` that use
`WHERE layer_position = %s` instead of `WHERE category = %s`. The CLIP vector
similarity search and semantic filtering logic is identical — only the filter
column changes. This is Day 2 work.

### New helper: `merge_and_score_candidates`

Extracted from the existing inline merge logic in `generate_outfit_with_targets`
(lines 2870-2891). Not new logic — just factored into a reusable function since
it's now called per-layer-slot instead of per-category.

```python
def merge_and_score_candidates(
    clip_candidates: List[Dict],
    semantic_candidates: List[Dict],
    targets: Dict,
) -> List[Dict]:
    """
    Union CLIP and semantic candidates, dedup, and score against targets.

    This is the existing merge logic from generate_outfit_with_targets
    extracted into a helper. CLIP candidates keep their similarity scores.
    Semantic-only candidates get the median CLIP similarity so they compete
    fairly on the similarity axis.

    Returns candidates sorted by composite_score descending.
    """
    # Median CLIP similarity for semantic-only items
    clip_sims = sorted([item.get('similarity', 0) for item in clip_candidates])
    median_sim = clip_sims[len(clip_sims) // 2] if clip_sims else 0.5

    # Dedup: CLIP candidates take priority
    seen_ids = {str(item.get('item_id', '')) for item in clip_candidates}
    candidates = list(clip_candidates)
    for item in semantic_candidates:
        item_id_str = str(item.get('item_id', ''))
        if item_id_str not in seen_ids:
            item['similarity'] = median_sim
            candidates.append(item)
            seen_ids.add(item_id_str)

    # Score each candidate against targets
    for item in candidates:
        target_score = score_item_against_targets(item, targets)
        item['target_score'] = target_score
        sim_score = item.get('similarity', 0.5)
        item['composite_score'] = (0.2 * sim_score) + (0.8 * target_score['composite_score'])

    candidates.sort(key=lambda x: x['composite_score'], reverse=True)
    return candidates
```

### New helper: `cross_product_required`

Generates the cartesian product of candidates across required layer slots.
This is the Phase 1 composition step.

```python
from itertools import product

def cross_product_required(
    required_slots: List[str],
    layer_candidates: Dict[str, List[Dict]],
    max_per_slot: int = 3,
) -> List[Dict]:
    """
    Generate all combinations of required layer slots.

    For Cool weather with required=[base, bottom, feet] and 3 candidates each,
    this produces 3 × 3 × 3 = 27 combinations — same complexity as today.

    Args:
        required_slots: Ordered list of slot names to cross-product
        layer_candidates: Candidates per slot (already scored and sorted)
        max_per_slot: Cap candidates per slot to limit explosion

    Returns:
        List of outfit dicts, each with 'items' list and 'layer_roles' mapping
    """
    # Cap each slot to top N candidates
    slot_lists = []
    for slot in required_slots:
        candidates = layer_candidates.get(slot, [])[:max_per_slot]
        if not candidates:
            continue  # Skip empty slots (gap already signaled)
        slot_lists.append([(slot, c) for c in candidates])

    if not slot_lists:
        return []

    combos = []
    for combination in product(*slot_lists):
        items = [item for _, item in combination]
        layer_roles = {item['item_id']: slot for slot, item in combination}
        combos.append({
            'items': items,
            'layer_roles': layer_roles,
        })

    return combos
```

### New function: `resolve_pick_one`

Used by Hot weather rules where `pick_one: ['under', 'base']` means the system
needs exactly one of those slots, not both.

```python
def resolve_pick_one(
    pick_one_slots: List[str],
    layer_candidates: Dict[str, List[Dict]],
    targets: Dict,
) -> str:
    """
    Given multiple candidate slots where only one should be used,
    pick the slot whose best candidate scores highest against targets.

    Example: Hot weather, pick_one=['under', 'base']
    - 'under' best candidate (tank top): target score 0.72
    - 'base' best candidate (graphic tee): target score 0.81
    → Returns 'base'

    Args:
        pick_one_slots: Layer slots to choose between
        layer_candidates: Already-fetched candidates per slot
        targets: Target spec for scoring

    Returns:
        The winning slot name
    """
    best_slot = None
    best_score = -1

    for slot in pick_one_slots:
        if slot not in layer_candidates or not layer_candidates[slot]:
            continue
        # Score the best candidate in this slot
        top_candidate = layer_candidates[slot][0]  # Already sorted by score
        score = top_candidate.get('composite_score', 0)
        if score > best_score:
            best_score = score
            best_slot = slot

    # Fallback: if no candidates in any pick_one slot, return first available
    if not best_slot:
        for slot in pick_one_slots:
            if slot in layer_candidates:
                return slot
        return pick_one_slots[0]  # Last resort

    return best_slot
```

### Anchor item + layering integration

The current system supports anchoring outfits around a specific item ("build
around my grey blazer"). With layering, the anchor's `layer_position` determines
which slots still need to be filled.

```python
def resolve_anchor_with_layers(anchor_item, layer_candidates, rules):
    """
    Lock an anchor item into its layer slot and determine remaining slots.

    Example: anchor = grey blazer (layer_position='outer')
    - Lock 'outer' slot to [grey_blazer]
    - Required slots still needed: base, bottom, feet
    - Suggested: mid (sweater under blazer)
    - Anchor is excluded from candidate pools for other slots

    Example: anchor = red dress (layer_position='full')
    - Lock 'full' slot to [red_dress]
    - 'base' and 'bottom' no longer needed (full replaces them)
    - Remaining: outer (optional), feet (required)
    """
    anchor_layer = anchor_item.get('layer_position', 'base')
    anchor_id = anchor_item['item_id']

    # Lock the anchor's slot
    layer_candidates[anchor_layer] = [anchor_item]

    # If anchor is 'full' (dress/jumpsuit), remove base and bottom from required
    if anchor_layer == 'full':
        for slot in ['base', 'bottom', 'under']:
            rules['required'] = [s for s in rules['required'] if s != slot]

    # If anchor is 'outer', ensure slots beneath it are filled
    # base is required (something under the jacket), mid is suggested
    if anchor_layer == 'outer':
        if 'base' not in rules['required']:
            rules['required'].append('base')
        if 'mid' not in rules.get('suggested', []):
            rules.setdefault('suggested', []).append('mid')

    # If anchor is 'base' (e.g., "build around this tee"),
    # outer becomes suggested in Cool/Cold weather (already handled by rules)
    # No special logic needed

    # Exclude anchor from all other slot candidate pools
    for slot, candidates in layer_candidates.items():
        if slot != anchor_layer:
            layer_candidates[slot] = [c for c in candidates if c['item_id'] != anchor_id]

    return layer_candidates, rules
```

**Integration point in the generation flow:**

```python
# After Step 4 (fetch candidates), before Step 5 (composition):
if anchor and resolved_anchor_item:
    layer_candidates, rules = resolve_anchor_with_layers(
        resolved_anchor_item, layer_candidates, rules
    )
    # The anchor's slot is now locked. Composition proceeds with remaining slots.
    # Phase 1 cross-product excludes the anchor's slot (it's already decided).
    # Phase 2 greedy attach still runs for suggested/optional slots.
```

**Edge cases:**
- Anchor is `outer` but no `base` items exist → flex `under` item to base, or emit gap
- Anchor is `mid` (sweater) → needs base beneath it, outer optional above it
- Anchor is `under` (thermal) → unusual but valid; base, mid, outer all open
- Anchor is `full` (dress) → outer optional, feet required, base/bottom removed

### Proposed flow (layer-aware, pruned composition)

#### Step 4: Fetch candidates per layer slot

```python
weather = targets.get('weather', 'Mild')
rules = WEATHER_LAYER_RULES[weather]

all_slots = (
    rules['required']
    + rules.get('suggested', [])
    + rules.get('optional', [])
)
excluded = set(rules.get('excluded', []))

layer_candidates = {}
gap_signals = []  # Track missing required/suggested slots

for slot in all_slots:
    if slot in excluded:
        continue

    # NEW: query by layer_position, not category
    candidates = get_candidates_for_layer(user_id, slot, targets,
                                          reference_embedding=reference_embedding,
                                          excluded_item_ids=excluded_item_ids)

    if candidates:
        layer_candidates[slot] = candidates
    elif slot in rules['required']:
        # Required slot empty — try flex items
        flex_candidates = get_flex_candidates(user_id, slot, targets)
        if flex_candidates:
            layer_candidates[slot] = flex_candidates
        else:
            # Still empty — emit gap signal, build best outfit without it
            gap_signals.append({
                'slot': slot,
                'weather': weather,
                'reason': f'No {slot}-layer items in closet for {weather} weather'
            })
    elif slot in rules.get('suggested', []):
        # Suggested slot empty — emit gap signal but don't block outfit
        gap_signals.append({
            'slot': slot,
            'weather': weather,
            'reason': f'No {slot}-layer items available (suggested for {weather})'
        })

# If anchor specified, lock it in and adjust remaining slots
if anchor and resolved_anchor_item:
    layer_candidates, rules = resolve_anchor_with_layers(
        resolved_anchor_item, layer_candidates, rules
    )
```

#### Step 5: Pruned composition (NOT full cross-product)

The current `top × bottom × shoes` is O(n³) with n=3, giving 27 combos.
With 6 slots at n=3 each, a full cross-product would be O(n⁶) = 729 combos.
This is too expensive when each combo needs target scoring.

**Strategy: compose required core first, then greedily attach optional layers.**

```python
# Phase 1: Cross-product ONLY the required slots
# Required is typically: base × bottom × feet = O(n³) = 27 combos max
# This is the same complexity as today

required_slots = [s for s in rules['required'] if s in layer_candidates]
# Handle pick_one: resolve to a single slot first
if 'pick_one' in rules:
    pick_winner = resolve_pick_one(rules['pick_one'], layer_candidates, targets)
    required_slots = [pick_winner] + [s for s in required_slots if s not in rules['pick_one']]

core_combos = cross_product_required(required_slots, layer_candidates)
# Score each core combo
for combo in core_combos:
    combo['core_score'] = score_outfit_against_targets(combo['items'], targets)

# Filter: keep top N core combos (e.g., top 10)
core_combos.sort(key=lambda x: x['core_score']['composite_score'], reverse=True)
top_cores = core_combos[:10]

# Phase 2: Greedily attach suggested/optional layers to top N cores
# For each surviving core, try adding each suggested/optional layer
# Keep only if it IMPROVES the score

for combo in top_cores:
    for slot in rules.get('suggested', []) + rules.get('optional', []):
        if slot in excluded or slot not in layer_candidates:
            continue
        if slot in required_slots:
            continue  # Already in core

        best_addition = None
        best_delta = 0

        for candidate in layer_candidates[slot]:
            trial_items = combo['items'] + [candidate]
            trial_score = score_outfit_against_targets(trial_items, targets)
            delta = trial_score['composite_score'] - combo['core_score']['composite_score']

            if delta > best_delta:
                best_addition = candidate
                best_delta = delta

        # Only add if it improves the outfit
        # For 'suggested' slots: add even with small improvement (> -0.05)
        # For 'optional' slots: only add if clearly better (> 0.02)
        threshold = -0.05 if slot in rules.get('suggested', []) else 0.02
        if best_addition and best_delta > threshold:
            combo['items'].append(best_addition)
            combo['layer_roles'][best_addition['item_id']] = slot
            # Rescore with new item
            combo['core_score'] = score_outfit_against_targets(combo['items'], targets)
```

**Complexity analysis:**
- Phase 1: O(n³) = 27 combos (same as today)
- Phase 2: 10 cores × 3 optional slots × 3 candidates = 90 score calls
- Total: ~117 score calls vs. 729 for full cross-product (6x reduction)

### Full body handling (dresses)

```python
# If user has dresses and occasion allows:
if 'full' in layer_candidates:
    # Full replaces base + bottom — separate composition track
    for dress in layer_candidates['full']:
        outfit = {'items': [dress], 'layer_roles': {dress['item_id']: 'full'}}

        # Greedily attach outer (cardigan over dress)
        if 'outer' in layer_candidates:
            best_outer = max(layer_candidates['outer'],
                           key=lambda x: score_item_against_targets(x, targets))
            outfit['items'].append(best_outer)
            outfit['layer_roles'][best_outer['item_id']] = 'outer'

        # In cold weather, add bottom_under (tights under dress)
        if weather in ['Cool', 'Cold']:
            tights = get_candidates_for_layer(user_id, 'bottom', targets,
                                              item_types={'tights', 'stockings', 'leggings'})
            if tights:
                outfit['items'].append(tights[0])
                outfit['layer_roles'][tights[0]['item_id']] = 'bottom_under'

        # Always add feet
        if 'feet' in layer_candidates:
            best_shoes = max(layer_candidates['feet'],
                            key=lambda x: score_item_against_targets(x, targets))
            outfit['items'].append(best_shoes)
            outfit['layer_roles'][best_shoes['item_id']] = 'feet'

        candidate_outfits.append(outfit)

    # Merge dress-based and separates-based candidates, rank together
```

---

## Missing Slot → Gap Signal

When a user's closet is missing items for a required or suggested layer slot,
the system should:

1. **Build the best outfit possible** without the missing slot
2. **Emit a gap signal** that connects to the existing gap mapper in Mart

```python
# After outfit generation, if gap_signals is not empty:
if gap_signals:
    result['gaps_detected'] = gap_signals
    result['gap_message'] = build_gap_message(gap_signals)
    # Example: "Your closet doesn't have a warm outer layer.
    #           A puffer jacket or wool coat would complete this outfit."

    # Feed into Mart gap mapper for shopping recommendations
    for gap in gap_signals:
        emit_gap_event(
            user_id=user_id,
            gap_category=slot_to_category(gap['slot']),
            gap_context={
                'weather': gap['weather'],
                'layer_slot': gap['slot'],
                'source': 'generation',
                'outfit_id': result.get('outfit_id'),
            }
        )
```

This connects directly to the existing `gap_resolution_events` tracking table.
When the user later buys a jacket through Mart, the gap resolution is logged
and we can measure: "outfit generation gap signals → Mart purchases."

### Frontend gap display

When the generation response includes `gaps_detected`, the Outfit Lab can show:

```
┌─────────────────────────────────────┐
│  Your outfit for today              │
│  ┌──────┐ ┌──────┐ ┌──────┐       │
│  │ tee  │ │jeans │ │boots │       │
│  └──────┘ └──────┘ └──────┘       │
│                                     │
│  💡 A warm jacket would complete    │
│  this for today's weather.          │
│  [Browse jackets in Mart →]         │
└─────────────────────────────────────┘
```

---

## Ingestion Changes

### At item creation time

After `classify_clothing_item()` returns `(category, subcategory)`, immediately
derive `layer_position`:

```python
# In the ingestion pipeline, after taxonomy classification:
category, subcategory = classify_clothing_item(base_type, formality)
layer_position = LAYER_MAP.get((category, subcategory))

# Fallback: if subcategory not in map, use category-level default
if not layer_position:
    CATEGORY_DEFAULTS = {
        'top': 'base', 'pants': 'bottom', 'skirt': 'bottom',
        'dress': 'full', 'shoes': 'feet', 'bag': 'accent',
        'accessories': 'accent',
    }
    layer_position = CATEGORY_DEFAULTS.get(category, 'base')

# Save to database
item.layer_position = layer_position
```

### Store in database

The `layer_position` is saved as a column on `closet_items`. No user input
needed — fully automatic from the taxonomy.

---

## Saving Outfits with Layer Info

### When outfit is saved

Each item in the outfit gets a `layer_role` in the `outfit_items` junction
table. This records what role the item plays in THIS specific outfit.

```python
# Example: saving a fall outfit
outfit_items = [
    {'item_id': turtleneck_id,  'position': 0, 'layer_role': 'under'},
    {'item_id': sweater_id,     'position': 1, 'layer_role': 'mid'},
    {'item_id': jacket_id,      'position': 2, 'layer_role': 'outer'},
    {'item_id': jeans_id,       'position': 3, 'layer_role': 'bottom'},
    {'item_id': boots_id,       'position': 4, 'layer_role': 'feet'},
]
```

`position` reflects visual layer order (0 = innermost, higher = outermost within
the same body region). `layer_role` records the semantic role.

### When outfit is displayed

The frontend can use `layer_role` to:
- Show items in layer order (under → base → mid → outer)
- Group items visually (upper layers, lower layers, feet)
- Label items ("base layer", "outer layer") for user understanding

---

## Example Outfit Compositions

### Summer (Hot, no layering)
```
Tank top (under→base flex) + Denim shorts (bottom) + Sandals (feet)
```

### Spring (Mild, light layering)
```
Tee (base) + Light jacket (outer) + Chinos (bottom) + Sneakers (feet)
```

### Fall — streetwear (Cool, under + base)
```
Striped long sleeve (under) + Graphic tee (base) + Jeans (bottom) + Boots (feet)
```

### Fall — casual (Cool, base + outer)
```
Henley (base) + Denim jacket (outer) + Chinos (bottom) + Chelsea boots (feet)
```

### Fall — smart (Cool, under + outer)
```
Dress shirt (base→under flex) + Crewneck sweater (mid) + Chinos (bottom) + Loafers (feet)
```

### Winter (Cold, 3 layers)
```
Thermal (under) + Wool sweater (mid) + Puffer coat (outer) + Jeans (bottom) + Boots (feet)
```

### Winter — dressy (Cold, 3 layers)
```
Turtleneck (base→under flex) + Crewneck sweater (mid) + Overcoat (outer) + Dress pants (bottom) + Dress shoes (feet)
```

### Women — office (Mild, 2 layers)
```
Camisole (under) + Blazer (outer) + Pencil skirt (bottom) + Pumps (feet)
```

### Women — fall dress (Cool, dress + layer)
```
Sundress (full) + Cardigan (mid→outer flex) + Ankle boots (feet)
```

### Women — winter dress (Cold, dress + layers)
```
Tights (bottom_under) + Midi dress (full) + Wool coat (outer) + Knee-high boots (feet)
```

### Streetwear (Mild, creative layering)
```
Long sleeve striped tee (under) + Oversized distressed tee (base) + Cargo pants (bottom) + Sneakers (feet)
```

---

## Files to Change

### Backend

| File | Change | Purpose |
|------|--------|---------|
| `services/storage/schema.sql` | Add `layer_position` column, `layer_role` column | Data model |
| `services/clothing_taxonomy.py` | Add `LAYER_MAP`, `FLEX_RULES`, `NO_FLEX`, `underlayers` subcategory, new item types | Layer classification |
| `services/storage/closet_db.py` | Add `get_matching_items_by_layer`, `get_semantic_candidates_by_layer` (same as existing `get_matching_items` but WHERE `layer_position = %s` instead of `category = %s`) | Database layer |
| `methods/generation.py` | Add `get_candidates_for_layer`, `merge_and_score_candidates` (extracted from existing inline logic), `cross_product_required`, `resolve_pick_one`, `resolve_anchor_with_layers`, `get_flex_candidates` | New functions |
| `methods/generation.py` | Replace flat category fetch with layer-slot fetch, pruned 2-phase composition, gap signal emission | Core generation rewrite |
| `methods/generation.py` | Remove `layers` object from `infer_outfit_targets` prompt, derive slots from weather via `WEATHER_LAYER_RULES` | LLM target inference |
| `api/routes/outfits.py` | Save `layer_role` in outfit_items on outfit create | Outfit persistence |
| `api/routes/closet.py` | Set `layer_position` during item ingestion | Ingestion |
| `controller/mira_controller.py` | Set `layer_position` during LiveKit ingestion | Ingestion (live) |

### Frontend

| File | Change | Purpose |
|------|--------|---------|
| `services/api/types.ts` | Add `layerPosition` to ClothingItem, `layerRole` to OutfitItem | Types |
| `screens/OutfitLabScreen.tsx` | Display items grouped by layer role, show gap messages | UI |

---

## Estimated Effort

- Day 1: Schema changes + taxonomy updates + LAYER_MAP + FLEX_RULES + NO_FLEX + backfill
- Day 2: Database layer (`get_matching_items_by_layer`, `get_semantic_candidates_by_layer` in closet_db.py) + `get_candidates_for_layer` wrapper in generation.py + ingestion pipeline (auto-assign layer_position)
- Day 3: `resolve_pick_one` + `resolve_anchor_with_layers` + remove `layers` from LLM prompt
- Day 4: Generation rewrite — layer-slot fetching + pruned 2-phase composition (Phase 1 cross-product + Phase 2 greedy attach)
- Day 5: `get_flex_candidates` + flex scoring + full-body (dress) composition
- Day 6: Gap signal emission + save layer_role in outfit_items + frontend type updates + gap display
- Day 7: Testing across all weather/layer combos, anchor + layering, flex scenarios, edge cases

**~7 days total**

---

## How This Connects to Tracking

The AI quality tracking system (ai_quality branch) benefits directly:

### outfit_generations table

`generation_context` JSONB gains layer info:

```json
{
  "trigger": "ai",
  "weather": "Cool",
  "layers_used": ["under", "base", "bottom", "feet"],
  "layer_items": {
    "under": "striped_long_sleeve",
    "base": "graphic_tee",
    "bottom": "jeans",
    "feet": "boots"
  },
  "flex_used": [
    {"item": "dress_shirt", "from": "base", "to": "under", "penalty": 0.05}
  ],
  "gaps_detected": [
    {"slot": "outer", "weather": "Cool", "reason": "No outer layer items"}
  ]
}
```

### What the AI learns from layered outfits

1. **Which layer combos get saved?** If users consistently save `under + outer`
   (skipping mid) in fall, the system learns that 2-layer is preferred over 3.

2. **Which items work as underlayers?** If a specific striped long sleeve gets
   saved in 5 different `under` role outfits, it's a strong underlayer piece.

3. **Weather accuracy:** If users in 55°F weather keep dismissing 3-layer
   outfits and saving 1-layer, the weather thresholds need adjustment.

4. **Gender patterns:** If women save `tights + dress + outer` combos at higher
   rates than `dress + outer` in cool weather, bottom underlayer becomes more
   important in generation.

5. **Gap → purchase conversion:** If generation surfaces "you need an outer
   layer" and the user buys a jacket through Mart within 2 weeks, that's a
   measurable gap resolution event.

6. **Flex patterns:** If dress shirts flex to `under` in 80% of saved outfits
   where they appear, maybe the default should change — or the system should
   proactively suggest shirt-under-sweater combos.

### Calendar connection

When the calendar suggests an outfit for a cold day, it uses the layering
system to ensure the suggestion is weather-appropriate. A calendar entry for
a January Monday will pull from the `Cold` rules, composing a properly layered
outfit — not just a random saved outfit that might be summer-weight.

### Gap → Mart connection

Gap signals from generation feed directly into the `gap_resolution_events`
tracking table. The flow:

```
Generation detects missing outer layer
    → gap_signals emitted
    → Frontend shows "Browse jackets in Mart →"
    → User clicks, browses Mart (mart_events tracked)
    → User buys a jacket (buy_click event)
    → User adds jacket to closet (gap resolved)
    → gap_resolution_events logged with source='generation'
    → Next generation for Cold weather includes the new jacket
```

---

## Summary

| Component | What changes |
|-----------|-------------|
| Data model | `layer_position` on closet_items, `layer_role` on outfit_items |
| Taxonomy | New `underlayers` subcategory, `LAYER_MAP` config, `FLEX_RULES`, `NO_FLEX`, new item types |
| Database layer | New `get_matching_items_by_layer` + `get_semantic_candidates_by_layer` (WHERE layer_position instead of category) |
| New functions | `get_candidates_for_layer`, `merge_and_score_candidates`, `cross_product_required`, `resolve_pick_one`, `resolve_anchor_with_layers`, `get_flex_candidates` |
| Ingestion | Auto-assign `layer_position` from (category, subcategory) |
| LLM inference | Remove `layers` object from prompt; weather alone drives slot selection |
| Generation | Layer-slot fetching replaces flat category fetch; pruned 2-phase composition |
| Anchor system | Detect anchor's layer_position, lock its slot, fill remaining slots around it |
| Flex handling | Typed rules with per-item-type penalties and blocklist; native items always preferred |
| Composition | Phase 1: required cross-product O(n³), Phase 2: greedy attach to top 10 |
| Gap signals | Missing required/suggested slots emit gaps → Mart recommendations |
| Saving | `layer_role` stored per item in each outfit |
| Tracking | Layer context + flex usage + gaps in generation_context JSONB |
