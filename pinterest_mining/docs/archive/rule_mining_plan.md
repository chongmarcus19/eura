# Eura Rule-Mining → Value-Test Plan — v2 (item-granularity, coaching-target)

> **Supersedes v1.** v1 targeted outfit *generation* and abstract *aesthetic* rules — both wrong.
> Generation is dormant; Eura is a voice **coach**, and abstract rules are generic/fake-prone.
> Full reasoning in `eura_altitude_discussion.md` (give that one to external reviewers).

## 0. Direction in one paragraph
Mine **grounded item/combination consensus** (the WHAT — distributions only, never causal language)
from Pinterest → store as **internal grounding** in a *separate channel* of Eura's coaching
knowledge layer → the coaching model (Haiku) **reasons the WHY at turn-time** over that WHAT + the
user's Taste Ledger → **judge the spoken turn**. The corpus is the **floor + visual grounding**, not
the moat (the Taste Ledger + voice relationship is the moat). Mine **what users actually ask Eura**
(transcript-driven), seeded by founder intuition pre-launch.

---

## 1. Build query cells — `stage_a/cells.csv` (multi-dimensional)
- **Span the dimensions, don't just query items.** Photos teach several grounded stylist-knowledge
  dimensions; different queries surface different ones — design the cell set to cover them:
  - **item/combination** → pairing ("leather jacket outfit", "brown pants streetwear").
  - **aesthetic** → proportion grammar ("streetwear", "smart-casual" — already worked).
  - **color/coloring** → palettes ("warm-toned summer menswear", "deep complexion blue shirt";
    color-theory vocab, never race-proxy; grounds Eura's season/undertone theory).
  - **combination** (item × coloring × occasion) → the richest, most specific.
  - `item` column drives item queries; leave it blank for aesthetic/color/combination cells.
- **Seed from the Taste Ledger schema, not raw intuition.** Pre-launch (no transcripts yet): mine the
  dimensions Eura's personalization actually *conditions on* (`user_style_dna` fields) — that ties
  mining to the moat now. Post-launch: drive priorities from the transcript loop (§5).
- **GATE the expansion.** Only **item-pairing** is validated, and only at the data level — prove it in
  the spoken-turn A/B (§6) FIRST. Proportion / color / layering cells wait behind that gate. The
  dimensions are real; the sequencing discipline is "test one before building four."
- Edit the CSV → `python run_batch.py sync` regenerates configs. Bland sessions auto-assigned.

## 2. Extraction (Stage A) — `extraction_prompt.md`
Unchanged mechanics: gate (on-body single-subject only) → structured observation → controlled vocab
→ never classify the person. The queried `item` rides in `source.target_conditions.item`. Run via
Claude-as-vision now; wire `ANTHROPIC_API_KEY` + `stage_a.py extract` to scale.

## 3. Induction (Stage B) — a FAMILY of analyzers, one per dimension
Each analyzer groups observations and emits **distributions with support counts** — **hard
structural rule: counts only, never causal/intentional language** (forecloses the fake-rule class;
no "because the jacket leads" ever enters the store).
- **item-pairing** — `stage_b_items.py` (done): item → base layer / bottoms / footwear / register /
  proportion / tonal. Output `item_consensus.jsonl`.
- **proportion** — `stage_b.py` (done): aesthetic → volume grammar (streetwear double-volume vs.
  smart-casual balanced).
- **color-pairing** — *to add*: what colors recur together / per item / conditioned on coloring →
  grounds Eura's existing color theory in visual data.
- (later) layering / fit / footwear convention analyzers as needed.

## 4. Where consensus plugs into the real product — COACHING, not generation
Concrete, grounded in the codebase (`Mira/backend`):
- **Injection = a NEW parallel channel.** Mirror the existing `BRAND_GRAPH_SECTION_TEMPLATE` pattern:
  add a `CONSENSUS_SECTION_TEMPLATE` + an item-keyword selector, injected as its own block at
  `prompts/eura_coaching_system.py:1064` — **separate from the 3 `select_knowledge` slots**, so it
  can't dilute the deep-mechanism entries.
- **Internal grounding, not a script.** Inject under the existing "apply silently… don't recite,
  apply naturally" discipline. The model **reasons the WHY** from the WHAT + Taste Ledger at turn time.
- **A/B is built in:** `build_coaching_prompt(context, disable_knowledge_injection=...)` already
  toggles knowledge; the consensus channel gets the same flag. `send_message` (MCP) runs the full path.

## 5. Collect live coaching transcripts via the MCP — DO THIS (Marcus, from Claude Desktop)
The one remaining blocker. Live turns (not invented ones) serve two jobs at once.
- **How:** in Claude Desktop, use the `eura-profile-injection` MCP:
  1. `set_profile(user_id="test_*", …)` — seed a representative test user (taste identity, known facts).
  2. `send_message(user_id, text=<styling question>)` for a spread of real questions — each returns
     `response`, `intent`, `knowledge_count`, `knowledge_fired`, `state_diff`. Run ~15–25 turns
     spanning the items/occasions/personas Eura's users care about.
  3. Capture each `(question, response, intent, knowledge_fired)`. (Use `inspect_state`/`reset` to
     manage the test user.)
- **Why it's worth doing live:**
  - **Modality baseline** — confirm what a *natural* coaching turn sounds like *before* we add
    consensus, so the §6 A/B can tell "sharper" from "stat-dump."
  - **Seed the query loop** — the items/topics that come up tell us *which items to mine first*
    (selection is keyword-based, so we can see exactly which words would surface a consensus entry).
    This ties mining to real usage instead of intuition — the way to make Eura smarter faster.
- **Output:** a saved transcript set (hand to Claude Code) → (a) modality reference, (b) ranked
  item list to load into `cells.csv`.

## 6. The value test (§10, coaching version)
1. Pick 2–3 mined item-consensuses (e.g., leather jacket) → format as consensus entries (the WHAT,
   item-keyworded, distributions — no invented why).
2. Wire the consensus channel (§4) behind a toggle.
3. **A/B via `send_message`:** same question set, **with** consensus grounding vs **without**.
4. **Judge the SPOKEN TURN** on a voice rubric:
   - *concreteness · currency · spoken-register naturalness (no stat-leak)*.
   - **groundedness, split two ways:** (a) **pairing-facts** must match the observations (hard fail
     if not); (b) **causal-glosses** (mechanism/why) — hedge-detection + theory-backing: flag any
     *confident, unhedged, unsupported* mechanism claim (the relocated-fabrication guard).
   - **latency:** measure the **TTFT delta** of adding the consensus section — it's a voice product;
     slower grounding is a regression even if the words are better.
   - **salience-dilution:** diff turns before/after — does adding a co-equal grounding section flatten
     the model toward generic? (Separate channel fixes *slot* contention, not *attention* dilution.)
5. **Pass bar:** with-consensus turns are more concrete/current on item questions, stay natural, and
   don't dilute depth. Judge = founder (note bias).

## 7. Decision
- **Pass →** scale: more item cells (transcript-driven), API-key extraction, productionize the
  parallel channel, periodic re-mine. Mining becomes a compounding WHAT/freshness layer.
- **Fail →** mining is a smaller input than hoped, or stored WHY belongs in a YouTube/editorial
  adapter — but you'll have learned it on a real coaching A/B, cheap.

---

## Who does what
- **Marcus (Desktop/MCP):** §5 transcript collection; run the §6 A/B.
- **Claude Code:** mine item-consensus (§1–3); build the consensus channel + entries (§4, §6.1–2);
  prep the voice rubric; turn transcripts into a ranked `cells.csv` item list.
- **Founder:** seed `cells.csv` with the items real users care about; judge the §6 A/B.

## Open (for external review)
Does grounded item-consensus, fed as internal grounding with turn-time WHY, actually make Eura's
*coaching* sharper — or does the deep editorial corpus already cover it? That's the gate. Everything
up to it is now built or a small idiomatic addition.
