# Mira Styling Profile System - Complete Specification

> **Personal Style Learning & Color Intelligence**
> 
> How Mira learns user preferences, integrates personal color analysis, and personalizes recommendations.
> Last Updated: February 3, 2026

---

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [System Architecture Overview](#2-system-architecture-overview)
3. [The Five Style Dials](#3-the-five-style-dials)
4. [Color Palette Analysis (Selfie-Based)](#4-color-palette-analysis-selfie-based)
5. [Pinterest-Based Seeding](#5-pinterest-based-seeding)
6. [Fit Preference Inference](#6-fit-preference-inference)
7. [Learning Loop & Dial Adjustment](#7-learning-loop--dial-adjustment)
8. [Integration with Outfit Generation](#8-integration-with-outfit-generation)
9. [Educational Feedback Layer](#9-educational-feedback-layer)
10. [Database Schema](#10-database-schema)
11. [Implementation Phases](#11-implementation-phases)
12. [Open Design Decisions](#12-open-design-decisions)
13. [Success Metrics](#13-success-metrics)

---

## 1. Executive Summary

### What This System Does

The **Styling Profile System** is Mira's personalization engine. It learns each user's aesthetic preferences and biological color compatibility to deliver increasingly personalized outfit recommendations.

### Core Components

| Component | Purpose | Data Source | When Active |
|-----------|---------|-------------|-------------|
| **5 Style Dials** | Quantify aesthetic preferences (0-10 scales) | Pinterest + outfit feedback | Day 1 (Pinterest seed) |
| **Color Palette Analysis** | Identify flattering colors based on skin/hair/eyes | Selfie analysis (onboarding) | Day 1 (optional) |
| **Signature Items** | Detect personally meaningful pieces | Pinterest frequency + closet usage | Day 1 (Pinterest seed) |
| **Fit Preferences** | Learn body proportion preferences | Closet fit patterns + onboarding | Week 2+ (needs data) |
| **Learning Loop** | Refine dials from outfit feedback | Save/like/reject actions | After 5+ interactions |

### Key Design Principles

1. **Global Baseline First**: Start with one set of dials, add per-context modifiers later (when data exists)
2. **Cold Start via Pinterest**: Extract initial preferences from Pinterest boards before first outfit
3. **Biological Constraints**: Use color palette data to guide (not override) recommendations
4. **Graceful Degradation**: Every component optional — missing data = neutral score, not failure
5. **Exponential Smoothing**: Prevent dial thrashing with 0.8/0.2 weighted updates

---

## 2. System Architecture Overview

### Data Flow

```
User Onboarding
    ↓
┌─────────────────────────────────────────────────────────┐
│  1. SELFIE → Color Palette Analysis (Optional)         │
│     - Personal color season (e.g., "Soft Autumn")      │
│     - Best colors, avoid colors                        │
│     - Undertone, metal preference                      │
└─────────────────────────────────────────────────────────┘
    ↓
┌─────────────────────────────────────────────────────────┐
│  2. PINTEREST → Style DNA Extraction (Optional)         │
│     - Aesthetic keywords → dial initialization         │
│     - Category frequency → signature candidates        │
│     - Color preferences → closet preferences           │
└─────────────────────────────────────────────────────────┘
    ↓
┌─────────────────────────────────────────────────────────┐
│  3. ONBOARDING QUESTIONS (Optional)                     │
│     - Fit preference: "Fitted, Regular, or Oversized?" │
│     - Context priorities: "Office, Dates, or Casual?"  │
└─────────────────────────────────────────────────────────┘
    ↓
User Profile Created
    ↓
┌─────────────────────────────────────────────────────────┐
│  USER ADDS CLOSET ITEMS                                 │
│     - Fit pattern analysis begins                      │
│     - Signature item detection (usage frequency)       │
└─────────────────────────────────────────────────────────┘
    ↓
┌─────────────────────────────────────────────────────────┐
│  USER GENERATES OUTFITS                                 │
│     - Dials influence target inference                 │
│     - Color palette scores items                       │
│     - Fit preferences filter candidates                │
└─────────────────────────────────────────────────────────┘
    ↓
┌─────────────────────────────────────────────────────────┐
│  USER SAVES/REJECTS OUTFITS                             │
│     - Analyze outfit traits                            │
│     - Update dials (exponential smoothing)             │
│     - Reinforce/weaken preferences                     │
└─────────────────────────────────────────────────────────┘
    ↓
Personalization Improves Over Time
```

---

## 3. The Five Style Dials

### Overview

Style dials quantify aesthetic preferences as **0-10 continuous scales**. They start with Pinterest-inferred values and evolve through outfit feedback.

### Critical Design Decision: Global vs. Per-Context

**Initial Implementation: Global Baseline**

```python
user.style_dials = {
    "structured_relaxed": 4.2,      # Global preference
    "minimal_maximal": 7.8,
    "quiet_loud": 3.1,
    "classic_experimental": 5.5,
    "contrast": 4.0
}
```

**Why global first:**
- **Data efficiency**: One dial converges faster than 3 context-specific dials
- **Cold start**: New users need recommendations immediately
- **User comprehension**: "You lean minimal (7/10)" is clearer than per-context breakdowns
- **Most users**: Have a core aesthetic that shifts situationally, not separate personalities

**Future Enhancement: Context Modifiers** (Phase 3, 6+ months)

```python
# After 10+ saved outfits per context
user.context_modifiers = {
    "office": {"structured_relaxed": +1.5},  # More structured at work
    "date": {"quiet_loud": +2.0},             # Bolder on dates
    "casual": {}                              # No adjustment
}

# Applied during generation
effective_dials = apply_context(
    base_dials=user.style_dials,
    context="office",
    modifiers=user.context_modifiers
)
# → structured_relaxed: 5.7 (shifted from 4.2)
```

---

### Dial 1: Structured ↔ Relaxed (0-10)

**What it measures:** Tailoring, formality of silhouette, fit precision

| Score | Interpretation | Visual Cues |
|-------|---------------|-------------|
| 0-3 | **Highly Structured** | Blazers, tailored pants, button-downs dominant |
| 4-6 | **Balanced** | Mix of structured and relaxed pieces |
| 7-10 | **Highly Relaxed** | Hoodies, joggers, oversized fits, draped silhouettes |

**Pinterest Detection Logic:**

```python
def infer_structured_relaxed(pinterest_data):
    """
    Analyze Pinterest aesthetics for structure preference.
    
    Signals:
    - "tailored", "blazer", "structured" keywords → low score
    - "oversized", "relaxed", "cozy" keywords → high score
    """
    
    aesthetics = pinterest_data["preferences"]["aesthetics"]
    keywords = pinterest_data["preferences"]["style_keywords"]
    
    score = 5.0  # Start neutral
    
    # Structured signals
    structured_keywords = ["tailored", "polished", "blazer", "formal", "fitted"]
    relaxed_keywords = ["oversized", "relaxed", "cozy", "slouchy", "comfortable"]
    
    for keyword in keywords:
        if keyword in structured_keywords:
            score -= 1.0
        elif keyword in relaxed_keywords:
            score += 1.0
    
    # Clip to 0-10 range
    return max(0.0, min(10.0, score))
```

**Closet Analysis (Phase 4):**

```python
def analyze_structured_relaxed_from_closet(closet_items):
    """Learn from actual wardrobe contents."""
    
    structured_count = sum(
        1 for item in closet_items 
        if item.style in ["formal", "business", "tailored"]
    )
    
    relaxed_count = sum(
        1 for item in closet_items
        if item.style in ["casual", "relaxed", "oversized"]
    )
    
    total = structured_count + relaxed_count
    if total == 0:
        return 5.0  # Neutral
    
    # Ratio → score
    # More relaxed = higher score
    return 10.0 * (relaxed_count / total)
```

---

### Dial 2: Minimal ↔ Maximal (0-10)

**What it measures:** Visual complexity, pattern density, "less is more" vs. "more is more"

| Score | Interpretation | Visual Cues |
|-------|---------------|-------------|
| 0-3 | **Highly Minimal** | Solid colors, clean lines, no embellishment |
| 4-6 | **Balanced** | Some patterns, selective detail |
| 7-10 | **Highly Maximal** | Prints, layering, accessories, visual richness |

**Pinterest Detection Logic:**

```python
def infer_minimal_maximal(pinterest_data):
    """
    Analyze Pinterest for complexity preference.
    
    Signals:
    - "minimalist", "clean", "simple" → low score
    - "layered", "print", "pattern", "eclectic" → high score
    """
    
    aesthetics = pinterest_data["preferences"]["aesthetics"]
    patterns = pinterest_data["preferences"]["common_patterns"]
    
    score = 5.0
    
    # Minimal signals
    if "minimalist" in aesthetics:
        score -= 2.0
    if "clean" in aesthetics or "simple" in aesthetics:
        score -= 1.0
    
    # Maximal signals
    if "eclectic" in aesthetics or "bohemian" in aesthetics:
        score += 2.0
    
    # Pattern analysis
    if patterns == ["solid"]:
        score -= 1.5  # Strong minimal preference
    elif len(patterns) > 3:
        score += 1.5  # Variety = maximal
    
    return max(0.0, min(10.0, score))
```

**Closet Analysis:**

```python
def analyze_minimal_maximal_from_closet(closet_items):
    """Pattern ratio reveals complexity preference."""
    
    solid_count = sum(
        1 for item in closet_items
        if item.pattern in ["solid", "plain", "none"]
    )
    
    patterned_count = len(closet_items) - solid_count
    
    # More patterns = higher maximal score
    if len(closet_items) == 0:
        return 5.0
    
    pattern_ratio = patterned_count / len(closet_items)
    return 10.0 * pattern_ratio
```

---

### Dial 3: Quiet ↔ Loud (0-10)

**What it measures:** Color boldness, saturation, statement-making intensity

| Score | Interpretation | Visual Cues |
|-------|---------------|-------------|
| 0-3 | **Highly Quiet** | Neutrals, muted tones, understated |
| 4-6 | **Balanced** | Controlled pops of color, selective boldness |
| 7-10 | **Highly Loud** | Saturated colors, statement pieces, attention-grabbing |

**Pinterest Detection Logic:**

```python
def infer_quiet_loud(pinterest_data):
    """
    Analyze Pinterest color boldness.
    
    Signals:
    - Neutral palette → low score
    - Bright/saturated colors → high score
    """
    
    colors = pinterest_data["preferences"]["dominant_colors"]
    
    neutral_colors = {"black", "white", "gray", "grey", "beige", "tan", "navy", "brown"}
    bold_colors = {"red", "orange", "yellow", "pink", "purple", "emerald", "cobalt"}
    
    neutral_count = sum(1 for c in colors if c in neutral_colors)
    bold_count = sum(1 for c in colors if c in bold_colors)
    
    total = len(colors)
    if total == 0:
        return 5.0
    
    # Ratio-based scoring
    neutral_ratio = neutral_count / total
    bold_ratio = bold_count / total
    
    # High neutral ratio = quiet
    # High bold ratio = loud
    score = 5.0 + (5.0 * bold_ratio) - (3.0 * neutral_ratio)
    
    return max(0.0, min(10.0, score))
```

**Integration with Color Palette Analysis:**

```python
def constrain_quiet_loud_by_color_season(user):
    """
    Color seasons have natural loudness ranges.
    
    Soft seasons can't pull off high saturation.
    Bright seasons need some intensity.
    """
    
    season = user.color_palette.get("season")
    if not season:
        return user.style_dials["quiet_loud"]  # No constraint
    
    # Natural loudness ranges by season
    SEASON_LOUDNESS = {
        "Soft Autumn": (2, 6),    # Can't be too loud
        "Soft Summer": (2, 5),
        "Bright Winter": (4, 9),  # Can handle intensity
        "Bright Spring": (5, 10),
        "Clear Spring": (4, 8),
        "Deep Autumn": (3, 7),
        "Deep Winter": (3, 8),
        "Light Spring": (4, 7),
        "Light Summer": (3, 6),
        "Warm Spring": (4, 8),
        "Warm Autumn": (3, 7),
        "Cool Summer": (2, 6),
        "Cool Winter": (3, 8)
    }
    
    min_loud, max_loud = SEASON_LOUDNESS.get(season, (0, 10))
    
    # Clip learned preference within natural range
    current = user.style_dials["quiet_loud"]
    return max(min_loud, min(max_loud, current))
```

---

### Dial 4: Classic ↔ Experimental (0-10)

**What it measures:** Trend adoption, silhouette novelty, risk-taking in style

| Score | Interpretation | Visual Cues |
|-------|---------------|-------------|
| 0-3 | **Highly Classic** | Timeless pieces, traditional silhouettes, safe choices |
| 4-6 | **Balanced** | Classic base with selective trend pieces |
| 7-10 | **Highly Experimental** | Avant-garde, trend-forward, unconventional |

**Pinterest Detection Logic:**

```python
def infer_classic_experimental(pinterest_data):
    """
    Analyze Pinterest for trend-adoption tendency.
    
    Signals:
    - "classic", "timeless", "wardrobe staples" → low score
    - "trendy", "avant-garde", "fashion-forward" → high score
    """
    
    aesthetics = pinterest_data["preferences"]["aesthetics"]
    keywords = pinterest_data["preferences"]["style_keywords"]
    
    score = 5.0
    
    classic_signals = ["classic", "timeless", "traditional", "preppy", "elegant"]
    experimental_signals = ["trendy", "edgy", "avant-garde", "streetwear", "modern"]
    
    for keyword in keywords:
        if keyword in classic_signals:
            score -= 1.0
        elif keyword in experimental_signals:
            score += 1.0
    
    return max(0.0, min(10.0, score))
```

**Closet Analysis:**

```python
def analyze_classic_experimental_from_closet(closet_items):
    """
    Detect experimental tendency from closet contents.
    
    Classic items: button-downs, blazers, chinos, loafers
    Experimental: statement pieces, unusual silhouettes, trend items
    """
    
    classic_categories = {"blazer", "button-down", "chinos", "loafer", "trench coat"}
    experimental_vibes = {"edgy", "streetwear", "avant-garde", "statement"}
    
    classic_count = sum(
        1 for item in closet_items
        if item.base_type in classic_categories
    )
    
    experimental_count = sum(
        1 for item in closet_items
        if any(vibe in experimental_vibes for vibe in item.vibes)
    )
    
    total = classic_count + experimental_count
    if total == 0:
        return 5.0
    
    return 10.0 * (experimental_count / total)
```

---

### Dial 5: Contrast (0-10)

**What it measures:** High vs. low contrast in color pairings

| Score | Interpretation | Visual Cues |
|-------|---------------|-------------|
| 0-3 | **Low Contrast** | Monochrome, tonal dressing, same color family |
| 4-6 | **Medium Contrast** | Controlled contrast (navy + white, gray + black) |
| 7-10 | **High Contrast** | Bold pairings (black + white, complementary colors) |

**Direct Computation from Color Palette:**

```python
def compute_contrast_from_color_palette(user):
    """
    Personal color season reveals natural contrast level.
    
    This is biological, not preference — don't rely on Pinterest.
    """
    
    season = user.color_palette.get("season")
    if not season:
        return 5.0  # Default neutral
    
    # Color seasons have natural contrast levels
    SEASON_CONTRAST = {
        "Soft Autumn": 3.0,
        "Soft Summer": 2.5,
        "Bright Winter": 9.0,
        "Bright Spring": 8.0,
        "Clear Spring": 7.5,
        "Deep Autumn": 6.0,
        "Deep Winter": 8.5,
        "Light Spring": 5.0,
        "Light Summer": 4.0,
        "Warm Spring": 6.5,
        "Warm Autumn": 5.5,
        "Cool Summer": 4.5,
        "Cool Winter": 7.0
    }
    
    return SEASON_CONTRAST.get(season, 5.0)
```

**Why contrast is special:**

Unlike the other 4 dials, **contrast is mostly determined by biology** (color season), not learned preference. The dial can still be adjusted by outfit feedback, but it should be **constrained within the natural range** for the user's season.

```python
def update_contrast_dial_with_constraint(user, new_signal):
    """
    Update contrast dial but stay within season's natural range.
    """
    
    season = user.color_palette.get("season")
    if not season:
        # No constraint
        return 0.8 * user.style_dials["contrast"] + 0.2 * new_signal
    
    # Natural range for this season
    SEASON_CONTRAST_RANGE = {
        "Soft Autumn": (2, 5),
        "Bright Winter": (7, 10),
        # ... etc
    }
    
    min_contrast, max_contrast = SEASON_CONTRAST_RANGE.get(season, (0, 10))
    
    # Exponential smoothing
    learned = 0.8 * user.style_dials["contrast"] + 0.2 * new_signal
    
    # Clip to natural range
    return max(min_contrast, min(max_contrast, learned))
```

---

## 4. Color Palette Analysis (Selfie-Based)

### What This Is

**Personal color analysis** determines which colors objectively flatter the user based on their:
- Skin tone
- Undertone (warm, cool, neutral)
- Hair color
- Eye color

This is **biological data**, not preference. It doesn't change over time (unlike style dials).

### Data Schema

```python
user.color_palette = {
    "season": "Soft Autumn",           # 12 color seasons
    "skin_tone": "warm olive",
    "undertone": "warm",               # warm | cool | neutral
    "hair_color": "dark brown",
    "eye_color": "hazel",
    "best_colors": [
        "olive green",
        "terracotta",
        "warm beige",
        "rust",
        "camel",
        "forest green",
        "chocolate brown",
        "muted gold"
    ],
    "avoid_colors": [
        "bright white",
        "neon pink",
        "cool gray",
        "icy blue",
        "pure black"
    ],
    "metal_preference": "gold",        # gold | silver | rose gold
    "analyzed_at": "2026-02-03T10:30:00Z",
    "source": "webcam_analysis"        # webcam_analysis | hardcoded_demo
    # NOTE: Selfie images are NEVER stored - processed in-browser and discarded
}
```

### The 12 Color Seasons (Reference)

| Season | Characteristics | Best Colors | Worst Colors |
|--------|----------------|-------------|--------------|
| **Soft Autumn** | Warm, muted, low contrast | Olive, rust, warm beige, terracotta | Bright white, neon, cool gray |
| **Soft Summer** | Cool, muted, low contrast | Dusty blue, mauve, soft pink | Black, bright white, orange |
| **Bright Winter** | Cool, clear, high contrast | True white, black, jewel tones | Earth tones, muted colors |
| **Bright Spring** | Warm, clear, high contrast | Coral, turquoise, bright yellow | Black, dark brown, dusty tones |
| **Clear Spring** | Warm, clear, medium-high contrast | Bright coral, warm pink, clear navy | Muted tones, olive, rust |
| **Deep Autumn** | Warm, deep, medium contrast | Chocolate, rust, forest green | Pastels, icy colors, gray |
| **Deep Winter** | Cool, deep, high contrast | Burgundy, emerald, charcoal | Pastels, warm beige, orange |
| **Light Spring** | Warm, light, low-medium contrast | Peach, light coral, warm cream | Black, dark brown, cool tones |
| **Light Summer** | Cool, light, low contrast | Powder blue, lavender, soft pink | Black, bright white, warm tones |
| **Warm Spring** | Warm, clear, medium contrast | Coral, peach, warm green | Black, cool gray, icy blue |
| **Warm Autumn** | Warm, muted, medium contrast | Olive, rust, golden yellow | Cool tones, bright white, pink |
| **Cool Summer** | Cool, muted, low-medium contrast | Rose, dusty blue, lavender | Orange, warm brown, gold |
| **Cool Winter** | Cool, clear, high contrast | True white, black, royal blue | Earth tones, warm colors, orange |

---

### How Color Palette is Used

#### 1. Item Scoring (Immediate Integration)

```python
def score_item_against_targets(item, targets, user_profile):
    """
    Enhanced scoring with color palette integration.
    """
    
    # Existing scores
    formality_score = score_formality(item, targets)
    vibe_score = score_vibes(item, targets)
    palette_score = score_palette(item, targets)  # Request-specific colors
    
    # NEW: Personal color palette alignment
    color_palette_score = score_personal_color_palette(item, user_profile)
    
    # Weighted composite
    composite = (
        0.30 * formality_score +
        0.25 * vibe_score +
        0.15 * palette_score +        # Request colors (lower weight)
        0.15 * color_palette_score +  # NEW: Personal palette (equal weight)
        0.10 * profile_score +
        0.05 * weather_score
    )
    
    return {
        "formality_score": formality_score,
        "vibe_score": vibe_score,
        "palette_score": palette_score,
        "color_palette_score": color_palette_score,  # NEW
        "profile_score": profile_score,
        "weather_score": weather_score,
        "composite_score": composite
    }
```

#### 2. Color Palette Scoring Logic

```python
def score_personal_color_palette(item, user_profile):
    """
    Score how well item color flatters user's coloring.
    
    Returns 0.0-1.0:
    - Item in "best colors" → 1.0
    - Item in "avoid colors" → 0.0
    - Neutral/unknown → 0.5-0.7
    """
    
    palette = user_profile.get("color_palette")
    if not palette:
        return 0.5  # No penalty if user skipped selfie
    
    item_color = item.get("color", "").lower()
    item_secondary = item.get("secondary_color", "").lower()
    
    best_colors = [c.lower() for c in palette.get("best_colors", [])]
    avoid_colors = [c.lower() for c in palette.get("avoid_colors", [])]
    
    # Check primary color
    if item_color in best_colors:
        return 1.0
    elif item_color in avoid_colors:
        return 0.0
    
    # Check color family matching
    for best in best_colors:
        if colors_in_same_family(item_color, best):
            return 0.9
    
    for avoid in avoid_colors:
        if colors_in_same_family(item_color, avoid):
            return 0.1
    
    # Neutral colors get a pass (safe but not optimal)
    NEUTRAL_COLORS = {"black", "white", "navy", "gray", "grey", "beige", "tan", "brown"}
    if item_color in NEUTRAL_COLORS:
        # Adjust based on season
        season = palette.get("season", "")
        
        # Some seasons can't wear pure black/white well
        if season.startswith("Soft") and item_color in ["black", "bright white"]:
            return 0.5  # Not ideal but acceptable
        else:
            return 0.7  # Generally safe
    
    # Unknown color → neutral
    return 0.5
```

#### 3. Color Family Matching

```python
def colors_in_same_family(color1, color2):
    """
    Check if two colors are in the same family.
    
    Example: "rust" and "terracotta" both in warm orange family
    """
    
    COLOR_FAMILIES = {
        "warm_orange": {"rust", "terracotta", "burnt orange", "coral", "peach"},
        "warm_green": {"olive", "moss", "forest green", "sage"},
        "warm_brown": {"chocolate", "camel", "tan", "cognac", "warm beige"},
        "cool_blue": {"navy", "cobalt", "royal blue", "sky blue", "teal"},
        "cool_gray": {"cool gray", "charcoal", "slate"},
        "neutral": {"black", "white", "cream", "ivory", "beige", "gray", "brown"},
        "pink": {"blush", "rose", "dusty pink", "mauve", "fuchsia"},
        "purple": {"lavender", "plum", "violet", "burgundy"},
        "red": {"burgundy", "wine", "crimson", "cherry"},
        "yellow": {"mustard", "golden yellow", "lemon", "cream"}
    }
    
    for family, colors in COLOR_FAMILIES.items():
        if color1 in colors and color2 in colors:
            return True
    
    return False
```

---

### Two Distinct Color Signals

| Signal | What It Measures | Source | Role | Example |
|--------|------------------|--------|------|---------|
| **Color Palette (Biological)** | What colors *objectively suit* user's coloring | Selfie analysis | **Hard guidance** — what should be recommended | "Avoid bright white, suggest warm beige instead" |
| **Color Preferences (Learned)** | What colors user *currently chooses* | Pinterest + closet | **Soft signal** — what user gravitates toward | "User wears mostly black/white" |

**These can conflict — and that's valuable:**

```python
# Detected conflict
user.color_palette["season"] = "Soft Autumn"
user.color_palette["avoid_colors"] = ["bright white", "cool gray"]

closet_colors = extract_dominant_colors(user.closet_items)
# → ["black", "white", "cool gray"]  # 70% of closet

# Diagnosis
conflict_detected = True
conflict_summary = (
    "You wear a lot of cool-toned neutrals (white, gray), "
    "but as a Soft Autumn, warm tones (cream, beige, camel) "
    "would be more flattering."
)

# Opportunity
recommendation = {
    "insight": conflict_summary,
    "suggestion": "Try swapping bright white for warm cream",
    "impact": "8 outfits in your closet could be elevated with this change"
}
```

---

### Re-Analysis Workflow

**Users can re-analyze their color palette anytime** (similar to Pinterest re-sync):

```python
# User triggers re-analysis
@router.delete("/profile/color-palette")
async def clear_color_palette(user_id: str):
    """Clear palette to trigger re-analysis."""
    user = await get_user(user_id)
    user.color_palette = None
    await save_user(user)
    return {"message": "Palette cleared. Please re-analyze."}

# User completes new analysis
# Frontend sends new palette JSON from analyzer
# Backend stores updated palette with new analyzed_at timestamp
```

**When to re-analyze:**
- After significant tan (seasonal changes)
- Hair color change (dye, highlights)
- Aging (skin tone shifts over time)
- Initial analysis felt wrong
- User requests it

**UI Flow (iOS app, tested with HTML):**
```
Profile > Color Palette
  Your Season: Soft Autumn
  Analyzed: 2 weeks ago
  
  [Re-Analyze Colors]  ← Launches color analyzer
  
  Note: Use this if you've tanned, changed hair color, 
  or want to update your palette.
```

### Educational Feedback Examples

**Current (generic):**
```
"This navy blazer pairs well with your beige pants."
```

**Enhanced (personal color theory):**
```
"This navy blazer pairs well with your beige pants. Navy is one of 
your best colors as a Soft Autumn — it brings out the warmth in your 
skin tone without overpowering it."
```

**Flagging unflattering items:**

```python
# User uploads photo: "Rate this outfit"
# System detects bright white shirt (in avoid_colors)

feedback = {
    "score": 7.5,
    "reasoning": (
        "The outfit composition is great, but the bright white shirt "
        "may wash you out. As a Soft Autumn, you look best in warmer "
        "off-whites like cream or ivory."
    ),
    "strengths": [
        "Good fit and proportions",
        "Navy pants work beautifully with your coloring"
    ],
    "improvements": [
        "Swap bright white for cream/ivory shirt",
        "This single change would elevate the outfit to 9/10"
    ],
    "alternative_items": [
        "Your cream button-down (item_id: abc123)"
    ]
}
```

---

## 5. Pinterest-Based Seeding

### Purpose

Extract initial style preferences from Pinterest boards **before user has outfit history**. This solves the cold start problem.

### What We Extract

From Pinterest integration (already implemented), we get:

```python
pinterest_data = {
    "preferences": {
        "dominant_colors": ["black", "white", "navy", "beige"],
        "common_patterns": ["solid", "minimal stripes"],
        "formality_level": "business_casual",
        "aesthetics": ["minimalist", "modern", "clean"],
        "silhouettes": ["tailored", "fitted"],
        "key_categories": ["blazers", "dress pants", "button-downs", "loafers"],
        "style_keywords": ["clean", "modern", "polished"]
    },
    "pins": [...]  # Full pin data with categories
}
```

### Initialization Pipeline

```python
def initialize_style_dials_from_pinterest(pinterest_data):
    """
    Convert Pinterest aesthetic data into initial dial values.
    
    This runs once after Pinterest sync.
    """
    
    dials = {
        "structured_relaxed": infer_structured_relaxed(pinterest_data),
        "minimal_maximal": infer_minimal_maximal(pinterest_data),
        "quiet_loud": infer_quiet_loud(pinterest_data),
        "classic_experimental": infer_classic_experimental(pinterest_data),
        "contrast": 5.0  # Will be set by color palette instead
    }
    
    return dials

# Example output:
# {
#     "structured_relaxed": 3.5,    # Leans structured
#     "minimal_maximal": 7.8,        # Strong minimal preference
#     "quiet_loud": 3.2,             # Quiet aesthetic
#     "classic_experimental": 4.5,   # Slightly classic
#     "contrast": 5.0                # Neutral (will be overridden)
# }
```

---

### Signature Item Seeding

**Problem:** Signature item detection requires outfit history (40%+ frequency), but new users have no history.

**Solution:** Use Pinterest category frequency as a seed.

```python
def extract_signature_candidates_from_pinterest(pinterest_data):
    """
    Detect likely signature items from Pinterest pin frequency.
    
    If user pins 60% ankle boots → boots likely signature.
    """
    
    from collections import Counter
    
    category_counts = Counter()
    for pin in pinterest_data["pins"]:
        category = classify_pin_category(pin)  # "boots", "blazers", etc.
        if category:
            category_counts[category] += 1
    
    total_pins = len(pinterest_data["pins"])
    
    signature_candidates = []
    
    for category, count in category_counts.items():
        frequency = count / total_pins
        
        # Threshold: appears in 40%+ of pins
        if frequency >= 0.40:
            signature_candidates.append({
                "category": category,
                "confidence": frequency,
                "source": "pinterest_frequency",
                "detected_at": datetime.now()
            })
    
    return signature_candidates

# Example output:
# [
#   {
#     "category": "boots",
#     "confidence": 0.63,
#     "source": "pinterest_frequency"
#   },
#   {
#     "category": "blazers",
#     "confidence": 0.42,
#     "source": "pinterest_frequency"
#   }
# ]
```

**Then, when user adds items to closet:**

```python
def on_item_added_to_closet(user, item):
    """
    Check if new item matches Pinterest signature candidates.
    """
    
    candidates = user.signature_candidates  # From Pinterest
    
    for candidate in candidates:
        if item.category == candidate["category"]:
            # Flag as potential signature
            item.is_signature_candidate = True
            item.signature_confidence = candidate["confidence"]
            item.signature_source = "pinterest_seeded"
            
            # Boost in generation
            # This item gets higher weight when building outfits
```

---

### Closet Color Preferences (Separate from Palette)

Pinterest also reveals **color preferences** (what user likes to wear), distinct from **color palette** (what flatters them).

```python
def extract_color_preferences_from_pinterest(pinterest_data):
    """
    User's preferred colors may differ from flattering colors.
    """
    
    colors = pinterest_data["preferences"]["dominant_colors"]
    
    return {
        "preferred_colors": colors,
        "color_diversity": len(colors),
        "source": "pinterest",
        "extracted_at": datetime.now()
    }

# Store separately
user.closet_color_preferences = {
    "preferred_colors": ["black", "white", "navy"],  # From Pinterest
    "source": "pinterest"
}

# Later, compare to biological palette
if user.color_palette:
    conflicts = detect_palette_conflicts(
        preferred=user.closet_color_preferences,
        biological=user.color_palette
    )
    
    # Example conflict:
    # {
    #   "conflict": True,
    #   "issue": "User prefers cool neutrals but season requires warm tones",
    #   "recommendation": "Gradually introduce warm beige, camel, olive"
    # }
```

---

## 6. Fit Preference Inference

### The Problem

Body measurements are the **highest moat** feature but **highest friction** to collect. Users won't measure themselves (<5% compliance).

### The Solution (Three-Tiered)

#### Tier 1: Onboarding Question (Optional, Low Friction)

```python
# Single question during onboarding
onboarding_question = {
    "text": "How do you prefer your clothes to fit?",
    "options": [
        "Fitted/Slim",
        "Regular/True-to-size",
        "Oversized/Relaxed"
    ],
    "skippable": True
}

# Store as baseline
user.fit_preferences = {
    "tops": "oversized",      # From onboarding
    "bottoms": "regular",     # From onboarding
    "source": "onboarding",
    "confidence": "low"       # Will be overridden by data
}
```

#### Tier 2: Closet Fit Pattern Analysis (Week 2+)

```python
def analyze_fit_patterns_from_closet(closet_items):
    """
    Learn body preferences from what user actually wears.
    
    "User wears oversized tops 80% of the time but slim bottoms"
    → Likely pear-shaped OR comfort-prioritizing on top
    """
    
    top_items = [
        item for item in closet_items 
        if item.category in ["top", "shirt", "sweater", "blouse"]
    ]
    
    bottom_items = [
        item for item in closet_items
        if item.category in ["pants", "jeans", "skirt"]
    ]
    
    # Analyze top fits
    top_fits = [item.fit for item in top_items if item.fit]
    top_oversized_ratio = top_fits.count("oversized") / len(top_fits) if top_fits else 0
    top_slim_ratio = top_fits.count("slim") / len(top_fits) if top_fits else 0
    
    # Analyze bottom fits
    bottom_fits = [item.fit for item in bottom_items if item.fit]
    bottom_oversized_ratio = bottom_fits.count("oversized") / len(bottom_fits) if bottom_fits else 0
    bottom_slim_ratio = bottom_fits.count("slim") / len(bottom_fits) if bottom_fits else 0
    
    # Detect pattern
    inferred = {
        "tops": None,
        "bottoms": None,
        "body_type_hypothesis": None,
        "confidence": "medium"
    }
    
    # Top preference
    if top_oversized_ratio > 0.6:
        inferred["tops"] = "oversized"
    elif top_slim_ratio > 0.6:
        inferred["tops"] = "slim"
    else:
        inferred["tops"] = "regular"
    
    # Bottom preference
    if bottom_slim_ratio > 0.6:
        inferred["bottoms"] = "slim"
    elif bottom_oversized_ratio > 0.6:
        inferred["bottoms"] = "oversized"
    else:
        inferred["bottoms"] = "regular"
    
    # Hypothesis about body type
    if inferred["tops"] == "oversized" and inferred["bottoms"] == "slim":
        inferred["body_type_hypothesis"] = "pear_or_comfort_top"
    elif inferred["tops"] == "slim" and inferred["bottoms"] == "oversized":
        inferred["body_type_hypothesis"] = "apple_or_comfort_bottom"
    
    return inferred

# Example output:
# {
#     "tops": "oversized",
#     "bottoms": "slim",
#     "body_type_hypothesis": "pear_or_comfort_top",
#     "confidence": "medium"
# }
```

#### Tier 3: Actionable Feedback in Generation

```python
def apply_fit_preferences_to_scoring(item, user):
    """
    Use learned fit preferences to filter/penalize items.
    """
    
    fit_prefs = user.fit_preferences
    if not fit_prefs:
        return 1.0  # No preference data
    
    # Check if item fit conflicts with preference
    item_category_group = categorize_for_fit(item.category)  # "top" or "bottom"
    preferred_fit = fit_prefs.get(item_category_group)
    
    if not preferred_fit:
        return 1.0
    
    item_fit = item.get("fit", "regular").lower()
    
    # Strong match
    if item_fit == preferred_fit:
        return 1.0
    
    # Strong conflict
    if (preferred_fit == "oversized" and item_fit == "slim") or \
       (preferred_fit == "slim" and item_fit == "oversized"):
        return 0.3  # User won't wear this
    
    # Acceptable mismatch
    return 0.7

# Usage in scoring
fit_score = apply_fit_preferences_to_scoring(item, user)
composite_score *= fit_score  # Penalize fit mismatches
```

**Educational Feedback:**

```python
# When suggesting items
if fit_score < 0.5:
    feedback = (
        f"Note: This {item.base_type} has a {item.fit} fit. "
        f"Based on your closet, you typically prefer {preferred_fit} "
        f"fits for {item_category_group}s. Consider if this fit "
        f"will work for you."
    )
```

---

## 7. Learning Loop & Dial Adjustment

### When Learning Happens

After user provides feedback on outfits:
- **Save/Like** → Positive signal (outfit traits should be reinforced)
- **Reject/Dislike** → Negative signal (outfit traits should be weakened)
- **View without action** → No signal (don't learn from passive browsing)

### Exponential Smoothing Formula

```python
def update_dial(old_value, new_signal, alpha=0.2):
    """
    Exponential smoothing: blend old value with new signal.
    
    Args:
        old_value: Current dial value (0-10)
        new_signal: Trait score from saved/rejected outfit (0-10)
        alpha: Learning rate (default 0.2 = 20% new, 80% old)
    
    Returns:
        Updated dial value
    """
    
    updated = (1 - alpha) * old_value + alpha * new_signal
    
    # Clip to valid range
    return max(0.0, min(10.0, updated))

# Example:
# old_minimal_dial = 7.8
# user saves a minimal outfit (minimal_score = 9.0)
# new_minimal_dial = 0.8 * 7.8 + 0.2 * 9.0 = 6.24 + 1.8 = 8.04
# → Dial shifts toward minimalism slightly
```

### 5-Point Threshold Before Adjustment

**Problem:** Don't want to update dials based on a single outfit (noise).

**Solution:** Require 5+ feedback events before adjusting.

```python
def should_update_dials(user):
    """
    Only adjust dials after user has provided 5+ feedback events.
    """
    return user.outfit_feedback_count >= 5

# On each save/reject
user.outfit_feedback_count += 1

if should_update_dials(user):
    # Now safe to adjust dials
    update_all_dials_from_feedback(user, outfit)
```

### Full Update Logic

```python
def update_dials_from_outfit_feedback(user, outfit, action):
    """
    Analyze saved/rejected outfit and update style dials.
    
    Args:
        user: User object with style_dials
        outfit: Outfit object with items
        action: "save" | "reject"
    """
    
    # Only learn from explicit feedback
    if action not in ["save", "reject"]:
        return
    
    # Increment feedback counter
    user.outfit_feedback_count += 1
    
    # Wait for enough data
    if user.outfit_feedback_count < 5:
        return  # Not enough data yet
    
    # Analyze outfit traits
    outfit_traits = analyze_outfit_traits(outfit)
    # {
    #   "structured_relaxed": 3.2,    # This outfit is structured
    #   "minimal_maximal": 8.5,        # Very minimal
    #   "quiet_loud": 2.8,             # Quiet colors
    #   "classic_experimental": 4.0,   # Classic
    #   "contrast": 6.5                # Medium contrast
    # }
    
    # Update each dial
    for dial_name, trait_score in outfit_traits.items():
        old_value = user.style_dials[dial_name]
        
        if action == "save":
            # User liked this → shift toward this trait
            new_signal = trait_score
        else:  # action == "reject"
            # User rejected this → shift away from this trait
            # Invert the signal: if outfit was minimal (8.5), signal is maximal (1.5)
            new_signal = 10.0 - trait_score
        
        # Exponential smoothing
        updated = update_dial(old_value, new_signal, alpha=0.2)
        
        # Apply constraints (if applicable)
        if dial_name == "contrast":
            # Constrain by color season
            updated = constrain_contrast_by_season(user, updated)
        
        elif dial_name == "quiet_loud":
            # Constrain by color season
            updated = constrain_quiet_loud_by_color_season(user, updated)
        
        # Update dial
        user.style_dials[dial_name] = updated
    
    # Save to database
    save_user_profile(user)
```

### Analyzing Outfit Traits

```python
def analyze_outfit_traits(outfit):
    """
    Extract trait scores from outfit to update dials.
    
    Returns dict of 0-10 scores for each dial.
    """
    
    items = outfit.items
    
    traits = {
        "structured_relaxed": analyze_structure(items),
        "minimal_maximal": analyze_minimalism(items),
        "quiet_loud": analyze_loudness(items),
        "classic_experimental": analyze_experimentalism(items),
        "contrast": analyze_contrast(items)
    }
    
    return traits

def analyze_structure(items):
    """Score outfit structure (0 = structured, 10 = relaxed)."""
    
    structured_styles = ["formal", "business", "tailored", "polished"]
    relaxed_styles = ["casual", "relaxed", "oversized", "comfortable"]
    
    structured_count = sum(
        1 for item in items 
        if any(s in item.style.lower() for s in structured_styles)
    )
    
    relaxed_count = sum(
        1 for item in items
        if any(s in item.style.lower() for s in relaxed_styles)
    )
    
    total = structured_count + relaxed_count
    if total == 0:
        return 5.0
    
    # More relaxed = higher score
    return 10.0 * (relaxed_count / total)

def analyze_minimalism(items):
    """Score outfit minimalism (0 = maximal, 10 = minimal)."""
    
    solid_count = sum(
        1 for item in items
        if item.pattern in ["solid", "plain", "none"]
    )
    
    # All solid = 10 (minimal)
    # No solid = 0 (maximal)
    return 10.0 * (solid_count / len(items))

def analyze_loudness(items):
    """Score outfit loudness (0 = quiet, 10 = loud)."""
    
    neutral_colors = {"black", "white", "navy", "gray", "beige", "brown"}
    
    bold_count = sum(
        1 for item in items
        if item.color.lower() not in neutral_colors
    )
    
    return 10.0 * (bold_count / len(items))

def analyze_experimentalism(items):
    """Score outfit experimentalism (0 = classic, 10 = experimental)."""
    
    classic_vibes = {"classic", "timeless", "traditional", "elegant"}
    experimental_vibes = {"edgy", "avant-garde", "streetwear", "statement"}
    
    classic_count = sum(
        1 for item in items
        if any(v in classic_vibes for v in item.vibes)
    )
    
    experimental_count = sum(
        1 for item in items
        if any(v in experimental_vibes for v in item.vibes)
    )
    
    total = classic_count + experimental_count
    if total == 0:
        return 5.0
    
    return 10.0 * (experimental_count / total)

def analyze_contrast(items):
    """Score outfit contrast (0 = low, 10 = high)."""
    
    colors = [item.color.lower() for item in items]
    
    # Check for high-contrast pairs
    high_contrast_pairs = [
        ("black", "white"),
        ("navy", "white"),
        ("black", "cream")
    ]
    
    has_high_contrast = any(
        c1 in colors and c2 in colors
        for c1, c2 in high_contrast_pairs
    )
    
    if has_high_contrast:
        return 8.0
    
    # All same tone = low contrast
    all_neutral = all(
        c in {"black", "white", "gray", "beige", "navy", "brown"}
        for c in colors
    )
    
    if all_neutral:
        return 3.0
    
    return 5.0  # Medium
```

---

## 8. Integration with Outfit Generation

### How Dials Influence Generation (Two Stages)

#### Stage 1: Target Inference

When user requests "casual brunch outfit," dials **adjust what "casual" means** for this user.

```python
def infer_outfit_targets_with_dials(user_prompt, user_profile):
    """
    User's style dials shape target interpretation.
    
    "Casual brunch" means different things for different users.
    """
    
    # Base inference (existing)
    base_targets = infer_outfit_targets(user_prompt)
    # {
    #   "target_formality": 5,
    #   "target_vibes": ["relaxed", "put-together"],
    #   "target_palette": ["navy", "white", "beige"]
    # }
    
    # Adjust based on dials
    dials = user_profile.style_dials
    
    # Minimal users → cleaner vibes
    if dials["minimal_maximal"] < 4:  # Highly minimal
        base_targets["target_vibes"].append("clean")
        base_targets["target_vibes"].append("simple")
    
    # Maximal users → richer vibes
    elif dials["minimal_maximal"] > 7:
        base_targets["target_vibes"].append("layered")
        base_targets["target_vibes"].append("interesting")
    
    # Quiet users → muted palette
    if dials["quiet_loud"] < 4:
        # Prefer neutrals
        base_targets["target_palette"] = ["navy", "beige", "gray"]
    
    # Loud users → bolder palette
    elif dials["quiet_loud"] > 7:
        # Allow saturated colors
        base_targets["target_palette"] = ["red", "cobalt", "emerald"]
    
    # Structured users → higher formality
    if dials["structured_relaxed"] < 4:
        base_targets["target_formality"] += 1.0
    
    # Relaxed users → lower formality
    elif dials["structured_relaxed"] > 7:
        base_targets["target_formality"] -= 1.0
    
    return base_targets
```

---

#### Stage 2: Item Scoring

Dials also **directly boost/penalize individual items**.

```python
def score_item_against_targets(item, targets, user_profile):
    """
    Style dials adjust item scores.
    """
    
    # ... existing scoring ...
    
    # NEW: Dial-based adjustment
    dial_adjustment = score_dial_alignment(item, user_profile.style_dials)
    
    # Apply as multiplier
    composite_score *= dial_adjustment
    
    return composite_score

def score_dial_alignment(item, dials):
    """
    Boost items that align with user's style dials.
    Penalize items that conflict.
    
    Returns multiplier (0.5 to 1.2)
    """
    
    adjustments = []
    
    # Minimal/Maximal
    item_is_minimal = item.pattern in ["solid", "plain"]
    user_is_minimal = dials["minimal_maximal"] < 4
    
    if item_is_minimal and user_is_minimal:
        adjustments.append(1.15)  # Boost minimal items for minimal users
    elif not item_is_minimal and dials["minimal_maximal"] > 7:
        adjustments.append(1.15)  # Boost patterned items for maximal users
    elif item_is_minimal and dials["minimal_maximal"] > 7:
        adjustments.append(0.85)  # Penalize minimal for maximal users
    
    # Quiet/Loud
    neutral_colors = {"black", "white", "navy", "gray", "beige"}
    item_is_quiet = item.color.lower() in neutral_colors
    user_is_quiet = dials["quiet_loud"] < 4
    
    if item_is_quiet and user_is_quiet:
        adjustments.append(1.10)
    elif not item_is_quiet and dials["quiet_loud"] > 7:
        adjustments.append(1.10)
    
    # Average adjustments
    if adjustments:
        return sum(adjustments) / len(adjustments)
    else:
        return 1.0  # No adjustment
```

---

### Context Modifiers (Phase 3 - Future)

```python
def apply_context_modifiers(base_dials, context, context_modifiers):
    """
    Adjust dials for specific contexts.
    
    Only applies after 10+ saved outfits per context.
    """
    
    if context not in context_modifiers:
        return base_dials  # No modifier for this context
    
    modifiers = context_modifiers[context]
    adjusted_dials = base_dials.copy()
    
    for dial_name, adjustment in modifiers.items():
        adjusted_dials[dial_name] += adjustment
        
        # Clip to valid range
        adjusted_dials[dial_name] = max(0.0, min(10.0, adjusted_dials[dial_name]))
    
    return adjusted_dials

# Example usage
effective_dials = apply_context_modifiers(
    base_dials=user.style_dials,
    context="office",
    context_modifiers=user.context_modifiers
)

# Then use effective_dials in generation
targets = infer_outfit_targets_with_dials(prompt, effective_dials)
```

---

## 9. Educational Feedback Layer

### Re-Analysis Workflow

**Users can re-analyze their color palette anytime** (similar to Pinterest re-sync):

```python
# User triggers re-analysis
@router.delete("/profile/color-palette")
async def clear_color_palette(user_id: str):
    """Clear palette to trigger re-analysis."""
    user = await get_user(user_id)
    user.color_palette = None
    await save_user(user)
    return {"message": "Palette cleared. Please re-analyze."}

# User completes new analysis
# Frontend sends new palette JSON from analyzer
# Backend stores updated palette with new analyzed_at timestamp
```

**When to re-analyze:**
- After significant tan (seasonal changes)
- Hair color change (dye, highlights)
- Aging (skin tone shifts over time)
- Initial analysis felt wrong
- User requests it

**UI Flow (iOS app, tested with HTML first):**
```
Profile > Color Palette
  Your Season: Soft Autumn
  Analyzed: 2 weeks ago
  
  [Re-Analyze Colors]  ← Launches color analyzer
  
  Note: Use this if you've tanned, changed hair color, 
  or want to update your palette.
```

---

### Purpose

Use styling profile data to **explain WHY** recommendations work, teaching users about their style.

### Feedback Types

#### Type 1: Color Palette Explanations

```python
def generate_color_feedback(item, user):
    """
    Explain why a color works (or doesn't) for user.
    """
    
    palette = user.color_palette
    if not palette:
        return None
    
    item_color = item.color.lower()
    best_colors = [c.lower() for c in palette["best_colors"]]
    avoid_colors = [c.lower() for c in palette["avoid_colors"]]
    season = palette["season"]
    
    if item_color in best_colors:
        return (
            f"This {item_color} {item.base_type} is one of your best colors "
            f"as a {season}. It complements your natural coloring beautifully."
        )
    
    elif item_color in avoid_colors:
        return (
            f"Note: {item_color.capitalize()} tends to wash out {season}s. "
            f"You might prefer {best_colors[0]} or {best_colors[1]} instead."
        )
    
    else:
        return None  # No comment
```

#### Type 2: Style Dial Insights

```python
def generate_dial_feedback(outfit, user):
    """
    Surface insights about user's style preferences.
    """
    
    dials = user.style_dials
    outfit_traits = analyze_outfit_traits(outfit)
    
    insights = []
    
    # Minimal preference
    if dials["minimal_maximal"] < 3:
        insights.append(
            "This aligns with your minimalist aesthetic — "
            "clean lines and solid colors."
        )
    
    # Structured preference
    if dials["structured_relaxed"] < 3 and outfit_traits["structured_relaxed"] < 4:
        insights.append(
            "The tailored silhouette matches your preference for "
            "structured, polished pieces."
        )
    
    # Signature item usage
    signature_items = [i for i in outfit.items if i.is_signature_item]
    if signature_items:
        item = signature_items[0]
        insights.append(
            f"Your signature {item.base_type} anchors this outfit perfectly."
        )
    
    return insights
```

#### Type 3: Closet Conflict Warnings

```python
def detect_closet_conflicts(user):
    """
    Identify when user's choices conflict with their color palette.
    """
    
    palette = user.color_palette
    if not palette:
        return None
    
    closet_colors = extract_dominant_colors(user.closet_items)
    avoid_colors = [c.lower() for c in palette["avoid_colors"]]
    
    # Check for conflicts
    conflicts = []
    for color in closet_colors:
        if color in avoid_colors:
            conflicts.append(color)
    
    if not conflicts:
        return None
    
    return {
        "conflict_detected": True,
        "colors": conflicts,
        "message": (
            f"You have several {conflicts[0]} items in your closet, "
            f"but this color tends to wash out {palette['season']}s. "
            f"Consider gradually replacing with {palette['best_colors'][0]} "
            f"or {palette['best_colors'][1]} — same style, more flattering."
        ),
        "impact": f"{count_items_with_colors(user.closet_items, conflicts)} items affected"
    }
```

#### Type 4: Fit Guidance

```python
def generate_fit_feedback(item, user):
    """
    Warn when item fit conflicts with learned preferences.
    """
    
    fit_prefs = user.fit_preferences
    if not fit_prefs:
        return None
    
    category_group = "tops" if item.category in ["top", "shirt", "sweater"] else "bottoms"
    preferred_fit = fit_prefs.get(category_group)
    
    if not preferred_fit:
        return None
    
    item_fit = item.fit
    
    if item_fit != preferred_fit:
        return (
            f"Note: This {item.base_type} has a {item_fit} fit. "
            f"Based on your closet, you typically prefer {preferred_fit} "
            f"fits for {category_group}. Make sure this works for you."
        )
    
    return None
```

---

### Closet Audit Report

```python
def generate_closet_audit(user):
    """
    Comprehensive report on closet health vs. styling profile.
    
    Returns insights and actionable recommendations.
    """
    
    audit = {
        "color_conflicts": [],
        "underutilized_items": [],
        "missing_categories": [],
        "fit_mismatches": [],
        "recommendations": []
    }
    
    # Color conflicts
    palette = user.color_palette
    if palette:
        for item in user.closet_items:
            if item.color.lower() in [c.lower() for c in palette["avoid_colors"]]:
                audit["color_conflicts"].append({
                    "item": item,
                    "issue": f"{item.color} washes out {palette['season']}s",
                    "suggestion": f"Replace with {palette['best_colors'][0]} alternative"
                })
    
    # Fit mismatches
    fit_prefs = user.fit_preferences
    if fit_prefs:
        for item in user.closet_items:
            category_group = categorize_for_fit(item.category)
            preferred = fit_prefs.get(category_group)
            
            if preferred and item.fit != preferred:
                audit["fit_mismatches"].append({
                    "item": item,
                    "issue": f"{item.fit} fit conflicts with {preferred} preference"
                })
    
    # Generate recommendations
    if audit["color_conflicts"]:
        audit["recommendations"].append(
            f"Consider replacing {len(audit['color_conflicts'])} items "
            f"with more flattering colors from your {palette['season']} palette."
        )
    
    return audit
```

---

## 10. Database Schema

### User Profile Table Updates

```sql
-- Add style profile columns to users table
ALTER TABLE users 
ADD COLUMN style_dials JSONB DEFAULT '{
    "structured_relaxed": 5.0,
    "minimal_maximal": 5.0,
    "quiet_loud": 5.0,
    "classic_experimental": 5.0,
    "contrast": 5.0
}',

ADD COLUMN color_palette JSONB DEFAULT NULL,
-- {
--   "season": "Soft Autumn",
--   "skin_tone": "warm olive",
--   "undertone": "warm",
--   "hair_color": "dark brown",
--   "eye_color": "hazel",
--   "best_colors": ["olive green", "terracotta", ...],
--   "avoid_colors": ["bright white", "neon pink", ...],
--   "metal_preference": "gold",
--   "analyzed_at": "2026-02-03T10:30:00Z",
--   "source": "webcam_analysis"  -- webcam_analysis | hardcoded_demo
--   NOTE: Selfie images NEVER stored - analysis done in browser
-- }

ADD COLUMN signature_items JSONB DEFAULT '[]',
-- [
--   {
--     "item_id": "item_123",
--     "category": "boots",
--     "confidence": 0.8,
--     "source": "pinterest_frequency",
--     "detected_at": "2026-02-03T10:30:00Z"
--   }
-- ]

ADD COLUMN fit_preferences JSONB DEFAULT '{}',
-- {
--   "tops": "oversized",
--   "bottoms": "slim",
--   "source": "closet_analysis",
--   "confidence": "medium",
--   "body_type_hypothesis": "pear_or_comfort_top"
-- }

ADD COLUMN closet_color_preferences JSONB DEFAULT '{}',
-- {
--   "preferred_colors": ["black", "white", "navy"],
--   "source": "pinterest",
--   "extracted_at": "2026-02-03T10:30:00Z"
-- }

ADD COLUMN context_modifiers JSONB DEFAULT '{}',
-- {
--   "office": {"structured_relaxed": +1.5},
--   "date": {"quiet_loud": +2.0},
--   "casual": {}
-- }

ADD COLUMN outfit_feedback_count INTEGER DEFAULT 0,
ADD COLUMN dials_initialized_at TIMESTAMP,
ADD COLUMN dials_last_updated TIMESTAMP;
```

### Closet Items Table Updates

```sql
-- Add signature item flags
ALTER TABLE closet_items
ADD COLUMN is_signature_candidate BOOLEAN DEFAULT FALSE,
ADD COLUMN signature_confidence FLOAT,
ADD COLUMN signature_source VARCHAR;  -- "pinterest_frequency" | "usage_frequency" | "user_flagged"
```

### Outfit Feedback Table (New)

```sql
CREATE TABLE outfit_feedback (
    id SERIAL PRIMARY KEY,
    user_id VARCHAR NOT NULL,
    outfit_id VARCHAR NOT NULL,
    action VARCHAR NOT NULL,  -- "save" | "reject" | "like" | "dislike"
    context VARCHAR,  -- "office" | "date" | "casual"
    outfit_traits JSONB,  -- Analyzed traits at time of feedback
    created_at TIMESTAMP DEFAULT NOW(),
    
    FOREIGN KEY (user_id) REFERENCES users(user_id),
    FOREIGN KEY (outfit_id) REFERENCES outfits(outfit_id)
);

-- Index for learning loop queries
CREATE INDEX idx_outfit_feedback_user ON outfit_feedback(user_id);
CREATE INDEX idx_outfit_feedback_action ON outfit_feedback(action);
```

---

## 11. Implementation Phases

### Phase 1: Foundation (Weeks 1-3) - **START HERE**

**Objective:** Set up infrastructure without affecting current generation.

**Tasks:**
1. **Database schema updates**
   - Add style_dials, color_palette, signature_items columns
   - Create outfit_feedback table

2. **Color palette backend API** (existing HTML analyzer ready)
   - POST /api/profile/color-palette (accepts palette JSON from analyzer)
   - GET /api/profile/color-palette (returns user's palette)
   - DELETE /api/profile/color-palette (clear palette to re-analyze)
   - Color analyzer runs in browser (MediaPipe Face Mesh)
   - **Photos NEVER stored** - processed client-side, palette JSON sent to backend
   - Test with existing `color_pallette/color_analyzer.html`
   - iOS integration comes later (same backend API)

3. **Hardcoded palettes for development testing**
   - Create 3-4 demo palettes (Soft Autumn, Bright Winter, Deep Autumn, Light Spring)
   - Admin endpoint to assign test palettes to users
   - Enables Phase 2 scoring testing without requiring selfies

4. **Pinterest dial initialization**
   - Implement dial inference functions
   - Run on Pinterest sync
   - Store in user.style_dials (not displayed yet)

5. **Signature item seeding**
   - Extract category frequency from Pinterest
   - Flag items as signature candidates when added to closet

6. **Optional fit preference question**
   - Single onboarding question (web form for now)
   - Store as baseline in user.fit_preferences

**User Control:**
- Users can re-analyze palette anytime (like Pinterest re-sync)
- No manual editing of individual colors (keeps data quality high)
- Clear & re-analyze workflow prevents data corruption

**Platform Strategy:**
- HTML analyzer for testing/development
- Backend APIs platform-agnostic
- iOS app will use same APIs when ready
- Avoid expensive iOS builds during iteration

**DON'T** use any of this in generation yet. Just populate the data.

**Success Criteria:**
- Backend accepts and stores palette JSON
- Test users have palettes (hardcoded or from HTML analyzer)
- Dials initialized from Pinterest sync
- Color analyzer HTML functional standalone
- Signature candidates flagged

---

### Phase 2: Scoring Integration (Weeks 4-6)

**Objective:** Use styling profile data in outfit generation.

**Tasks:**
1. **Add color_palette_score to item scoring**
   - Weight: 15% (equal to palette_score)
   - Implement scoring logic
   - Test with 10 users

2. **Apply fit preferences as filter**
   - Penalize items that conflict with learned preferences
   - Don't hard-filter (just score penalty)

3. **Dial-based target adjustment**
   - Modify target inference to use dials
   - Test that minimal users get cleaner outfits

4. **A/B test**
   - 50% of users get profile-aware generation
   - 50% get baseline (control)
   - Measure: outfit save rate, user satisfaction

**Success Criteria:**
- Color palette users have 15% higher save rate
- Dial adjustments improve personalization (qualitative review)

---

### Phase 3: Learning Loop (Weeks 7-9)

**Objective:** Dials evolve from outfit feedback.

**Tasks:**
1. **Implement feedback capture**
   - Save/reject actions stored in outfit_feedback table
   - Track feedback count per user

2. **Build dial update logic**
   - Exponential smoothing (0.8/0.2)
   - 5-point threshold before updates
   - Constraint enforcement (contrast by season, etc.)

3. **Outfit trait analysis**
   - Implement trait extraction functions
   - Test on sample outfits

4. **Background job**
   - Nightly: update dials for users with new feedback
   - Track dial drift over time

**Success Criteria:**
- Dials converge within 10-15 feedback events
- No thrashing (dials stable after convergence)

---

### Phase 4: Educational Feedback (Weeks 10-12)

**Objective:** Surface insights to users.

**Tasks:**
1. **Color feedback in outfit scoring**
   - "This navy blazer is one of your best colors as a Soft Autumn"
   - Flag unflattering items

2. **Dial insights**
   - "This aligns with your minimalist aesthetic"
   - Surface signature item usage

3. **Closet audit feature**
   - Generate audit report
   - "You have 8 items that don't match your color palette"
   - Actionable recommendations

4. **Fit guidance**
   - Warn when item fit conflicts with preferences

**Success Criteria:**
- Users report learning about their style
- Educational feedback increases trust

---

### Phase 5: Fit Inference (Weeks 13-16)

**Objective:** Learn fit preferences from closet.

**Tasks:**
1. **Closet fit pattern analyzer**
   - Detect oversized/slim preferences
   - Infer body type hypothesis

2. **Override onboarding baseline**
   - After 10+ closet items, closet analysis overrides manual input

3. **Proportional scoring**
   - Use fit patterns in generation

**Success Criteria:**
- Fit detection accuracy >80% (manual review)
- Users receive better fit recommendations

---

### Phase 6: Context Modifiers (Weeks 20+) - **FUTURE**

**Objective:** Per-context dial adjustments.

**Tasks:**
1. **Track context-specific feedback**
   - Tag outfits with context (office, date, casual)
   - Require 10+ per context before enabling

2. **Compute context modifiers**
   - Detect when user is more structured at work
   - Store as delta adjustments

3. **Apply in generation**
   - "Office" context → shift dials
   - Test personalization improvement

**Success Criteria:**
- Per-context recommendations feel appropriate
- No premature optimization (data required first)

---

## 12. Open Design Decisions

### Decision 1: Conflicting Color Signals - Override Strategy

**Scenario:** User's color palette says "avoid bright white," but their closet is 70% black/white.

**Options:**

**A) Hard Guidance (Recommend):**
- Use color palette as strong guide (high weight in scoring)
- Flag conflict in profile
- Educational feedback: "You wear a lot of cool tones, but warm tones would be more flattering"
- Gradually shift recommendations toward flattering colors

**B) Soft Guidance:**
- Use color palette as weak signal (low weight)
- Don't fight user's existing preferences
- Risk: User keeps wearing unflattering colors

**C) User Choice:**
- Surface conflict in UI
- Let user choose: "Prioritize flattering colors or my current style?"

**My Recommendation:** **Option A** — hard guidance with education. This is where Mira adds unique value. Show the conflict, explain why, offer alternatives, but don't ban user's preferred colors completely.

---

### Decision 2: Signature Item Promotion - When to Override?

**Scenario:** Pinterest flagged boots as signature (60% of pins), but user hasn't worn boots in 30 outfits.

**Options:**

**A) Decay Confidence:**
- Signature confidence -= 0.1 per week without use
- Re-promoted if user starts wearing again

**B) Manual Flag Required:**
- Pinterest provides candidates only
- User must explicitly mark as signature
- Prevents false positives

**C) Hybrid:**
- Pinterest provides high-confidence candidates
- Auto-flag if user wears item in first 5 outfits
- Otherwise, decay

**My Recommendation:** **Option C** — hybrid. Pinterest seeds likely signatures, but usage confirms them.

---

### Decision 3: Dial Update Cadence - Immediate vs. Batched?

**Scenario:** User saves 3 outfits in one session. Update dials immediately or batch nightly?

**Options:**

**A) Immediate:**
- Update dials on each save/reject
- User sees effects instantly
- Risk: Too reactive, may feel jarring

**B) Batched (Nightly):**
- Queue updates, process overnight
- Smoother experience
- Slight delay in learning

**My Recommendation:** **Option B** — batched. Prevents dial thrashing and gives user consistent experience within a session.

---

### Decision 4: Display Dials to User?

**Scenario:** Should users see their dial values?

**Options:**

**A) Full Transparency:**
- Show dials as 0-10 scales in profile
- User can manually adjust
- Educational: "You lean minimal (7.8/10)"

**B) Hidden Dials:**
- Dials are internal only
- User sees effects but not numbers
- Simpler UX

**C) Natural Language Only:**
- "Your style: Minimal, Quiet, Classic"
- No numbers, just labels

**My Recommendation:** **Option C** initially, evolve to **Option A** if users request it. Natural language is more accessible.

---

## 13. Success Metrics

### User-Level Metrics

```python
# Personalization Quality
- Outfit save rate (target: +20% vs. baseline)
- User satisfaction score (post-outfit rating)
- Time to first saved outfit (should decrease)

# Learning Effectiveness
- Dial convergence time (target: <15 feedback events)
- Dial stability (no thrashing after convergence)
- Context modifier accuracy (manual review)

# Educational Impact
- User-reported style understanding (survey)
- Trust score: "Mira understands my style" (1-10)
- Closet audit action rate (% who act on recommendations)
```

### System-Level Metrics

```python
# Coverage
- % users with color palette (target: >60%)
- % users with Pinterest-seeded dials (target: >50%)
- % users with fit preferences (target: >30%)

# Data Quality
- False positive rate on signature items
- Color palette accuracy (manual review)
- Fit inference accuracy (manual review)

# Performance
- Scoring latency impact (<10ms)
- Database query efficiency
```

### Business Metrics

```python
# Retention
- Day-7 retention (target: +15% vs. baseline)
- Day-30 retention (target: +20% vs. baseline)

# Engagement
- Outfits generated per user (should increase)
- Profile completeness (selfie + Pinterest + preferences)

# Conversion (Future)
- Premium conversion rate (styling profiles as differentiator)
- Shopping click-through rate (color-guided recommendations)
```

---

## Quick Reference

### Key Functions

```python
# Initialization
initialize_style_dials_from_pinterest(pinterest_data) → dict
extract_signature_candidates_from_pinterest(pinterest_data) → list
compute_contrast_from_color_palette(user) → float

# Scoring
score_personal_color_palette(item, user_profile) → float
score_dial_alignment(item, dials) → float
apply_fit_preferences_to_scoring(item, user) → float

# Learning
update_dials_from_outfit_feedback(user, outfit, action) → None
analyze_outfit_traits(outfit) → dict
update_dial(old_value, new_signal, alpha=0.2) → float

# Analysis
analyze_fit_patterns_from_closet(closet_items) → dict
detect_closet_conflicts(user) → dict | None
generate_closet_audit(user) → dict

# Feedback
generate_color_feedback(item, user) → str | None
generate_dial_feedback(outfit, user) → list[str]
generate_fit_feedback(item, user) → str | None
```

### Data Structures

```python
# Style Dials
user.style_dials = {
    "structured_relaxed": 0-10,
    "minimal_maximal": 0-10,
    "quiet_loud": 0-10,
    "classic_experimental": 0-10,
    "contrast": 0-10
}

# Color Palette
user.color_palette = {
    "season": str,
    "best_colors": list[str],
    "avoid_colors": list[str],
    "metal_preference": str
}

# Signature Items
user.signature_items = [
    {
        "item_id": str,
        "category": str,
        "confidence": float,
        "source": str
    }
]

# Fit Preferences
user.fit_preferences = {
    "tops": "slim" | "regular" | "oversized",
    "bottoms": "slim" | "regular" | "oversized",
    "body_type_hypothesis": str,
    "confidence": "low" | "medium" | "high"
}
```

---

## Summary

The Styling Profile System transforms Mira from a **generic outfit generator** into a **personalized stylist** that:

1. **Understands the user biologically** (color palette from selfie)
2. **Learns their aesthetic** (5 style dials from Pinterest + feedback)
3. **Detects their signatures** (favorite items from Pinterest frequency + usage)
4. **Infers their fit preferences** (from closet patterns)
5. **Evolves over time** (exponential smoothing with constraints)

**Implementation Strategy:**
- Phase 1: Build infrastructure (don't use yet)
- Phase 2: Integrate into scoring (measure impact)
- Phase 3: Add learning loop (dials evolve)
- Phase 4: Surface educational feedback (teach users)
- Phase 5: Fit inference (close the moat)
- Phase 6: Context modifiers (when data exists)

**Key Design Decisions:**
- Global baseline → context modifiers (data efficiency)
- Color palette as hard guidance (unique value)
- Pinterest seeding (cold start solution)
- Exponential smoothing (prevent thrashing)
- 5-point threshold (avoid premature learning)

This system is **ready to build**. The architectural decisions are sound, the sequencing is data-driven, and the moat potential is real.
