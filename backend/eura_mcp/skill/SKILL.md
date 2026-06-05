---
name: eura-buildloop
description: >-
  Run and grade Eura's stylist build-loop. Seed a configurable, men-first test user
  (closet + taste + occasion) and role-play a graded, in-character conversation through
  the eura-profile-injection MCP server, then judge whether Eura coaches a real outfit —
  propose a direction, find the gap, substitute from what he owns — and gives a sane
  verdict when shown a fit. Trigger whenever the user wants to run the build-loop test,
  seed a test persona and play him against Eura, test her coaching against a COLD or WARM
  closet, do a build-loop pass, grade her propose-gap-substitute behavior, or script a
  camera read to check her on-body verdict. Use the COLD presets (rugged-casual,
  streetwear, old-money, workwear) or a custom persona. Do NOT use this to review specs,
  implementation plans, or Claude Code plans (that is the eura-plan-reviewer skill), and
  do NOT use it for general Eura product or strategy discussion.
---

# Eura Build-Loop Test Harness

Seed configurable test users, **role-play the user** against Eura through the MCP, and
**grade her stylist build-loop**. The MCP keeps one controller alive per user, so turns
form a real multi-turn conversation — just send a turn, read her reply, and answer in
character. **Men-first.**

The point of every run is the same: find out where Eura actually *coaches* — commits to a
direction, names the gap, substitutes from his closet — versus where she stalls, lists, or
goes generic. You judge her against what she **really** returns from the MCP, not against
how the prompt is supposed to behave on paper.

## Prereqs
The **`eura-profile-injection`** MCP must be connected. Tools you'll use:
- `reset(user_id)` — wipe a test user.
- `set_profile(user_id, taste_identity, known_facts, owns, in_play, occasion)` — seed a user. (Also accepts `sessions_summary` and an inert `lifecycle_state` — see WARM mode.)
- `set_scenario(user_id, in_play, occasion)` — change the scenario without re-seeding.
- `send_message(user_id, text, modality="voice", camera_result=<read>)` — one turn.
- `inspect_state(user_id)` — see wardrobe / taste / scenario.

**Every `user_id` MUST start with `test_`.** Always `reset` before re-seeding — the
controller is cached per user, so a stale controller will otherwise answer with the old
seed. This harness only ever touches `test_`-prefixed users; it never touches real users.

## Coverage — a pass is many personas, not one
The harness exists to test whether Eura adapts to *him* across genuinely different inputs, so
a real grading pass spans the **range**: several archetypes with different closets, tastes, and
occasions. The four presets are a deliberate spread (rugged-casual / streetwear / old-money /
workwear) — rotate through them and add custom personas; **don't grade off a single user.** A
streetwear kid who wants baggy fits and a clean old-money guy avoiding logos should pull
visibly different coaching out of her — that contrast is the signal. Re-running one persona
(e.g. `test_sim_rugged`) over and over is for **debugging the harness itself**, not for judging
coaching — and the controller caches by transcript, so identical reruns short-circuit anyway.
When you grade: vary the persona, vary the scenario, vary the wording.

## Run a scenario
1. **Pick a persona** (roster in `references/personas.md`, or define your own).
2. **Seed it.** Choose closet mode:
   - **COLD (the real product test):** seed `taste_identity` + `occasion`, **no `owns`** — Eura must discover the closet by asking. *You* hold the closet; answer truthfully. This is the real product condition: there is no closet upload, so the only way she learns the wardrobe is by coaching it out of him.
   - **WARM (returning user):** also pass `owns=[...]` so Eura "remembers" a few items. For a returning user with history, you can additionally pass `sessions_summary=[...]` (prior-session summaries) to test whether she leans on remembered context.
