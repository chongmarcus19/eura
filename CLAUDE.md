# Eura
<!-- Last verified: 2026-09-08 -->

Eura is a voice-first, taste-first AI style coach for iOS. Users tap a button to
talk to her, and she explicitly looks through the camera only when invited
("Eura, look at this" / "rate me"). She learns taste through conversation —
there is no closet for the user to populate or manage (Eura keeps an internal
wardrobe model she never surfaces). The codebase still uses "Mira" in many filenames.

The product's center of gravity is the **fashion knowledge layer** — stylist-level
judgment about proportion, color, occasion, layering, and brand positioning. That
layer is what makes Eura visibly better than ChatGPT from session one.

`docs/plans/EURA_CLAUDE_CODE_PLAN.md` is the long-form plan; `EURA_PRODUCT_ROADMAP.md` at the
repo root is the current product roadmap. `docs/README.md` indexes the rest.

## Do Not Modify Without Explicit Ask

### Active high-risk files
Critical, in active use, affect multiple systems. Never edit as a side effect of adjacent work:
- `backend/controller/mira_controller.py` — the orchestration router, and the largest module in `controller/`
- `backend/controller/handlers/` (6 handler mixins + `__init__.py`) — the largest live surface in the backend
- `backend/prompts/eura_coaching_system.py` (coaching system prompt — taste identity, phrasing discipline)
- `backend/controller/response_rewriter.py` — post-processes every coaching response; larger than
  `mira_controller.py` and the biggest file in the repo
- `backend/controller/coaching_keywords.py` — shared keyword surface on the coaching path
- `backend/api/routes/hume.py` — the production CLM endpoint (see below); grew ~3.5x since this
  list was written
- `backend/services/llm/persona_client.py` — the actual coaching client
- `backend/services/mart/harness/mart.py` — the Mart harness, one of the largest files in the repo
- `backend/api/auth.py` — JWT auth, password hashing, rate limiter
- `backend/services/storage/closet_db.py` — `ThreadedConnectionPool` (minconn=2, maxconn=30), all DB access
- `backend/services/storage/schema.sql` (base DB schema — NOTE: no longer fully canonical; missing tables added by migrations 027+ such as `raw_session_logs`, `distilled_sessions`, `product_library`, `verdict_artifacts` (055-059), `voice_tickets` (068) and `user_feedback` (070). NB `conversational_entries` was added by 027 and later DROPPED by 049 — heard items now live on `closet_items` (`source='heard'`). Treat `migrations/*.sql` as the source of truth for current schema state, not this file alone. Latest is `070_add_user_feedback.sql`; `backend/migrations/` is the ONLY migrations directory the app reads.)
- `backend/migrations/*.sql` (applied migrations)
- `backend/api/routes/hume.py` — PRODUCTION CLM endpoint + WebSocket sidecar (mounted in the main app; this is what the phone hits via Railway). This is now the ONLY CLM/sidecar implementation — the standalone `hume/` variant on port 8100 was deleted (nobody ran it, and it silently drifted from prod).

### Dormant files
Routing-severed or retired. Do not modify because they're not in active use, not because they're load-bearing:
- `backend/methods/generation/` (9 modules + `__init__.py`, ~6,970 lines — outfit generation pipeline). **Dormancy is by ROUTING, not by a gate.** There is no runtime gate over this package — the only flag in it is `USE_SCORECARD_GENERATION` (`__init__.py`), which picks between two scorers and defaults ON. Individual symbols stay reachable through top-level imports in the handlers, and one of them (`suggest_complementary_items`) ran on a live prod turn on 2026-09-02 for 117 seconds before that call site was deleted. Treat "dormant" as "no user phrase routes to the pipeline", and check the call site before assuming a symbol here is cold.
- `backend/methods/outfit_scorecard.py` — outfit quality evaluation; dormant

