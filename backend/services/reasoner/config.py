"""Reasoning Multiplexer v1 — config constants (the tunable knobs).

FROZEN schema: planning/REASONING_MULTIPLEXER_SCHEMA.md (board #348). This module holds
the values the schema deliberately pushed OUT of prompt text and into config so they can be
tuned on real data without a schema change or a re-run of persisted artifacts:

  - FLOOR_BUCKETS            — the occasion-floor taxonomy (§8). Additive widening only.
  - DISPOSITION_RULE         — derive yes/almost/no at the join (§5b, REDLINE 2).
  - the phase→model map      — the A+B/​C seam (build task 1: "a later split is a config change").
  - AESTHETIC_VOCAB          — controlled vocabulary for B.aesthetic, from the brand-graph lanes.
  - knowledge domain scoping — B pulls mechanics, C pulls taste/brand (DESIGN_LOG DECISION 14).

Nothing here gates a live route. v1 is an OFFLINE instrument.
"""

from __future__ import annotations

import os

# The canonical brand-graph lane vocabulary. Imported (not re-listed) so the instrument stays
# consistent with the rest of the stack — "read the vocab from the data (or a derived
# constant), don't hardcode a parallel list" (kickoff task 4). This frozenset is exactly the
# distinct `taste_directions` values across services/fashion/data/brand_graph.jsonl.
#
# ALIASED to AESTHETIC_LANES at this boundary (#350 item 5): the vocabulary is right, but the
# source name "taste_directions" reintroduces the exact overload #348 renamed away — and it
# would do so INSIDE Phase B, the one phase defined by never seeing taste. AESTHETIC = what the
# OUTFIT reads as (B); taste_direction = the USER lane (C). One word, one meaning. The source
# constant is left untouched; only the reasoner-facing name changes.
from services.fashion.brand_graph_schema import TASTE_DIRECTIONS as AESTHETIC_LANES

SCHEMA_VERSION = "1.0"

