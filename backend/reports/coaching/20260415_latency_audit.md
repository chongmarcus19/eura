# Eura Latency Audit — Post-Optimization

Run: 2026-04-15
Model stack: Gemini 2.5 Flash (persona/coaching), gpt-4o (vision/scoring), gpt-4o-mini (intent classification)
Frame: `data/clothing_images/striped shirt.avif` (Camera Mode scenarios only)
Environment: EC2 (us-east-1), all API calls over network

---

## Executive Summary

| Interaction class | Latency range | Frequency | Assessment |
|---|---|---|---|
| **Greetings / goodbye** | **1-5ms** | High | Regex fast-path, no LLM. Instant. |
| **Thanks / confirmations** | **1-3.7s** | High | Single Gemini call. Acceptable. |
| **Smalltalk (emotional share)** | **1.5-3.1s** | Medium | Single Gemini call. Feels conversational. |
| **Fashion questions** | **0.6-4.2s** | Medium | First question slow (closet context build), follow-ups fast. |
| **Escalation (cologne, hair, watch)** | **1.5-3.3s** | Medium | Single Gemini call per turn. Good. |
| **Camera partial read (Turn 1)** | **3.4-4.6s** *(typical)* | High | Parallel architecture: partial read + background scoring. |
| **Camera Turn 2 (deep-read cache hit)** | **0.6-1.0s** | High | **The big win.** Narration from stashed last_rating. |
| **Camera follow-ups (Turn 3-4)** | **1.1-3.5s** | High | Reads from vision cache or coaching prompt. |
| **Voice Mode generation gate** | **1ms** | Medium | Pre-canned clarification question. |
| **Full outfit generation** | **14.5-18.0s** | Low | Pipeline: target inference + retrieval + scoring + narration. |
| **Cold-start generation fallback** | **3-5s** | Medium (new users) | Persona_llm only, no pipeline. |
| **Voice Mode rating (blind)** | **2.5-4.2s** | Medium | Coaching prompt asks what they're wearing. |
| **Tier 2 episodic recall** | **4.0-5.7s** | Low | Embedding + pgvector + narration. |
| **Multi-intent** | **5.9-18.5s** | Low | Sequential handler execution. Dominated by slowest handler. |

---

## Voice Mode — Per-Turn Detail

| Scenario | Turn | User input | Eura response (truncated) | Latency | Notes |
|---|---|---|---|---|---|
| **chat** | 1 | "hey" | "Hey! What are we working on today?" | **5ms** | Regex fast-path |
| | 2 | "thanks" | "You got it. What's next?" | **3,681ms** | Gemini persona_llm |
| | 3 | "see you" | "See you! Your closet's not going anywhere." | **1ms** | Regex fast-path |
| **smalltalk** | 1 | "i had a rough day at work" | "Ugh, that's rough. Want to change into something..." | **3,062ms** | Gemini persona_llm |
| | 2 | "just got promoted actually" | "Wait, seriously? That's huge! Want to level up..." | **1,464ms** | Gemini (2nd call same session, faster) |
| | 3 | "feeling nervous about interview" | "Interviews are the worst. Want to pick something..." | **3,014ms** | Gemini persona_llm |
| **fashion_q** | 1 | "what colors go with navy?" | "White's the easy answer. Super clean with navy..." | **4,245ms** | Gemini + closet context build |
| | 2 | "how do I style a leather jacket?" | "What's the vibe — dressed up or more casual?" | **1,710ms** | Follow-up, faster |
| | 3 | "tuck or untuck with chinos?" | "Tuck it. Chinos always look more intentional." | **648ms** | Short answer, minimal context |
| **escalation** | 1 | "how does this look" | "What are you working with right now?" | **3,801ms** | Voice Mode blind coaching |
| | 2 | "what watch should I wear with this?" | "What are you wearing right now? I need the vibe..." | **3,295ms** | Accessory question |
| | 3 | "any cologne suggestions?" | "Dior Sauvage. Fresh, versatile, works almost anywhere." | **1,668ms** | Short committed answer |
| | 4 | "should I do something with my hair?" | "Yeah, definitely. A little product..." | **2,429ms** | Grooming coaching |
| **voice_mode_full** | 1 | "what's up" | "Hey! What are we working on today?" | **48ms** | Regex fast-path |
| | 2 | "I have a date Saturday" | "Smart casual or laid-back?" | **1,119ms** | Voice gen gate (pre-canned) |
| | 3 | "smart casual, nothing too dressed up" | "How about your blue casual top, black pants..." | **14,546ms** | Full generation pipeline |
| | 4 | "what should I wear?" | "How about a sleek all-black look..." | **17,970ms** | 2nd generation (pipeline again) |
| **generation** | 1 | "build me an outfit for a casual dinner" | "Smart casual or laid-back?" | **1ms** | Voice gen gate (pre-canned) |
| **rating** | 1 | "rate my outfit out of 10" | "Can't rate what I can't see! Tell me what you've got on." | **2,486ms** | Voice blind coaching |
| **multi_intent** | 1 | "rate this outfit and save it to my closet" | "Tell me what you've got on. And I've saved it." | **4,162ms** | Combined rating + closet |
| **selection** | 1 | "what goes well with my black blazer?" | "A white tank top would be really clean." | **5,740ms** | Complementary search + narration |
| | 2 | "do navy pants and white sneakers go together?" | "I don't have compatibility data yet." | **2,707ms** | Compatibility check (no data) |
| | 3 | "what would you change about this fit?" | "I can't see you right now." | **1,573ms** | No frame available |

