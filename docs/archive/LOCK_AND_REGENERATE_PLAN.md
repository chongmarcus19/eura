# Lock and Regenerate: Implementation Plan

**Status:** Planned | **Effort:** ~0.5–1 day | **Risk:** Low (frontend-only)

---

## Summary

Tap-to-lock on outfit item cards. When the user hits regenerate, locked items become anchors — everything else gets re-generated as a cohesive outfit scored against the locked pieces.

**Zero backend changes.** Lock state lives entirely on the frontend. The existing chat path ("Generate another outfit but keep the Blue Denim Jacket") is how anchors are communicated to the backend, which already supports anchor-based generation natively through intent classification.

---

## Interaction Model

1. See outfit → love the shirt and sneakers
2. Tap both → they get a lock icon + border highlight
3. Tap regenerate → new pants, accessories, etc. scored as a cohesive outfit with the shirt and sneakers as anchors
4. Don't like it? Regenerate again (locks persist)
5. Want to unlock? Tap a locked item to release it
6. Dismiss outfit → locks clear
7. Lock ALL items → regenerate button disabled + toast "Unlock at least one item to regenerate"

---

## Implementation Steps

### Step 1: Make OutfitItemCard tappable with lock indicator

**File**: `frontend/src/components/live/OutfitCarousel.tsx`

**Changes to `OutfitItemCard`** (lines 459-515):

1. Add props: `isLocked: boolean`, `onToggleLock: () => void`
2. Wrap the outer View in `TouchableOpacity` with `onPress={onToggleLock}`
3. When `isLocked`:
   - Add `borderWidth: 2, borderColor: colors.primary` to the image container
   - Overlay a lock icon (top-right corner):
     ```tsx
     {isLocked && (
       <View style={{
         position: 'absolute', top: 8, right: 8,
         width: 28, height: 28, borderRadius: 14,
         backgroundColor: colors.primary,
         alignItems: 'center', justifyContent: 'center',
       }}>
         <Lock size={14} color={colors.primaryForeground} />
       </View>
     )}
     ```
4. Import `Lock` from `lucide-react-native`

### Step 2: Plumb lock state through OutfitCarousel

**File**: `frontend/src/components/live/OutfitCarousel.tsx`

1. Add to `OutfitCarouselProps`: `lockedItemIds: Set<string>`, `onToggleLock: (itemId: string) => void`, `allItemsLocked: boolean`
2. Pass through `SingleOutfitGrid` and `MultiOutfitPager` to each `OutfitItemCard`
3. Hint text: show "Tap an item to lock it" in muted text under outfit title. Hide once the user has locked any item this session (local `hasEverLocked` boolean — no AsyncStorage needed, resets per session).

### Step 3: Lock state + regeneration logic in LiveScreen

**File**: `frontend/src/screens/LiveScreen.tsx`

1. **New state**:
   ```typescript
   // Per-outfit lock state for multi-pager support
   const [lockedItemsByOutfit, setLockedItemsByOutfit] = useState<Map<number, Set<string>>>(new Map());
   const prevOutfitRef = useRef<OutfitItem[] | null>(null);
   const [hasEverLocked, setHasEverLocked] = useState(false);

   // Derived: current outfit's locked IDs
   const lockedItemIds = lockedItemsByOutfit.get(activeOutfitIndex) ?? new Set<string>();
   ```

2. **Toggle handler** (per-outfit-aware):
   ```typescript
   const toggleLockItem = useCallback((itemId: string) => {
     setHasEverLocked(true);
     setLockedItemsByOutfit(prev => {
       const next = new Map(prev);
       const current = new Set(next.get(activeOutfitIndex) ?? []);
       if (current.has(itemId)) current.delete(itemId);
       else current.add(itemId);
       next.set(activeOutfitIndex, current);
       return next;
     });
   }, [activeOutfitIndex]);
   ```

3. **Clear locks on dismiss** — modify `dismissOutfitCore` to also clear `lockedItemsByOutfit` and `hasEverLocked`.

4. **All-items-locked guard**:
   ```typescript
   const allItemsLocked = displayedOutfit != null
     && displayedOutfit.length > 0
     && displayedOutfit.every(i => lockedItemIds.has(i.item_id));
   ```
   Pass `allItemsLocked` to OutfitCarousel. When true, the regenerate button is disabled and shows a toast: "Unlock at least one item to regenerate."