# ---------------------------------------------------------------------------
# Models — three phases, three physical calls (board #350 item 1). Model-per-phase is CONFIG.
#
# HISTORY: v1 first collapsed A+B onto one gpt-4o call (the frozen spec was internally
# inconsistent about B's model; I flagged it at #349). CD's #350 ruling: SPLIT THE CALL. The
# A+B collapse was justified in #346 only to save a hop ON VOICE; this is an OFFLINE batch job
# with no voice path, so the collapse buys nothing and would put gpt-4o on the verdict node —
# exactly what "spend on the node that owns the verdict" (D18) forbids. So:
#   A perception -> gpt-4o (vision).
#   B verdict    -> Sonnet 4.6, MULTIMODAL: it gets A's perception block AND THE IMAGE, so it is
#                   NOT a text-only judge reasoning over prose (the documented look-grader blind
#                   spot). #350: give B the image; if that were more than a parameter, run B
#                   text-only for run 1 and flag it in phase_runs. It is a parameter (see phases.py).
#   C fit        -> Sonnet 4.6.
# ---------------------------------------------------------------------------
PERCEPTION_MODEL = "gpt-4o"
# THE READ — gpt-4o as of board #149/#151, replacing gpt-5.6-terra (#549/#553).
#
# WHY TERRA'S ORIGINAL JUSTIFICATION NO LONGER HOLDS. It was chosen for catching a pooling
# trouser hem on kango_fit that Sonnet, Luna and Haiku all missed. That is now a CORRECT
# NON-CALL: Marcus later ruled "hems at ground level on a deliberate wide leg are DRAPE —
# fabric merely reaching the floor is drape, not damage", and prompts.py:384 carries the
# ruling. Re-measured 2026-08-22, no model surfaces that hem, and none should. The exhibit
# that justified terra now argues the opposite.
#
# WHAT DECIDED IT — all measured, 3-5 photos x 3-5 draws per arm:
#   direction_read stability   terra 15/15 distinct draws   gpt-4o 9/14   (terra never repeats)
#   mechanic-status stability  terra 18/20                  gpt-4o 20/20
#   median stage latency       terra 9.7s                   gpt-4o 3.3s   (7.1s end-to-end)
#   WORST CASE end-to-end      terra 16.2s                  gpt-4o 8.3s
#   temperature                terra CANNOT (API: "does not support 0.2 ... Only the default (1)")
#   cost                       a wash (#147)
#
# THE WORST CASE IS THE POINT ON A VOICE PATH. Terra's spread is 2.4x min-to-max; a 16-second
# silence is not a slow turn, it is a failed one. And terra being pinned at temperature 1.0
# explains it — sampling variance becomes generation length, and generation length IS wall
# clock on a generation-bound stage (#511).
#
# THE OPEN RISK, NAMED. gpt-4o flagged ZERO mechanics as non-working across 20 slots where
# terra flagged 2 and Sonnet 7. On a photo set with no confirmed faults, against an instrument
# deliberately tuned AGAINST over-calling (rule 10: "TROUSER LENGTH IS THE MOST OVER-CALLED
# BREAK IN THIS INSTRUMENT"), calibration and indifference are indistinguishable. #151 rules
# that the answer is to CALIBRATE rather than to keep terra: you cannot tune a prompt against
# a model at temperature 1.0, because you cannot tell a prompt effect from a dice roll. The
# labelled fault set is the calibration tool and it does not exist yet.
#
# REVERTING IS THIS ONE LINE. If gpt-4o cannot match terra's discrimination once calibrated
# against a labelled set, put terra back.
VERDICT_MODEL = "gpt-4o"
# THE TASTE — gpt-5.6-terra as of #553. 3.5x faster (2.5s vs 8.7s) with recognition at 8/8 after
# the fit-5 prompt fix; it was 0/8 before, copying the prompt's own example verbatim (#550/#551).
# READ BY _call_fit DIRECTLY, not via the coaching_read route — that route is shared with
# mira_controller.coaching_read_llm (the prod narrator) and THE ROOM, and neither was probed.
#
# DELIBERATELY UNCHANGED WHILE THE READ MOVES (#149). Sonnet measured better here — alignment
# stable in 5/6 cells against terra's 3/6 and gpt-4o's 3/6, with all three discriminating
# correctly across opposed personas (Theo old-money vs Dev streetwear, 3/3 each). But 6 cells
# is one cell from a tie, and changing two stages at once means neither result is attributable.
# Terra's 2.7s here is confirmed by measurement, so it costs nothing to leave. Revisit with
# cleaner data after THE READ swap has been observed.
FIT_MODEL = "gpt-5.6-terra"
# THE ROOM: SONNET -> gpt-4o (Anthropic cost pass). #548 kept it on Sonnet because it runs PARALLEL
# to THE READ and finishes inside its ~2.5s shadow, so swapping it saves ZERO wall clock — and that
# note closed with "Only worth revisiting for cost." This is that revisit, and cost is the ONLY
# reason: the latency argument is unchanged and still says the swap is free either way.
#
# WHY gpt-4o AND NOT MINI. This is a JUDGEMENT call (does this outfit read right for this occasion),
# which is the class where mini has repeatedly hit a ceiling. gpt-4o is the same tier, it is what
# PERCEPTION / THE VERDICT / OBSERVATION+ROOM / THE FLOOR already run on, and it holds temperature
# (0.2, below) where a reasoning model would refuse it and silently fall back to 1.0.
#
# THE FAILURE MODE IS ALREADY BOUNDED, which is why this is a safe one to move: run_situation
# defaults occasion_fit='on' when the read does not parse, so the downside of a worse model here is
# a missed occasion veto, never a wrongly vetoed good outfit. Revert is this one line.
SITUATION_MODEL = "gpt-4o"  # §5c occasion-fit; runs PARALLEL to B (both need only perception)
# THE MERGED THREAD B (board #568 merge 1, ruled #571). OBSERVATION and THE ROOM were a SERIAL
# CHAIN — THE ROOM is text-only and its only knowledge of the outfit was OBSERVATION's garment list
# — so merging them removes a real round trip, unlike merging the two layers that already run in
# parallel.
#
# CD RULED SONNET AT #571. IT MEASURED WORSE THAN NOT MERGING AT ALL, so this ships on gpt-4o and
# the deviation is on the board with the table. Three arms, interleaved in one sitting, 3 photos x 3
# runs each (scripts/thread_b_bakeoff.py, evals/reasoner/thread_b_bakeoff.json):
#
#   serial_pre     (gpt-4o -> Sonnet, the pre-merge chain)   median  8.0s   range 5.1-12.0s
#   merged Sonnet  (as ruled)                                median 11.9s   range 7.6-23.3s
#   merged gpt-4o  (shipped)                                 median  4.1s   range 2.5- 5.4s
#
# occasion_fit was identical across all three arms on all nine runs, so this is a latency finding,
# not a judgement one. Sonnet is simply slow at the vision half: merged-on-Sonnet made Thread B the
# POLE on kango_fit (23.3s against THE READ's 14s), which is a pipeline regression dressed as a
# consolidation. On gpt-4o the OBSERVATION half stays on exactly the model it already ran on and
# only THE ROOM's judgement moves — and #548 kept THE ROOM on Sonnet because swapping it saved zero
# wall clock, which was a reason not to look rather than a finding about quality.
#
# THE KNOWN COST, not papered over: gpt-4o fills `context_used` on 4/9 runs against Sonnet's 7/9,
# and when it does it tends to quote his line back verbatim where Sonnet summarises the setting.
# context_used is the field CD grades the `said` tests on (#566), so this is the one thing to watch
# in the ROOM matrix. Flipping back is this one line.
OBSERVATION_ROOM_MODEL = "gpt-4o"
# STEP 1 runs beside Thread A and Thread B and is cached on the occasion, so it costs no wall
# clock. Same model as Thread B: this is a knowledge question, not a speed one.
FLOOR_MODEL = "gpt-4o"

# NO FLAG ON THIS ONE — Marcus's call, reversing the #575 instruction to gate it.
# The merged path is unconditional. Two live topologies through the layer we are about to
# recalibrate is drag on exactly the thing being measured, and a dead branch in run_ab would be
# carried through every ROOM change that follows. The way back is a git revert and a deploy.
#
# NOTHING IS LOST FOR MEASUREMENT: scripts/thread_b_bakeoff.py and
# scripts/room_formality_diagnostic.py build the pre-merge chain by calling run_perception and
# run_situation directly, so the unmerged arm stays runnable on demand without a branch living in
# the shipping path.


# B is multimodal (receives the image). If a future run must fall back to a text-only verdict,
# set this False, and phase_runs + the board note record it as a known limitation (#350).
VERDICT_SEES_IMAGE = True


# COLLAPSE_AB retired per #350 — A and B are now separate physical calls. Kept as an explicit
# False so the historical seam is legible and nothing silently re-collapses them.
COLLAPSE_AB = False

# P1 — THE VISIBILITY CONTRACT. Default ON, disable with EURA_VISIBILITY_CONTRACT=0.
#
# ON BY DEFAULT because a stage prescribing for a region it cannot see is a correctness bug, not a
# preference: "ensure dress shoes are worn" to a man who may already be wearing them is a guess
# wearing an instruction. The flag exists so it can be turned off without a deploy if the rule
# proves to cost more than it buys, per the run's commit discipline — not because it is optional.
EURA_VISIBILITY_CONTRACT = os.getenv("EURA_VISIBILITY_CONTRACT", "1") == "1"

