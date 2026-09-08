# Eura Quality Surfaces

**Where Eura's output quality — her taste, coaching, shopping, and feed — is actually tuned.**

This is the refinement map for the fashion knowledge layer (the product's center of gravity).
The three surfaces you'll touch most are the **knowledge graph**, the **brand graph**, and
**looks** — but they are not the whole story. Each surface below independently moves what Eura
says and recommends. Paths are repo-relative; scales were counted from the files (docstrings
carry stale numbers — trust the file).

> Verified by reading the code/data on `main` (2026-07-20), not docstrings. Line anchors drift;
> the file + symbol names are the stable reference.

---

## A. Curated data surfaces — the `.jsonl` / `.json` you edit

These are hand-vouched. Two of them (`brand_graph.jsonl`, `entries.jsonl`) are guarded: they
**travel alone** — never commit them alongside other files, and only on a
`brand-graph-update-*` / `knowledge-rules-update-*` branch (`.githooks/pre-commit` + the
"Curated Data Guard" CI job). See the "Curated data" section of the root `CLAUDE.md`.

### A1. Knowledge graph / curated corpus  ← "the knowledge graph"
- **Role:** stylist-level conditional reasoning entries that make Eura's coaching visibly better
  than a generic LLM (the `anti_chatgpt` differentiation).
- **Data:** `backend/services/fashion/data/entries.jsonl` — **279 entries**.
- **Consumed by:** `services/fashion/knowledge_store.py` (load/validate/cache) →
  `services/fashion/knowledge_selector.py` (`select_knowledge`, IDF keyword scoring, `max_entries=3`,
  `min_score=0.4`) → rendered by `prompts/fashion_reasoning.py` → injected into
  `prompts/eura_coaching_system.py`.
- **Refine by:** editing `entries.jsonl` (or the `knowledge_intake.py` flow). Per entry:
  `type` (`directive`|`context`), `domain`, `rule`, `guidance`/`insight`, `surfaces_when[]`
  (the keyword triggers that control retrieval), `conditions`, `exceptions[]`, `eura_voice`,
  `anti_chatgpt`, `confidence`, `sources[]`.
- **Drives:** which specific, non-generic fashion facts Eura applies mid-conversation.

### A2. Brand graph  ← "the brand graph"
- **Role:** per-brand taste/quality dossier — tier, taste directions, best/skip categories,
  Eura's take. Powers both what she *says* about a brand and which brands the shop/feed steers to.
- **Data:** `backend/services/fashion/data/brand_graph.jsonl` — **105 brands**
  (+ `brand_edge_staging.jsonl`, adjacency edges awaiting merge).
- **Consumed by:** `services/fashion/brand_graph.py` (coaching injection) and
  `services/mart/harness/brand_gate.py` (READ-ONLY, IDF-weighted brand selection for shopping).
- **Refine by:** editing `brand_graph.jsonl` (intake/PR flow). Per record: `brand`, `full_name`,
  `aliases`, `tier`, `price_range`, `taste_directions[]`, `best_categories[]`, `skip_categories[]`
  (a hard non-negotiable in the prompt), `quality_note`, `eura_take`, adjacency/alternatives.
- **Drives:** which brands Eura recommends/avoids and how she talks about them, in chat and commerce.

### A3. Looks  ← "looks"
- **Role:** curated multi-piece outfit templates ("role" slots + Eura's POV per piece) that seed
  feed/shop resolution. A look is an **authored role template**, not a set of fixed products —
  each role resolves to a real product at feed-build time.
- **Data:** `backend/services/mart/harness/data/eura_mart_looks.json` — **4 looks**
  (`rugged_casual_fall`, `old_money_weekend`, `streetwear_everyday`, `minimalist_smart_casual`).
- **Consumed by:** `services/mart/harness/looks.py` / `looks_resolver.py` (role → search query,
  resolved through the ship engine) / `looks_grader.py` (set-coherence).
- **Refine by:** editing `eura_mart_looks.json` (or `looks_intake.py` propose/dispose flow). Per
  role: `slot`, `canonical_category`, `descriptor`, `palette_hint`, `silhouette_hint`, `eura_pov`.
- **Drives:** the coherent "outfit set" behind styling/feed — which real products assemble into a look.

### A4. Aesthetic → product vocab
- **Role:** deterministic translator from an aesthetic word ("gorpcore", "quiet luxury") → product
  search terms + brand-graph taste tags.
- **Data + code:** `backend/services/mart/aesthetic_vocab.py` (`AESTHETIC_VOCAB`, **7 aesthetics**).
- **Refine by:** editing the `AESTHETIC_VOCAB` dict — `product_terms`, `by_garment`, `taste_tags`
  (must stay within the controlled `TASTE_DIRECTIONS`).
- **Drives:** whether "gorpcore jacket" pulls technical shells vs. mis-paraphrased workwear.

### A5. Supporting vocabularies (secondary, still shape output)
- `services/fashion/fit_vocab.py` (cuts/sizing) · `services/fashion/color_vocab.py` (color families)
  · `services/mart/garment_vocab.py` (garment nouns) · `services/pinterest/vocabulary.py`
  (Pinterest → taste vocab) · `services/mart/harness/domains.py` (junk-domain blocklist).

---

## B. Prompt surfaces — the `.py` / `.txt` you edit

### B1. Coaching system prompt (Eura's identity, phrasing, confidence)
- **File:** `backend/prompts/eura_coaching_system.py` — **CRITICAL-risk; do not edit without an
  explicit ask.** Taste identity, voice, phrasing discipline (banned phrases + replacements),
  confidence-tier hedging, disagreement register.
- **Drives:** Eura's voice, honesty register, hedging, and what she never says.

### B2. Fashion reasoning formatter
- **File:** `backend/prompts/fashion_reasoning.py` — turns the corpus / brand graph / Tavily results
  into prompt sections (three section templates; voice vs text renderers).
- **Drives:** *how* curated knowledge is phrased into the prompt (application vs recitation) and the
  token budget per entry.

### B3. Need generator (feed needs)
- **File:** `backend/services/mart/harness/need_generator.py` — the LLM step turning a profile into
  feed Needs; `_color_guidance` + `_season_guidance` soft-bias by undertone/season.
- **Drives:** what pieces appear in the proactive mart feed.

### B4. Camera / CV scoring prompts
- **Files:** `backend/methods/prompts/score_outfit_structured_from_photo.txt` (outfit scoring) and
  `backend/services/computer_vision/prompts/color_palette_analysis.txt` (seasonal color).
- **Drives:** what Eura says when she "looks at" an outfit (invocation-only camera) and the palette
  she assigns.

### B5. Pinterest cold-start extraction
- **Files:** `backend/services/pinterest/signal_extractor.py` (`SIGNAL_EXTRACTION_PROMPT`, per-image)
  and `services/pinterest/style_extractor.py` (cluster-level GPT-4V → Style DNA).
- **Drives:** how well Eura "gets" a user on session 1 before conversation history exists.

---

## C. Env / config levers — arms you turn on/off (`backend/utils/config.py`)

- **`EURA_WEB_ENRICHMENT_ENABLED` + `TAVILY_API_KEY`** — the third knowledge arm
  (`services/fashion/web_enrichment.py`). Live search that fires on an entity signal and injects
  only when the curated corpus didn't cover it. **ON in Railway/prod; OFF in the local sim** — so
  local knowledge reports understate coverage on celebrity/brand-heavy queries.
- **`EURA_SHOP_ENABLED`** — gates live product search and flips the coaching prompt between
  `commerce_active` / `commerce_ban`.
- **`EURA_SHOP_SOURCE_QUALITY`**, `EURA_SHOP_TASTE_REORDER`, shop timeouts/retries — shape the
  standalone shop path's quality/ordering.
- **`STYLE_DNA_*`**, **`CV_*`** — Pinterest pin caps / board-confidence and CV segmentation
  thresholds (cold-start taste breadth + camera-read quality).

---

## Gotchas
- **Controlled taste vocabulary is duplicated.** `TASTE_DIRECTIONS`
  (`services/fashion/brand_graph_schema.py`, source of truth + validator) and `_GRAPH_TAGS`
  (`services/mart/harness/brand_gate.py`) are two literals that **must stay in sync** — a drift risk
  when adding a tag. **10 tags** today.
- **Docstrings carry stale scale numbers** ("~220 entries", "274-entry"). The live files are
  279 entries / 105 brands / 4 looks — refine against the file, not the comment.
- **Two curated files are guarded** (`brand_graph.jsonl`, `entries.jsonl`) — they travel alone.
