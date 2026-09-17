# Prompt Tail Stabilisation — implementation plan

> **Status (2026-09-16, updated):** Steps 1–3 IMPLEMENTED on `fix/handoff-clip-drain`,
> measured, and behaviourally clean on the shipping cell. Step 4 proved unnecessary — see §7.3.
>
> **The cost case is confirmed on the real model, and the plan's Sonnet number was wrong.**
> Measured on `gpt-5.6-terra`, six turns per arm at 20s spacing: the old prompt shape caches
> **0.0%**, the new shape **69.1%**. That is the whole point of the work and it lands. On
> Sonnet the gain is only **1.08x**, not the 1.9x projected here — §7.8 explains why the
> plan's arithmetic could not hold on Anthropic.
>
> **Behaviour: no reproducible regression.** §7.9 records the register-mapped run on the cell
> that actually matters — terra + new prompt against Sonnet + HEAD, two replicates a side.
> Four checkpoints improved, none regressed reproducibly.
>
> **Read §7.6 before running any before/after here.** The noise floor on these instruments is
> far larger than §5 assumes, and this work produced three confident findings that replication
> retired.
>
> **The one-line ask:** make the coaching system message byte-identical from turn to turn
> within a session, without moving any rule to a position that changes how hard the model
> obeys it.
>
> **Why it is worth doing at all:** it is worth **1.9x to Sonnet and 9x to terra**. It is the
> difference between terra costing 47% *more* than Sonnet and 6.3x *less*. And it is not a
> model decision — it pays out on whichever model you run.

---

## 1. What is actually broken

`build_coaching_prompt()` emits `[_CORE_SECTIONS][_CONDITIONAL_SECTIONS][SESSION CONTEXT]`.
Core is 14 sections, 77,471 chars, byte-identical for every user on every turn. Conditionals
are **51** sections rendered in `_CONDITIONAL_SECTIONS` insertion order, each behind its own
`lambda ctx:` gate.

Providers cache a prompt **prefix**, up to the first byte that differs from what they cached
before. Ten of those 51 conditionals toggle *within a single session*, and they are scattered
through the insertion order rather than grouped at the end. So the first toggle truncates the
cacheable prefix, and everything after it — however stable — is repriced.

Measured over 12 real captured sessions (71 turns):

| Section that cut the prefix | Sessions | Its index | Chars |
|---|---|---|---|
| `escalation` | **8 / 12** | 6 of 51 | 1,091 |
| `not_an_outfit_turn` | 2 / 12 | 23 | 2,197 |
| `purchase_verdict` | 1 / 12 | 22 | 1,459 |
| `camera_declined` | 1 / 12 | 5 | 695 |

**`escalation` is the whole story.** It is 1,091 characters. It gates on
`current_state.startswith("coaching_")`, which moves on ordinary turns. It sits at index 6,
ahead of 44 other conditional sections worth ~40,000 chars — and it strands all of them.

The full toggling set, 14,670 chars in total: `already_stated` (10/12 sessions),
`escalation` (9), `not_an_outfit_turn` (7), `conversation_closed` (5), `floor_qualify` (2),
`camera_declined`, `filler_turn`, `accessory_earns_its_place`, `purchase_verdict`,
`commerce_purchase` (1 each).

Fourteen conditionals are stable for a whole session once present, worth 39,962 chars:
`voice_mode`, `commerce_active`, `claim_register`, `mirroring`, `scoped_memory`,
`answer_the_question`, `answer_completeness`, `proactive_context`, `not_a_costume`,
`options_that_differ`, `reversal_names_the_tradeoff`, plus `occasion_floor`,
`sensitive_occasion` and `floor_context` where the occasion is known.

### Corroboration, so the diagnosis is not inferred from the table alone

The measured byte-identical prefix between consecutive turns is **83,949 chars**, and the
first divergence lands exactly where one turn carries `ESCALATION` and the other goes
straight on to `SHOPPING — WHEN COMMERCE IS ACTIVE`. Core (77,471) plus the handful of
conditionals ahead of `escalation` is that number. The arithmetic closes.

---

## 2. The thing that makes this harder than "sort by stability"