# T3 — RECOGNITION IS NON-NULLABLE. Default ON, disable with EURA_RECOGNITION_ALWAYS=0.
#
# It was emitted only on a DEPARTURE from his lane, which is schema-correct and wrong by product:
# `recognition` was null on exactly the on_lane cells, so at the precise moment she could say "this
# is completely you", she said nothing. That absence is the mechanical form of the founders'
# "I don't think she learned anything from this".
EURA_RECOGNITION_ALWAYS = os.getenv("EURA_RECOGNITION_ALWAYS", "1") == "1"

# T4 — ELEVATION MAY RIDE ALONGSIDE A FIX. Default ON, disable with EURA_ELEVATION_ALWAYS=0.
#
# `enhancement` fired ONLY when breaks was empty. Breaks are almost never empty, so elevation was
# structurally zero across all 40 cells of the audit — not a tuning problem, a gate. D7 says a `yes`
# owes the user something, and Wahab's example was a thin long-sleeve underlayer at 64F.
EURA_ELEVATION_ALWAYS = os.getenv("EURA_ELEVATION_ALWAYS", "1") == "1"

# P4/V3 — THE READ IS OCCASION-BLIND AND THE ROOM OWNS THE FLOOR. Default ON, disable with
# EURA_READ_OCCASION_BLIND=0. They ship together because P4 removes the signal V3 supplies: THE
# READ's own occasion_floor is the only floor THE TASTE can currently see, so deleting it without
# feeding the ROOM's floor in its place would silently take the `direct` register with it.
EURA_READ_OCCASION_BLIND = os.getenv("EURA_READ_OCCASION_BLIND", "1") == "1"

# V2 — THE CALL GETS A `probe` BRANCH. Default ON, disable with EURA_CALL_PROBE=0.
#
# This is board #467c, which derive_disposition's own docstring has been waiting on: "will intercept
# needs_clarification BEFORE the disposition to defer-and-ask; until then 'almost' is the safe,
# non-committal interim." Measured on the fresh baseline, the interim is not safe — 8 of 40 cells
# returned a confident verdict while THE ROOM was still asking a question.
EURA_CALL_PROBE = os.getenv("EURA_CALL_PROBE", "1") == "1"

# C1 — THE LEAD IS COMPUTED, NOT INSTRUCTED. Default ON, disable with EURA_COACHING_LEAD=0.
#
# Two proof cells, opposite selections, same rule: on photo 8 H4 coaching led with the shirt while
# THE ROOM's only clash was the shoes; on photo 2 H1 it said THE ROOM's bridge verbatim and dropped
# both personas' taste fixes. A model choosing arbitrarily between candidates handed to it as peers
# is not a wording problem, and P1 established this run that a constraint of this kind belongs in
# code rather than in prose.
EURA_COACHING_LEAD = os.getenv("EURA_COACHING_LEAD", "1") == "1"

# T2 — THE REMEDY LADDER. Default ON, disable with EURA_REMEDY_LADDER=0.
#
# Measured on the frozen fixture, before and after every other change this run: `styling_move_fixes`
# was 0 across all 40 cells, and 18 of the 24 fix-bearing cells prescribed tailoring or length work.
# Not one fix in forty asked him to do something with the clothes already on his body. Wahab's two
# specifications of what taste is for are both rung-1 and rung-2 moves, so this is the same gap.
EURA_REMEDY_LADDER = os.getenv("EURA_REMEDY_LADDER", "1") == "1"

# ---------------------------------------------------------------------------
# J0.5 — THE MINOR RUNG. Default OFF.
#
# THE BREAKS CHANNEL IS INERT AND THE ARCHIVE SAYS SO. Across 589 archived verdicts carrying a
# mechanics block, `breaks` is [] on 589 and every mechanic reads `working` on 589 — `fit` is
# `working` 588 times and `minor` exactly once. A key-walk over all 3,058 verdict artifacts finds
# one break-bearing key, /verdict_block/breaks, and it is a zero-length list in every one. So
# `render_advisor_block`'s "what is breaking, worst first" section has never rendered on any turn,
# and derive_disposition's major-break arm has never fired: only occasion_fit has ever demoted a
# verdict.
#
# IT IS NOT A PARSE BUG AND THAT WAS CHECKED FIRST. probes/j05_breaks_channel.py calls the VERDICT
# phase live against the cached labelled frames and prints the RAW model JSON before
# _map_verdict_block touches it: the key is PRESENT and the value is []. The model is emitting an
# empty list, not omitting a field.
#
# THE STATUS CRITERION'S OWN COMMENT PREDICTED THIS. #644 anchored `broken` on direction_read,
# scored perfectly on its primary metric, and did it "BY MAKING THE BOUNDARY UNREACHABLE: `working`
# went 8% -> 75% ... and more than half of runs emitted no break at all." #648 and #654 rewrote the
# `broken` rung to be physical. Nobody re-measured the `working` RATE afterwards, and it is now
# 100%. The second criterion did not restore the boundary #644 broke; it went further.
#
# WHY THE ASYMMETRY DOES IT. `broken` gets eight lines of concrete physical descriptors plus five
# lines of "volume, length and looseness are NEVER broken by themselves". `minor` gets one clause --
# "something is off enough that you would name it". A model reading a wall of do-not-call-this
# against a vague alternative lands on `working`, which is the only rung that costs it nothing.
# The text already says pooling trousers are "minor" and the model still answers "working", so the
# gap is not the definition. It is that nothing asks the model to LOOK before it answers.
#
# SO THIS FLAG DOES TWO THINGS AND NEITHER WIDENS `broken`. It gives `minor` a closed, physical
# list the way `broken` has one, and it makes `working` an assertion -- answering `working` claims
# the list was checked and came back clean. Marcus's kango_fit ruling is preserved verbatim: fabric
# merely reaching the floor is drape, and a deliberate wide leg is not a defect.
EURA_J05_MINOR_RUNG = os.getenv("EURA_J05_MINOR_RUNG", "0") == "1"

