# Backend Services — Storage (PostgreSQL + pgvector)
<!-- Last verified: 2026-09-08 -->

The single source of truth for everything Eura persists: users, conversational entries, raw session logs, distilled sessions, taste ledger, outcome logs, product library. Every other module reads/writes via this layer.

**Phase 0 (May 2026)** severed routing into the *user-facing* closet-management pipeline. The `closet_items` table remains in the schema and historical rows are still readable. Per the internal-closet ratification (#264 D1, 2026-07-02), `closet_items` is the **extended unified store** for the silent two-track wardrobe model (seen / heard / bought), reached via **add-only `ALTER TABLE` migrations** (e.g. `source`, `confidence`, `last_referenced_at`, url columns) — not a fresh table. It is no longer treated as frozen legacy; extend it only through additive migrations (never edit `schema.sql` in place).

## Layout
```
storage/
├── closet_db.py                 — 🔴 ClosetDatabase: ThreadedConnectionPool + all CRUD
├── s3_storage.py                — 🟡 S3 upload/delete for garment crops
├── schema.sql                    — 🔴 Canonical schema (don't edit; add migrations instead)
├── admin.py        (~270 lines)  — CLI: stats / dump / clear
└── __init__.py                   — Exports ClosetDatabase
```

Migrations live in `backend/migrations/*.sql` and run on startup via `api/main.py` lifespan.

## Core Tables (read this before adding any feature)
| Table | Purpose | Notes |
|---|---|---|
| `users` | accounts, gender_preference, style_dna JSONB | UUID PK |
| `closet_items` | Unified internal-closet store (seen / heard / bought) per #264 D1 — camera-confirmed items today, extended via add-only ALTERs | `image_embedding vector(512)` (FashionCLIP), `semantic_data JSONB`, `lifecycle_state`. Extend only via additive migrations; historical reads unaffected |
| ~~`conversational_entries`~~ | **DROPPED by migration 049.** Heard items moved to `closet_items` with `source='heard'` (PR #308), carrying `confidence` with read-time decay and a FashionCLIP `text_embedding`. | |
| `raw_session_logs` | every turn of every session | future training data, never queried at runtime |
| `distilled_sessions` | Haiku summaries | feeds Tier 1/Tier 2 memory |
| `outfits` + `outfit_items` | generated outfits | score, reasoning, preview_image |
| `outfit_outcomes` | wear/save/dismiss state machine | highest-quality taste signal |
| `product_library` | Mart + inspo products | FashionCLIP-embedded, affiliate links |
| ~~`inspo_swipes`~~ | **DROPPED by migration 044**, along with `inspo_outfits`/`inspo_item_taps`, `api/routes/inspo.py` and `services/product_library/inspo.py`. The Mart feed replaced the inspo surface. | |
| `verdict_artifacts` | the structured one-look verdict (055-059) | written by `services/reasoner/` |
| `turn_records` | per-turn record (053) | |
| `local_products` | Shopify local index (054) | synced by `.github/workflows/shopify-sync.yml` |
| `voice_tickets` | voice card tickets (068) | |
| `user_feedback` | in-app tester feedback (070) | |
| `onboarding_accumulator` | voice onboarding state (060) | |
| `style_signals` | Pinterest pins + style refs | 50-cap per user |
| `mart_events` | shopping interaction tracking | event_type, gap_id |
| `user_style_dna` | extracted style DNA | source: pinterest/manual/computed |
| `refresh_tokens`, `password_reset_tokens` | auth |  |

## Conventions
- **Always use the context manager**:
  ```python
  with db.get_connection() as conn:
      cursor = conn.cursor()  # RealDictCursor
      cursor.execute("SELECT ... WHERE user_id = %s", (user_id,))
  # auto-commits on success, rolls back on exception
  ```
- **Always parameterize**: `%s` placeholders only — never f-strings in SQL (injection risk).
- **Always scope by `user_id`**: no cross-user reads. Cascading deletes enforce isolation.
- **Embeddings are 512-dim FashionCLIP vectors** stored as `pgvector`. Use `<#>` (negative inner product) with **HNSW** indexes (`m=16, ef_construction=64`) — migration `017_add_vector_hnsw_indexes.sql` replaced the original `ivfflat` indexes; HNSW is what's live through the current head, migration 070, and in `schema.sql`.
- **JSONB writes** use `Json(dict)` (psycopg2.extras) for proper escaping.
- **Lifecycle transitions** are validated:
  ```
  ACTIVE  ↔ ARCHIVED
  ACTIVE/ARCHIVED → OFFBOARDING → REMOVED
  OFFBOARDING → ARCHIVED ("changed mind")
  REMOVED is terminal
  ```
  Use `update_lifecycle_state(item_id, new_state)` — raises on invalid transition.

## Connection Pool
Module-level `ThreadedConnectionPool(minconn=2, maxconn=30)`. Created once on first `ClosetDatabase()`. The context manager checks out and returns connections — don't manually open `psycopg2.connect()`.

Railway kills idle connections at 120-300s, so keepalive params are set in the pool config.

## Pre-Change Checklist
- [ ] Adding a column? Create a migration in `backend/migrations/NNN_description.sql` and add it to `migration_files` in `api/main.py`. Never edit `schema.sql` directly.
- [ ] Adding a method? 22+ files import `ClosetDatabase` — additive changes only. Don't change existing method signatures without grepping consumers.
- [ ] Adding a table for the GRWM product (e.g. session FSM state)? Default to **append-only** for behavioral data — distillation can clean up later. Don't lose raw signals.
- [ ] Vector indexes use HNSW's `m=16, ef_construction=64` (not `lists`, an ivfflat-only parameter that no longer applies post-migration-017) — fine at current scale; tune later.

## Eura context
- **Wardrobe knowledge** lives in `closet_items` — seen (camera), heard (`source='heard'`, since mig 049 replaced `conversational_entries`) and bought. `known_facts` is identity-only. Per #264 D1, `closet_items` is being revived as the unified seen/heard/bought internal-closet store (extended via add-only ALTERs), not a frozen legacy table — still silent/internal, never a user-facing upload surface.
- **Outcome logging is the highest-signal taste data.** Treat `outfit_outcomes` like sacred — never delete, never silently overwrite.
- The `style_dna` JSONB on `users` is editable by user during onboarding only. Post-onboarding, drift detection updates it via session distillation.

## Pitfalls
- `closet_db.py` is very large because it's a single class with all CRUD. Splitting it would be nice, but every consumer imports `ClosetDatabase` — refactor carefully.
- Old items (pre-FashionCLIP migration) may have NULL embeddings. Always handle that case.
- `RealDictRow` results look like dicts but mutations don't persist to DB. Re-query if you need fresh state.
- Synchronous psycopg2 — async migration is on the wishlist but not blocking anything yet.

## One migrations directory, not two
`backend/migrations/*.sql`, registered in the `migration_files` list in `api/main.py`, is the
ONLY set the app runs. A second, unnumbered `services/storage/migrations/` used to exist holding
`add_onboarding_columns.sql`; the runner never read it, its three columns were already in
`schema.sql`, and it was deleted in the post-TestFlight cleanup. Do not recreate it.
`tests/test_migration_registry.py` fails the build if a .sql lands in `migrations/` unregistered.
