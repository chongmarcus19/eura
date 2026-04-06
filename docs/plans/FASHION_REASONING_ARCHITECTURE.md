# Fashion Reasoning Architecture — What We Have, What Changes

**Date**: April 5, 2026
**Purpose**: Map the shift from pipeline scoring to coaching-centered fashion reasoning. Inventory what exists, what's extractable, what's new.
**Referenced by**: EURA_CLAUDE_CODE_PLAN.md (N5, N6, N9)

---

## The Shift

**Old model**: User requests outfit → generation engine retrieves + scores + returns collage
**New model**: Eura coaches in real time → generation engine is a tool she calls when needed

The fashion reasoning prompt becomes the center of gravity. It powers:
- Live coaching (camera on or DJ mode)
- Final quality judgment on generated outfits
- Inspo card evaluation
- Outfit state re-evaluation as user swaps pieces

Scoring.py shifts from "the brain" to "internal gut check" — fast deterministic signals that inform the fashion reasoning prompt before it speaks.

---

## What We Have (Inventory)

### Scoring.py — 1,216 lines, fully text-compatible

Every scoring function works without images or embeddings. The scoring pipeline was designed for closet retrieval but its core logic is text-attribute-based.

**Item-level scoring** (`score_item_against_targets()`, line 280):

| Dimension | How it works | Needs images? | Needs embeddings? |
|-----------|-------------|---------------|-------------------|
| Formality | Item formality (1-10) vs target. Inferred from base_type/style if not explicit. | No | No |
| Vibe | FashionCLIP embedding similarity, falls back to 19-point synonym dict | No | Optional (fallback exists) |
| Palette | Color name → LAB space, CIEDE2000 perceptual distance. Also color family grouping. | No | No |
| Weather | Item warmth (1-10 inferred from base_type) vs target weather | No | No |
| Profile | Style/vibe/color/fit overlap with user preferences, dial alignment, taste alignment | No | No |
| Composite | Weighted average, weights vary by occasion | No | No |

**Outfit-level coherence** (`score_outfit_against_targets()`, line 762):

| Check | What it catches | Penalty |
|-------|----------------|---------|
| Category collision | 2 bottoms, 2 shoes | -0.5 |
| Formality spread | Max-min > 3 points | -0.3 |
| Tone clash | Warm + cool items without neutral bridge | -0.08 to -0.20 |
| Color overload | 3+ non-neutral colors | -0.05 to -0.10 |
| Pattern overload | 2+ patterned items | -0.5 |
| Proportion clash | Both top and bottom loose fit | -0.25 |
| Vibe conflict | Incompatible vibe pairs (sporty+glam, casual+dressy, etc.) | -0.15 per pair |
| Formality outlier | One item clashes with >50% of others | -0.10 |

**Coherence rewards:**

| Reward | What it recognizes | Bonus |
|--------|-------------------|-------|
| Single statement piece | Exactly 1 bold item | +0.05 |
| Fitted + wide balance | One fitted, one wide | +0.08 |
| Tonal unity | 3+ items same tone | +0.06 |
| Accessory presence | Has accent or bag | +0.05 |

**Hard exclusions** (`_hard_exclude()`, line 64):
- Sporty + formal clash (2+ sporty AND 2+ formal items)
- Weather mismatch (>50% wrong-season items)

**Key insight**: formality spread is a signal, not a verdict. Jeans (3) + button-up (7) = spread of 4, which the scorer flags. But the fashion reasoning prompt knows this is normal in most of America. The scorer raises the flag; the prompt decides if it matters given context.

### Vibe System — 40 incompatible pairs

`_VIBE_INCOMPATIBLE` in vibes.py: 40 frozensets across 9 semantic groups. Key conflicts:
- Formality: casual↔dressy, casual↔polished, loungy↔elegant
- Athletic vs elevated: sporty↔glam, sporty↔romantic, sporty↔polished
- Rugged vs refined: rugged↔glam, rugged↔romantic, rugged↔elegant
- Soft vs hard: cozy↔edgy, romantic↔edgy
- Maximal vs minimal: minimalist↔glam, minimalist↔bohemian

Full vibe similarity scoring needs FashionCLIP embeddings. Binary compatibility checks (is this pair incompatible?) work with just the dict — no model needed.

### Formality Scale

1-10 continuous, inferred from base_type when not explicit:
- 1: gym/athletic | 2-3: casual, errand, travel | 4: brunch, smart-casual
- 6: work, date, party | 7: dinner, refined evening | 8: interview, wedding