5. **Modify `onRetryGeneration`** — capture `prevOutfitRef` snapshot at trigger time, then build anchor message:
   ```typescript
   onRetryGeneration={() => {
     if (allItemsLocked) return; // guard — button should be disabled but belt-and-suspenders

     // CRITICAL: snapshot the current outfit BEFORE sending the regen message.
     // If this is set via useEffect on outfit change, fast network responses
     // can cause the ref to capture the NEW outfit instead of the previous one.
     prevOutfitRef.current = displayedOutfit;

     // Track regeneration as implicit rejection
     if (displayedOutfit && displayedOutfit.length > 0) {
       trackOutfitRegenerated(displayedOutfit.map(i => i.item_id).filter(Boolean));
     }

     const lockedItems = displayedOutfit?.filter(i => lockedItemIds.has(i.item_id)) || [];
     if (lockedItems.length > 0) {
       const names = formatItemList(lockedItems.map(i => i.display_name));
       sendChatMessage(`Generate another outfit but keep the ${names}`);
     } else {
       sendChatMessage('Generate another outfit');
     }
   }}
   ```

6. **Merge logic** — `useMemo` that merges locked items from previous outfit into new result, with duplicate guard:
   ```typescript
   const displayedOutfit = useMemo(() => {
     const raw = interactionMode === 'voice' ? currentOutfit : textModeOutfit;
     if (!raw || lockedItemIds.size === 0 || !prevOutfitRef.current) return raw;

     const lockedFromPrev = prevOutfitRef.current.filter(i => lockedItemIds.has(i.item_id));
     if (lockedFromPrev.length === 0) return raw;

     // Deduplicate: backend may return the locked item in the new outfit.
     // Filter by both item_id AND display_name to catch same garment with different generation IDs.
     const lockedIds = new Set(lockedFromPrev.map(i => i.item_id));
     const lockedNames = new Set(lockedFromPrev.map(i => i.display_name));
     const newItems = raw.filter(i => !lockedIds.has(i.item_id) && !lockedNames.has(i.display_name));

     return [...lockedFromPrev, ...newItems];
   }, [interactionMode, currentOutfit, textModeOutfit, lockedItemIds]);
   ```

7. **Pass lock props to OutfitCarousel**:
   ```typescript
   lockedItemIds={lockedItemIds}
   onToggleLock={toggleLockItem}
   allItemsLocked={allItemsLocked}
   hasEverLocked={hasEverLocked}
   ```

8. **Item list grammar helper** (add near top of file or in a utils file):
   ```typescript
   function formatItemList(names: string[]): string {
     if (names.length === 0) return '';
     if (names.length === 1) return names[0];
     if (names.length === 2) return `${names[0]} and the ${names[1]}`;
     return names.slice(0, -1).join(', the ') + ', and the ' + names[names.length - 1];
   }
   ```

### Step 4: Hint text (polish)

Show "Tap an item to lock it" in muted text below outfit title. Controlled by `hasEverLocked` — disappears the first time the user locks any item. No AsyncStorage, resets per session.

---

## Implementation Order

1. **Step 1** (OutfitItemCard visual + tap) — most isolated, easy to test visually
2. **Step 2** (OutfitCarousel prop plumbing) — connects Step 1 to Step 3
3. **Step 3** (LiveScreen state + regen logic) — core feature
4. **Step 4** (hint text) — polish

---

## Why This Works Without Backend Changes

The key insight: the backend already supports anchor items through natural language. When the user says "Generate another outfit but keep the Blue Denim Jacket," the intent classifier extracts the anchor and passes it to the generation engine. The frontend merge logic is a safety net — even if the backend doesn't perfectly anchor, locked items get merged back into the displayed outfit.

This means:
- No changes to `generation.py` (high-risk, 4,234 lines)
- No changes to `mira_controller.py` (high-risk, 3,384 lines)
- No new REST endpoints
- The feature degrades gracefully if the backend misinterprets the anchor

---

## Issues Addressed from Review

### 1. prevOutfitRef Timing (Bug Risk → Fixed)

The ref is now captured **at regen trigger time** inside `onRetryGeneration`, not via `useEffect`. This prevents the race condition where a fast network response causes the ref to capture the new outfit instead of the previous one.