## Architecture
```
iOS App (Expo/React Native)
    ↓ REST (https://api.eura.style)
    ↓ Button-activated mic (no wake word, no always-on)
    ↓ Camera invoked explicitly per request (no continuous capture)
FastAPI Backend (port 8000)
    ├── api/routes/             17 route modules (HTTP interface)
    ├── controller/             Intent classification, session state, response formatting
    ├── prompts/                Coaching system prompts (eura_coaching_system.py)
    │                           + fashion_reasoning.py (structured fashion knowledge — live)
    ├── services/fashion/       Fashion knowledge layer (LIVE — center of gravity): curated
    │                           corpus (knowledge_selector + knowledge_store, 333 entries),
    │                           brand_graph, and Tavily live-search enrichment (web_enrichment)
    ├── services/computer_vision/   Invocation-only camera scoring (gpt-4o-mini on explicit camera invoke)
    │                           + fire-and-forget wardrobe extraction into the internal closet
    ├── services/reasoner/      Structured read/verdict pipeline (16 modules) — with
    │                           prompts/reasoner_advisor.py, this is where the fashion
    │                           judgement now actually runs. Writes verdict_artifacts.
    ├── services/mart/          Shopping surface: harness/, retrieval/, taste-alignment
    │                           scoring, source quality, no-repeat windowing
    ├── services/closet/        Internal wardrobe model — extract/dedup/confidence/persist
    ├── services/onboarding/    Voice-first onboarding arc (quiz_taste, voice/)
    ├── services/voice/         Voice tickets, warmkeeper, preparation
    ├── methods/                Fashion AI logic (generation pipeline dormant — see "Dormant files")
    ├── services/storage/       PostgreSQL + pgvector (ThreadedConnectionPool)
    ├── services/llm/           OpenAI / Gemini / Anthropic clients, task-routed via model_router
    └── (also) agent/ apple/ color_analysis/ hume/ mart_cache/ memory/ observability/
        outfit_candidates/ photo_grading/ pinterest/ product_library/ research/ shopify/
        sim/ styling_profile/ sysmodel/ taste/ weather/    — 27 service packages in all

MCP servers (backend/*_mcp/, 8 of them)
    board_mcp brand_mcp closet_mcp eura_mcp knowledge_mcp mart_mcp sandbox_mcp sysmodel_mcp
    → mart_mcp/server.py is one of the largest files in the repo. These reach production
      data; see PR #720 (security/mcp-prod-write-guard) before extending them.

Hume EVI Voice
    → CLM endpoint + WebSocket sidecar: api/routes/hume.py (mounted in the main
      FastAPI app — what Railway runs). This is the only implementation; the standalone
      hume/ variant on port 8100 was removed (verified gone).
    → CLM wraps MiraController.process_user_request()
    → Coaching LLM is OpenAI gpt-5.6-terra, with Claude Sonnet 4.6 as the rollback (see services/llm/model_router.py)
    → Hume handles STT/TTS/VAD as a single service
```

Voice transport runs on Hume EVI. The previous LiveKit + Deepgram STT + OpenAI TTS + Silero VAD stack has been retired; the `livekit/` directory is gone from the tree and from git.

Computer vision is **invocation-only** — there is no continuous CV pipeline and no passive capture. The camera turns on for a 2–3 second window when the user explicitly asks ("Eura, look at this" / "rate me"), one follow-up look is allowed, then it's off. On each invocation a **fire-and-forget background pipeline** segments the visible garments (SegFormer/u2net) and FashionCLIP-embeds each crop into the **internal closet** (see Key Product Decisions) — full frames are discarded, only per-garment crops persist, and this never blocks the voice path.

## Roadmap

> **Two "Phase" namespaces exist and they are unrelated.** The **product** phases below are
> lettered A-F. The **engineering wave** rounds (Phase E-K wave reports in `docs/analysis/` and
> `docs/plans/`) are a different, later series that has already run past K. When a doc says
> "Phase F", check which series it means.

Current phase priorities. Where work is happening now:

1. **Phase A — Foundation:** ✅ Shipped (taste identity, phrasing discipline)
2. **Phase B — Fashion Knowledge:** 🔄 Current priority (`services/fashion/`, `prompts/fashion_reasoning.py`)
3. **Phase C — Visual Output + Mart v1:** 🔄 In progress, not "Next" — `mart_router` is live in `api/main.py`; `services/mart/` (harness, sim, cache) has dozens of shipped increments (taste-alignment scoring, source-quality stage, open-web-primary shop path, no-repeat windowing)
4. **Phase D — Camera Invocation:** ✅ Live, not "Next" — the invocation loop (she invokes → camera opens → frame arrives → she coaches it) is wired end-to-end through `MiraController`; `extract_seen_items` (`services/closet/extract.py`) is the current pipeline; `cv_gate.py` has been deleted. NOTE (2026-07-14): `camera_active` — the "Camera Mode" flag gating the speculative/parallel scoring path — was NOT actually set by anything in prod until the frame-arrival wiring in `controller/camera_transport.receive_invocation_frame`. Camera Mode is now entered when a photo lands and left when the sheet closes; earlier claims that "the FSM flips it from the transcript" were wrong.
5. **Phase E — Proactive Outreach:** 🔄 Initial slice shipped 2026-07-05, not "Planned" — Eura proactively offers to shop a wardrobe gap and routes a bare confirm to a real product search (commits `97fb64e`, `6db97b6`, board "Problem 6")
6. **Phase F — Expand to Women:** Planned (post-validation). `gender_preference` plumbing is
   already live (`api/models.py`, `api/routes/mart.py` defaults men-first).

### Shipped since this roadmap was last revised, and not represented above
- **Voice-first onboarding arc** — `api/routes/onboarding.py`, `services/onboarding/`,
  migrations 060/061/063, `frontend/src/hooks/useOnboardingBeats.ts` and
  `frontend/src/components/onboarding/`.
