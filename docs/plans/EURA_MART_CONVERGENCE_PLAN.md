# Eura Mart Convergence — Implementation Plan

**Status:** v3 (2026-07-08) — Fable reviews #1 + #2 folded in; verdict **GO** (sufficient spec for a
build chat, with the §10 step-0 caveat). Plan only, no implementation.
**Goal:** Make the app's Mart run on the **same engine** the `mart_mcp` tools run on, sharing
**one saved per-user state**, so refining the MCP tools + sims *is* refining the app.
**Companion:** `EURA_PHASE0_CLEANUP_PLAN.md` (frontend nav trim + the fork finding).

---

## 1. The goal in plain terms — two doors, one kitchen, one pantry

The mart engine (`services/mart/harness/`) is a **kitchen**. Today the `mart_mcp` tools are one
serving window into it (us + sims); the app has a *separate, older kitchen* (`api/routes/mart.py`)
making worse food. We tear down the old kitchen, give the app its **own window into the good one**,
and add a shared **pantry** (per-user saved state) both windows read/write.

```
   MCP tools ───▶   ONE engine (harness)   ◀───  app REST endpoint
  (simulate/dev)          │                        (the phone)
                          ▼
                 ONE saved state — the feedback ledger (JSONB on users)
              namespaced: real user_id (UUID)  vs  seeded test_* persona row
```

Payoff: simulate a full user journey in the MCP in seconds (no phone); same engine + same state +
same signals → it lands in the app for free.

---

## 2. Current state — the fork (why this is needed)

- **App path:** `MartScreen` → `mart.service` → REST `GET /mart/feed` → inline
  `build_gap_feed`/`build_starter_feed` in `api/routes/mart.py`; gaps via closet-first
  `ClosetGapAnalyzer` (`<20 items=starter / ≥20=gap`). Survives today only via `gap_cache`
  (`api/routes/mart.py:55,133,141`).
- **MCP path:** `feed`/`blended_feed`/`mart_surface` → `services/mart/harness/` engine
  (`need_generator` → brand_gate → `feed_judge` → looks/`feed_blend` → stateful `Mart`).
- **Shared code = only** `search_service.py` (raw SerpAPI). Feedback state is in-process
  (`_MART_SESSIONS`), lost on restart.

---

## 3. Decisions locked (this session — do not relitigate)

1. `need_generator` = the **backbone** (taste/conversation-driven; emits gap/affinity/enhancement).
2. **Conservative** gap policy; **Mart must work with ZERO closet signal, permanently** — closet is
   optional enrichment, never a gate.
3. `ClosetGapAnalyzer` retired as a feed engine (its closet-first checklist not ported). Structured
   "do you already own this?" stays the **grader's** job (CD #289).
4. Structured color/category is **not** threaded into `need_generator` (free text; color is a soft
   lean, board #96).
5. **Season/weather = a soft lean to BE WIRED (not yet present in the feed).** `build_generation_
   prompt` ignores a `season` field today (`need_generator.py:157-208`). Work required: (a) add a
   `_season_guidance` line mirroring `_color_guidance`; (b) have the translator emit `season`/
   `weather`; (c) for the **sandbox** sim, add the field to `update_profile_from_images`'s output
   (it emits a fixed set). The `feed`/`mart_surface` inline-`profile` passthrough *carries* the
   field but it's inert until (a). Computed upstream → deterministic (keeps the prompt a pure
   cache key). Weather fetch itself already exists (`research_service.get_weather`, coaching uses it).
6. **Persistence = Option A: one new JSONB column on `users` (no new table).** Persist the engine's
   **real ledger** (`Mart.snapshot()["ledger"]`) in `users.mart_state` — a **new column** added via
   migration (`ALTER TABLE users ADD COLUMN mart_state JSONB`; it does not exist yet). Promotion
   (counts → preferences/rejections) happens **on read** in `effective_profile()` — unchanged.
   `saved` → existing `mart_bookmarks` (with reconstruction on load, see §6). See §6 for the full
   (corrected) field list and the traps.