### 2. Merge Duplicate Handling (Bug → Fixed)

The merge now filters by both `item_id` AND `display_name` to catch cases where the backend returns the locked item with a different generation ID. Prevents duplicate items in the displayed outfit.

### 3. All-Items-Locked Guard (UX Gap → Fixed)

When all items are locked, the regenerate button is disabled and a toast shows "Unlock at least one item to regenerate." Prevents the confusing silent no-op where the user sees the exact same outfit.

### 4. Per-Outfit Locks for Multi-Pager (UX Bug → Fixed)

Lock state is `Map<outfitIndex, Set<string>>` instead of a flat `Set<string>`. Swiping between outfit pages preserves each page's locks independently. ~10 extra lines, eliminates a guaranteed bug report.

### 5. Hint Text (Polish → Simplified)

Uses local `hasEverLocked` boolean instead of AsyncStorage. Hint disappears the moment the user locks any item. Resets per session — simple, no persistence overhead.

### 6. Natural Language Grammar (Polish → Fixed)

`formatItemList()` helper produces proper Oxford comma formatting: "the Jacket, the Shirt, and the Pants" instead of "the Jacket and the Shirt and the Pants".

---

## Known Limitations (Acceptable for TestFlight)

- **Item ID stability**: Merge assumes locked items keep the same `item_id` across regenerations. True for wardrobe items; may not hold for shopping recommendations. Validate before shipping recs.
- **Outfit metadata inconsistency**: If the backend labels the new outfit "casual beach" but merged result includes a locked formal blazer, the style tags may be misleading. Out of scope for v1.
- **Voice-initiated locks**: "Lock the shirt" via voice is not supported. Users must tap. Defer to post-TestFlight.

---

## Risk Assessment

| Area | Risk | Mitigation |
|------|------|------------|
| prevOutfitRef timing | ~~Medium~~ **Resolved** | Snapshot captured at regen trigger, not via useEffect |
| Merge duplicates | ~~Medium~~ **Resolved** | Deduplicate by item_id + display_name |
| All-items-locked | ~~Medium~~ **Resolved** | Regenerate button disabled + toast |
| Multi-outfit locks | ~~Low~~ **Resolved** | Per-outfit Map instead of flat Set |
| Controller interpreting anchor | Low | NL "keep the X" already supported; frontend merge is safety net |
| LiveScreen complexity | Low | ~50 lines added, concentrated in regen callback + useMemo |

---

## What to Test

1. **Single lock**: Tap item → lock icon appears, hint text disappears
2. **Unlock**: Tap locked item → lock removed
3. **Regen with lock**: Lock 1 item, regenerate → locked item stays, others change
4. **Regen without locks**: No locks → works exactly as before (regression)
5. **Multiple locks**: Lock 2+ items → regenerate → all locked items persist
6. **Dismiss clears locks**: Dismiss → next outfit has no locks
7. **Lock all items**: Regenerate button disabled, toast shown
8. **Multi-pager**: Lock on page 1 → swipe to page 2 → swipe back → page 1 locks preserved
9. **Duplicate guard**: If backend returns locked item in new outfit → no duplicate shown
10. **Voice + text mode**: Both paths produce coherent results
11. **Grammar**: Lock 1, 2, and 3+ items → verify message formatting

---

## What NOT to Do

- Do NOT modify `generation.py` or `mira_controller.py`
- Do NOT add a new REST endpoint (use existing chat path)
- Do NOT implement voice parsing for "lock the shirt" (defer)
- Do NOT over-engineer multi-anchor backend support (frontend merge handles it)
- Do NOT use AsyncStorage for hint text (local state is sufficient)

---

## Files to Modify

| File | Change | Risk |
|------|--------|------|
| `frontend/src/components/live/OutfitCarousel.tsx` | Tap handler, lock icon, prop plumbing, hint text | Low |
| `frontend/src/screens/LiveScreen.tsx` | Lock state (per-outfit Map), merge logic, regen callback, all-items guard, grammar helper | Low |

**Reference only (no modifications):**
- `frontend/src/hooks/useLiveKit.ts` — OutfitItem type, currentOutfit flow
- `backend/api/schemas.py` — GenerateOutfitRequest.anchor shape