# ---------------------------------------------------------------------------
# K3 — NO FIX ABOUT A REGION SHE COULD NOT SEE, AND SHE ASKS INSTEAD. Default OFF.
#
# THE SUPPRESSION HALF ALREADY SHIPS. EURA_VISIBILITY_CONTRACT (above, default ON) drops any break
# about an occluded region and clears a bridge about one, in code at the join, with six live
# readers. `occluded` is real and it is frame-bound rather than noisy: non-empty on 162 of the 607
# archived artifacts carrying a framing block, footwear x161, across nine distinct frames, four of
# them at 100%.
#
# BUT THE CONTRACT HAS A HOLE, AND IT IS THE HALF THE FOUNDERS ACTUALLY COMPLAINED ABOUT.
# drop_unseen_breaks guards verdict.breaks and sanitise_unseen_situation guards the situation.
# NOTHING GUARDED fit_block.fixes -- and the FIX is the thing that gets voiced. Reproduced live:
# the advisor block emitted "NOT IN THIS FRAME: footwear. You did not see this. Do not judge it."
# and, six lines later, "fixes, RANKED (voice ONE): 1. Switch to dress shoes." That is the founders'
# complaint verbatim, and no prompt can fix it, because the prompt is being handed the fix.
#
# So this flag does two things. drop_unseen_fixes closes the hole at the join, same posture and
# same logging as the break guard. And the advisor gains the ask the founders described --
# "I can't see your shoes, what are you wearing" -- which is also the only naturally motivated
# camera invitation the product has.
#
# MEASURED FIRST, because the ask alone was NOT the gap: on a cell where nothing wanted to
# prescribe footwear, she already volunteered "Didn't catch your shoes in that frame -- show me?"
# on 3 of 3 flag-off reps. The ask was already happening. The unguarded fix was not.
#
# NARROW ON PURPOSE, because asking about a garment nobody was going to mention is noise. It fires
# only for a role a fix would actually depend on -- footwear and bottom, never headwear -- and only
# when an occasion is stated, because a role is only load-bearing when there is a room to be right
# for. That narrowing is set here in advance rather than after a rate comes back too high.
#
# THE THING TO WATCH is Phase I's invention counters. An asked-about garment must not score as an
# invented one, and arm A must not start firing on the question. The ask is phrased as a question
# about something unseen, never as a reference to something owned.
EURA_K3_UNSEEN_FIX_GUARD = os.getenv("EURA_K3_UNSEEN_FIX_GUARD", "0") == "1"

#: Roles a fix plausibly depends on. headwear is deliberately absent.
K3_FIX_RELEVANT_ROLES: frozenset[str] = frozenset({"footwear", "bottom"})

# ---------------------------------------------------------------------------
# K1 — A CLOSED LIST FOR THE ONE CLAIM THE ROUND IS ABOUT. Default OFF.
#
# THE GATE SAID THE READ IS NOT REPRODUCIBLE, AND THEN SAID WHY. Measured at n=10 on 6 photos x 2
# resolution arms with EURA_J05_MINOR_RUNG on: the physical fit claims give 3 to 6 DISTINCT answers
# in ten reps on every photo, 0 of 12 cells reproducible, mean modal agreement 0.49. Meanwhile every
# CATEGORICAL field is fine -- mechanics 0.94, breaks 0.94, garment roles 0.93, occluded 0.99,
# occasion floor 1.00. The model is not unreliable. It is unreliable at exactly the layer the
# founder labels are written at.
#
# THREE CAUSES WERE ON THE LIST AND TWO ARE NOW DEAD, MEASURED RATHER THAN ARGUED:
#   RESOLUTION. Production sends 1024-max where every probe sends raw, so this was the cheap lever
#     and it was tested first. No direction: raw vs prod distinct counts were 4/4, 3/5, 6/4, 3/3,
#     5/5, 6/6, with p50 13.3s against 13.2s. Not the cause.
#   SAMPLING. Temperature is a hardcoded 0.2 with no seed anywhere in the repo. Forced to 0.0 the
#     two labelled frames did not improve (4->5 and 5->4); only the unlabelled control went to 1.
#     Not the cause.
#   THE RUBRIC. Asked the SAME MODEL, the SAME PHOTO and the SAME temperature, but as a closed
#     question with a stated criterion -- CLEAR / TOUCHES / BREAK / STACK / UNSEEN, each with its
#     physical definition -- agreement went from 0.49 to 0.90 across five frames, three of them
#     perfectly reproducible at 10 of 10. The open prose form of the same question gave up to five
#     distinct answers in six reps ON THE SAME IMAGE.
#
# SO IT IS NOT A CEILING AND IT IS NOT A MIGRATION -- THE MODEL CAN RESOLVE THE HEM. But putting the
# closed list into the shipping contract DOES NOT TRANSFER, and that is the finding rather than a
# disappointment. Measured paired at n=10 on the same six frames, scoring the hem rung only:
#
#     flag off   modal agreement 0.80, 2 of 6 frames reproducible
#     flag on    modal agreement 0.75, 2 of 6 frames reproducible
#
# Against 0.90 and 3 of 5 for the SAME closed list asked as a standalone question. The list is not
# what is missing. What differs between the two is that the standalone call asks ONE question and
# the shipping OBSERVATION call asks about thirty at once, and the physical-claim answer degrades
# under that load while every categorical field stays fine.
#
# THAT POINTS AT A FOCUSED SECOND CALL, not a prompt round and not a model swap -- which is the
# remedy the action plan attached to its third cause, arriving by a different route than expected.
# Costing it (one extra vision call on the photo path, against a stage already at p50 13s) is the
# next piece of work and it is not done here.
#
# THE FLAG STAYS OFF, and on this evidence it should. It buys no reproducibility, it lengthens an
# already-large emit contract, and one frame got materially WORSE under it (paris_fit_23, a stable
# 10 of 10 flag-off, split 5/4/1 flag-on). It stays in the tree because the paired arms are the
# evidence for the focused-call design and deleting the flag would delete the ability to re-run them.
#
# ONE THING IT DID CHANGE, recorded because it is a real behaviour difference and may be wanted on
# its own terms: under the list the model far more often answers "hem unseen" rather than guessing
# (military_surplus 10 of 10, does_this_combination 8 of 10, brown_in_town 9 of 10, against mostly
# no claim at all or a confident "clear" flag-off). Whether that conservatism is CORRECT is not
# established here and needs the founder labels to say.
EURA_K1_FIT_RUBRIC = os.getenv("EURA_K1_FIT_RUBRIC", "0") == "1"

