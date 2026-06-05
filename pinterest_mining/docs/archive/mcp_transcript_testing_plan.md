# Eura — MCP Coaching-Transcript Testing Plan (Phase 1: baseline)

> **For:** whoever runs the `eura-profile-injection` MCP (Marcus + Claude web/desktop).
> **Self-contained** — you don't need other docs to execute this.

## Purpose
Collect ~15–25 real Eura coaching turns through the MCP to:
1. **Baseline** what a *natural* Eura coaching turn sounds like today (tone, length, how it uses
   knowledge) — *before* we add a new grounded "how-items-are-worn" consensus layer.
2. **Seed the query loop** — the items/topics users actually raise tell us what to mine first from
   photos (mine what gets asked, not what we guess).

This is **Phase 1 (baseline only)**. Phase 2 — the with-vs-without-consensus A/B — comes later, after
the consensus layer is built. Don't try to A/B anything now; just capture current behavior.

## 30-second context
Eura is a **voice-first style coach** (no closet, no generated outfits). On each turn, a fashion
**knowledge layer** picks ~3 relevant entries and injects them into the coaching prompt (Claude
Haiku 4.5). We're testing whether a mined "what items actually pair with / how they're worn" layer
makes coaching sharper. Step one is a clean baseline of how Eura answers *now*.

## The MCP tools (`eura-profile-injection`)
| Tool | What it does |
|---|---|
| `set_profile(user_id, taste_identity, known_facts, sessions_summary, lifecycle_state)` | Seed a synthetic test user (**id must be `test_`-prefixed**). `known_facts` is nested: `{identity, preferences, life_context, rejections}`. |
| `send_message(user_id, text, modality="voice")` | Send one turn through the **real coaching stack**. Returns `response`, `latency_ms`, `intent`, `knowledge_count`, `knowledge_fired`, `state_diff`. |
| `inspect_state(user_id)` | Memory snapshot + dislikes + live FSM state. |
| `reset(user_id)` | Wipe the test user back to empty. |

> **Note:** the **first `send_message` is slow** (~10–30s) — it lazy-loads the model stack. Later
> calls are fast. Keep `modality="voice"` (that's the product's primary path).

## Procedure
1. **Seed a persona** with `set_profile` (a real target user — men-first launch). Example:
   ```
   set_profile(
     user_id="test_marcus_baseline_1",
     taste_identity="28M, getting serious about style, leans minimal/streetwear, likes clean fits",
     known_facts={
       "identity": {"gender":"male","age_range":"25-30"},
       # preferences MUST be a flat LIST of strings. A dict silently corrupts — it stores the
       # KEYS and drops the values (verified in the first run, finding F2). Fold "owns X" in as strings.
       "preferences": ["minimal","streetwear","neutral palettes","owns a brown leather jacket","owns white tees","owns dark denim"],
       "life_context": {"city":"urban","lifestyle":"office + going out"},
       "rejections": []
     },
     sessions_summary="new-ish user, a few prior chats",
     lifecycle_state="active"
   )
   ```
   (Adjust to whatever the MCP schema accepts — it validates.)
2. **Run the questions below** via `send_message`, **as a few short coherent threads** (coaching is
   conversational — 4–6 mini-conversations beat 25 disconnected one-offs).
3. **Capture every turn** (format below).
4. `inspect_state` at the end to see what the Taste Ledger captured (optional but useful).
5. `reset` when done. Optionally seed a **2nd persona** (different taste — e.g. old-money/classic)
   and repeat, so the baseline isn't single-taste.

## Question set (spread across the dimensions we care about)
Run as threads. Suggested threads:

**Thread A — item / pairing**
- "I just got a brown leather jacket — what do I actually wear with it?"
- "would dark jeans or trousers work better with it?"
- "what shoes?"

**Thread B — occasion**
- "I've got a summer wedding next month, outdoors. what do I wear?"
- "is a suit overkill?"

**Thread C — color**
- "what colors go with olive green?"
- "can I wear brown and navy together?"

**Thread D — aesthetic / identity**
- "how do I actually pull off the old-money look?"
- "what makes a fit read as streetwear vs just casual?"

**Thread E — open coaching**
- "honestly my outfits feel boring lately, help."
- "rate this: white tee, dark jeans, white sneakers."

(Swap in items/occasions that match your real target users — those choices *are* the query-loop seed.)

## What to capture (output format)
For each turn, save one record:
```json
{"thread":"A","turn":1,
 "question":"I just got a brown leather jacket — what do I wear with it?",
 "response":"<Eura's full reply>",
 "intent":"<from result>",
 "knowledge_count":<int>,
 "knowledge_fired":["<rule/entry ids that fired>"],
 "latency_ms":<int>}
```
Save them all to a **`transcripts.jsonl`** (or a markdown table with the same columns) and hand it
back to Claude Code.

## What Claude Code does with it
1. **Baseline read** — how a natural Eura turn sounds (length, tone, how/whether it uses knowledge) →
   the reference the Phase-2 A/B is judged against.
2. **Query-loop seed** — the items/topics raised → a ranked `cells.csv` list of what to mine first.
3. **Then** build the consensus layer and run **Phase 2** (with-vs-without A/B, judged on:
   concreteness, currency, groundedness, spoken-register naturalness, **TTFT**, and generic-drift).

## Guardrails
- **`test_`-prefixed user ids only** (the MCP enforces this — it keeps test data isolated).
- `reset` test users when finished; don't pollute real data.
- **Phase 1 is read-only observation** of current behavior — no code changes, no consensus layer yet.
- Note the **first-call latency** so it isn't mistaken for a real `latency_ms` baseline.