- **External TestFlight release** (PRs #625, #656, #676, #679).
- **Tester feedback sheet** — migration 070, `api/routes/feedback.py`, `FeedbackRow.tsx`.
- **Voice cards / voice tickets** — migration 068, `api/routes/voice.py`, `services/voice/`.
- **Weather** — `services/weather/`, migrations 065/066, `WeatherGlance.tsx`.
- **Reasoner + verdict artifacts** — `services/reasoner/`, `prompts/reasoner_advisor.py`,
  migrations 055-059. The verdict went from an offline instrument to wired and narrated.
- **Security/audit round** — PRs #713, #718, #720; see `docs/security/`.

## Key Product Decisions
Resolved decisions that should shape suggestions and design:

- **Taste-first, not closet-first.** No *user-facing* closet — no uploads, no inventory grid, no wardrobe UI the user ever sees or manages. Internally Eura keeps a two-track wardrobe model: **seen items** (camera reads → segmented crops + FashionCLIP embeddings in `closet_items`) and **heard items** (conversation → lightweight text records, separate from `known_facts`). Mart purchases are bought-source closet items at highest confidence.
- **Internal closet: design ratified (2026-07-02), build pending.** Seen-items schema settled (`closet_items`: description, role, category, source seen/bought, confidence with decay, color[], brand, status active/no_longer_owned, S3 crop, FashionCLIP `VECTOR 512`). Heard items are persisted on `closet_items` with `source='heard'` (PR #308) — carrying a `confidence` column with read-time decay and a FashionCLIP `text_embedding`; the earlier `conversational_entries` table (mig 027) was DROPPED in mig 049. Looks integration deferred ("look minus closet = shopping list", but separable). Users never see it.
- **Fashion knowledge layer is the product's center of gravity.** Structured as conditional decision trees with exceptions (not prose). Highest build priority.
- **Explicit camera invocation (Meta Ray-Ban model)**, not continuous capture. Camera off by default; clear UI signal when active.
- **Button-activated voice**, not wake word. No "Hey Eura," no always-on mic.
- **A2 positioning:** relationship at the door, discovery inside.
- **Men-first launch** (under validation via interviews).
- **Wardrobe learning is silent and internal, two-track** — seen (camera, structured + visual) and heard (conversation, text-only). No user-facing ingestion or management surface.
- **Visual artifacts are fire-and-forget** — never block voice on card rendering.

## Development Commands
```bash
# One-time per clone — enables the curated-data guard (see "Curated data" below)
git config core.hooksPath .githooks

# Backend
cd backend && uvicorn api.main:app --reload --host 0.0.0.0 --port 8000

# Frontend
cd frontend && npx expo start          # Dev server
cd frontend && npx expo run:ios        # iOS Simulator (required for native audio)

# Hume CLM + sidecar are served by the main backend (api/routes/hume.py) —
# no separate process. Point Hume's CLM at the backend's /chat/completions.

# Tests — `make gates` is the real gate (backend + harness + reachability).
# It uses backend/.venv311 (Python 3.11). There is no backend/.venv; the old
# 3.9 one was removed because it silently fails.
make gates                             # everything
cd backend && .venv311/bin/python -m pytest tests/        # backend only (~13,200 tests)
cd frontend && npm test                # the 16 node:test suites
# NOTE: harness/tests/ (85 files, ~468 tests) is NOT reachable by CI —
# an invoked local target is the whole mitigation. See the Makefile header.

# Health check
curl http://localhost:8000/health

# Backend only, despite the name
./build_and_run.sh start
```

## Testing against the real backend (MCP servers + EC2 harness)
Unit tests are not the only gate. Every session can exercise the **real Eura backend** — prefer
that over reasoning from code when validating a fix.

- **`backend/.env` points at the production database.** Python run with `backend/.venv311/bin/python`
  from `backend/` reads real users, drops and sessions. Reads are safe; any write is a prod write —
  confirm before writing, and pin writes to the row version you read.
- **MCP servers** (configured in Claude Desktop, `~/Library/Application Support/Claude/claude_desktop_config.json`,
  all `backend/.venv311/bin/python -m <pkg>.server` with `PYTHONPATH=backend/`):
  - `eura-profile-injection` (`eura_mcp`) — drive the real `MiraController`: `set_profile`,
    `set_scenario`, `send_message`, `inspect_state`, `set_camera`, `inject_verdict`, `end_session`.
  - `eura-sandbox` (`sandbox_mcp`) — sandbox users over multi-day arcs: `sandbox_create`,
    `sandbox_coach`, `sandbox_feed`, `sandbox_react`, `sandbox_arc_report`.
  - `eura-mart-harness` (`mart_mcp`) — the Mart engine: `run_spec`, `compare_engines`, `feed`,
    `blended_feed`, `mart_surface`, `mart_sim`, shop/feed reports.
  - `eura-board` (`board_mcp`) — the planning board, Drive, and `inspect_*` pipeline probes.
  - `eura-harness` (`harness/remote_mcp`) — the EC2 box: `start_ec2`, `run_coach`, `run_scenario`,
    `run_onboarding`, `run_latency_trial`, `list_runs`, `get_transcript`, `release_box`, `stop_ec2`.
- **Claude Code sessions do not get these as tools** unless the repo has an `.mcp.json`. Without
  one, import the tool function and call it directly — the `@mcp.tool()` functions are plain
  (mostly async) functions: from the repo root, `PYTHONPATH=backend:. backend/.venv311/bin/python`
  then `from eura_mcp import server` / `from harness.remote_mcp import server`. Same code, same data.
- **Two traps.** The MCP servers run the **main tree** and snapshot code at process start, so they
  never see a worktree branch or an edit made after they started — check before trusting a result.
  And they reach production data: read PR #720 (`security/mcp-prod-write-guard`) before extending them.

### EC2 harness — bigger tests without spending Claude tokens
The box (`harness/`, instance in `.env.harness`) runs the same harness available locally; its
advantage is **token economy**: a local persona model (Qwen3-VL 8B on vLLM) plays the user, so a
multi-turn wave costs only Eura's own model spend. Use it for multi-turn coaching arcs, onboarding
runs, latency trials and anything with many turns; iterate on single turns locally.
- `run_coach(ref=...)` checks out a **pushed branch** (`git checkout -B <ref> origin/<ref>`) — not a
  tag, not local-only commits. Push first, then verify the box's checkout before trusting a wave.
- The box stays on whatever ref it last fetched; the next run inherits it.
- Results land in **Drive**, not `harness/runs/`: `list_runs` + `get_transcript(run_id, "scorecard.json")`.
  Read the shipped scorecard; never re-derive it locally.
- `release_box` / `stop_ec2` when done.

## Critical Conventions

### API Response Contract
Every backend endpoint returns this shape. Do not change field names — the iOS app depends on them:
```json
{"success": true, "data": <T | null>, "error": <string | null>}
```
Errors include an `X-Error-Code` header for frontend error handling.

### Authentication
All protected endpoints use FastAPI dependency injection:
```python
@router.get("/endpoint")
async def my_endpoint(current_user: dict = Depends(get_current_user)):
    user_id = current_user["user_id"]
```

### Database Access
Always use the context manager (auto-commit on success, auto-rollback on exception):
```python
db = ClosetDatabase()
with db.get_connection() as conn:
    cursor = conn.cursor()  # RealDictCursor
    cursor.execute("SELECT ... WHERE user_id = %s", (user_id,))
```
**Never** use f-strings in SQL. Always `%s` parameterized queries. Always scope by `user_id`.

## EC2 Dual-Instance Setup
Two parallel Eura instances share this EC2 and PostgreSQL:
- `/home/ubuntu/<founder>/Mira` — one checkout per founder

## Curated data — travels alone, never as a passenger
`backend/services/fashion/data/brand_graph.jsonl` and `entries.jsonl` are **human-vouched**.
The vouching gate was originally "their PRs (`#215`, `#246`) stay open until a human has vetted
the additions". **Both PRs are now CLOSED, so that half of the mechanism no longer exists.** What
still enforces the rule is the pre-commit hook and the CI **Curated Data Guard** job described
below. Re-establish an explicit human gate, or accept that the hook and CI job are the whole of it.

Related and unresolved: `brand_graph.jsonl` is 156 rows — 105 `unvetted`, 51 `cc_generated`,
**zero vetted**. The hand re-vet has not started, so "vouched" is currently a schema field with
no human behind it. Tracked in `docs/EURA_OPEN_FINDINGS.md`.

The trap: `brand_edge_merge` writes into the **tracked** file in place, so the vouched file
and the working file are the same file. On 2026-07-06, `f9a9192` — a commit about the sandbox,
on `fix/sourcer-footwear` — swept both data files in alongside nine other files. 74 unvouched
brands and 2 un-vetted fit rules went live for eight days, and it wiped the accessory curation
from `e9bafbf` on the way in: `belts` went to **zero brands graph-wide**, so Eura stopped
believing anyone made a belt.

Every brand row also carries a `provenance` block (`backend/services/fashion/brand_provenance.py`):
`source` (founder_authored | auto_imported | cc_generated | unvetted) plus `vetted_by`/`vetted_at`
for the human pass. `brand_graph_merge` stamps every new row automatically — a brand cannot land
unlabelled. All 105 pre-existing rows read `unvetted` on purpose; they are being re-vetted by hand
(`python -m services.fashion.brand_provenance --list` is the worklist).

Two guards now enforce **data travels alone**:
- `.githooks/pre-commit` — refuses to commit either file unless you're on a
  `brand-graph-update-*` / `knowledge-rules-update-*` branch. Needs the one-time
  `git config core.hooksPath .githooks` above.
- CI job **Curated Data Guard** — backstop for un-installed hooks. Fails any PR where these
  files change *alongside* non-data files. A data-only diff on any branch is fine.

## Database Migrations
SQL files in `backend/migrations/`. Auto-run on startup via `api/main.py` lifespan.
To add a new migration:
1. Create `backend/migrations/NNN_description.sql`
2. Add the filename to `migration_files` list in `backend/api/main.py`
3. Tracked in `schema_migrations` table (idempotent)

## CI/CD
GitHub Actions workflow at `.github/workflows/ci.yml`. Runs on push/PR to `main`:
- **Curated Data Guard**: fails any PR where a curated data file changes alongside non-data files
- **Backend Lint**: `ruff format --check` is the hard gate; `ruff check` runs with `|| true`
- **System Model (anti-rot)**: regenerates `docs/system-model/` and fails if it drifts from the code
- **Backend Tests**: Python 3.11, PostgreSQL + pgvector, `pytest tests/`
- **Frontend Lint**: `prettier --check` + `eslint`
- **Frontend Type Check**: Node 20, `npx tsc --noEmit`
- **Frontend Tests**: `npm test` over `frontend/tests/*.mjs`

The daily `local_products` sync (`backend/scripts/sync_shopify_products.py`) ran as a scheduled GitHub Actions workflow while the product was live; it was removed when Eura shut down.

## Eura Improvement Principles

### Product principles
- **Fashion knowledge is the product** — Eura's coaching must be visibly better than ChatGPT from session one. The difference is conditionals, opinions, and taste-relative application, not generic advice.
- **Internal knowledge, no friction** — Eura builds wardrobe knowledge silently from camera reads and conversation; users never see, manage, or upload to an inventory. Every closet app in the space is failing because users won't populate the closet — Eura's closet is infrastructure, not a product surface. `known_facts` holds **identity facts only** (proportions, occupation, life context, style prefs); wardrobe items live in the internal closet, not `known_facts`.
- **Eura only looks when invited** — explicit camera invocation (Meta Ray-Ban model), never passive capture. Privacy is a competitive advantage.
- **Demonstrate taste, don't claim it** — daily outputs must pass the "would a real stylist say this?" test.
- **Phrasing discipline by confidence tier** (four tiers, driven by the internal closet):
  - Seen clearly (0.85+) → natural reference ("that navy blazer you showed me")
  - Bought (0.95) → full confidence ("the Taylor Stitch blazer")
  - Heard, recent (0.6–0.8) → hedged ("I think you have a navy blazer…")
  - Heard, stale / low-clarity (0.3–0.5) → not proactively referenced, but available for matching
  - `no_longer_owned` → never referenced; unknown → suggested ("try a navy blazer")
- **Visual artifacts are fire-and-forget** — never block the voice path on card rendering or Mart fetches.

### Engineering principles
- Instrument before optimizing — add logging before changing thresholds.
- Try a better prompt before a more expensive model. Coaching runs on OpenAI gpt-5.6-terra (task-routed via `services/llm/model_router.py`; was Gemini 2.5 Flash until 2026-05-08, Claude Haiku 4.5 until 2026-06-18, then Claude Sonnet 4.6 until 2026-09-17); photo reading on gpt-4o. Don't reach for a heavier model on the coaching path without a strong reason.
- Taste Ledger extraction is explicitly conservative — never infer preferences from occasion requests.
- Voice layer changes must ship with session-position verbosity awareness (first outfit = full explanation, subsequent = abbreviated, rapid iteration = minimal).

### Dormant — do not extend
- The dual scoring paths (`methods/generation/scoring.py` and `methods/outfit_scorecard.py`) and the blend ratio in `methods/generation/core.py` are unrouted and not in active use (unrouted — see "Dormant files"; there is no gate holding them back). Don't unify, tune, or extend them as side work.
- N-plan tracks targeting `livekit/` are obsolete — that stack has been retired.

Subdirectory CLAUDE.md files provide detailed context for high-complexity areas. Claude Code reads these automatically when working in those directories.
