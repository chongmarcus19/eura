# Handoff → Marcus: Pinterest Styling-Knowledge Mining

**Last sync:** the Kimi WebBridge setup. This is the full sync, structured as **what we did · what we
found · what's next.** Canonical copy lives here in `pinterest_mining/` (Mira PR #180); deeper detail
in `docs/`.

**TL;DR:** built a working pipeline that mines **grounded** styling knowledge from Pinterest photos
(distributions, never invented rules); worked out — over 3 review rounds — that it should feed Eura's
**coaching** knowledge layer as a separate *internal-grounding* channel; ran a first coaching
baseline. **The baseline surfaced two product issues bigger than the mining itself — the Taste Ledger
isn't learning, and the knowledge selector mis-ranks — so those come first.**

---

## 1. WHAT WE DID

### a) The tool — Kimi WebBridge
- Drives a throwaway **`mira_research`** Chrome profile via a local daemon (`localhost:10086`) for
  Pinterest scraping; driven from Python over HTTP.
- **Telemetry:** it's a Kimi/ByteDance tool; I verified the payload is **only `{tool, session}` — not
  URLs or content.** Use bland session names. Unsigned binary (trust = the HTTPS CDN); pin the version
  to freeze behavior.
- **Op note:** logged-out Pinterest **throttles after heavy use** — space runs / rotate the profile.

### b) The pipeline (`stage_a/`)
- **Stage A (extraction):** vision → one structured **observation** per on-body pin (garments+roles,
  proportion, color, layering, footwear, occasion, aesthetic from a controlled vocab). A **gate**
  admits only single-subject on-body photos (drops flatlays/collages/graphics/groups). Versioned +
  drop-logged.
- **Stage B (induction):** a **family of analyzers, distributions only — no causal language**
  (structural guard against fabrication): `stage_b_items.py` (item → "how it's worn", **validated**),
  `stage_b.py` (aesthetic → proportion grammar), color-pairing (*to add*).
- **Query control:** `cells.csv` → `run_batch.py sync`. Extraction runs with **Claude Code as the
  vision model** now (wire `ANTHROPIC_API_KEY` to scale). **Pin images are transient — not committed.**

### c) The strategic pivot (the reasoning — read this)
- Started mining **abstract aesthetic rules** ("streetwear = double-volume") → too generic/fake-prone
  (I manufactured a fake "streetwear needs socks" rule and killed it → **don't invent mechanism**).
- Read our codebase: **Eura is a voice COACH; the fashion knowledge layer is its center of gravity**
  (`services/fashion/`, 276 deep entries w/ `anti_chatgpt`). **Generation is dormant** → the value
  test is about *coaching*.
- **Pivot → mine ITEM/COMBINATION consensus** ("how do I wear my leather jacket") — grounded, useful,
  what users actually ask.
- **Resolution:** store only the grounded **WHAT** (distributions); the coaching model **reasons the
  WHY at turn-time** (reasoning-over-retrieval). Inject as a **separate parallel channel** (like
  `brand_graph_block`), internal grounding **never spoken raw**. The corpus is the **floor + visual
  grounding, NOT the moat** (the Taste Ledger is the moat). **Color:** don't mine complexion-conditioned
  (we already have the user's colors via `color_analysis.py` → theory handles flattery); Pinterest does
  **general** pairing/trend only.

## 2. WHAT WE FOUND

### a) The pipeline works (data level)
Item-pairing consensus is grounded + useful — validated on "leather jacket" (clean "how to wear it"
distributions; it even **corrected my own by-eye overclaim**). **NOT yet validated at the coaching level.**

### b) Phase-1 coaching baseline — 2026-05-30, 15 turns, 2 personas (`baseline_test/`)
- ✅ **Modality discipline holds** — no turn ever recited a stat; "apply silently" works. Good for the
  consensus plan.
- 🚨 **F1 (top priority): the Taste Ledger isn't learning from conversation.** Nothing distills; the
  live write/distill path is **inert** (seeded data is read/applied, conversational facts aren't
  captured). The Ledger is the **MOAT** — this trumps the mining work. *(Verify: broken vs. async.)*
- 🔧 **F3: the knowledge selector mis-ranks, worst on color.** Bomber entries fired on a **leather
  jacket** AND a **blazer** (anti-match); color queries fire ~0 color entries. The good answers are
  largely **base-model** — Eura's differentiator often isn't actually engaged. Needs a
  `select_knowledge` audit, independent of the consensus work.
- ✅ **F4:** seeded dislikes ARE applied (the one Ledger path that works end-to-end).
- ⏱ **Latency:** warm 1.7–5.5s; **17.5s** outlier on a `researching`/`venue_dress_code` turn (TTFT flag).
- 🐞 **F2 (fixed):** the transcript plan's `set_profile` example had `preferences` as a dict (silently
  corrupts) → corrected to a flat list.

## 3. WHAT'S NEXT (re-prioritized by the baseline)

**Sequencing — the moat + the selector come before the mining:**
1. **Taste-Ledger write path (F1)** — confirm broken vs. async, fix/verify. *The moat; first.*
2. **`select_knowledge` audit (F3)** — color ranking + the bomber over-fire — so any A/B isn't measured
   against a mis-ranking baseline.
3. **Then** the consensus layer (the `brand_graph`-style channel) + the with/without A/B, on **"brown
   leather jacket"** (rank 1 in `baseline_test/cells_ranked_seed.csv`), judged on the **spoken turn**
   (concreteness, currency, groundedness, register-naturalness, TTFT, generic-drift).

**How we collaborate — sourcing + refining the knowledge DB (the shared artifact):**
- **Sourcing (both):** run query cells for the items/colors our users actually ask (transcript-seeded)
  → grow corpus → `stage_b` → consensus → **founder-vet** (kill noise; small partitions lie).
- **Marcus (MCP/Desktop):** transcript testing (Phase 1 done; Phase 2 A/B once the channel exists) —
  `docs/mcp_transcript_testing_plan.md`.
- **Me (Claude Code):** the consensus **channel**, the **color-pairing analyzer**, transcripts → ranked
  `cells.csv`.

**Open / to align on:**
1. **Who takes F1** — your live-code domain, or I investigate the distillation path.
2. **Sourcing split** — which items/aesthetics/personas each of us owns.
3. **When to wire the API key** for scaled extraction.

## Where things live
- **Canonical = `pinterest_mining/` (Mira repo, PR #180).** Edit here, not at the EURA root.
- `handoff_to_marcus.md` (this) · `docs/` (strategy/plan/schema/spec) · `stage_a/` (pipeline) ·
  `baseline_test/` (findings + raw transcripts + ranked query seed).
