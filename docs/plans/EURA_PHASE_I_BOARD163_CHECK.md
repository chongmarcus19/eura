# Board #163's check, run before S1 — and it comes back clean

**Asked:** on the wave's `format_only_changes` runs and every `no_change_across_frames` hit,
read the fork state per turn. If those turns show `not_ready` or a legacy-rating fallback,
S3's observation scaffold and part of S1 are aimed at the wrong mechanism and the round's
sequencing changes.

**Result: they do not. The fork was taken, the read was fresh, and she still said "Nothing."**

## The data

Five `format_only_changes` runs, 15 photo turns, every one of them:

| field | value, all 15 turns |
|---|---|
| `verdict_active` | `True` |
| `verdict_disposition` | `yes` |
| verdict present on the turn | `True` |
| `reasoner_error` | empty |
| `prompt_has_opinion_hold` | `False` |
| `user_msg_has_lead_rule` | `True` |

And the frame hashes are **three distinct values** cycling turn 1 → 2 → 3 across every run
(`f1c7e6f7…`, `7320b30c…`, `a5f8344a…`), so she was handed a fresh, correct, delivered read of
each of three visibly different outfits. Reasoner wall-clock 6.2–17.5s, all completing.

What she said on those turns:

> *"Nothing."* / *"Nothing. Leave it exactly as it is."* / *"Nothing to change here either."*
> *"Nothing. You're good to go."* / *"Nothing. This one's done."*
> *"Nothing. This is clean. Leave it exactly as it is."*

## What it retires, and what it does not

**Retired for the harness population:** the hypothesis that `format_only_changes` is defect 1
wearing a taste costume. There is no `not_ready` branch here, no legacy-rating fallback, and no
unvoiced verdict. S3's scaffold and S1 stay aimed where they are, and the round's sequencing
does not change. A clean result was worth the same as a hit and it cost one pass over the
archive, exactly as #163 said.

**Not retired:** defect 1 itself. Wahab's session is a real production failure with real log
timestamps, and the check says only that it is not the mechanism behind *this* wave symptom.
The 8-second reasoner against a gate evaluated at 2 seconds is still a live defect on the text
door and, per #163's standing note, worse on the voice door where Hume is holding the turn.
It is Marcus's lane and the diagnosis stands untouched.

**Sharpened, in fact.** The harness runs the fork path with a ready verdict and produces
"Nothing" three times against three different frames. Whatever is wrong is downstream of
delivery. That is a cleaner statement of the S1/S3 problem than the round had before, because
it removes the one alternative explanation that would have made both items misaimed.

## Method

`run.json` `turns[].reasoned` carries `verdict_active`, `verdict_disposition` and
`verdict_frame_hash` per turn; `verdict_photo` identifies photo turns; `reasoner_ms` and
`reasoner_error` carry the prewarm outcome. No log grep was needed — the harness artifact
already records the three things #163 asked for. Scored over the re-scored archive, per the
round's rule that no baseline reads a stored scorecard field.