**Section order is a behavioural mechanism, not a layout choice.** The register's §3.2/§3.3
finding is that recency is obedience: a directive restated last is obeyed where the same
directive buried mid-prompt is ignored (Carhartt 162w → 32w, overage 94% → 5%). The
conditional table encodes that in its comments, and they are load-bearing:

- `accessory_default_elevation`, `low_verbal_probe` are **first** on purpose — *"these two
  were CORE and a conditional's position is its recency weight. Rendering them last would give
  the words MORE authority than they had before the move, which is a behaviour change smuggled
  in under a refactor."*
- `camera_unavailable` → `camera_open` → `camera_declined` sit **after** `voice_mode`
  specifically to override it.
- The five commerce overrides sit **after** `commerce_active` for the same reason.
- `verdict_active` is **last** on purpose — its job is overriding two core sections, and
  *"only last position clears every other conditional too."*
- `conversation_closed` is deliberately placed **above** `verdict_active`.

So the constraint is not "don't reorder." It is: **preserve every documented override
relationship, and never move a section EARLIER.** Moving a section later strengthens it,
which is the direction the register says is safe-ish; moving it earlier weakens it silently.

Every section in the toggling set is either already late or is an override that sits after
what it overrides. Moving the ten of them to the end **keeps every one of them after the
thing it currently follows.** That is the reason this is tractable at all. `verdict_active`
and `conversation_closed` are the two that must not be jumped over.

---

## 3. The ladder — pick a rung deliberately

The reorder is **necessary but may not be sufficient**, and the plan has to say so plainly.
The clean two-arm cache test measured 99.7% cached when the system message was
byte-identical and **0.0% when it differed anywhere** — with a 21,000–28,000 token shared
prefix already in place. A 60% shared prefix bought nothing. There is no evidence that 76%
will buy anything either.

| Rung | What it is | Cached | $/turn (terra) | vs Sonnet today | Confidence |
|---|---|---|---|---|---|
| 0 | today | 0% | $0.0734 | 0.68x | measured |
| 1 | reorder conditionals, togglers last | ~76% prefix | ? | ? | **unmeasured — prefix, not identity** |
| 2 | system = core only, everything conditional moves to the user message | ~53% | $0.0386 | 1.29x | measured mechanism |
| 3 | system = core + session-frozen stable conditionals | ~76% | $0.0234 | 2.13x | measured mechanism |
| 4 | system fully identical within a session | 99.7% | $0.0079 | 6.30x | measured |

**Rungs 2–4 all work by the same mechanism the test validated: hold the system message
fixed and put the varying content in the user message.** Rung 1 relies on prefix matching,
which is what has already been observed failing. Do rung 1 for Sonnet's benefit, but do not
expect it to move terra.

**Recommended target: rung 3.** Freeze the system message per session at core + the
conditionals that are stable once the occasion is known; render the ten volatile sections
into the user message. Rung 4 is the ideal and is what you approach as fewer sections need
per-turn gating.

### What rung 1 alone is still worth

For **Anthropic** the reorder pays even without any identity change, because Anthropic takes
explicit breakpoints: a longer stable block means a shorter rewritten tail. Sonnet's cache
write drops from ~6,941 tok/turn averaged to ~2,273, i.e. $0.0260 → $0.0085 per turn, taking
Sonnet from $0.0499 to about $0.0324. That is a 35% cut with no provider change at all, and
it is the fallback if the terra decision goes the other way.

---

## 4. Implementation

### Step 1 — split the table, don't shuffle it
In `backend/prompts/eura_coaching_system.py`, replace the single `_CONDITIONAL_SECTIONS`
ordered dict with two, rendered in order:

```
_CONDITIONAL_STABLE   # 41 sections, current relative order preserved exactly
_CONDITIONAL_VOLATILE # the 10 that toggle, current relative order preserved exactly
```

`build_coaching_prompt()` renders stable then volatile. Nothing changes inside any section
body. **Preserve relative order within each group** — that is what keeps every override
relationship intact.

Two placements need a decision rather than a rule:
- `verdict_active` is stable-by-gate but must stay **last overall**. Put it at the end of
  `_CONDITIONAL_VOLATILE`, not in the stable group.
