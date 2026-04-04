# Mira — Enhanced Anchor Modes
### Copilot Context Document

> **Purpose:** Everything you need to understand, design, and implement the Enhanced Anchor Modes upgrade to Mira's outfit generation pipeline. Read this top to bottom before touching code.
>
> **Last Updated:** February 3, 2026
> **Owner:** Mira Engineering
> **Status:** Design-ready. Implementation not started.

---

## 1. Current State — How Anchors Work Today

Before we talk about what to change, you need to understand exactly what exists. The current anchor system is a 3-tier hybrid that decides *which item becomes the hero* before generation begins. Once the anchor is locked, everything else is selected to complement it.

### 1.1 The 3-Tier Selection Flow

```
User prompt received
        │
        ▼
┌─────────────────────────────────────┐
│  TIER 1: Explicit Keyword Detection │  ← Deterministic, 100% confidence
│  Does the prompt name a garment?    │
│  "jeans" / "shirt" / "hoodie" etc.  │
└──────────────┬──────────────────────┘
               │ No keyword found
               ▼
┌─────────────────────────────────────┐
│  TIER 2: LLM Contextual Analysis    │  ← GPT-4, confidence-gated
│  Reads intent: activity, social     │
│  context, formality, user goal      │
│  Only used if confidence ≥ 0.6      │
└──────────────┬──────────────────────┘
               │ Confidence < 0.6
               ▼
┌─────────────────────────────────────┐
│  TIER 3: Deterministic Fallback     │  ← Rule-based tiebreaker
│  Activity occasions → anchor PANTS  │
│  Social occasions  → anchor TOP     │
│  Formality tiebreaker (≥7 → top,    │
│  ≤3 → pants)                        │
└─────────────────────────────────────┘
```

### 1.2 What the Current System Gets Right

- Keyword detection is fast and correct. "Something with my blue jeans" should anchor on pants. It does.
- The activity/social heuristic in Tier 3 is fashion-literate: activity = comfort matters = pants, social = impression matters = top. That's a real stylist instinct.
- The confidence gate on Tier 2 prevents the LLM from forcing bad anchors when it's uncertain.

### 1.3 What the Current System Cannot Do

This is the actual problem we're solving:

- **No anchor *type* awareness.** A leather jacket and a white t-shirt both anchor as "top," but they demand completely different supporting casts. The leather jacket needs restraint around it. The white t-shirt *invites* boldness elsewhere. The system treats them identically.
- **No directional intent.** "Build something safe around this blazer" and "build something interesting around this blazer" are the same request to the current system. There's no axis for the user or the algorithm to express variety vs. safety.
- **No multi-anchor guard.** If a user seeds two statement-level pieces, the system happily tries to build around both. The result is chaos. Nobody flags it.

---

## 2. The Enhancement — Anchor Types + Directions

We're adding two new dimensions to the anchor decision: **what kind of anchor it is**, and **what direction to build in**. This is not a replacement for the existing 3-tier flow — it layers on top. The existing system still decides *which item* is the anchor. The new system classifies *what that anchor means* and *how to build around it*.

### 2.1 The Three Anchor Types

Each type represents a different *role* the anchor plays in the outfit's story.

| Type | Definition | Example | What It Demands From the Rest of the Outfit |
|---|---|---|---|
| **Statement** | The item that draws the eye. High boldness — saturated color, loud pattern, unusual silhouette, or strong material. | Leather jacket, red midi dress, platform boots | Restraint. Everything else should be quieter. The statement piece is the protagonist. |
| **Base** | The item that holds the outfit together. High versatility — neutral color, classic shape, pairs with almost anything. | Great black jeans, white Oxford shirt, beige trousers | Permission. The base invites other items to do more. It's the canvas. |
| **Identity** | The item that is *theirs*. High personal frequency or explicitly flagged by the user as a signature piece. | The boots they wear in 40% of outfits, a favorite ring, a jacket with history | Consistency. The outfit should feel like *them*, not like a random combination. |

### 2.2 The Three Directions

