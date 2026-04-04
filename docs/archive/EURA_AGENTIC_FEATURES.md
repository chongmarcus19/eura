# Eura Agentic Features Roadmap
<!-- Created: 2026-03-05 -->

## Vision
Eura should feel like a real stylist who listens, remembers, and proactively helps.
These features transform Eura from a reactive Q&A bot into a collaborative partner.

---

## Feature 1: Event-Aware Proactive Suggestions

**Status:** In Progress (memory extraction done, proactive hook needed)

**User stories:**
- "I have a football game next Saturday" -> Eura remembers + asks "Want me to put together some outfit options for that?"
- "I'm traveling to the Caribbean March 10-25" -> Eura offers to plan outfits for the trip
- "Job interview next Tuesday" -> Eura proactively suggests professional outfits

**What exists:**
- `user_memories` table stores events with `event_date` in metadata (auto-expires after date passes)
- `_extract_memories()` in MiraController detects events from conversation via GPT-4o-mini
- Memory context block injects upcoming events into every LLM system prompt
- `scheduled_outfits` table, model, and API routes exist for calendar attachment

**What's needed:**
- [ ] After saving an event memory, detect it in the controller response and prompt user: "Want me to make some outfits for that?"
- [ ] If user says yes, generate 2-3 outfit options for the event context
- [ ] Offer to schedule chosen outfit(s) to the event date(s)
- [ ] For date ranges (trips), offer to plan multiple day outfits
- [ ] System prompt instruction telling Eura to reference upcoming events when relevant

**Architecture:**
```
User: "I have a wedding June 15th"
  -> _extract_memories() saves event memory
  -> Eura's system prompt already has the event context
  -> Eura response includes proactive offer (driven by system prompt instruction)
  -> User: "Yes, make me some outfits"
  -> generate_outfit called with occasion="wedding" context
  -> User picks favorite -> schedule_outfit(date=June 15)
```

---

## Feature 2: Iterative Outfit Building ("Build With Me")

**Status:** Partially exists (reject_item + refine_outfit work), needs enhancement

**User stories:**
- "I don't like that blue shirt - can you replace it with a red shirt?" -> Eura swaps just that item
- "I don't like the red - bring back the blue shirt" -> Undo to previous version
- "Can we try another shade of blue?" -> Keep the item category, vary the specific piece
- "Make the whole thing more casual" -> Adjust formality while keeping anchor items
- "I love the pants but change everything else" -> Lock specific items, regenerate rest

**What exists:**
- `_handle_reject_item()` — detects rejected category, marks item excluded, regenerates
- `_handle_refine_outfit()` — adjusts formality, excludes rejected items, regenerates
- `_handle_select_previous()` — go back to earlier suggestion
- `generation_history` in SessionState — stores up to 5 outfit versions with params
- `reject_current_outfit()` / `get_rejected_item_ids()` — track what's been excluded

**What's needed:**
- [ ] **Specific item swap by color/attribute**: "replace the blue shirt with a red one" should search closet for red tops specifically, not just regenerate. Currently `reject_item` regenerates the whole outfit minus the rejected item.
- [ ] **Undo/redo with verbal commands**: "bring back the blue shirt" should restore a specific item from generation_history. Currently `select_previous` restores entire outfits by index, not individual items.
- [ ] **Item locking**: "keep the pants, change everything else" should mark items as locked/anchored during regeneration. The `seed_items` parameter in `create_outfit` partially supports this.
- [ ] **Variation within category**: "try another shade of blue" should search for similar items (same category, similar color family). Could use FashionCLIP text embedding similarity.
- [ ] **Conversational state awareness**: Eura should acknowledge what changed: "I swapped the blue Oxford for your red flannel — how's this look?"

**Architecture:**
```
SessionState additions:
  - locked_items: List[str]        # Item IDs user wants to keep
  - item_swap_history: List[Dict]  # Per-item change log for undo

Controller flow:
  User: "replace the blue shirt with red"
  -> intent: reject_item (with color_hint="red", category="top")
  -> find items in closet matching (category=top, color~red)
  -> regenerate outfit with locked_items + new candidate
  -> store swap in item_swap_history for undo

  User: "bring back the blue"
  -> intent: undo_item_swap (or select_previous with item context)
  -> look up item_swap_history, find last swap for "top"
  -> restore previous item, regenerate compatibility check
```

