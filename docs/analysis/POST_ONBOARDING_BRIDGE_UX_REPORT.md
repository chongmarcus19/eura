# Post-Onboarding Bridge — UI/UX Review Report

**Date**: 2026-03-12
**Branch**: `main` (merged from `post_onboarding`)
**Status**: Functional with known gaps. Needs UI polish pass before TestFlight.

---

## 1. What Is the Bridge?

The post-onboarding bridge is a guided three-beat flow that activates immediately after a new user completes onboarding (selfie + color analysis). Its purpose: prove Eura has taste before asking the user to add their own clothes.

**Beat 1 — Style Read**: Eura delivers a personalized color/style analysis based on the user's selfie results.
**Beat 2 — Mock Outfit**: Eura generates an outfit from a curated 56-item mock closet, personalized to the user's palette, gender, and aesthetic picks. User can swap items or change scenarios.
**Beat 3 — Handoff**: Eura invites the user to add their own clothes. Two paths: "Let's do it" (camera opens) or "Maybe later" (normal LiveScreen).

---

## 2. Screen-by-Screen Flow

### 2.1 Style Read (Beat 1)

**What the user sees**: A card with 4 sentences that appear together:
1. Season opener — e.g., "Soft Autumn coloring — warm and understated, nothing too loud."
2. Color insight — e.g., "Colors like sage, dusty rose, soft olive are where you'll look most intentional."
3. Aesthetic direction — e.g., "You gravitate toward clean lines — that's smart, because with your coloring the clothes don't need to do the talking."
4. Closing — "Let me show you what I mean."

Below the text: a loading indicator "Putting together your first look..." while the outfit generates in the background.

**Duration**: Minimum 4 seconds. If the outfit finishes generating before 4 seconds, the style read stays visible until the timer expires. If outfit generation takes longer, the style read stays until the outfit is ready.

**Transition**: Auto-advances to outfit card. No user action required.

**Known issues**:
- Text appears all at once, not sentence-by-sentence as originally designed. The `BridgeStyleRead` component has animation entering props but the reveal is instant in practice.
- No voice — Eura doesn't speak the style read aloud. This is intentional for now (voice during bridge is a follow-up) but undercuts the "first fashion AI you can talk to" positioning.
- The style read card floats in the vertical center of the screen. On shorter phones, it may feel cramped.

**Fallback behavior**:
- If `best_colors` is empty, falls back to undertone-based insight ("Your warm undertone means you can go warmer and richer than you probably think.")
- If `season` is not in the 12-season lookup, uses generic opener ("Your [season] coloring gives you a distinctive palette to work with.")
- If season is null/undefined, uses "I can already see you have a strong natural palette to work with."
- If palette fetch fails entirely, skips to dormant state with gentle invite.

---

### 2.2 Mock Outfit Card (Beat 2)

**What the user sees**: A 2x2 grid of item images (140x140px each) inside a rounded card. Below the images:
- Eura's comment in italics (e.g., "I styled this pretty casual — want me to dress it up, or should we swap something out?")
- "Tap any item to swap it" hint text
- Scenario chips below the card: "Dress it up", "Date night", "Work" (current occasion excluded)

**Item images**: Served from `/bridge/items/{id}/image` endpoint — a dedicated endpoint that bypasses the closet ownership check for mock closet items only. Images require Authorization header.

**Interactions**:
- **Tap an item** → triggers swap. The tapped item shows a skeleton loading state with a purple border. Backend calls `suggest_complementary_items()` to find a replacement from the mock closet. Eura comments on the swap (e.g., "Went with white and green sneakers. Plays better with the rest of the outfit.")
- **Tap a scenario chip** → triggers full regeneration. The entire card shows 4 skeleton boxes with "Restyling..." spinner. A new outfit is generated for the selected occasion. Eura comments on the restyle.

**Item count**: Typically 3-4 items. The generation prompt uses "cool weather" hint to target 4 items (base + bottom + feet + outer). Accessories (`accent` layer) are not currently included because the pipeline's `WEATHER_LAYER_RULES` only consider accessories for `Cold` weather. This is a known pipeline limitation, not a bridge-specific issue.

**Gender filtering**: Mock items are tagged with `gender_tag` in `semantic_data` JSONB. Menswear users see 32 items (21 men + 11 unisex), womenswear sees 35 (24 women + 11 unisex), both-fluid sees all 56.

**Timing**:
- Initial outfit generation: 30-45 seconds (dominated by Vision API scoring at 22-29s)
- Swap: 5-15 seconds (uses `suggest_complementary_items`, no Vision scoring)
- Scenario change / restyle: 30-45 seconds (full regeneration, same as initial)

