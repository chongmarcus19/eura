# Eura Style-Rule Mining Pipeline — v0.2 Spec (Pinterest)

> Founder-side research tool. Not a user-facing feature. Goal: source high-quality,
> **conditional** styling rules from curated Pinterest boards to improve Eura's stylist.
> This document is the build brief for a coding agent.
>
> **Changelog v0.1 → v0.2:** hard board-independence floor (exemplar weight can no longer
> substitute for it); controlled aesthetic vocabulary + `other/unsure` escape (the partition
> key is now constrained, not free-text); aesthetic consistency added to the gold-set check
> (measured as consistency/agreement, not accuracy); board_count defined as the distinct
> union of sources post-dedup; rejection signature scoped to full conditions; corpus
> feasibility back-of-envelope added (binding constraint = boards per aesthetic).

---

## 1. Purpose

Eura's stylist quality depends on a base of styling heuristics. Rather than hand-author
them, we mine them from curated visual sources, extract structured observations, induce
recurring patterns across many examples, and have the founder vet the result.

v0 proves the loop end-to-end on **one source (Pinterest)** and answers the only question
that matters before scaling: *do the mined rules measurably improve Eura's outfit output?*

**Known v0 assumption (named, not hidden):** the corpus is "pins from curated boards,"
which has no good-vs-bad grading. Stage B therefore learns *what is common in curated
content* and treats common as good. This biases toward safe/generic rules; the
exemplar weighting in §5 is the cheap partial fix — but it must never override
board-independence (§5 Stage B, rule 5a).

---

## 2. Scope

**In scope (v0):**
- One source adapter: Pinterest.
- Full pipeline: discover → fetch → observe → induce → vet → export.
- Local-only, batch execution (not a live/always-on service).
- Output: ~100–200 founder-vetted conditional rules + a context digest.