Inference chain: explicit `semantic_data.formality` → style field → occasion field → feel field → default 5.

### Color Handling — No embeddings needed

1. **Perceptual similarity**: Color name → LAB space via `COLOR_NAME_TO_LAB` → CIEDE2000 distance
2. **Color family grouping**: 9 groups (blues, greens, neutrals, earth tones, etc.)
3. **Neutral floor**: Black, white, gray, navy, cream, beige, tan, khaki always score minimum 0.5

### Persona System — No structured fashion logic

`eura_persona.py` (343 lines) has narrative fashion knowledge ("color theory, proportion, fabric knowledge") but NO hardcoded rules. All fashion reasoning relies on GPT-4o's training data + prompt framing. Teaching style: "name the principle, give one example, 2-4 sentences."

### Session State — No "currently wearing" tracking

`session_state.py` tracks `last_suggested_outfit` (what Eura generated) but has NO structured representation of "what the user is currently wearing." This is the key gap for coaching.

### Taste System — Works as-is

`taste_context.py` extracts color preferences, silhouette preferences, dislikes, formality range, style notes. Conservative: only explicit statements, never inferred. Carries forward unchanged.

---

## Product Decisions

### Coaching uses only what the user owns

During GRWM coaching, Eura works exclusively with closet items + conversationally stated items. Mart items never enter the coaching moment — you can't buy a shirt in the next 10 minutes. Everything Eura suggests during coaching must be actionable right now.

### Mart fills gaps in planning and enhancement

Mart items enter in two places:
1. **"Complete the look" suggestions** — after coaching resolves, Eura can suggest what would level up the outfit next time. "That outfit would've hit different with a leather belt — here's one that works." Verbal during session if natural, visual on the inspo card if not.
2. **Standalone inspo / planning** — when user browses inspo tab or asks Eura to build something for a future occasion. Closet items anchor the outfit, Mart fills gaps.

### DJ mode: exhaust what the user owns first

When building an outfit in DJ mode, Eura asks about what's in the closet before suggesting Mart items:
```
Eura: "What are you working with? What's in your closet?"
User: "I have a navy blazer, chinos, dress shoes"
Eura: "Is there anything else — maybe a shirt?"
User: "Oh yeah, a white oxford"
Eura: [coaches with what user owns]
      [if gap identified:]
      "Only thing missing is something at the neck — 
       here's a knit tie that would finish it."
      → Mart item suggestion
```

### Conversational closet is a separate table (Option B)

Conversational items (`conversational_entries`) stay separate from photographed items (`closet_items`):

- **`closet_items`** — high-confidence: real images, FashionCLIP embeddings, verified semantic data. Generation engine uses these directly.
- **`conversational_entries`** — wardrobe knowledge from conversation. Lower confidence, enriched over time. Coaching uses these.

**Why separate**: data quality matters for trust. A photographed item has a real embedding. A conversational item is "user said white sneakers" — could be Air Force 1s or beat-up Converse. Mixing them in one table means every query handles the quality gap.

**Promotion path**: when a conversational item gets photographed (camera catches it during GRWM, user confirms), it promotes to `closet_items`. Natural through N8 passive learning.

**For coaching**: both sources feed the same context. Tier 1 memory loads from both tables. The coaching scorer doesn't care where the data came from.

### Attribute enrichment: Option C (infer + look up + ask)

When a user mentions an item, Eura builds its attribute profile three ways:
1. **Infer from description** — "camel coat" → GPT-4o-mini infers {category: outerwear, color: camel, tone: warm, formality: 6, vibes: [classic, polished]}. Async, one cheap LLM call per new item.
2. **Look up when helpful** — "Nike Dunks" → N10 research tools look up the product to get accurate attributes (silhouette, formality, vibes). User never knows Eura looked it up.
3. **Ask naturally when it matters** — "That camel coat — is it more structured or relaxed?" Only when the coaching scorer needs the attribute to evaluate a combination. Never as data collection.

### Soft delete with taste extraction

When a user says "I got rid of that camel coat":
- Item marked `lifecycle_state: REMOVED` (existing schema supports this)
- Taste signals extracted before archiving — "owned a camel coat for 6+ months" → gravitates toward warm neutrals, classic outerwear → feeds taste ledger
- Item stops appearing in coaching and generation
- Taste data persists

### "Pull and confirm" for remembered items