Each direction represents a *risk appetite* for the outfit. Think of it as a dial from safe to adventurous.

| Direction | What It Means | Concrete Constraint for the Algorithm |
|---|---|---|
| **Safe** | No surprises. Everything complements cleanly. | All non-anchor items must score below a boldness threshold. No competing focal points. Neutral tones preferred. |
| **Elevated** | One secondary element of interest is allowed — a texture, a color accent, a subtle pattern — but nothing that *rivals* the anchor. | Exactly one non-anchor item may exceed the boldness threshold, and it must be in a *different dimension* than the anchor's boldness (e.g., if the anchor is bold in color, the secondary interest is in texture or silhouette, not color). |
| **Experimental** | Intentional tension. The outfit has a point of view. | A second bold element is introduced, but the *relationship* between the two bold elements must be legible — they clash in a way that feels deliberate, not random. This is where the Coolness Engine logic applies: 1 bold anchor + controlled tension + restrained base = high cool factor. |

### 2.3 The 3×3 Grid — What Each Combination Means

This is the decision matrix your implementation needs to internalize. Each cell is a distinct generation strategy, not just a filter tweak.

| | **Safe** | **Elevated** | **Experimental** |
|---|---|---|---|
| **Statement** | Anchor is the only interesting thing. Everything else is neutral, classic, restrained. Color palette collapses to neutrals + the anchor's color. | One supporting item adds texture or subtle interest (a knit, a leather detail, a tonal shift) but doesn't compete with the anchor for attention. | A second bold element exists, but in a different dimension than the anchor. Example: bold-color coat + bold-silhouette trousers. The two boldness vectors don't collide. |
| **Base** | Clean, polished, low-risk. The base is great, everything else is solid. Outfit feels put-together but not "styled." | The base gives one other item permission to be interesting. Example: great black jeans + a colored or textured top. The top becomes the focal point *because* the base enables it. | Two items around the base are doing something interesting, but they're in conversation with each other, not competing. The base holds the center. |
| **Identity** | The outfit is built to honor the signature piece. Everything around it is chosen to let it land the way it always does for this user. | The signature piece plus one complementary element that extends its story. Example: signature boots + a jacket that continues the same aesthetic. | The signature piece is placed in an unexpected context. Example: signature casual boots paired with something more formal. The tension is the point — it says "this is who I am, even here." |

---

## 3. Anchor Type Classification — How to Detect the Type

When a user picks an item but doesn't say "this is my statement piece," we classify it automatically. This must be deterministic — no LLM call here, it's too hot a path.

### 3.1 Classification Rules (from the 13 Semantic Descriptors)

Every item already has these fields: `color`, `pattern`, `style`, `formality`, `vibes`, `fit`, `material`, `tone`. We use them to score each type.

**Statement Score:**
```
+1.0  if color is in high-saturation set (red, emerald, cobalt, burgundy, mustard, coral)
+1.0  if pattern is NOT solid/plain (striped, plaid, floral, geometric, abstract)
+0.8  if fit is "oversized" or "dramatic" (signals silhouette boldness)
+0.7  if material is in statement-material set (leather, velvet, satin, sequin)
+0.5  if any vibe in item.vibes matches: edgy, bold, statement, colorful, vibrant
────────────────────────────────────────────────
Threshold: ≥ 2.0 → classify as Statement candidate
```

**Base Score:**
```
+1.0  if tone is "neutral" (black, white, gray, beige, navy, brown)
+0.8  if pattern is solid/plain
+0.7  if style is in versatile-style set (classic, minimal, casual, everyday)
+0.5  if fit is "regular" or "slim" (not dramatic)
+0.5  if any vibe in item.vibes matches: minimal, clean, classic, versatile, polished
────────────────────────────────────────────────
Threshold: ≥ 2.0 → classify as Base candidate
```

**Identity Score:**
```
+2.0  if user has explicitly flagged this item as a signature piece
+1.5  if this item appears in ≥ 40% of the user's saved/generated outfits (requires outfit history)
+1.0  if this item was one of the user's first 5 items added to closet (early-user fallback)
────────────────────────────────────────────────
Threshold: ≥ 2.0 → classify as Identity candidate
```

