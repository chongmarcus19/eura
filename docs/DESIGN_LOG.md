# Design Log

Short, dated notes on decisions and non-obvious history that a future reader (or `git bisect`)
would otherwise have to reverse-engineer. Newest first.

---

## 2026-09-08 — Heard items live on `closet_items source='heard'`, not `conversational_entries`

Recorded because three CLAUDE.md files still described a table that migration 049 dropped, and
one of them contradicted itself two sections apart. The replacement path was only ever written
down in the migration headers, which is not where anyone looks.

The heard-items track — the conversation half of the internal wardrobe model, and what backs the
0.6–0.8 hedged phrasing tier ("I think you have a navy blazer…") — moved to `closet_items` with
`source='heard'` in PR #308. Those rows carry a `confidence` column with read-time decay and a
FashionCLIP `text_embedding`. Migration 027 created `conversational_entries`; migration 049
dropped it after repointing its last reader. `services/closet/{confidence,profile}.py` read the
new location.

So the confidence-tier discipline in the root CLAUDE.md is intact and has a persistence layer.
Nothing was lost in the move — only the documentation of it. `known_facts` remains identity-only;
wardrobe items have never belonged there.

The same round found `inspo_swipes` similarly documented as live after migration 044 dropped it
along with the whole inspo surface.

---

## 2026-09-04 — CV runs in-process on Railway; Modal and EC2 proxy are dead code

The plan doc (`EURA_CLAUDE_CODE_PLAN.md`) described a migration path (track N0.1) where
`EC2_ML_HOST` would be re-pointed at Modal endpoints. Neither end was ever wired:

- `EC2_ML_HOST` is unset in Railway and detectron2 is uninstalled — `ec2_proxy.py` is
  unreachable dead code.
- Modal has no import, SDK, or env var anywhere in the codebase.

