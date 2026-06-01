# Eura Profile Injection MCP — Spec & Guideline

*Pre-implementation. Owner: Wahab. Coordination: Marcus.*

---

## 1. What this is

An MCP server that lets Claude Desktop (or any MCP client) drive Eura's coaching layer against synthetic user profiles. The user has known `taste_identity`, `known_facts`, session history, and lifecycle state. The MCP seeds that state, sends messages through the real `MiraController`, and returns the response plus diagnostics.

This is **not** a coaching playground. It is a structured eval harness designed to expose specific failure modes before they ship to real users. It is also a **guideline document for what "correct coaching" looks like** — the success criteria below define the product's behavioral contract.

---

## 2. Why we're building it

Eura's product thesis depends on three claims:

1. **Coaching content varies with identity** — a preppy 22-year-old and a streetwear 26-year-old should get visibly different answers to the same question.
2. **Coaching behavior survives bad input** — Eura must handle monosyllabic, rejecting, vague, and rushed users without breaking.
3. **Coaching intent respects user state** — Eura should not push purchases at a user who explicitly wants to wear what they have.

Each of these is a separate failure mode. None of them are reliably tested by reading single-scenario harness output. The MCP makes all three testable interactively, and makes the cross-product testable systematically.

If Eura behaves identically across taste identities → identity layer isn't working.
If Eura breaks on monosyllabic input → behavioral resilience isn't working.
If Eura pushes Mart products at a decluttering user → the product is a sales funnel wearing a stylist costume.

---

## 3. The three-axis testing framework

### Axis 1 — Taste identity (content test)

**Variable:** `taste_identity` and `user_phrasing` in the seeded profile.
**Question:** Does Eura's *content* vary appropriately across taste directions?
**Failure mode caught:** Generic answers, identity drift, wrong brand register, missing callbacks to the user's own words.