### 3.2 Resolution When Multiple Types Score ≥ Threshold

An item can score as both Statement and Identity (a bold jacket that's also a signature piece). Resolution order:

1. **Identity wins over Statement.** If the user has history with it, that context matters more than its intrinsic boldness.
2. **Statement wins over Base.** An item can't be both — if it's bold, it's not the canvas.
3. **If only Base scores ≥ threshold**, it's Base. This is the most common case for neutrals.
4. **If nothing scores ≥ threshold**, default to Base. Safe fallback — the item becomes the canvas by default.

### 3.3 Direction Selection

Direction is *not* intrinsic to the item — it's about the *request*. Two sources:

- **Explicit user signal.** If the user says "something safe" or "surprise me" or "I want to play with this," map to direction. This is a target inference job (existing LLM step).
- **Default by anchor type.** If no signal: Statement → Safe, Base → Elevated, Identity → Safe.

These defaults are fashion-literate. A statement piece defaults to safe because the item itself is already doing the work. A base piece defaults to elevated because a fully safe outfit around a base is boring — you've got the canvas, put something on it.

---

## 4. The "Too Many Anchors" Detector

This is the simplest piece but it matters. If the user seeds multiple items or their request implies multiple focal points, we need to catch it before generation starts.

### 4.1 Detection Logic

After anchor classification runs on all seed items (or all items implied by the request):

```
Count how many seed items classify as Statement or Identity.

If count ≥ 2:
    Flag: "multiple hero conflict"
    Action: Surface to user — "These two pieces both want to be the star.
            Which one should lead?"
    Fallback (if no user response, e.g. in voice mode):
        Pick the item with the highest Statement Score.
        Demote the other(s) to supporting role — they stay in the outfit
        but are treated as non-anchor items subject to the
        Safe/Elevated/Experimental constraints.
```

### 4.2 What "Demoted" Means in Practice

A demoted Statement item is treated as a high-boldness supporting item. Under Safe direction, it would actually be filtered out (it competes with the anchor). Under Elevated, it could be the one allowed secondary interest — but only if it's in a different boldness dimension than the anchor. Under Experimental, it stays and the algorithm reasons about the tension between the two.

This means the detector doesn't just flag — it *changes the generation constraints*. It's not a warning dialog, it's a pipeline gate.

---

## 5. How This Integrates Into the Existing Pipeline

The current pipeline is:

```
User Request → Target Inference (LLM) → Item Scoring → Outfit Combination → Final Ranking (LLM)
```

Enhanced Anchor Modes slots in like this:

```
User Request
      │
      ▼
Target Inference (LLM) ← adds "direction" to target spec if user signals it
      │
      ▼
Anchor Selection (existing 3-tier flow) ← picks WHICH item
      │
      ▼
Anchor Classification (NEW, deterministic) ← assigns TYPE (Statement/Base/Identity)
      │
      ▼
Direction Resolution (NEW) ← assigns DIRECTION (Safe/Elevated/Experimental)
      │
      ▼
Too-Many-Anchors Check (NEW) ← gates or demotes if conflict
      │
      ▼
Candidate Filtering (MODIFIED) ← scoring weights and candidate pool change based on type + direction
      │
      ▼
Outfit Combination (MODIFIED) ← coherence rules now reference the type+direction constraints
      │
      ▼
Final Ranking (LLM) ← prompt includes anchor type + direction context so feedback is relevant
```

### 5.1 What Changes in Candidate Filtering

This is where the type+direction matrix actually becomes code. The scoring formula currently is:

```
composite = 0.30 * formality + 0.30 * vibes + 0.20 * palette + 0.10 * profile + 0.10 * weather
```

Under Enhanced Anchor Modes, two things happen:

**1. A boldness constraint is added as a filter or multiplier on non-anchor items:**

| Direction | Boldness Rule for Non-Anchor Items |
|---|---|
| Safe | Hard filter: any item with Statement Score ≥ 2.0 is excluded from the candidate pool (unless it's the anchor itself). |
| Elevated | One item may have Statement Score ≥ 2.0, but its boldness dimension must differ from the anchor's. All others are filtered as in Safe. |
| Experimental | Statement Score is not filtered. Instead, a *tension score* is computed between bold items (see Section 6). Items that create legible tension with the anchor score higher. |

**2. The vibes weight shifts based on anchor type:**

| Anchor Type | Vibes Weight | Why |
|---|---|---|
| Statement | 0.40 (up from 0.30) | Vibes coherence matters more — everything must feel like it belongs in the same story as the statement piece. |
| Base | 0.25 (down from 0.30) | The base is neutral by definition. Vibes matching is less critical than color and formality matching. |
| Identity | 0.35 | Vibes should echo the user's personal aesthetic, which is captured in the identity item's vibe profile. |

### 5.2 What Changes in Outfit Coherence Scoring

The existing coherence penalties (formality spread > 3, multiple patterns, tone incompatibility) still apply. Add one new penalty:

```
Boldness conflict penalty:
  Count items in the outfit with Statement Score ≥ 2.0 (excluding the anchor).
  
  If direction == Safe and count > 0:      coherence -= 0.4
  If direction == Elevated and count > 1:  coherence -= 0.4
  If direction == Experimental and count > 2: coherence -= 0.3
```

### 5.3 What Changes in the LLM Final Ranking Prompt

The prompt currently asks GPT-4 to score and explain the outfit. Add anchor context so the feedback is *relevant to the strategy*:

```
ANCHOR CONTEXT (use this to frame your feedback):
- Anchor item: [item description]
- Anchor type: [Statement / Base / Identity]
- Direction: [Safe / Elevated / Experimental]
- Strategy: [plain English description of what this combination means]

Evaluate whether the outfit successfully executes this strategy.
If it doesn't, explain specifically what broke it and what would fix it.
```

This is how Mira stops saying "this looks fine" and starts saying "the shoes are competing with the jacket for attention — that undermines the Statement + Safe strategy. Swap to something quieter."

---

## 6. Tension Score — For Experimental Direction

This is the most technically novel piece. When direction is Experimental, we're not just allowing bold items — we're *selecting for* bold items that create interesting tension with the anchor. Random boldness is chaos. Structured tension is style.

### 6.1 How Tension Is Measured

Two bold items create tension along a *dimension*. The dimensions are:

| Dimension | What It Measures | Example |
|---|---|---|
| **Color** | Two items with high-saturation colors | Red coat + cobalt shoes |
| **Silhouette** | Two items with dramatic or unusual fits | Oversized jacket + wide-leg trousers |
| **Pattern** | Two items with non-solid patterns | Striped top + plaid pants |
| **Material** | Two items with statement-level materials | Leather jacket + velvet pants |

### 6.2 Tension Scoring Rules

```
If the anchor and the candidate bold item are bold in DIFFERENT dimensions:
    tension_score = 0.8  (good — legible contrast)

If they are bold in the SAME dimension:
    tension_score = 0.2  (bad — they compete, not converse)

If one is bold in two dimensions and the other in one overlapping:
    tension_score = 0.5  (ambiguous — allow but don't prefer)
```

Under Experimental direction, `tension_score` is added to the candidate's composite score as a bonus:

```
composite = base_composite + (0.25 * tension_score)
```

This means items that create *legible* tension with the anchor are actively preferred over items that just happen to be bold.

### 6.3 The Coolness Engine Connection

The tension score is the mechanism that makes the Coolness Engine logic (from the broader gaps proposal) work inside generation. The Coolness Engine's rule — "1 bold anchor + 70%+ restrained base = high cool" — maps directly:

- Safe and Elevated enforce the 70% restrained base.
- Experimental relaxes it to allow a second bold element, but the tension score ensures that second element is *chosen well*, not randomly.

---

## 7. Decisions That Need to Be Made Before Implementation

These are not design questions — they're scoping gates. Answer these before writing the first line of code.

**7.1 Identity type requires outfit history. What's the fallback for new users?**

Proposed fallback (in order of preference):
1. Items the user explicitly flags as favorites during onboarding or item detail view.
2. The first 3–5 items the user added to their closet (early items signal intent).
3. No Identity classification available — new users can only get Statement or Base until they have history.

Pick one. Option 1 requires a UI touch. Option 2 is zero-UI but assumes first-added = meaningful. Option 3 is cleanest but Identity direction is unavailable early.

**7.2 How is "direction" surfaced to the user?**

Two options:
- **Implicit:** Direction is inferred from the request tone and defaults. User never sees the word "Safe" or "Experimental." ("Something safe" → Safe, "Surprise me" → Experimental.)
- **Explicit:** A 3-way toggle or selector in the UI next to anchor selection. User consciously chooses their risk appetite.

Implicit is lower friction. Explicit gives more control. You can start implicit and add explicit later, but not the other way around without re-training user expectations.

**7.3 Should the Too-Many-Anchors detector surface to the user, or silently resolve?**

In voice mode, surfacing means an extra conversational turn ("Which one should lead?"). In app mode, it could be a quick UI prompt. Silent resolution (auto-pick highest Statement Score) is faster but can produce outfits the user didn't intend.

Recommendation: Surface in app mode, silently resolve in voice mode with a brief explanation ("I'm building around the jacket since it's the stronger statement piece").

---

## 8. What Success Looks Like — Test Scenarios

Before shipping, these scenarios should all produce correct output. Use them as your acceptance criteria.

| # | Input | Expected Anchor Type | Expected Direction | What "Correct" Looks Like |
|---|---|---|---|---|
| 1 | "Outfit around my red leather jacket" | Statement | Safe (default) | All other items are neutral. No competing colors or patterns. Jacket is clearly the hero. |
| 2 | "Something fun around my red leather jacket" | Statement | Elevated | One other item has a texture or subtle color interest (e.g., a knit sweater, a tonal shoe), but nothing rivals the jacket. |
| 3 | "Make something bold around my black jeans" | Base | Elevated (default) | One item around the jeans is interesting — a colored top, a textured shoe. The jeans hold the center. |
| 4 | "Surprise me, build around my black jeans" | Base | Experimental | Two items around the jeans are doing something, but they're in conversation, not chaos. |
| 5 | "Outfit with my signature boots" (user has flagged boots) | Identity | Safe (default) | Everything honors the boots. The outfit feels like *them*. |
| 6 | "Outfit with my red jacket and my statement earrings" | Conflict detected | — | System flags the conflict. Jacket wins (higher Statement Score). Earrings stay in the outfit as a supported accessory but aren't treated as a second anchor. |
| 7 | "Something for a date with my leather jacket" | Statement | Elevated (inferred from "date" = social = slightly elevated) | Jacket anchors, one secondary element adds warmth or softness. Feels intentional, not just "jacket + jeans." |

---

## 9. Quick Reference — What Your Copilot Needs to Remember

- **Anchor type is classified from semantic descriptors, deterministically.** No LLM call.
- **Direction defaults are fashion-opinionated:** Statement → Safe, Base → Elevated, Identity → Safe.
- **Safe = filter boldness out. Elevated = allow one. Experimental = select for tension.**
- **The 3×3 grid (type × direction) is the core design. Every generation decision traces back to one cell.**
- **Too-Many-Anchors is a pipeline gate, not a warning.** It changes generation constraints.
- **Tension score only activates under Experimental direction.** It's not a general scoring signal.
- **The existing 3-tier anchor selection flow does not change.** We add classification *after* selection, not before.
- **Vibes weight shifts by anchor type.** Statement = 0.40, Base = 0.25, Identity = 0.35.
- **LLM prompt for final ranking must include anchor context.** Without it, feedback won't reference the strategy.

---

*For the broader feature context (Style Learning, Wardrobe Integration, Coolness Engine), see the 3 Critical Gaps proposal and the session notes on feature sequencing. Enhanced Anchor Modes is Priority 1 — it's the most contained change and it produces the anchor type classification that the other two systems depend on.*