Eura references past conversational items naturally: "Are you talking about the camel coat you mentioned last week?" This confirms the item context AND signals to the user that Eura remembers. Both relationship and data validation in one moment.

---

## Inspo Card Model

### Two sources, one card format

The inspo card adapts based on what data exists:

| User has... | Card uses... | Framing |
|-------------|-------------|---------|
| Closet photos for all items | Real images | Receipt — "here's what you wore" |
| Some closet photos, some conversational items | Mix of real photos + Mart stand-ins | Hybrid — "Eura's vision of your outfit" |
| Only conversational items | All Mart stand-ins | Vision — "Eura's vision of your outfit" |

The user doesn't think about the distinction. Over time as passive learning captures more items, cards shift from vision to receipt naturally.

### Mart stand-in matching

When a conversational item needs a visual stand-in, match using attribute filtering first (category + color + formality family). This is a SQL query, near-zero cost. Escalate to FashionCLIP text embedding search only if attribute filtering returns poor matches.

The richer the attribute set on the conversational item (from enrichment), the better the Mart match. This creates a virtuous loop: better attributes → better stand-ins → better inspo cards → more user engagement.

### Inspo card generation: async after session ends

**When**: triggered by FSM entering ENDED state. Same trigger as session distillation (N3). Zero latency impact on the coaching experience.

**What it uses**: session distillation data (items worn, decisions made, occasion, outcome) + closet item images + Mart stand-ins for conversational items.

**Where it appears**: next time user opens the app. First thing before the new session starts.

```
Session ends (ENDED state)
  ↓ async, non-blocking
  ├── Session distillation (N3) — extracts structured summary
  └── Inspo card generation — builds visual from:
        - Closet item photos (if available)
        - Mart stand-ins for conversational items
        - Eura's coaching context (occasion, vibe, suggestions)
  ↓
Card stored in DB
  ↓
Next app open → card shown → swipe right/left → taste signal logged
```

### Card generation threshold

Cards only generate when Eura coached on 3+ items in a session. Quick questions ("what color tie with navy?") don't produce cards. The `items_worn` list from session distillation determines this — 3+ items = generate, fewer = skip.

Threshold tunable later based on engagement data. Start conservative — fewer but better cards.

### Swipe on next open

The card appears when the user opens the app next. Swipe right = liked the outfit (positive taste signal). Swipe left = wasn't feeling it (negative taste signal). Then the session starts.

If the user swiped right, Eura can reference it: "Yesterday's look worked — similar direction today or something different?"

### Inspo and Mart are one page

The distinction between "inspiration" and "shopping" is artificial. When someone sees an outfit collage and wants a piece, they tap it and buy it. One flow, not two tabs.

**Unified feed contains:**
1. **Session cards** — generated after GRWM coaching. Eura's vision of what she helped you build. Personal.
2. **Standalone cards** — Eura-generated outfit ideas. Built from closet + Mart. Driven by taste profile, occasions, exploration.

**Every card is a collage. Every item in the collage is tappable.** Tap → detail sheet: item image, brand, price, 2-3 similar alternatives, "Shop" CTA. Items the user owns show "In your closet" — no shop CTA.

**One card at a time, full screen, swipe through (Tinder-style).** Forces a decision on every card. Every swipe is a taste signal. Less content needed — 10 cards feels complete. Higher engagement per card.

**Gap logic stays but softer.** Instead of "your closet is missing X" (homework), gaps surface as outfit pieces you don't own within the collage. The gap is implied by the outfit, not stated as a deficiency. User discovers what they need through outfits they want, not through a gap analysis list.

**What this replaces:**
- Separate Mart gap feed → gaps surface through outfit cards
- Separate Mart starter feed → standalone inspo for new users (all Mart since no closet)
- Browsable product catalog → items discovered through outfits

### Async collage: Eura's creative vision

During GRWM coaching, Eura is helping you with what you own. But in the background, she's assembling a visual — the inspiration behind her coaching direction. The collage represents Eura's creative intent for your outfit. Mart items serve as visual references for the vibe and direction, not shopping suggestions in the coaching moment.

The collage is generated async after session ends (zero latency impact). When the user opens the app next, they see it: "here's what I was going for." That's the moment the coaching feels tangible — Eura didn't just talk, she had a vision.

---

## What's New (Technical)

### 1. Lightweight Coaching Scorer

Extract from scoring.py — standalone function, text-described items, returns internal signals. No embeddings, no images, no database.

