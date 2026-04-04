# Mira Fashion Analysis Logic

> **Technical Deep-Dive into Mira's Fashion Intelligence**
> 
> How Mira creates outfits, evaluates style, gives feedback, and determines what is fashionable.
> Last Updated: February 3, 2026

---

## Table of Contents

1. [Overview: Mira's Fashion Brain](#1-overview-miras-fashion-brain)
2. [Semantic Understanding](#2-semantic-understanding)
3. [The Formality System](#3-the-formality-system)
4. [The Vibes System](#4-the-vibes-system)
5. [Color & Palette Logic](#5-color--palette-logic)
6. [Outfit Generation Algorithm](#6-outfit-generation-algorithm)
7. [Scoring & Rating System](#7-scoring--rating-system)
8. [User Preference Integration](#8-user-preference-integration)
9. [Weather & Context Awareness](#9-weather--context-awareness)
10. [Prompt Engineering](#10-prompt-engineering)
11. [Key Functions Reference](#11-key-functions-reference)

---

## 1. Overview: Mira's Fashion Brain

Mira's fashion analysis operates on a **hybrid intelligence model** that combines:

1. **Deterministic Rules** (~30% of decisions): Fast, predictable scoring based on fashion theory
2. **LLM Judgment** (~70% of decisions): GPT-4V for nuanced style assessment and natural language feedback

### Core Philosophy

```
User Request → Target Inference → Item Scoring → Outfit Combination → Final Ranking
                    ↓                   ↓                ↓                 ↓
                  (LLM)          (Deterministic)   (Deterministic)       (LLM)
```

- **Target Inference**: LLM interprets natural language into structured specs
- **Item Scoring**: Fast deterministic scoring against targets (no LLM)
- **Outfit Combination**: Rule-based combination generation
- **Final Ranking**: LLM provides refined scoring and natural language explanations

### Why Hybrid?

| Approach | Speed | Consistency | Nuance | Cost |
|----------|-------|-------------|--------|------|
| Pure Rules | ⚡ Fast | ✅ Perfect | ❌ Rigid | 💰 Free |
| Pure LLM | 🐢 Slow | ⚠️ Variable | ✅ High | 💸 Expensive |
| **Hybrid** | ⚡ Fast | ✅ Good | ✅ Good | 💰 Optimized |

---

## 2. Semantic Understanding

Every clothing item in Mira has rich **semantic data** extracted by GPT-4V during ingestion:

### 13 Semantic Descriptors

```json
{
  "category": "upper_clothes | pants | shoes | dress | outerwear | ...",
  "color": "primary color name",
  "secondary_color": "if applicable",
  "style": "casual | formal | sporty | bohemian | ...",
  "formality": 1-10,
  "season": "spring | summer | fall | winter | all",
  "material": "cotton | denim | silk | wool | leather | ...",
  "pattern": "solid | striped | plaid | floral | ...",
  "fit": "slim | regular | oversized | relaxed | ...",
  "brand": "if visible",
  "vibes": ["minimal", "cozy", "edgy", ...],
  "occasions": ["work", "casual", "party", ...],
  "description": "A navy blue cotton Oxford button-down shirt with a regular fit",
  "display_name": "Navy Oxford Shirt",
  "base_type": "shirt",
  "tone": "warm | cool | neutral"
}
```

### Semantic Extraction Flow

```
Image Upload → GPT-4V Analysis → JSON Parsing → Database Storage
                    ↓
            analyze_clothing_semantics()
                    ↓
            Prompt: "Extract 13 descriptors..."
                    ↓
            Structured JSON response
```

### Key Semantic Fields for Outfit Generation

| Field | Used For | Importance |
|-------|----------|------------|
| `formality` | Occasion matching | 🔴 Critical |
| `vibes` | Style coherence | 🔴 Critical |
| `color` / `tone` | Palette matching | 🔴 Critical |
| `category` | Structural rules | 🔴 Critical |
| `base_type` | Weather logic | 🟠 High |
| `material` | Weather + vibes | 🟡 Medium |
| `pattern` | Coherence rules | 🟡 Medium |

---

## 3. The Formality System

Formality is a **1-10 scale** that determines how dressy/casual an item or outfit is.

### Formality Scale Definition

| Level | Name | Examples |
|-------|------|----------|
| 1-2 | **Athletic/Lounge** | Gym shorts, yoga pants, sleepwear |
| 3-4 | **Casual** | Jeans, t-shirts, sneakers, hoodies |
| 5-6 | **Smart Casual** | Chinos, button-downs, loafers |
| 7-8 | **Business/Professional** | Blazers, dress shirts, oxfords |
| 9-10 | **Formal/Black Tie** | Suits, gowns, tuxedos |

### Formality Inference Logic

When items don't have explicit formality scores, Mira infers them:

```python
# Style → Formality mapping
_STYLE_TO_FORMALITY = {
    'formal': 8, 'business': 7, 'professional': 7, 'elegant': 8,
    'smart casual': 6, 'smart': 6, 'polished': 6,
    'casual': 4, 'relaxed': 3, 'comfortable': 3,
    'athletic': 2, 'sporty': 2, 'activewear': 2,
    'lounge': 1, 'sleepwear': 1,
    'streetwear': 4, 'urban': 4, 'vintage': 5, 'bohemian': 4,
    'preppy': 6, 'classic': 6, 'minimalist': 5,
}

# Occasion → Formality mapping
_OCCASION_TO_FORMALITY = {
    'black tie': 10, 'gala': 10, 'wedding': 8, 'formal event': 9,
    'office': 7, 'business': 7, 'interview': 7, 'meeting': 7,
    'date': 6, 'dinner': 6, 'brunch': 5,
    'everyday': 4, 'casual': 4, 'weekend': 3,
    'outdoor': 3, 'travel': 4, 'errands': 3,
    'gym': 2, 'workout': 2, 'lounge': 1, 'home': 1,
}
```

### Formality Scoring

```python
# Formality alignment: how close is item to target?
target_formality = targets.get('target_formality', 5)
item_formality = semantic.get('formality', 5)

formality_diff = abs(item_formality - target_formality)
# Score: 1.0 if exact match, 0.0 if 10 points away
formality_score = max(0.0, 1.0 - (formality_diff / 5.0))
```

### Formality Coherence Rule

Items in an outfit should have **similar formality** (within 3 points):

```python
formalities = [get_formality(item) for item in outfit_items]
formality_spread = max(formalities) - min(formalities)

if formality_spread > 3:
    coherence_score -= 0.3  # Penalty for mismatched formality
    # Example: Blazer (8) + Gym shorts (2) = spread of 6 → BAD
```

---

## 4. The Vibes System

**Vibes** are aesthetic descriptors that capture the feeling/mood of an item.

### Vibe Categories

```python
# Core vibes in Mira's system
vibes = [
    'minimal', 'clean', 'simple',           # Minimalist
    'cozy', 'comfortable', 'warm',          # Cozy
    'edgy', 'bold', 'streetwear',           # Edgy
    'elegant', 'sophisticated', 'refined',   # Elegant
    'romantic', 'feminine', 'soft',          # Romantic
    'polished', 'put-together', 'classic',   # Polished
    'sporty', 'athletic', 'functional',      # Sporty
    'bohemian', 'boho', 'artsy',             # Bohemian
    'preppy', 'classic', 'traditional',      # Preppy
    'colorful', 'vibrant', 'playful',        # Fun
]
```

### Vibe Inference from Materials

```python
# Material → Vibes mapping
material = semantic.get('material', '').lower()

if material in ['leather', 'denim']:
    vibes.add('edgy')
elif material in ['silk', 'satin', 'velvet']:
    vibes.add('elegant')
elif material in ['cotton', 'linen']:
    vibes.add('casual')
elif material in ['wool', 'cashmere']:
    vibes.add('cozy')
```

### Vibe Inference from Base Type

```python
# Item type → Implied vibes
type_implied_vibes = {
    'sweater': {'cozy', 'warm', 'comfortable'},
    'hoodie': {'cozy', 'casual', 'comfortable', 'sporty'},
    'blazer': {'polished', 'sophisticated', 'professional'},
    'leather jacket': {'edgy', 'cool', 'statement'},
    't-shirt': {'casual', 'relaxed', 'everyday'},
    'jeans': {'casual', 'versatile', 'everyday'},
}
```

### Vibe Synonyms for Better Matching

```python
vibe_synonyms = {
    'elegant': {'elegant', 'sophisticated', 'refined', 'classy', 'chic'},
    'romantic': {'romantic', 'elegant', 'feminine', 'soft', 'delicate'},
    'polished': {'polished', 'sophisticated', 'put-together', 'refined', 'classic'},
    'casual': {'casual', 'relaxed', 'everyday', 'laid-back', 'comfortable'},
    'sporty': {'sporty', 'athletic', 'activewear', 'gym', 'workout'},
    'edgy': {'edgy', 'bold', 'streetwear', 'urban', 'statement'},
    'cozy': {'cozy', 'comfortable', 'warm', 'soft', 'relaxed'},
    'colorful': {'colorful', 'vibrant', 'bold', 'playful', 'fun', 'bright'},
}
```

### Vibe Incompatibility Rules

**Critical rule**: Some vibes are incompatible with certain occasions:

```python
sporty_vibes = {'sporty', 'athletic', 'gym', 'workout', 'activewear'}
romantic_vibes = {'romantic', 'elegant', 'polished', 'date', 'evening'}
formal_vibes = {'formal', 'professional', 'business', 'interview'}

item_is_sporty = bool(item_vibes & sporty_vibes)
target_is_romantic = bool(target_vibes & romantic_vibes)
target_is_formal = bool(target_vibes & formal_vibes)

# Sporty items are inappropriate for romantic/formal occasions
if item_is_sporty and (target_is_romantic or target_is_formal):
    vibe_score = max(0.0, vibe_score - 0.5)  # Heavy penalty
```

---

## 5. Color & Palette Logic

### Color Tone System

Mira uses a **warm/cool/neutral** tone system for color compatibility:

```python
# Tone classification
WARM_TONES = {'red', 'orange', 'yellow', 'coral', 'rust', 'terracotta', 'gold', 'cream'}
COOL_TONES = {'blue', 'purple', 'green', 'teal', 'navy', 'silver', 'lavender', 'mint'}
NEUTRAL_TONES = {'black', 'white', 'gray', 'grey', 'beige', 'tan', 'cream', 'brown'}
```

### Tone Compatibility Rules

```python
def tones_compatible(tone1: str, tone2: str) -> bool:
    """Check if two color tones work together."""
    # Neutrals go with everything
    if tone1 == 'neutral' or tone2 == 'neutral':
        return True
    
    # Same tones always compatible
    if tone1 == tone2:
        return True
    
    # Warm + Cool = incompatible (unless intentional contrast)
    if (tone1 == 'warm' and tone2 == 'cool') or (tone1 == 'cool' and tone2 == 'warm'):
        return False
    
    return True
```

### Color Similarity Matching

```python
# Color groups for fuzzy matching
color_groups = {
    'neutrals': {'black', 'white', 'gray', 'grey', 'charcoal', 'cream', 'ivory', 'beige', 'tan'},
    'blues': {'blue', 'navy', 'cobalt', 'royal blue', 'sky blue', 'light blue', 'dark blue', 'indigo'},
    'greens': {'green', 'olive', 'forest', 'sage', 'mint', 'emerald', 'hunter', 'khaki'},
    'browns': {'brown', 'tan', 'camel', 'cognac', 'chocolate', 'coffee', 'rust', 'terracotta'},
    'reds': {'red', 'burgundy', 'maroon', 'wine', 'crimson', 'cherry', 'scarlet'},
    'pinks': {'pink', 'blush', 'rose', 'coral', 'salmon', 'fuchsia', 'magenta'},
    'purples': {'purple', 'violet', 'plum', 'lavender', 'lilac', 'mauve'},
}

def _colors_similar(color1: str, color2: str) -> bool:
    """Check if two colors are in the same family."""
    for group in color_groups.values():
        if color1 in group and color2 in group:
            return True
    return False
```

### Explicit Color Request Handling

When users request specific colors ("red outfit"), Mira boosts color importance:

```python
# Detect explicit color request
explicit_color_request = len(target_palette) <= 2  # Small palette = specific request
primary_color = target_palette[0] if target_palette else None

if explicit_color_request:
    # Boost palette weight from 20% to 40%
    palette_weight = 0.40
    formality_weight = 0.20
    vibe_weight = 0.20
    
    # Apply PRIMARY COLOR MULTIPLIER
    if palette_score >= 0.9:  # Perfect match
        multiplier = 1.2  # 20% boost
    elif palette_score < 0.5:  # Non-matching
        multiplier = 0.8  # 20% penalty
```

### Pattern Compatibility

**Rule**: Maximum 1 patterned item per outfit

```python
patterns = [item.get('pattern', 'solid') for item in outfit_items]
patterned_count = sum(1 for p in patterns if p.lower() not in ['solid', 'plain', 'none'])

if patterned_count > 1:
    coherence_score -= 0.3  # Penalty for multiple patterns
```

---

## 6. Outfit Generation Algorithm

### High-Level Flow

```
User Request: "casual brunch outfit"
        ↓
┌─────────────────────────────────────────────────────┐
│  1. TARGET INFERENCE (LLM)                          │
│     "casual brunch outfit" →                        │
│     {                                               │
│       target_formality: 5,                          │
│       target_vibes: ["relaxed", "put-together"],    │
│       target_palette: ["navy", "white", "cream"],   │
│       weather: "Mild",                              │
│       layers: {top: true, bottom: true, outer: false}│
│     }                                               │
└─────────────────────────────────────────────────────┘
        ↓
┌─────────────────────────────────────────────────────┐
│  2. RETRIEVE CANDIDATE ITEMS                        │
│     - Query user's closet                           │
│     - Filter by lifecycle_state = 'ACTIVE'          │
│     - Separate by category (tops, bottoms, shoes)   │
└─────────────────────────────────────────────────────┘
        ↓
┌─────────────────────────────────────────────────────┐
│  3. SCORE ITEMS AGAINST TARGETS (Deterministic)     │
│     For each item:                                  │
│       formality_score = match(item.formality, 5)    │
│       vibe_score = overlap(item.vibes, targets)     │
│       palette_score = match(item.color, palette)    │
│       weather_score = appropriate(item, "Mild")     │
│       composite = weighted_avg(all_scores)          │
└─────────────────────────────────────────────────────┘
        ↓
┌─────────────────────────────────────────────────────┐
│  4. GENERATE CANDIDATE OUTFITS                      │
│     - Take top 5 tops × top 5 bottoms              │
│     - = 25 candidate combinations                   │
│     - Score each combination for coherence          │
└─────────────────────────────────────────────────────┘
        ↓
┌─────────────────────────────────────────────────────┐
│  5. BATCH LLM SCORING (Single API call)             │
│     - Send top 10 candidates to GPT-4              │
│     - Get refined scores + reasoning                │
│     - Natural language explanations                 │
└─────────────────────────────────────────────────────┘
        ↓
┌─────────────────────────────────────────────────────┐
│  6. RETURN TOP OUTFIT                               │
│     {                                               │
│       items: [{top}, {bottom}],                    │
│       score: 8.5,                                   │
│       reasoning: "Perfect brunch look...",          │
│       strengths: ["Great color pairing", ...],      │
│       improvements: ["Add a light jacket", ...]     │
│     }                                               │
└─────────────────────────────────────────────────────┘
```

### Target Inference Prompt

```python
system_prompt = """You are a fashion planner for Mira, an AI personal stylist.

Convert the user's outfit request into a precise JSON specification.

CRITICAL RULES:
1. EXPLICIT COLOR REQUESTS → Put that color FIRST in target_palette
   - "red outfit" → target_palette: ["red", "burgundy", "black"]

2. WEATHER/TEMPERATURE REQUESTS → Set weather AND layers.outer
   - "warm outfit" → weather: "Cold", layers.outer: true
   - "summer outfit" → weather: "Hot", layers.outer: false
   
3. OCCASION/FORMALITY → Set target_formality correctly
   - "gym/workout/athletic" → 1-2, vibes: ["sporty", "athletic"]
   - "casual/lounging/errands" → 2-4
   - "brunch/day out/cute outfit" → 4-5
   - "date/dinner/evening out" → 5-7, vibes: ["romantic", "elegant"]
   - "work/business casual" → 5-6
   - "formal/interview/wedding" → 7-9
"""
```

### Item Scoring Formula

```python
def score_item_against_targets(item, targets, user_profile):
    # Individual scores (0.0 - 1.0)
    formality_score = score_formality(item, targets)
    vibe_score = score_vibes(item, targets)
    palette_score = score_palette(item, targets)
    profile_score = score_user_preferences(item, user_profile)
    weather_score = score_weather(item, targets)
    
    # Weighted composite (default weights)
    composite = (
        0.30 * formality_score +
        0.30 * vibe_score +
        0.20 * palette_score +
        0.10 * profile_score +
        0.10 * weather_score
    )
    
    # Apply weather multiplier for cold/hot conditions
    if targets['weather'] in ['Cold', 'Hot']:
        weather_multiplier = 0.3 + (0.7 * weather_score)
        composite *= weather_multiplier
    
    return composite
```

### Outfit Coherence Scoring

```python
def score_outfit_against_targets(outfit_items, targets, user_profile):
    # Score each item
    item_scores = [score_item_against_targets(i, targets, user_profile) 
                   for i in outfit_items]
    
    # Average individual scores
    avg_composite = mean([s['composite_score'] for s in item_scores])
    
    # Coherence adjustments
    coherence = 1.0
    
    # Penalty: Category collisions (two bottoms)
    if has_multiple_bottoms(outfit_items):
        coherence -= 0.5
    
    # Penalty: Formality spread > 3 points
    if formality_spread(outfit_items) > 3:
        coherence -= 0.3
    
    # Penalty: Tone incompatibility
    if not tones_compatible(outfit_items):
        coherence -= 0.2
    
    # Penalty: Multiple patterns
    if pattern_count(outfit_items) > 1:
        coherence -= 0.3
    
    final_score = avg_composite * coherence
    return final_score
```

---

## 7. Scoring & Rating System

### Score Scale (0-10)

| Score | Meaning | Typical Feedback |
|-------|---------|------------------|
| 9-10 | **Exceptional** | "This outfit is perfectly put together!" |
| 7-8 | **Great** | "This looks great, minor tweaks possible" |
| 5-6 | **Good** | "Solid outfit, some room for improvement" |
| 3-4 | **Needs Work** | "Some elements don't quite work together" |
| 1-2 | **Poor** | "This combination doesn't work well" |

### Two Rating Modes

#### 1. Rate from Photo (`score_outfit_from_photo`)

Used when user is wearing the outfit and wants real-time feedback.

```python
def score_outfit_from_photo(image_data, occasion, season, weather):
    """
    Rate outfit from photo using GPT-4V.
    
    Returns:
        {
            'score': 0-10,
            'reasoning': "Detailed explanation...",
            'strengths': ["Good color coordination", ...],
            'improvements': ["Consider adding a belt", ...]
        }
    """
```

#### 2. Rate from Items (`score_outfit_from_items`)

Used for saved outfits or AI-generated combinations.

```python
def score_outfit_from_items(item_ids, occasion, targets=None):
    """
    Rate outfit from closet items.
    
    When targets provided:
    1. Compute structural scores (deterministic)
    2. Pass to GPT-4 as context
    3. Get refined score with natural language
    
    Returns:
        {
            'score': 0-10,
            'reasoning': "...",
            'strengths': [...],
            'improvements': [...],
            'structural_scores': {...}  # If targets provided
        }
    """
```

### Structural vs. LLM Scoring

**Structural scores** (deterministic) provide grounding for LLM feedback:

```python
# Compute deterministic scores
structural_scores = score_outfit_against_targets(items, targets, user_profile)

# Format for LLM context (hidden from user)
context = f"""
INTERNAL ANALYSIS (guide your feedback, don't expose numbers):
- Formality alignment: {'good' if formality_score >= 0.7 else 'needs attention'}
- Style vibe match: {'strong' if vibe_score >= 0.7 else 'could be better'}
- Color harmony: {'cohesive' if palette_score >= 0.7 else 'mixed'}

IMPORTANT: Give natural, conversational feedback like a stylist friend would.
DO NOT mention scores, percentages, or "formality spread" to the user.
"""
```

### Comparison Mode

Mira can compare outfits against reference images:

```python
# Compare to reference outfit
if comparison_mode and reference_images:
    ref_type = reference_images[0].get('type')  # 'outfit', 'inspiration', 'location'
    
    if ref_type == 'outfit':
        prompt = "Compare these two outfits..."
    elif ref_type == 'inspiration':
        prompt = "Does this outfit capture the vibe of the inspiration?"
    elif ref_type == 'location':
        prompt = "Is this outfit appropriate for this destination?"
```

---

## 8. User Preference Integration

### Preference Sources

1. **Manual Preferences**: User-set style/color preferences
2. **Pinterest Style DNA**: Analyzed from Pinterest boards
3. **Closet Analysis**: Inferred from what user owns

### Preference Schema

```python
user_profile = {
    'style_preferences': {
        # Original format
        'preferred_style': 'minimalist',
        'vibes': ['clean', 'modern', 'simple'],
        
        # Pinterest format
        'overall_style': 'minimalist',
        'style_keywords': ['clean', 'modern'],
        'preferred_fits': ['slim', 'tailored'],
        'aesthetic_references': ['Scandinavian', 'Japanese']
    },
    'color_preferences': {
        # Original format
        'favorites': ['navy', 'white', 'gray'],
        'avoid': ['orange', 'neon'],
        'warm_tones': False,
        'cool_tones': True,
        'neutral': True,
        
        # Pinterest format
        'color_palette': ['navy', 'white', 'gray']
    }
}
```

### Profile Scoring Logic

```python
def score_profile_match(item, user_profile):
    style_prefs = user_profile.get('style_preferences', {})
    
    # Normalize Pinterest vs. original format
    user_style = style_prefs.get('preferred_style') or style_prefs.get('overall_style')
    user_vibes = style_prefs.get('vibes') or style_prefs.get('style_keywords')
    user_colors = style_prefs.get('color_preferences') or style_prefs.get('color_palette')
    user_fits = style_prefs.get('preferred_fits', [])
    
    # Score each dimension
    scores = []
    
    # Style match
    if user_style and item_style:
        scores.append(1.0 if user_style in item_style else 0.0)
    
    # Vibe overlap
    if user_vibes and item_vibes:
        overlap = len(set(user_vibes) & set(item_vibes))
        scores.append(min(1.0, overlap / 2))
    
    # Color match
    if user_colors and item_color:
        scores.append(1.0 if item_color in user_colors else 0.0)
    
    # Fit match
    if user_fits and item_fit:
        scores.append(1.0 if item_fit in user_fits else 0.0)
    
    return mean(scores) if scores else 0.5
```

### Preference Context in Prompts

```python
def _build_style_preferences_context(user_profile):
    """Build context string for LLM prompts."""
    
    parts = []
    if overall_style:
        parts.append(f"Their usual style: {overall_style}")
    if colors:
        parts.append(f"Preferred colors: {', '.join(colors[:5])}")
    if keywords:
        parts.append(f"Style vibes: {', '.join(keywords[:5])}")
    if fits:
        parts.append(f"Preferred fits: {', '.join(fits[:3])}")
    
    return """
USER'S PERSONAL STYLE (from their Pinterest):
""" + "\n".join(f"- {p}" for p in parts) + """

Consider how well this outfit aligns with their personal style preferences.
"""
```

---

## 9. Weather & Context Awareness

### Weather Classifications

```python
weather_levels = ['Hot', 'Warm', 'Mild', 'Cool', 'Cold']
```

### Item Warmth Classification

```python
# Warm items (good for cold weather)
warm_items = {
    'jacket', 'coat', 'sweater', 'hoodie', 'cardigan', 
    'blazer', 'fleece', 'parka', 'pullover', 'knit', 
    'wool', 'leather jacket'
}

# Cool items (good for hot weather)
cool_items = {
    't-shirt', 'tee', 'tank', 'shorts', 'short sleeve', 
    'sleeveless', 'linen', 'sandals'
}

# Determine item warmth
item_is_warm = any(w in item_base_type for w in warm_items)
item_is_cool = any(c in item_base_type for c in cool_items)
```

### Weather Scoring

```python
def score_weather(item, targets):
    target_weather = targets.get('weather', 'Mild')
    
    if target_weather in ['Cold', 'Cool']:
        # Want warm items
        if item_is_warm:
            return 1.0
        elif item_is_cool:
            return 0.1  # Strong penalty
        else:
            return 0.5  # Neutral
            
    elif target_weather in ['Hot', 'Warm']:
        # Want cool items
        if item_is_cool:
            return 1.0
        elif item_is_warm:
            return 0.2  # Penalty
        else:
            return 0.5
    
    return 0.5  # Mild weather - anything goes
```

### Weather as a Multiplier

Weather score acts as a **multiplier** to ensure inappropriate items can't score well:

```python
# weather_score of 0.1 (t-shirt in cold) → 0.4 multiplier (60% penalty)
# weather_score of 1.0 (sweater in cold) → 1.0 multiplier (no penalty)
weather_multiplier = 0.3 + (0.7 * weather_score)
final_score = base_composite * weather_multiplier
```

### Layers Logic

```python
# Target inference includes layer requirements
targets['layers'] = {
    'top': True,      # Need a top
    'bottom': True,   # Need pants/skirt
    'outer': True,    # Need jacket/coat (for cold weather)
    'shoes': True,    # Include footwear
    'accessories': False  # No accessories needed
}

# "warm outfit" → layers.outer = True
# "summer outfit" → layers.outer = False
```

---

## 10. Prompt Engineering

### Key Prompts

#### Target Inference Prompt

Located in `infer_outfit_targets()`:

```
You are a fashion planner for Mira, an AI personal stylist.

Convert the user's outfit request into a precise JSON specification.

CRITICAL RULES:
1. EXPLICIT COLOR REQUESTS → Put that color FIRST in target_palette
2. WEATHER/TEMPERATURE REQUESTS → Set weather AND layers.outer
3. OCCASION/FORMALITY → Set target_formality correctly
4. GYM requests MUST have sporty vibes, low formality
5. DATE requests MUST have romantic/elegant vibes, moderate-high formality
```

#### Outfit Scoring Prompt

Located in `prompts/score_outfit_from_items.txt`:

```
You are MIRA, a friendly and knowledgeable fashion AI stylist.

Rate this outfit for the occasion: {occasion}
Season: {season}, Weather: {weather}

ITEMS IN OUTFIT:
{items}

Provide a score 0-10 and explain like a supportive stylist friend would.

Respond in JSON:
{
  "score": <number>,
  "reasoning": "<friendly explanation>",
  "strengths": ["<what works>", ...],
  "improvements": ["<suggestions>", ...]
}
```

#### Photo Rating Prompt

Located in `prompts/score_outfit_from_photo.txt`:

```
Rate the outfit in this photo for: {occasion}
Season: {season}, Weather: {weather}

Consider:
- Color coordination
- Fit appropriateness
- Style coherence
- Occasion suitability

Be supportive but honest. Give actionable feedback.
```

### Prompt Best Practices

1. **Be specific about output format**: Always specify JSON schema
2. **Include CRITICAL RULES**: Override common LLM mistakes
3. **Hide technical details**: "DO NOT mention scores or percentages"
4. **Be conversational**: "like a stylist friend would"
5. **Include context**: Occasion, season, weather, user preferences

---

## 11. Key Functions Reference

### Generation Functions

```python
# Main outfit creation
def create_outfit(
    user_id: str,
    user_prompt: str,
    seed_items: List[str] = [],     # Items to build around
    anchor: Optional[Dict] = None,   # Specific anchor item
    top_n_candidates: int = 3,
    user_profile: Optional[Dict] = None,
    excluded_item_ids: Optional[List[str]] = None
) -> Dict:
    """Returns: {outfit_id, items, score, reasoning, strengths, improvements}"""

# Suggest complementary items
def suggest_complementary_items(
    user_id: str,
    item_ids: List[str],
    category: str,
    num_suggestions: int = 3,
    occasion: Optional[str] = None
) -> List[Dict]:
    """Returns: List of items with match_score"""

# Convert text to structured targets
def infer_outfit_targets(
    user_profile: Dict,
    request_text: str,
    context: Dict,
    llm_client: Any
) -> Dict:
    """Returns: {target_formality, target_vibes, target_palette, layers, ...}"""

# Score item (deterministic)
def score_item_against_targets(item: Dict, targets: Dict, user_profile: Dict) -> Dict:
    """Returns: {formality_score, vibe_score, palette_score, composite_score, ...}"""

# Score outfit (deterministic)
def score_outfit_against_targets(items: List[Dict], targets: Dict, user_profile: Dict) -> Dict:
    """Returns: {avg_formality_score, avg_vibe_score, coherence_score, composite_score}"""
```

### Rating Functions

```python
# Rate from photo (GPT-4V)
def score_outfit_from_photo(
    image_data: bytes,
    occasion: str = "Casual",
    season: str = "All seasons",
    weather: str = "Mild",
    user_context: Optional[str] = None,
    comparison_mode: bool = False
) -> Dict:
    """Returns: {score, reasoning, strengths, improvements}"""

# Rate from items (hybrid)
def score_outfit_from_items(
    item_ids: List[str],
    occasion: str = "Casual",
    targets: Optional[Dict] = None,  # Enables structural scoring
    user_profile: Optional[Dict] = None
) -> Dict:
    """Returns: {score, reasoning, strengths, improvements, structural_scores}"""

# Check two items compatibility
def check_compatibility_visual(item1_id: str, item2_id: str) -> Dict:
    """Returns: {compatible, score, reasoning, styling_tips}"""

# Rate item for occasion
def rate_item_for_occasion(item_id: str, occasion: str) -> Dict:
    """Returns: {score, appropriate, reasoning, suggestions}"""
```

### Retrieval Functions

```python
# Get similar items (FashionCLIP)
def get_matching_items(
    user_id: str,
    target_embedding: List[float],
    top_k: int = 10,
    category: Optional[str] = None
) -> List[Dict]:

# Get closet items with filters
def get_closet_items(
    user_id: str,
    category: Optional[str] = None,
    color: Optional[str] = None,
    style: Optional[str] = None,
    limit: Optional[int] = None
) -> List[Dict]:

# Check for duplicate items
def check_duplicate_item(
    user_id: str,
    image_embedding: List[float],
    threshold: float = 0.92
) -> Optional[Dict]:
```

---

## Summary

Mira's fashion intelligence is built on:

1. **Rich Semantic Data**: 13 descriptors per item extracted by GPT-4V
2. **Formality Scale**: 1-10 scale matching items to occasions
3. **Vibes System**: Aesthetic descriptors with synonym expansion and incompatibility rules
4. **Color Logic**: Warm/cool tones, color families, explicit request handling
5. **Hybrid Scoring**: Deterministic rules (fast) + LLM judgment (nuanced)
6. **User Preferences**: Pinterest integration + manual preferences
7. **Weather Awareness**: Item warmth classification with multiplier penalties

The system prioritizes:
- **Speed**: Deterministic scoring on hot paths
- **Consistency**: Rules ensure predictable behavior
- **Nuance**: LLM provides natural language and edge case handling
- **Cost Efficiency**: Batched LLM calls, caching, lazy loading

---

*For implementation details, see [generation.py](backend/methods/generation.py) and [rating.py](backend/methods/rating.py)*
