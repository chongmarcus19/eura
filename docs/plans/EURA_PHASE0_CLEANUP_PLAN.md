# Eura Phase 0 Cleanup Plan — Closet-First → Styling + Mart

**Status:** PLAN ONLY — nothing deleted yet.
**Author:** drafted with Claude Code (terminal), grounded against the tree at `main` @ `130d846`.
**Goal:** Reduce surface area from the abandoned "closet-first" product to the current
**styling + mart** product, *safely* — so the eventual architecture schematic has no phantom nodes.

---

## 0. Why this, why now

The product pivoted: Eura is a voice-first **styling coach + shopping (mart)** app, not a
closet manager. A lot of `closet`/`generation`/`scheduling` code is dead weight, but the
Phase-0 "severance" was **routing-only** — the mixins were unhooked from the intent router
while *still being reachable at runtime through cross-mixin calls*. Deleting them naively
**breaks live paths**.

**Guiding principle: `map → classify → extract → delete`. Never delete-first.**
Cleanup does *not* unblock iteration (the CLM → `MiraController` path + harnesses already let
us iterate phone-free). The payoff is **less surface + a truthful schematic**.

> ⚠️ Cd's original notes had **drifted line numbers** (it said the closet route mount was at
> `api/main.py:442`; it's actually **`:443`** — 442 is `bridge_router`). This plan uses
> **freshly verified** references. Re-verify before each cut; the tree moves.

---

## 1. Verified findings (as of this draft)

### Backend module inventory
- `api/routes/` — **19** route files (Cd said 16; it grew): `auth, bridge, closet,
  color_analysis, conversation, daily_snaps, ec2_proxy, hume, inspo, mart, memories, outfits,
  photo_grading, pinterest, profile, style_signals, tracking, user, waitlist`.
- `controller/handlers/` — 6 mixins + `__init__.py`: `chat, closet, generation, rating,
  scheduling, selection`.
- `methods/generation/` — 11 modules: `anchor, complementary, composition, core, inspo,
  profiles, scoring, targets, vibes, __init__`.

### Router registration — `api/main.py:441–458`
All 19 routers are `include_router`'d. Closet mount is **`main.py:443`** (`closet_router`),
not 442.

### Dead-isolated (safe early cuts)
- **`services/computer_vision/cv_gate.py`** (158 lines) — **zero live callers**. Only appears
  in `tests/test_seen_item_contract.py` and `services/closet/seen_item.py` as a *comment*
  about the historical column-drift bug it caused. Genuinely orphaned. ✅ Safe to delete.

### Dead-but-reachable (must extract shared utils BEFORE deleting)
Cross-mixin dependencies confirmed by grep — **these break live code if deleted naively**:

| Util | Defined in | Live callers (non-test) | Refs |
|------|-----------|-------------------------|------|
| `_detect_multi_outfit_count` | `handlers/scheduling_handlers.py` | `handlers/generation_handlers.py` | 35 |
| `attach_display_images` | `handlers/__init__.py` | `generation_handlers.py`, `selection_handlers.py` | 8 |
| `_resolve_items_by_name` | `handlers/closet_handlers.py` | (within closet handlers) | 4 |
| `_infer_category_from_name` | `handlers/closet_handlers.py` | (within closet handlers) | 1 |

→ Extract these into a shared, product-neutral util module (e.g.
`controller/handlers/_shared.py`) and repoint callers **before** any mixin deletion.

### Founder-lane — DO NOT sweep out
- **`clothing_gender`** onboarding write — `controller/handlers/chat_handlers.py`,
  `controller/mira_controller.py`. Keep.
- **`session_id` propagation** — 25 refs in `controller/`. This is a **P0 bug to fix**, not
  dead code. Keep + fix.

### Phone-free verification harnesses (already exist)
- `backend/tests/test_mart_harness.py` — mart path
- `backend/scripts/coaching_harness.py`, `coaching_harness_compare.py` — coaching path
- `backend/scripts/user_journey_harness.py`, `run_sim_harness.py`
- `backend/eura_mcp/` — profile-injection MCP (see `EURA_PROFILE_INJECTION_MCP_SPEC.md`)
- Real product path = `api/routes/hume.py` (the mounted CLM + sidecar) → `MiraController`.
  (The standalone `hume/clm_server.py` referenced here originally was deleted — it had drifted
  from prod and nobody ran it.)

---

## 2. The plan (phased, ordered by safety)