**Input** (what the user said or CV detected):
```python
items = [
    {"description": "dark jeans", "category": "bottom", "color": "dark blue",
     "formality": 3, "vibes": ["casual"], "fit": "slim", "tone": "cool"},
    {"description": "white button-up", "category": "top", "color": "white",
     "formality": 7, "vibes": ["polished", "classic"], "fit": "fitted", "tone": "neutral"},
]
```

**Output** (signals for the fashion reasoning prompt):
```python
{
    "formality_spread": 4,
    "color_harmony": "neutral_stack",
    "tone_coherent": True,
    "vibe_conflicts": [],
    "proportion_balance": "good",
    "flags": [],
    "internal_confidence": 0.82,
    "missing_layers": ["shoes", "accessory"],
}
```

**Principle**: the scorer raises flags, the prompt decides if they matter given context.

**What to extract from scoring.py:**
- Formality range check (line 817-818)
- Tone clash detection (lines 821-837)
- Color harmony evaluation (lines 842-850)
- Vibe conflict detection using `_VIBE_INCOMPATIBLE` dict (lines 916-924)
- Proportion balance (line 903-904)
- Completeness check (lines 982-999)
- Hard exclusions (lines 64-113)

**What NOT to extract** (stays in generation path only):
- FashionCLIP embedding similarity
- Per-slot candidate scoring
- Blend ratio logic
- Occasion weight profiles

**New file**: `backend/services/coaching/coaching_scorer.py`

### 2. Session Outfit State

Track what the user is currently wearing/considering. Updated as conversation progresses.

```python
@dataclass
class SessionOutfitState:
    items: List[Dict]                   # described or detected items
    occasion: Optional[str]             # stated occasion
    last_evaluation: Optional[Dict]     # most recent scorer output
    changes_this_session: List[Dict]    # swaps and why
    coaching_given: List[str]           # what Eura already said (don't repeat)
```

**How it updates:**
- User says "I'm wearing jeans and a button-up" → items populated from conversation
- Camera on, CV detects items → items populated/enriched from CV
- User swaps a piece → item updated, re-evaluation triggered
- Eura coaches → `coaching_given` appended

**Where it lives**: New field on `FSMSession` (N1). Cleared on session end. Fed into session distillation for inspo card generation.

### 3. Fashion Reasoning Prompt

Eura's brain for all fashion judgment. Structured knowledge, not narrative.

**What it covers:**
- Proportion rules: volume balance, length ratios
- Color harmony: complementary, analogous, neutral stacking, accent rules, warm/cool mixing
- Formality coherence: when mixed formality works vs doesn't (CONTEXT-DEPENDENT, not rigid)
- Occasion fit: what reads right for the setting
- Seasonal appropriateness: fabric weight, color palette, layering depth
- Detail awareness: tucks, sleeve rolls, collar, cuffs
- Escalation hooks: when to suggest shoes, accessories, grooming

**What it receives:**
- Session outfit state (items)
- Coaching scorer output (signals + flags)
- Taste profile (from taste_context.py)
- Weather + season (from N10 proactive context)
- Occasion (stated or inferred)
- Camera active or not

**What it returns:**
- What's working (short — "that works" or "those colors are right")
- The one main issue (if any) as an ACTIONABLE fix ("swap to slim jeans" not "your proportions are unbalanced")
- Escalation offer (if clothing layer is resolved)
- Teaching-mode answer (only if user explicitly asks "why?" — then explain the principle in plain language)

**Key principle**: the expertise shows in the QUALITY of the advice, not in explaining the theory. Eura is consistently right → user trusts her as a stylist. She doesn't need to prove it by lecturing. The knowledge is invisible. The advice is actionable.

**Relationship to N5**: N5 defines Eura's PERSONALITY (sandwich structure, back down gracefully, body rule). This defines her KNOWLEDGE (proportion rules, color theory, formality logic). They compose: personality wraps knowledge. The knowledge drives the decision. The personality drives how it's communicated — short, actionable, no theory unless asked.