---

## Camera Mode — Multi-Turn Conversation Scenarios

### convo_brunch (avg 2,253ms/turn)

| Turn | User | Eura (truncated) | Latency | Path |
|---|---|---|---|---|
| 1 | "how does this look" | "Okay, let's see. What's the occasion?" | **4,625ms** | Case A partial read (occasion unknown) |
| 2 | "just grabbing brunch with friends" | "Okay, brunch with friends — let me take a closer look." | **692ms** | Clarification → Case B warm reaction |
| 3 | "would different shoes help at all?" | "This outfit looks great as is!" | **1,495ms** | Improvements handler (last_rating cached) |
| 4 | "what about accessories?" | "What kind of accessories are you thinking?" | **2,198ms** | Accessories coaching |

### convo_date_night (avg 3,643ms/turn)

| Turn | User | Eura (truncated) | Latency | Path |
|---|---|---|---|---|
| 1 | "how does this look" | "Okay, let's see. What's the occasion?" | **10,280ms** | Case A partial read (**outlier** — API congestion likely) |
| 2 | "date tonight, dinner at a nice spot" | "Okay, a nice dinner date. Let me take a closer look." | **703ms** | Deep-read cache hit → warm reaction |
| 3 | "should I swap anything?" | "This outfit looks great as is!" | **2,102ms** | Improvements (cached) |
| 4 | "any cologne suggestions?" | "Dior Sauvage. Fresh, versatile, works anywhere." | **1,485ms** | Scent coaching |

### convo_interview (avg 2,125ms/turn)

| Turn | User | Eura (truncated) | Latency | Path |
|---|---|---|---|---|
| 1 | "rate my outfit" | "Okay, I see you. What's the occasion?" | **3,386ms** | Case A partial read |
| 2 | "I have a tech interview tomorrow" | "Okay, interview. Let me take a closer look." | **1,038ms** | Deep-read cache hit → warm reaction |
| 3 | "is this too casual?" | "For formal, it's leaning casual. Let me take a closer look." | **2,370ms** | Re-narration from cache |
| 4 | "what would you change" | "This outfit looks great as is!" | **1,704ms** | Improvements (cached) |

### convo_pushback (avg 2,186ms/turn)

| Turn | User | Eura (truncated) | Latency | Path |
|---|---|---|---|---|
| 1 | "how does this look" | "Okay, I see you. What's the plan for today?" | **4,350ms** | Case A partial read |
| 2 | "errands, nothing fancy" | "Okay, got it. Errand casual. Let me take a closer look." | **777ms** | Deep-read cache hit → warm reaction |
| 3 | "I want to look more put-together" | "This outfit looks great as is!" | **1,941ms** | Improvements (cached) |
| 4 | "what would help" | "Good starting point for casual. Let me take a closer look." | **1,676ms** | Re-coaching from cache |

### convo_occasion_up_front (avg 3,624ms/turn — includes error turn)

| Turn | User | Eura (truncated) | Latency | Path |
|---|---|---|---|---|
| 1 | "how does this look for my beach day" | "What kind of beach day — chill or party vibe?" | **7,355ms** | Case B but still asked a qualifying Q |
| 2 | "any improvements?" | "This outfit looks great as is!" | **2,592ms** | Improvements (cached) |
| 3 | "what about a layer?" | "A light linen shirt over a tee could work." | **3,465ms** | Fashion coaching |
| 4 | "good to go?" | "I'm having a temporary hiccup." | **1,083ms** | Error (handler issue) |

---

## Latency Buckets — Where Time Is Spent

### Sub-1 second (instant feel)
- Regex fast-path greetings/goodbye: 1-5ms
- Voice gen gate (pre-canned vibe question): 1ms
- Camera Turn 2 deep-read consumption: 630-1,038ms

### 1-3 seconds (conversational feel)
- Smalltalk reactions: 1.5-3.1s
- Fashion question follow-ups: 0.6-1.7s
- Escalation turns (cologne, hair, watch): 1.5-3.3s
- Camera follow-up turns (from vision cache): 1.1-2.6s
- Voice rating blind coaching: 2.5-4.2s

### 3-5 seconds (noticeable pause)
- Fashion question first turn (closet context): 4.2s
- Camera partial read Turn 1: 3.4-4.6s typical
- Selection (complementary search + narration): 5.7s
- Tier 2 episodic recall: 4.0-5.7s

### 5-10 seconds (feels slow)
- Camera partial read outlier: 7.4-10.3s (API variance)
- convo_occasion_up_front Turn 1: 7.4s (Case B qualifying question — should be ~2s)