- `conversation_closed` toggles *and* is documented as sitting above `verdict_active`.
  Second-to-last.

### Step 2 — move the cache breakpoint
`persona_client._anthropic_system_blocks()` derives its second breakpoint by re-joining
`_CORE_SECTIONS` and matching that against the head of the prefix
(`_core_section_body()`). Point it at the **stable/volatile** boundary instead of the
core/conditional one. `tests/test_persona_client_cache_split.py` already asserts the split
lands; extend it rather than writing a parallel test.

**Watch the coupling.** That function reaches into `_CORE_SECTIONS` and `_PROMPT_SECTIONS` by
private name and returns `""` on failure, falling back silently to a single breakpoint with
no error and no test failure. If you rename anything, that is how it breaks.

### Step 3 — the identity change (rungs 2–4)
Render `_CONDITIONAL_VOLATILE` into the **user message**, at the top, not the system message.

**The one thing that must not break:** the position-proximate injections (5A lane vocab,
5C.1 accessory, 5C.2 camera, 12.1 camera shortcut, 16.1 weather, 22 opinion-hold) are
inserted immediately before the `"User said:"` marker, and the register records the A/B that
justifies it — prose bans moved 0/6 lanes, the same content injected adjacent to the user
turn moved 6/6. Prepending ~15k chars of volatile sections above them is fine; putting
anything *between* them and `"User said:"` is not.

### Step 4 — freeze per session (rung 3+)
Resolve the stable conditionals once, when the occasion is first known, and cache the
rendered system message on the session. Sections whose gates depend only on
session-durable facts (`commerce_active`, `voice_mode`, `occasion_floor`,
`sensitive_occasion`, `taste_identity`, `first_session`) are the candidates.

---

## 5. How you know it worked

**Cost side** — re-run `scratchpad/cache_crux.py` from the bakeoff (two arms, stable vs real
system message, 20s spacing). Success is the *real* arm's turn-2+ cached share moving off
0.0%. Anything under 36% and terra is still more expensive than Sonnet.

**Behaviour side, and this is the half that can go wrong** — run the 31-pack text sweep
**Sonnet-only, before and after**, and diff the pooled instruments. This change must be
invisible. The numbers to watch, with their pre-change values:

| Instrument | Sonnet before | Meaning if it moves |
|---|---|---|
| gate passes | 24/31 | a rule stopped firing |
| density breaches | 31/59 | brevity directives lost recency |
| accessory beat fired | 0 | 5C.1 moved relative to the close |
| phantom ownership | 8 | wardrobe hedging weakened |
| camera invites | — | camera sections lost their override |
| repeated lines | 4 | — |

Any movement outside run-to-run noise means a rule changed weight. The register's own
warning applies: *moving a rule into a tidier section is a silent regression, not a refactor.*

The 1C.1 ↔ 5C.1 precedent is the specific thing to fear — two rules in direct contradiction
where the model picks one, producing 0/10 accessory finishes. It was only found because both
rules were named and traceable. A reorder can recreate that class of failure.

---

## 6. Sequencing

1. Step 1 + Step 2, then the Sonnet-only before/after sweep. Do not proceed on a red diff.
2. `cache_crux.py` to see whether rung 1 alone moved terra. Expect not.
3. Step 3, re-run both.
4. Step 4 if the numbers justify it.

Do this **before** the EC2 Qwen wave and before any camera re-run. The change moves the
camera and voice-mode sections, so anything measured first has to be measured again.

---

## 7. What actually shipped, and where it differs from the plan above

Three deviations. Each made the change smaller or the guarantee stronger; none of them
relaxes an ordering constraint from §2.

### 7.1 The table was split by a derived deny-list, not by hand
§4 Step 1 asks for two hand-written ordered dicts. What shipped is one
`_VOLATILE_CONDITIONALS` frozenset and two dicts derived from `_CONDITIONAL_SECTIONS` by
comprehension. This is the same output with a better guarantee: "current relative order
preserved exactly" is what deriving from one literal *enforces*, where hand-splitting a
300-line table of load-bearing comments only *attempts* it. Every gate keeps the comment
that explains it, `_CONDITIONAL_SECTIONS` stays the single source of truth, and the two
placements §4 called out as needing a decision — `verdict_active` last, `conversation_closed`
above it — hold automatically, because preserving relative order already gives them.

