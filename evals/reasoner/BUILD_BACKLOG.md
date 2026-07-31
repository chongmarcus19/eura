# Reasoning-multiplexer — prioritized build backlog

Every remaining piece, ordered, with acceptance criteria. Consolidated from board #435–#442 + the
blind A/B run. **Governing frame (Marcus):** A/B/C is Eura THINKING IN THE BACKGROUND; the product is
what she SAYS. So we tune the COACHING output, run the reasoner async, and preserve Marcus's coaching
rules. Fork-vs-prod is a tuning mirror, **not a gate** (#440).

Status legend: ✅ done · 🔨 ready to build · ⛔ blocked on a Marcus decision · 🅼 Marcus/Wahab lane.

---

## P0 — Correctness: make "the fork keeps Marcus's rules" TRUE
The fork is currently WRONG on this; nothing else matters until it's true.

- **P0.1 — Un-strip `styling_knowledge` (slice-1 fidelity).** ✅ *(Option A, board #444 decision 1)*
  - Landed: `FORK_STRIPPED_SECTIONS` and `FORK_POINTER_REWRITES` both empty; the mechanism stays so
    P3.1 is a registry edit. The pointer rewrite retired with the strip that orphaned the referent.
  - Acceptance met by `test_founder_coaching_rules_are_byte_present_in_the_fork` (13 named founder
    persona/phrasing/confidence-tier rules asserted byte-present, gated on prod) plus
    `test_fork_prompt_equals_prod_prompt_while_no_slice_is_active` (the stronger whole-prompt form).
  - The slice-1 predicted delta in `STRIP_STEP0_MEASUREMENT.md` is marked SUPERSEDED/REVERTED, not
    deleted — it is P3.1's starting point.
  - Why: slice-1 strips the whole section, which bundles B-duplicated mechanics WITH founder coaching
    rules B can't supply (confidence-tier hedging, acts-not-explains, elevation-over-validation,
    accessories-first, camera-offer, missing-item bridge). Items 1–2 are the CLAUDE.md-protected
    "phrasing by confidence tier." (#442 §1)
  - Acceptance: `build_coaching_prompt_fork` renders the full `styling_knowledge` section; an audit/test
    proves every persona/phrasing/confidence-tier rule present in prod is byte-present in the fork
    prompt. Cost ~2200 tokens — Marcus has deprioritized token cost, so acceptable now.
  - Decision needed: **Option A** (un-strip whole section now) vs **Option B** (split section so the
    strip is mechanics-only — deferred to P3.1).

- **P0.2 — Narrator matches prod behavior.** ✅ *(commit fbdae4c0)*
  - Reaction question restored, agree-and-stop removed; level-in-words kept (score deleted, Marcus
    confirmed); 30/35-word cap already matched prod. 24 fork tests green.

---

## P1 — Make the brain GOOD (the biggest quality levers)

- **P1.1 — Situation layer BELOW B.** 🔨 *(the load-bearing fine-tune)*
  - Why: the blind A/B shows occasion lives INSIDE B as a hard binary veto — 16/26 outfits got a flat
    "no" for "a night out", `almost`=0. That's the shape Marcus banned in #435 ("good outfit, wrong
    occasion ≠ broken"). (#441, #442 §3)
  - Build: B judges garments as garments (verdict can be CLEAN even when occasion is wrong). A SEPARATE
    situation signal takes B-perception + occasion/weather/setting → its own occasion-fit read. C
    synthesizes BOTH.
  - Acceptance: on a casual-but-clean outfit + "night out", disposition = **almost** with a clear
    occasion reason ("great outfit, but dress it up for a night out"), NOT "no". The `almost` band
    reappears. Occasion no longer vetoes a clean garment verdict.

- **P1.2 — Selector anchoring fix.** *(kills knowledge noise BOTH arms suffer; proposal in
  SELECTOR_ANCHORING_PROPOSAL.md)*
  - **Step 1 — reasoner-side.** ✅ *(board #444 §2; predicted delta `8b3cd679` → code `d3e6764b`)*
    `pipeline.strip_occasion_tokens` subtracts the structured occasion's tokens from B's keyword
    transcript; the occasion still reaches the selector once, as the hard gate. Retrieval-only.
    Acceptance PARTLY met and the miss is the finding: `texture_invites_touch` stops firing on all
    three probe photos ✅, controls unchanged ✅, `mens_chinos` still fires (channel (b), predicted) —
    but grey_fit's top-3 does **not** become proportion mechanics ❌. Those entries were never
    evicted at `max_entries=3`; they are DISQUALIFIED by the occasion hard gate, because
    `_score_entry` matches occasion by exact string and the context carries raw free text
    ("date night") against a controlled corpus vocabulary (casual / going-out / …). See
    `SELECTOR_ANCHORING_PROPOSAL.md` §7. **New item, not built** (prod selector = deferred Step 2
    lane + Wahab's vocabulary lane); may share a root with P1.1's occasion binary veto.
  - **Step 2 — prod-side.** ⛔ Phrase-coverage ≥0.50 anchor gate in `knowledge_selector`. Fixes
    channel-(b). Acceptance: `mens_chinos` suppressed on all six outfit contexts, kept #1 on its own
    control, controls unchanged; re-run over PROD coaching transcripts before landing. **Decision:
    build now vs fold into Wahab's Monday pass.**
  - **Step 3 — data-side.** 🅼 Curate the generic `surfaces_when` phrases in `entries.jsonl`
    (curated-data-guarded, `knowledge-rules-update-*` branch = Wahab's Monday pass).

---

## P2 — Supporting brain work

- **P2.1 — Weather emission** at both mechanic sites. 🔨 Feeds P1.1. Acceptance: weather reaches the
  situation signal; a hot-weather + heavy-layer outfit surfaces a weather note.
- **P2.2 — Occasion-floor calibration.** Likely SUBSUMED by P1.1 (don't tune the in-B floor if occasion
  moves out of B). Resolve as part of P1.1, not separately.
- **P2.3 — `opera_pump` "black tie" false-fire** (flagged #437 §5): bag-of-words reads tie+black as
  "black tie". Needs bigram/adjacency. Own measurement first. Low priority.

---

## P3 — Slices done right (strip ONLY B-duplicated content)

- **P3.1 — Slice-1 split** (Option B): split `styling_knowledge` into mechanics (strip — B supplies it)
  vs coaching-rules (keep). The proper version of P0.1. Acceptance: mechanics-only strip; every coaching
  rule still byte-present; fork-before-vs-fork-after shows no coaching degradation.
- **P3.2 — Slice 2+** with #431 §4 validation (fork-BEFORE vs fork-AFTER, verdict held constant — one
  variable). Acceptance per slice: fork-after ≥ fork-before on a held verdict; the stripped content is
  provably B-duplicated.
- Held: slice 3B (counterfactual-gated), Cluster R (2 consumers), slices 4/5/6, default_diversity.

---

## P4 — Latency (background async engineering — NOT a blocker)
Per the frame: the live reply is prod-speed; the reasoner read arrives a beat later.

- **P4.1 — Async wiring.** 🔨 Live coaching reacts at prod speed; the reasoner (A+B+C, ~48s) runs in the
  background and its considered read lands a beat later / next turn. Acceptance: the spoken reply is not
  blocked on A+B+C.
- **P4.2 — Latency opts** ⛔ (pick a path): trim B output (~15s), collapse Phase A into B (B already
  sees the image, ~4s), prompt-cache (cache_read=0 today), Haiku for B/C (~12–15s total, verdict-quality
  risk). Safe opts → ~28s. Acceptance: chosen target met without a verdict-quality regression on the
  A/B mirror. **Decision: which path.**

---

## P5 — Ship

- **P5.1 — Live-path verdict wiring.** The reasoner must RUN and populate the verdict into session state
  on a live rating turn so the fork engages (today the harness sets it manually). Acceptance: a live
  "rate me" turn produces a reasoner verdict the fork narrator voices.
- **P5.2 — Merge criterion (reframed).** No longer fork≥prod. New bar (Marcus to confirm): brain good
  (P1 done) + fast enough via async (P4.1) + coaching rules preserved (P0.1). Acceptance: Marcus states
  the ship bar; a live `verdict_photo` pass confirms it.

---

## Parallel / ongoing
- **Taste refinement** 🅼 — Marcus+Wahab, separate post-prod phase.
- **CD's structured read** of `blind_ab_26_labeled.md` — where fork coaching beats/loses prod (tuning
  input, not a gate).
- **Blind A/B on Marcus's OWN profile + fits** — the confirming pass (current run is seeded + not-his).

## ⛔ Marcus decisions that unblock the above
1. **P0.1** slice fix: Option A (un-strip now) vs B (split) — *leaning A*.
2. **P1.2 Step 2** anchoring prod gate: build now vs Wahab's Monday pass.
3. **P4.2** latency path: which opts (and is Haiku's verdict-quality risk acceptable).
4. **P5.2** the reframed merge bar.
5. Enhancement gate: fire on minor-only YES, or only clean (open since #435 §6).
