# Cluster R, Commit A — prediction written BEFORE the code (#372 protocol)

Spec: board #377 §3, re-approved #505, ordered #520.
> COMMIT A, ADDITIVE ONLY. B emits the mechanical why. C emits the taste why and the branch
> decision. NO prompt site changes. Zero expected behaviour change — the render receives context it
> ignores. Verifiable on its own: the fields appear in verdict_artifacts, the render output is
> unchanged. If output DOES change, something is reading the new fields that should not be.

## What is being added

THE READ (`verdict_block`)
- `mechanical_why: str` — ONE clause naming the PHYSICAL mechanism behind the read. Taste-blind.
  This is what `reasoning_moments` currently tells the model to invent: *"texture weight against the
  twill is what makes it look deliberate."*

THE TASTE (`fit_block`)
- `taste_why: str` — ONE clause: why the recommended direction suits THIS person over the
  alternative. What `disagreement_register` and `_OPINION_HOLD_22` currently invent.
- `register: "direct" | "steer" | "agree"` — the branch decision (#377 §2).

Branch semantics, and the reason all three must exist:
- `direct` — THE READ's `occasion_floor` resolved `fail`. Taste-blind, THE READ owns it, fires
  regardless of taste.
- `steer` — floor passes AND THE TASTE finds a divergence worth steering on.
- `agree` — floor passes AND there is no divergence. **This branch is the point.** #377: *"A
  two-branch rule teaches her to always have an objection."* If `agree` is never emitted, the
  commit has failed even with both prose fields populated.

## Predictions — each falsifiable, each with the observation that would kill it

**P1 — Zero render delta.** The rendered coaching prompt is byte-identical before and after, for the
same artifact. *Killed by:* any diff in the rendered prompt string.

**P2 — Zero coaching-output delta.** Nothing reads the new fields, so the spoken/text answer for a
held verdict is unchanged. *Killed by:* a changed answer on a fixed artifact — which per #377 means
something is reading the fields that should not be, and that is the finding this commit exists to
expose.

**P3 — The fields populate on a real run.** `mechanical_why` and `taste_why` come back non-empty and
are ONE clause, not a paragraph. *Killed by:* empty strings, or prose over ~200 chars.

**P4 — `mechanical_why` stays taste-blind.** No reference to the wearer, his lane, or his
preferences — THE READ never sees taste. *Killed by:* any second-person or identity language in it.

**P5 — `register` is not constant.** Across a spread of outfits it takes more than one value, and
`agree` appears at least once. *Killed by:* every outfit returning `steer` — the nitpicking failure
#377 named, and the most likely way this commit goes wrong.

**P6 — The floor override holds.** When `occasion_floor.resolved == "fail"`, `register` is `direct`
regardless of what THE TASTE emitted. #377 assigns branch 1 to THE READ, so a model-emitted branch
must not be able to overrule it. *Killed by:* a `fail` floor with a non-`direct` register surviving
the join.

## What I expect to go wrong

`agree` under-firing (P5). The model is being asked, inside a prompt about fixes and divergences,
whether it has nothing to say. Every incentive in the surrounding context pushes toward finding
something. If P5 fails, the fix is prompt-side in Commit A — not a reason to proceed to Commit B,
because stripping the improvised reasons while `agree` is unreachable would make her incapable of
plain agreement.

Second most likely: `mechanical_why` duplicating `whats_carrying_it`. They are adjacent — one is the
strongest element, the other is the mechanism. If they come back identical the field earns nothing
and should be reconsidered rather than shipped as filler.

---

# RESULTS (run 2, n=6, `cluster_r_a_probe_run2.json`)

| | verdict |
|---|---|
| P1 zero render delta | PASS — no coaching site touched; enforced by test |
| P2 zero output delta | PASS — grep test proves nothing consumes the fields |
| P3 fields populate | PASS — 6/6 both |
| P3 one clause | NEAR — 19–36 words (was 370–490 CHARS in run 1). 2 of 12 rows over the 30-word bound by 1–6 words |
| P4 taste-blind | PASS — `mechanical_why` is pure garment mechanics in all 6 |
| P5 register varies | PASS — {direct, steer, agree} all observed |
| P5 `agree` reachable | PASS — 3 of 5 free-choice rows |
| P6 floor override | PASS — and prose now matches the branch |

## Run 1 was underpowered and I drew a conclusion it could not support

Two of three run-1 outfits FAILED the occasion floor, which the join FORCES to `direct`. So exactly
one row exercised the taste layer's free choice, and I reported "agree unreachable" off n=1 — that
measured my own override, not her judgement. Run 2 separates free-choice rows from floor-forced ones
and the probe now refuses to score P5 when every row was forced.

## Two defects run 1 found, both fixed before run 2

1. **THE TASTE could not see the floor.** It only received `occasion_read` (descriptive), never
   `occasion_floor` (the pass/fail gate). So on floor violations it wrote steer-voiced prose — *"the
   outfit is not broken, so the steer is forward-looking"* — while the join forced `register=direct`.
   Branch and prose disagreed. The floor is now in the digest, so C reaches `direct` itself and the
   override is a backstop rather than the sole mechanism. Verified: run 2's floor-fail row reads
   direct in both.
2. **Paragraphs, not clauses.** `VERDICT_SYSTEM` hard rule 5 says "There is NO WORD CAP", which
   fought the "ONE clause" instruction. Both fields now carry an explicit 30-word bound named as an
   exception to that rule.

## OPEN QUESTION — the steer trigger may be wrong relative to #377

`register` correlated **1:1 with break presence** across all 6 rows: breaks>0 → `steer`, breaks==0 +
floor pass → `agree`. But #377 §2 defines branch 2 as *"floor passes AND C finds a TASTE DIVERGENCE
worth steering on"* — and a taste divergence is NOT a garment break.

Two `agree` rows named a lane divergence in their own prose and still chose `agree`:
- `black_tank` / the gym — *"on-brand for the gym, NOT FOR YOU — but that is fine"*
- `80s_fit` / a night out — *"a register this far from his usual"* (a multicolour 80s leather jacket
  against an old-money lane)

Either C correctly judged those "not worth steering on" (spec-legal, and the restraint is arguably
right), or it is anchoring on breaks and the taste-divergence trigger is inert. **n=6 cannot separate
these.** This is the first thing to check on the x-ray sweep, and it matters before commit B: if
`steer` is really break-driven, then stripping `disagreement_register` hands the steer branch a
trigger that never fires on pure taste grounds.

---

# RULING — Marcus, board #522: the open question is closed, reading (a)

> The user should be able to wear whatever they want even if it goes outside their style recognized
> by Eura. Eura can comment that it is a departure from their norm but she should NEVER redirect
> someone away from what they chose just because it does not match their profile.
>
> ACKNOWLEDGE the departure. COACH the execution. NEVER steer someone back to their lane.

**The 1:1 break/steer correlation is CORRECT PRODUCT BEHAVIOUR, not the inert-trigger bug I feared.**
Reading (a) was right: she judged those divergences not worth steering on, and that restraint is the
product.

`steer` is for **execution problems inside the outfit he chose** — proportions fighting, a colour not
landing. `agree` covers an off-lane outfit that executes, and the departure is acknowledged through
`recognition`, which already existed in the schema for exactly this: *"this is different for you and
it is working."* Taste tells Eura HOW to coach, not WHETHER the choice is allowed.

## This made a live defect in commit A, fixed before merge

The ruling SUPERSEDES #377 §2's wording of branch 2 ("C finds a taste divergence worth steering on"),
and my prompt had encoded that wording literally: *"steer — the floor is fine, but it diverges from
his lane in a way worth steering on."* That is the prohibited behaviour, stated as an instruction. It
did not fire in the n=6 probe because she anchored on breaks — but the instruction was live and could
have. Corrected in the prompt and the schema comment, and pinned by a test that fails if the old
wording returns.

Worth noting the near-miss: the probe's clean 1:1 correlation looked like evidence the trigger was
inert. It was actually evidence she was ignoring a bad instruction. Same observation, opposite
diagnosis, and only the founder ruling separated them.