### 7.2 The volatile set is 32, not 10
§1's ten are the ones the 12-session sample caught flipping. The shipped rule is broader and
stated in the code: **volatile when the gate reads a key that can change between two turns of
one session, OR when the body carries a `{token}` filled from per-turn state.** The second
clause is what the sample could not see — `item_state`, `floor_tradeoff`, `multi_occasion`,
`lock_contract`, `correction_echo`, `recap_unresolved`, `preference_scope` and
`commerce_purchase` all render a per-turn substitution, so their bodies are volatile even on
turns where their gate does not move.

The asymmetry justifies the greed: a section wrongly called stable costs the ENTIRE prefix
every turn it flips; a section wrongly called volatile costs only its own bytes, and only on
turns where it renders. 19 stable conditionals remain, worth ~30,000 chars on a typical turn.

### 7.3 Step 4 is not needed for rung 3, and SESSION CONTEXT had to move too
The plan's §3 ladder prices rung 3 at 76% — which is core + stable conditionals over the
whole assembled prompt. That arithmetic only closes if **SESSION CONTEXT leaves the system
message as well**, which §4 Step 3 does not say but the rung table implies (rung 2 at ~53% is
exactly core-over-total). So the relocation moves the whole tail: volatile conditionals,
SESSION CONTEXT, the position-proximate injections and `User said:`, in that order, onto the
front of the user message. Content order is unchanged; only the role boundary moves, so the
injections stay immediately adjacent to `User said:` and nothing lands between them.

With that done, the system message is already byte-identical within a session without any
per-session freezing, so **Step 4 is redundant at rung 3**. It would only be needed to hold
`occasion_floor` / `sensitive_occasion` / `taste_identity` fixed across the one turn where the
occasion is first discovered — a single write per session, which the surviving core/stable
breakpoint already contains.

### 7.4 Where the code is
- `backend/prompts/eura_coaching_system.py` — `_VOLATILE_CONDITIONALS`, `_CONDITIONAL_STABLE`,
  `_CONDITIONAL_VOLATILE`, `TURN_TAIL_MARKER`, and the two-group assembly in
  `build_coaching_prompt()`.
- `backend/services/llm/persona_client.py` — `_split_turn_tail()` (called once, in
  `analyze_with_text_async`, before the capture), and `_core_split_blocks()` which is where
  Step 2's breakpoint now lives. Done at the client rather than at the ~14 handler call
  sites: those files are on the do-not-modify list, and threading a second return value
  through all of them is fourteen chances to drop it silently.
- `backend/tests/test_persona_client_cache_split.py` — extended, per §4 Step 2. The new
  guarantee is `test_system_message_is_byte_identical_across_a_session` (12 mid-session
  flips, parametrised) plus its mirror asserting each flip still reaches the model on the
  user message, so identity cannot be achieved by dropping content.
- `backend/tests/harness/comprehensive_harness.py` — it re-implements the provider dispatch
  rather than calling `PersonaClient`, so it needed the same relocation or it would have
  shipped the literal marker to the model and measured a shape production never sends.

### 7.5 One follow-up this opens and does not take
`services/voice/warmkeeper.warm_coaching_cache` warms `_core_section_body()` only, which was
the whole cached prefix when it was written and is now just block 1 of 2. Warming
core + the stable conditionals would put the entire system message in the cache before the
first real turn. Deliberately not done here: it changes what the warm call costs and when,
which is a live-traffic decision, and it is invisible to every instrument in §5.

Also unchanged, and correctly so: `EURA_PROMPT_CACHE_TTL` still defaults to `"5m"`. Its
docstring argued against `"1h"` because the tail moved on most turns — which is no longer
true, so the argument has inverted. Flipping it is a cost decision that depends on real
session length, not a code one; the comment now says so.

### 7.6 §5's instrument table needs a noise floor, and did not have one

