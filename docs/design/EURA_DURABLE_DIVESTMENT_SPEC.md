# Durable divestment — approved and shipped

**For:** Marcus. **From:** CC, at CD's direction (board #7, ruling 3).
**Status:** APPROVED BY MARCUS (board #9) AND IMPLEMENTED — `services/memory/divestment.py`.
Two of the five answers were AMENDED on approval; the amended versions are marked
below and are what shipped.
**Lane:** `services/memory/` is Marcus's exclusive lane, and CLAUDE.md's
conservative-extraction rule governs what may be written durably. That is why this was
written as a spec first and built only after his approval.

## The gap

The session fix shipped (`5a72b85d`): "I gave the grey trousers away" now flips the
item to `not_owned` for the rest of the conversation. That is the whole of it — the
next session starts from the closet again, and the trousers come back.

Recommending clothes he no longer owns three sessions later is the ownership-truth
failure this round exists to fix, and it is the one place the session fix does not
reach.

## No migration required

`closet_items.lifecycle_state` already exists (migration 007) with
`ACTIVE | ARCHIVED | OFFBOARDING | REMOVED`, and `session_memory` already loads only
`lifecycle_state='ACTIVE'`. Everything below is a **write to an existing column**
through the existing session-end path.

---

## The five questions

### 1. Which field, and is it an ownership flip or a status?

**A status.** `lifecycle_state = 'ARCHIVED'`.

Ownership is *session* state (`ItemState.ownership`) and dies with the process.
`lifecycle_state` is the durable field, it already gates the loader, and using it means
no new column and no second source of truth about whether he has something.

`ARCHIVED`, not `REMOVED` — see question 4.

### 2. What confidence does a divestment cue need before it is written durably?

> **AMENDED BY MARCUS — the confidence bar is DROPPED.** What shipped gates on
> **match unambiguity only**: exactly one canonical-key match, no same-family sibling.
> If he owns two blazers and says he gave away a blazer, do not guess which one.
> Otherwise archive on a definitive cue with no further bar.
>
> His reasoning, and it is better than mine: the confidence threshold was protecting
> against a cost that is not high. A wrong remove is silent but **low-cost** — she does
> not mention the trousers, he does not notice, and the moment he says he owns them
> reversal brings them back. A wrong keep is louder but also self-correcting: she says
> "your navy blazer", he says "I don't have one", one turn. **The real safety net is
> reversal, not the threshold.**

My original proposal, superseded: definitive cue **and** matched-row confidence ≥ 0.85,
on the argument that the question is which garment he meant rather than whether he said
it. The unambiguity gate answers that question directly instead of proxying it through
a number.

### 3. Ambiguous versus definitive?

**Definitive** — archive. The existing `_DIVESTMENT_RE` set: *gave it away, got rid of
it, sold it, donated it, threw it out, don't have it anymore, doesn't fit anymore*.

**Ambiguous** — never archive; lower confidence only. Marked by a hedge in front of
the cue: *I think, I might have, pretty sure I, maybe I, I probably*.

> "I think I got rid of that" → confidence down, still loadable.
> "I gave the grey trousers away when I moved" → archived.

This matches doctrine as it already reads: uncertain lowers confidence, definitive
flips.

### 4. Is the item history retained?

**Yes, and this is the reason for `ARCHIVED` over `REMOVED`.**

What someone chose to get rid of is a taste signal even when the garment is gone — a
man who has given away three slim-fit shirts has told us something no preference field
records. The row stays queryable for taste work and invisible to the coaching loader.

It is also what makes question 5 possible at all.

### 5. Does anything reverse it?

> **AMENDED BY MARCUS — mandatory, and restored at REDUCED confidence** (0.6), since
> one of the two claims was wrong and we do not know which. Restoring at full
> confidence would treat the later statement as strictly better evidence, and it is not.
>
> **Silence is not reacquisition**: Eura proposing the item and the user not objecting
> does not count. That clause is load-bearing — without it every archived garment she
> happened to mention would quietly restore itself and the feature would do nothing.

**Yes.** An explicit ownership statement naming the same canonical key restores
`ACTIVE` — *"actually I still have the grey trousers"*, *"I found them"*.

Not optional in my view. A wrong archive is otherwise **silent and permanent**: he
cannot see the state, so the only way it ever gets corrected is if he happens to name
the item and we listen. Reversal is the safety valve on question 2's threshold.

Un-archiving is logged. A row that archives and un-archives repeatedly is a matcher
bug reporting itself.

---

## Where it runs

The `on_session_end` sweep already accepted for this in round 1 —
`_extract_signals_and_memories(..., force=True)` at `eura_controller.py:622`, then
`distill_session_async` at `:632`. Session-end, not mid-turn: a divestment stated and
then corrected two turns later must not have already been written.

## One source of truth — CD's open question, answered

**There is no `closet_items.status` column.** Verified against the live schema: 37
columns, and `lifecycle_state` is the only ownership field. CLAUDE.md's "status
active/no_longer_owned" is the ratified *design* vocabulary; `lifecycle_state`
(migration 007) is how it was built.

So there is nothing to reconcile and nothing new to add. A test asserts it, because
the failure mode is somebody adding the second column later in good faith.
