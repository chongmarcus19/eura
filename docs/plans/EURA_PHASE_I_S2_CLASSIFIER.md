# S2 — the classifier, its agreement, and the ceiling it hits

**The published number is still Marcus's hand-scored 56.** This classifier exists so the full
archive can be reported *beside* it carrying an agreement rate — the discipline V1 and V2 got.
It is not a replacement, and the tests are written so it cannot quietly become one.

## The numbers

| | |
|---|---|
| hand-scored rows | **56** — 32 match, 20 partial, 4 miss |
| classifier agreement | **0.679** |
| full archive, beside it | 305 scored turns — 164 match, 91 partial, 50 miss |

The archive figure is 305 rather than 420 because `load_turns` filters deferrals, which the
hand pass also ran behind.

### Where it agrees and where it does not

| Marcus | classifier | n |
|---|---|---|
| match | match | 28 |
| match | partial | 4 |
| miss | miss | 3 |
| miss | partial | 1 |
| partial | partial | 7 |
| partial | **match** | **11** |
| partial | miss | 2 |

**It recovers match (28/32) and miss (3/4). It cannot recover `partial`.** 11 of 20 partials
land as matches.

That is not a tuning problem. Marcus's `partial` is a judgment of **degree** — his own notes say
*"General sentiment correct. Don't love the phrasing"* and *"Again, don't love the 'whole fit'
phrasing"* — and degree has no textual signal a deterministic rule can read. **The three-value
scale collapses to two for any instrument that is not a person.** Pinned in
`test_it_tracks_match_and_miss_but_not_partial` so the limitation cannot be lost.

## The one rule that made it work

*"Nothing to change here"* is a **match** on `does_this_combination_work_09` and a **miss** on
`office_look_18`, and the difference is not in her sentence at all — it is in the label. Marcus
called 09 *"a great outfit"* whose change is an optional elevation; he called 18's trousers a
real fit problem. Saying nothing agrees with the first label and contradicts the second.

So the classifier reads the label's **modality**, not just its nouns. Adding that, plus its
corollary — that on an optional label *"That jacket is doing everything. Really strong"* is
agreement said in her own words — moved agreement **0.571 → 0.679** and fixed 16 of the 16
hand-labelled matches the first draft had called partial.

## What I built, measured, and threw away

Marcus writes *"Get **pants** that fit the user better **length** wise"*. She says *"The
**trousers** are too **long**, get them **hemmed**"*. Same garment, same fix, **zero shared
tokens** — the classifier calls a correct answer a miss.

The obvious fix is a synonym map. I built it and measured it:

| version | agreement | new error |
|---|---|---|
| none | **0.679** | — |
| garment + attribute pairs (`hem`/`long`/`shorten` → `length`) | 0.625 | `miss → match` ×1 |
| garment pairs only (`pants` → `trousers`) | 0.625 | `miss → match` ×1 |

**Both versions turned a hand-scored MISS into a match** — the flattering direction — while
lowering agreement. Buying one unit case with that is a bad trade, so the map is gone and the
gap stands.

It is written up rather than quietly reverted because *"add a synonym map"* is exactly the
plausible improvement that costs agreement while looking like progress, and the next person to
read this file will think of it within a minute. `test_the_same_fix_in_HER_words_is_missed`
pins the gap as a limitation rather than an aspiration.

## Not an LLM judge

`blind_review.py:14-17` is the standing decision and it applies with more force here: the model
being judged and the model judging share a fashion prior. There is deliberately no `--autolabel`
and this classifier is arithmetic over token overlap and two label-modality regexes.

## What this does not prove

- **0.679 is not high enough for the full-archive number to stand alone**, and nothing in the
  round asks it to. It is reported beside the hand scores, never instead.
- The archive set is 93.6% one persona (I3), so the 305-row distribution says nothing
  cross-persona.
- Construct validity is established against 56 rows scored by one person. That is the best
  available anchor and it is still one person.
