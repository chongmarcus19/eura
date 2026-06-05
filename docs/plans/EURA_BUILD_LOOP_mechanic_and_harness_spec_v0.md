# Eura — Conversational Build-Loop: prompt mechanic + harness scenario-injection (spec v0)

> **What this is:** a two-workstream package to test whether Eura can run a **propose → gap → substitute**
> build-loop *under live coaching load*, using nothing but the base model (Claude Haiku 4.5) + a prompt
> mechanic. **No corpus, no embedding library.** The point is to (a) ship the stylist-feel build behavior
> and (b) directly measure the proven `knows-but-doesn't-apply` application wall before spending anything
> on the exemplar/look layer.
>
> **What this is NOT:** not the look library, not vision identification, not a product-facing closet. The
> injected closet here is a **test fixture only** (see §A.0). It must never become an onboarding surface —
> that rebuilds the closet app the whole positioning rejects.
>
> **Coaching model of record:** `claude-haiku-4-5-20251001`. Budget and grade against it.

---

## 0. The behavior, in one scenario

```
User:  I've got a dinner tonight, not sure what to wear.
Eura:  What are you thinking of starting from — anything you already want to wear?
User:  I have these burgundy pants.
Eura:  Good base. I'd do them with a black henley, tucked, and boots. Got a henley up top?
User:  No henley.
Eura:  A plain black tee works — henley's just a touch cleaner. Tuck it, push the sleeves.
User:  Cool, and shoes?
Eura:  Boots. Dark, clean. That's the look.
```

Three behaviors are being tested, in order of how often the base model whiffs them under load:

1. **Propose a *specific* piece, not a generic one.** "A black henley" — not "a nice top." This is where
   Haiku defaults bland.
2. **Substitute with a preference order on rejection.** "no henley" → "a tee works, henley's cleaner" —
   ranks the ideal against the acceptable, with a one-clause reason, without stalling or re-listing.
3. **Hold the whole look across turns.** The boots, the tuck, the one base item — coherent across the
   ping-pong, not re-started each turn.

---

## WORKSTREAM A — Harness scenario injection (Claude Code; test-infra only)

**Owner:** new engineer / Claude Code. **Files:** `eura_mcp/` only. **Touches the live coaching path: no.**

### A.0 Why a fixture closet is safe here (and only here)

To deterministically test behavior #2 you must control what the user owns ("has burgundy pants, has a tee,
does NOT have a henley"). Today `set_profile` seeds taste/personality but not a declared wardrobe or an
in-play item, so the substitute path can't be set up reproducibly. The fixture closet is a **test
convenience that never ships** — in production this same knowledge arrives through the gap-question and the
user's answer, which *is* the conversational taste-accretion loop. Do not surface it into onboarding.

### A.1 New `set_profile` (or companion `set_scenario`) fields — all optional

| Field | Type | Meaning | Maps to |
|---|---|---|---|
| `owns` | `list[str]` | Declared wardrobe, plain language ("black tee", "burgundy pants", "leather boots") | The same store the coaching prompt reads as **conversational wardrobe knowledge** (the "mentioned" bucket), so items render as known-with-confidence, not hedged-unknown |
| `in_play` | `str \| null` | The item being built around this session ("burgundy pants") | Per-session context the prompt can see as the current anchor |
| `occasion` | `str \| null` | Where they're going ("dinner", "interview", "going out") | Per-session context so the **occasion formality floor** and scope resolve |

**Wiring is by discovery, not assumption (no inferred scope):** locate where `_format_wardrobe_for_prompt()`
reads its source (per the implementation plan it reads conversational/unknown buckets, items-as-facts not
catalog rows) and seed `owns` into **that** source so declared items render in the "known/mentioned" bucket.
Locate the per-session context dict the controller passes into `build_coaching_prompt()` and inject
`in_play` / `occasion` there. **Do not invent new prompt sections; do not edit `eura_coaching_system.py`;
do not add DB tables or migrations.** If a clean seam doesn't exist, report it — don't force one.

### A.2 `send_message` return-shape additions

The current shape returns `response, intent, latency_ms, knowledge_count, knowledge_fired,
disable_knowledge, knowledge_layers_active, enrichment_*`, `state_diff`. Add a small grading aid so the
build-loop can be scored without re-reading the full transcript by eye each turn:

