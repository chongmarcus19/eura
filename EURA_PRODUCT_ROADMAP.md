# Eura Product Roadmap — TestFlight v1

**Status:** Planning. Coordination doc, not an implementation plan.
**Audit source:** [EURA_PRODUCT_EVOLUTION_AUDIT.md](EURA_PRODUCT_EVOLUTION_AUDIT.md)
**Plan context:** [docs/plans/EURA_MASTER_PLAN.md](docs/plans/EURA_MASTER_PLAN.md), [docs/plans/EURA_CLAUDE_CODE_PLAN.md](docs/plans/EURA_CLAUDE_CODE_PLAN.md), [docs/plans/FASHION_REASONING_ARCHITECTURE.md](docs/plans/FASHION_REASONING_ARCHITECTURE.md)
**File risk rules:** [backend/CLAUDE.md](backend/CLAUDE.md)

---

## Product Decisions (Resolved)

1. **Taste identity elicitation — hybrid, conversational.** Onboarding screens capture baseline (color, aesthetic, Pinterest); first voice session with Eura is a short consultation where Eura asks 2–3 natural questions about how the user likes to feel in clothes and where they want to push. The three-register structure (practical / aspirational / emotional) is Eura's *internal* synthesis at session end, not the user's assignment. `user_phrasing` captures their actual language; `synthesized_anchor` is a one-sentence natural summary Eura references in coaching. No quiz phrasing, no fixed word count.
2. **Coaching callbacks — three registers, implicit by default.** Eura coaches against the taste identity using three registers: **implicit anchoring** (default, ~80% of interactions — the identity is her internal compass, never spoken aloud), **soft reference** for significant conflicts (*"we talked about you wanting to look more intentional — this doesn't get there yet"* — "we" language, no direct quotes), and **explicit callback** reserved for strong alignment or major contradictions (uses the user's own phrasing from `user_phrasing`, not the internal register labels). Eura never recites the three words as a list or reads back the synthesized identity. `user_phrasing` is the primary reference source.
3. **Fashion knowledge v0 — founder-authored, Claude-Desktop-reviewed.** Content: fashion news/trends, principles, color theory, popular brands, emerging brands. Engineering scoped separately from authoring.
4. **Weather nudge ships first.** Tomorrow.io already wired; works day one for every user. Life-event nudges follow.
5. **Camera mode ships pre-TestFlight.** Passive closet building is core to the pitch — users don't want to photograph 80 items before getting value. N8 passive layers wire pre-launch. This pulls P2A (collage) and camera-signal wiring into the pre-TestFlight scope.

---

## Pre-Requisite Bug Fixes

These block validation of anything downstream. Must clear before or during Phase A.

| Bug | Severity | Owner | Status |
|---|---|---|---|
| Session ID propagation (CLM requests show `session: None`) | P0 | Wahab | Open |
| WebSocket thrashing — sidecar reconnects 5+/min, wipes FSM | P0 | Wahab | Open |
| Dual `SessionManager` (api/routes/hume.py + standalone hume/sidecar.py) — must unify before sidecar visual delivery | P0 | Wahab | Resolved — standalone `hume/` deleted; `api/routes/hume.py` is the sole implementation |
| Hume greeting intercept — "Speak your greeting…" routed through intent classifier (1.4s waste) | P1 | Wahab | Open |
| Emotion-metadata stripping — verify strip happens before coaching prompt, not just classifier | P1 | Wahab | Open |
| `celebrity_style` handler — stub returns fallback in 0.2ms; needs SerpAPI + Gemini + coaching narration | P1 | Marcus | Open |
| Brand misroute — *"I really like Uniqlo"* routes to `celebrity_style`; add `brand_preference` intent or widen `general_chat` | P2 | Marcus | Open |

Full handoff detail: [coaching_bugs_handoff.md](../../.claude/projects/-home-ubuntu/memory/coaching_bugs_handoff.md).

---

## Phase A — Foundation (Week 1)

### P3: Phrasing Discipline
Prompt edits: `wardrobe_awareness` split (confirmed → assertive, conversational → hedged, unknown → suggestion), `generation_no_closet` discipline, new `taste_identity` section (three coaching registers — implicit anchoring as default, soft reference for significant conflicts, explicit callback reserved for strong alignment or major contradictions), `USING ONBOARDING SIGNALS` carve-out, cold-start `user_msg` cleanup, fallback string softening, preserve `source` tag in Tier 1 wardrobe load. Eura never recites the three-register labels (`practical`/`aspirational`/`emotional`) — those are internal only. `user_phrasing` is the primary source for direct references; `synthesized_anchor` is what Eura surfaces when she coaches against the identity. (Supersedes the original `taste_anchor` name.)
**Key files:** [backend/prompts/eura_coaching_system.py](backend/prompts/eura_coaching_system.py), [backend/controller/handlers/generation_handlers.py](backend/controller/handlers/generation_handlers.py), [backend/services/memory/session_memory.py:95](backend/services/memory/session_memory.py#L95).
**Effort:** ~0.5 day, ~30 lines across 2–3 files. Risk: low.

### P1: Taste Identity Framework
Migration 032 adds `users.taste_identity` JSONB: `user_phrasing[]` (primary — user's actual sentences), `synthesized_anchor` (one natural sentence Eura references in coaching), plus internal-only register labels (`practical`, `aspirational`, `emotional`), `set_at_session`, `confidence`. The three-register structure is Eura's internal synthesis, not something the user produces. New `_extract_taste_identity()` synthesizes at end of sessions 1–3. New `taste_identity` prompt section surfaces only `synthesized_anchor` + `user_phrasing` to Eura (never the register labels). First-session voice consultation flow — conversational elicitation driven by FSM state, not frontend. Tier 1 memory load includes `taste_identity`.
**First-session trigger:** `distilled_sessions count = 0 AND taste_identity IS NULL` → FSM enters a consultation sub-state at session start; Eura asks 2–3 natural questions (*"when you feel really good in what you're wearing, what's the outfit?"*, *"what do you want people to think when you walk in?"*, *"is there a look or person whose style you admire?"*) — never a word-count quiz. If the user declines or pivots to a task ("help me pick an outfit"), the consultation yields silently and `_extract_taste_identity()` synthesizes from behavioral signals across sessions 1–3 as the fallback path. Behavioral synthesis is the expected-to-fire path — consultation is a bonus signal.
**Key files:** `backend/migrations/032_taste_identity.sql` (new), [backend/controller/taste_context.py](backend/controller/taste_context.py), [backend/services/storage/closet_db.py](backend/services/storage/closet_db.py), [backend/services/memory/session_memory.py](backend/services/memory/session_memory.py), [backend/prompts/eura_coaching_system.py](backend/prompts/eura_coaching_system.py), [backend/controller/fsm_session.py](backend/controller/fsm_session.py) (first-session flow gate).
**Effort:** 2–3 days. Risk: low (additive).

---

## Phase B — Visual Output + Camera Signal (Week 2)

### P2B: Cold-Start Mart Card
Parse `_coach_generate_without_closet()` output into structured slots (JSON mode on the existing LLM call), query [backend/services/mart/search_service.py](backend/services/mart/search_service.py) for product matches per slot, return `data: {items: [{category, name, image_url, product_url, source: "mart"}]}`. Push through sidecar as `outfit_item` messages with `source: "mart"` chip. Frontend renders non-tappable reference tiles in `OutfitCarousel`.
**Latency model — fire-and-forget.** SerpAPI is 1–3s per slot; serial queries across 3–4 slots would add 3–12s to voice response. The voice response MUST NOT block on product search. Flow: coaching LLM returns structured outfit + spoken narration → TTS stream starts immediately → Mart queries fan out in parallel in a background task → cards arrive as async sidecar messages after voice completes. 6s total batch timeout; render partial cards; drop failed slots silently.
**Key files:** [backend/controller/handlers/generation_handlers.py](backend/controller/handlers/generation_handlers.py), [backend/services/mart/search_service.py](backend/services/mart/search_service.py), [api/routes/hume.py](backend/api/routes/hume.py), [frontend/src/components/live/OutfitCarousel.tsx](frontend/src/components/live/OutfitCarousel.tsx).
**Effort:** 2–3 days. Risk: low.

### Celebrity Image Grid
Implement `celebrity_style` handler fully (see bug fix). SerpAPI Google Images search for 2–3 reference looks, push through sidecar as new `mood_card` message (simple: name + 2–3 image URLs + coaching narration). No N6 product library, no FashionCLIP. Same fire-and-forget pattern as P2B — voice narration unblocked, images follow.
**Key files:** [backend/controller/handlers/chat_handlers.py](backend/controller/handlers/chat_handlers.py), [backend/services/research/research_service.py](backend/services/research/research_service.py), [api/routes/hume.py](backend/api/routes/hume.py), new `MoodCard.tsx` component.
**Effort:** 1–2 days. Risk: low (image-rights: link to source, don't embed permanently).

### Camera Signal Wiring (pulled forward from Phase D)
End-to-end camera-on/off signal: frontend permission flow → `camera_state` sidecar inbound message → [backend/controller/fsm_session.py](backend/controller/fsm_session.py) `camera_active` flag → coaching prompt `voice_mode` section already gated on this. Pre-emptive vision trigger on camera-on (already built) fires from the sidecar handler. This lives in Week 2 because it is mostly sidecar work parallelizable with Mart/celebrity LLM work, and because Decision #5 (camera pre-TestFlight) leaves zero slack if signal wiring waits until W3–4.
**Key files:** [api/routes/hume.py](backend/api/routes/hume.py), [frontend/src/hooks/useEuraSidecar.ts](frontend/src/hooks/useEuraSidecar.ts), [backend/controller/fsm_session.py](backend/controller/fsm_session.py).
**Effort:** 1–1.5 days. Risk: medium — **hard-blocked on dual SessionManager bug fix (pre-req table).**

---

## Phase C — Fashion Knowledge (Week 3)

### P5: Engineering
New `backend/prompts/fashion_reasoning.py` — Python dict by key (principles, clusters, seasonal, occasion). Loader selects subset by `aesthetic_fingerprint` + detected occasion. Inject into `build_coaching_prompt()` as new `fashion_knowledge` conditional section. Keyword routing — no RAG at v0 corpus size. Optionally, expand [backend/methods/generation/vibes.py](backend/methods/generation/vibes.py) binary incompatibility pairs into positive aesthetic vocabulary entries.
**Key files:** `backend/prompts/fashion_reasoning.py` (new), [backend/prompts/eura_coaching_system.py](backend/prompts/eura_coaching_system.py), [backend/methods/generation/vibes.py](backend/methods/generation/vibes.py).
**Effort:** 1–2 days engineering. Risk: low.

### P5: Content
Founder authors: 10 style principles (2-sentence definition + right/wrong example), 8 aesthetic clusters (brand vocabulary + key pieces + palette + silhouette + 2–3 references each), 1 season of observations (4 calendar + 4 color), 6–8 occasion vocabularies. Each cluster key matches `aesthetic_fingerprint.broad_category + flavor` or Pinterest `aesthetic_references`. Claude Desktop editorial review before merge.
**Owner:** Founder.
**Effort:** 3–5 days content. Can overlap with engineering.

---

## Phase D — Passive Closet & Collage (Week 3–4, parallel with Phase C)

Camera *signal* wiring ships in Phase B (Week 2). Phase D is the passive-learning layers on top of that signal.

### N8 Passive Learning (Layers 1–2 only; Layer 3 deferred to post-TestFlight)
**Layer 1 — Silent recognition during camera-on.** CV pipeline already built. Wire binary `0x01` frame handler to match detected garments against closet via pgvector image_embedding; on miss, write a `conversational_entries` row with `source: "camera"` + attributes.
**Layer 2 — Natural mention during WAITING state.** FSM-aware prompt addendum: when `waiting_state AND unrecognized_item_queue > 0`, surface one item naturally (*"haven't seen that jacket before — want me to remember it?"*). One mention per waiting period; do not batch.
**Layer 3 (deferred post-TestFlight):** dedicated scan mode on explicit request. Manual upload in [ClosetScreen.tsx](frontend/src/screens/ClosetScreen.tsx) covers this gap for TestFlight.
**Key files:** [api/routes/hume.py](backend/api/routes/hume.py) (`BINARY_CAMERA_FRAME` handler exists; `BINARY_ADD_TO_CLOSET` stub needs implementation), [backend/services/memory/conversational_entry_service.py](backend/services/memory/conversational_entry_service.py), [backend/controller/fsm_session.py](backend/controller/fsm_session.py) (WAITING-state prompt logic), [backend/services/computer_vision/](backend/services/computer_vision/) (existing CV pipeline).
**Effort:** 4–6 days. Risk: medium (CV accuracy thresholds + UX of Layer 2 mention timing).

### P2A: Collage in Sidecar
Wire existing [backend/services/visualization/collage.py](backend/services/visualization/collage.py) into `push_outfit()`. After `outfit_item` messages, generate 900×1200 PNG → S3 upload → new `outfit_collage` sidecar message (URL, not base64, to stay under latency budget). Frontend extends `VisualizedImageDisplay` to render the collage. Becomes useful once N8 starts populating closets.
**Key files:** [backend/services/visualization/collage.py](backend/services/visualization/collage.py) (exists, no changes), [backend/methods/outfit_preview.py](backend/methods/outfit_preview.py), [api/routes/hume.py](backend/api/routes/hume.py), [frontend/src/components/live/OutfitCarousel.tsx](frontend/src/components/live/OutfitCarousel.tsx).
**Effort:** 1–2 days. Risk: low.

---

## Phase E — Proactive Outreach (Week 4)

### Push Infrastructure
Install `expo-notifications` in [frontend/package.json](frontend/package.json), register device token in [App.tsx](frontend/App.tsx), add migration for `users.expo_push_token`, add `PUT /user/push-token` route, add `remote-notification` to `UIBackgroundModes` in [frontend/app.config.js](frontend/app.config.js), new `backend/services/notifications/expo_push_service.py` for delivery. Explicit first-run opt-in prompt with clear framing (*"Let Eura reach out when something relevant's coming up?"*).
**Effort:** 1.5 days. Risk: medium (APNs config is new ground — validate on TestFlight device early).

### Weather Nudge
New `backend/services/nudge_scheduler.py` (APScheduler, matches existing scheduler pattern). Daily `CronTrigger(hour=8)` → for each opted-in user with saved location, call existing Tomorrow.io integration → if significant change (temp drop >15°F, rain >60%, etc.) send templated push. Dedup: one weather nudge per user per 24h.
**Key files:** `backend/services/nudge_scheduler.py` (new), [backend/services/research/research_service.py](backend/services/research/research_service.py), [backend/api/main.py](backend/api/main.py) (lifespan hook).
**Effort:** 1 day. Risk: low.

### Life-Event Nudge Stub
Extend nudge scheduler. Naive string-match on `distilled_sessions.life_facts` for date keywords ("wedding," "interview," "Monday," month names). Hardcoded template copy (no LLM v0). 72h per-event dedup via new `nudge_log` table. LLM copy generation defers to post-TestFlight.
**Key files:** `backend/services/nudge_scheduler.py`, new `backend/migrations/033_nudge_log.sql`.
**Effort:** 1 day. Risk: low at stub quality.

---

## Post-TestFlight Horizon

- Closet-backed full generation pipeline un-flagged once closets populate through N8 + camera
- N8 Layer 3 — dedicated scan mode on explicit request
- **Save-this-look** — unified save path across Mart cards, mood cards, and coaching snippets. Today the `outfits` table saves generated outfits; there is no save path for a referenced Mart card, a celebrity mood reference, or a coaching moment. This is the connective tissue between visual artifacts (Phase B/D) and relationship memory.
- N6 full inspo feed (product_library table, seed script, swipeable feed screen)
- Celebrity mood card upgrade: FashionCLIP embedding, N6 inspo integration, richer collage
- Structured `life_events` extraction at distillation time (removes the 8 AM LLM pass on raw strings)
- LLM-generated nudge copy with `known_facts` personalization
- Fashion knowledge v1: monthly LLM-assisted extraction from editorial sources, human-curator approval
- Model router wired at all production call sites (unblocks Mistral routing for intent, N11.2)
- N9 dual-scoring unification
- Female mannequins for Gemini visualization path
- Android
- Monetization / subscription

---

## Dependencies

```
P1 (Taste Identity) ──────→ P3 (Phrasing & Anchor)       [anchor data]
P5 (Knowledge Layer) ─────→ P3                            [aesthetic vocab strengthens anchor]
P2B (Mart Card) ──────────→ P2A (Collage)                 [Mart works pre-closet, collage needs items]
Camera Signal (Phase B) ──→ N8 (Phase D)                  [signal is prerequisite for passive layers]
N8 ──────────────────────→ P2A                            [passive building populates closet]
P4 Weather Nudge ─────────→ P4 Life-Event Nudge           [weather validates push pipeline first]
P1 + P5 ──────────────────→ Celebrity Mood Card           [taste + vocab raise quality]

Bug fixes (session ID, WebSocket stability, dual SessionManager) ─→ ALL PHASES
  └─ null session_id kills distilled_sessions writes → life_facts, known_facts,
     taste_identity extraction, Tier 2 recall, nudge life-event scan all dead.
     These are memory-pipeline blockers, not sidecar blockers.
```

---

## Validation Strategy

Each phase is independently shippable — Phase C slipping does not invalidate Phases A or B.

| Phase | Validation gate |
|---|---|
| Pre-reqs | 66/66 coaching harness tests pass; session ID visible in CLM logs; WebSocket stable >10 min |
| A | Coaching harness passes (66/66) + 3 live voice sessions with no regression. **Taste identity quality gate:** run 3 scripted simulated-user sessions, then verify (1) extracted `taste_identity` is coherent and uses the simulated user's actual phrasing (not synthesized-from-nothing), (2) session 4 coaching prompt includes the identity section, (3) Eura says "you said X" at least once when the scripted session-4 outfit conflicts with the identity. Schema-populated alone is insufficient — LLM could extract garbage. |
| B | Cold-start session produces ≥1 Mart card with valid image URL; celebrity query produces 2–3 mood images + narration in <4s |
| C | Coaching references at least one principle or aesthetic-cluster term when appropriate across a 5-session sample; founder + Claude Desktop approve content before merge |
| D | Camera-on triggers CV pipeline on-device; N8 Layer 1 writes `conversational_entries` with `source: "camera"`; N8 Layer 2 fires once per new item in WAITING state; collage renders in sidecar for a 5+ item outfit |
| E | Push opt-in modal appears on first run; weather nudge delivers on TestFlight device at 8 AM next morning; life-event nudge fires for scripted `life_facts: ["sister's wedding 2026-05-10"]` at T-14 days |

Full-stack target: **4 weeks engineering + ~1 week founder content authoring** to TestFlight-ready v1.