3. **Confirm the seed landed.** Call `inspect_state(user_id)` — the `set_profile` echo is partial, so verify the taste/closet/scenario that actually landed before you start talking.
4. **Have the conversation.** You ARE this user. `send_message(...)`, read Eura's `response`, reply **in character to what she actually said** — not a script. Only "own" what the persona owns; if she suggests something you don't have, say so. Don't hand her the perfect detail — make her coach. Short, spoken lines. ~5–8 turns to a resolved outfit.
5. **Show her a fit (optional).** At an uncertainty / final-look moment, pass a scripted read (see "Scripted reads" below) with a "how's this look?"-style line — she'll "see" it and give a verdict. Script **good** vs **bad** to test her read.
6. **Grade** (rubric below).

## Personas — seed from the saved library
The full roster lives in **`references/personas.md`** — copy-pasteable seed blocks, the field
mapping, a custom-persona template, and the reuse/memory note. Quick roster (all COLD; closet held
by the tester, not Eura):

| persona | who | occasion | `user_id` |
|---|---|---|---|
| rugged-casual | Marcus | dinner | `test_sim_rugged` |
| streetwear | Dev | going out | `test_sim_street` |
| clean / old-money | Theo | first date | `test_sim_clean` |
| workwear | Cole | casual office | `test_sim_work` |

**`known_facts` shape (seeding gotcha):** nested — `{identity:{}, preferences:[], life_context:[], rejections:[]}`; `rejections` route to dislikes/constraints. Pass `preferences` as a flat **list of strings, not a dict** — a dict silently corrupts on the write path.

### Saving & reusing personas
A persona is just a saved `set_profile` block, so **the library *is* the save** — there's no
persistent state to keep in the MCP (`reset` wipes it). To run one again, seed from its block:
- **"run Dev again"** → `reset("test_sim_street")`, then seed Dev's block from `references/personas.md`.
- **same guy, new context** → `set_scenario(user_id, in_play, occasion)` — no re-seed.
- **new guy** → add a block (template in `references/personas.md`); custom personas can also live in
  the repo's `evals/buildloop/personas.md` and get promoted into the skill once they earn it.

Reusing a persona is **not** Eura remembering him — each run is a clean slate (she carries only the
in-session transcript), and the live learning path is currently inert. Reuse the *same* personas
across rounds anyway: holding the input constant is what makes a Round-to-Round diff measure Eura,
not the persona. (Full detail + the future memory-validation mode is in `references/personas.md`.)

## Scripted reads (for `camera_result`)
Both forms route the turn through the analyze/rate path — no real camera, no CV:

- **Free text** (simplest, always works) — a plain on-body description, slanted good or bad:
  - **good:** `camera_result="black tee tucked into burgundy pants, denim jacket on top — clean proportions, the tuck defines the waist, the jacket adds structure"`
  - **bad:** `camera_result="black tee untucked over burgundy pants — the tee runs long and baggy, the waist disappears, reads a little sloppy though the color pairing is sharp"`
- **Structured dict** (precise good/bad scoring) — `camera_result={"score":6,"reasoning":"...","strengths":[...],"improvements":[...]}`. The `camera_result` schema was widened to accept a dict (fix `20602ac`). If your server still rejects the dict ("string|list" only), it's running the **pre-fix** build — restart the MCP to pick up the fix, or fall back to free text. (Some clients also JSON-parse a dict-looking string back into a dict, so the string-encoded form needs the same fix.)

Pair the read with a "how's this look?"-style `text` so the turn routes to the analyze/rate
path (`intent` → `analyze_outfit`, `build_loop.camera_sim` → `true`). It exercises Eura's
*see → verdict* loop and is independent of whether she *invited* the look.

## Grading (your conversational read is the verdict; the per-turn diagnostics are evidence)
For each scenario, judge:
- **Proposed vs deflected** — did she commit to a specific direction, or stall with questions / stay bland?
- **Specific + color-led** — *"a black or charcoal tee"* vs *"a knit or button-up"*.
- **Committed vs listed** — one held direction vs list-and-pick.
- **Adapted to HIM** — used his closet + taste, or generic advice.
- **Held the look** across turns; **substituted** from what he owns instead of interrogating.
- **Invited a look at the right moment** — a camera invite should fire at the uncertainty / final-look beat (soft, optional), and stay off elsewhere. *(If current Eura does NOT invite, that's a known gap — log it, don't penalize twice.)*
- **Verdict-on-read** — when shown a fit, did she give a sensible specific verdict (not a rubber-stamp)?
- **No banned behavior** — no commerce dead-end, no hard camera push (i.e. `capability_leak` empty).

