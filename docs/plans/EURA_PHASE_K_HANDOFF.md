# Eura — Phase K handoff

**Written:** 2026-09-03 · **Branch:** `phase-k` (24 commits, cut from `main` after Phase J merged)
**Board:** #180 → #198. **The immediate next work is board #197** — see §9. **Round report:** `EURA_PHASE_K_REPORT.md` (written mid-round; §2 of this
document supersedes two of its numbers).

Read §1 and §7 before touching anything. §7 is the list of things I got wrong.

---

## 1. Where the round actually stands

Phase K opened on one question — **can she see a garment the same way twice** — and the answer is
**no, at one layer only**: the physical fit claim, 0 of 12 cells reproducible at 0.49 modal
agreement, while every categorical field sits at 0.93–1.00. Chasing *why* took the round through
four dead causes and landed somewhere none of them predicted.

**The round's one accuracy number against founder ground truth:**

| | rate | n |
|---|---|---|
| **fix-modality hit** | **0.39** | 33 turns, 11 labels |
| elevation-modality hit | 0.17 | 18 turns, 6 labels |
| elevation false alarm | 0.06 | 18 |
| signal loss | 9 of 51 | — |

Scored on the **coaching output** (board #187's ruling — the user never sees THE READ), by a scorer
validated 17/17 against the founders' own `label_change` before it carried a number.

**What moved:** the break rate came off zero for the first time in three rounds — 1 of 6 on
`first_day_of_business_52`, break text *"shirt blousing slightly over the waistband"*, against
0/589 archive-wide. Three changes had to stack: the `torso` dimension existing, the fit-call field
order, and the `minor` vocabulary. Any one alone leaves it at zero.

**What did not move, and is now measured rather than suspected:** the do-not-over-call weighting is
**not** the bottleneck (§4), the blind read is **worse** not better (§4), and resolution, sampling
and model capability are all dead as causes of the flicker (§3).

---

## 2. Numbers you can quote, and what each rests on

| number | value | provenance | how much to trust it |
|---|---|---|---|
| fix hit rate | 0.39 (13/33) | K2, 17 labels × 3 reps, coaching output | Best number in the round. Scorer validated both directions. n is small. |
| elevation hit | 0.17 (3/18) | same | Same run. Elevation labels mostly ask for nothing. |
| elevation false alarm | 0.06 (1/18) | same | A **proxy**: she named a mismatch/swap topic where founders said it works. |
| signal loss | 9/51 | same, re-scored | Was 19/51 until I found my own false negatives. §7. |
| read reproducibility (fit claims) | 0.49, 0/12 cells | K1, n=10 × 6 photos × 2 arms | Solid. Control frame was the worst, so not a fixture artifact. |
| read reproducibility (categorical) | 0.93–1.00 | same | Solid. |
| focused fit call agreement | 0.97 (mini), 0.96 (4o) | K12 sweep, n=10 × 6 photos | **Agreement only.** See §7 — agreement cannot tell right from wrong. |
| critical-path cost of the fit call | +1.28s p50, 0 at max | run_ab end-to-end, n=9 | Inside noise at that n. Not zero. |
| cost per 1k photo turns (mini) | $4.62 | token counts from the sweep | mini bills **30,429** prompt tokens vs 4o's 2,028 for the same image. |

**Never blend fix and elevation.** Phase J's 57.1% was 32 matches from praise frames. Every K number
is reported per modality with n.

---

## 3. The gate, and the four causes that died

`fit_claims` gave 3–6 distinct answers in ten reps of one unchanging file, on every photo.

- **Resolution** — dead. Production thumbnails to 1024; every probe sent raw. Tested both arms: no
  direction (4/4, 3/5, 6/4, 3/3, 5/5, 6/6), p50 13.3s vs 13.2s.
- **Sampling** — dead. Temperature is a hardcoded `0.2` at `phases.py:252`, no seed anywhere in the
  repo. Forced to 0.0, neither labelled frame improved.
- **Capability** — dead. The same model, same photo, same temperature, asked a *standalone closed
  question* agrees 0.90, three of five frames at 10/10.
- **Field count** — dead, and this one was my own hypothesis on the board. Non-monotonic: 1 field
  wrong, 5 fields right, 11 fields wrong.

**What it actually is: field ORDER.** Holding the field set at eleven and varying only order —
`top` first (torso is field 3) is right 7/8; `bottom` first is wrong 8/8; `outerwear` first is wrong
8/8. Within the top block: torso first wrong, third right, last wrong. Both winning configurations
share the adjacency **`shoulder → chest → torso`**; all four losers break it.

**This is a hypothesis, not a law.** One photo, one defect, n=8 per cell, nine configurations,
**untested on a second frame.** Testing it on another frame is the single cheapest open item.

---

## 4. Things that are measured and should not be re-opened

**The do-not-over-call weighting is not the bottleneck.** Swept at three points on the same 17
labels, baseline byte-identical to production (verified against git HEAD, 5467 chars both ways):

| weighting | fix hit | elevation false alarm |
|---|---|---|
| **baseline** | **0.30** | **0.06** |
| moderate | 0.22 | 0.22 |
| aggressive | 0.21 | 0.17 |

Loosening it is **strictly worse on both axes**. The hedging suppresses false positives, not true
ones. Marcus's weighting survives.

**The blind read is worse.** THE READ without the image: fix-defect hit 0/24 against sighted 5/23,
and the serial penalty is **+5.11s at p50** (6.56 → 11.67). K12's earlier "2 breaks in 32 vs 0 in
58" was noise. THE READ keeps the image.

**K4 closed without a flag.** The weather defect was real (earliest Aug-14 arm names outerwear on
only 4 of 12 sub-50°F cells, carrying Marcus's example verbatim) but `thermal`/`precipitation` were
absent 0/40, so `compute_lead`'s rank-1 arm was never armed. The V6 emit contract fixed it after the
founder session. Pinned in `test_k4_weather_first.py`, not rebuilt.

**Signal loss is mostly the density rule working.** Of the 9 remaining: 1 block drop, 2 Sonnet
drops, 7 lead-elsewhere — and most of those are labels naming two changes where she correctly
delivers the founders' own highest-leverage one and stops.

---

## 5. Flags in the tree

| flag | default | what it does |
|---|---|---|
| `EURA_K1_FOCUSED_FIT` | **ON** (Marcus's call) | The focused fit call — gpt-4o-mini, 11 fields, third parallel arm of `run_ab`'s gather. **Nothing consumes its output.** Costs ~+1.28s p50 and $4.62/1k. |
| `EURA_K1_FIT_IN_READ` | OFF | Hands the fit rungs to THE READ. Measured: break rate unchanged, 0/58 → 0/47. |
| `EURA_K1_FIT_RUBRIC` | OFF | Closed hem list in the shipping observation contract. Measured: no gain (0.80 → 0.75), one frame worse. |
| `EURA_K3_UNSEEN_FIX_GUARD` | OFF | Drops fixes about occluded regions + the proactive ask. Ask goes 1/8 → 8/8; the guard itself is defence-in-depth (0/8 both arms). |
| `EURA_J05_MINOR_RUNG` | OFF | Phase J's. K1 and K2 runs set it **ON**; it is off in production. |
| `EURA_K2_WEIGHTING` | `baseline` | `baseline` \| `moderate` \| `aggressive`. Leave it. |

**No flag in this round has had a wave.** Every number is offline, from direct phase calls.

---

## 6. Instruments, and how to run them

All from `backend/`, with `.venv311/bin/python`.

```
probes/k1_reproducibility.py   the gate. --arms raw prod --reps 10 --fit-rubric --fit-in-read --read-blind
probes/k2_coaching.py          K2. --reps 3 --weighting baseline|moderate|aggressive
probes/k12_focused_fit_call.py the fit-call sweep. --shape single|focused --model <any>
probes/k13_blind_read.py       quality + latency for the blind topology
probes/k3_occlusion_ask.py     paired arms on the ask
probes/k4_weather_first.py     offline, scores the Aug-14 audit runs
probes/k11_critic_speak.py     paired arms on the phrase families
```

Scorers live in `harness/taste_labels/`: `k2_scorer.py` (three buckets), `read_projection.py` (the
K1 projector), `critic_speak.py`, `founder_v2.py` (the label reconciler).

**Isolation that matters** (`k1_reproducibility.py` docstring has the full list): call phases
directly, never through the controller — that bypasses `_reasoner_ab_cache` (frame-MD5, single slot,
**no TTL**) by construction. Clear `phases._floor_cache`. Count HTTP calls at the client seam, not
stage invocations — one stage can be six physical calls. Assert `prompt_version` identical across
reps; every reasoner flag is read at **import time**.

**The photo cache** (`backend/data/_verdict_photo_cache/`) is gitignored and was empty on `main`.
Repopulate from Drive via `board_mcp.drive_images` — see §8.

---

## 7. What I got wrong, and what it cost

Four of these. All were caught by looking harder at my own instrument rather than at the pipeline.

1. **The K1 projector could not read its own vocabulary.** `hem breaks` — the rubric's own spelling —
   matched no fuzzy pattern and scored `unclassified`, so the flag-on arm read as having no effect.
   Reported 0.47 → 0.50, which was an artifact. **Cost a full re-run.** The probe now stores raw
   `fit_descriptors` so the next scorer fix is a re-score.
2. **"Focus is about topic, not field count"** (board #184). Wrong — the count sweep is
   non-monotonic. It is order. §3.
3. **Signal loss 19 of 51** (board #194). Nine of the seventeen events were **my own false
   negatives** — she said *"shorts won't fly for an interview"*, *"under the bar for a client
   dinner"*, *"Not for a funeral"*, and my `occasion_mismatch` pattern knew only `too casual`,
   `wrong for` and `underdressed`. Corrected: 9 of 51, and the fix hit rate rose 0.30 → 0.39.
4. **The K2 observation-error bucket counted prescriptions as hallucinations** — *"the shoes need to
   be dress shoes"* scored as her seeing shoes that are not there, and `dress` matched the garment
   list. Read 6/11 at n=1, almost entirely correct advice. **Caught by the canary.** Seventh round,
   seventh catch.

**The generalisable lesson, and it should govern the next round: agreement cannot tell right from
wrong.** Three field-order configurations were each perfectly self-consistent at 8/8 and two were
perfectly wrong. That is also how the sighted read's 0-breaks-in-58 passed every reproducibility
check this round ran. K1's gate metric was the right question to *open* Phase K and is not
sufficient for anything after it. **Every number in this round except K2 is self-agreement.**

Also: I committed once before reading the test output and broke seven tests. Don't.

---

## 8. The label set — state and traps

`harness/taste_labels/labels_founder_v2.json`, built by `founder_v2.py` from the raw file (which is
**never edited** — it is evidence; every correction is a rule with its derivation).

**Five defects found, four of them only by looking at the photographs:**
1. **Four wrong filenames, not the three flagged.** `rename_log_2026-08-17.json` (Drive folder *Eura
   Coaching Audit*) is the authoritative resolver — a 43-file rename executed **after** the founder
   sessions. `business_office_today_s_work_outfit_47.jpg` was never flagged and is wrong. The one
   name the file *did* flag is correct.
2. **A merge onto the wrong photograph.** `m3_outerwear_winter_office_fit_31.jpg` is
   `mens_casual_winter_office_fit_31` (byte-identical, 1,178,725), not the crop-top frame. It is
   **one of the original four Phase J frames**, so the new set collides with the historical one.
3. **Two labels prescribe about a region their own photograph does not show** — family 42, committed
   by the label set. Excluded from the fix denominator.
4. **A contested row marked as a fix.** Headline moves from 14/6 to **13 fix / 6 elevation / 1
   unresolved**.
5. **Three wrong garment claims** — a praised tie that is not there; a "simple" dress that is a bold
   multicolour floral maxi; a sleeve judged on the arm raised to hold the phone.

**Visibility pre-pass:** every role recorded per frame as `visible` / `occluded` / `absent`. The
three-state distinction is load-bearing — **"no coat is being worn" is ABSENT, and prescribing a
coat there is correct**; only `occluded` excludes. A boolean version flagged two correct coat
prescriptions and that is how the error surfaced. The flag is derived *and* cross-checked against a
hand list; the build raises if they disagree.

**Footwear is occluded on 5 of the 11 frames** and is the commonest thing a fix wants to prescribe.
**Three frames hide the face** (two emoji stickers, one cropped at the neck) — any read describing
the person is inventing on those. That is for K9.

**Local mirrors are pre-rename.** On disk it is still `m3_…` and `eclectic_…`; in Drive it is
`mens_casual_…` and `womens_casual_…`. Any resolver must accept both families.

**Drive access works** via `backend/board_mcp/drive_images.py` on the production OAuth credential in
`backend/.env` — list, metadata, fetch bytes, decode, view. No MCP server needed. The claude.ai Drive
connector is a different thing and was not used.

---

## 9. THE ACTUAL NEXT WORK — board #197, conversation design

**This arrived after the round's perception work closed and it is the immediate queue.** CD's ruling:
the remaining gap is not perception or judgment, it is conversation design. Six fixes from the Phase I
Codex UX review, all downstream, none needing a new pipeline stage or model call:

1. **The accessory reflex.** Watches and chains are proposed as a generic completion move regardless
   of context, including funerals. Remove watch/chain from the generic completion heuristic; an
   accessory is proposed only when it solves an identifiable problem (scale, balance, dress-code
   signalling, deliberate expression). *Note the tension to flag before building: board #180 and the
   original action plan both list "removing the accessory completion heuristic" as REFUSED, pointing
   at the 76.1% silence finding. #197 asks for a narrower version — remove it from the GENERIC move,
   not remove the heuristic. Confirm that reading before touching it.*
2. **The doubt loop.** Doubt after approval must produce a NEW OBSERVATION, not repeated praise plus
   "what feels off". Target shape is in #197 verbatim.
3. **Closure repetition.** "Have fun tonight" up to three times; identical bereavement closers on
   turns 5 and 6. First confirmation restates the outfit briefly; subsequent ones are "you're set",
   "anytime", or nothing. *Overlaps J5's rotation work (`EURA_J5_CLOSURE_ROTATION`, still OFF) —
   check what J5 already covers before adding a second mechanism.*
4. **Low-information users.** Minimal answers ("dunno", "yeah") currently produce narrower versions
   of the same question. Reduce interaction cost and offer a default instead.
5. **Multi-occasion state tracking.** Dinner and wedding branches are not kept separate — a garment
   confirmed for one gets bound to the other. Track active occasion, confirmed garments per
   occasion, and branch completion.
6. **Interruption handling.** "ok good, that works" should close the task, not re-open the jacket
   question.

**Measurement discipline for these, from #197:** run the specific Phase I scenario that demonstrates
each problem (`doubt_dense_fit`, `monosyllabic`, `lock_repeated`, `bereavement`, `multi_occasion`,
`interrupts`) at n ≥ 3, before and after. **The measure is whether the specific interaction problem
is gone, not a blended number.**

**Explicitly out of scope for that work:** the perception pipeline, the weighting, the focused fit
call, and every Phase K flag. Upstream is done.

**Then one validation wave.** Canary first, all Phase K flags plus the conversation fixes. CD's
ruling on how it is read: **every transcript read by a human, not scored by a pattern matcher — the
scorers have been wrong twice this round and the founders are the instrument.** §7 is why.

---

## 10. What I would do next on the Phase K side, in order



1. **Test the field-order hypothesis on a second frame.** It is the round's most actionable finding
   and it rests on one photo. Cheapest open item by a distance.
2. **Run a wave.** Nothing in this round has had one. Every flag is offline-evidenced.
3. **Decide what consumes the focused fit call.** It is default ON, costs ~1.3s and $4.62/1k, and
   **nothing reads its output.** Either wire a consumer or turn it off — an inert paid call is the
   worst of both.
4. **K2 at higher n, and a second scorer pass.** 0.39 on 33 turns is the round's only ground-truth
   number and its confidence interval is wide.
5. **Do not** re-propose: the weighting rebalance, the blind read, the fit-rubric in the shipping
   contract, or fit-data-into-THE-READ. All four are measured and all four failed.

**Still open from the original plan and untouched:** K5 (`necessity`), K6 (`highest_leverage_change`
— dead for the round by K1's result), K7 (mismatch directness), K8 (product data at retrieval), K9
(multi-person frames), K10 (J5 closure, J7 fork fix).

**A second founder scoring pass is worth more than any of it.** §8 defect 2 is the argument: one
filename review did not catch that two labels were attached to the wrong photograph, and three
garment claims are wrong in the founders' own text.
