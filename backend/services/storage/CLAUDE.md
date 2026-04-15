# Backend Services — Storage (PostgreSQL + pgvector)
<!-- Last verified: 2026-04-15 -->

The single source of truth for everything Eura persists: users, closet items (with FashionCLIP embeddings), outfits, conversational entries, raw session logs, taste ledger, outcome logs. Every other module reads/writes via this layer.

## Layout
```
storage/
├── closet_db.py   (2,257 lines)  — 🔴 ClosetDatabase: ThreadedConnectionPool + all CRUD
├── schema.sql                    — 🔴 Canonical schema (don't edit; add migrations instead)
├── admin.py        (~270 lines)  — CLI: stats / dump / clear
└── __init__.py                   — Exports ClosetDatabase
```

Migrations live in `backend/migrations/*.sql` and run on startup via `api/main.py` lifespan.

## Core Tables (read this before adding any feature)
| Table | Purpose | Notes |
|---|---|---|
| `users` | accounts, gender_preference, style_dna JSONB | UUID PK |
| `closet_items` | camera-confirmed items | `image_embedding vector(512)` (FashionCLIP), `semantic_data JSONB`, `lifecycle_state` |
| `conversational_entries` | wardrobe knowledge from conversation ("I have a navy blazer") | append-only, no photo |
| `raw_session_logs` | every turn of every session | future training data, never queried at runtime |
| `distilled_sessions` | Haiku summaries | feeds Tier 1/Tier 2 memory |
| `outfits` + `outfit_items` | generated outfits | score, reasoning, preview_image |
| `outfit_outcomes` | wear/save/dismiss state machine | highest-quality taste signal |
| `product_library` | Mart + inspo products | FashionCLIP-embedded, affiliate links |
| `inspo_swipes` | inspo card swipes | taste signal stream |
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
- **Embeddings are 512-dim FashionCLIP vectors** stored as `pgvector`. Use `<#>` (negative inner product) with `ivfflat` indexes — fastest for normalized embeddings.
- **JSONB writes** use `Json(dict)` (psycopg2.extras) for proper escaping.
- **Lifecycle transitions** are validated:
  ```
  ACTIVE  ↔ ARCHIVED
  ACTIVE/ARCHIVED → OFFBOARDING → REMOVED
  REMOVED is terminal
  ```
  Use `update_lifecycle_state(item_id, new_state)` — raises on invalid transition.

## Connection Pool
Module-level `ThreadedConnectionPool(min=2, max=20)`. Created once on first `ClosetDatabase()`. The context manager checks out and returns connections — don't manually open `psycopg2.connect()`.

Railway kills idle connections at 120-300s, so keepalive params are set in the pool config.

## Pre-Change Checklist
- [ ] Adding a column? Create a migration in `backend/migrations/NNN_description.sql` and add it to `migration_files` in `api/main.py`. Never edit `schema.sql` directly.
- [ ] Adding a method? 22+ files import `ClosetDatabase` — additive changes only. Don't change existing method signatures without grepping consumers.
- [ ] Adding a table for the GRWM product (e.g. session FSM state)? Default to **append-only** for behavioral data — distillation can clean up later. Don't lose raw signals.
- [ ] Vector indexes use `lists = 100` — fine up to ~100K items; tune later.

## Eura context
- **Wardrobe knowledge vs closet entries**: `conversational_entries` are fuzzy ("grey boots"); `closet_items` are camera-confirmed with embeddings. Both inform Eura's coaching. Don't conflate them.
- **Outcome logging is the highest-signal taste data.** Treat `outfit_outcomes` like sacred — never delete, never silently overwrite.
- The `style_dna` JSONB on `users` is editable by user during onboarding only. Post-onboarding, drift detection updates it via session distillation.

## Pitfalls
- `closet_db.py` is 2,257 lines because it's a single class with all CRUD. Splitting it would be nice, but every consumer imports `ClosetDatabase` — refactor carefully.
- Old items (pre-FashionCLIP migration) may have NULL embeddings. Always handle that case.
- `RealDictRow` results look like dicts but mutations don't persist to DB. Re-query if you need fresh state.
- Synchronous psycopg2 — async migration is on the wishlist but not blocking anything yet.