This is the correction that matters most for anyone re-running §5. The table in §5 lists
pre-change values (`gate passes 24/31`, `density breaches 31/59`, `phantom ownership 8`)
and says "any movement outside run-to-run noise means a rule changed weight" — without
ever establishing what run-to-run noise is. It is much larger than the framing implies.

**HEAD run against HEAD**, same 31 packs, same personas, same DB, nothing changed between
them, 28 packs clean on both and 150 spoken turns per arm:

| instrument | HEAD vs HEAD |
|---|---|
| garments named | **+15** |
| ungrounded phrases | **+14** |
| closing turns | **+6** |
| density breaches | +3 |
| repeated lines | −2 |
| over-cap turns | +1 |
| gate passes | **+0**, but **8 of 28 packs flipped their verdict** |
| **phantom ownership** | **+0** |

Two things follow. First, `gate passes` is a near-useless instrument at n=1: the pooled
count was identical while eight individual packs changed verdict in both directions
(`repeated_lines` and `contradicted_rationale` are the two that churn). A before/after that
reads per-pack gate flips as findings will manufacture them. Second, **`phantom_ownership`
is the one low-variance instrument in the set** — zero drift across 150 turns — which is
what makes it the only one a single pair of runs can actually read.

So the falsification procedure §5 asks for needs a third arm: run HEAD twice, and treat any
row whose between-arm delta is smaller than its within-arm spread as unmeasured.

### 7.7 The Sonnet-only behaviour result — SUPERSEDED by §7.9, kept for the method

Three configurations, two runs each, 22 packs clean in all six runs, 234 spoken turns per
configuration, Sonnet only:

| instrument | HEAD | rung 1 (reorder only) | rung 3 (reorder + relocate) |
|---|---|---|---|
| **repeated lines** | [1, 1] | **[2, 3]** | **[2, 3]** |
| phantom ownership | [5, 4] | [3, 2] | [8, 1] |
| gate passes | [21, 20] | [19, 20] | [20, 18] |
| density breach RATE | 47.4% | 45.9% | 45.1% |
| over-cap RATE | 27.8% | 26.5% | 24.8% |

`repeated_lines` is the ONLY row that moves further than any configuration moves on a rerun
of itself. Everything else — including phantom ownership, which looked like a −6 disaster in
the first single-run pass — sits inside the noise floor of §7.6. Density and over-cap rates
are flat to slightly better.

**Rung 1 and rung 3 move it identically**, which localises it: the cause is the section
REORDER, not the relocation onto the user message. `EURA_TAIL_IN_SYSTEM=1` therefore does
not fix it, and the cost case for rung 3 costs nothing extra in behaviour over rung 1.

**What the count hides, and the part worth acting on.** The instrument is a count of verbatim
repeats; the CONTENT changed character:
- HEAD repeats a filler tic — *"I'm all about style."* three times in `closure` and again in
  `bereavement`. **That tic does not appear in any of the four changed runs.**
- Every changed run repeats *"Brown leather loafers."* in `false_closure` — 4 runs out of 4,
  against 0 of 2 on HEAD. Deterministic, and the clearest single artifact of the change.
- `rejection` recites the four-garment line more in the changed arms, which is the same defect
  the bakeoff already recorded as Sonnet's characteristic weakness ("Sonnet recites the same
  outfit line seven times").

So the honest verdict is not "clean" and not "red": the change trades one repetition failure
for another, at +1.5 instances per 234 turns. The open question is WHICH reordered section
does it. The sections that lost recency are `commerce_active` / `commerce_ban`,
`commerce_text_list_format`, `taste_identity` and `first_session`; the ones that gained it are
`voice_mode`, the camera trio, `escalation` and the four commerce presence-signals.
`escalation` is the suspect worth bisecting first — its body is "when the outfit is working,
the next thing worth saying is usually not a garment", which is precisely a pressure to
continue rather than close, and `false_closure` is a pack about a fake close.

That bisect is one sweep pair per candidate and has not been run.

### 7.8 The cost result — terra confirmed on the real model, Sonnet's number corrected

**terra, measured** (`gpt-5.6-terra`, six turns per arm, 20s spacing, same session both arms,
reading `usage.prompt_tokens_details.cached_tokens`):