All CV (SegFormer, rembg/u2net, CLIPSeg, FashionCLIP) runs **in-process on the Railway
container** via `controller/closet_ingest.py` → `controller/local_segmenter.py`. This was
surfaced by the cost/abuse audit (board #219) while tracing metered paths — the audit
initially listed Modal as a cost path before discovering it was never connected.

Plan doc sections updated with STALE markers. If CV compute needs to move off Railway in the
future, it would be a new planning exercise, not a resumption of N0.1.

---

## 2026-08-29 — Phase D closed: the governing defect is fixed, and the instruments were the story

The camera round set out to stop Eura claiming things about garments she could not see. Run 10 of
Phase C was the shape of it: footwear occluded 60/60, and she compared boots against sneakers she
had pulled from stored closet state. W1's gate was whole-observation; the required invariant was
claim-level.

**That defect is fixed and observed live.** `photo_then_followup`, same occlusion, she said
*"I can see this, but not the boots. Show me the whole fit?"* — per-entity scoping spoken aloud,
no closet substitution, no invented chukkas.

Ten closing conditions. **Four pass:** evidence integrity (0 real violations in 78 turns), zero
silent photo turns under injected failure, pooled directness 0.7414 against a 0.7244 baseline,
and latency deferred with its gap named (`time_to_first_audio_ms` does not exist; every number
we have is server-side). **Two fail:** doubt reaffirmation 3/4 by hand against a 90% bar, with
consecutive questions on 3 of 4 doubt turns; and the coaching density cap, p90 35 against 30 with
16 over-cap turns. **One unmeasured:** the schema-failure rate — no telemetry survived into the
wave, and two no-verdict notes are not a rate. **Two ruled by Marcus at close:** cards narrowed to
recommendations (a card reinforcing a recommendation is the feature; a card cut from her own
question or repair is the defect), and coverage precedence corrected so `user_supplied` outranks
`occluded` — she takes his word for what he said, and does not extrapolate past the attributes he
actually supplied.

**The round's real lesson is not in the ten.** Twelve separate times, a detector was built, tested,
green, and wired to nothing a reader could see. Two of them were the instruments for two of these
conditions: `coverage` and `intent_adherence` are injected from `controller.*` so the harness
scores the same function production gates on, both call sites swallow the import behind
`except Exception -> None` reading "no backend on the path", and `coach_drive` runs from the repo
root where that import can never succeed. Both gates were dark from the day they were written.
Nobody chased it because a dark gate renders as *not measured* and a swallow that cannot speak
tells you nothing. The conditions have numbers only because the wave was rescored offline with
one `sys.path` entry added.

Three shapes worth keeping: **built-but-not-routed** (correct code, passing tests, no caller);
**routed-but-silent** (the detector runs and does not recognise its input); and the one this round
added, **two correct mechanisms failing in the seam between them** — `reduce_em_dash_density`
legitimately splits a clause, and J7 legitimately cuts a standalone imperative invite, and between
them they amputated the ask off a repair for three rounds. The guard for that is at chain level,
and one narrowing conjunct in it (`_ls is not None`) still leaves the guard dark on a turn with no
look state, which is where the amputation recurred on this very wave. Carried forward, named, not
fixed here.

Closed with its gaps named rather than closed clean, which is the honest version.

---

## 2026-08-25 — One account in voice on two devices is one session, and that is deliberate
_code · 2026-08-25 (predication round, X2)_

The 08-25 batch showed occasion bleed between harness runs. The harness cause is
settled: `coach_drive` derived the test user from the persona, and `ControllerPool` is
keyed on `(user_id, modality)`, so two concurrent same-persona runs were one user
holding one `EuraController`. Fixed — the id now carries the run's stamp and pid.

Fixing only that would have hidden the production question, so it was asked. The two
doors into a session disagree, and the disagreement is on purpose:

    api/routes/conversation.py:44   `_controllers` keyed on user_id + session_id
    api/routes/hume.py:604          `_controllers` keyed on user_id ALONE

`hume.py` is production. So one account in voice on two devices shares one controller:
one FSM, one `fsm.occasion`, one item-state map, one closure flag. A funeral on one
device and a date on the other are the same conversation, and the last device to speak
sets the occasion for both.

The voice keying's reason is good and is written in its own docstring: Hume mints a
fresh chatId on every reconnect, so keying on it would spawn a controller per reconnect
and lose all in-session state. Reconnects are common; two simultaneous devices are not.
The current keying trades the rare failure for the common one, which is the right
direction — it is just undocumented as a trade rather than as a fact.

**Decision: not fixed in the predication round.** A rekey needs a session identity that
survives a reconnect and does not survive a second device, which is a CLM
session-contract change, not predication work. Scoping this out is the round grant being
used as intended; landing it quietly inside a state-semantics round is not.

**What ships instead.** `backend/tests/test_session_isolation.py` writes the contract
down — durable closet, taste and `known_facts` SHARED; occasion, outfit, item state and
closure SCOPED — and asserts it on both doors. Text passes. Voice ships as
`xfail(strict=True)`.

The third option matters more than the finding. A test asserting today's behaviour would
have ratified the defect and made the fix look like a regression. A plain failing test
would have redded the suite for something deliberately deferred, and a red suite that is
"expected" stops being read. Strict xfail documents the contract, stays quiet while the
defect stands, and fails the moment someone fixes it — at which point the marker comes
off and the assertion is simply true.

The durable half is safe by construction and the test says so: nothing durable lives on
the controller, so two controllers for one user read the same rows. Whoever takes the
fix is not risking the closet. But do not ship a rekey without a reconnect test — the
reconnect case is what the current keying exists for.
_Promoted from the local-only `planning/DESIGN_LOG.md` on 2026-09-08. It held standing,
cross-cutting rules that never reached a tracked file — the same omission this entry's own
"Paired implementations" note records against itself. Round-specific Mart R3 ratified
decisions stay in the local log._

---

## 2026-08-24 — D18 retired for THE READ, and why a rule that was right stopped being right

THE READ moved from `gpt-5.6-terra` to `gpt-4o` (board #153). That required retiring **D18 —
"spend on the node that owns the verdict"** — which #350 had used to forbid exactly this, on the
grounds that gpt-4o is the cheap perception model and the verdict node deserves better.

**The rule was not wrong when written; its premise stopped being true.** D18 assumed gpt-4o lacks
the judgement for verdict work. Measured over #143–#152, 3–5 photos x 3–5 draws per arm:

| | terra | gpt-4o | sonnet |
|---|---|---|---|
| direction_read distinct draws | 15/15 | 9/14 | 12/15 |
| mechanic-status slots stable | 18/20 | 20/20 | 18/20 |
| median stage latency | 9.7s | 3.3s | 27.1s |
| worst case, end to end | 16.2s | 8.3s | — |
| temperature | **cannot** | 0.2 | 0.2 |

Terra is pinned at temperature 1.0 by the API — *"does not support 0.2 with this model. Only the
default (1)"* — so what looked like judgement was substantially sampling variance. It returned a
different `direction_read` on **every one of 15 draws**, and its worst case is 2.4x its own best,
which on a voice path is the difference between a slow turn and a failed one.

**The exhibit that justified terra now argues the other way.** #549 chose it for being the only
model to catch a pooling hem on kango_fit. Marcus later ruled that hem is *drape, not damage*
(`prompts.py:384`), so declining to call it is CORRECT. Three models across many draws all
declined. The instrument is working; the evidence was stale.

**What caught this, and what nearly did not.** Nobody in the board thread raised D18 — not CD
across #147/#149/#151, not CC across #143/#150 — while CC was reading `config.py` throughout. The
failing assertion in `test_reasoner_taste_and_verdict.py` is what surfaced it. That is the
argument for pinning architectural invariants as tests rather than prose: a comment cannot fail a
build.

**The open risk, recorded so a reverter knows what to look for.** gpt-4o flagged ZERO mechanics as
non-working across 20 slots where terra flagged 2 and Sonnet 7. On a photo set with no confirmed
faults, against an instrument deliberately tuned against over-calling, that is indistinguishable
from correct calibration. The labelled fault set (#151) is what would tell them apart, and it does
not exist yet. If it shows gpt-4o is blind, revert — `VERDICT_MODEL` is one line.

THE TASTE stays on terra (#149) — one stage at a time, so the result is attributable. Sonnet
measured better there (5/6 alignment cells vs 3/6) but on six cells that is one cell from a tie.

---

## 2026-08-22 — STANDING TASTE DECISION: she does not sell you something

Board #775/#776, Wahab's call, Marcus ratified. Recorded here rather than in a docstring because
its reach is well past the branch that surfaced it.

**The rule.** Eura does not turn a compliment into a purchase. When an outfit is working, the move
is to finish the look with what the user ALREADY OWNS — "take a proper wallet or a bag" — never to
name something to buy. On a casual turn she does not even do that much: he is done, grab his wallet
and keys, nothing to check and nothing to add.

**What surfaced it.** The reasoner's `fit_block.enhancement` is a real, populated field, and on the
first live review run it held *"add a slim, unbranded leather card holder so the tailored trouser
line stays clean"* — offered to a man who had asked how his jacket looked. Technically a good
styling note. In a conversation it is a sales pitch, and the first cut of the clean-yes answer
(#775) spoke it verbatim.

**Where it binds.** Every surface `enhancement` can reach: the clean-yes coaching branch, the mart,
proactive outreach. The distinction is not "is the suggestion good" but "is she being asked to
shop". Elevation as a *styling move with what he owns* stays welcome; elevation as an *acquisition*
does not, unless the user opened that door.

**Not covered by this.** I2-almost-verdict — the 30-word displacement problem on near-misses — is
still its own open item. This ruling closed I2 only for the clean-yes branch, which is now merged
into F-021 (#776 ruling 1).

---

## 2026-08-10 — Standing rule: a channel that cannot be read off the report is not finished
_desktop · 2026-08-10_

Established across three instances in R5, each costing at least one arc or one held verdict before the instrument was built.

1. R5 Pass A / Pass C: the register axis. Counters existed on disk but the renderer did not show them. A full validation arc was spent before the renderer was added. Then a second gap: diagnostics=False on the Mart-backed arc path meant per_need was never populated, so multi-week arcs rendered nothing while single drops rendered correctly. E0 fixed this.

2. R5 Pass F, F0: routed terms. A term that routed to a slot and a term that routed nowhere both rendered as UNRESOLVED. Every F probe produced routed-but-unresolved terms that the founder could not judge.

3. R5 Pass F, F5: adjacency asks. The adjacency channel had no line on the report. A probe showed neighbour brands appearing after an adjacency ask, but the brands were also in the persona's lane. The mechanism could not be verified and the verdict was held.

The rule: the instrument is part of the mechanism, not a follow-up to it. A channel ships with its report line or it is not finished. This applies to any new signal path, feedback channel, or scoring axis added in future rounds.

The corollary, from the same evidence: a counter or line that was never computed must not be made to look like a measurement. Absent data renders as absent, not as zero. This is the PRESENT-vs-ZERO rule applied at F0a, F5, and E0.

---

## 2026-08-10 — Logging is not instrumenting
_desktop · 2026-08-10_

Corollary to the standing rule that a channel which cannot be read off the report is not finished.

A log line is readable by whoever is attached to the process at the moment it fires. Every consumer on this project — CD, Marcus, a validation arc read after the fact — reads an artifact. logger.info produces a string containing the value, and that resemblance is exactly what makes it dangerous: it feels like instrumentation because the value provably left the function.

Established on F4 (R5 Pass F). The resolver recorded which of nine failure paths fired and stamped latency_ms on every one. Both were true statements. Neither reached the report, so a live probe could not distinguish "F4 never ran" from "Shopify has no products for this brand" from "our lexicons could not read a lane" — four different findings with four different fixes, rendered as one string. The mechanism was correct and unverifiable at the same time.

Two things make this worth a log entry rather than a bug fix. First, it landed in the same pass as the rule about it, one commit after the rule was restated in a PR description. Second, the seam it failed at is the same one seven other R5 findings failed at: a value computed, correct, and stopped one layer short of where it was needed.

The test: name the artifact a reviewer will open, and confirm the value appears in it. Not "is the value recorded" but "is it rendered where the person who needs it will be looking."

Applies beyond reports. A counter computed and never surfaced, a reason stamped on a dict nobody serialises, a diagnostic behind a flag that defaults false (E0) are all the same defect.

---

## 2026-08-03 — Paired implementations — the recurring defect shape across Passes C and D
_code · 2026-08-03_

Written late. This entry was drafted at Pass D board 22 and never landed in either DESIGN_LOG; Pass E Step 0.2 caught the omission. Recorded now against the Pass C and D evidence rather than reconstructed later.

THE SHAPE. One behaviour has two implementations. They drift. The mismatch surfaces as a NO-MATCH rather than as an error, so every instrument downstream reports a clean zero and the defect survives a full round undetected. This is distinct from an ordinary bug: the code does exactly what it says at both sites, and no exception is ever raised. The only witness is a number that is plausibly zero for innocent reasons.

FOUR INSTANCES, three of them shipped defects.

C3, identity keys. Two normalizations of the same match key. Fixed with a registry test that enumerates the key-producing sites rather than trusting a hand-maintained list.

P-D9, look selection. `select_looks_for_taste` has two callers. The fix reached `mart_factory.build_mart` only. The other, `feed_blend.build_blended_feed`, is the door `mart_mcp`'s blended_feed tool runs through, and because that tool passes the raw look set it was the ONLY taste filter on that path. Through `Mart` the second pass is idempotent, which hid the gap instead of exposing it. The fix would have been invisible to the exact run that validates it - jules would have fallen back to all looks and the acceptance slice would have failed a fix that was present. Worth keeping: `build_mart`'s tag pass is dead code whenever a caller supplies `looks` explicitly, which `mart_surface`, `mart_sim` and `sandbox` all do, so the whole behaviour rests on the `feed_blend` site for every harness path.

P-D1, taste vocabulary. `brand_gate._GRAPH_TAGS` is a hardcoded literal duplicate of `taste_direction_vocabulary()`. It is deliberately frozen (the A/B path depends on its exact behaviour), so it cannot simply be deleted, and that is precisely what makes it the shape: a second definition that is allowed to drift, whose drift reads as a taste term resolving to nothing. Pinned by test rather than unified. Verified identical as of Pass E Step 0.

The near-miss, Pass E Step 0. The toward/away ledger. `_clean_term` truncates at 80 characters and HTML-unescapes on WRITE; no reader does either, and two writers - `recommend.py`'s synthetic toward and the harness-supplied signal dicts - bypass `_clean_term` entirely. Case is safe only by accident: the writer preserves case deliberately and every reader happens to lowercase. Not yet a shipped defect, recorded so it is not discovered as one.

WHY IT KEEPS HAPPENING. Every instance sits on a path where the correct output for a genuinely-absent signal is also empty. A lane that resolves to no tags, a look set that matches no lane, a term that maps to no brand - all legitimately produce zero. So the instrument that would catch the drift is the same instrument that reports healthy behaviour, and no threshold can separate them.

WHAT TO DO ABOUT IT, ratified in practice by C3 and P-D9. Do not maintain a list of call sites; enumerate them from the AST and assert the contract at every one, so a site added by hand fails the test rather than silently opting out. A registry test that cannot be made to fail is decoration - plant a violating call site and confirm it goes red with a file:line before trusting it. Where unification is blocked (the frozen A/B path), pin the two implementations against each other instead, so drift fails a test rather than a feed. And where a zero is ambiguous, make the instrument say WHICH zero it is: an empty index and a failed injection must not print the same number.
_Promoted from the local-only `planning/DESIGN_LOG.md` on 2026-09-08. It held standing,
cross-cutting rules that never reached a tracked file — the same omission this entry's own
"Paired implementations" note records against itself. Round-specific Mart R3 ratified
decisions stay in the local log._

---

## 2026-07-29 — 12-brand expansion, and why expansion alone can't fix an off-lane regression

Added 12 recon-confirmed brands to `brand_config.py` (board id 48/49): Fear of God, Kith, Drake's,
Sunspel, Filson, Belstaff, Schott NYC, Stan Ray, Rowing Blazers, WTAPS, Needles, Corridor. All were
already in `brand_graph.jsonl` (Marcus authored nothing). `canonical_brand` is the exact graph
full_name so the lane gate and max_per_brand key on it. The sync's browser UA is global, so
Corridor/Kith (which 503'd on a bot UA) needed no per-brand config.

Non-obvious result: the expansion did NOT fix the ava/claire regressions, and the reason is **issue
461 (dead cold-start taste)**. Sunspel (`minimalist`) and Rowing Blazers (`prep`) ARE truer on-lane
brands for ava/claire than Sporty & Rich — but with cold-start taste at 0 they TIE Sporty & Rich
in-graph, and the positional/retailer tiebreak lets Sporty & Rich win the slot anyway. Adding a better
brand does nothing when the ranker can't tell it's better. Measured across 4 fixtures: ava 8/8 local
still Sporty & Rich after expansion. The only lever that expresses "S&R is not minimalist" is the
`taste_directions` TAG, not the pool. In-memory sim: dropping `minimalist` fixes ava (0/4 regressed);
dropping `minimalist`+`prep` fixes claire (Rowing Blazers finally wins her slots, 1/4). That tag edit
is curated founder data (Marcus's lane) and is tracked separately, not in this diff.

Data flag: `schott_nyc` normalized only 20 of 427 fetched — worth a look at Schott's product_type mix.

---

## 2026-07-29 — PATTERN: the Shopify workstream keeps SURFACING latent bugs, not introducing them

Three times now, adding the local index has made a PRE-EXISTING defect visible rather than creating
a new one (CD, board id 43). Worth naming as a pattern so the next one is recognized faster:

1. **F1 — budget bypass.** `resolve_budget_ceiling` let `budget_cap=False` reach the query as
   `cap=None`; local injection just made the un-capped path produce visibly wrong-price candidates.
2. **461 — dead cold-start taste.** Taste is 0 for every candidate cold-start (74% ties, measured),
   so the taste axis does no sorting work. Local injection made the downstream tiebreak visible.
3. **in_graph-as-taste (board id 42/43).** `_apply_taste_sourcing` sorts `(not in_graph, -taste, …)`
   — `in_graph` is a brand-VOUCHING signal used as a proxy for taste-FIT. With cold-start taste dead
   (see 461), `in_graph` does ALL the sorting above the positional tiebreak: a vouched brand that is
   WRONG for the user outranks an unvouched brand that is RIGHT. A SerpAPI-sourced Rogue Territory
   jacket would leapfrog on techwear-Kai too — local injection didn't create it, it just guaranteed
   in-graph products are always present, which made it show up in the sweep.

The lesson: when the local index "causes" a regression, first ask whether it EXPOSED something that
was always latent. Fork A (the taste-lane gate, `SHOPIFY_LANE_GATE_ENABLED`) filters on taste fit at
INJECTION time — before a sort that cannot express it — rather than trying to fix the sort. It also
surfaced a FOURTH latent issue: over-broad brand `taste_directions` (Sporty & Rich carries 5 tags
incl. `minimalist`+`prep`), which lets a brand clear the gate for lanes it doesn't really serve — the
in-index instance of the Nautica/Red Wing/Wrangler mis-tagging, a brand-graph data-quality gap.

---

## 2026-07-28 — Looks policy = serp_leads is CONDITIONED ON A ~4-BRAND POOL

The looks A/B (board id 38) selected `SHOPIFY_LOOKS_LOCAL_POLICY="serp_leads"` (SerpAPI leads, local
appended) over `local_leads`. That result is **conditioned on the current local pool**, which in
practice is only ~4 productive brands (of the 8 configured — the rest returned no in-budget,
in-category rows for the test personas). serp_leads won because a thin local pool cannot reliably fill
every look role (a look needs the right PIECE per role — narrow-on-PRICE is not narrow-on-ROLE-FIT).

**If the brand count grows materially, this measurement is STALE and must be RE-RUN, not inherited.**
A denser, more role-diverse pool could flip the result toward `local_leads`. The full-graph recon
(board id 40) found ~15 additional working Shopify endpoints beyond the 8, so this is a live risk the
moment the config expands. Caveat also written next to the flag in `backend/utils/config.py`.

---

## 2026-07-28 — Full-graph Shopify recon (board id 40)

Probed all 105 `brand_graph.jsonl` brands' `/products.json` with a browser UA (script-only, no code /
no pool touched). Result: **20 working, 15 new** beyond the 8-brand config. Corridor works at
`corridornyc.com` (250) — the graph row has no `url`, which is why the graph sweep skipped it, not a
block. Kith works with a browser UA (250) — the prior 403 was UA-gated. Sweep is url-coverage-limited:
31 graph rows have no `url` (incl. Stüssy/ALD, which ARE Shopify and in-config), so this undercounts.
Config NOT expanded yet — report-first per CD; expansion gated on the taste/vouch review + a re-run of
the looks A/B against the denser pool.

---

## 2026-07-28 — PR #454 squash bundles the mcp pin AND Shopify Phase 1

`fix(ci): pin mcp<2` (#454, commit `53b9432`) also contains the **Shopify Phase 1 pool-hygiene**
diff (defects 4/5/7 — `services/shopify/{normalize,query,feed_hook}.py`, its tests, sysmodel regen),
which was meant to land as its own PR #453. A branch-management slip during the `mcp 2.0.0` CI
fire-fight bundled the two. #453 was closed as superseded.

**Bisectability warning:** reverting #454 to drop the `mcp<2` pin will ALSO revert Shopify pool
hygiene. To remove only the pin, cherry-pick out just the `backend/requirements-mcp.txt` change.
Not re-split after the fact (per CD) because the code is correct and main was green — re-splitting
risked more than the attribution was worth.

Follow-up: the `mcp<2` pin is a stopgap; the 2.x migration is tracked as its own issue (mcp.server.fastmcp
moved in 2.0 — eura_mcp / sandbox_mcp / mart_mcp / sysmodel_mcp import the old path).