# ---------------------------------------------------------------------------
# K12 — THE FOCUSED FIT CALL, a THIRD parallel vision call. DEFAULT OFF, RETIRED 2026-09-03.
#
# WHY IT IS OFF. Marcus's call: the fit stage is no longer relevant to the reasoning layer. It was
# always additive and nothing ever consumed its output on the shipping path (EURA_K1_FIT_IN_READ,
# the one route that would have, is itself default-off), so turning it off removes a gpt-4o-mini
# vision call, its ~$4.62 per thousand photo turns and its +1.28s p50 on run_ab, and changes no
# coaching output. The code stays in place and the flag still works, so a run behind
# EURA_K1_FOCUSED_FIT=1 reproduces the old topology exactly. The history below is kept as the
# record of what it cost while it was on.
#
# THE TOPOLOGY, because board #183 assumed one that is not what the code does. THE READ already runs
# with perception=None -- run_ab gathers run_verdict and thread B side by side, so THE READ has
# never seen OBSERVATION's output on the shipping path; it works from the image alone. So this call
# cannot feed THE READ without SERIALISING the two, which would put its latency on the critical
# path. It is wired as a third arm of the same gather instead, and its output reaches THE TASTE and
# the advisor block. Critical-path cost is whatever it adds beyond max(READ, thread B), and at a
# p50 of 2.1s against thread B's 6-7s that is zero.
#
# ADDITIVE AND FAILURE-TOLERANT, which is what makes default-ON safe ahead of a wave. run_fit_read
# never raises: an unparseable response logs and degrades to no fit data, leaving the read exactly
# what it was before this phase existed. NOTHING CONSUMES ITS OUTPUT YET, so the only thing turning
# it on can change today is latency and cost.
#
# WHAT DEFAULT-ON COSTS, STATED SO IT IS NOT DISCOVERED LATER. About +1.28s at p50 on run_ab
# (12.52s -> 13.80s, n=9) and nothing at the tail (max 18.74s -> 18.53s). $4.62 per thousand photo
# turns. No wave has run behind it; the evidence is offline, n=10 on six photos.
# Re-enable with EURA_K1_FOCUSED_FIT=1.
EURA_K1_FOCUSED_FIT = os.getenv("EURA_K1_FOCUSED_FIT", "0") == "1"
FIT_READ_PROMPT_VERSION = "fitread-1"

# ---------------------------------------------------------------------------
# K1 — THE FOCUSED FIT DATA REACHES THE READ. Default OFF, independent of EURA_K1_FOCUSED_FIT.
#
# WHY, AND IT IS THE ROUND'S REMAINING PROBLEM. K13 measured THE READ naming exactly the right
# garment and refusing to call it broken: dark_green_wedding_34 named the shoes or the hem on 8 of 8
# reps and flagged them as a problem on 0 of 8; brown_in_town_21 named the sleeve or tie 6 of 8 and
# flagged 0 of 8. That is J0.5's working-on-589-of-589, still present after the minor rung. A STATUS
# can always be answered `working`. A RUNG cannot: "hem stacks" is a fact, and a stage handed it has
# to either use it or contradict it.
#
# IT DOES REQUIRE SERIALISATION AND BOARD #187 EXPECTED IT NOT TO. Its reasoning was that both calls
# are arms of the same gather and both finish before THE READ's output is consumed downstream. But
# THE READ IS ITSELF IN THAT GATHER: its prompt is built at the moment the gather starts, when the
# sibling arm has produced nothing. A stage cannot read a value that does not exist yet, so giving
# THE READ the fit data means the fit call must COMPLETE FIRST. That is serialisation by definition.
#
# THE COST IS SMALL ANYWAY, AND THE IMPLEMENTATION IS WHY. The fit call is still started
# concurrently; only THE READ waits for it, and thread B does not. So the critical path is
# max(fit + read, thread B) rather than max(read, thread B), and thread B is the pole -- 6 to 7s
# against a fit call at p50 2.1s. The serialisation is between two arms, not against the pipeline.
EURA_K1_FIT_IN_READ = os.getenv("EURA_K1_FIT_IN_READ", "0") == "1"