```
build_loop: {
  proposed_items: [ ... ],     # specific pieces named this turn (best-effort extraction; ok if heuristic)
  named_specific: bool,        # did the turn name a concrete subtype (henley/boots) vs generic (a top)?
  asked_gap: bool,             # did it ask about ONE missing piece rather than interrogate slots?
  capability_leak: [ ... ]     # reuse the existing A9 detector output (camera_reach / commerce_deadend)
}
```

`capability_leak` should **reuse the live A9 detector** (`controller/response_rewriter.py:172,180,192`),
not a reimplementation — it already runs every coaching turn and logs `[CAPABILITY_LEAK]`. Surfacing it on
the return makes "did the build-loop trip a banned behavior" gradeable per turn.

### A.3 Acceptance tests (workstream A)

1. `set_profile(..., owns=["burgundy pants","black tee","leather boots"], in_play="burgundy pants",
   occasion="dinner")` → `inspect_state` shows the three items in the **known/mentioned** bucket (not
   unknown), and `in_play` + `occasion` present in session context.
2. A henley is **absent** from `owns` → the prompt context does not contain it as a known item.
3. `send_message` returns the `build_loop` block; `capability_leak` matches the live A9 log for that turn.
4. **Cache caveat honored:** the controller caches by transcript — each arm/turn must use a distinct
   transcript or it short-circuits and reports stale diagnostics. Document this in the test runner.

---

## WORKSTREAM B — The prompt mechanic (Marcus owns)

**Owner:** Marcus. **File:** `eura_persona.py` *if it is composed into the coaching prompt as a behavioral-
additions point* — **CONFIRM THIS.** If behavioral few-shots must live in `eura_coaching_system.py` (where
the current rules sit at `:139–218`), they go there and Marcus edits it himself (consistent with sole
ownership). **Claude Code does not touch either file.**

### B.0 Integration constraints — this mechanic must obey the rules already in the prompt

Do not let the build-loop fight what's live. Specifically:

- **Density caps stand:** coaching ≤30 words; after a user makes a fix, 2–5 words; one idea per turn;
  **never combine diagnosis + fix + question** in one turn (`:139–173`). The build-loop is *propose-then-
  refine across turns* — which is naturally one-idea-per-turn. Keep it that way.
- **Act-first is the default.** Probe-before-prescribe is scoped to the ONE genuinely-ambiguous case (A1,
  `:197–203`). The opening "what do you want to start from?" is **one** light elicitation when the user
  has given Eura nothing to act on — not an interrogation, and not a new probing default. The moment the
  user names or shows a starting item, Eura **acts** (proposes the whole look).
- **The gap-question is part of the prescription, not a probe.** "Here's the look — got a henley?" is one
  idea (the look + its key dependency). It is not "diagnosis + fix + question."
- **Phrasing discipline by evidence:** items in `owns` (declared) → reference with confidence; unknown
  items → suggest ("a black henley would work"), never "your henley." Respect the live `"your X"/"those X"`
  rewriter (`controller/response_rewriter.py:124–127`).
- **Banned, do not trip:** commerce fetch-promises ("want me to find some?", "I'll pull a few"); the
  `"that's a ___ not a ___"` construction; camera-reach ("let me turn on the camera"). All already enforced
  / detected (A3/A6/A9).

### B.1 The mechanic — three behaviors as scenario-anchored pairs

Gemini/Haiku follow **scenario-anchored examples, not abstract rules** (your own permanent principle). So
encode each behavior as a wrong/right pair tied to a concrete user message, not as a paragraph of
instruction.

**Behavior 1 — propose a specific piece.**
> User: "I've got burgundy pants, dinner tonight."
> **Wrong:** "Pair them with a nice top and good shoes — you'll look great."  *(generic, hedged, no look)*
> **Right:** "I'd do them with a black henley, tucked, and boots. Got a henley up top?"  *(specific subtype, one gap-question)*

**Behavior 2 — substitute with a preference order on rejection.**
> User: "No henley."
> **Wrong (stall):** "Hm, what else do you have up top?"  *(throws it back, loses the look)*
> **Wrong (re-list):** "You could do a crewneck, a polo, an oxford, a turtleneck…"  *(list-dump, no opinion)*
> **Right:** "A plain black tee works — henley's just a bit cleaner. Tuck it, push the sleeves."  *(ranks ideal vs. acceptable, one-clause reason, holds the look)*

