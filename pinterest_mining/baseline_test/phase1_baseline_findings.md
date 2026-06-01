# Eura Phase 1 — Baseline Findings

**Run:** 2026-05-30 · 15 turns · 2 personas via `eura-profile-injection` MCP
**Personas:** `test_marcus_baseline_1` (minimal/streetwear, 28M, 10 turns) · `test_classic_baseline_1` (classic/old-money, 33M, 5 turns)
**Artifacts:** `transcripts.jsonl` (raw capture) · `cells.csv` (ranked query-loop seed)

---

## 1. Baseline read — how a natural Eura turn sounds today

- **Tone:** confident, declarative, lightly opinionated ("Dark jeans, hands down"; "Not your move"). Reads like a stylist friend, not a search engine. On-brand.
- **Length:** 2–5 sentences, ~40–80 words. Almost every turn ends with **one** forward-moving question ("What's the vibe?", "Do you have a lightweight suit already?"). Consistent and voice-appropriate.
- **Knowledge use:** applied silently — **no turn ever recited a rule or stat aloud.** The "don't recite, apply naturally" header is holding in practice. This is the good news for the consensus-layer plan: the modality discipline is real, so injected grounding doesn't leak as a stat dump.
- **Personalization:** strong **when wardrobe context is present** — persona 2 got "grey trousers and your cream OCBD… brown loafers" verbatim from the seed. Within-session memory also holds (persona 1 recalled "your cognac brown jacket" three turns later).

## 2. Critical findings (decision-relevant, beyond tone/length)

### F1 — The Taste Ledger is not capturing anything from conversation. *(highest priority)*
Across all 15 turns, every `send_message` returned `known_facts_changed: {}`. Post-session `inspect_state` for both personas: `taste_signals: []`, `preference_facts: []`, `items_worn: []`, `what_worked: []`, `turn_count: null`. Marcus stated a cognac jacket and described a full outfit; none of it distilled.
- **Boundary is precise:** *seeded* profile data is read and applied at coaching time (see F4); *conversationally-expressed* facts are never written back. The Ledger works as a **read** substrate but its **write/distill path from live turns is inert** in this build.
- **Why it matters:** per the altitude review, the Ledger — not the corpus — is the moat. A coaching loop that doesn't learn within/after a session can't compound. This is more urgent than any consensus-layer work; the consensus layer raises the floor, but an inert Ledger means there's no moat to raise it toward.
- **Verify:** is distillation async/batched (and just hadn't fired at inspect time), or is the write path actually broken? Check the distill trigger and whether `known_facts_changed` is ever non-empty in production.

### F2 — `set_profile` `preferences` ingestion: dict shape silently corrupts. *(plan bug)*
- Persona 1 seeded `preferences` as a **dict** (`{likes:[...], owns_mentioned:[...]}` — the shape in the testing-plan example). Result: `wardrobe_knowledge` stored the literal **keys** `["likes","owns_mentioned","likes","owns_mentioned"]` — values dropped. Coaching never knew Marcus owned a leather jacket.
- Persona 2 seeded `preferences` as a **list of strings**. Result: `wardrobe_knowledge` stored the real values, and coaching used them accurately.
- **Fix:** update the plan's `set_profile` example to use the **list** form for `preferences`. Re-run persona 1 if its wardrobe-grounded turns matter for the baseline.

### F3 — Knowledge selection is unreliable, and worst exactly where it's most testable: color.
Per-turn `knowledge_fired` (now surfaced — see F6) shows wide variance:
- **Color queries are the weak spot.** "What goes with olive green" fired 0/3 color entries (got aesthetic-framework + Pitti Uomo). "Brown and navy" fired 0/3 relevant (accessories/office/Blundstone). "Grey trousers colors" fired 1/3. The corpus has ~18 color entries; for direct color asks they mostly don't fire — answers are pure base-model.
- **A specific entry over-fires:** `bomber_jacket_over_knitwear_not_blazer_mechanism` fired on 3+ jacket/blazer turns, including a **blazer** outfit (near anti-match).
- **Sometimes nothing fires:** the old-money identity question returned `knowledge_count: 0`.
- **Aesthetic/cultural selection is comparatively good** (streetwear question fired Nigo / athleisure-threshold cleanly).
- **Implication for the consensus layer:** an item/combination-conditioned consensus layer would directly fix the color/pairing misfires — these are exactly "how is X actually worn" queries. But it also means the **existing selector** (`select_knowledge`, `min_score=0.08`) needs an audit independent of the consensus work; a parallel channel won't help if the primary selector is mis-ranking.

### F4 — Stored dislikes ARE applied (the one Ledger path that works end-to-end).
Persona 2 (dislike: `skinny fits`) asked about a slim/skinny trouser → "Not your move… slim-skinny reads as trying too hard," and `skinny_jean_irony_window_closed` fired. So `rejections → dislikes_constraints → applied at coaching` works. Contrast with F1: seeded constraints apply, learned constraints aren't captured.

### F5 — `rate_outfit` doesn't actually rate.
Both rate turns validated + asked a follow-up ("This works—clean foundation. What's the occasion?") with no verdict, score, or specific critique. Fastest turns (1.7s, 3.0s). May be intended (conversational), but it under-delivers on an explicit "rate this" — worth a product decision.

### F6 — `knowledge_fired` IS surfaced (plan correction).
The plan and tool docstring say V0 returns count only. In practice every turn returned the full per-entry list with `type`/`domain`/`rule`. Captured in `transcripts.jsonl`. Good — Phase 2's generic-drift judgment can see exactly what fired.

## 3. Latency baseline (voice path, `modality="voice"`)
- First call (cold lazy-load): **10.8s** — exclude from baseline.
- Warm steady-state: **~1.7–5.5s** typical.
- **Outlier: 17.5s** on the summer-wedding turn, which moved the FSM to `researching` (intent `venue_dress_code`). The `researching` state appears to trigger heavier work — flag for the Phase-2 TTFT budget, since adding a consensus section on top of a `researching` turn could compound.

## 4. Recommended sequencing into Phase 2
1. **Resolve F1 first.** An inert Ledger is a bigger threat than corpus depth. Confirm whether distillation is broken or just async, and fix/verify the write path before investing in consensus mining.
2. **Audit `select_knowledge` (F3)** independently — especially color-domain ranking and the bomber-jacket over-fire — so the A/B isn't measuring against a mis-ranking baseline.
3. **Then** build the consensus layer as the altitude doc's separate channel, and run the with/without A/B on the **`brown leather jacket`** artifact (rank 1 in `cells.csv`), judging the **spoken turn** on concreteness, currency, groundedness, register-naturalness, **TTFT**, generic-drift.
4. Fix the plan's `preferences` list-shape example (F2) and re-seed persona 1 if needed.

## 5. Cleanup note
Both `test_`-prefixed users are **still seeded** (not reset) so you can `inspect_state` them yourself. `reset(user_id)` each when done.