# ---------------------------------------------------------------------------
# K2 — THE DO-NOT-OVER-CALL WEIGHTING, AS A SWEEP. Default "baseline" = exactly what ships today.
#
# THE MEASURED BOTTLENECK. THE READ's status criterion carries 5 `minor` descriptors and 3 `broken`
# ones against TEN separate sentences saying do not call this a defect. With the field-order fix and
# the widened vocabulary in place, OBSERVATION now names the founder's defect 6 of 8 and THE READ
# still declines to grade it on 5 of 6. That weighting is the remaining gap.
#
# IT IS NOT LOOSENED, IT IS SWEPT. The guard exists because #644 made the boundary unreachable from
# the other side and #654 closed a real over-calling risk that Marcus ruled on personally. Swinging
# from never-calls-anything to calls-everything trades one failure for its mirror. So three points
# are measured on the same labels and the tradeoff is reported, and the ruling stays Marcus's.
#
#   baseline    what ships. Ten do-not sentences.
#   moderate    the REPETITION goes, the STRUCTURE stays. "Wide is not broken. Long is not broken.
#               Oversized is not broken. Cropped is not broken. A dropped shoulder is not broken."
#               becomes one sentence naming the same five. Marcus's drape ruling is kept verbatim
#               because it is a ruling, not a hedge.
#   aggressive  minimal hedging, and the bar itself moves: `minor` becomes anything you would name
#               out loud rather than anything on a closed list.
#
# THE NUMBER THAT DECIDES IT IS NOT THE BREAK RATE. It is the break rate on FIX-modality labels
# against the FALSE-ALARM rate on ELEVATION-modality labels, where the founders say nothing is
# wrong. A weighting that raises both equally has bought nothing.
EURA_K2_WEIGHTING = os.getenv("EURA_K2_WEIGHTING", "baseline")
if EURA_K2_WEIGHTING not in ("baseline", "moderate", "aggressive"):
    raise ValueError(f"EURA_K2_WEIGHTING must be baseline|moderate|aggressive, got {EURA_K2_WEIGHTING!r}")

# Prompt versions — so run 3 and run 7 are distinguishable during C-tuning (REDLINE 3).
PERCEPTION_PROMPT_VERSION = "perc-2"  # +P10 colorway/pattern/accessory sweep, +P9 subjects
VERDICT_PROMPT_VERSION = (
    "verdict-7"
    + ("+vis" if EURA_VISIBILITY_CONTRACT else "")
    + ("+blind" if EURA_READ_OCCASION_BLIND else "")
    + ("+minor" if EURA_J05_MINOR_RUNG else "")
    + ("+fitdata" if EURA_K1_FIT_IN_READ else "")
    + ("" if EURA_K2_WEIGHTING == "baseline" else f"+w:{EURA_K2_WEIGHTING}")
)  # +P1 visibility, +P4 occasion-blind
FIT_PROMPT_VERSION = (
    "fit-6"
    + ("+rec" if EURA_RECOGNITION_ALWAYS else "")
    + ("+elev" if EURA_ELEVATION_ALWAYS else "")
    + ("+ladder" if EURA_REMEDY_LADDER else "")
)  # +T3 recognition non-null, +T4 elevation alongside fixes, +T2 remedy ladder
SITUATION_PROMPT_VERSION = "situation-4"  # +rule 4b: add-vs-replace, activewear at a professional occasion
# THE VERSION DISCRIMINATOR #568 asked for. prompt_version already rides on every PhaseRun and every
# persisted artifact, so stamping the merged call with its own version is all that is needed to tell
# a pre-merge row from a post-merge one — no cache key changes, nothing invalidated, and a run from
# last week stays readable. The x-ray's own cache is in-process with a 30-minute TTL, so a restart
# clears it and there is no stale-topology risk there either.
OBSERVATION_ROOM_PROMPT_VERSION = (
    "obsroom-3" + ("+vis" if EURA_VISIBILITY_CONTRACT else "") + ("+rubric" if EURA_K1_FIT_RUBRIC else "")
)  # +P1 room rule 12
# STEP 1, the floor (board #585). Text-only and cached on the occasion string, so the model choice
# is about judgement rather than speed — it never sits on the critical path.
FLOOR_PROMPT_VERSION = "floor-1"

# ---------------------------------------------------------------------------
# Occasion floor taxonomy (§8). A FLOOR taxonomy, not an occasion taxonomy: a floor exists
# only where formality has a MINIMUM THAT CAN BE FAILED. No smart_casual (a lane), no athletic
# (nothing fails an athletic minimum). Widening is a config edit and is ADDITIVE — adding a
# bucket does not invalidate pass/fail already recorded on persisted artifacts.
# ---------------------------------------------------------------------------
#
# THIS IS THE READ'S SET, AND IT IS NOT THE FLOOR LAYER'S. services/reasoner/floors.py owns a
# WIDER, ORDERED vocabulary — (casual, business_casual, business_formal, formal) — for the
# recalibrated floor. The two are separate on purpose: #591 §7 puts THE READ out of scope entirely,
# so touching this constant would change THE READ's prompt, which is the one layer we validated
# across #547-#553 and agreed not to disturb. business_formal exists over there because the bank
# interview sits BETWEEN two buckets here, and having nowhere to put it is part of how the bar came
# to be free-formed at all (#580).
FLOOR_BUCKETS: tuple[str, ...] = ("formal", "business_casual", "casual")