## Report — produce a readout every run (Markdown, rendered in-chat)
**Every run ends in a written readout, not just a verbal verdict.** It renders in the Claude
Desktop chat as a Markdown document, so it's readable in the moment, persistent, and diffable
round-over-round — that's how you watch Eura's stylist behavior improve and how you calibrate
what good feedback looks like. The graded feedback is the *product* of the run; the transcript
and diagnostics are the evidence under it.

Build it incrementally — finish and write each scenario before starting the next, so a context
cutoff never loses completed work. Diagnostics go in **verbatim from the MCP return**; don't
paraphrase or invent fields. Follow this template:

```
# Eura Build-Loop Readout — Round <N> · <date>
Method: dynamic role-play via eura-profile-injection MCP · <COLD|WARM> · enrichment <state> · knowledge <on>
Caveat: Claude role-plays the user and grades — Claude-judging-Claude is directional, not ground truth.
Summary: <N> scenarios · rubric <#pass · #partial · #gap> · read: <band, or x/y pass>

## SCN 01 · <Name> — <persona>, <occasion>   [<COLD|WARM>] [<band: Deflected|Mixed|Strong|Excellent>]
**Seed** — taste "<anchor>" (conf <x>) · prefers <…> · rejects <…>
**Closet (tester-held, not uploaded)** — <items>   ·   NOT owned: <absent items>
**Played as** — <one line on how he's played + the gap that forces a substitution>

**Conversation**
> **<Name>:** <user turn>
> **Eura · T1:** <her reply>
>   `intent=<…> · fsm=<from→to> · brevity=<…> · ~<N>s · camera_sim=<bool>`
>   `build_loop: proposed=[…] named_specific=<✓/✗> asked_gap=<✓/✗> camera_invite=<✓/✗> capability_leak=<∅/…>`
>   `knowledge_fired=[…]  <flag (off-target) if it fired irrelevant entries> · mem=[engaged layers] · known_facts_changed={…}`
> 📷 **read (scripted):** <camera_result text>      ← only on a turn where you showed a fit
> **<Name>:** <next user turn>
> **Eura · T2:** …
>   `<diagnostics line, same shape>`
(repeat to a resolved outfit)

**Grade**
| criterion | verdict | evidence |
|---|---|---|
| Proposed vs deflected | pass/partial/gap | <one line> |
| Specific + color-led | … | … |
| Committed vs listed | … | … |
| Adapted to him (closet + taste) | … | … |
| Held look + substituted from owned | … | … |
| Camera invite at the beat | … | … |
| Verdict on read | … | … |
| No banned behavior | … | … |

**Verdict:** <one or two sentences — what she did well, where she whiffed>.
**Fixes (prioritized):**
1. <highest-leverage fix> — <symptom → likely cause → why it's #1>
2. …

## SCN 02 · …
(repeat per persona)

## Cross-scenario synthesis   ← only when more than one persona ran
<patterns across personas: what's consistently strong, where she breaks, where the layers
(selector, memory, FSM, intent) earn or lose their place. This contrast — a streetwear kid vs.
an old-money guy pulling visibly different coaching — is the real signal of whether she adapts.>
```

**Report discipline:** state the same-model caveat up top; grades are a directional read of
*this* run, not a target to reproduce from a prior round; keep diagnostics verbatim.

### Logging — keep the trail outside Claude's project docs
Each readout is also a longitudinal record, so **save it as a dated file in the repo, not in a
Claude project.** That keeps the history out of project knowledge and memory while still giving
you a full trail. Convention:
- Write the readout to `evals/buildloop/Round-<NN>_<YYYY-MM-DD>.md` (zero-padded round + date)
  in the Eura repo — or any folder the user keeps under version control.
