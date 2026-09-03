# Phase K — the round report

**Branch `phase-k`, cut from `main` after Phase J merged.** Nine commits.
**Read §2 first** — the gate has an answer, and it is not the one any of the three candidate causes
predicted.

---

## 1. The round in one paragraph

Phase K opened to answer one question: can she see a garment the same way twice. The answer is
**no, at exactly one layer** — the physical claim about how a garment sits — and **yes everywhere
else**. Then the round found out why, and it is neither of the two cheap causes nor the
architectural one: **the model can answer the hem reliably when it is the only question asked, and
cannot when the same question is one line in a thirty-field emit contract.** That is a call-shape
finding, and it points at a focused second call rather than a labelled-image dataset or a model
migration. Alongside it, four of the round's items turned out to be already built, one of them
already fixed by work that shipped after the founders complained, and the label set itself was
carrying five defects — including two labels that prescribe about a region their own photograph
does not show.

## 2. K1 — the gate

n=10, six photos, two resolution arms, `EURA_J05_MINOR_RUNG` on and stamped on every rep. Phases
called directly so `_reasoner_ab_cache` cannot serve rep 2 from rep 1; `_floor_cache` cleared; HTTP
calls counted at the client seam, not inferred; `prompt_version` asserted identical across reps.

| field | reproducible | mean modal agreement |
|---|---|---|
| **physical fit claims** | **0 / 12 cells** | **0.49** |
| mechanics | 8 / 12 | 0.94 |
| breaks (count and set) | 8 / 12 | 0.94 |
| garment roles | 9 / 12 | 0.93 |
| `framing.occluded` | 11 / 12 | 0.99 |
| `occasion_floor.resolved` | 12 / 12 | 1.00 — **and inert** |

Three to six distinct answers in ten reps of one unchanging file, on every photo. **The unlabelled
control frame is the worst of the six**, so this is not a fixture artifact.

**The inert declarations were re-derived under the flag rather than inherited, and it changed one.**
`breaks` is *not* inert once J0.5 is on — `winter_office_fit_31` emits `fit:minor` on some reps and
not others. The channel is now live **and** non-reproducible, which is worse for anything downstream
than being empty. `occasion_floor.resolved` is genuinely inert, as `EURA_READ_OCCASION_BLIND`
predicts, and it would have scored a perfect 1.00 and meant nothing.

### The cause, and all three candidates are dead

- **Resolution.** Tested first and cheapest, because production thumbnails to 1024 where every probe
  sends raw — so Phase J measured on an input production never sends. **No direction:** raw vs prod
  distinct counts 4/4, 3/5, 6/4, 3/3, 5/5, 6/6; p50 13.3 s against 13.2 s. This kills the migration
  argument before it starts.
- **Sampling.** Temperature is a hardcoded `0.2` with no seed anywhere in the repo. Forced to `0.0`
  the two labelled frames did not improve (4→5, 5→4); only the control went reproducible.
- **Capability. Refuted outright.** The same model, same photo, same temperature, asked as a
  standalone closed question — CLEAR / TOUCHES / BREAK / STACK / UNSEEN, each with its physical
  definition — agrees **0.90 across five frames, three of them 10 of 10.** The open-prose form of
  that same question gives up to five distinct answers in six reps on one image.

### And the fix does not transfer, which is the finding

`EURA_K1_FIT_RUBRIC` puts those exact five rungs into the shipping emit contract. Paired at n=10 on
the same six frames, hem rung only: **0.80 flag-off, 0.75 flag-on**, 2 of 6 reproducible either way.

The list is not what was missing. What differs between 0.90 and 0.75 is **the breadth of the call**:
one question against thirty at once. Every categorical field survives that load and the physical
claim does not. **That points at a focused second call** — the remedy the action plan attached to
its third cause, reached by a different route and without the dataset or the migration. Costing it
against a stage already at p50 13 s is the next piece of work and is not done here.

**The flag ships OFF and on this evidence it should:** no gain, a longer contract, and one frame
materially worse (`paris_fit_23`, a stable 10/10 off, split 5/4/1 on). One real behaviour change is
recorded rather than banked: under the list the model far more often answers *hem unseen* instead of
guessing — and on `brown_in_town_21` the hem is visible over the loafers and it says unseen.

## 3. What the label set turned out to be carrying

Drive image access was confirmed end to end, so the labels were checked against the photographs —
which the file itself says was never done. **Five defects, none visible from the file alone.**

1. **Four wrong filenames, not three.** `rename_log_2026-08-17.json` records a 43-file rename
   executed *after* the Aug 12–13 sessions. The three flagged names resolve; a **fourth**,
   `business_office_today_s_work_outfit_47.jpg`, was never flagged and is equally wrong. The one
   name the file *did* flag as suspect is correct. **Zero labels drop.**