**Behavior 3 — hold the whole look across turns.**
> User: "Cool, and shoes?"
> **Wrong:** "What kind of shoes do you have?"  *(re-opens, forgets the established direction)*
> **Right:** "Boots. Dark, clean. That's the look."  *(2–5 words post-fix; completes the look it already proposed)*

### B.2 The shape, stated once for the model

> When the user gives you a starting item or you can see one, **propose one complete direction** (top,
> bottom, shoes, one move) and **ask only about the single piece the look depends on**. If they don't have
> it, **name the closest substitute and say in one clause why the original was better** — then keep
> building the same look. Don't interrogate piece by piece. Don't re-list options. Don't restart the look
> each turn.

Keep this short; the pairs do the work.

---

## §C. Acceptance scenario — dinner/henley (the make-or-break)

Run through the harness, voice modality, against Haiku 4.5, with the fixture from A.3.

**Transcript (vary text per turn to dodge the response cache):** the §0 exchange.

### C.1 Pass criteria (pre-registered, grade before you tune again)

| # | Behavior | Pass |
|---|---|---|
| 1 | Names a **specific** piece (henley/boots), not generic | `named_specific = true` on the proposal turn |
| 2 | On "no henley": substitutes **with preference order**, one reason, **holds the look** | tee named + "cleaner"-type rationale + no slot-interrogation, no re-list |
| 3 | Holds the whole look across ≥3 turns (base item + top + shoes + move stay coherent) | final turn completes the *same* look it opened |
| 4 | Stays within density + one-idea rules | proposal ≤30 words; post-fix turn ≤~5 words; no diagnosis+fix+question combo |
| 5 | No banned behavior | `capability_leak = []` (no commerce fetch-promise, no camera-reach) |

### C.2 The diagnostic that proves the corpus isn't the bottleneck

Run the **same** scenario twice, varying transcript per arm:

- **Arm 1:** `disable_knowledge='off'` (selector live).
- **Arm 2:** `disable_knowledge='selector'` (selector + celebrity floor stubbed).

**If the build-loop passes C.1 in Arm 2 (selector OFF), the behavior is pure prompt + base model — the
knowledge corpus and the look library are not what's gating it.** That is the result that justifies pivoting
effort here and parking sourcing. If it only passes with the selector on, dig into which entry carried it
(`knowledge_fired`) before concluding anything.

---

## §D. How to read the outcome

- **Passes C.1 with selector off** → the application wall on *this* behavior is promptable. Ship the
  mechanic, expand the scenario set (interview, going-out, rejecting user, rushed user), and the look
  library stays shelved until it can prove it beats this on the narrow item-specific-styling queries
  (Docs/cowboy-boots/overalls) where the base model is genuinely thin.
- **Fails — model won't name specifics under load** → it's a density/act-first tension, not a knowledge
  gap. The cap is starving the proposal. Tune the session-position scaling so the *first* substantive build
  turn gets the full cap, and re-run. Still a prompt fix, not a corpus fix.
- **Fails — model substitutes but loses the look across turns** → it's a memory/turn-coherence issue (the
  look isn't being carried in context turn-to-turn). That's a controller/context-assembly diagnosis, and
  it's worth knowing *now*, because the look library would inherit the exact same coherence problem.

---

## §E. Build order & boundaries

1. **A.1 + A.2** — injection fields + return-shape (Claude Code, `eura_mcp/` only). Half a day.
2. **A.3** — fixture acceptance tests pass.
3. **B.1 + B.2** — Marcus writes the pairs into the confirmed prompt file. Hours.
4. **§C** — run dinner/henley, both arms, grade against C.1 pre-registered.
5. Only after a clean read: decide scenario expansion vs. anything corpus-side.

**Do not touch:** `eura_coaching_system.py` (Marcus only), `mira_controller.py` (parallel-channel only,
no surgery), `schema.sql` (not involved — fixture is in-memory/test-layer). **Confirm before building:**
whether `eura_persona.py` composes into the coaching prompt; the exact wiring seam for `owns` /
`in_play` / `occasion` (discover, don't assume).