**Idle timer (three-tier)**:
| User behavior | Timer fires after | What happens |
|---|---|---|
| 0 interactions, idle | 15 seconds | Nudge: "You could also tell me where you're going — a date, work, weekend — and I'll restyle the whole thing." |
| 0 interactions, still idle after nudge | 30 seconds total | Auto-advance to handoff |
| 2+ interactions, then idle | 15 seconds after last interaction | Auto-advance to handoff |
| 5 interactions (regardless of idle) | Immediately after 5th | Eura comment: "I could do this all day — but it gets way better with your actual clothes." → 4s delay → handoff |

**Concurrent operation guard**: Swap and scenario change share a busy check — if one is in flight, the other is a no-op. Prevents state corruption from double-taps.

**Known issues**:
- Scenario changes take 30-45 seconds (full generation latency). This makes restyling feel broken — user taps "Date night", sees skeleton for 40 seconds, may think the app crashed. Needs latency optimization (separate PR).
- Only 3 items in some cases. Womenswear "casual" sometimes returns 3 items (base + bottom + feet) because the greedy attach phase doesn't find an outer layer that improves the score by 3%+.
- No voice interaction. User can only tap — can't say "change the shoes" or "make it more formal." Voice during bridge is a follow-up.
- Layout is a fixed 2x2 grid. When there are 3 items, the bottom row has 1 item centered. When there are 5, it wraps to a third row. Neither looks polished.

---

### 2.3 Handoff (Beat 3)

**What the user sees**: Centered text block:
> "I'm getting a feel for your taste already. But I'm working with my closet right now, not yours — it gets way better when I can see what you actually own. Want to add some pieces?"

Two buttons:
- **"Let's do it"** (primary, filled) → enters adding phase
- **"Maybe later"** (secondary, outlined) → enters dormant phase

**"Let's do it" behavior**: Bridge overlay dismisses. Normal LiveScreen camera view appears. A toast shows at the bottom: "Point your camera at your clothes and tap to capture — I'll take it from there." Nav buttons (hamburger, mode toggle) reappear. The user is now in the standard add-mode flow — photograph clothes, they get analyzed and added to their closet. After each successful add, Eura comments on the item (e.g., "olive top — right in your wheelhouse.").

When the user reaches 5 items in their closet, `generateRealOutfit` fires automatically — generating an outfit from their actual clothes. The bridge then transitions to the real outfit display.

**"Maybe later" behavior**: Bridge overlay dismisses. Normal LiveScreen appears in dormant state. No guidance or prompts. The user can use Eura normally. If they return to LiveScreen later with <5 items, the gentle prompt banner would show (currently disabled in UI).

**Known issues**:
- Both buttons visually lead to the same screen (LiveScreen with camera). The only difference is the toast on "Let's do it." This can feel anticlimactic. A more differentiated UX would be better.
- After tapping "Let's do it," the user lands on the camera view with the voice orb visible but no voice connection active. This is fine but could confuse users who expect to talk to Eura immediately.
- The gentle prompt for return visits ("Ready to add some clothes?") is disabled in UI (component import commented out). Users who tap "Maybe later" and return later get no bridge-related prompts.

---

### 2.4 Adding Phase

**What the user sees**: Standard LiveScreen camera view with the voice/text mode toggle, hamburger menu, etc. The camera is active. A toast at the bottom shows Eura's instruction or item comments.

**Item comments**: After each successful closet add, the hook generates a comment based on the item's color and the user's palette:
- Item color matches palette → "olive top — right in your wheelhouse." / "This is a core piece. olive is one of your power colors."
- Item is a neutral → "Good foundation piece. Every closet needs solid black pants."
- Other → "Got it — red jacket. I'll factor this into your outfits."

**Auto-generation trigger**: When `addedItemCount >= 5` and no real outfit has been generated yet, `generateRealOutfit()` fires automatically via a ref (avoids stale closure issue).

**Known issues**:
- The toast auto-dismisses after 3 seconds (BridgeItemComment component). If the user adds items rapidly, they may miss comments.
- No progress indicator showing "3/5 items added — 2 more to go." The user has no visibility into when Eura will generate their first real outfit.

---

### 2.5 Real Outfit + Outcome (Post-Adding)

**What the user sees**: After 5+ items are added:
1. "Here's your first outfit from your own closet" text
2. If matchScore >= 60: an outcome prompt asking "Would you wear this?" with options (wore, saved, rejected, tweaked)
3. After recording outcome: "This is what I do — anytime you need to get dressed, just ask." with a "Got it" button
4. "Got it" → bridge complete, normal LiveScreen permanently

**Known issues**:
- The real outfit display is text-only — no outfit card with images. The user sees "Here's your first outfit from your own closet" but not the actual outfit. This is a significant gap.
- The outcome prompt (`BridgeOutcomePrompt`) shows but the outfit itself isn't rendered, so the user is asked "Would you wear this?" about an outfit they can't see.
- `generateOutfit()` is called with `occasion: 'casual'` hardcoded — doesn't use the user's aesthetic picks or palette.