**New file**: `backend/prompts/fashion_reasoning.py` (or extend N5's `eura_coaching_system.py`)

---

## Architecture: How Pieces Connect

```
User speaks/types (or camera detects items)
    ↓
Session Outfit State updated
    (items from conversation, CV, or closet matches)
    ↓
Lightweight Coaching Scorer runs (<5ms, deterministic)
    ↓
Fashion Reasoning Prompt receives:
    items + scorer signals + taste + weather + occasion
    ↓
Returns: what's working, what to fix, escalation offer
    ↓
N5 Coaching Personality wraps response
    ↓
Eura speaks

---

When generation is triggered:

Path A (closet exists):
    Generation engine runs (full scoring.py pipeline)
    → Closet items + Mart fills for gaps
    → Outfit → inspo card

Path B (no closet):
    Eura coaches through the build conversationally
    → Fashion reasoning prompt guides each choice
    → Coaching scorer validates combinations
    → Mart items as visual references for gaps
    → Final look → inspo card

---

After session ends (async):

Session distillation fires
    → Extracts items worn, decisions made, occasion
    ↓
If 3+ items coached:
    Inspo card generated
    → Closet photos for photographed items
    → Mart stand-ins for conversational items
    → Framed as "Eura's vision" or receipt depending on data
    ↓
Card stored → shown on next app open → swipe → taste signal
```

---

## What Scoring.py Does in Each Context

| Context | Scoring.py role | Fashion reasoning prompt role |
|---------|----------------|------------------------------|
| Live coaching (GRWM) | Lightweight scorer (signals only) | The judge — decides what matters |
| Outfit generation (closet) | Full pipeline (retrieve + rank + score) | Final quality check on top candidate |
| Inspo card creation (standalone) | Full pipeline (closet + Mart items) | Eura's commentary on the card |
| DJ mode coaching (no camera) | Lightweight scorer on described items | The judge — context-sensitive |
| "Complete the look" suggestions | Mart search + basic compatibility check | Natural language suggestion |

---

## Proactive Context-Building

Eura exists between getting-dressed moments. She learns about the user's life — work dress code, weekly routines, upcoming events — through natural conversation over time. Never through interrogation.

**How it works:**
- At session start, N10 proactive context loads 2-3 "context gaps" — things Eura doesn't know yet but could learn naturally (work dress code, upcoming events, routine patterns)
- These are injected into the coaching prompt as "things you're curious about — ask ONLY if a natural opening comes up"
- The LLM decides if and when to weave one in. Most turns it ignores them. When the user says something that creates an opening, Eura follows the thread naturally.
- At most ONE context question per session. Most sessions, zero.

**The prompt approach (not a rules engine):**
```
Context gaps (ask ONLY if natural opening — otherwise ignore):
  "Don't know workplace dress code — ask if work outfit comes up"
  "User mentioned 'Thursday thing' last session — follow up if relevant"
```

Give the prompt 3-4 examples of natural vs forced extraction. The LLM pattern-matches the conversational vibe, not just the rules. Test with 10 simulated conversations — if the questions feel forced, tweak the examples, not the architecture.

**What Eura learns over time (gradually, never asked all at once):**
- Workplace dress code and formality
- Weekly routines and recurring events
- Venue preferences and usual spots
- Who they're dressing for
- Style comfort zones and stretch areas
- What they're trying to achieve — looking good vs feeling confident vs winning. Shapes coaching framing: outcome-oriented ("this projects authority") vs vibe-oriented ("this feels right for you")

**Session distillation (N3) extracts contextual facts** alongside items and decisions: "user's office is business casual," "user has Thursday happy hour routine." These feed the context gaps system — known facts are removed from the gaps list, new gaps may be identified.

---

## Implementation Sequence

**Phase 1**: Write fashion reasoning prompt. Test with 20 outfit descriptions. Validate reasoning quality standalone. (This is the highest-leverage work.)

**Phase 2**: Extract lightweight coaching scorer from scoring.py. New file, no existing code modified.

**Phase 3**: Add session outfit state to FSMSession. Updated from conversation + CV.

**Phase 4**: Wire together — scorer → prompt → personality → response.

**Phase 5**: Clean generation engine interface for coaching to call (`build_outfit()`).

**Phase 6**: Inspo card generator — async after session end, Mart stand-in matching, card storage + next-open display.

**Phase 7**: Proactive context-building — context gaps loaded at session start, natural extraction via prompt examples, session distillation extracts contextual facts.

---

## What Does NOT Change

- scoring.py internals (stays for generation/inspo)
- Generation engine internals (anchors, slots, blend ratios)
- FashionCLIP embeddings (closet search)
- Vibe embedding system (full generation uses it)
- N9 still needed (dual scoring unification for the generation path)
- Taste system (taste_context.py)
- Closet ingestion pipeline
