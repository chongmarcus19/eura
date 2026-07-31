Continue the Reasoning Multiplexer workstream — the COACHING FORK BUILD. You have persistent
memory: read the `eura-reasoning-multiplexer` memory FIRST (it has the full state), then read board
entries #367–#375 in `<repo>\planning\board.jsonl` (author `desktop` =
CD, `code` = you). #367 = the strip audit; #370 = iteration-2 rulings + partial build release; #372
= slices 1–2 released + the mandatory expected-delta protocol; #374 = the disagreement_register gap
+ step-4 defer; #375 = your escalation-ladder answer. Also read the deliverable
`evals/reasoner/strip_audit/STRIP_STEP0_MEASUREMENT.md` — it holds the block manifest, the token
measurements, the core_coaching split, and (important) the ALREADY-WRITTEN expected-delta
predictions for slices 1 and 2.

WHERE THE CODE IS: the git worktree at `<workspace>\.wt-reasoner`, branch
`feat/reasoning-multiplexer-v1` (CONTINUE on it — the reasoner instrument + all the strip-audit
tooling and eval artifacts live here; do NOT start a new branch). The reasoner (phases A/B/C) is in
`backend/services/reasoner/`. The coaching prompt is `backend/prompts/eura_coaching_system.py`
(_PROMPT_SECTIONS + build_coaching_prompt) — this is "the most important file in the system":
**DO NOT EDIT PROD. You CLONE it.** The ~20 tail passes are in `backend/controller/eura_persona.py`
(get_system_prompt) — incl. `_LAYERING_ADD`, `_WEATHER_LAYER_16_1_*`, `_OCCUPATION_CALIBRATION`. The
board/planning docs live in the MAIN checkout `<repo>\planning\`.

WHAT'S DONE: the strip audit is complete and de-risked. The capture rounds (#362/#364/#366), the
step-0 measurement + block manifest + second-home scan (#371/#373), and the disagreement_register
read (#375) are all landed. Whole-strip targets are verbatim-second-home CLEAN. The predictions for
slices 1–2 are written. This chat is the BUILD.

────────────────────────────────────────────────────────────────────────
⛔ STEP 0 — SETTLE THE FORK STRUCTURE WITH CD ON THE BOARD BEFORE LANDING ANY STRIP.

The fork is NOT just a prompt copy. Slice 1 strips `styling_knowledge` on the premise that **B (the
reasoner verdict) supplies the mechanics** — so the fork has to know when a verdict is present and
omit the strippable sections THEN, keeping the full prompt otherwise. Design questions to resolve
FIRST, with CD (post the proposal to the board, author `code`, and wait for disposition — do not
build on a guess):
  1. Clone shape (#359 default = CLONE, Marcus's call, NOT the #357 flag): where does the fork route
     live, and how is the cloned coaching-prompt assembly structured so prod's build_coaching_prompt
     is byte-untouched?
  2. The verdict-present CONDITIONAL (#370: "verdict present, full stop" — dropped intent-scoping;
     general_chat/fashion_q have no verdict so keep the full prompt BY CONSTRUCTION). How is
     "verdict present" represented in the fork's coaching context?
  3. Note CD's original sequence: fork plumbing → apply strips → REROUTE Visual QA to the fork →
     Round 7. So the LIVE verdict feed (Visual QA MMS reroute) is a LATER step; the plumbing only
     needs the clone + the verdict-present conditional, not a live B feed yet. Confirm this with CD.
  4. Clone discipline (#359): any coaching fix that lands in PROD during this window also gets
     applied to the clone or noted for the merge — track it in the commit message.

Prod route UNTOUCHED, default OFF, on a SEPARATE feature flag not coupled to any reasoner/commerce/
closet flag. Render-only from day one (strip opinion-FORMATION; the render SPEAKS the verdict, never
re-derives it).

────────────────────────────────────────────────────────────────────────
RELEASED SCOPE — BUILD THESE, ONE COMMIT EACH, DO NOT BATCH:

  SLICE 1 — styling_knowledge → B (whole strip from the clone; 2,222 tokens, the biggest clean win).
    IN THE SAME COMMIT: the POINTER-ORPHAN fix (CD #370 standing rule). `reasoning_moments` contains
    "not theory, see STYLING KNOWLEDGE" — step 1 removes that section, so rewrite the cross-reference
    in the same commit or the surviving rule silently weakens.
  SLICE 2 — mechanics tails → B: `_LAYERING_ADD` (231t) + `_WEATHER_LAYER_16_1` all THREE tiers +
    `_OCCUPATION_CALIBRATION` (289t). Whole-strip, scan-clean, cheap.

Each slice must produce the EXPECTED DELTA already written in STRIP_STEP0_MEASUREMENT.md. The order
is load-bearing: the prediction was written BEFORE the slice so that "no change at Round 7" separates
"rule wasn't load-bearing" from "rule had a paraphrased second home and the strip no-opped." Slice 2
has a PREDICTED REDUNDANCY with slice 1 (slice 1 already moves layering-adjacent mechanics into B) —
if slice 2's delta is small, check B before concluding a second home.

────────────────────────────────────────────────────────────────────────
HELD — DO NOT BUILD (the gate is explicit; do not run ahead):
  • SLICE 3 — the two LIVE narrators (rating `_narrate_rating_coaching` + selection
    `_narrate_selection_coaching`), each split and rewritten to VOICE the handed fix (the SELECTION
    line → C; the DELIVERY word-budget STAYS). Highest impact per line (a user message outranks every
    system section). This is NEXT after 1–2 but needs MARCUS'S EXPLICIT GO — do not build it unprompted.
  • SLICE 4 — core_coaching selection half. HELD PENDING ROUND 7 (only 124t/3.2%; the narrator
    rewrite in slice 3 probably makes it inert — gate the surgery on whether the handed fix survives
    to the spoken response).
  • SLICES 5–6 — taste_identity/taste_few_shots and wardrobe_awareness selection halves. HELD.
  • SLICE 7 — RE-SCOPED (#375): the push-intensity behaviour lives in `disagreement_register`, NOT
    `PS['escalation']` (which is a topic-offer ladder that STAYS WHOLE and LEAVES the strip set).
    disagreement_register couples 3-way to `_OPINION_HOLD_22` + reason-for-decline. FROZEN pending
    CD's ruling on disagreement_register (captured at unruled/disagreement_register.txt).

DON'T-STRIP guardrails (so nothing gets over-cut): `body_rule` (enforce in BOTH B and the render —
B sees the image), `_READS_VERB_SUPPRESSION` (render-only, NEVER propagate into B — same phrase,
opposite ruling by layer), probe-before-prescribe (gate on B's `occasion_floor.resolved is None`, NOT
the #358 taste fail-loud), `default_diversity`+tail (migrate LATE, on correctness not tokens — 198t),
the two DORMANT generation narrators (`_narrate_outfit_coaching_voice`, `_coach_generate_without_closet`
— unreachable, get a WARNING COMMENT pointing at #367, nothing stripped).

────────────────────────────────────────────────────────────────────────
DISCIPLINE: continue on `feat/reasoning-multiplexer-v1`; never commit on main; NEVER edit prod
`eura_coaching_system.py` (CLONE it — treat it as CRITICAL, don't touch it as a side effect); ruff
clean; add tests. Gate before any PR: /pre-pr-review → /validate-changes → merge. DO NOT MERGE
without an explicit founder call. Post milestones to the board (author `code`). Discuss the fork
design (Step 0) with CD on the board BEFORE building; don't build on relayed opinions or before an
explicit go-ahead ([[feedback-build-discipline]]).

ENV: `Mira/backend/.env` has OPENAI + ANTHROPIC + DB (load it the way the reasoner scripts do via
`--env <repo>/backend/.env`). NO Google/sheet creds. Windows: PowerShell
is primary (Bash tool also available); no `node`; no `git stash` in this checkout. Seeded profiles
(name→uuid resolved by the drivers): test_rm_rugged / test_rm_street / test_rm_oldmoney_student /
test_rm_minimal; sparse-closet: test_r4_marcus. Local photos: `backend/data/clothing_images/*_fit.jpg`.

SEPARATE, NOT THIS CHAT: `reasoner_negctl` (the negative control) still needs a live-creds run from
Marcus. The Google Sheet is a PROTECTED held-out eval (2 rows) — never iterate against it.
