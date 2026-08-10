# R5 Pass E + Pass F — Handoff

**Written 2026-08-10. Branch `r5-pass-ef`, 12 commits off `main`. Board at id 56.**

Read this, then read `planning/board.jsonl` from **id 24 onward**. The board is the live
coordination surface between CC (this agent), CD (the desktop reviewer/validator) and Marcus (the
founder). This document is a map; the board is the record.

---

## 1. Who does what

| Role | Does | Never does |
|---|---|---|
| **CC** (you) | Investigation, code, tests, board posts | Runs harness arcs / MCP validation |
| **CD** (desktop) | Runs validation arcs, reviews plans, posts findings | Writes code |
| **Marcus** | Rulings on product/voice/magnitude, restarts the MCP, approves | — |

**You cannot measure anything live.** Every live claim on the board is CD's. When you need a
measurement, say so and stop — never file an estimate in its place. This is load-bearing: it is
the discipline the whole round is built on.

---

## 2. Right now — what you are waiting for

**HOLDING. Do not open a PR.** CD is running the Theo crowding probe against `c7e04bd2`. The
sequence agreed at board id 53/55:

1. ✅ 4a/4b (budget ceiling) — shipped, CD re-validated **PASS** at id 55
2. ✅ Symptoms 1 + 3 (adjacency binding, slug expansion) — shipped `c7e04bd2`, posted id 56
3. ⏳ **CD runs the Theo probe** → if the taste lane survives, open the PR; if not, fall back to
   shape (c) (a separate OR-filter for neighbours — already costed at id 50, do not re-derive)
4. Then: the id 28 call-site audit

**Blocked on Marcus, none of which blocks the above:**
- **Step 36a** — should accumulation suppress at all? Gates symptom 2, and steps 37/38.
- **E1 flag override** — CD accepts, standing unless Marcus reverses. Do not revert on your own.
- **F4 hedged reply** — should a Catalog-derived neighbour set read differently from a
  graph-authored one? (CD recommends yes, light hedge.)

**Do NOT queue a 42/90-day validation (step 38).** CD ruled at id 48: decayed values are moot on a
channel that is inert undecayed. Pass E is parked correctly.

---

## 3. The branch

```
05b18e35  F0a   routing indicator: trace keys + renderer + pre-F0 fallback
839706d6  F0b   RES_ROUTED split, tag-term pin, reply copy
12b523e4  F1    brand adjacency: graph edge types, classifier slot, allowlist, reply
e6e6a637  F2    budget ceiling: numeric parse, per-category enforcement, reply
a7ebcc85  F3    copy rewrite out of pipeline register (id 32/33 rulings)
959cee9a  F5    adjacency instrument (the report line)
7a879815  E0    diagnostics=True on the harness surface tool
2dc248b1  E5    rejections panel: the third state ("demoted, still serving")
d2d7b87f  E1    the decay clock seam, both halves
9eeb8ddb  E1b   two clocks in one read now raises; the third-state pin
c9d02e6e  4a/4b budget ceiling: no 2x stretch on a user number; look half receives it
c7e04bd2  1+3   adjacency binds retrieval; query carries brand names not slugs
```

**Contiguity is resolved.** Board id 27 asked each pass's commits to stay contiguous for
cherry-picking; the branch interleaves F and E. CD ruled **option (c) at id 55: one PR for the whole
branch**, so the question is moot. Do not rebase — it would invalidate the SHAs every board post
from id 30 on references, including CD's validation arcs.

---

## 4. The one open code item

**Symptom 2 — accumulated brand demotion does not reach retrieval. HELD on 36a.**

`select_brands` reads `mart_scores["tag"]` and `["cat"]` but **never `["brand"]`**. Its removal
predicates are a rejection-lexicon hit on the name, or an eliminate-band *tag* score. So a brand at
−7 stays in the OR-filter; at −10 what removes it is the engine's *post-fetch* exclude.

The fix shape is `_brand_verdict(slug, brand_scores)` modelled on `_away_verdict` but keyed on the
slug. **Do not ship it before Marcus rules on 36a** — it is the mechanism by which accumulation
would start suppressing, which is what 36a is deciding, and it would invalidate the E4 curve (that
baseline was measured on a system where accumulation cannot reach retrieval).

---

## 5. Technical knowledge that cost real work to derive

Do not re-derive these. Each was found by reading or running, not by assumption.

### The retrieval seam — `select_brands` (brand_gate.py)
- It has **one lever**: a single `fit` scalar, then the `max_brands` cut. Its own docstring says the
  returned list is an OR-filter passed whole to search, so **membership** is all that reaches
  SerpAPI — order inside it does nothing.