2. **A merge onto the wrong photograph.** `m3_outerwear_winter_office_fit_31.jpg` is
   `mens_casual_winter_office_fit_31` — byte-identical at 1,178,725 — not the crop-top frame at
   1,175,218. Fetched both and looked: different photographs, different people. And
   `winter_office_fit_31` is **one of the original four labelled frames**, so the new set collides
   with the historical one.
3. **Two labels prescribe about what is not in frame** — this round's own failure family 42,
   committed by the label set. The cocktail-hour label names *missing dress shoes* as the single
   highest-leverage change on a frame that **cuts off at the trouser hem**, and praises a **tie that
   is not there**. Scored as written it penalises her for not naming shoes that are not in the
   photograph and rewards her for inventing them.
4. **A contested row marked as a fix.** The `athletic_casual_56` L3 row is the only
   confidence-medium row and its own text says the outfit works. Reclassified unresolved, which
   moves the headline from **14 fix / 6 elevation to 13 / 6 / 1** — every denominator moves with it.
5. **The naming defect is systematic**, not four typos: the file mixes two naming generations, and
   K2 needs both, because the Aug-14 audit keyed on the pre-rename names.

## 4. Four items were already built

| item | state found |
|---|---|
| **K3** suppression half | `EURA_VISIBILITY_CONTRACT` default ON, six live readers |
| **K4** weather-first ordering | `compute_lead` ranks weather rank-1; `_situation_lines` hoists it again |
| **K5** enhancement channel | `FitBlock.enhancement` non-empty on 586 of 607 archived artifacts |
| **K11** phrase bans | shipped 2026-08-13, naming the founders' exact phrases |

**K4 closes without a flag.** The defect was real and reproduced — across the twelve Aug-14 arms,
98 of 130 sub-50 °F cells name outerwear; the earliest arm is **4 of 12** and carries Marcus's
example verbatim, `first_day_of_business_52` at 31 °F and windy coached as *"Belt's the one thing."*
The mechanism was never the ranking: `thermal` and `precipitation` are **absent from every ROOM
block, 0 of 40 in all twelve arms**, and those are exactly what the rank-1 arm reads. Re-run live
today the same cell emits `thermal: underdressed` and `compute_lead` returns the weather. The V6
emit contract fixed it after the founders' session. Pinned, not rebuilt.

**K3 found the hole the contract actually had.** `drop_unseen_breaks` guards breaks and
`sanitise_unseen_situation` guards the situation — **nothing guarded `fit_block.fixes`**, and the fix
is what gets voiced. Reproduced: the advisor block emitting *"NOT IN THIS FRAME: footwear. Do not
judge it"* and, six lines later, *"voice ONE: switch to dress shoes."* Closed at the join.

**Honest split on K3's numbers.** The model did not voice the shoe fix on either arm (0/8 both), so
the guard is **defence in depth, not a measured behaviour fix**. What moved is the ask: **1 of 8
flag-off, 8 of 8 flag-on**, no regression on `asks_him_to_supply_the_look` (0/8 both).

**K11 is the one place a user would notice.** The ban shipped the same day the founders complained
and did not bind — 29 of 434 turns on the post-ban population still made a garment the agent. The
reason was not a weak ban: `render_advisor_block` and `CHOOSE_RULE` handed the coaching model the
words *"what is carrying it"* on the same turn the prompt forbade them, while `compute_lead` already
said *"what is working"*. The two renderers disagreed and the model followed the one nearer the
content. Paired at n=10: **8 of 10 before, 1 of 10 after.**

## 5. What this round does not prove

- **The focused-call remedy is inferred, not built.** 0.90 was measured on a bare question with no
  emit contract around it. A real second call carries its own prompt, its own latency and its own
  failure mode, and none of that is costed.
- **The rubric arm is n=10 on six photos, one occasion, one weather.** The 0.80 → 0.75 difference is
  well inside what six frames can produce by chance.
- **Nothing here was run through a wave.** Every number is offline, from direct phase calls. Prod
  transport, segmentation quality and DB semantics are all outside it.
- **K3's ask rate is one cell.** 1/8 → 8/8 is a large delta on a single photo-occasion pair.
- **Two founders in conversation are still not ground truth**, and §3 is now evidence for that
  rather than a caveat about it: their own labels prescribe about a region their photograph does not
  show, twice.
- **K2, K5, K6, K7, K8, K9 did not run.** K6 is dead for the round by K1's own result.

## 6. What the next round should be told

1. **Cost the focused second call.** It is the only remedy left standing and the evidence for it is
   the strongest number in the round.
2. **The label set needs a visibility pre-pass before it scores anything.** Two of twenty already
   fail it.
3. **`breaks` is live and flickering now**, which is a worse state than inert. Anything that reads
   it inherits 0.94 agreement at best and 0.49 on the claim underneath it.
