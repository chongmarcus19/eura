# Eura Mart — Handoff after Slice 1 (for the next build chat)

**Status (2026-07-09):** all merged to `main`:
- **#338** Mart Convergence Slice 1 (the engine merge)
- **#341** Taste-aware cold-start Look selection + `scripts/reset_mart_drop.py`
- **#270** the look set (`data/eura_mart_looks.json`, 4 authored looks)

Read `EURA_MART_CONVERGENCE_PLAN.md` (the plan) and `EURA_MART_SLICE1_RESPONSE_CONTRACT.md`
(the §4.1c contract, still the source of truth for the response shape) before touching anything.

Your job: the three open issues in §3. Do **not** redo Slice 1.

## 0. ⚠️ Lane discipline — read this first

**Marcus ships into the mart ENGINE concurrently.** Do not modify
`harness/need_generator.py`, `harness/feed.py`, `harness/engine.py`, `harness/grader.py`,
`harness/looks_resolver.py`, or `mart_mcp/server.py`. He merged "Mart Pass A" and "Pass B P3"
during Slice 1 alone; `main` moves under you.

Put app-door changes in **`services/mart/mart_factory.py`** or **`services/mart/app_feed.py`**
(ours). That is exactly why taste-aware look selection lives in
`mart_factory.select_looks_for_taste` and not in `feed_blend.assemble_blend`. If an engine change
looks necessary, **surface it as a finding in the PR body** instead of editing his files.

Before pushing:
```bash
git diff origin/main...HEAD --name-only | grep -E "need_generator|mart_mcp|harness/(feed|engine|grader)"
```

**Two open PRs are NOT yours to merge** — they are living editorial review gates on the fashion
knowledge layer, and they update in place until approved: **#246** (knowledge rules, "awaiting
editorial vet") and **#215** (brand graph). They need founder judgment on fashion opinions, not a
code gate.

---

## 1. What Slice 1 actually did

The app's Mart and the `mart_mcp` tools were **two separate forks** sharing only `search_service.py`.
They are now **one engine, one config, one per-user state**:

```
   mart_mcp tools ──┐
   mart_surface  ───┼──▶  mart_factory.build_mart()  ──▶  services/mart/harness/  (the engine)
   sandbox sim   ───┤            (canonical config)              │
   app REST feed ───┘                                            ▼
                                            users.mart_state (JSONB, migration 043)
```

- `GET /mart/feed` no longer runs the inline `build_gap_feed`/`build_starter_feed` +
  `ClosetGapAnalyzer`. Those functions are now **dead code** still on disk (teardown is a
  separate gated PR — see §4).
- `services/mart/app_feed.py` is the ONE serializer harness-blend → app response.
- `services/mart/mart_factory.py` is the ONE construction point (config/ratio/look-set).
- Feed cadence = a **stable drop**: built once, persisted, served verbatim. It never rebuilds
  per app-open (CD #294 — a rebuild burns SerpAPI/LLM and advances the no-repeat window before
  the user has acted).
