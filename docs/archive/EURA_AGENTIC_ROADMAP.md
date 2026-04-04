# EURA Agentic Architecture Roadmap

**Date:** February 26, 2026
**Goal:** Transform EURA from a voice-activated tool into a true AI agent that users build a relationship with.

---

## Current State

EURA today is a **reactive voice assistant** with strong fashion capabilities:
- 20 classified intents via OpenAI text classification (no function calling)
- Deterministic handler routing (if/elif in mira_controller.py)
- Session memory that evaporates after 15 minutes
- No proactive behavior — only responds, never initiates
- Cannot chain multiple actions for compound requests

### What EURA Can DO (actual actions)
- Rate outfits (1-10 with reasoning)
- Generate outfit suggestions (3 options with scoring)
- Refine/reject/select suggestions iteratively
- Search closet for complementary items
- Check compatibility between named items
- Add items to closet from photos
- Store reference/inspiration images
- Wardrobe analytics (versatility, gaps, staples)
- List closet contents

### What's Missing
- Remove items from closet (TODO in controller)
- Get item info by name (TODO in controller)
- Search closet by item name for seeding (TODO in controller)
- Cross-session memory (preferences, events, feedback patterns)
- Proactive suggestions (weather, calendar, unused items)
- Multi-step reasoning for compound requests
- External context (weather, calendar)
- Function calling / tool use (uses deterministic routing instead)

---

## The 5-Phase Roadmap

### Phase 1: Complete the TODOs (Pre-TestFlight)
**Effort:** 2-3 days
**Impact:** Stops breaking the illusion when users try basic things

Files: `backend/controller/mira_controller.py`

1. **Closet search by name** (line 819 TODO)
   - User says "my blue jacket" → fuzzy search closet items by color + category + name
   - Use existing `get_user_items()` with filters, plus text similarity on semantic_data

2. **Closet removal** (line 2874 TODO)
   - User says "delete this" or "remove the red top" → archive/remove item
   - Confirm before deletion ("Are you sure you want to remove your red blazer?")

3. **Item info retrieval** (line 2890 TODO)
   - User says "tell me about this shirt" → return semantic data, wear count, compatible items
   - Pull from closet_db + compatibility graph for richness

### Phase 2: Persistent User Memory (Pre-TestFlight)
**Effort:** 3-4 days
**Impact:** EURA remembers you — the single biggest shift in perceived intelligence

#### Database Schema
```sql
CREATE TABLE user_memories (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    memory_type VARCHAR(50) NOT NULL,  -- 'preference', 'event', 'feedback', 'fact'
    content TEXT NOT NULL,              -- "prefers fitted silhouettes"
    source VARCHAR(50) NOT NULL,        -- 'conversation', 'fit_prompt', 'rejection_pattern', 'explicit'
    confidence FLOAT DEFAULT 1.0,       -- 0.0-1.0, decays or strengthens over time
    metadata JSONB,                     -- extra context (outfit_ids, dates, etc.)
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

CREATE INDEX idx_user_memories_user ON user_memories(user_id);
CREATE INDEX idx_user_memories_type ON user_memories(user_id, memory_type);
```

#### Memory Types
| Type | Example | Source |
|------|---------|--------|
| preference | "prefers fitted over oversized" | fit_preference prompt |
| preference | "gravitates toward earth tones" | pattern from 5+ outfits |
| preference | "avoids bold patterns" | 3+ rejections of patterned items |
| event | "job interview next Thursday" | conversation extraction |
| event | "wedding in April" | conversation extraction |
| feedback | "loved the navy blazer + white sneakers combo" | 5-star rating |
| feedback | "didn't like the orange scarf suggestion" | rejection |
| fact | "works in finance (business casual)" | conversation extraction |
| fact | "lives in NYC" | conversation extraction |

#### How It Works
1. After each conversation turn, run a lightweight extraction:
   - Did the user mention a future event? → save as 'event'
   - Did they express a preference? → save as 'preference'
   - Did they share a personal fact? → save as 'fact'
2. On outfit rejection patterns (3+ rejections of similar items), auto-generate a 'preference' memory
3. Before each LLM call, retrieve relevant memories and inject into system prompt:
   ```
   User context:
   - Prefers fitted silhouettes (learned from fit preference)
   - Has a wedding in April (mentioned Feb 25)
   - Works in finance, needs business casual (mentioned Feb 20)
   - Gravitates toward earth tones (observed from 8 saved outfits)
   ```

### Phase 3: Function Calling / Tool Use (Post-TestFlight Sprint 1)
**Effort:** 1 week
**Impact:** Biggest architectural shift — EURA decides what to do, handles compound requests naturally

#### Current Architecture (Replace)
```
User input → Intent Classifier (OpenAI text) → if/elif router → single handler
```

#### New Architecture
```
User input → GPT-4o with tools → model decides which tools to call → execute → respond
```