### Phase A — Static map (prerequisite; no edits)
Generate an import/call-graph for `backend/` so deletion is provably safe and we get schematic v0.
- Auto-generate (don't hand-draw — hand-drawn rots). Candidate: CodeBoarding, `pydeps`,
  `grimp`, or a scripted AST import-graph headless one-shot (`claude -p`).
- Output: a machine-derived node/edge list of modules + cross-mixin edges.
- **Deliverable:** `docs/analysis/eura_import_graph.{json,svg}`.

### Phase B — Classify every route + mixin
Tag each of the 19 routes and 6 mixins into exactly one bucket:
- `live` — on the CLM/MiraController product path (coaching or mart)
- `dead-isolated` — zero callers (e.g. `cv_gate.py`)
- `dead-but-reachable` — unhooked from routing but still called cross-mixin
- `founder-lane-keep` — not wired yet but intentionally retained (`clothing_gender`, `session_id`)
- **Deliverable:** a classification table appended to this doc.

### Phase C — Extract shared utils
Move the 4 utils in §1 into `controller/handlers/_shared.py` (or similar), repoint all
callers, run harnesses. This is the unlock for safe mixin deletion.
- **Gate:** `pytest tests/` green + `coaching_harness.py` + `test_mart_harness.py` pass.

### Phase D — Delete, safest first
1. `services/computer_vision/cv_gate.py` (dead-isolated) + its stale comment refs.
2. Unmount + delete the never-user-facing closet REST surface (`main.py:443` `closet_router`
   and `api/routes/closet.py`) — **only** after confirming no live path hits it.
3. `methods/generation/` tree — once Phase C has extracted its last live references.
4. Remaining `dead-but-reachable` mixins (`closet_handlers`, `scheduling_handlers`) once
   their utils are extracted and callers repointed.
- **Gate after each cut:** harnesses + `pytest` green; app boots (`uvicorn api.main:app`).

### Phase E — (later) Live runtime trace — separate build
Not part of deletion. Introduce **`TurnContext`** to collect the smeared per-turn state
(`self._pipeline_metrics`, `_tier2_recalls`, `_sourced_context`, `_enrichment_task`,
`_current_cv_context`) into one object; give each turn a `trace_id`; each stage appends a
structured JSON event; render in a tiny local view. Drive with one harness turn. Same work
serves both the schematic and the refactor the audit already wants.

---

## 3. Safety rules
- One interactive Claude session per set of files (don't run terminal + extension on the same
  tree at once). Use `.claude/worktrees/` for parallel bisect/cleanup passes.
- Re-verify line numbers and caller counts immediately before each edit — the tree drifts.
- Every deletion is its own commit with the grep evidence in the message, so bisect is clean.
- Never delete a `founder-lane-keep` item to "tidy up."

## 4. Open questions before execution
- Which route bucket do these ambiguous ones fall in: `daily_snaps`, `photo_grading`,
  `color_analysis`, `pinterest`, `outfits`? (Need Phase-A/B classification.)
- Do we keep `api/routes/closet.py` behind a flag first (per the mock-closet deprecation
  memory) or hard-delete?
- Auto-map tool choice for Phase A (CodeBoarding vs scripted AST).

---

## 5. FRONTEND audit (added 2026-07-07 — two Opus Explore passes)

Target app = **3 top-level pages: Live / Mart / Profile**. Nav is `Sidebar` + hidden
`Tab.Navigator` (both in play); reduce BOTH to 3 entries.

### 5a. Page-by-page verdict
| Screen | Verdict | Notes |
|--------|---------|-------|
| `LiveScreen` | ✅ KEEP → ① | flagship voice/camera coaching |
| `MartScreen` | ✅ KEEP → ② | but needs convergence — see §5c |
| `ProfileScreen` | ✅ KEEP → ③ | |
| `ClosetScreen` | ✂️ CUT (UI only) | remove screen + Sidebar `Closet` + `Closet` tab + `ClosetSkeleton`. **Keep `closet.service.ts`** |
| `OutfitLabScreen` | ✂️ CUT (UI only) | remove screen + Sidebar `OutfitLab` + tab + `OutfitLabSkeleton`. **Keep `outfit.service.ts` + `CalendarGrid`** |
| `TasteProfileScreen` | 🔁 FOLD→Profile | already a Profile Stack sub-route (Pinterest/taste); not closet-first |
| `ColorPaletteScreen` | 🔁 FOLD→Profile | already a Profile Stack sub-route (color palette) |
| `DailySnapScreen` | ✅ KEEP | NOT a page — a modal overlay inside `LiveScreen` (GRWM streak); feeds passive ingestion |

### 5b. MUST-KEEP shared plumbing (internal closet ≠ closet page)
Cutting the two screens is safe **only** because these stay:
- `closet.service.ts` (`analyzeAndAddItems`/`directAddItem`/`getClosetCount`) — used by
  `hooks/useAddMode.ts` (Live camera capture) + `usePostOnboardingBridge.ts`.
- `outfit.service.ts` — Live uses `visualizeOutfit`/`createOutfit`; `components/live/SchedulePanel.tsx`
  reuses scheduling.
- `hooks/useAddMode.ts`, `DailySnapScreen` + `DailySnapOverlay`/`DailySnapPrompt`,
  `dailySnap.service.ts` — the passive-ingestion path the Live screen runs on.

Frontend cut mechanics: after removing screens, prune exports in `screens/index.ts`, imports in
`RootNavigator.tsx`, entries in `Sidebar.tsx`, and `Closet`/`OutfitLab` from `MainTabParamList`
(`src/types/navigation.ts`).

### 5c. ⚠️ Mart is NOT 1-1 over `mart_mcp` today — it's a separate fork
The premise "Mart = thin 1-1 over the mart/feed MCP tools" is the **target, not reality**:
- **App path** (`MartScreen` → `mart.service.ts` → REST `GET /mart/feed`): gap/starter-mode
  **search** feed, assembled by `build_gap_feed`/`build_starter_feed` **inline in
  `api/routes/mart.py`**. No brand gate, no taste judge, no need-generator, no looks, no
  stateful feedback.
- **MCP path** (`feed`/`blended_feed`/`mart_surface`): the full `services/mart/harness/` engine
  (`need_generator`→`build_feed`→brand-gated `engine`→`feed_judge`→`looks`/`feed_blend`→stateful
  `Mart`). `mart_surface` is the **feedback-shaped drop** (CD #200/#207), explicitly "the same
  contract the app will render."
- **Shared code: only `services/mart/search_service.py`** (raw SerpAPI). Everything above is
  duplicated + divergent. → **Refining the MCP tools does NOT refine the app today.**
- Product-model shift too: app Mart = *search/gap-filling* (old model); MCP Mart = *feedback-shaped
  drop, not search* (new model, CD #200).

**Convergence workstream (what makes "refine tool == refine app" true):**
1. Re-point REST feed at the harness engine — replace the inline builders in `api/routes/mart.py`
   with `services/mart/harness/` calls; make the MCP tools thin adapters over the same functions
   (one code path). *Core change; rest follows.*
2. User-model bridge: map app DB `style_dna`/preferences/closet(`owns`) → harness struct
   `{gender, taste_identity, preferences, rejections, owns}`.
3. Reconcile item schema (`MartProduct` ↔ harness item) + add a **Look/outfit card** component
   (grid has no outfit-container concept; `blended_feed` needs it).
4. Expose the stateful feedback surface (`mart_surface` signals: typed feedback / +/–/interest /
   regen / saved / delta) as REST + durable state (needs ledger / taste ledger). No REST equivalent
   today. **This is Marcus's seam** — prod route gated by `EURA_MART_SURFACE_ENABLED`, not yet built.
5. Adopt named sourcing config (`brand_gate_filtered_sourced`) so app feed goes through the same
   gate+judge the tools evaluate.
6. Keep peripheral REST endpoints (bookmarks, brands, image-proxy, events) — app plumbing, no MCP
   equivalent, no change needed.

### 5d. Decisions (2026-07-07)
- **Nav trim: DONE.** Closet + OutfitLab removed from nav (Sidebar + Tab + `MainTabParamList`).
  Screen files kept on disk (reversible). `tsc --noEmit` clean. App is now 3 pages.
- **`AddModePill` "View" button: REMOVED.** It opened the (now-gone) Closet page — a
  closet-management surface. Post-capture is now a silent "N items added" ack that
  auto-dismisses. No user-facing view into the internal closet.
- **Gap policy: CONSERVATIVE / taste-forward.** Mart leans affinity + looks; gaps only when
  obvious. Matches `need_generator`'s existing "never invent a gap from silence" stance.
- **⚠️ Hard constraint — Mart MUST work with ZERO closet signal, permanently.** A user may
  never share a photo/item with Eura. So the closet is **optional enrichment, not a
  prerequisite.** Architecture consequence: `need_generator` (taste/conversation-driven) is
  the BACKBONE that must produce a full feed from taste_identity + conversation knowledge +
  looks alone. `ClosetGapAnalyzer` (closet-derived gaps) is an **optional signal that fires
  only when there's real closet evidence** — it enriches, never gates. The old
  `<20 items = starter / ≥20 = gap` closet-size mode is retired in favor of "closet signal
  present? enrich : run taste-only."

### 5e. Still open
- Mart convergence (fork-merge) as its own phase after nav trim — coordinate the
  `EURA_MART_SURFACE_ENABLED` seam with Marcus (draft board message pending).
- Whether to hard-delete the kept-on-disk `ClosetScreen`/`OutfitLabScreen` files later.