- The **first build runs in the background** (see §2, it's load-bearing).

---

## 2. Non-obvious things you must know (hard-won; don't rediscover)

1. **A real first drop takes ~50s** (need-gen LLM + a concurrent SerpAPI sweep + judge). The iOS
   client's `API_TIMEOUT` is **60000 ms** (`frontend/src/services/api/config.ts`). It was 83s
   before the fan-out in `feed.build_feed` was parallelized. **Never make the first build
   synchronous again.** The route returns `building: true` + an empty drop and a background task
   persists the real one; an in-flight guard (`_BUILDS_IN_FLIGHT` in `api/routes/mart.py`) makes
   it idempotent per user.
2. **⚠️ A shipped client that predates the `building` flag** will get `items: []` and render
   "No products available" until the user pull-to-refreshes. New frontend polls every 4s.
3. **CI is RED on `main` and always has been.** Three jobs fail identically on `main` and on any
   PR: `Backend Lint & Format` (33 pre-existing unformatted files), `Frontend Lint & Format`
   (`LiveScreen.tsx` fails prettier), `Backend Tests`. Only `Frontend Type Check` is green.
   **Do not treat red CI as your regression** — diff it job-for-job against `main` first.
4. **CI's Postgres has no schema/migration step.** Migrations only run inside `api/main.py`'s
   FastAPI lifespan, which tests never boot. That is why **81 backend tests fail on `main`**
   (`test_shop_for_item`, `test_taste_ledger`, `test_memories_routes`, `test_pinterest_routes`, …).
   **You cannot write a DB integration test that passes in CI.** Use fakes + a contract test
   (see `test_mart_feed_route.py::test_mart_state_migration_is_additive_and_registered`).
5. **The baseline:** `cd backend && source venv/bin/activate && pytest tests/ -q`
   → **82 failed, 22 skipped, 2 xfailed, across exactly 15 files.** Passing count may only go UP.
   Any *new* failure is yours. The venv is `backend/venv` (Python 3.12), NOT `.venv`.
   **It moved from 81/14 to 82/15** because PR #339 merged a failing test —
   `test_brand_graph_research.py::test_judge_brand_value_tier_real_but_not_vouch` fails on clean
   `origin/main`. Re-derive the baseline from `origin/main` in a worktree yourself; `main` moves.
6. **`ruff check` is advisory in CI (`|| true`); `ruff format --check` GATES** (and is already red).
   Format your own files; do **not** reformat files you didn't otherwise touch — `closet_db.py`
   and `api/main.py` are CRITICAL "do not modify without explicit ask" files.
7. **Mutation-test your guards.** The "stored drop is never rebuilt" test is only meaningful
   because forcing `state=None` makes it fail. Do the same for anything load-bearing.
8. Live smoke against real SerpAPI+LLM: `python scripts/smoke_mart_convergence.py` (costs money).
9. **The feed is a stable drop; there is no regen endpoint until Slice 2.** After changing the look
   set or engine config a user's stored drop is STILL served verbatim. Clear it with
   `python scripts/reset_mart_drop.py --email <you>` (`--dry-run` first); the next open returns
   `building: true` and rebuilds (~60s).
10. **Looks are live** (4 in `data/eura_mart_looks.json`). `mart_factory.select_looks_for_taste`
   narrows candidates by `taste_identity` BEFORE the engine resolves them: a cold user has no
   `mart_signals`, so without it `assemble_blend` ranks looks purely on `set_coherence` and an
   old-money user leads with a Streetwear look. Every candidate is fully resolved (a SerpAPI sweep
   per role) before the blend trims to `looks_count`, so `MART_LOOK_CANDIDATES` bounds real cost.

---

## 3. The three open issues — your work

### #4 (do this first — it's a latent bug, cheap now, painful later)
`conversational_entries` is mapped to the **wrong lane**.

- Migration `027_conversational_entries.sql` defines it as *"Wardrobe knowledge from conversation"*
  — things the user **owns** ("I have a navy blazer").
- `services/closet/profile.py::DbProfileReader.read_preferences()` reads
  `SELECT text FROM conversational_entries …` and it lands in `profile["preferences"]` — things
  the user **likes**.

Owning ≠ preferring. When the writer (#3) lands, "I have a navy blazer" becomes a *preference*,
biasing the feed toward buying **more** navy blazers, when owning one should **suppress** that gap
via `owns`. It is harmless *today* only because **nothing in the live product writes that table**
(only `eura_mcp/profiles.py` seeds it for test personas + one script).

**Fix:** route conversational entries into `owns` (they're heard wardrobe items), not
`preferences`. `compose_owns()` already composes the owns lines. Decide what, if anything, still
feeds `preferences` from conversation — after Slice 1, `preferences` is fed by
`user_style_dna.style_preferences` (see below), which is the correct "what they like" source.
Mind the confidence tiers in the root `CLAUDE.md` (heard items are hedged, 0.6–0.8).

### #3 — the heard-items writer (Marcus's lane; coordinate)
Nothing writes `conversational_entries` in the live product. Root `CLAUDE.md` says the heard-items
persistence layer is **TBD (Marcus)** — separate table vs. a new `memory_type`. Until it exists,
"what the user says in coaching" reaches the feed only through `users.taste_identity`, and
`flatten_taste_identity()` collapses that whole JSONB into **one string** (the anchor), so brand
mentions basically don't survive. **Do not build this without checking with Marcus first.**

### #1 — Slice 2: REST feedback endpoints + full shared state
Plan §4 Slice 2 + §7. The `Mart` object already implements all four signals; the app just can't
send them. This is what finally lets a 👍 record `toward[brand]` from the phone.

- `2a` persist the full ledger (already possible — `users.mart_state` holds the whole
  `Mart.snapshot()["ledger"]`; Slice 1 only exercises the `feed`/`turn`/`drops_shown` part).
- `2b` REST routes proxying `mart_surface` signals (typed feedback / positive / negative /
  interest / regen). Map is in plan §7.
- `2c` namespacing: real users = UUID `users` rows; personas only via seeded `test_*` rows.
- Gated by `EURA_MART_SURFACE_ENABLED` (this flag gates **only** Slice 2, not Slice 1).
- §6 concurrency: signal application needs `SELECT … FOR UPDATE`. Slice 1 deliberately left
  `save_mart_state` as last-write-wins because its only writer is the one-shot first build.

---

## 4. Loose ends found along the way (file these; don't silently absorb)

- **`user_style_dna.color_preferences.avoids`** is a color-*rejection* signal that **nothing
  reads**. `read_rejections()` only reads `dislikes_constraints`. Candidate follow-up.
- **The manual favorite-brands surface is now fully dead code**: the brand picker UI, the chip
  row, `/mart/brands*`, and the `user_favorite_brands` table. We deliberately stopped feeding it
  into the taste engine (founder call: brand affinity must be **learned**, not hand-curated —
  Eura already learns it implicitly via `apply_signal("positive")` → `toward[brand]`). Deleting
  the surface is its own PR.
- **The old inline Mart kitchen is dead code**: `build_gap_feed`, `build_starter_feed`,
  `gap_cache`, `_score_integration`, `_get_enriched_gaps*`, and the `GET /mart/feed/item/{id}`
  endpoint (the frontend no longer calls it — `mode` is pinned to `"starter"` precisely so
  shipped clients don't fire it). Teardown belongs to `EURA_PHASE0_CLEANUP_PLAN.md`'s
  map → classify → delete discipline.
- `api/routes/mart.py` still imports `MODE_THRESHOLD`/`GAPS_PER_PAGE`/`MAX_PAGE`, used only by
  the dead builders.

---

## 5. Locked decisions (do NOT relitigate)

- `need_generator` is the backbone. **Mart must work with ZERO closet signal, permanently** —
  the closet is optional enrichment, never a gate.
- Looks serialize as a **container** (`data.looks[]`), never flattened into `items[]` (CD #188).
- One stable drop, **no pagination** (`page:1`/`has_more:false` kept present but inert).
- `mode` is pinned `"starter"` — the safe member of the frozen `"starter"|"gap"` union.
- **Never remove a response field** (`api/CLAUDE.md`). Retired closet-gap fields (`gap_id`,
  `gap_title`, `mode`, `integration_score`, `best_pairings`, `outfit_unlock_count`) stay present
  with safe defaults.
- `product_id` must propagate — `mart_bookmarks` PK is `(user_id, product_id)`. It is carried
  through `feed._flat`, `looks_resolver._summary`, and `feed_blend.look_to_feed_entry`. A missing
  id gets a **stable** `syn_<sha1(title|source)>`.
- Style and color are **orthogonal axes** (#173/#223): style terms → `preferences`, color terms →
  `color_palette.best_colors`. Never mix.
- Season/weather = deferred.

---

## 6. Guardrails that will catch you

- `backend/tests/test_mart_app_contract.py` — parses `frontend/src/services/api/mart.types.ts`
  and asserts field **provenance**, not just presence. This is the guard against the drift class
  that killed `cv_gate`.
- `backend/tests/test_mart_feed_route.py` — the route's cadence contract (background build,
  in-flight guard, stored-drop-never-rebuilt, build-failure retry) + the migration-registration test.
- `backend/tests/test_mart_factory.py` — the canonical config + Mart-level cadence.
- Any change to `feed.build_feed` must keep the assembled feed **byte-identical** (results are
  consumed in `zip(needs, results)` order). `test_mart_frozen.py` is the tripwire.

## 7. Workflow

Four skills are installed in `~/.claude/skills/`: `/ship-ready` (the full pre-PR gate),
`/pre-pr-review`, `/validate-changes`, `/triage-review`. Run `/ship-ready` before opening a PR.