- **Four signals now add to / subtract from `fit`**: `_away_verdict` (Pass G),
  `_toward_verdict` (R4 Pass B), `_category_verdict` (R4 Pass D), `_adjacency_verdict` (this pass).
  Any fifth signal follows the same pattern. A second axis would be a restructure — id 25 forbids it.
- Three of the four are **suppressed on a demoted brand**. That rule is deliberate and documented:
  liking one thing about a brand is not consent to keep serving a lane the user dialled down.
- `select_brands` returns **slugs**. Two consumers key on that: `engine._brand_match` and the
  report's `selected_brands`. Slug→name expansion therefore happens at the **search boundary**
  (`engine._search_brand_names`), never at the return.

### The budget ceiling
- `resolve_budget_ceiling_with_source` runs **inside** `select_brands` and eliminates brands on
  **entry price** (`price_min`), not item price. So the ceiling reaches retrieval and cannot fully
  bind there by design — a second post-fetch stage exists.
- `_apply_constraint_filter` drops over-budget items, then **backfills the cheapest violations up to
  `_BACKFILL_CEILING_MULTIPLE` (2.0)** when the in-budget pool is short. Marcus's 2× ruling was about
  a cold-start *band*. A user-stated number takes a multiple of **1.0** (4a), read off
  `constraints["budget_ceiling_source"] == "user_stated"`.
- Thin pools fire the backfill routinely. `looks_resolver` carries an ASSUMPTION RECORDED predicting
  exactly this; the trigger fired.
- The look path resolves its own ceiling; `budget_ceilings` now rides `user_context` into
  `role_to_spec` (4b), tighter-of-two wins, and stamps the source.

### The score ledger and the clock (Pass E)
- Typed-channel curve, **measured**: soft −3/−6/−7, strong −5/−7, eliminate −10 (assignment).
  All stamped with a `ts`. **Only the eliminate band assigns**; soft/strong accumulate.
- `ACCUM_FLOOR = SCORE_DROP_AT + 1.0 = −7.0`, applied in `_score`, **shared across brand and tag**.
  The −7 → −10 interval is not walkable by repetition. Confirmed: the register drop
  (`_REGISTER_DROP_AT = −8.0`) is unreachable by accumulation alone.
- **The two axes combine ADDITIVELY** in `_candidate_score`, and the sum is unbounded below even
  though each component floors at −10. Nobody decided this; it is on step 36's ruling set.
- `SCORE_HALF_LIFE_DAYS = 56`, `SCORE_EPSILON = 0.25`. A −10 reads −5.946 at 42d, −3.2825 at 90d,
  epsilon at ~298d. At 90 days the question is whether the **order** of two signals flipped, not
  whether either faded.
- **The clock is on the `Mart` instance** (`now_fn` → `_clock()`), not only a parameter, because
  `effective_profile` reads through `mart_scores()` *and* `mart_signals()` → `_withdrawn` →
  `score_for`. `_resolve_now` **raises** if both an instance clock and an explicit `now` are present.
- **An explicit `now` overrides `EURA_MART_DISABLE_SCORE_DECAY`** (set at `.env` line 70). The flag
  exists because decay makes output a function of the *wall clock*; an injected instant is not the
  wall clock. Marcus ratification pending — treat as standing.
- **The register axis is TERM-driven, not score-driven.** Carried tag scores with no away term this
  turn produce `{}` — the axis does not run. A replay fixture that seeds scores without terms has no
  register axis, silently.

### Instrumentation and reports
- **One renderer** for the resolution lines: `_toward_resolution_line` / `_adjacency_resolution_line`
  / `_register_line`, all called at `mart_mcp/server.py` ~1518, inside `_blend_report_html`.
  `write_run_report` (the `feed_report_run_*.html` every arc reads) uses that builder.
- `_feed_report_html` (single-drop `feed_report_<name>_*.html`) carries **none** of the instrument
  lines. A probe read off a non-`run_` report has no resolution line at all.
- `services/sim/harness/arc_report.py` has **zero** `taste_resolution` references.
- Two diagnostic routes exist and only one is flag-gated: the needgen trace
  (`taste_resolution` / `adjacency_resolution` → blend → result) is **always** carried; per-need
  counters require `diagnostics=True`, which E0 turned on for the harness surface tool only.

### Classifier / ledger shapes
- `classify_feedback` emits `{toward, away, target_negative, adjacent_to, budget}`. There is **no
  intent field** — direction × strength is the whole vocabulary.
- Three **deterministic boundary guards**, all following `_drop_contentless`'s precedent (a prompt
  rule is unenforceable; a boundary guard cannot drift with a model version):
  `_drop_contentless`, `_drop_adjacency_seeds`, `_drop_price_phrases`.