**Out of scope (v0 — design for, don't build):**
- Other platforms (YouTube, Instagram, TikTok, blogs). Adapter interface makes them
  additive, but only Pinterest is implemented now.
- Video transcription (Pinterest is static images — not needed).
- Embedding-based clustering (tag-bucketing is sufficient at v0 scale — see §5 Stage B).
- Account-rotation / block-recovery automation (manual for v0).
- Any product-facing integration beyond the validation gate.

### Corpus feasibility — check BEFORE step 0
The binding constraint is **boards per aesthetic**, not total pins. Rough model:
- ~5–8 target aesthetics (from the controlled vocabulary, §5).
- Each rule needs principles recurring across **≥2 distinct boards** → realistically
  ~5–10 boards per aesthetic for recurrence to surface.
- → **~35–55 boards total.** Pins are effectively unconstrained (any curated board has
  50–300; after low-confidence + dedup, ~50–100 usable each → a few thousand observations,
  ample for 100–200 rules).

**Go/no-go red flag:** any target aesthetic with **< ~5 boards** will starve silently under
the ≥2-board floor. Count your board list per aesthetic first; gather more or drop that
aesthetic from v0 rather than discovering the gap late.

---

## 3. Architecture — source-agnostic, adapter pattern

Build a normalizer with **thin per-platform adapters**. Everything after extraction is
platform-blind. Adding a platform later = writing one adapter, nothing downstream changes.

```
[Pinterest adapter] ─┐
[future: YouTube]  ─┤→ RawItem → Stage A (observe) → Stage B (induce) → Vetting → Rule store → Export
[future: IG/TikTok]─┘
```

- **Adapter** = the only platform-specific code. Handles navigation + content capture.
- **Stage A / B / Vetting / Store / Export** = shared, source-agnostic.

---

## 4. Adapter contract

```
discover(source_ref) -> list[ContentRef]
    # source_ref = a board URL (Pinterest), channel (YouTube), etc.

fetch(content_ref) -> RawItem
    # RawItem = {
    #   media:        bytes        # TRANSIENT — not persisted (see §9)
    #   caption:      str | null   # alt text / pin description / etc.
    #   source_meta:  { platform, board_id, item_id, item_url, captured_at }
    # }
```

`board_id` is mandatory — board identity is what support counting depends on (§5 Stage B).
For platforms without "boards," map the equivalent (creator/channel).

**Pinterest adapter (v0 implementation):**
- `discover(board_url)`: navigate the board, scroll to lazy-load pins, collect pin URLs +
  image URLs.
- `fetch(pin)`: return the pin image (transient), alt/description text, source_meta.
- Run input = a founder-supplied board list (flat config), each board tagged with its
  controlled-vocab `aesthetic` and an optional `exemplar: true` flag.

---

## 5. Pipeline stages

### Controlled aesthetic vocabulary (load-bearing — define first)
Aesthetic is the **partition key** for Stage B, so it must not be free text (free text
fragments buckets and dilutes support). Define a fixed enum, e.g.:
`[minimal, old-money, streetwear, clean-girl, y2k, classic-tailored, athleisure,
boho, edgy, ...]` (founder owns this list) plus a mandatory `other/unsure` value so the
model never force-fits a novel look into the wrong bucket. Stage A must choose from this
enum only. This single constraint underpins board-independence, partition quality, and the
feasibility count — it's the highest-leverage decision in the spec.

### Stage A — Observation extraction (per image, mechanical)
- Send each pin image (+ caption) to a **vision model**.
- Output **structured attributes only — no generalization.** A single image never produces
  a "rule." This separation is the main hallucination guard.
- `aesthetic_tags` must be drawn from the controlled vocabulary (above), `other/unsure`
  allowed.
- One image = one observation. `extraction_confidence` is self-reported → spot-check it.

**Stage A gold-set check (run BEFORE trusting Stage A at scale):**
- Hand-label a gold set (30–50 pins) for garments, colors, proportion.
- Run Stage A; compare to labels; record per-field **accuracy** for these objective fields.
- **For aesthetic, measure consistency/agreement, not accuracy** (aesthetic has no objective
  ground truth): (a) does the model tag visually-similar pins the same way? (b) does the
  founder agree with the tag? Low consistency here means the partition is unreliable — fix
  the prompt or tighten the vocabulary before mining.

### Stage B — Rule induction, **partitioned by aesthetic** (NOT whole-corpus pooling)

Do NOT pool all observations and emit one rule. Process as follows:

1. **Partition** observations by `aesthetic_tags` (controlled vocab). Multi-membership
   allowed. `other/unsure` observations are held out of induction (logged, not mined).
   Tag-bucketing only for v0; embeddings are the scale path (out of scope).
2. **Within each bucket, induce principle-level rules** — proportion/volume, color,
   layering, fit, occasion. Aesthetic is the *scope* (→ `conditions.aesthetic`); the rule is
   a **transferable, generative heuristic**, never a bare label ("in streetwear, oversized
   top → taper or crop the bottom," not "this is good streetwear").
3. **Support counted by distinct boards, not pins.** Track `pin_count` and `board_count`.
   `board_count` is the **distinct union of backing boards computed POST-dedup** (when dedup
   merges the same rule across overlapping buckets, union the sources — never sum them).
4. **Exclude `extraction_confidence: low` observations from support counts.** They may
   inform a candidate but don't count toward the floor.
5. **Threshold (two parts — both must hold):**
   - **5a. Hard independence floor:** `distinct_physical_board_count ≥ 2` (configurable, 2–3),
     **counted before any weighting.** Exemplar status can NOT satisfy this floor — a single
     exemplar board is still one board. This protects against "one stylist's taste
     manufactures a rule."
   - **5b. Exemplar weighting (ranking only):** above the floor, exemplar boards boost the
     rule's `confidence`/queue ranking. Weight influences priority and confidence — never
     independence.
6. If a bucket is too large for one context window, sub-split by `principle` before inducing.

### Vetting — layered, founder is the final gate
1. **Deterministic gates (first, cheap):**
   - schema validation
   - dedup (near-identical observations and rules; union sources on merge per §5.3)
   - contradiction detection (flag, don't auto-resolve — encode as conditions instead)
   - independence floor + board threshold (§5.5)
   - **rejected-rule filter:** drop candidates matching a prior founder rejection (§6),
     where matching is scoped to the **full condition set** (see §6 note on the tradeoff).
2. **Model as triage, not judge:** group candidates, flag conflicts and borderline
   (near-threshold) claims. Good at organizing, not trusted as the gate.
3. **Founder review queue:** approve/reject at the **rule** level. **Order by contestedness
   — borderline/near-threshold rules first**, not by support descending. High-support rules
   are self-evident; founder attention belongs on contestable calls. Rejections persist (§6).

---

## 6. Data models

### Observation (Stage A output)
```json
{
  "observation_id": "uuid",
  "source": { "platform": "pinterest", "board_id": "...", "item_id": "...",
              "item_url": "...", "captured_at": "iso8601" },
  "garments": [
    { "type": "blazer", "fit": "oversized", "color": "camel", "details": ["notch lapel"] }
  ],
  "silhouette": "string",
  "color_palette": ["camel", "white", "black"],
  "proportion": "fitted top / wide-leg bottom",
  "occasion_signals": ["smart-casual"],
  "aesthetic_tags": ["streetwear"],            // controlled vocab only; may be ["other/unsure"]
  "raw_caption": "string|null",
  "extractor_notes": "string|null",
  "extraction_confidence": "high|med|low"
}
```

### Rule (Stage B output) — **conditional by design**
```json
{
  "rule_id": "vol_balance_001",
  "heuristic": "Pair wide-leg bottoms with a fitted or cropped top",
  "principle": "volume_balance",
  "conditions": {
    "body_type": ["all"],
    "occasion": ["casual", "smart-casual"],
    "aesthetic": ["streetwear"]
  },
  "pin_count": 14,
  "board_count": 5,                 // distinct union of sources, POST-dedup
  "distinct_physical_boards": 5,    // pre-weighting; must satisfy §5.5a floor
  "sources": ["pinterest/boardA", "pinterest/boardB", "pinterest/boardC"],
  "confidence": "high|med|low",     // exemplar weighting affects this, not the floor
  "status": "candidate|vetted|rejected",
  "vetted_by": "founder|null",
  "created_at": "iso8601"
}
```
Conflicting heuristics are NOT reconciled by picking a winner — stored as separate rules
differentiated by `conditions`. That conditional structure *is* Eura's edge.

### Rejected-rule memory (re-run hygiene)
```json
{ "rejected_rules": [
  { "signature": "principle + normalized_heuristic + FULL conditions object",
    "rejected_at": "iso8601" }
] }
```
**Signature scope tradeoff (deliberate choice):** the signature includes the *full condition
set*, so rejection is scoped to the exact conditions present at rejection time. This means a
near-duplicate rule under *different* conditions can re-surface later — accepted on purpose.
Re-surfacing a borderline rule costs one founder click; permanently and silently killing a
valid rule under conditions the founder never judged is the worse failure. We bias toward
re-surfacing.

---

## 7. Tech stack

| Layer | Choice | Notes |
|---|---|---|
| Browser navigation | Kimi WebBridge + Claude Code (Method 1) | Free; drives a dedicated Chrome profile via CDP. Try **logged-out** first. **Riskiest, least-proven component — see step 0 + fallback.** |
| Fallback navigation | Pinterest data export / simpler image collector | If the bridge can't reliably handle infinite scroll, switch — don't debug a third-party beta on the critical path. |
| Vision (Stage A) | Vision-capable model | Dominant cost line. Batch it. |
| Induction + triage (Stage B / vet) | Claude | Cheap relative to vision; once per batch. |
| Storage | SQLite (local) | Tables: `observations`, `rules`, `rule_sources` (join), `rejected_rules`. |
| Founder review | Minimal CLI or status-flag file | Approve/reject; flips `status`; writes rejections. |

---

## 8. Operational isolation (hard requirements)
- Dedicated **`mira_research`** Chrome profile — never personal or Eura-brand. WebBridge
  gets CDP-level control of whatever profile it drives.
- **Try logged-out first.** Public boards keep exposure **low and deliberately minimized** —
  not "zero." Automated access can violate ToS regardless of login state; we accept a low,
  contained risk isolated to a disposable profile.
- If a login wall blocks needed content, fall back to a **disposable** research account,
  warmed manually before automating. Never personal, never the brand account.
- Keep board list + config separate from any account so re-spinning is a quick swap.

---

## 9. IP & data-retention boundary
- Mine **abstract heuristics** (ideas/facts — not copyrightable). Source images are.
  (This addresses *copyright*, not the separate *scraping/access* question in §8.)
- Media is **transient input** to Stage A only. **Do not persist or surface source media.**
- Persist only: structured observations, rules, provenance **pointers** (URLs/IDs).
- Never attribute named-creator advice to end users.

---

## 10. Success criteria — the validation gate (concrete + skew-aware)

The **only** definition of success — must be a real test, not a vibe check.

1. Loop runs end-to-end and produces **100–200 vetted conditional rules**.
2. **Evaluation protocol:**
   - **Fixed test-prompt set (N ≈ 20–30)** *spanning multiple aesthetics, including
     lightly-mined ones.* This set doubles as the skew detector: if rules only help
     heavily-mined aesthetics and regress elsewhere, it shows here.
   - Per prompt, generate two outputs: **with** the rule digest and **without**.
   - **Blind A/B:** strip which-is-which; randomize order; judge against a short fixed rubric
     (coherence, specificity, occasion-fit, aesthetic-accuracy — 1–5 each).
   - Judge = founder for v0 (note the bias; a second rater later is better).
   - **Pass bar:** "with" wins on the rubric by a pre-declared margin **and** does not
     regress on the lightly-mined aesthetics.

→ Pass → green-light YouTube / IG / TikTok adapters. Fail → learned with **one** adapter,
not five.

---

## 11. Open decision to confirm before building
How should the rule corpus reach Eura's stylist?
- **(A) Context digest** — export a compact rule set loaded into the stylist's context at
  inference. Simpler; good while the corpus is small.
- **(B) Structured retrieval** — stylist queries the rule DB by condition at inference.
  Scales better; more plumbing.

**Recommendation for v0:** SQLite as source of truth **+** export step emitting a compact
digest (A). Defer (B) until corpus size justifies it. *Confirm before the agent starts —
drives the export format.*

---

## 12. Suggested build order
0. **De-risk the bridge (binary spike).** `mira_research` profile; WebBridge + Claude Code;
   verify reliable navigate + scroll + collect on one public board logged-out. Time-box ~2
   evenings — if not reliable, switch to the §7 fallback. Don't let plumbing eat extraction
   time.
1. Define the controlled aesthetic vocabulary (§5) and tag the board list; run the §2
   feasibility check (boards-per-aesthetic go/no-go).
2. Pinterest adapter: `discover` + `fetch` → `RawItem`.
3. Stage A extractor (vision) → observations in SQLite. **Run the gold-set check (§5),
   including aesthetic consistency, before proceeding.**
4. Stage B induction (partitioned by aesthetic; independence floor + board threshold) +
   deterministic gates → candidate rules.
5. Founder review queue (ordered by contestedness) → vetted rules; persist rejections.
6. Export digest → run the §10 evaluation protocol against Eura's stylist.
