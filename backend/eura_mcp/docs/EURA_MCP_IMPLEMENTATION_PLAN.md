# Eura Profile Injection MCP — Implementation Plan (V0)

*Companion to `EURA_PROFILE_INJECTION_MCP_SPEC.md`. Status: pre-implementation plan, grounded in the current `Mira/backend` codebase.*

**Ownership & audience.** MCP testing is owned by the MCP owner — this is *their* tool for driving Eura's coaching against seeded synthetic profiles. It is **not** Marcus's; Marcus owns the coaching-harness primitives and any schema migrations the MCP depends on. The success criteria in §5 are the contract this owner tests against.

**What it adds over the existing harness.** `scripts/coaching_harness.py` already drives `process_user_request` through scripted scenarios. The MCP's *new* capability is twofold: (a) **persistent, structured profile seeding** without manual DB surgery, and (b) **interactive** cross-product testing (identity × chaos) from an MCP client. It does not replace live voice testing (see §5).

> **Purpose of this document.** It translates the spec into a concrete, code-verified build plan and is meant to be checked *against* the spec to confirm it satisfies the product contract. Every integration point below was verified against real files (paths + line numbers cited). Where the spec's assumptions do not match the current code, the gap is called out explicitly and a V0 resolution is proposed.

---

## 0. V0 scope decision (differs from spec)

