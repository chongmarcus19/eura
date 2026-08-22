# I3 — Photo-turn routing: evidence and a table to ratify

**Status:** proposal, nothing implemented. Written for the design session the iteration spec requires before any code touches `intent_classifier.py`, `rating_handlers.py`, `selection_handlers.py` or `eura_coaching_system.py`.

**Date:** 2026-08-21 · **For:** Wahab + Marcus · **Author:** CC

---

## The spec's framing is wrong in two ways, and the real defect is smaller

The iteration spec says of I3: *"This is not built at all"* and *"There is no `camera_present` signal in the classification context."* Both are inaccurate against current main, and the correction shrinks the work.

**1. The camera signal exists.** `classify_intent` takes `camera_active` ([intent_classifier.py:464, 592](../backend/controller/intent_classifier.py#L464)) and uses it — when the camera is on, the prompt is given a LIVE COACHING CONTEXT block that says in as many words: *"Camera is ON — Eura can see the user RIGHT NOW wearing their actual outfit"* ([intent_classifier.py:741-752](../backend/controller/intent_classifier.py#L741)).

**2. Photo turns are already routed into the rating flow.** `suggest_improvements` is in `_RATING_FLOW_INTENTS` ([mira_controller.py:120](../backend/controller/mira_controller.py#L120)), and the classifier's own prompt defines that intent as *"styling tips or feedback on their OWN outfit from a photo"* ([intent_classifier.py:770](../backend/controller/intent_classifier.py#L770)). The reasoner runs. A verdict is produced.

**The actual defect is that two constants disagree about the same concept:**

| Constant | File | Contents |
|---|---|---|
| `_RATING_FLOW_INTENTS` | `controller/mira_controller.py:120` | `rate_outfit`, `analyze_outfit`, **`suggest_improvements`**, `coaching_read` |
| `_READ_DELIVERY_INTENTS` | `prompts/eura_coaching_system.py:1230` | `rate_outfit`, `analyze_outfit` |

The controller runs the rating flow for `suggest_improvements`; the coaching prompt gate refuses to deliver the verdict it produced. **We pay for the read and throw it away.**

## This is one root cause under both parked findings

**F-022** (`verdict_active` False on every turn) — the live review run classified all six turns as `suggest_improvements` / `check_compatibility` / `general_chat`. `is_read_delivery` fails at the intent check and never reaches the frame-hash comparison. The plumbing was never the problem; the gate is simply narrower than the flow.

**F-021** (a clean `yes` serves *"I'm having a temporary hiccup"*) — same path, one step later. `_fork_improvement_answer` reads the fork's top fix; a clean `yes` carries none, so `handed` is empty and it returns `None` **by design** ([selection_handlers.py:61-63](../backend/controller/handlers/selection_handlers.py#L61)). Control falls through to the prod-scorer path, which has nothing to say about an outfit with no faults, and errors.

So: her **best** outcome is the one with no answer written for it.

## The table to ratify

Keyed on what we actually know at routing time. Note the first column is **not** `camera_active` — see Q1.

| Read of *this* photo | Intent | Occasion | Route |
|---|---|---|---|
| yes | `rate_outfit`, `analyze_outfit`, `suggest_improvements` | known | Deliver the verdict. One fix, or an elevation if clean. |
| yes | same | unknown | Probe for occasion first (existing Case-A gate), then deliver. |
| yes | `fashion_question`, `find_complementary` | any | Answer from taste identity. **No occasion probe.** |
| yes | `shop_for_item` | any | **B1, missing.** Name the item from OBSERVATION, route to brands. Never claim blindness. |
| no | any | any | Unchanged — today's behaviour is correct without a read. |

## Three questions, with a recommendation each

**Q1 — is `camera_present` a classifier input or a post-classification router?**
Recommend **post-classification router**, keyed on `verdict_present && verdict_frame_hash == current_frame_hash` — not on `camera_active`. `camera_active` is FSM Camera Mode ([mira_controller.py:381](../backend/controller/mira_controller.py#L381)); it says the sheet is open, not that we hold a read of the photo in hand. Routing on it would deliver a verdict for the *previous* outfit, which is the failure the frame-hash guard already exists to prevent. Classification stays as it is.

**Q2 — "where do I get this henley?" pointing at his own photo: name it, or evaluate first?**
Recommend **answer the question asked**, naming the garment from OBSERVATION so it cannot read as blindness. Evaluating first is the deflection users hate, and B1's whole complaint is that she claimed not to see something her own pipeline had already read.

**Q3 — ambiguous "what do you think?" with a photo: evaluative or taste?**
Recommend **evaluative**. It is the product's core loop, and the unknown-occasion case is already handled one row up by the probe rather than by guessing a strict reading.

## Suggested order, smallest first

1. **Reconcile the two sets** — admit `suggest_improvements` to `_READ_DELIVERY_INTENTS`, still gated on verdict-present and frame-match. Closes F-022. One constant; the guards around it are unchanged.
2. **Give a clean `yes` an answer.** Closes F-021. Note this is **the same branch I2 wants for elevation delivery** — "no fixes to hand" and "the outfit is working, lift it" are the same state. Fixing the hiccup by serving an elevation resolves both items at one site, and it is the one place in the pipeline where a `yes` currently owes the user something and has nothing.
3. **B1 sourcing branch** — genuinely new work, and the only part of I3 that is.

Steps 1 and 2 are bounded edits to files on the do-not-modify list and want a surgical commit each, measured on the frozen fixture. Step 3 is a new branch in the router and can follow.

## What this changes about the spec

I3 was scoped as "design a routing table and build intent routing from scratch." Two thirds of it already exists and is mis-wired rather than missing. The remaining new build is the sourcing branch. **I2's elevation delivery and F-021 should be treated as one item, not two.**