# ---------------------------------------------------------------------------
# WHEN WEATHER IS ALLOWED TO SOFTEN A VERDICT (2026-08-12).
#
# cap_weather_veto exists because "you will be cold" is a warning and not a rejection (#626 item 2):
# weather is almost always ADD A COAT, and a stylist who says start over when the answer is grab a
# jacket is a bad stylist. That ruling stands and this does not touch it.
#
# WHAT IT CORRECTS IS THE DISCRIMINATOR. The cap asked "was weather STATED", and in production the
# answer is always yes — session_state defaults context["weather"] to "mild" and the ambient
# producer overwrites it with "72°F, clear". So every unfloored `off` was being softened to
# `borderline` regardless of whether temperature had anything to do with it, and `off` is the only
# veto in derive_disposition. Measured on the matrix: tuxedo at a beach hangout returns `off` with
# weather=None and `borderline` with weather="mild", 2 of 2 each way. That cell is the cap's OWN
# named control, and it only ever held because the harness passed an input production never sends.
#
# The honest discriminator is not "is weather known" but "could weather plausibly be the reason".
# At 68°F nothing about the temperature makes an outfit wrong, so softening a verdict on those
# grounds is arithmetic rather than judgement. Outside these bounds it genuinely might be.
#
# THIS ADDS NO STRUCTURED WEATHER SIGNAL, so #626's other half is intact: nothing in the artifact
# says "this off is about temperature". The cap still cannot tell; it just stops claiming to on
# turns where the question does not arise.
#
# FOUNDER-TUNABLE AND DELIBERATELY IN ONE PLACE, like coaching_keywords._WEATHER_BANDS. These sit
# outside the 50-65°F layering band on both sides: 50 is where the existing rules make a layer
# non-negotiable, and 85 is well past the 75°F heat bias. "What counts as adverse" is the same
# question as "what temperature is cold", which #530 deferred to Marcus and Wahab — so this is
# plumbing that makes the boundary legible, not a ruling on where it sits.
WEATHER_ADVERSE_BELOW_F = 50
WEATHER_ADVERSE_ABOVE_F = 85


def weather_is_adverse(weather: str | None) -> bool:
    """True when the stated weather could plausibly be why an outfit is wrong.

    Accepts a measurement ("38F", "9°C and windy") or a descriptive word ("freezing", "scorching")
    — a caller who says it is freezing has said something about the temperature, and refusing to
    read the word would put the cap back to firing on vocabulary rather than on meaning.

    Unparseable or absent weather is NOT adverse: "mild", "clear", "" and None all return False.
    That is the production default and the whole point — an unstated temperature must not soften a
    verdict, and a placeholder that carries no temperature is an unstated one wearing a word.

    Pure, no I/O. The parsers live in controller.coaching_keywords and are imported lazily to keep
    the reasoner package importable without the controller.
    """
    if not (weather or "").strip():
        return False
    try:
        from controller.coaching_keywords import resolve_temperature_f
    except ImportError:  # pragma: no cover - reasoner must stay importable standalone
        return False
    temp, source = resolve_temperature_f(weather)
    if temp is None or source == "unknown":
        return False
    return temp < WEATHER_ADVERSE_BELOW_F or temp > WEATHER_ADVERSE_ABOVE_F


# ---------------------------------------------------------------------------
# DISPOSITION_RULE (§5b, REDLINE 2). B emits breaks + occasion_floor (execution_score deleted, board
# R3); the yes/almost/no is DERIVED here at the join from floor + severity + has-break — never from a
# score (board #397 R1). Deriving it from the break set means it CANNOT contradict its own breaks.
# ---------------------------------------------------------------------------


def derive_disposition(
    occasion_fit: str | None,
    max_break_severity: str | None,
    needs_clarification: bool = False,
) -> str:
    """DISPOSITION from the SITUATION signal + break severity (board #435 §5 situation layer; R1 join).

    Occasion is now a SEPARATE, GRADED signal (SituationBlock.occasion_fit), not a binary garment veto.
    This replaces the old floor_resolved=="fail" -> "no" rule that flat-rejected every casual outfit for
    a dressy occasion (the 14-16/25 "no" for a night out, board #441). The three levels:
      - occasion_fit == "off" -> "no". A HARD, non-bridgeable occasion mismatch (gym shorts to a
        black-tie wedding). Marcus keeps "no" for exactly this case (board weekend ruling). The ONLY veto.
      - occasion_fit == "borderline" OR a MAJOR garment break -> "almost". A good outfit a notch off for
        the occasion is BRIDGEABLE ("great fit, just dress it up") and sits at the same rung as a serious
        garment fix — neither withholds approval outright.
      - occasion_fit "on" / None AND no MAJOR break -> "yes". None = no occasion stated, so occasion
        NEVER vetoes an unconstrained turn. Minor breaks do NOT demote (she can agree and still name the
        small thing) — demoting on any break re-creates the always-object nitpicking #377 branch 3 prevents.

    Taste never rejects and a garment break never rejects — only the SITUATION does (#394 §5), now graded
    instead of binary. Deriving from the break set + a separate situation signal (never a model scalar,
    execution_score deleted board R3) keeps the join deterministic (#397 R1 / #404 §3).
    """
    if occasion_fit == "off":
        return "no"
    # V2 / board #467c — DEFER AND ASK, and it sits BELOW `off` on purpose. A hard, non-bridgeable
    # mismatch is a hard mismatch whether or not a sub-type is unresolved; asking "where are you
    # headed?" about gym shorts at a black-tie wedding is not humility, it is a dodge.
    #
    # Everywhere else, an open question outranks a verdict. THE ROOM returning occasion_fit "on"
    # together with needs_clarification true is internally contradictory, and the old rule read only
    # the first half — 8 of 40 baseline cells gave a confident yes underneath an unanswered
    # question. `probe` suppresses the fit verdict rather than guessing at it.
    #
    # RESTRICTED TO A CONDITIONAL READ, and the restriction is the whole correction. The 8 cells
    # above are ALL the unstated-occasion path: when no occasion is given, situation_for_unstated_
    # occasion writes occasion_fit "on" with needs_clarification True on purpose, and its docstring
    # says outright that derive_disposition is untouched there. Reading that field alone made an
    # unnamed occasion suppress the fit verdict — the exact thing that function is written to
    # prevent.
    #
    # And the defect it was fixing was not in the product. _venue_clarification_gate intercepts the
    # unstated-occasion turn at rating_handlers.py:1321, BEFORE any narration path, so production
    # never voices a verdict under that open question. The audit harness calls the narrator directly
    # and bypasses the gate, which is where all 8 "confident yes under an open question" cells came
    # from. Measured on the same fixture: 0 cells reach a conditional read with needs_clarification
    # set, so this branch is currently inert — which is the honest state, not a fix that stopped
    # working.
    if needs_clarification and occasion_fit == "conditional" and EURA_CALL_PROBE:
        return "probe"
    # 'conditional' (board #467b) = "depends on an unresolved variable" — treat as 'almost' when the
    # probe branch is off, so turning the flag off restores the previous interim exactly.
    if occasion_fit in ("borderline", "conditional") or max_break_severity == "major":
        return "almost"
    return "yes"