7. **Promotion write-through (old 2d) = DEFERRED.** It double-counts: a promoted `away` written to
   `user_style_dna.dislikes_constraints` gets re-read into the base profile *and* still projected
   from the ledger — no way to un-promote/retune (defeats Option A). Cut from this phase; revisit
   with a provenance-tagged target later.
8. Toward-signal ranking gap = a **knowledge-layer vocab** problem → DEFERRED to the knowledge-layer
   phase (planned last).

---

## 4. The build — in slices

### Slice 1 — Engine feed on the app, with the drop persisted
Render the *real engine's* feed for the *real user*. **Minimal persistence is IN Slice 1** — a
synchronous rebuild per app-open runs an LLM call + ~8 live SerpAPI searches + judge (tens of
seconds + real cost) and, per CD #294 (`mart.py:401-406`), regenerating without restoring the saved
`feed` corrupts the no-repeat window on every reload. So the current drop must persist from day one.

- **1a. Re-point the REST feed.** Replace inline `build_gap_feed`/`build_starter_feed` with a call
  into the harness via a **single shared Mart factory** (see §6) → `feed_blend.build_blended_feed`
  / `need_generator.generate_needs`. `mart_mcp` `feed`/`blended_feed` become thin adapters over the
  same factory + functions.
  - Signatures (confirmed): `build_blended_feed(profile, looks=None, *, looks_count,
    standalone_count, budget_tier, config, exclude, soft_demote_brands, …)` (`feed_blend.py:237`);
    `generate_needs(profile, *, completer, n, graph, knowledge_rules)` (`need_generator.py:245`).
    REST must pick the look set (`get_look_set("eura_mart_looks")`).
  - **Cadence/latency (DECIDED — "drop" model, per CD #207 P0-B):** the feed is a **stable drop**,
    not rebuilt per app-open. Build **once** (first open, or an explicit "fresh drop"/`regen`),
    **persist it** in the ledger `feed`, and **serve the stored drop instantly** on every open.
    Rebuild ONLY on an explicit regen trigger (or a future scheduled cadence). First build may be
    **backgrounded** with a loading state so the open isn't blocked on ~8 SerpAPI calls. **Cost
    ceiling:** one need-gen + one search sweep **per drop**, never per open.
- **1b. User translator — EXTEND, don't build.** It substantially exists:
  `services/closet/profile.py::update_profile_from_images(user_id, [], reader=DbProfileReader())`
  already returns the need-gen profile from the real DB (gender ← `users.gender_preference`;
  taste ← `users.taste_identity` via `flatten_taste_identity`; rejections ←
  `user_style_dna.dislikes_constraints`; owns ← `compose_owns` over active `closet_items`;
  preferences ← `conversational_entries`). Sandbox sim already drives feeds through it
  (`services/sim/harness/episode.py:103`). **Extend with:** `color_palette` (← `users.color_palette`,
  schema.sql:23), `season`/`weather` (§3.5), and a **cap/selection policy on `read_preferences`**
  (returns *every* `conversational_entries.text` row today — floods the prompt for chatty users).
- **1c. Item schema + response contract (BLOCKER — resolve before build).** The harness `_flat()`
  drops `product_id` (`feed.py:53-64`) though SerpAPI provides it (`search_service.py:249`); the
  app keys bookmarks (`mart_bookmarks` PK `(user_id, product_id)`), analytics, and `MartProduct`
  (`mart.types.ts:25-48`) on it. Also the old response carries `mode/page/has_more/gap_*` +
  pagination the harness doesn't produce. **Required:** carry `product_id` through `_flat` + look
  items; write the explicit REST response mapping (per `api/CLAUDE.md`: never remove response
  fields), including how a **Look container** serializes and what `product_id` a saved look gets;
  decide the pagination story (likely one drop, no pages — a frontend contract change to spec).
- **1d. Render richer results.** Map harness items → `MartScreen`; add a **Look card** (the grid
  has no outfit-container concept).
- **Gate (not byte-equality — LLM + SerpAPI vary):** assert the translator's profile output equals
  the inline profile fed to an equivalent `mart_mcp` `blended_feed` run (same code path, same
  profile-in) + structural/feed-shape parity; `pytest` + coaching/harness sims green; app boots.

### Slice 2 — Feedback endpoints + full shared state
- **2a. Persist the full ledger.** Wire load/save of `Mart.snapshot()["ledger"]` ↔ `users.mart_state`
  (see §6 for the exact fields, `saved` reconstruction, `history` cap, concurrency lock). Read path:
  `Mart(state=…)` / `load_state()` → `effective_profile()` (unchanged).
- **2b. Feedback endpoints.** REST routes proxying `mart_surface` signals (typed feedback /
  positive / negative / interest / regen). §7 for the map.
- **2c. Namespacing.** Real users = UUID `users` rows. Mart **personas** persist only via seeded
  `test_*` `users` rows (`eura_mcp/profiles.py` `require_test_slug` + `slug_to_uuid`) — required
  because `mart_bookmarks` FKs `users` with CASCADE. `mart_surface`'s **inline-profile** sessions
  (hash-keyed, `mart_mcp/server.py:936`) stay **in-process/ephemeral** (never touch real rows).
- **Gate:** a simulated MCP journey (seeded `test_*` user) and an app session shape the same stored
  state identically.

### Keep as-is (no MCP equivalent)
`/mart/bookmarks*`, `/mart/brands*`, `/mart/image-proxy`, `/mart/events` — **but** only after 1c
guarantees feed items carry `product_id` (bookmarks/analytics break without it).

---

## 5. Spec — the User Translator (extend `services/closet/profile.py`)

**Output** (need-gen shape, from `effective_profile()`): `{ gender, taste_identity, preferences[],
rejections[], owns[], color_palette, season?, weather?, mart_signals? }`.

**Already supplied by `update_profile_from_images` + `DbProfileReader`:** gender, taste_identity,
preferences, rejections, owns. **To add:** `color_palette` (`users.color_palette`); `season`/
`weather` (§3.5 — new wiring, incl. `_season_guidance` in the prompt + sandbox seed); a bound on
`read_preferences`. **Decision:** extend this module — do **not** create a parallel
`services/mart/user_profile.py`.

---

## 6. Spec — Shared Mart State (Option A, no new table)

**Store:** `Mart.snapshot()["ledger"]` (`mart.py:494-506`) as JSONB on `users.mart_state`.
**NOT** `state_view()` (`mart.py:469`) — that's a **lossy display view** (`away` drops counts ≥
threshold); `load_state`'s own docstring calls hydrating from it "the old lossy trap."