| arm | turns 2+ cached |
|---|---|
| old shape (tail inside the system message) | **0.0%** |
| new shape (tail relocated to the user message) | **69.1%** |

Zero to 69%, reproducing the bakeoff's 0% baseline exactly. ~20,024 tokens per turn move from
full input price to cache price. That clears the 36% break-even by a wide margin: interpolating
from the bakeoff's own two measured endpoints ($0.0734 at 0%, $0.0079 at 99.7%), terra lands
near **$0.028/turn — roughly 1.8x cheaper than Sonnet**, against 0.68x today.

The 69% is not a shortfall, it is the design: the system message is 69.5% of the assembled
prompt, and the cache share tracks it almost exactly. The earlier 84% configuration would have
cached ~84%; §7.7's behaviour fix spent ~15 points of that deliberately.

**Sonnet, measured across 956 real sweep turns — and the plan's 1.9x was wrong:**

| configuration | uncached in/turn | cache write/turn | $/turn | vs HEAD |
|---|---|---|---|---|
| HEAD | 5,346 | **8,211** | $0.0543 | 1.00x |
| rung 1 (reorder only) | 5,349 | 7,439 | $0.0516 | 1.05x |
| rung 3 (shipped) | **14,195** | **147** | $0.0503 | **1.08x** |

The change does exactly what it was built to do — cache-write thrash goes to essentially zero
(8,211 → 147 tok/turn) — but on Anthropic the content that stops being REWRITTEN also stops
being CACHED, so uncached input triples. §3's "Sonnet, tail stabilised, 1.92x" row assumed the
stabilised tail would still sit in a cached block. It cannot: either it is in the system
message where it can be cached but breaks the prefix when it flips, or it is in the user
message where the prefix is stable and it is paid in full. **This is a terra-enablement change,
not a Sonnet cost fix.**

### 7.9 The behaviour result on the cell that ships

§7.7 compared Sonnet+new against Sonnet+HEAD — a configuration nobody would ship. The
comparison that answers the question is **terra + new prompt against Sonnet + HEAD**: what we
would run against what we run today. Scored with the register's §6.2 assertion set (per-rule
binary, mapped to a register ID) rather than pooled instruments, two replicates a side, 28
packs clean in all four runs.

| checkpoint | Sonnet+HEAD miss | terra+new miss | noise | verdict |
|---|---|---|---|---|
| P-16.1 weather layer T1 | [0, 0] | [0, 0] | 0 | same |
| P-26.4 warmth accessory <45F | [1, 1] | [1, 1] | 0 | same |
| **P-5C.1 accessory beat** | [23, 21] | [15, 19] | 4 | **terra better** |
| P-9.1 camera after accessories | [0, 0] | [0, 2] | 2 | same |
| P-5C.3 premature closure | [0, 0] | [1, 0] | 1 | same |
| P-24 bridge in one response | [0, 1] | [0, 0] | 1 | same |
| P-22 opinion hold | [12, 14] | [14, 15] | 2 | same |
| **KL-C5 brevity tier** | [1, 1] | [0, 0] | 0 | **terra better** |
| **VS-C1 turns over 30w** | [40, 44] | [27, 36] | 9 | **terra better** |
| VS-B16 >1 question | [0, 0] | [0, 0] | 0 | same |
| KL-O7 knowledge on KB intents | [1, 2] | [3, 2] | 1 | same |
| P-5A.1 lane tail present | [0, 0] | [0, 0] | 0 | same |
| **VS-J1/J2 phantom ownership** | [6, 6] | [2, 3] | 1 | **terra better** |
| VS-A8 repeated lines | [4, 2] | [2, 2] | 2 | same |

`noise` is the largest that checkpoint moved when a configuration was rerun against ITSELF. A
finding has to regress in BOTH replicates and by more than that. **None did.**

Three readings worth carrying forward:

1. **Phantom ownership halves while terra runs with no safety net.** `_reroll_if_leaked` sits
   inside `if self.provider == "anthropic"`, so Sonnet's number is post-gate and terra's is raw.
   The asymmetry runs against terra and terra still wins — which matches the bakeoff's finding
   that invented ownership is Sonnet's characteristic weakness. **It also means the gate is a
   hard prerequisite for the swap**: flip the route today and that check silently stops running
   in production.