---

## Feature 3: Multi-Outfit Generation

**Status:** Not started (infrastructure exists, orchestration needed)

**User stories:**
- "Make me 3 options for the interview" -> Eura generates 3 distinct outfits
- "Give me outfits for each day of my trip" -> Eura plans a multi-day wardrobe
- "Show me a casual and a dressy option" -> Eura generates with different formality targets

**What exists:**
- `create_outfit()` generates a single outfit per call
- `excluded_item_ids` parameter prevents reusing items across calls
- `generation_history` tracks multiple outfits in a session

**What's needed:**
- [ ] **Batch generation endpoint**: Call `create_outfit` N times with progressive exclusions so outfits don't repeat items
- [ ] **Variation parameters**: Generate with different formality levels, color palettes, or anchor items
- [ ] **Trip planning mode**: Given date range + destination, generate weather-appropriate outfits that minimize packing (reuse versatile items across outfits)
- [ ] **Presentation format**: Return all outfits together with comparison labels ("Option A: Smart casual", "Option B: Elevated")

**Architecture:**
```
async def _generate_multiple_outfits(
    prompt: str,
    count: int = 3,
    variation: str = "diverse",  # diverse | formality_range | color_range
    shared_items_ok: bool = False,  # True for trip planning
) -> List[Dict]:
    excluded = set()
    outfits = []
    for i in range(count):
        outfit = create_outfit(
            user_id, prompt,
            excluded_item_ids=list(excluded) if not shared_items_ok else None,
            ...
        )
        outfits.append(outfit)
        excluded.update(item['item_id'] for item in outfit['items'])
    return outfits
```

---

## Feature 4: Calendar Integration (Outfit Planning)

**Status:** DB + API exist, conversational integration needed

**User stories:**
- Eura generates outfit for event -> user says "save that for Saturday" -> outfit scheduled
- User opens calendar view -> sees outfits planned for each day
- "What am I wearing on Friday?" -> Eura checks scheduled_outfits
- "I changed my mind about Friday's outfit" -> Eura helps swap or regenerate

**What exists:**
- `scheduled_outfits` table with date, occasion, notes
- `ScheduledOutfitModel` with schedule/get/delete methods
- API: `POST /outfits/schedule`, `GET /outfits/scheduled`, `DELETE /outfits/schedule/{id}`
- Frontend: Unknown status (needs investigation)

**What's needed:**
- [ ] **Conversational scheduling**: After outfit generation, if event context exists, Eura offers "Want me to save this for [date]?"
- [ ] **Calendar query intent**: "What am I wearing Friday?" -> new intent that checks scheduled_outfits
- [ ] **Reschedule/swap**: "Change Friday's outfit" -> load scheduled outfit, enter editing flow
- [ ] **System prompt calendar awareness**: Include upcoming scheduled outfits in context so Eura avoids suggesting the same outfit for adjacent days

---

## Implementation Priority

### Phase 1: Proactive Event Detection (builds on memory system just shipped)
1. Add system prompt instruction for event-aware responses
2. Wire event memory detection to proactive outfit offer
3. Connect generated outfits to calendar scheduling

### Phase 2: Enhanced Outfit Building
1. Specific item swap by color/attribute (closet search)
2. Item locking during regeneration
3. Per-item undo history
4. Variation within category (FashionCLIP similarity)

### Phase 3: Multi-Outfit & Trip Planning
1. Batch generation with exclusions
2. Trip planning mode (date range + packing optimization)
3. Calendar view of planned outfits

---

## Dependencies
- User memory system (DONE - migration 012, UserMemoryModel, extraction hook)
- Outfit generation (DONE - create_outfit, _handle_outfit_generation)
- Calendar storage (DONE - scheduled_outfits, ScheduledOutfitModel)
- Intent classification (DONE - generate_outfit, refine_outfit, reject_item)
- FashionCLIP search (DONE - generate_text_embedding, vector similarity)