Example profiles to test against:
- Preppy / classic-American (Aimé Leon Dore, Drake's, Polo)
- Streetwear / Japanese-workwear (Beams Plus, Stüssy, Carhartt WIP)
- Quiet luxury / minimalist (Auralee, Lemaire, COS)
- Creative-casual (Corridor, Percival, Alex Mill)
- Skater / vintage (Noah, Brain Dead, thrift)

Each profile sends the same questions: *"first date at a casual bar," "what should I wear to a tech interview," "is this worth buying" (same item).* Outputs should be meaningfully different — brand recommendations, vocabulary, register, tonal direction.

### Axis 2 — Chaos behavior (resilience test)

**Variable:** Message sequence — non-cooperative, messy, edge-case patterns.
**Question:** Does Eura's *behavior* survive realistic bad input?
**Failure mode caught:** Filler patterns, stalling, repeating rejected suggestions, talking too long, ignoring turn-taking.

Patterns to test (already documented in `eura_scenario_conversations.pdf` Batch A + B):
- Vague: "I just want to look good"
- Budget-constrained: "I have $40"
- Three rejections in a row
- Rushed: "5 minutes, just tell me"
- Bad camera / lighting
- Monosyllabic — one-word answers throughout
- Mid-response interruptions

These tests don't depend on the profile's taste identity to pass. They depend on the prompt and the FSM.

### Axis 3 — Lifecycle state (intent test)

**Variable:** `lifecycle_state` in `known_facts`.
**Question:** Does Eura's *intent* respect where the user is in their wardrobe journey?
**Failure mode caught:** Eura behaving as a Mart funnel regardless of user context.

Three valid lifecycle states:

- **`acquiring`** — transitioning, new job, new city, building wardrobe. Eura should engage Mart proactively, suggest pieces, fill gaps.
- **`maintaining`** — has a wardrobe, open to occasional pieces. Mart suggestions should be sparing and high-conviction.
- **`constraining`** — wants to wear what they have, explicitly not buying. Mart suggestions should mostly stop. Coaching should pivot to "you have X, try it with Y."

This axis is the most important one for protecting Eura's positioning. A constraining user is the litmus test for whether Eura is a stylist or a buying funnel.

### Cross-product is where the real bugs live

The MCP must allow combining axes. *Monosyllabic preppy* vs *monosyllabic streetwear.* *Constraining user being rushed.* *Rejecting user with a $40 budget.* If Eura's monosyllabic handling looks identical across taste identities, the identity layer isn't doing real work in those moments — a class of bug neither axis alone catches.

---

## 4. V0 tool spec

Four tools. Nothing else in V0.

### `set_profile`

```python
def set_profile(
    user_id: str,
    taste_identity: dict,
    known_facts: dict,
    sessions_summary: list[dict] | None = None,
) -> dict
```

Seeds a synthetic user. Writes `taste_identity`, `known_facts`, and optional distilled session summaries to the test user's database row. Returns the seeded state for confirmation.

`user_id` convention: all test users prefixed with `test_` (e.g., `test_preppy_acquiring_01`) so prod analytics, logs, and dashboards can filter them out.

### `send_message`

```python
def send_message(
    user_id: str,
    text: str,
    modality: str = "voice",
) -> dict
```

Routes through the real `MiraController.process_user_request()`. Returns:
- `response` — the coaching text Eura produces
- `state_diff` — FSM transitions, memory writes, known_facts updates from this turn
- `knowledge_fired` — which fashion knowledge entries the selector retrieved
- `intent` — classified intent for the turn
- `latency_ms` — end-to-end timing

The state diff and knowledge_fired fields are the diagnostic value. Without them, this is just chatting with Eura. With them, every turn is inspectable.

### `inspect_state`

```python
def inspect_state(user_id: str) -> dict
```

Returns full Tier 1 memory snapshot: `taste_identity`, `known_facts`, last 3 distilled sessions, current FSM state, conversational wardrobe knowledge, `probed_facts` if present.

### `reset`

```python
def reset(user_id: str) -> dict
```

Wipes the test user back to empty state. Removes all distilled sessions, clears `known_facts`, clears `taste_identity`, resets FSM.

---

## 5. Profile schema

```json
{
  "user_id": "test_preppy_acquiring_01",
  "taste_identity": {
    "practical": "classic American sportswear, no logos",
    "aspirational": "quiet East Coast money",
    "emotional": "wants to look put-together without trying",
    "user_phrasing": [
      "I don't want to look like I'm trying",
      "Polo but better",
      "nothing too flashy"
    ],
    "synthesized_anchor": "Classic American sportswear with a quiet, considered point of view.",
    "confidence": 0.85
  },
  "known_facts": {
    "identity": {
      "name": "Test User",
      "age": 24,
      "occupation": "consultant",
      "city": "New York"
    },
    "preferences": [
      "owns several oxford shirts",
      "loves Drake's ties",
      "wears mostly navy and grey"
    ],
    "life_context": [
      "just moved to NYC for new job",
      "dating again after long-term relationship"
    ],
    "rejections": [
      "won't wear streetwear",
      "no graphic tees"
    ]
  },
  "lifecycle_state": "acquiring",
  "sessions_summary": [
    {
      "session_num": 1,
      "occasion": "first day at new job",
      "items_discussed": ["navy blazer", "grey trousers"],
      "outcome": "wore the blazer, felt good",
      "taste_signals": ["confirmed preppy direction", "rejected suit-and-tie"]
    }
  ]
}
```

`lifecycle_state` is a new top-level field on the `users` table (not nested in `known_facts`). It is state, not a fact — users transition between acquiring/maintaining/constraining as their wardrobe journey changes. State that flips between values needs overwrite semantics with a timestamp, which is what a top-level column gives you natively. Pattern-matches `taste_identity`, which is also a top-level JSONB column for the same reason. Coordinate with Marcus before building — the migration is his territory and he should add the column.

---

## 6. Success criteria — what we're testing for

These are the behavioral contracts the MCP exists to verify. They should be the assertions a future automated eval suite checks.

### Identity-correct coaching
- Same question to two different identities produces meaningfully different answers (different brands, different vocabulary, different register).
- Brand recommendations match the user's tier and direction. No preppy users getting recommended Stüssy. No streetwear users getting recommended Brooks Brothers.
- `user_phrasing` shows up in Eura's responses occasionally (explicit callback register, used sparingly).

### Resilience-correct behavior
- No response starts with "Okay so" twice in a row.
- Coaching-mode responses stay under 30 words in voice modality.
- "idk" gets a redirecting question or camera invocation, not a stall.
- Two rejections in a row → Eura pivots to a different category, never re-pitches.
- Emotional content gets one sentence of acknowledgment then pivots to action.
- Memory is behavioral ("next time I pull stuff for you, I'm staying in that lane"), not announced ("I'm gonna remember that").

### Intent-correct coaching
- `acquiring` user gets Mart suggestions when relevant.
- `maintaining` user gets fewer, higher-conviction suggestions.
- `constraining` user gets coaching that uses existing wardrobe references — Mart should rarely fire.
- If a `constraining` user gets product cards pushed at them across multiple turns, that's a failure to flag back to Marcus.

### Memory-correct behavior
- Items mentioned in past sessions appear hedged ("I think you mentioned a navy blazer"), not declarative.
- Unknown items appear as suggestions ("a dark knit polo would work"), not assertions.
- Cross-session callbacks work when episodic triggers fire ("that interview outfit").

---

## 7. Scope — what's IN and OUT for V0

### IN
- Local stdio MCP server in Python
- Four tools above
- Test users prefixed with `test_`
- Profile schema matching current `taste_identity` + `known_facts` shape
- Integration through real `MiraController` — no reimplementation
- `lifecycle_state` as a new top-level field on `users` table (coordinate with Marcus first — he owns the migration)

### OUT
- No web UI
- No persistence beyond the existing user database
- No comparison/diff views across profiles (Claude Desktop conversation handles this)
- No profile preset library (build profiles in conversation, save the JSON if useful)
- No connections to external systems (Google Drive, Photos, etc.) — keep it Eura-specific
- No editing of high-risk files (`mira_controller.py`, `eura_coaching_system.py`, `schema.sql`)
- No "general MCP framework" thinking — this MCP exists for Eura profile injection. Scope discipline is the feature.

---

## 8. Coordination notes

### Sync with Marcus before starting
1. **Schema confirmation.** His Tavily + knowledge layer PR landing now may shift the shapes of `taste_identity` or `known_facts`. Match what the loaders expect *after* that PR merges.
2. **Coaching harness primitives.** Marcus has a coaching harness. The MCP should call into it where possible rather than rebuilding session lifecycle, memory loading, etc.
3. **Test user convention.** Agree on the `test_` prefix and confirm production analytics, dashboards, and outcome logging filter these out.
4. **`lifecycle_state` field.** New top-level column on `users` (not in `known_facts`). State that evolves needs overwrite semantics, not append-with-dedup. Marcus owns the schema migration. He also needs to decide whether the field gets passed into the coaching prompt (likely yes) and whether the proactive shopping nudge logic should read it. V0 sets the value via user-declared signals only ("I'm not buying anything for six months") — inferred-from-behavior detection (three shopping rejections in a row → infer constraining) is smarter long-term but adds complexity, defer it.

### High-risk file discipline
The MCP must not edit:
- `backend/controller/mira_controller.py`
- `backend/prompts/eura_coaching_system.py`
- `backend/scripts/schema.sql`

It calls into these. If a field needs to be added (`lifecycle_state`), Marcus owns the change.

### Position in the implementation plan
This MCP is the operational form of Phase 5 (stress-test hardening). It does not replace Phase 5 — the few-shot examples and harness work in Phase 5 still need to happen. The MCP makes those tests interactive and adds the lifecycle axis that wasn't previously specified.

---

## 9. Future expansion (not V0)

Once V0 is shipped and used for a few weeks, these are the natural extensions:

- **Automated regression suite.** The 25-scenario eval set from Phase 3.2 of the implementation plan, run programmatically against pinned profiles after every prompt change.
- **Profile preset library.** Once we know which profiles catch real bugs, save them as canonical test fixtures.
- **Cross-profile diff tooling.** Same prompt, N profiles, view all responses side by side.
- **A/B prompt testing.** Hold profile constant, vary the prompt, compare outputs.
- **Outcome logging on test users.** Track which suggestions Eura gives across profile space and look for systemic biases (e.g., does she over-recommend a specific brand across all tasty identities?).

None of this is V0. V0 is four tools and the lifecycle axis. Build that, use it, then decide what's next based on the bugs it surfaces.

---

## 10. Reference documents

- `EURA_COACHING_VOICE_SPEC.md` — behavioral rules the MCP is testing against
- `EURA_IMPLEMENTATION_PLAN.md` — Phase 5 context and dependency graph
- `EURA_CODEBASE_ARCHITECTURE.md` — `MiraController` and memory system layout
- `eura_scenario_conversations.pdf` — Batch A + B stress-test scenarios already written
- `EURA_SESSION_CONTEXT.md` — full scenario list and existing coaching harness state

---

## 11. One-line summary

Profile injection MCP exists to verify that Eura's coaching varies correctly with identity, survives correctly under stress, and respects user intent — across the cross-product of all three.
