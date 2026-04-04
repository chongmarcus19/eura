# Eura Architecture Review — Pre-TestFlight Comprehensive Report

**Date:** March 17, 2026
**Target TestFlight:** April 10-20, 2026
**Time Remaining:** ~3-4 weeks
**Method:** Deep codebase analysis of all backend, frontend, voice agent, and infrastructure files
**Purpose:** Provide comprehensive context for prioritization decisions in the final pre-TestFlight window

---

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [Current Architecture Overview](#2-current-architecture-overview)
3. [What's Been Built (Actual Current State)](#3-whats-been-built-actual-current-state)
4. [Component-Level Evaluation](#4-component-level-evaluation)
5. [Risk Assessment](#5-risk-assessment)
6. [Closet Ingestion Pipeline — Deep Dive](#6-closet-ingestion-pipeline--deep-dive)
7. [Outfit Generation System — Deep Dive](#7-outfit-generation-system--deep-dive)
8. [Feedback & Learning Loops — Deep Dive](#8-feedback--learning-loops--deep-dive)
9. [Data Collection Strategy — Deep Dive](#9-data-collection-strategy--deep-dive)
10. [Frontend UX & Reliability — Deep Dive](#10-frontend-ux--reliability--deep-dive)
11. [Voice Agent — Deep Dive](#11-voice-agent--deep-dive)
12. [Infrastructure & Operations](#12-infrastructure--operations)
13. [Security Posture](#13-security-posture)
14. [Prioritized Action Plan](#14-prioritized-action-plan)
15. [Post-TestFlight v1.5 Architecture Direction](#15-post-testflight-v15-architecture-direction)
16. [Appendix: File Reference](#16-appendix-file-reference)

---

## 1. Executive Summary

### What Eura Is

Eura is an AI-powered fashion assistant that combines computer vision, vector embeddings, LLM reasoning, and voice AI to help users manage a digital wardrobe and receive personalized outfit recommendations. The product vision is a **taste engine** — not a closet organizer — that learns user style and proactively expands it.

### What's Actually Shipping (Verified from Code, Not Docs)

The team has shipped a remarkable amount in the last 2 weeks (172 commits since March 5). The app is significantly more mature than the existing documentation suggests:

| Feature | Status | Notes |
|---------|--------|-------|
| **Collage Visualization** | ✅ SHIPPED | Deterministic flat-lay replaced Gemini mannequin. 50-100ms, no API calls. |
| **Pinterest Integration** | ✅ FULLY WORKING | End-to-end OAuth, board picker, background scan, taste profile, deep links. |
| **Auto Mode (Laundry Mode)** | ✅ SHIPPED | Hands-free closet building via video stream. FASHN segmentation + quality scoring + dedup. |
| **Post-Onboarding Bridge** | ✅ SHIPPED | 3-beat narrative: Style Read → Mock Outfit → Handoff. Mock closet (56 items). |
| **Daily Snap** | ✅ SHIPPED | "What are you wearing?" streak tracking with camera. |
| **Multi-Outfit Generation** | ✅ SHIPPED | "Give me 3 options" with anchor diversity + redo support. |
| **Iterative Outfit Building** | ✅ SHIPPED | Color-specific item swap, undo/redo, item locking during regeneration. |
| **Conversational Calendar** | ✅ SHIPPED | Schedule/check intents with natural date parsing. |
| **Text Mode + Voice/Text Toggle** | ✅ SHIPPED | Chat UI with image attachments, inline outfit actions. |
| **User Memories** | ✅ SHIPPED | Cross-session memory extraction from conversations. |
| **Outfit Generation Optimization** | ✅ SHIPPED | 20-25s → ~11s via pipeline caching + reduced LLM calls. |
| **Style Dials Slider UI** | ❌ NOT DONE | Backend complete, no frontend UI. Dials set from Pinterest, never shown to user. |
| **Learning Loop (dial updates)** | ❌ NOT DONE | Intentionally deferred — need feedback data first. |

### Architecture Maturity Assessment

| Dimension | Rating | Notes |
|-----------|--------|-------|
| **Security** | Strong | All 40 audit items resolved (13 blockers + 27 high-priority) |
| **Data Model** | Strong | pgvector embeddings + JSONB semantic data + relational structure |
| **Backend Layering** | Strong | Clean API → Controller → Methods → Services → DB separation |
| **AI Pipeline** | Strong | FashionCLIP + FASHN segmentation + GPT-4V analysis with fallbacks |
| **Feature Completeness** | Strong | Core flows all functional: onboarding → closet building → generation → feedback |
| **Data Collection** | Good (gaps) | Tables + routes exist, but frontend doesn't fire all tracking events |
| **Post-Onboarding Experience** | Good | Bridge narrative is functional but has known UX gaps |
| **Error Resilience** | Needs Work | No retries on LLM calls, no circuit breakers, some silent failures |
| **Frontend Polish** | Needs Work | Some timeout handling gaps, progress indicators could be better |
| **Observability** | Needs Work | Sentry exists but analytics pipeline not wired end-to-end |

### Top 3 Risks for TestFlight

1. **LLM call failures are unrecoverable.** No retry logic, no circuit breakers. If OpenAI rate-limits or times out, users get empty results or cryptic errors. This affects intent classification, semantic analysis, target inference, and outfit scoring.
2. **Data collection gaps.** The tracking tables and routes exist, but the frontend doesn't consistently fire events for all outfit interactions. Without this data, the post-TestFlight learning loop has nothing to learn from.
3. **Edge case UX dead-ends.** Outfit generation timeout shows "Loading timed out" with no retry button. Phone backgrounding kills LiveKit with no auto-reconnect. Camera permission denial has no recovery path.

### Bottom Line

The core features are built and working. The architecture is solid for TestFlight scale. The remaining work is **resilience** (handling failures gracefully), **data collection** (ensuring every user action is captured), and **UX polish** (eliminating dead-ends and confusion). Focus the final weeks on reliability, not new features.

---

## 2. Current Architecture Overview

### System Topology

```
┌──────────────────────────────────────────────────────────────────────────┐
│                    iOS App (Expo SDK 54 + React Native 0.81)            │
│                                                                          │
│  ┌──────────┐  ┌──────────────┐  ┌──────────┐  ┌─────────┐  ┌────────┐│
│  │LiveScreen│  │OutfitLabScreen│  │ClosetScreen│  │MartScreen│  │Profile ││
│  │51KB      │  │59KB          │  │42KB        │  │58KB      │  │27KB   ││
│  │Voice+Text│  │Build+Calendar│  │Grid+Filter │  │Gaps+Shop │  │Stats  ││
│  │Bridge    │  │Schedule      │  │Add+Edit    │  │Analytics │  │Prefs  ││
│  │AutoMode  │  │Multi-outfit  │  │Camera      │  │Tracking  │  │       ││
│  └────┬─────┘  └──────┬───────┘  └─────┬──────┘  └────┬─────┘  └───┬──┘│
│       │WebRTC         │REST            │REST           │REST        │REST│
└───────┼───────────────┼────────────────┼───────────────┼────────────┼───┘
        │               │                │               │            │
        ▼               ▼                ▼               ▼            ▼
┌──────────────┐  ┌─────────────────────────────────────────────────────┐
│ LIVEKIT CLOUD│  │              FASTAPI BACKEND (Port 8000)            │
│              │  │                                                      │
│ ┌──────────┐ │  │  19 Route Files:                                    │
│ │Voice Agent│◄┼──┤  auth, closet, outfits, conversation, pinterest,   │
│ │+ Auto     │ │  │  livekit, photo_grading, profile, mart,            │
│ │  Capture  │ │  │  color_analysis, tracking, style_signals,          │
│ └──────────┘ │  │  memories, daily_snaps, bridge, waitlist,           │
│   │Deepgram  │  │  ec2_proxy, user                                    │
│   │OpenAI TTS│  │                                                      │
│   │Silero VAD│  │  MiraController (4,621 lines) → Methods → Services  │
│              │  │                                                      │
│  auto_capture│  │  Services: FashionCLIP, FASHN, GPT-4o, Collage,    │
│  .py (785 ln)│  │  Pinterest, Mart, Styling Profile, Compatibility    │
└──────────────┘  └────────────────────┬────────────────────────────────┘
                                       ▼
                  ┌─────────────────────────────────────────────────────┐
                  │          POSTGRESQL 13+ with pgvector               │
                  │  512-dim FashionCLIP embeddings (HNSW index)        │
                  │  19 versioned migrations (auto-run on startup)      │
                  │  ThreadedConnectionPool (min=2, max=20)             │
                  └─────────────────────────────────────────────────────┘
```

### Technology Stack

| Layer | Technology | Purpose |
|-------|-----------|---------|
| Frontend | Expo SDK 54 + React Native 0.81 + TypeScript | iOS mobile app |
| Frontend | NativeWind 4.2.1 + React Navigation 7 | Styling + navigation (sidebar, not tabs) |
| Backend | FastAPI + Python 3.10+ + Pydantic 2.x | REST API server |
| Database | PostgreSQL 13+ + pgvector | Relational + vector search |
| AI/ML | FashionCLIP (Marqo OpenCLIP) | 512-dim fashion embeddings |
| AI/ML | FASHN Human Parser + SegFormer B2 (fallback) | Clothing segmentation |
| AI/ML | GPT-4o / GPT-4V | Semantic analysis, scoring, reasoning, intent classification |
| Voice | LiveKit 2.9 + Deepgram Nova-2 + OpenAI TTS + Silero VAD | Real-time voice AI |
| Visualization | Collage renderer (991 lines, deterministic) | Outfit flat-lay images |
| Auth | PyJWT + bcrypt | JWT tokens + password hashing |
| Monitoring | Sentry (10% trace rate) | Error monitoring |

### Key Data Flows

| Flow | Path | Latency |
|------|------|---------|
| Add item (manual) | Camera → REST → FASHN segment → FashionCLIP embed → GPT-4V analyze → DB | ~30-40s |
| Add item (auto-mode) | Video → FASHN segment → quality score → dedup → embed → DB | ~5-10s per item |
| Generate outfit | REST → target inference (GPT-4o) → pgvector search → scoring → collage | ~11s (optimized) |
| Voice conversation | LiveKit → Deepgram STT → MiraController → OpenAI TTS | 2-5s |
| Bridge outfit | REST → mock closet filter → generation → collage → display | ~5-8s |
| Pinterest onboarding | OAuth → board fetch → pin download → FashionCLIP → GPT-4V → style_signals | ~2-5 min (async) |

---

## 3. What's Been Built (Actual Current State)

### Frontend: 10 Screens, 87 TypeScript Files

```
frontend/src/
├── screens/ (10 screens, 336 KB total)
│   ├── LiveScreen.tsx (51 KB) — THE CORE: voice + text + bridge + auto-mode + daily snap
│   ├── OutfitLabScreen.tsx (59 KB) — Build tab + calendar tab + multi-outfit + scheduling
│   ├── MartScreen.tsx (58 KB) — Gap analysis + product recs + analytics tracking
│   ├── ClosetScreen.tsx (42 KB) — Grid view + filters + add/edit/delete
│   ├── TasteProfileScreen.tsx (37 KB) — Pinterest connect + board picker + taste display
│   ├── ProfileScreen.tsx (27 KB) — Stats + settings + Pinterest status
│   ├── OnboardingScreen.tsx (17 KB) — 4-step: auth → color → style → Pinterest
│   ├── DailySnapScreen.tsx (7 KB) — Quick outfit photo with streak
│   ├── TextModeScreen.tsx (7 KB) — Chat-based interaction with inline outfits
│   └── ColorPaletteScreen.tsx (2 KB) — Re-analyze palette anytime
│
├── components/ (30+ files, 250+ KB)
│   ├── Bridge* (7 files) — Post-onboarding 3-beat narrative
│   ├── live/ (3 files) — OutfitCarousel, SchedulePanel, DailySnapOverlay
│   ├── onboarding/ (5 files) — ColorPaletteStep, StyleStep, PinterestStep
│   ├── chat/ (4 files) — MessageBubble, MessageInput, ChatHeader, TypingIndicator
│   └── utility — MiraOrb, Sidebar, PhotoFilmstrip, AddModePill, GradeBadge, CalendarGrid
│
├── hooks/ (6 files, ~80 KB)
│   ├── useLiveKit.ts (29 KB) — Room lifecycle, outfit data, auto-capture, multi-outfit
│   ├── usePostOnboardingBridge.ts (22 KB) — 3-beat bridge state machine
│   ├── useAddMode.ts (16 KB) — Photo capture + quality grading + batch upload
│   ├── useConversation.ts (4 KB) — Text chat state
│   ├── useBridgeTTS.ts (2 KB) — Bridge narration audio
│   └── useVoiceActivation.ts (3 KB) — Voice detection
│
├── services/api/ (9 service files)
│   ├── client.ts — Axios + 401 auto-refresh mutex
│   ├── auth.service.ts, closet.service.ts, outfit.service.ts
│   ├── bridge.service.ts, pinterest.service.ts, mart.service.ts
│   ├── tracking.service.ts, config.ts, types.ts
│
└── navigation/ — NativeStack + hidden BottomTabs + custom Sidebar
```

### Backend: 19 Route Files, Full Service Layer

**API Routes (all implemented and tested):**
- `auth.py` — JWT auth, signup, login, refresh, password reset
- `bridge.py` — Post-onboarding: mock outfit generation, item swap, collage visualization
- `closet.py` (~2,000 lines) — Item CRUD + auto-ingest from auto-capture pipeline
- `outfits.py` (~2,000 lines) — Generate, rate, save, schedule, outcomes, visualization
- `pinterest.py` (803 lines) — OAuth, board discovery, background scan, sync, disconnect
- `tracking.py` (1,107 lines) — Outfit generations, mart events, gap resolutions, style DNA snapshots
- `memories.py` — Cross-session memory CRUD (preference, event, fact, feedback)
- `style_signals.py` — Taste profile computation, signal CRUD
- `mart.py` — Gap analysis, product search (SerpAPI), image proxy
- `profile.py` — Style dials, color palette, favorites
- `photo_grading.py` — Photo quality assessment
- `color_analysis.py` — Selfie → seasonal color palette
- `conversation.py` — Chat history
- `daily_snaps.py` — Streak tracking
- `livekit.py` — Voice agent token generation
- `waitlist.py` — Early access management
- `ec2_proxy.py` — Image proxy
- `user.py` — Profile management

**Backend Services:**
- `visualization/collage.py` (991 lines) — Deterministic flat-lay renderer with zone-based layout
- `computer_vision/fashion_clip.py` (425 lines) — Marqo FashionCLIP embeddings
- `computer_vision/clothing_segmentor_fashn.py` — FASHN + SegFormer B2 fallback + instance splitting
- `llm/openai_client.py` (638 lines) — GPT-4o/4V integration with structured extraction
- `storage/closet_db.py` (1,900 lines) — PostgreSQL with ThreadedConnectionPool
- `pinterest/sync.py` (1,270 lines) — Async background scan + manual sync + board creation
- `pinterest/profile_computer.py` — Taste profile aggregation (Pinterest capped at 40% weight)
- `styling_profile/scoring.py` (720 lines) — 4 stateless scoring functions
- `styling_profile/dial_initializer.py` — Pinterest → dial initialization
- `compatibility.py` — Pairwise item compatibility learning (save: +0.10, reject: -0.03)
- `mart/gap_mapper.py` — Wardrobe gap detection
- `mart/search_service.py` — SerpAPI shopping search

**Voice Agent:**
- `livekit/agent.py` (~1,400 lines) — Full voice agent with 3-tier progress masking
- `livekit/auto_capture.py` (785 lines) — Standalone auto-capture pipeline with quality scoring, semantic dedup, instance splitting

### Database: 19 Migrations, 15+ Tables

Key tables: `users`, `closet_items` (with vector(512) embeddings), `outfits`, `outfit_items`, `outfit_feedback`, `outfit_generations`, `user_memories`, `user_style_dna`, `style_dna_snapshots`, `compatibility_graph`, `mart_events`, `gap_resolution_events`, `daily_snaps`, `pinterest_taste_profile`, `closet_item_tags`

---

## 4. Component-Level Evaluation

### 4.1 MiraController (4,621 lines)

**Strengths:**
- Flow-aware intent classification (knows rating/generation/addition context)
- Session state with 15-min timeout + 5-second duplicate request detection
- Taste extraction debounced every 3 turns (fire-and-forget `asyncio.create_task()`)
- Memory extraction debounced every 2 turns
- 28 supported intents with fast-path for simple chat (no LLM call for greetings/thanks)

**Weaknesses:**
- Single file, 4,621 lines. Every request flows through it. A bug = total outage.
- Fire-and-forget tasks have unhandled exceptions (silently fail)
- No explicit timeout on `process_user_request()` — LLM hang = request hang
- No semaphore on concurrent handlers — could spike OpenAI usage
- Session state is in-memory only — server restart loses all conversation context

### 4.2 Outfit Generation (4,778 lines)

**Strengths:**
- Multi-stage: target inference → candidate retrieval → layer assembly → scoring → variability → accent attachment → scorecard gating
- Feature flags for all subsystems (`USE_SCORECARD_GENERATION`, `USE_OUTFIT_VARIABILITY`, `USE_STYLING_PROFILE`)
- ThreadPoolExecutor for concurrent target inference + history fetch
- Minimum 3-item validation before generation attempt
- 7-day lookback + temperature sampling for variability
- **Recently optimized from 20-25s → ~11s** via pipeline caching

**Weaknesses:**
- No retry on LLM calls (target inference uses GPT-4o — failure = generic fallback: formality=5, vibes=['versatile'])
- No explicit timeouts on OpenAI calls — relies on SDK defaults (~30s)
- Prompt cache persists forever — changes require restart
- Potential bug at line 543: assumes item is dict (crashes if None)
- Potential bug at line 907: uses `_finish_reason` without existence check

**Model Configuration:**
- Target inference: `gpt-4o`, temperature=0.3
- Batch scoring: `gpt-4o-mini`, temperature=0.3
- Intent classification: `gpt-4o`, temperature=0.2

### 4.3 Collage Visualization (991 lines) — NEW

**Strengths:**
- Deterministic output (same items = same image, every time)
- Zone-based layout: HAT, TOP, OUTER, BOTTOM, FULL, FEET, BAG, SIDE_ACCENT
- Width-harmonized sizing across body zones
- Drop shadows for depth, body-column compression
- Renders in 50-100ms with no API calls
- Three compact variants (B, C, D) for thumbnails
- Both thumbnail (400x533) and detail (900x1200) sizes

**Status:** Production-ready, actively used in Bridge flow and OutfitLabScreen.

### 4.4 Auto-Capture Pipeline (785 lines) — NEW

**Strengths:**
- `LedgerItem` dataclass for persistent tracking across scene changes
- Instance splitting via `cv2.connectedComponents` for overlapping items
- Per-item quality scoring: mask completeness, sharpness (Laplacian), coherence
- Semantic dedup using FashionCLIP embeddings (threshold: 0.82)
- Frame quality pre-filtering (grade ≥10, variance, size validation)
- Cross-session dedup to prevent re-capturing same items
- Safety guard prevents concurrent CV model loading

**Weaknesses:**
- CV models loaded lazily — first auto-mode activation has 5-10s delay
- 10-item buffer cap — new captures dropped silently when full

### 4.5 Pinterest Integration (803 backend + 223 frontend + 1,270 sync)

**Strengths:**
- HMAC-signed state tokens for stateless CSRF protection (10-min expiry)
- Smart board filtering with fashion confidence ML scoring
- Async background processing with error tracking and failure reasons
- Taste profile capped at 40% Pinterest weight (closet reality dominates)
- Deep link handling fully wired (`mira://pinterest-success/error`)
- Signal cap: max 50 per user
- Board picker with pre-selection of high-confidence boards

**Status:** Production-ready, end-to-end functional.

### 4.6 Post-Onboarding Bridge — NEW

**Strengths:**
- 3-beat narrative: Style Read → Mock Outfit (56-item mock closet) → Handoff
- Gender-filtered mock closet, scenario/occasion interactions
- BridgeCollage renders outfit using collage visualizer
- Phase state machine (loading → style_read → first_outfit → iterating → handoff → adding → complete)
- 8 style read variants (no LLM call, template-based)

**Known Gaps (documented in POST_ONBOARDING_BRIDGE_UX_REPORT.md):**
- Scenario changes take 30-45s (skipped Vision scoring not yet implemented)
- Only 3-4 items on some gender/aesthetic combos (accessories underrepresented)

### 4.7 OpenAI Client (638 lines)

**Strengths:**
- Structured JSON extraction with 3-strategy fallback
- Handles markdown code blocks automatically
- Batched analysis for ~60-70% cost savings
- Default system message prevents person identification (privacy-safe)

**Weaknesses — CRITICAL:**
- **No retry logic.** Any transient failure (429 rate limit, timeout, server error) is a hard failure.
- **No explicit timeouts.** Relies on OpenAI SDK defaults.
- **No circuit breaker.** If OpenAI is down, every request fails individually.
- Truncation (`finish_reason == "length"`) detected but response used anyway (no re-prompt)

### 4.8 Database Layer (1,900 lines)

**Strengths:**
- ThreadedConnectionPool with TCP keepalive (60s idle, 15s interval, 4 retries)
- Auto-commit/rollback context manager
- All queries parameterized, all scoped by user_id
- `_LIGHT_COLS` excludes BYTEA/vector from defaults (performance)
- HNSW vector index for fast similarity search

**Weaknesses:**
- Pool size: min=2, max=20 (could exhaust with 15+ concurrent users)
- No statement timeout (queries can hang indefinitely)
- Returns empty list/None on error (callers can't distinguish "no results" from "database error")

---

## 5. Risk Assessment

### Critical Risks (Could Ruin TestFlight)

| # | Risk | Likelihood | Impact | Current State |
|---|------|-----------|--------|---------------|
| R1 | **LLM call failure = broken experience** | Medium | High | No retry, no circuit breaker. Every OpenAI failure is a hard failure affecting intent classification, generation, rating, semantic analysis. |
| R2 | **Tracking events not fired from frontend** | High | High (long-term) | Tables + routes exist but frontend doesn't consistently fire save/reject/wear events. No training data = no learning loop. |
| R3 | **Edge case UX dead-ends** | Medium | Medium | Outfit timeout → no retry button. Phone background → dead LiveKit. Permission denial → no recovery. |
| R4 | **Small wardrobe degrades generation** | Medium | Medium | <10 items + variability constraints = weak or no results. No adaptive threshold relaxation. |
| R5 | **Auto-mode CV model cold start** | High (first use) | Medium | 5-10s delay on first auto-mode activation. No warmup. |

### Medium Risks (Annoying but Survivable)

| # | Risk | Notes |
|---|------|-------|
| R6 | Connection pool exhaustion (max=20) | Shared between REST + voice. Monitor `pg_stat_activity`. |
| R7 | Bridge scenario changes are slow (30-45s) | Vision scoring not yet optimized for bridge. |
| R8 | Style Dials invisible to users | Backend uses dials in scoring, user never sees or adjusts them. |
| R9 | No analytics dashboard | Sentry for errors, but no usage metrics (session duration, feature adoption). |
| R10 | Speech minimum (400ms) filters "Yes"/"No" | Too aggressive for short confirmations. |

### Low Risks (Post-TestFlight)

| # | Risk | Notes |
|---|------|-------|
| R11 | BYTEA image storage won't scale | Fine for <100 users |
| R12 | MiraController at 4,621 lines | Maintenance risk, not runtime |
| R13 | Session state in-memory only | Server restart loses context |
| R14 | No integration tests for AI paths | Acceptable for TestFlight |

---

## 6. Closet Ingestion Pipeline — Deep Dive

### Manual Ingestion Pipeline (Current)

```
Photo (camera/upload, max 10MB)
    ↓ Magic bytes validation (JPEG, PNG, GIF, WebP, HEIC/HEIF)
    ↓ Dimension check (100-8000px)
    ↓
FASHN Human Parser (segmentation)
    ↓ Mask validation: area ratio, connected components, aspect ratio
    ↓ Fallback: SegFormer B2 if mask invalid
    ↓
FashionCLIP (512-dim embeddings)
    ↓ Image embedding + text embedding
    ↓
GPT-4V Semantic Analysis (13 fields)
    ↓ category, color, secondary_color, style, formality (1-10),
    ↓ season, material, pattern, fit, brand, vibes[], occasions[], description
    ↓
Color Analysis → primary/secondary colors, undertone, seasonal fit
    ↓
PostgreSQL INSERT (image_data, display_image, embeddings, semantic_data)
```

**Latency:** ~30-40s per item
**Frontend:** useAddMode hook with retry (3 attempts, 5xx only, exponential backoff)

### Auto-Capture Pipeline (NEW — Shipped)

```
Video stream (LiveKit) → Frame buffer (10-item rolling deque)
    ↓
Frame quality pre-filter (grade ≥10, Laplacian variance, size)
    ↓
FASHN segmentation + instance splitting (cv2.connectedComponents)
    ↓
Per-item quality scoring (mask completeness, sharpness, coherence)
    ↓
Semantic dedup via FashionCLIP (threshold: 0.82)
    ↓
Send cutout + metadata to frontend via data channel
    ↓
User confirms → direct ingest path (skips re-segmentation)
```

**Latency:** ~5-10s per item (vs. 30-40s manual)
**Key advantage:** Items arrive continuously while user scans clothes. No per-item photo-taking ceremony.

### Strengths

1. **Multi-model fallback:** FASHN → SegFormer B2 → full image (if both fail)
2. **Auto-mode is a game-changer for onboarding.** Users can scan 10+ items in 2-3 minutes vs. 30+ minutes manually.
3. **Quality gating:** Photo grading, dark fabric normalization, minimum quality thresholds
4. **Semantic dedup in auto-mode** prevents duplicate captures (0.82 cosine threshold)

### Weaknesses

1. **Manual ingestion still 30-40s with limited progress feedback.** useAddMode shows BackgroundProcessing state but not per-step progress.
2. **Photo grading not gated in manual flow.** Endpoint exists (`POST /photo-grading/grade`) but bad photos aren't blocked — they produce bad embeddings.
3. **FashionCLIP cold start:** First embedding call loads model (~5-10s). No warmup on server startup.
4. **No deduplication in manual flow.** Same item added twice = two entries.
5. **Auto-mode CV models loaded lazily.** First activation has 5-10s delay.

### Recommendations

| Priority | Action | Effort | Impact |
|----------|--------|--------|--------|
| SHOULD | Warm up FashionCLIP + FASHN on server startup | 2 hours | Eliminates cold start |
| SHOULD | Gate manual uploads with photo quality check (warn, don't block) | 1 day | Better embeddings |
| COULD | Add per-step progress for manual ingestion | 0.5 day | Perceived speed |
| COULD | Add embedding dedup check in manual flow | 1 day | No duplicate items |

---

## 7. Outfit Generation System — Deep Dive

### Algorithm (Multi-Stage)

```
User Request → Target Inference (GPT-4o, temp=0.3)
    → occasion, formality range, vibes, color direction, required layers
    → Safe defaults on failure: formality=5, vibes=['versatile']
    ↓
Styling Profile Loading
    → style_dials (5 dims), color_palette (seasonal), taste_profile (Pinterest+closet)
    ↓
Candidate Retrieval (pgvector, max 30 per layer)
    → Per-layer: base, mid, outer, bottom, feet, accent
    → Filters: category, color, style, formality, season
    ↓
Layer-Based Assembly → ensures base + bottom + feet minimum
    ↓
Multi-Dimensional Scoring:
    Structural: completeness, color harmony, formality match, vibe coherence
    Profile: dial alignment (0.85-1.15), palette match (0.1-1.0), taste (0.85-1.15)
    ↓
Variability: 7-day lookback, temperature sampling (0.5)
    ↓
Accent Attachment: add if score improves ≥ threshold (feet=0.05, accent=0.08)
    ↓
Scorecard Gating: hard gates (missing layer → cap 4.0) + soft penalties (color clash → -0.5)
```

**Latency:** ~11s (optimized from 20-25s)

### Scoring Dimensions

| Dimension | Source | Range | Default |
|-----------|--------|-------|---------|
| Dial alignment | style_dials (5 dims, 0-10) | 0.85-1.15 multiplier | 1.0 |
| Color palette | seasonal analysis | 0.1 (avoid) to 1.0 (exact match) | 0.5 |
| Taste alignment | Pinterest + closet | 0.85-1.15 multiplier | 1.0 |
| Fit preference | Phase 5 placeholder | 0.3-1.0 multiplier | 1.0 |
| Vibe coherence | FashionCLIP text embeddings | cosine similarity | — |
| Formality | dynamic scale (3.0 athletic, 5.0 default) | absolute | — |

### Compatibility Graph (Active Learning)

The only active learning mechanism:
- Pairwise item compatibility with signal weights
- save: +0.10, like: +0.05, reject: -0.03
- Minimum 8 edges before boost applies (cold-start protection)
- Used in generation scoring to boost/penalize item pairs

### Strengths

1. Recently optimized (20-25s → ~11s)
2. Multi-outfit generation with anchor diversity
3. Iterative building (swap, undo/redo, lock items)
4. Feature flags for all subsystems
5. Compatibility graph is actively learning

### Weaknesses

1. No LLM retry — failure = bland generic fallback
2. Small wardrobe (<10 items) over-constrained by variability system
3. Scoring opaque to user — they see 1-10 but not why
4. Known-incompatible vibe pairs hardcoded (can't learn user wears sporty-elegant)

### Recommendations

| Priority | Action | Effort | Impact |
|----------|--------|--------|--------|
| SHOULD | Add retry with backoff on target inference (3 attempts) | 0.5 day | Prevents silent degradation |
| SHOULD | Relax constraints for wardrobes <10 items | 0.5 day | Prevents "no outfits found" |
| COULD | Surface 1-2 scoring reasons to user | 1 day | Builds trust |

---

## 8. Feedback & Learning Loops — Deep Dive

### What's Actually Happening Today

```
User generates outfit → outfit_generation logged ✅
    ↓
User saves/rejects/wears → outfit_generation.user_action updated ✅
    ↓
Compatibility graph updated (save: +0.10, like: +0.05, reject: -0.03) ✅
    ↓
[PIPELINE STOPS HERE]
    ❌ outfit_feedback table NEVER populated (Phase 3)
    ❌ Style dials NOT updated from feedback (learning loop deferred)
    ❌ Next generation does NOT directly see this feedback
    ❌ Outfit traits NOT extracted for analysis
```

### Three Tiers of Implementation

**Tier 1: Data Collection ✅ ACTIVE**
- All outfit generations logged with context
- Mart interactions tracked (impression → click → like → buy)
- User memories persisted (preference, event, fact, feedback)
- Gap resolutions tracked
- Style DNA snapshots captured
- Wear signal captured ("ultimate quality signal")

**Tier 2: Learning Infrastructure ⚠️ PARTIAL**
- Style dials: ✅ Initialized from Pinterest, used in generation, but never updated
- Compatibility graph: ✅ Learning co-occurrence
- Taste profile: ✅ Aggregating Pinterest + closet (Pinterest capped at 40%)
- Taste ledger: ❌ No auto-extraction from conversations
- Adaptive feedback loop: ❌ Not connected

**Tier 3: Closed-Loop Learning ❌ NOT IMPLEMENTED**
- outfit_feedback table: unused
- Feedback → dial updates: designed but gated
- Real-time adaptation: not implemented

### Critical Gap: Frontend Event Firing

The tracking tables and routes exist, but the frontend may not be consistently firing events for:
- Every outfit save/reject/dismiss
- Outfit "wore it" signal
- Dwell time on outfits
- Item swap during editing
- Regeneration requests (implicit "reject all")

**This is the highest-priority data collection task.** Without consistently captured events, the post-TestFlight learning loop has nothing to train on.

### Recommendations

| Priority | Action | Effort | Impact |
|----------|--------|--------|--------|
| **MUST** | Audit + fix all frontend tracking event firing | 1-2 days | Critical for learning loop |
| **MUST** | Verify wear signal is captured (past scheduled dates) | 0.5 day | Highest-value label |
| SHOULD | Add dwell-time tracking (time on each outfit before acting) | 0.5 day | Richer signal |
| SHOULD | Track generation parameters alongside each outfit | 0.5 day | Enables offline eval |
| DO NOT | Activate learning loop yet | — | Need 2-4 weeks of data first |

### Post-TestFlight Learning Activation

1. Weeks 1-2: Collect feedback data, analyze distribution
2. Week 3: Correlate feedback with outfit traits
3. Week 4: Tune smoothing parameters on historical data
4. Week 5: A/B test static vs. learning dials (50/50)
5. Week 6: Activate for all users with monitoring

---

## 9. Data Collection Strategy — Deep Dive

### Currently Collected

| Signal | Table | Status | Training Value |
|--------|-------|--------|---------------|
| Outfit generation context | `outfit_generations` | ✅ Route exists | High — input features |
| User action on outfit | `outfit_generations.user_action` | ✅ Route exists | High — target labels |
| Outfit wear signal | `outfit_generations` | ✅ Route exists | **Highest** — ultimate quality |
| Mart interactions | `mart_events` | ✅ Active + analytics | Medium — taste expansion |
| Gap resolutions | `gap_resolution_events` | ✅ Active + analytics | Medium — wardrobe evolution |
| Style DNA snapshots | `style_dna_snapshots` | ✅ Active | High — taste trajectory |
| User memories | `user_memories` | ✅ CRUD endpoints | Medium — explicit preferences |
| Item semantic data | `closet_items.semantic_data` | ✅ Via ingestion | High — item features |
| FashionCLIP embeddings | `closet_items.image_embedding` | ✅ Via ingestion | High — similarity space |
| Pinterest taste profile | `pinterest_taste_profile` | ✅ Via sync | Medium — external signal |
| Voice transcripts | `conversation_messages` | ✅ Via LiveKit | High — NLU data |
| Compatibility graph | `compatibility_graph` | ✅ Active learning | High — pair affinity |

### Not Collected (Gaps)

| Signal | Impact | Notes |
|--------|--------|-------|
| Time spent viewing outfit | High | Implicit interest signal — richer than binary save/reject |
| Item swap events during editing | High | Shows which specific items are wrong |
| Regeneration with same params | Medium | Implicit "reject all" signal |
| Photo retakes during ingestion | Low | Photo quality signal |
| Session analytics (screen views, duration) | Medium | Usage patterns for product decisions |

### Data Retention Policy (Implemented)

| Table | Retention | Rationale |
|-------|-----------|-----------|
| Mart events | 90 days | Fast-moving interaction data |
| Outfit generations | 180 days | Training data |
| Gap resolutions | 365 days | Slow-moving wardrobe evolution |
| Style DNA snapshots | Forever | Taste trajectory, irreplaceable |
| User memories | Forever | Persistent preferences |

---

## 10. Frontend UX & Reliability — Deep Dive

### 10.1 LiveScreen (51 KB) — Core Experience

**What Works:**
- Dual mode (voice + text) with seamless toggle
- Auto-capture filmstrip with quality badges
- 3-tier progress masking in voice mode (400ms grace → "Let me think..." → "Almost there...")
- Multi-outfit carousel with tabs between outfit groups
- Post-onboarding bridge with 3-beat narrative
- Daily snap integration

**Issues:**
- Camera/mic permission denial → no recovery button (permanent disabled state)
- Outfit loading timeout (20s) shows "Loading timed out" but no retry button
- Agent state `'thinking'` has no visual differentiation from `'listening'`
- Phone backgrounding kills LiveKit — no auto-reconnect on foreground
- Rapid auto-mode captures can fill 10-item buffer silently

### 10.2 OutfitLabScreen (59 KB) — Build + Calendar

**What Works:**
- Build tab with layer-ordered display
- Calendar tab with month view scheduling
- Multi-outfit support per date
- Save → auto-name → schedule flow

**Issues:**
- Generation can hang indefinitely (no timeout alert in this screen)
- Calendar allows clicking past dates
- Multi-outfit comparison doesn't clearly show selected outfit
- Reasoning field may be empty/truncated

### 10.3 MartScreen (58 KB) — Shopping

**What Works:**
- Gap-based product recommendations
- "Unlocks X outfits" integration scoring
- Analytics tracking (impressions, clicks, purchases)
- Image proxy fallback for external images

**Issues:**
- Depends on SerpAPI key (returns mocks if missing — user won't know)

### 10.4 OnboardingScreen (17 KB) — 4-Step Flow

**What Works:**
- Color palette via selfie + GPT-4o Vision
- Gender/presentation + aesthetic picks
- Pinterest OAuth with board picker
- Background retry on completion (3 attempts, exponential backoff)
- Pre-generates first outfit during step completion

**Issues:**
- No back button between auth and onboarding
- Color palette step can timeout silently
- No email format validation before forgot-password send

### 10.5 Cross-Cutting Issues

| Issue | Impact | Fix Effort |
|-------|--------|-----------|
| Global 30s timeout for all endpoints | Generation needs longer | 0.5 day |
| Generic Alert.alert for all errors | Users can't distinguish error types | 1 day |
| No offline detection | App tries API calls and fails cryptically | 0.5 day |
| Multi-outfit pending buffers leak if header never arrives | Memory | 0.5 day |
| Speech minimum 400ms filters short words | "Yes"/"No" dropped | 15 min |

---

## 11. Voice Agent — Deep Dive

### Timeout Configuration (Actual Values from Code)

| Setting | Value | Assessment |
|---------|-------|------------|
| VAD activation threshold | 0.4 | Good |
| Speech minimum duration | 400ms | **Too aggressive** — filters "Yes"/"No" |
| Maximum silence before end | 800ms | Good |
| Prefix padding | 400ms | Good |
| STT confidence filter | 0.8 | **May be too high** for accented/noisy speech |
| TTS cooldown | 800ms | Good |
| Progress tier 2 | ~5.4s | Good |
| Progress tier 3 | ~10.4s | Good |
| Outfit loading (frontend) | 20s/30s | Single/multi-outfit |

### Strengths

1. Three-tier progress masking prevents dead air
2. Best-frame selection (grades frames from last 2s)
3. State machine well-protected (async lock on all state transitions)
4. Image compression on transmission (<500px width)
5. Auto-capture pipeline is production-quality (dedup, quality scoring, instance splitting)

### Weaknesses

1. **No hard timeout on MiraController.** If LLM hangs, agent hangs.
2. Speech minimum (400ms) too aggressive
3. No heartbeat/ping — silent agent crash invisible to user
4. Auto-capture CV models loaded lazily (5-10s first-use delay)

### Recommendations

| Priority | Action | Effort | Impact |
|----------|--------|--------|--------|
| SHOULD | Add hard 15s timeout on process_user_request | 0.5 day | Prevents hang |
| SHOULD | Increase speech minimum to 500-600ms | 15 min | Stop filtering short words |
| SHOULD | Lower STT confidence to 0.6-0.7 | 15 min | Better in noisy environments |
| COULD | Warm CV models on startup | 2 hours | Eliminates cold start |

---

## 12. Infrastructure & Operations

### Current State

- **EC2 instance** shared between two developers
- **PostgreSQL** shared, ThreadedConnectionPool (min=2, max=20)
- **TCP keepalive:** 60s idle, 15s interval, 4 retries
- **19 versioned SQL migrations** auto-run on startup
- **Sentry** on backend + frontend (10% trace rate)
- **Health check:** `GET /health` tests DB connectivity

### Configuration Validation Gaps

| Variable | Required | Validated at Startup |
|----------|----------|---------------------|
| `DATABASE_URL` | Yes | ❌ No (defaults to localhost) |
| `OPENAI_API_KEY` | Yes | ❌ No (fails on first call) |
| `JWT_SECRET_KEY` | Yes | ✅ Yes |
| `LIVEKIT_URL` | For voice | ❌ No |
| `PINTEREST_APP_ID` | Optional | ❌ No (Pinterest disabled) |
| `SERPAPI_KEY` | Optional | ❌ No (Mart returns mocks) |

### Recommendations

| Priority | Action | Effort |
|----------|--------|--------|
| SHOULD | Validate required env vars at startup (fail fast) | 2 hours |
| SHOULD | Increase Sentry trace rate to 50% for TestFlight | 15 min |
| SHOULD | Add statement timeout (30s) to DB connections | 15 min |
| SHOULD | Increase pool max to 30-40 | 15 min |

---

## 13. Security Posture

### All 40 Audit Items Resolved ✅

**13 Launch Blockers:** User_id scoping, JWT hardening, CORS, IDOR, prompt injection (`sanitize_for_prompt()` on 9+ sites), schema drift, silent AI failures, CVE fixes — all fixed.

**27 High-Priority Items:** Secure token storage (expo-secure-store/Keychain), DB-backed rate limiting, console.log cleanup, Swagger disabled in prod, connection pooling, dependency CVEs — all fixed.

### Remaining Considerations

- CORS needs production configuration for TestFlight domain
- No per-user daily limit on closet uploads (potential abuse)
- Image BYTEA storage has no access control beyond user_id scoping (not publicly exposed)

---

## 14. Prioritized Action Plan

### What's Already Done (Remove from Previous TODO Lists)

These items were listed as TODO but are now COMPLETE based on code review:

- ✅ Collage visualization (shipped, 991 lines, deterministic)
- ✅ Pinterest deep link + OAuth + board picker + background scan
- ✅ Auto-mode pipeline (shipped, 785 lines, quality scoring + dedup)
- ✅ Post-onboarding bridge (shipped, 3-beat narrative)
- ✅ Daily snap feature
- ✅ Multi-outfit generation
- ✅ Iterative outfit building (swap, undo/redo, lock)
- ✅ Conversational calendar
- ✅ Text mode + voice/text toggle
- ✅ User memories (cross-session)
- ✅ Generation optimization (20-25s → ~11s)

### What Still Needs Work

#### Tier 1: MUST (Reliability — Week of March 17-23)

| # | Task | Effort | Why |
|---|------|--------|-----|
| 1 | **Add retry with exponential backoff on all OpenAI calls** (3 attempts, 1s/2s/4s) | 0.5 day | LLM failure is currently unrecoverable — affects intent classification, generation, rating, analysis |
| 2 | **Audit + fix frontend tracking event firing** — verify save, reject, dismiss, wear signals fire consistently | 1-2 days | Without this data, post-TF learning loop has nothing to learn from |
| 3 | **Add hard timeout on process_user_request()** (15s) with graceful fallback message | 0.5 day | Prevents infinite voice agent hang |
| 4 | **Validate required env vars at startup** (DATABASE_URL, OPENAI_API_KEY) | 2 hours | Prevents confusing runtime failures |
| 5 | **Increase Sentry trace rate to 50%** for TestFlight | 15 min | Need visibility into real user behavior |

#### Tier 2: SHOULD (UX Polish — Week of March 24-30)

| # | Task | Effort | Why |
|---|------|--------|-----|
| 6 | **Style Dials slider UI** (backend done, frontend needed) | 1-2 days | Users can't see or adjust the dials that affect their outfit generation |
| 7 | **Fix edge case UX dead-ends:** outfit timeout retry button, permission denial recovery, LiveKit reconnect after backgrounding | 1 day | Eliminates frustrating stuck states |
| 8 | **Relax generation constraints for small wardrobes** (<10 items: disable lookback, lower thresholds) | 0.5 day | Prevents "no outfits found" for new users |
| 9 | **Increase speech minimum to 500-600ms**, lower STT confidence to 0.65 | 15 min | Stops filtering "Yes"/"No", better in noisy environments |
| 10 | **Per-endpoint timeout tuning** — generation: 45s, auth: 10s, default: 30s | 0.5 day | Prevent false timeouts on slow operations |
| 11 | **DB pool increase** (max=30-40) + statement timeout (30s) | 15 min | Headroom for concurrent users |

#### Tier 3: NICE TO HAVE (Week of March 31 - April 6)

| # | Task | Effort | Why |
|---|------|--------|-----|
| 12 | Warm up FashionCLIP + FASHN on server startup | 2 hours | Eliminates cold start |
| 13 | Gate manual uploads with photo quality warning | 1 day | Better embeddings |
| 14 | Add dwell-time tracking (time on outfit before acting) | 0.5 day | Richer training signal |
| 15 | Offline detection + "No connection" banner | 0.5 day | Prevents cryptic failures |
| 16 | Agent heartbeat ping (5s interval) | 0.5 day | User knows if agent is alive |

#### Tier 4: EXPLICITLY DEFERRED (Post-TestFlight)

| Task | Why It Can Wait |
|------|-----------------|
| Learning loop activation (dial updates from feedback) | Need 2-4 weeks of feedback data first |
| Function calling architecture (replace if/elif intents) | Current intent classifier works |
| Image storage migration (BYTEA → S3/R2) | Scale isn't an issue with <100 users |
| MiraController decomposition (4,621 lines) | Risky refactor, don't touch pre-launch |
| generation.py decomposition (4,778 lines) | Same |
| Custom scoring model training | Need training data from TestFlight |
| Redis caching layer | No performance crisis |
| Android support | iOS-only for TestFlight |
| Subtractive feedback | Requires learning loop |
| Integration tests for AI paths | Build post-TF |

---

## 15. Post-TestFlight v1.5 Architecture Direction

### Phase 1: Activate Learning (April-May 2026)

1. Analyze TestFlight feedback distribution (save rate, reject rate, wore rate)
2. Correlate feedback with outfit traits (what gets rejected? formality? color?)
3. Activate exponential smoothing on dials (bounded: ±0.5/week)
4. Populate outfit_feedback table with trait extraction
5. A/B test: static dials vs. learning dials

### Phase 2: Reduce Latency, Improve Extensibility (May-June 2026)

6. **Function calling migration** — GPT-4o tool use replaces if/elif intent routing. Single biggest architectural improvement.
7. Move images to S3/R2
8. Add Redis (cache generations, session state, rate limits)
9. Background job queue (Celery/ARQ) for CV + generation
10. Decompose MiraController into handler modules

### Phase 3: Build the Taste Engine (June-August 2026)

11. Train lightweight scoring model on feedback data (replace GPT-4V → <1s, 90% cost cut)
12. Build rich taste graph from compatibility data
13. Structured evaluation framework (automated outfit quality measurement)
14. Context modifiers ("work me" vs. "weekend me")
15. Signature item detection

### North Star

```
iOS App → API Gateway → Event Bus (all actions captured)
    ↓
Eura Agent (function-calling, stateful, learning)
    ↓                    ↓                  ↓
Generation Service   Taste Engine      Mart Service
(scoring model)      (taste graph)     (taste expansion)
    ↓                    ↓                  ↓
PostgreSQL + pgvector   Redis            Object Storage
```

---

## 16. Appendix: File Reference

### Critical Backend Files

| File | Lines | Role |
|------|-------|------|
| `controller/mira_controller.py` | 4,621 | Main orchestration — DO NOT MODIFY pre-TF |
| `methods/generation.py` | 4,778 | Outfit generation — DO NOT MODIFY pre-TF |
| `services/storage/closet_db.py` | 1,900 | All DB operations — DO NOT MODIFY pre-TF |
| `services/visualization/collage.py` | 991 | Collage renderer (NEW, shipped) |
| `methods/rating.py` | 1,151 | Hybrid scoring |
| `services/llm/openai_client.py` | 638 | GPT-4o/4V integration |
| `services/computer_vision/fashion_clip.py` | 425 | FashionCLIP embeddings |
| `services/pinterest/sync.py` | 1,270 | Pinterest background sync |
| `api/routes/tracking.py` | 1,107 | Analytics tracking |
| `api/routes/pinterest.py` | 803 | Pinterest OAuth + boards |
| `services/styling_profile/scoring.py` | 720 | Profile scoring |
| `controller/intent_classifier.py` | 321 | 28 intents, fast-path for chat |

### Critical Frontend Files

| File | Size | Role |
|------|------|------|
| `screens/OutfitLabScreen.tsx` | 59 KB | Build + calendar |
| `screens/MartScreen.tsx` | 58 KB | Shopping recommendations |
| `screens/LiveScreen.tsx` | 51 KB | Core experience: voice + text + bridge + auto-mode |
| `screens/ClosetScreen.tsx` | 42 KB | Wardrobe management |
| `screens/TasteProfileScreen.tsx` | 37 KB | Pinterest + taste display |
| `hooks/useLiveKit.ts` | 29 KB | LiveKit lifecycle + outfit data |
| `hooks/usePostOnboardingBridge.ts` | 22 KB | Bridge state machine |
| `hooks/useAddMode.ts` | 16 KB | Photo capture pipeline |

### Voice Agent

| File | Lines | Role |
|------|-------|------|
| `livekit/agent.py` | ~1,400 | Voice agent + progress masking |
| `livekit/auto_capture.py` | 785 | Auto-capture pipeline (NEW, shipped) |

---

*This report reflects the actual codebase as of March 17, 2026. All implementation status was verified by reading source files, not relying on documentation which may be stale. Feature statuses were confirmed from actual code presence, not TODO lists.*