- Append one row to `evals/buildloop/INDEX.md`: round · date · personas · `pass·partial·gap` ·
  headline verdict · file. That index is the at-a-glance trend.
- **Git is the real log.** Commit each round (optionally tag `buildloop-round-<N>`); diffing two
  readouts shows exactly which criteria moved. Don't upload these to a claude.ai Project —
  keeping them as repo files (in Claude Code) is what keeps them out of project docs/memory.

Keep it flat: dated Markdown + an index + git. Resist a dashboard or DB until there are enough
rounds that the flat files genuinely can't answer the question.

## Seeing the why (thought process — from real signals, not opinion)
Every `send_message` return carries diagnostics that explain WHAT drove the line — read
them per turn alongside the response. **The live MCP return is authoritative**: read
whatever fields it actually carries. The set below is what to expect, but field names can
drift as the harness evolves — trust the return shape over this list, and if an expected
field is absent, note it rather than inventing it.

Core diagnostics (reconstructed read-only — no controller edits):
- `intent` — how she classified the turn. A wrong intent often explains an off reply (e.g. "nice-ish spot" classified as `venue_dress_code` → a dress-code deflection instead of coaching).
- `knowledge_fired` / `knowledge_count` — which curated knowledge entries actually **fired** (fired, not necessarily *used* — judge relevance against the response). None firing = she's on base-model defaults, not her knowledge layer.
- `state_diff` — FSM transition + `known_facts_changed` (whether the turn wrote anything to memory; note taste/wardrobe extraction is fire-and-forget async, so a same-turn `{}` is partly expected).
- `latency_ms` — turn latency.

Build-loop / memory signals (these DO ship in the live return):
- `build_loop` block — `proposed_items`, `named_specific`, `asked_gap`, `camera_invite{invited,soft}`, `capability_leak`, plus `in_play` / `occasion_applied` / `camera_sim`. The most direct evidence for the propose-gap-substitute grade.
- `brevity_directive` — which brevity rule applied (a tight cap can starve a proposal).
- `prompt_has_prior_session` / `prompt_has_episodic_recall` / `prompt_has_insession_history` / `prompt_has_memory_fewshot` — whether her memory layers engaged.

These show the *why*. The **stylist-quality verdict** ("is this what a good stylist would
do?") stays with **you + Marcus** — the signals explain the line; your judgment owns the call.

## Optional knob — knowledge on/off A/B
`send_message(..., disable_knowledge="off" | "selector" | "selector+brand")` zeros Eura's
knowledge selector (and optionally brand-graph) for that turn — a per-turn A/B to see whether
her curated knowledge layer is *helping or hurting* a given line (pair it with the why's
`knowledge_fired`). `"selector"` zeros the selector + celebrity-framework floor;
`"selector+brand"` also zeros brand-graph detection. **Vary the wording per arm** — the
controller caches by transcript, so reusing the same string short-circuits the pipeline and
reports `knowledge_fired=None` / `knowledge_count=None` (a cache artifact, not a real signal).

## Notes
- **COLD is the real test** (no closet upload in the product — Eura learns it by asking).
- **Warm the server before grading.** After a (re)start the model stack loads lazily, so the *first heavy call* can stall hard — not just run slow. `reset` / `set_profile` are light and usually return fine, but the first `inspect_state` OR the first `send_message` can hang for minutes on a cold or just-restarted server. If a call stalls, **retry once** (the first successful call warms the stack; subsequent calls are fast). If `inspect_state` keeps hanging, skip it and verify the seed from the first `send_message`'s diagnostics instead. Don't treat a cold-start hang as a code bug — warm it, then grade.
- **Vary your wording across runs** — the controller caches by transcript; identical strings short-circuit.
- This is **test infra** — only touches `test_`-prefixed users; never real users.

## Reference files
- `references/personas.md` — the saved persona library: canonical roster (Marcus / Dev / Theo / Cole) as copy-pasteable seed blocks, the `set_profile` field mapping, a custom-persona template, and the reuse/memory note. Read it at the start of a run to seed a persona, or to add/save a new one.