**Real ledger fields (the earlier v1 blob was WRONG — missing 4):**
```json
{
  "toward":   { "old-money": 3, "earth tones": 1 },
  "away":     { "streetwear": 2, "big logos": 1 },
  "interest": { "loafers": 2 },
  "hard_rejections": ["skinny jeans"],
  "disliked_items": ["<terminal per-item excludes>"],
  "drops_shown":   ["<no-repeat window>"],
  "saved":         ["<or externalize to mart_bookmarks — see below>"],
  "history":       ["<cap this — grows per turn>"],
  "feed":          { "…full current drop JSON…" },
  "turn": 12,
  "dirty": true
}
```
- **`feed` MUST be restored** — CD #294 (`mart.py:401-406`): without it the first `ensure_feed()`
  after reload regenerates, burning SerpAPI/LLM and advancing the no-repeat window before the user
  acts. (v1's invented `cadence.feed_id` does not exist in code.)
- **`drops_shown` + `disliked_items`** are the no-repeat window + terminal per-item excludes
  (`mart.py:511-535`) — distinct from `hard_rejections` (which are *terms*). Omitting them = the
  feed repeats items and "won't show that again" breaks across sessions.
- **`saved` externalized to `mart_bookmarks`** is fine ONLY if load **reconstructs** `saved_collection`
  from bookmark `product_data` rows with `title`+`source` intact (`_std_id`, `mart.py:289`) — because
  `_terminal_excludes()` reads it. Specify this reconstruction, or keep `saved` in the blob.
- **`history`** grows unboundedly per turn (`mart.py:738,762,818`) — cap it.
- **Construction config is NOT in the ledger** (`looks_count`, `standalone_count`, `budget_tier`,
  `config`, `no_repeat_window`, the `looks` list — `mart.py:341-350`). Two doors constructing with
  different defaults over the same blob diverge → **one shared Mart factory** both REST and
  `mart_surface` call; its params are the canonical prod config.
- **Concurrency:** app endpoints + `mart_surface` + double-taps all read-modify-write the blob →
  last-write-wins drops signals. Use `SELECT … FOR UPDATE` (or an optimistic `updated_at`/version
  check) around signal application.

**Why Option A over B (promoted-only):** the conservative design needs weighted un-promoted evidence
persisted; B either persists it (= A) or loses it across sessions (breaks "shape over several
drops"). A = faithful minimal port; thresholds stay retunable; low-confidence taps don't corrupt the
coaching identity model. (Unifying the taste brain = the deferred write-through, §3.7.)

---

## 7. Feedback UI ↔ signal map (app = a skin over existing MCP signals)

| App gesture | `mart_surface` signal | Effect |
|---|---|---|
| 👍 / save | `positive` + card | strengthen affinity + save (accumulates) |
| 👎 | `negative` + card | rejection (accumulates); per-item = terminal exclude |
| tap / linger | `interest` + card | weak positive (accumulates) |
| "more X, less Y" | typed `feedback` | taste nudge → regen + delta |
| "fresh drop" | `regen` | commit accumulated signals → new feed |

A **look reacts as one unit** (engine already does this). Nothing new engine-side.

---

## 8. Sequencing + governance
- **Slice 1** (engine feed + persisted drop + `product_id`/response contract + Look card), then
  **Slice 2** (feedback endpoints + full state + namespacing). Both ours to build.
- **Governance:** the durable write-through/persistence is marked **Marcus's lane** (CD #200,
  quoted `mart.py:38`) behind flag `EURA_MART_SURFACE_ENABLED`. Since we're not coordinating, the
  **CD greenlight post must explicitly claim this lane** and state the flag's disposition
  (enable-for-app vs retire).

## 9. Out of scope / deferred
- Promotion write-through (§3.7). Knowledge-layer refinement incl. the toward-vocab gap.
- Live weather (start with `season`). Hard-delete of the kept `ClosetScreen`/`OutfitLabScreen`.

## 10. Build-chat handoff (Fable #2: GO)
The specs above are sufficient to hand to a fresh build chat. Two caveats:

**Step 0 (do BEFORE writing feed code):**
- Write the **§4.1c response-contract mapping table** — old `MartProduct` fields
  (`gap_id/gap_title/mode/integration_score/best_pairings/outfit_unlock_count`, which the harness
  will NOT produce) → keep/derive/deprecate under `api/CLAUDE.md`'s never-remove-fields rule; the
  Look-container serialization; `product_id` propagation through `_flat`; the pagination decision
  (likely one drop, no pages). This is the one still-open design piece.

**Resolve during the build (small):**
- `read_preferences` cap value/policy; `history` cap value; `EURA_MART_SURFACE_ENABLED` disposition
  wording (settled in the CD greenlight post).

## 11. Critical files
`services/mart/harness/mart.py` · `api/routes/mart.py` · `services/closet/profile.py` ·
`mart_mcp/server.py` · `services/mart/harness/feed.py` (+ `feed_blend.py`, `need_generator.py`).
