# J0 — the measurement spine, and what the 57.1% is actually made of

**No flag.** J0 is instrumentation and test repair; it changes no production behaviour.

---

## 1. THE FINDING THAT SHOULD BE READ BEFORE THE ROUND'S HEADLINE NUMBER IS QUOTED AGAIN

The round's single number is *"the founder label match rate moves off 57.1%."* Broken down by
frame and by label modality, that baseline is not what it looks like:

| frame | modality | match | partial | miss | n |
|---|---|---|---|---|---|
| `does_this_combination_work_09` | optional | 12 | 3 | 0 | 15 |
| `winter_office_fit_31` | optional | 11 | 3 | 0 | 14 |
| `fit_issue_after_work_47` | optional | 9 | 6 | 0 | 15 |
| **`office_look_18`** | **fix** | **0** | **8** | **4** | **12** |
| | | **32** | **20** | **4** | **56** |

**`office_look_18` is the only fix-modality frame in the set. It carries every one of the four
misses and none of the thirty-two matches.**

So 57.1% is 32/56, and **all 32 come from frames whose label says the outfit is already good and
an accessory would elevate it.** On the single frame whose label names a real garment defect —
*"Get pants that fit the user better length wise and one with a smaller waist"* — she has **never
once matched**, across 12 hand-scored turns.

That is not a criticism of the label set; four frames scored by one person is what exists. It is a
statement about what the round's headline can support. **"Move 57.1%" is a request to improve
agreement on frames where the correct answer is largely praise.** The number that measures taste
*diagnosis* is 0 of 12, it has never moved, and it is on one frame.

It also corroborates [J0.5](EURA_PHASE_J_J05_BREAKS_CHANNEL.md) from a completely independent
direction. J0.5 found the pipeline cannot produce a fit break on these frames; the hand rows say
the founder has never scored a match on the one frame where a fit break is the answer. Two
instruments, built for different questions, agreeing.

## 2. The scoring policy, and why there are three numbers

No human is in the loop, so **not one new turn can join the hand-scored 56**. Every Phase J turn
must be scored by an instrument or not at all — which puts the action plan's ruling 4 ("do not
publish a classifier rate") in direct conflict with its own headline. Resolved by publishing three
numbers and gating on the two that carry their own validity.

| | what | role |
|---|---|---|
| **N1 `hand_56`** | 32/56 = 0.571, frozen | historical anchor only. Never recomputed, never added to. |
| **N2 `classifier_match`** | `classify.py`, agreement 0.679 | **paired delta between arms only**, never an absolute. |
| **N3 `signed_label_topic_recall`** | new, `taste_labels/topic_recall.py` | the salience diagnostic. |

**N2 is delta-only** because its disagreement is 11 of 20 `partial` rows read as `match` — biased
upward on exactly the number the round wants to move. Collapsing the scale does not rescue it:
`miss` vs not-miss agrees at 53/56 = 0.946 but the baseline is 4/56 so there is no headroom;
`match` vs not agrees at 41/56 = 0.732 with the inflation intact.

## 3. N3 — what it is, and the limitation that must travel with it

> On a frame whose label names a specific thing to change, did she name **that thing**, and did
> she name it as a **problem** rather than as a **strength**?

**Signed.** `doubt_dense_fit` on `office_look_18` calls the trousers *"the best thing in the
fit"* — the labelled defect named as the strength, three reps running. Unsigned recall scores that
1.0. A hit requires the topic named **and not in praise polarity**, clause-scoped (Phase I's mood
guards were clause-level judgements applied at sentence scope and shipped the defect twice with
every counter green).

**Per-topic, primary-topic headline.** Frames 31 and 47 both carry `accessory` as a non-primary
topic. Under any-topic scoring J4's accessory work would move the headline on three of four frames
and the round would count one gain twice.

### The baseline, n=321 archived turns

| frame | modality | primary topic | hit rate |
|---|---|---|---|
| `does_this_combination_work_09` | optional | accessory | 11/74 = **0.149** |
| `office_look_18` | **fix** | pant_fit | 3/97 = **0.031** |
| `winter_office_fit_31` | optional | pant_fit | 6/130 = **0.046** |
| `fit_issue_after_work_47` | optional | pant_fit | 0/20 = **0.0** |

Per topic across all frames: `pant_fit` 9 hit / 11 **praised** / 227 silent · `pant_length` 0 hit
/ 10 praised / 87 silent · `accessory` 58 / 3 / 163 · `waist_fit` 27 / 9 / 61 · `shoe_colour`
2 / 0 / 18 · `underlayer_swap` **0 / 0 / 130**.

`pant_length` is **0 hits and 10 praises** archive-wide. `underlayer_swap` is 130 silent and never
named once.

### Its agreement against the 56 — published, per the measurement policy

```
match -> hit      3      miss -> no_hit    4
match -> no_hit  29      partial -> hit    1
                         partial -> no_hit 19
```

- **`hit_on_a_hand_miss` = 0.** N3 does **not** inflate in the direction N2 was demoted for.
- **`silent_on_a_hand_match` = 29.** It under-reads badly against Marcus's mark.

**So N3 is a salience diagnostic and NOT a proxy for the founder match rate.** The disagreement is
almost entirely the optional frames, where agreeing the outfit is strong is a legitimate match
that names no topic at all. `report()` refuses to be quoted without this: it returns
`read_this_before_quoting_a_number` alongside every rate, and modality rides with every frame so
the two cannot be averaged together.

**Both error directions are published**, per the review: the false-positive pins are
parametrised in `test_topic_recall.py` and two real false positives were caught by them while this
was being built — `"the jacket breaks up all that navy"` firing `pant_length` on the bare verb
(the same shape as the `"hat"` read out of `"pants tHAT fit"`), and a trouser noun with no fit
word scoring a hit.

## 4. J0.2 — the 420 assertion

`test_the_labelled_set_is_the_420_the_readme_names` hard-coded **420**. The archive was **432** at
board #178 and is **436** now: three values, red at two of them, and Phase J's wave moves it again.

A fourth constant would be stale before the round ends, and `> 0` throws away what the assertion
was protecting — *"if the archive stops summing to that, every number computed off this set moved
and nobody was told."* So `population.json` records the run dirs and their per-frame counts, and
the test asserts every **recorded** run still carries its **recorded** count, reporting growth
rather than failing on it. Re-stamped by hand via `population.py --write`; a snapshot that
refreshed itself on every test run would assert nothing.

## 5. What this does not prove

- **Four frames, one labeller, and functionally one topic.** Three of the four labels name pant
  fit and three name jewelry. This is not four independent taste judgments.
- **93.6% `rugged_casual`**, with `old_money`, `workwear`, `smoke_jordan` and `streetwear` holding
  zero turns on any labelled frame. No cross-persona claim is available from any number here.
- **N3 cannot separate "she did not notice" from "she noticed and chose not to prescribe."**
- **The modality split is computed by `label_is_optional`**, a two-regex read of Marcus's free
  text. It is the same rule that moved `classify.py` from 0.571 to 0.679, so it is load-bearing in
  two places now — but it is still a regex over prose, and the 3/1 optional/fix split is its
  output, not the founder's stated intent.