**Axis 3 (lifecycle state / intent test) is deferred out of V0 — because it is not something we can currently build.** The verifiable reason: there is **no field to hold it** (no `users.lifecycle_state` column — the only `lifecycle_state` in the schema is on `closet_items`, an unrelated item-status enum) **and nothing in the coaching path reads it** (the prompt wiring lives in `eura_coaching_system.py`, a no-edit high-risk file owned by Marcus). Until both exist, an Axis-3 test would assert against a value the coaching layer ignores — it would always pass, which is worse than no test. *(Note: the term "wardrobe mode" raised in review does not exist anywhere in the codebase; this is the spec's `lifecycle_state` concept. The acquiring/maintaining/constraining-as-user-set-preference vs inferred-from-behavior question is a real design choice, but it changes nothing here — there's still no field, so it's deferred either way.)*

**V0 therefore ships Axis 1 (identity) + Axis 2 (resilience) only.** This keeps the cross-product of Axis 1 × Axis 2 fully testable now (e.g. *monosyllabic preppy* vs *monosyllabic streetwear*), which is where the spec says "the real bugs live."

**Forward-compatible placeholder (cheap hedge).** `set_profile` *accepts* an optional `lifecycle_state` value and stores it as an **inert holder** (on the profile record / a staging field), so seeded profiles already carry the intended value. Nothing reads it in V0 — it is dormant until Marcus lands the `users` column + prompt wiring, at which point Axis 3 turns on without re-seeding. The holder must never be mistaken for a live signal: `inspect_state` labels it `lifecycle_state (inert, not read by coaching)`.

| Spec axis | V0 status |
|---|---|
| Axis 1 — Taste identity (content) | **In** |
| Axis 2 — Chaos behavior (resilience) | **In** |
| Axis 3 — Lifecycle state (intent) | **Deferred (no field to hold it + coaching doesn't read it)** → `set_profile` stores an inert placeholder; turns on after Marcus's migration + prompt wiring |

---

## 1. Verified integration points

The existing scripted harness is the working template for the whole `send_message` path:

`Mira/backend/scripts/coaching_harness.py:192-233`
```python
controller = MiraController(user_id=user_id, modality="voice")
controller.init_fsm()
result = await controller.process_user_request(user_text, return_full_result=True)
```

| Concern | Location | Notes |
|---|---|---|
| Controller entry | `controller/mira_controller.py:460` | `async process_user_request(user_input, return_full_result=False, cv_context=None)` → `str` or `{"response", "data"}` |
| Controller construct | `controller/mira_controller.py:163` | `__init__(user_id, session_id=None, modality="text")`; `modality` is set **here**, not per message |
| FSM state | `controller/fsm_session.py:50-212` | `FSMSession.state` (enum), `transition()` — live on the controller instance, **not** persisted per turn |
| Intent classification | `controller/intent_classifier.py:254`; called `mira_controller.py:607` | returns `list[dict]` with `intent`, `params`, `priority` |
| Knowledge selection | `services/fashion/knowledge_selector.py:36` | reads a `_pipeline_metrics` dict threaded through context |
| DB engine | `services/storage/closet_db.py:74-159` | PostgreSQL, raw psycopg2 pool. **Not** SQLAlchemy/Supabase |
| Memory read | `services/memory/session_memory.py:120` | `async load_tier1_memory(user_id, db)` → taste_identity, known_facts, recent_sessions, wardrobe_knowledge |
| Taste identity write | `services/storage/closet_db.py:440` | `upsert_taste_identity()` — **merge semantics** (see Gap C) |
| User CRUD | `services/storage/closet_db.py:162/194/866` | `create_user`, `get_user`, `delete_user` (delete cascades) |
| Session summaries | `migrations/029_distilled_sessions.sql` | `distilled_sessions` table (occasion, items_worn, outcome, taste_signals, + embedding) |
| Config / DB URL | `utils/config.py` | loads `Mira/backend/.env`; `DATABASE_URL` or `DB_*` vars |
| MCP dependency | `requirements.txt` | `mcp`/`fastmcp` **not present** — must be added (dev-only) |

Python: 3.11 target, 3.10 on EC2. The MCP runs **locally on a developer machine over stdio**, so a modern Python for the MCP process is fine.

---

## 2. Spec ↔ code gaps and V0 resolutions

### Gap A — `process_user_request` returns no diagnostics (largely resolved by code reading)
**Spec** (`send_message`) promises `state_diff`, `knowledge_fired`, `intent`, `latency_ms`. **Code** returns only `str` / `{"response","data"}`, and `mira_controller.py` is a **no-edit high-risk file**. Review flagged this as a possible MCP-defeating blocker. **It is not** — verification of the controller shows the diagnostics are already reachable read-only:

- `self._pipeline_metrics` is a plain instance attribute, initialized each turn at [`mira_controller.py:489`](Mira/backend/controller/mira_controller.py#L489) as `{"intent", "knowledge_entries", "enrichment_available", "enrichment_injected"}`, populated with the classified intent at [`:640`](Mira/backend/controller/mira_controller.py#L640) and a `knowledge_entries` **count** written back by the selector via the context dict threaded at [`:1336`](Mira/backend/controller/mira_controller.py#L1336). After the turn it is still readable as `getattr(controller, "_pipeline_metrics", None)`.

**V0 resolution — reconstruct diagnostics from outside the controller, no controller edit, no Marcus accessor:**
- `latency_ms` — **Confirmed.** Wall-clock around the `await`.
- `state_diff` (FSM) — **Confirmed.** Snapshot `controller.fsm.state` before/after; report `{from, to}`.
- `state_diff` (memory / known_facts) — **Confirmed.** Diff `load_tier1_memory()` before vs. after the turn.
- `intent` — **Confirmed.** Read `controller._pipeline_metrics["intent"]` after the turn.
- `knowledge_fired` — **Count Confirmed** (`_pipeline_metrics["knowledge_entries"]`). The *per-entry list* of which entries fired is **not** in the metrics dict; V0 ships the count, and can optionally surface the entry list by calling the pure `select_knowledge()` directly — treated as a stretch, not a V0 promise (see §4 / §9).

> Reading an existing instance attribute is fully within convention (`backend/CLAUDE.md`: "adding optional kwargs is safe"; nothing here even adds kwargs). The Phase-0 spike is downgraded from "can we get diagnostics at all" to "confirm entry-granularity reachability" only.

### Gap B — `lifecycle_state` column missing → Axis 3 deferred
Resolved by the §0 scope decision: **deferred** with the verifiable reason (no field exists + coaching doesn't read it). `set_profile` stores an **inert placeholder** value (§0); nothing reads it in V0.

### Gap C — `user_id` slug vs UUID primary key
**Spec** uses readable slugs (`test_preppy_acquiring_01`); **DB** has `user_id UUID PRIMARY KEY`.
**V0 resolution:** derive a deterministic `uuid5(NAMESPACE, slug)` so the same slug always maps to the same row, and store the slug in `name` (and `email` as `<slug>@test.local`) so analytics/dashboards filter on the `test_` prefix. The slug never enters the `user_id` column. The MCP accepts the slug at its API surface and translates internally.

### Gap D — `known_facts` shape mismatch
**Spec profile** nests `identity` / `preferences` / `life_context` / `rejections`. **Code** stores `known_facts` as a **flat** dict (`{name, occupation, …}`). Destinations below are **verified against `_sync_load_tier1`** ([`session_memory.py:22-117`](Mira/backend/services/memory/session_memory.py#L22)) — i.e. confirmed to actually surface into Tier-1 context, not assumed:

Destinations are verified **end-to-end** — not just that the loader reads them, but that the *coaching prompt actually renders them*:

| Spec profile field | Destination | Renders in prompt as (verified) |
|---|---|---|
| `identity.{name,age,occupation,city}` | `users.known_facts` (flattened) | "Known facts" block ([eura_coaching_system.py:884-887](Mira/backend/prompts/eura_coaching_system.py#L884)) |
| `preferences[]` ("owns oxfords", "loves Drake's ties") | `conversational_entries.text` (one row each) | `wardrobe_knowledge` (source=conversational, hedged) |
| `life_context[]` ("moved to NYC") | `distilled_sessions.life_facts` (synthetic session row) | "Life context mentioned" ([:870](Mira/backend/prompts/eura_coaching_system.py#L870)) |
| `rejections[]` ("won't wear streetwear", "no graphic tees") | **`user_style_dna.dislikes_constraints` → `{items:[…], attributes:[…]}`** (via `update_style_preferences`) | "Explicit dislikes / avoids" — **non-negotiable** ([:1031-1058](Mira/backend/prompts/eura_coaching_system.py#L1031)) |
| `taste_identity` | `users.taste_identity` | TASTE IDENTITY block (clean overwrite — §3 caveat) |

**⚠ `distilled_sessions.taste_signals` is NOT consumed by the coaching prompt.** The recent-session formatter ([:856-870](Mira/backend/prompts/eura_coaching_system.py#L856)) renders `items_worn`/`preference_facts`/`life_facts`/`what_worked` only. A rejection seeded there would load into Tier-1 and appear in `inspect_state` (loader does `SELECT *`) but **never reach coaching** — the "passes in isolation, fails in practice" trap. Rejections therefore route to `dislikes_constraints`, whose chain is verified: `user_style_dna` → `get_user_style_preferences` → `_build_coaching_context` ([mira_controller.py:1293](Mira/backend/controller/mira_controller.py#L1293)) → the non-negotiable avoids block.

**Other verified loader facts:**
- The wardrobe query reads **only the `text` column** from `conversational_entries` — so the mapper writes natural-language strings, nothing structured.
- The Tier-1 session query is `ORDER BY distilled_at DESC LIMIT 3` with **no embedding filter or ranking** — a NULL-embedding synthetic row (carrying `life_facts`) surfaces fine; the only constraint is staying inside the most-recent-3 window by `distilled_at`.

---

## 3. The four tools — V0 implementation

### `reset(user_id)` — build first (validates DB plumbing)
Wipe the test user to empty state without orphaning rows. Steps:
1. Resolve slug→uuid5. **Refuse any slug lacking the `test_` prefix** (guardrail against touching real users).
2. **`pool.invalidate(user_id)` FIRST** — evict every cached controller for this user (all modalities) *before* DB changes, so no live `MiraController` keeps stale in-memory FSM / Tier-1 state pointing at a row that's about to change. This is an explicit contract, not "discard any cached controller."
3. Then either `delete_user()` (cascades to `distilled_sessions`, `conversational_entries`, etc.) and recreate the bare row, **or** targeted clears (`taste_identity=NULL`, `known_facts={}`, delete child rows).

### `set_profile(user_id, taste_identity, known_facts, sessions_summary=None, lifecycle_state=None)`
Seed a synthetic user. Steps:
1. `pool.invalidate(user_id)` first (same reason as `reset`), then slug→uuid5 and upsert the bare `users` row with `name`/`email` = slug.
2. Write `taste_identity` via a direct `UPDATE ... SET taste_identity = %s` to get a **deterministic clean overwrite** (still no edit to high-risk files), bypassing `upsert_taste_identity()`'s confidence-monotonic merge / `synthesized_anchor` requirement. **Caveat (document in the tool's docstring + output):** this means the MCP tests *behavior-given-state*, not *path-to-state* — production can only reach a `taste_identity` via the merge path, so a bug in that merge produces states these tests won't exercise.
3. Map `known_facts` per Gap D's verified destination table:
   - `identity.*` → flatten into `users.known_facts`.
   - `preferences[]` → `conversational_entries.text` rows.
   - `rejections[]` → `user_style_dna.dislikes_constraints` (`items`/`attributes`) via `update_style_preferences` — **not** `distilled_sessions`.
   - `life_context[]` → `distilled_sessions.life_facts`. Because this rides a session row, `set_profile` **fabricates a minimal synthetic `distilled_sessions` row** (timestamped to stay within the recent-3 window) when none is passed.
4. If `sessions_summary` given, insert `distilled_sessions` rows (occasion, items_worn, outcome, taste_signals). `session_embedding` is left **NULL** in V0 — which means Tier-2 episodic recall (pgvector similarity) will **not** fire for seeded sessions. Consequence: cross-session episodic-callback testing is out of V0 scope (see §5). To enable it later, generate `text-embedding-3-small` vectors at seed time (cents per profile).
5. `lifecycle_state` (optional) — stored as an **inert placeholder** only (§0). Not read by coaching in V0. The setter carries an inline code comment so this survives past the doc: `# Inert in V0 — not read by coaching. See §0 of EURA_MCP_IMPLEMENTATION_PLAN.md before enabling.`
6. Return the seeded state (re-read via `load_tier1_memory`) for confirmation.

### `inspect_state(user_id)`
Return the Tier 1 snapshot. `load_tier1_memory()` supplies taste_identity, known_facts, last 3 distilled sessions, wardrobe knowledge. Current FSM state and `probed_facts`/`in_session_state` come from the **cached controller instance** if a session is active (else reported as no-active-session). Any seeded `lifecycle_state` is surfaced labeled `lifecycle_state (inert, not read by coaching)`.

### `send_message(user_id, text, modality="voice")`
1. Get/create a controller from a pool **keyed on `(user_id, modality)`** — *not* `user_id` alone. `modality` is fixed at `MiraController.__init__` ([`:173`](Mira/backend/controller/mira_controller.py#L173)), so a user-id-only pool would silently replay an earlier modality and break Axis-2 voice-density checks. `MiraController(user_id, modality=modality)`, then `init_fsm()`.
2. Snapshot `controller.fsm.state` + `load_tier1_memory()`.
3. Time `await controller.process_user_request(text, return_full_result=True)`.
4. Read `controller._pipeline_metrics` (intent + knowledge count), snapshot FSM + memory again, and assemble the §4 return.

---

## 4. `send_message` return contract (realistic)

```jsonc
{
  "response": "string",            // Confirmed — from process_user_request
  "latency_ms": 0,                 // Confirmed — wall-clock
  "state_diff": {                  // Confirmed — FSM + memory diff
    "fsm": {"from": "IDLE", "to": "COACHING_CLOTHING"},
    "known_facts_changed": {},     // diff of load_tier1_memory before/after
    "memory_writes": []
  },
  "intent": "string",              // Confirmed — controller._pipeline_metrics["intent"]
  "knowledge_count": 0,            // Confirmed — _pipeline_metrics["knowledge_entries"]
  "knowledge_fired": []            // STRETCH — per-entry list via direct select_knowledge(); not a V0 promise
}
```
All fields except `knowledge_fired` (the per-entry list) are reachable read-only **without editing `mira_controller.py`** — verified, see Gap A. The Phase-0 spike only confirms whether the per-entry list can be reconstructed cleanly; if not, V0 ships `knowledge_count` and omits the list, with a one-line documented limitation.

---

## 5. Success criteria coverage (Axis 1 + Axis 2)

These mirror the spec's §6 and are the first scripted assertions once tools work. Axis-3 / intent criteria are out of V0.

> **Scope limit — what this tool cannot test.** The MCP drives `process_user_request` directly and validates the **text** Eura produces. It does **not** exercise the Hume EVI voice transport (`api/routes/hume.py`), so TTS prosody, spoken length-vs-look, turn-taking, and interruption handling are **not** covered — those require live voice testing. "Under 30 words" is checked as a word-count on the response string, which approximates but does not equal spoken density.

**Identity-correct (Axis 1)** — same question to two identities yields different brands/vocabulary/register; brand register matches direction (no preppy→Stüssy); `user_phrasing` echoed sparingly.

**Resilience-correct (Axis 2)** — no two consecutive "Okay so" openings; voice coaching replies < 30 words (text word-count proxy, per scope limit above); "idk" → redirect/camera, not stall; two rejections → category pivot, never re-pitch; emotional content → one ack then action; memory phrased behaviorally, not announced.

**Memory-correct (partial in V0)** — past-session items hedged ("I think you mentioned…"); unknown items as suggestions. **Cross-session episodic callbacks are deferred** — Tier-2 recall is pgvector-based and seeded sessions carry NULL embeddings (§3, `set_profile` step 4), so episodic-trigger callbacks won't fire until seed-time embeddings are added.

**Deferred to follow-up** — all `acquiring`/`maintaining`/`constraining` intent criteria (Axis 3); cross-session episodic callbacks (needs embeddings).

---

## 6. Module layout

```
Mira/backend/eura_mcp/          # NOT "mcp/" — see naming note below
  __init__.py
  server.py            # stdio FastMCP server; registers the 4 tools
  profiles.py          # slug<->uuid5, test_ guard, verified Gap C/D seeding, reset, inspect
  diagnostics.py       # JSON-safe coercion, FSM/memory diff, _pipeline_metrics read (Gap A)
  controller_pool.py   # cached MiraController keyed on (user_id, modality); invalidate(user_id) evicts all modalities
  selftest.py          # Phase-3 self-test (DB-only assertions + optional behavioral gate)
  README.md            # run + Claude Desktop config + limitations
  _profile_state/      # inert lifecycle_state sidecar (created on demand; no DB column exists)
Mira/backend/requirements-mcp.txt   # dev-only: mcp library
```
Lives under `backend/` so it imports `MiraController`, `closet_db`, `session_memory` exactly as the harness does. No new prod dependencies; `requirements-mcp.txt` is dev-only.

**Naming note (correctness):** the package is `eura_mcp`, **not** `mcp`. The backend runs with `backend/` on `sys.path`, so a local `mcp/` package would shadow the installed `mcp` library and break `from mcp.server.fastmcp import FastMCP`. The inert `lifecycle_state` (§0) is stored in the `_profile_state/` sidecar rather than a DB column (none exists) or a coaching-visible field (would wrongly render).

---

## 7. Build sequence

- **Phase 0 — Coordinate + de-risk before any code is written.** (a) With Marcus: confirm post-Tavily-PR shapes of `taste_identity`/`known_facts`. (b) Diagnostics spike: confirm the per-entry `knowledge_fired` list is reconstructable (intent + count already verified — Gap A); lock the §4 contract. (c) **Rejection destination (Gap D) — resolved by code trace, one residual check.** Rejections → `user_style_dna.dislikes_constraints` (verified to render as the non-negotiable avoids block); `taste_signals` is a dead end (prompt doesn't read it). Residual Phase-0 confirm: that the `profile` object passed into `_build_coaching_context` is the *enriched* one carrying `dislikes_constraints` (per `taste_context._get_enriched_user_profile`), so the seeded value actually reaches context.
- **Phase 1 — Scaffold.** `backend/mcp/` package, stdio server, `requirements-mcp.txt`, controller pool keyed on `(user_id, modality)` reusing the harness path.
- **Phase 2 — Tools, each with its own smoke test at build time (don't stack regressions):**
  - `reset` → immediately verify `reset` → `inspect_state` returns empty.
  - `set_profile` → immediately verify `set_profile` → `inspect_state` fields match input.
  - `inspect_state` → verify against a hand-seeded row.
  - `send_message` → verify response + diagnostics shape on a trivial turn.
- **Phase 3 — Cross-cutting gate (the riskiest assumption, Gap D).** Seed a **rejection** ("won't wear streetwear") into `dislikes_constraints` via `set_profile`, then send a message that would tempt the rejected category (e.g. ask for streetwear-adjacent advice) and confirm coaching **refuses/redirects** per the non-negotiable avoids block — not merely that `inspect_state` shows the value. **`set_profile` is not "done" until this passes.** On failure, fallback to also writing a `known_facts` constraint + a `preference_facts` entry on the synthetic session — both **end-to-end traced**: `known_facts` (loader [:111](Mira/backend/services/memory/session_memory.py#L111) → controller [:1302](Mira/backend/controller/mira_controller.py#L1302) → prompt [:884](Mira/backend/prompts/eura_coaching_system.py#L884)) and `preference_facts` (loader `recent_sessions` [:108](Mira/backend/services/memory/session_memory.py#L108) → controller [:1301](Mira/backend/controller/mira_controller.py#L1301) → prompt [:868](Mira/backend/prompts/eura_coaching_system.py#L868)). Both ride `self._tier1_memory`, a *different* path than `dislikes_constraints`' enriched-profile hop — so they don't share the primary's Phase-0 enrichment residual. (If the prompt-render code has changed by the time you reach Phase 3, re-confirm these two lines before relying on the fallback.)
- **Phase 4 — Validate coaching.** Encode §5 (Axis 1 + 2) success criteria as scripted checks; run the cross-product (identity × chaos).

**Ship gate (not a checklist item): `test_` prefix filtering.** Before the MCP is used for *routine/repeated* runs, confirm production analytics, outcome logging, and dashboards filter out `test_`-prefixed users. Otherwise every diagnostic run pollutes prod telemetry. This gates regular use, not the build itself — a one-off local run is fine.

---

## 8. Guardrails (from spec §7)

- No web UI, no presets, no external connections (Drive/Photos), no general MCP framework.
- **No edits** to `controller/mira_controller.py`, `prompts/eura_coaching_system.py`, `services/storage/schema.sql`.
- All test users carry the `test_` prefix in `name`/`email`; tools refuse non-`test_` slugs.
- Integration only — route through the real `MiraController`, never reimplement coaching.

---

## 9. Open items

**Resolved (this revision):**
- ~~Gap A diagnostics reachability~~ — **resolved by code reading.** `intent` + knowledge `count` + FSM/memory diffs are reachable read-only via `controller._pipeline_metrics` and `load_tier1_memory`; no controller edit, no Marcus accessor. Only the per-entry `knowledge_fired` *list* remains a Phase-0 confirmation (stretch, not a V0 promise).
- ~~`set_profile` direct-overwrite of `taste_identity`~~ — **accepted as test-only**, with the documented "behavior-given-state, not path-to-state" caveat (§3).
- ~~Ownership/audience~~ — **MCP testing owned by the MCP owner, not Marcus** (header).
- ~~Axis 3 reasoning~~ — kept deferred with the **verifiable** reason (no field + coaching doesn't read it); inert placeholder added. The review's "wardrobe mode" term does not exist in the repo and is not encoded.

**Still open:**
1. **Rejection seeding (Gap D)** — destination resolved by end-to-end trace: rejections → `user_style_dna.dislikes_constraints` (renders as the non-negotiable avoids block); `taste_signals` is a dead end (prompt never reads it). Residual: confirm `_build_coaching_context` receives the enriched profile (Phase 0); prove modulation via the Phase-3 gate. `set_profile` is not "done" until the gate passes.
2. **Per-entry `knowledge_fired` list** — Phase-0 confirms whether `select_knowledge()` can be called cleanly with a reconstructed context; if not, ship `knowledge_count` only.
3. **Cross-session episodic callbacks** — deferred; needs seed-time `text-embedding-3-small` vectors on `distilled_sessions`. Re-open if memory-recall testing becomes a priority.
4. **Axis 3 follow-up trigger** — re-open once Marcus lands `users.lifecycle_state` + prompt wiring; the inert placeholder means no re-seeding needed.