# ---------------------------------------------------------------------------
# Aesthetic controlled vocabulary (§5, REDLINE 1). B.aesthetic is drawn from this fixed list;
# B.aesthetic_note is the free-text escape hatch for what the list cannot hold.
# ---------------------------------------------------------------------------
AESTHETIC_VOCAB: tuple[str, ...] = tuple(sorted(AESTHETIC_LANES))


# ---------------------------------------------------------------------------
# Knowledge domain scoping (DESIGN_LOG DECISION 14). B receives MECHANICS-scoped entries
# (proportion, color, fit, layering, occasion floors, and the physical fabric/footwear reads);
# C receives TASTE-relative + BRAND-graph entries. This is the structural split: a taste-blind
# phase should not be receiving taste-scored entries at all. Derived from the live `domain`
# field on services/fashion/data/entries.jsonl.
# ---------------------------------------------------------------------------
B_MECHANICS_DOMAINS: frozenset[str] = frozenset(
    {"proportion", "color_application", "fit", "layering", "occasion", "fabric", "footwear"}
)
C_TASTE_BRAND_DOMAINS: frozenset[str] = frozenset(
    {
        "brand_positioning",
        "cultural_pattern",
        "cultural_reference",
        "trend_lifecycle",
        "aesthetic_framework",
        "accessories",
        "grooming",
    }
)

# The selector floor in effect, recorded on every artifact as min_score_applied so a bare empty
# knowledge_fired list becomes self-diagnosing ("40 considered, top 0.06, floor 0.4, nothing
# cleared"). NOTE: the frozen board flagged a suspected 0.08 zero-fire floor; the live default
# was already retuned 0.08 -> 0.4 in 2026-06 for the IDF score scale — recorded here so the
# instrument measures against the real floor.
KNOWLEDGE_MIN_RELEVANCE = 0.4

# ---------------------------------------------------------------------------
# Phrasing tiers (§6). confidence from the closet retriever maps THROUGH to how C may reference
# a matched item. This is phrasing discipline moving out of the coaching prompt into structured
# data — the point of the whole thread.
# ---------------------------------------------------------------------------
PHRASING_TIER_REFERENCE_MIN = 0.85  # >= reference ("that navy blazer you showed me")
PHRASING_TIER_HEDGE_MIN = 0.6  # 0.6-0.8 hedge ("I think you have a navy blazer...")

# Read-time confidence decay is OFF for offline runs (#350 item 3). Heard-item confidence decays
# by days-since-reference, so phrasing_tier could flip reference->hedge between two runs with no
# prompt change — making a Step-5 prompt improvement indistinguishable from the clock. Pinned off
# here; nothing is lost historically because each artifact already records the confidence it used.
OFFLINE_DISABLE_DECAY = True


def phrasing_tier_for(confidence: float) -> str:
    """confidence -> phrasing_tier enum[reference | hedge | suggest] (§6)."""
    if confidence >= PHRASING_TIER_REFERENCE_MIN:
        return "reference"
    if confidence >= PHRASING_TIER_HEDGE_MIN:
        return "hedge"
    return "suggest"


# ---------------------------------------------------------------------------
# Feature flags — reserved per endpoint (§10). v1 is an OFFLINE instrument with NO live route,
# so THESE GATE NOTHING. They exist so merging/splitting later is a one-line change.
# ---------------------------------------------------------------------------
EURA_REASONER_OUTFIT_PHOTO = os.getenv("EURA_REASONER_OUTFIT_PHOTO", "0") == "1"
EURA_REASONER_TASTE_FIT = os.getenv("EURA_REASONER_TASTE_FIT", "0") == "1"


# ---------------------------------------------------------------------------
# What is actually deployed (#553)
# ---------------------------------------------------------------------------
def deployed_models() -> dict[str, str]:
    """The four reasoner models THIS process will use, for /health to report.

    After Terra shipped there was no way to tell from outside whether Railway had picked it up, and
    the failure mode is silent: if the deployed key cannot reach the model the reasoner raises, the
    voice path swallows it, and coaching keeps running on the OLD scorer with nobody the wiser.
    Model names only — never a key, never a secret.
    """
    return {
        # Post-merge-1 these two are ONE call. Both keys stay so /health's shape does not change
        # under a deploy, and they report the model that actually serves them — which is now the
        # merged one, not gpt-4o. A key that lies about which model ran is worse than no key.
        "observation": OBSERVATION_ROOM_MODEL,
        "read": VERDICT_MODEL,
        "room": OBSERVATION_ROOM_MODEL,
        "taste": FIT_MODEL,
    }
