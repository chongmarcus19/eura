# Eura

Eura was a voice-first, taste-first AI style coach for iOS, built by Marcus Chong and Wahab Akanbi
and shut down in December 2026. Users tapped a button to talk to her, and she looked through the
camera only when invited ("Eura, look at this"). She learned taste through conversation; there is
no user-facing closet (Eura keeps an internal wardrobe model she never surfaces).

This file is the engineering guide for the codebase: architecture, conventions, and the product
rules that code comments cite by name. Folder-level `CLAUDE.md` files hold package-specific detail.
Dated decisions live in [`docs/DESIGN_LOG.md`](docs/DESIGN_LOG.md).

## Architecture
```
iOS App (Expo / React Native)
    ↓ Button-activated mic (no wake word, no always-on)
    ↓ Camera invoked explicitly per request (no continuous capture)
FastAPI Backend (port 8000)
    ├── api/routes/             HTTP routes; api/routes/hume.py is the voice entry point
    ├── controller/             Intent classification, session state, prompt assembly, rewriter
    ├── prompts/                Coaching system prompt (eura_coaching_system.py) + reasoner prompts
    ├── services/fashion/       Fashion knowledge layer: curated corpus (333 entries),
    │                           brand graph, Tavily live-search enrichment
    ├── services/reasoner/      Staged photo-reasoning pipeline; writes verdict_artifacts
    ├── services/computer_vision/   Invocation-only camera scoring + background garment extraction
    ├── services/closet/        Internal wardrobe model: extract, dedup, confidence, persist
    ├── services/mart/          Shopping: retrieval, taste-alignment scoring, feed assembly
    ├── services/onboarding/    Voice-first onboarding arc
    ├── services/memory/        Session memory load/distill, identity facts, divestment
    ├── services/llm/           OpenAI / Anthropic / Gemini clients, task-routed via model_router.py
    ├── services/storage/       PostgreSQL + pgvector (ThreadedConnectionPool)
    └── methods/                Older fashion logic; methods/generation/ is dormant (see below)

MCP servers (backend/*_mcp/)
    Drive the real controller, Mart engine and pipeline probes from an agent, for testing.

Hume EVI
    → Hume handles speech-to-text, turn detection and text-to-speech.
    → Hume calls the backend as a custom language model: POST /chat/completions in
      api/routes/hume.py, which wraps EuraController.process_user_request().
    → A second WebSocket (the sidecar) carries photos and cards.
```

Computer vision is **invocation-only**. The camera opens for a 2–3 second window when the user asks,
one follow-up look is allowed, then it closes. Each invocation starts a **fire-and-forget**
background job that segments the visible garments (SegFormer) and FashionCLIP-embeds each crop into
the internal closet. Full frames are discarded, and this never blocks the voice path.

## Key Product Decisions
- **Taste-first, not closet-first.** No user-facing closet: no uploads, no inventory grid. Internally
  Eura keeps a two-track wardrobe model on `closet_items`: **seen** items (camera crops + FashionCLIP
  embeddings) and **heard** items (`source='heard'`, text from conversation). Mart purchases are
  `bought` items at the highest confidence.
- **The fashion knowledge layer is the center of gravity.** Structured conditional rules with
  exceptions, not prose. It is what makes the coaching better than a general chatbot.
- **Explicit camera invocation** (the Meta Ray-Ban model), never passive capture.
- **Button-activated voice**, not a wake word.
- **Men-first launch.** `gender_preference` plumbing exists for expanding later.
- **Visual artifacts are fire-and-forget.** Never block the voice path on card rendering or a Mart fetch.

### Phrasing discipline by confidence tier
Driven by the internal closet's confidence values:
- Seen clearly (0.85+) → natural reference ("that navy blazer you showed me")
- Bought (0.95) → full confidence ("the Taylor Stitch blazer")
- Heard, recent (0.6–0.8) → hedged ("I think you have a navy blazer…")
- Heard, stale / low-clarity (0.3–0.5) → not proactively referenced, but available for matching
- `no_longer_owned` → never referenced; unknown → suggested ("try a navy blazer")

### Conservative extraction
Taste extraction never infers a preference from an occasion request. "I need something for a
wedding" says nothing about what he likes. `known_facts` holds identity facts only (proportions,
occupation, life context, stated style preferences); wardrobe items live in the closet.

## Critical Conventions

### API response contract
Every endpoint returns `{"success": bool, "data": T | null, "error": str | null}`, with an
`X-Error-Code` header on errors. The iOS app depends on these field names; never remove a response
field.

### Authentication
Protected endpoints take `current_user: dict = Depends(get_current_user)` and scope every query by
`current_user["user_id"]`.

### Database access
Use the context manager (commits on success, rolls back on exception):
```python
db = ClosetDatabase()
with db.get_connection() as conn:
    cursor = conn.cursor()  # RealDictCursor
    cursor.execute("SELECT ... WHERE user_id = %s", (user_id,))
```
Never build SQL with f-strings. Always `%s` parameters, always scoped by `user_id`.

### Migrations
SQL files in `backend/migrations/` (the source of truth; `schema.sql` alone is not current). They run
on startup from `api/main.py` and are tracked in `schema_migrations`. To add one, create
`NNN_description.sql` and append it to `migration_files` in `api/main.py`.

### Curated data travels alone
`backend/services/fashion/data/brand_graph.jsonl` and `entries.jsonl` are curated by hand. A merge
tool writes into the tracked files in place, and once an unrelated commit swept unreviewed rows into
production. Two guards keep data changes in their own commits:
- `.githooks/pre-commit` refuses to commit either file outside a `brand-graph-update-*` or
  `knowledge-rules-update-*` branch (enable with `git config core.hooksPath .githooks`).
- The CI **Curated Data Guard** job fails any PR that changes these files alongside other files.

Every brand row carries a `provenance` block (`services/fashion/brand_provenance.py`) recording
where it came from and who vetted it.

## Engineering Principles
- Instrument before optimizing: add logging before changing thresholds.
- Try a better prompt before a more expensive model. Coaching ran on OpenAI GPT-5.6 Terra with
  Claude Sonnet 4.6 as the rollback (`services/llm/model_router.py`); each model switch followed a
  blind comparison on paired transcripts.
- Voice responses are verbosity-aware by session position: the first outfit gets a full
  explanation, later ones are abbreviated, rapid iteration is minimal.

### Dormant — do not extend
`methods/generation/` (the original outfit-generation pipeline) and `methods/outfit_scorecard.py`
are no longer routed from any user phrase. A few helpers in them are still imported by live code,
so check a call site before assuming a symbol there is unused.

## Development Commands
```bash
git config core.hooksPath .githooks        # once per clone: curated-data guard

cd backend && uvicorn api.main:app --reload --host 0.0.0.0 --port 8000   # backend
cd frontend && npx expo run:ios                                          # iOS simulator

make gates                                  # backend + harness + reachability tests
cd backend && python -m pytest tests/       # backend only
cd frontend && npm test                     # frontend suites
```
`harness/tests/` is not run by CI; `make gates` covers it.

## CI
`.github/workflows/ci.yml` runs on pushes and PRs to `main`: Curated Data Guard, backend lint
(`ruff format --check` is the hard gate), the system-model drift check
(`python -m services.sysmodel.generate --check`), backend tests on PostgreSQL + pgvector, frontend
lint (prettier + eslint), type check (`tsc --noEmit`) and frontend tests.