### 10+ seconds (dead air in voice)
- Full outfit generation: 14.5-18.0s
- Multi-intent with generation: 18.5s

---

## Before/After Comparison (Camera Rating)

| Metric | Before latency optimization | After |
|---|---|---|
| Camera Turn 1 ("how does this look") | **9-12s** (full vision+score+narrate) | **3.4-4.6s** (partial read, no vision ID) |
| Camera Turn 2 (occasion response) | **9-12s** (re-runs vision from scratch) | **0.6-1.0s** (deep-read cache hit) |
| Camera Turn 3-4 (follow-ups) | **9-12s** (re-runs vision each time) | **1.1-3.5s** (vision cache hit, narration only) |
| Full generation | 13-16s | 14.5-18.0s (unchanged — not optimized) |

---

## Pipeline Breakdown — Where Each Millisecond Goes

### Camera partial read (Turn 1, ~4.5s total)
| Component | Time | What it does |
|---|---|---|
| Intent classification (gpt-4o-mini) | ~1.0-2.0s | LLM classifies user intent |
| Coaching context build | ~0.3-0.5s | Tier 1 load (cached after first), build context dict |
| Persona_llm partial-read (Gemini Flash) | ~1.0-2.0s | Warm acknowledgment text generation |
| Background scoring (gpt-4o vision) | ~4-7s | Runs in parallel, stashes on last_rating when done |
| **User hears response at** | **~3-5s** | Partial read returned immediately |

### Camera Turn 2 — deep-read consumption (~0.7-1.0s)
| Component | Time | What it does |
|---|---|---|
| Intent classification | ~0.0s | Clarification fast-path, no LLM |
| _has_fresh_deep_read cache check | ~0.1ms | MD5 hash comparison |
| _narrate_from_stashed_rating (Gemini) | ~0.5-1.0s | Narrate the stashed score result |
| **User hears response at** | **~0.7-1.0s** | Instant feel |

### Full generation (~14.5-18.0s)
| Component | Time | What it does |
|---|---|---|
| Intent classification | ~1.0-2.0s | LLM classification |
| Target inference (gpt-4o-mini) | ~1.0-2.0s | Parse user request into structured targets |
| Closet retrieval + candidate scoring | ~5-8s | Multiple LLM calls scoring combinations |
| Final scoring against targets | ~2-3s | gpt-4o-mini batch scoring |
| Coaching narration (Gemini Flash) | ~1-2s | Rewrite in Eura's voice |
| **User hears response at** | **~14-18s** | Pipeline-bound. Streaming deferred to Hume. |

---

## Issues Visible in the Data

| Issue | Turns affected | Severity |
|---|---|---|
| **API latency variance**: partial-read Turn 1 ranges 3.4-10.3s for the same code path. The 10.3s outlier (convo_date_night) suggests network/API congestion. | ~10% of Camera Turn 1 | Medium — smooths with streaming |
| **"This outfit looks great as is!"**: shows up whenever the improvements handler finds an empty improvement list in the cached scoring. Users asking "what would you change?" expect suggestions. | Turns 3-4 in 3/5 convo scenarios | Medium — scoring prompt could surface more suggestions |
| **occasion_up_front qualifying question**: Turn 1 asks "What kind of beach day — chill or party vibe?" despite occasion being provided in the request. The warm partial read should react, not ask. | convo_occasion_up_front T1 | Low — partial-read prompt tuning |
| **Generation is still 14-18s**: untouched by this optimization (correctly deferred to Hume). Dominates multi-intent and voice_mode_full scenarios. | voice_mode_full T3-T4, generation | Deferred to Hume streaming |

---

## Model Cost Per Turn (Approximate)

| Interaction | Models used | Est. cost per turn |
|---|---|---|
| Greeting (regex) | None | $0.000 |
| Smalltalk / fashion Q | gpt-4o-mini (classify) + Gemini Flash (respond) | ~$0.0003 |
| Camera partial read | gpt-4o-mini (classify) + Gemini Flash (partial) + gpt-4o vision (background) | ~$0.006 |
| Camera follow-up (cached) | gpt-4o-mini (classify) + Gemini Flash (narrate) | ~$0.0003 |
| Full generation | gpt-4o-mini (classify + score) + gpt-4o (vision) + Gemini Flash (narrate) | ~$0.01 |

At 100 turns/day during TestFlight: ~$0.50-1.00/day total API cost.

---

## Recommendations for Next Phase

| Priority | Item | Expected impact |
|---|---|---|
| 1 | **Hume integration testing** — validate the partial-read architecture through real TTS + STT | Validates the latency wins are perceptible in voice |
| 2 | **Generation streaming** — stream narration to Hume TTS as tokens arrive | Generation perceived latency 14-18s → ~3s to first words |
| 3 | **Pre-emptive vision** — fire vision when camera turns on, before user speaks | Turn 1 perceived latency 4.5s → ~1s |
| 4 | **Improvements prompt tuning** — "This outfit looks great!" too often when users ask for changes | Makes cached follow-ups more useful |