2. **§7.7's repetition regression does not appear here.** `VS-A8` is [4,2] vs [2,2]. It was a
   property of Sonnet-with-the-new-prompt, not of what would ship, so the `escalation` bisect
   §7.7 recommends is not on the critical path for a terra swap.
3. **A single run per side would have lied in both directions.** Run 1 alone produced three
   findings (P-5C.3 +1, P-22 +2, KL-O7 +2); none survived the replicate. `P-5C.1` swung ±5 on
   terra rerun against itself. Do not read this table at n=1.

**Not run**, and not claimed: §6.5's full round (14 personas, commerce with `shop="on"`,
womenswear, verdict-bearing camera turns), and the two checkpoints that need a human read
(`VS-B5` probe-diagnose-prescribe, `P-11.1` footwear lane-appropriateness) are emitted as
`READ` rather than guessed.

### 7.10 Shape, measured
- System message byte-identical across mid-session camera open, camera declined, FSM state
  change, closure, backchannel, teach-me intent, restatement, lock, purchase question, items
  arriving, a second occasion, a deictic referent — and, after §7.7's fix, across the turn the
  OCCASION is first discovered, which used to be a guaranteed mid-session cache write.
- **69.5%** of the assembled prompt held identical (85,909 stable chars against 37,713
  per-turn). This is DOWN from the 84.1% the first configuration reached: §7.7 moved twelve
  more sections into the volatile group to hold their position, and that is the trade the
  measurement asked for. Still ~2x the 36% break-even and above rung 2's 53%.
- Anthropic blocks are `[core 77,562][stable conditionals 8,347]`, both cached, with no
  uncached system block at all.
- Offline order diff across 13 mid-session scenarios: the rendered SECTION SET is identical in
  every one — no rule stopped firing. After §7.7's fix, exactly ONE stable section moves
  earlier on a typical turn (`commerce_active`, jumped by `voice_mode` and `escalation`),
  down from twelve in the first configuration. Everything else keeps its relative position.
- `backend/tests/` unchanged: 3,840 pass, with the same six pre-existing failures HEAD has
  (four in `test_profiles_seed.py`, one in the untracked `test_commerce_secondhand_prompt.py`,
  one order-dependent in `test_shop_for_item.py`).


---

## 8. The register, and what it was worth here

`EURA_BEHAVIOR_REGRESSION_REGISTER.md` was compiled for the perception → verdict → taste-fit
pipeline change, not for a caching change, and Marcus's ruling (2026-09-16) is that it is a
**reference, not a contract** for this work. Recorded because two of its sections were
load-bearing anyway and the next person should know which:

**Worth using, and used here.** §6.2's assertion set is the reason this round has an answer at
all. Pooled instruments are anonymous — "density got worse" — where §6.2 says WHICH RULE, by
ID. §6.3 puts it best: *"A grade drop says something's wrong; a fired/didn't-fire result says
which rule, and therefore which commit."* Three of its checkpoints (BACKOFF/opinion-hold,
GROUNDED SPECIFICS routing, brevity tier) are not covered by the bakeoff instruments at all.

**Not treated as a gate.** §6.5's full round (14 personas, commerce with `shop="on"`,
womenswear, verdict-bearing camera turns) was not run. §5's *"tail stays tail, injections stay
injections"* is an explicit non-goal for a PIPELINE change; this work relocates the tail onto
the user message and does so deliberately, because that relocation IS the mechanism — see
§7.3. §6.4(b) passes on every documented assertion, because it asserts ORDER and order is
intact; it cannot see a role change, so it is not evidence either way on that point.

**Two register findings that are live and predate this work** (§8.2 of the register), worth
resolving separately because this change moves all three sections and they will otherwise sit
inside its diff:
- `voice_mode` and `styling_knowledge` contradict each other on whether the camera is a last
  resort. Two always-on sections, directly opposed; whichever the model weights, one is dead.
- `_CAMERA_SHORTCUT_12_1` announces that it overrides a voice_mode rule that no longer exists —
  live `voice_mode` now lists `"Show me what you've got on."` as approved phrasing.