---

## 3. Navigation & State

### Entry conditions
- `fromOnboarding: true` in nav params (set by OnboardingScreen)
- Closet count = 0

### Exit conditions
- Bridge completes normally (all beats) → `phase = 'complete'`
- User taps "Maybe later" → `phase = 'dormant'`
- User has 5+ items on return visit → `phase = 'inactive'`

### Nav isolation
During active bridge phases (style_read, first_outfit, iterating, handoff):
- Hamburger menu: **hidden**
- Daily snap button: **hidden**
- Voice/text mode toggle: **hidden**
- Greeting modal: **suppressed** (via `!isBridgeActive` check)

During adding phase: all nav elements visible (bridge overlay dismissed).

### Return visit behavior
When a user returns to LiveScreen after the bridge:
- 0 items, no `fromOnboarding` → dormant (gentle prompt disabled in UI)
- 1-4 items → dormant
- 5+ items → inactive (bridge fully off)

---

## 4. Backend Endpoints

### POST /bridge/generate-outfit
- Uses mock closet user (`53aecb24-7674-4459-9901-82e2e87841e5`)
- Gender filtering via `semantic_data->>'gender_tag'`
- Generation prompt: "complete casual outfit for cool weather in [aesthetic] style featuring [colors] tones with a layered look including an accessory"
- Rate limit: 10/minute per user

### POST /bridge/swap-item
- Uses `suggest_complementary_items()` with same mock user
- Same gender exclusion logic
- Returns replacement item + Eura comment

### GET /bridge/items/{item_id}/image
- Serves mock closet item images
- Only allows items belonging to `MOCK_CLOSET_USER_ID` (prevents IDOR bypass)
- Supports both `Authorization` header and `?token=` query param

---

## 5. Priority Issues for Next Pass

### Critical (blocks good first impression)
1. **Real outfit display is text-only** — user is asked "Would you wear this?" about an outfit they can't see. Need to render the actual outfit card with images.
2. **Scenario change latency (30-45s)** — "Restyling..." spinner for 40 seconds feels broken. Need latency optimization (skip Vision scoring for bridge outfits).
3. **No accessories in outfits** — pipeline's `WEATHER_LAYER_RULES` doesn't consider `accent` layer for non-Cold weather. All bridge outfits are top+bottom+shoes(+jacket). Fix: add `accent` to optional list for all weather tiers in `clothing_taxonomy.py`.

### Important (degrades experience)
4. **Style read not animated sentence-by-sentence** — appears as a block of text instead of the designed slow reveal.
5. **No voice during bridge** — Eura's positioning is "the first fashion AI you can talk to" but the first interaction is tap-only. Follow-up: keep taps as primary, add voice orb as secondary.
6. **No progress indicator during adding phase** — user doesn't know how many items until Eura generates a real outfit.
7. **3-item outfits on some gender/aesthetic combos** — womenswear casual sometimes only gets base+bottom+feet.

### Minor (polish)
8. **Outfit card layout for 3 vs 4 vs 5 items** — 2x2 grid doesn't handle 3 or 5 items gracefully.
9. **Handoff feels anticlimactic** — both buttons lead to same visual screen.
10. **Gentle prompt disabled** — return-visit users with <5 items get no bridge-related nudge.

---

## 6. Files Involved

| File | Role |
|---|---|
| `backend/api/routes/bridge.py` | Three endpoints (generate, swap, image) |
| `backend/api/main.py` | Router registration |
| `frontend/src/hooks/usePostOnboardingBridge.ts` | State machine, templates, timer logic |
| `frontend/src/services/api/bridge.service.ts` | API calls + pre-gen cache |
| `frontend/src/components/BridgeStyleRead.tsx` | Style read card |
| `frontend/src/components/BridgeOutfitCard.tsx` | Outfit grid + scenario chips |
| `frontend/src/components/BridgeHandoff.tsx` | Handoff prompt + buttons |
| `frontend/src/components/BridgeItemComment.tsx` | Auto-dismissing toast |
| `frontend/src/components/BridgeOutcomePrompt.tsx` | "Would you wear this?" |
| `frontend/src/components/BridgeGentlePrompt.tsx` | Return-visit banner (disabled) |
| `frontend/src/screens/LiveScreen.tsx` | Bridge overlay integration |
| `frontend/src/screens/OnboardingScreen.tsx` | Pre-generation trigger |
| `frontend/src/hooks/useAddMode.ts` | onItemsAdded callback |
| `frontend/src/services/api/closet.service.ts` | getClosetCount() |
| `frontend/src/types/navigation.ts` | BridgeParams type |