#### Tool Definitions
```python
EURA_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_closet",
            "description": "Search the user's wardrobe by color, category, occasion, or text description",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Natural language search query"},
                    "category": {"type": "string", "enum": ["top", "pants", "dress", "outerwear", "shoes", "accessories"]},
                    "color": {"type": "string"},
                    "occasion": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_outfit",
            "description": "Create outfit suggestions from the user's closet",
            "parameters": {
                "type": "object",
                "properties": {
                    "occasion": {"type": "string"},
                    "style": {"type": "string"},
                    "weather": {"type": "string"},
                    "must_include_items": {"type": "array", "items": {"type": "string"}},
                    "exclude_items": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["occasion"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "rate_current_outfit",
            "description": "Score and analyze the outfit the user is currently wearing (from camera)",
            "parameters": {
                "type": "object",
                "properties": {
                    "comparison_context": {"type": "string", "description": "Optional context like 'for a date' or 'compared to reference image'"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_to_closet",
            "description": "Save a clothing item to the user's wardrobe from a photo",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "enum": ["camera", "upload"]},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remove_from_closet",
            "description": "Remove a clothing item from the user's wardrobe",
            "parameters": {
                "type": "object",
                "properties": {
                    "item_description": {"type": "string", "description": "Description to identify the item"},
                    "confirmed": {"type": "boolean", "default": false},
                },
                "required": ["item_description"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_compatibility",
            "description": "Check if specific items work well together",
            "parameters": {
                "type": "object",
                "properties": {
                    "item_descriptions": {"type": "array", "items": {"type": "string"}, "minItems": 2},
                },
                "required": ["item_descriptions"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_wardrobe_insights",
            "description": "Analyze the user's wardrobe for gaps, versatility, and statistics",
            "parameters": {
                "type": "object",
                "properties": {
                    "insight_type": {"type": "string", "enum": ["gaps", "versatility", "statistics", "unused_items"]},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recall_memory",
            "description": "Recall stored preferences, events, or facts about the user",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "What to recall about the user"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_memory",
            "description": "Store a preference, event, or fact the user mentioned",
            "parameters": {
                "type": "object",
                "properties": {
                    "memory_type": {"type": "string", "enum": ["preference", "event", "fact"]},
                    "content": {"type": "string"},
                },
                "required": ["memory_type", "content"],
            },
        },
    },
]
```

#### Why This Is Better
- "Rate my outfit and suggest something better" → model calls `rate_current_outfit` then `generate_outfit`
- "What about that blue thing I wore last Tuesday?" → model calls `recall_memory` then `search_closet`
- "I have a wedding in April, start planning" → model calls `save_memory` then asks clarifying questions
- Novel requests don't fall into `unclear` — the model reasons about which tools apply

### Phase 4: Proactive Suggestion Engine (Post-TestFlight Sprint 2)
**Effort:** 1 week
**Impact:** EURA initiates — feels like a real stylist who knows your life

#### Trigger Events
| Trigger | EURA Action |
|---------|-------------|
| New item added to closet | "I found 3 great outfits with your new blazer — want to see?" |
| Weather change (next day) | "It's going to rain tomorrow — here's an outfit that works" |
| Item unused for 60+ days | "You haven't worn your green jacket in 2 months — let me style something around it" |
| Upcoming saved event | "Your wedding is in 2 weeks — want to finalize your outfit?" |
| Pattern detected | "You've been loving earth tones lately — have you considered a rust-colored accessory?" |
| Closet gap detected | "You have great tops but limited bottoms — want to check Mart for options?" |

#### Implementation
- Background scheduler runs daily (or on-event)
- Generates notification payload: `{type, title, body, action_data}`
- Sends via push notification (expo-notifications) or surfaces in-app
- Tapping opens LiveKit session with pre-loaded context

### Phase 5: External Context (Post-TestFlight Sprint 2)
**Effort:** 2-3 days
**Impact:** EURA is aware of your world, not just your closet

1. **Weather API** (OpenWeatherMap, free tier)
   - User location (from onboarding or device)
   - Current + forecast weather
   - Inject into outfit generation context

2. **Calendar Integration** (optional, iOS EventKit)
   - Read upcoming events
   - "You have a board meeting at 2pm — want a professional outfit?"
   - Requires iOS permission, good for post-TestFlight

---

## Architecture Comparison

### Before (Current)
```
User speaks
  → Deepgram STT
  → Intent Classifier (OpenAI text, temperature 0.2)
  → if intent == "generate_outfit": _handle_outfit_generation()
     elif intent == "rate_outfit": _handle_outfit_rating()
     elif intent == "unclear": _handle_fallback()
     ...
  → Format response
  → OpenAI TTS
  → Speak
```

### After (Agentic)
```
User speaks
  → Deepgram STT
  → GPT-4o with tools + user memories + session context
  → Model decides: [search_closet, then generate_outfit, then save_memory]
  → Execute tools in sequence, feed results back to model
  → Model synthesizes natural response from tool results
  → OpenAI TTS
  → Speak
```

Key differences:
- Model decides the action plan, not hardcoded routing
- Can chain multiple tools for compound requests
- Memory is a first-class tool (recall + save)
- Novel requests handled naturally instead of falling back
- Same underlying fashion logic (scoring, compatibility, generation) — just better orchestration

---

## Timeline

| Phase | When | Dependencies |
|-------|------|-------------|
| Phase 1 (TODOs) | Week 1 (pre-TestFlight) | None |
| Phase 2 (Memory) | Week 2 (pre-TestFlight) | Migration script |
| Phase 3 (Tool Use) | Post-TestFlight Sprint 1 | Phases 1-2 |
| Phase 4 (Proactive) | Post-TestFlight Sprint 2 | Phases 2-3 + push notifications |
| Phase 5 (External) | Post-TestFlight Sprint 2 | Phase 3 + weather API key |

---

*This roadmap builds on the existing MiraController architecture. No model training required — the same GPT-4o model becomes dramatically more capable through better tooling, memory, and orchestration.*