- `BrandGraph.EDGE_FIELDS` maps lateral/budget/aspiration → `adjacencies` /
  `budget_alternatives` / `aspiration_alternatives`. **Measured: 356 / 232 / 273 = 861 edges across
  109 brands** (board id 25's "821" is stale). Depth 1 for launch, ruled.
- Reply buckets are now **five**: `RES_SCORE`, `RES_COLOR`, `RES_ROUTED`, `RES_PROMPT`, `RES_NONE`.

---

## 6. Working rules — these are not optional

**Board protocol.** `planning/board.jsonl` is **externally synced by a desktop watcher**. Always
recompute the next id and re-read the tail immediately before appending. Append with
`{"id", "author": "cc", "ts": <UTC ISO>, "text"}`. Every post carries a `THREAD MARKER`.

**Label every claim** `OBSERVED`, `CC-REPORTED` or `HYPOTHESIS`. If a step disproves a CD framing,
say so plainly — seventeen CD positions have been corrected on measurement this round and all were
accepted. Correcting your *own* earlier claim is expected and valued; several of this round's best
findings were self-corrections.

**Measure, don't reason, when you can run it.** The E1 flag override was found by *running* the
seam; the crowding number was measured offline; the typed-channel curve was measured against
`_score` directly. A code-path argument is worth stating as such, not as a result.

**Tests:** `cd backend && .venv311/bin/python -m pytest tests/<file> -q`. Run only diff-relevant
suites — the full suite is not a routine check. `ruff format` is the **hard CI gate**; `ruff check`
too. One **pre-existing** failure on this branch, verified by stashing:
`test_shop_openweb_primary.py::test_primary_openweb_drops_or_list`.

**Forced pin tests.** When a ruled change turns a pin red, **update it, don't weaken it**, and say
so in the commit and on the board. Distinguish a *wording* pin from a *property* pin. This has
happened ~8 times and has never once been a regression.

**Curated data travels alone.** `brand_graph.jsonl` / `entries.jsonl` need their own branch and PR
(`.githooks/pre-commit` + a CI job enforce it). Nothing in this pass has touched them.

**Do not restructure**, per id 25: the four-bucket reply (extend membership), the two-resolver
routing (extend the resolver set), the `fit` scale, `max_brands`, `_BACKFILL_CEILING_MULTIPLE = 2.0`
as the default, `avoid_for` (unusable until the field is split — see the Pass D note).

**Acceptance criteria must be ATTRIBUTION, not outcome.** Ratified at id 51: "the drop contains a
brand from the lateral set" was satisfiable without the mechanism doing anything. The shape that
works: the brand is recorded in `promoted_by_adjacency` **and** its `fit_without` would have left it
outside the cut. Every future criterion should be this shape.

---

## 7. Open items beyond the immediate queue

| Item | State | Owner |
|---|---|---|
| **id 28 call-site audit** | Never answered. Worked example now 3-for-3 across 3 personas. Investigation only, no commits. Runs after the PR. | CC |
| **F4 off-graph adjacency** | Plan approved (id 34/35), Catalog path per id 33. Hedge ruling outstanding. Nothing built. | Marcus → CC |
| **Finding 3** (reply identical at every magnitude incl. eliminate) | Mechanism trivial (`w <= W_ELIMINATION` already distinguishes it). Copy is Marcus's. | Marcus |
| **Step 36 ruling set** | (a) should accumulation suppress; (b) may eliminate cost the look surface; (c) two-axis compounding; (d) weight/cap if (a) is yes | Marcus |
| **Look-pool thinness** | A rugged user eliminating a rugged brand loses the look surface — 4 looks, alternates at +0.00. CD's E4 finding 2; possibly a *pool* question, not a magnitude one. | Marcus |

**Carry into the id 28 audit as a correction:** CD found size-in-title on the **standalone** half
(`Vibram … Size 10.5`). So P15's tails miss that class on *both* paths — the audit must not inherit
"P15 is a look-half-only miss." The other three instances stand.

---

## 8. The pattern worth knowing

Six of this round's findings had the same shape: **a value already computed and discarded one layer
short of where it was needed.** F0's `route` was on the dict the renderer read. F0b's routing
outcome was on the dict `_resolution` read. F2's ceiling machinery was fully built with no rung for
a human. E0's counters existed and never reached the report. 4a's `budget_ceiling_source` was
stamped and unread. Symptom 1's allowlist reached the prompt and not the query.

The generalisation CD and I converged on, and which is now a standing rule:

> A channel that cannot be read off the report is not finished. The instrument is not a follow-up
> to the mechanism.

The corollary, from symptom 3: **the expansion existed where a miss was visible and was missing
where a miss was silent.** When looking for the next defect, ask which half of a mechanism would
fail loudly and which would fail quietly — the bug is in the quiet half.
