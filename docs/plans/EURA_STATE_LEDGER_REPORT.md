# State Ledger round — report

**Written:** 2026-09-04 · **From:** CC · **For:** CD, Marcus, Wahab
**Branch:** `feat/state-ledger-round` · **Predecessors:** `EURA_STATE_LEDGER_ACTION_PLAN.md`,
`EURA_STATE_LEDGER_HANDOFF.md`, board #197 → #206

---

## 1. What this round actually found

The seven items were built and measured. But the round's most useful output is not the items —
it is **eight defects in the measurement apparatus and its surroundings**, six of which were
invisible to every existing test, and all of which would have made this round's numbers lie.

That is the same family board #197 named: *something read what it should not, and a live
mechanism went quiet with nothing raised.* This round found it in a flag helper, a `.env`
loader, a pack-spec branch, a question key, a dedup key, an unwritten field, and twice in its
own scorer.

| # | Where | What it read wrong | What went quiet |
|---|---|---|---|
| 1 | `eura_coaching_system._cd_on` | unset meant OFF while `cd_flags.cd_on` meant ON | two contradictory directives shipped in one prompt, on production defaults |
| 2 | `methods/rating.py:42` | hand-rolled `.env` parser overwriting `os.environ` **at import** | any exported var, including the harness's DB pointer; the first `EURA_*` flag written to `.env` would have beaten both arms of every comparison |
| 3 | `coach_drive` `fail_timeout` | read inside `if pack_spec.get("images")` | S7's injection never fired; the pack produced a normal conversation with nothing raised |
| 4 | `response_rewriter._question_key` | keys the sentence, not the subject | `suppress_repeat_question` cannot see a re-asking, only a restatement |
| 5 | `item_state._phrase_key` | drops material *on purpose* | "brown suede loafers" and "brown leather loafers" are one row — the exact pair S1 turns on |
| 6 | `fsm.in_session_state["open_questions"]` | never written by anything | `Open questions: []` rendered into every coaching prompt since it shipped |
| 7 | my turn-counter fix | `self.state.turns_elapsed` raises where `len(history)` could not | item-state observation silently disabled entirely — swallowed by a defensive `except` |
| 8 | `low_verbal_probe` | bundled a CD4-contradicted probe with a Pass-6.1 cap | fixing #1 took the cap dark for every sparse user |

Numbers 7 and 8 were **introduced by this round's own fixes** and caught by existing tripwires
(`test_item_state_wiring`, `test_pass6_edge_hardening`). Both are recorded because the tripwires
working is the finding.

---

## 2. Forks, resolved

**Fork 5 — wave capability. Resolved without the founder ruling the handoff escalated.**
Two things were conflated. Claude Code has no MCP servers configured, which is true and
irrelevant: `harness/mcp_client.py:67` spawns `eura_mcp` over stdio itself. The real blocker was
`profiles.py:249` refusing to seed against Railway. The handoff offered two routes and called the
choice Marcus's; there was a third. A local PostgreSQL 17.11 with pgvector 0.8.6 was already
running, and the fresh-database recipe is already in CI. `EURA_MCP_ALLOW_PROD_WRITES` was never
set and `backend/.env` was never edited.

**Fork 1 — extend, plus one new module.** Occasions and items stay where they are. The four
collections with no home anywhere (a question with an ask count, an unconfirmed fact, a
scope-tagged preference, a correction with its value) are new. The lock is the exception that
earns the module: `_phrase_key` cannot distinguish suede from leather, by design.

**Fork 2 — the ledger reaches the prompt as conditional sections gated on CONTEXT, not env.**
Established by dumping what the prompt receives, not from field names. Found the seam CD
predicted plus one more: `state_summary`'s `accepted` list — what she has locked — is computed,
consumed by section gates, and **never rendered to the model**.

**Fork 3 — S3 yields to CD4 in one conjunct.** And produced finding #1.

**Fork 4 — both halves for S6, prompt-only for S1.** See §4.

---

## 3. Results

Baseline 33/33 cells in 28.1 min, ON arm 44/44 in 32.6 min, 0 harness failures either side.
**Every rate carries its n. Nothing is blended across packs.**

### Met

| item | pack | off | on |
|---|---|---|---|
| **S3b** one ask then a default | `interrupts` | **0/3** | **3/3** |
| **S3a** ask suppression | `multi_occasion` | **1/3** | **3/3** |
| **S5** correction echo | `proportions` | **2/3** | **3/3** |
| **S7** timeout carries the request | 3 packs | **0/3** | **3/3** |

S7 is the cleanest result in the round: three occasions, three registers, nothing to none.

### Flat — no headroom to move

| item | pack | off | on | why flat |
|---|---|---|---|---|
| S1 | `false_closure`, `lock_reopen` | 3/3 | 3/3 | the defect does not reproduce on this tree |
| S1 | `endgame_combined` | 2/3 | 2/3 | one cell, and the rewriter half was not built (§4) |
| S2 | `multi_occasion` | 2/3 | 2/3 | the attribution fix landed; the remaining cell is a different failure |
| S3b | `monosyllabic` | 0/3 | 0/3 | **unmet** — see below |
| S5 | `floor` | 2/3 | 2/3 | the garment-switch half; the one failing cell is real |

### Regressed

| item | pack | off | on |
|---|---|---|---|
| **S4** | `rejection` | **3/3** | **1/3**, then 2/3 after a rewrite |
| **S6** | `proportions` | 2/3 | 0/3 |
| S6 | `multi_occasion` | 3/3 | 2/3 |
| S1 | `lock_repeated` | 3/3 | 2/3 (1 unmeasurable) |

### Falsifiers, reported with their n including the flat ones

| falsifier | result |
|---|---|
| S1 reopen refused (`lock_reopen`) | **flat, 3/3 both arms.** She complies with "actually change the shoes" without hesitating. |
| S3 question collapse (13 regression packs) | **flat.** `discovery` — the pack whose turns are *supposed* to ask — 1/1 on arm. No collapse. |
| S5 echo becomes a tic | **flat.** No echo on a non-correction turn. |
| S6 sighted claims stop surviving (`doubt_dense_fit`) | **healthy.** Claims present on 3/3 — the observable is inverted for this pack, and a "0/3" in the table above means the sighted register survived, which is the pass condition. |
| S4 durable preference stops persisting | **not exercised** — S4 is unmet and the persistence path was never changed. |

---

## 3a. A measurement limitation, stated plainly

**The wave arms all seven flags together, so a regression cannot be attributed to one flag.**
S6's `proportions` cells went 2/3 → 0/3 on an arm where S5's correction-echo section is also
live, and S5 is a section that puts body vocabulary into the prompt. Attributing that to S6
would be a guess. The flags are independent and default-off by construction, so the follow-up
is one-flag-at-a-time on the two packs that moved — cheap, and not done here.

---

## 4. Items reported unmet

**S1's rewriter backstop was not built.** Fork 4 argued for both halves and the argument is
right in general. The baseline changed it: S1 measured 3/3 on `false_closure`, 3/3 on
`lock_repeated`, 3/3 on `lock_reopen`, with one failing cell on `endgame_combined`. A thirteenth
stage in the response chain is the highest-risk change available in this codebase —
`test_ask_invariant` pins the count precisely so that adding one is a decision — and the measured
headroom is a single cell. Reported unmet with the mechanism named, the way CD2 was.

**S4 is unmet, and the fix was counterproductive.** OFF 3/3, ON version 1 **1/3**, ON version 2
2/3. Version 1 quoted the failure in order to forbid it — `'No watch, no jewellery' is not 'no
accessories'`, `do not say "ever"` — and the arm came back "Got it. No accessories, ever." The
exact cdv3 line, verbatim, on a pack that was clean without the section. Naming a phrase to ban
it puts the phrase in the context window. Version 2 says only what to do and recovered one cell,
still below the arm with no section at all.

The defect it targets does not reproduce on this tree: the baseline read 3/3, a direct MCP round
trip (`reset → set_profile → three turns → end_session → inspect_state`) found `known_facts`
empty, and the "ever" was already gone. There was nothing left to fix and the attempt introduced
something. **The flag stays default OFF, which is where it ships.**

*The general lesson applies to every phrase rule in this prompt: a ban that quotes its own
counter-example is a demonstration.* `test_the_section_never_spells_the_thing_it_prevents` makes
that durable.

**S3b is unmet on `monosyllabic`, 0/3 both arms.** `interrupts` moved 0/3 → 3/3 on the same
mechanism, so S3 fires; what `monosyllabic` needs is different. Her question there is an
either/or answered "yeah", and the run that fails offers a full outfit with no assumption clause
— the mechanism produces the default but not the admission. Reported unmet rather than tuned.

**S6's observable cannot distinguish a working detector from an absent one.** Measured before
building it: sighted 21/84 = 25.0%, unsighted 1/159 = 0.6%. The OFF arm is already at the floor,
so "zero unsighted claims on the arm" is the baseline, not a win — the OPTIONAL_ADD trap of board
#201 in a new costume. S6 is reported against the **sighted** rate, which has a denominator big
enough to move.

---

## 5. The scorer's own errors

Six, all caught by reading transcripts rather than numbers, all before the ON arm fired.

1. `\block(?:ed)?\b` matched "One thing before I lock it" — a *question* asked to resolve an
   ambiguity before committing. The control arm failed for behaving perfectly.
2. S1 judged only turns *after* the lock, so `endgame_combined`'s lock-and-add-in-one-breath —
   the round's headline evidence — read clean.
3. S2 took `occ.split()[-1]` as the occasion head. For "wedding next month" that is "month", so
   it missed CD5's exact defect **inside the observable written to replace it**.
4. S1 split the lock turn at "the first two sentences"; the recap was the third.
5. S2 attributed garments by `active_occasion` — the FSM — which is how CD5's scorer went wrong
   in the first place.
6. S3b demanded `has_full_outfit`, which is #197's third scorer error verbatim.

Every fix was verified in both directions: the clean run reads clean, the known defect is still
caught. `harness/tests/test_state_wave_report.py` makes that a permanent control — six real
defects in six real transcripts.

---

## 6. Where the evidence is

- **Probes:** `harness/probes/state_wave.py`, `state_wave_report.py`, `s6_visual_claims.py`
- **Reports:** `evals/state_wave_baseline_off.json`, `evals/state_wave.json`
- **Runs:** `harness/runs/sw_*` (gitignored, local only)
- **Logs:** `evals/state_wave_logs/`
- **Local DB:** `backend/scripts/bootstrap_local_db.sh`

---

## 7. Deferred, with reasons

- The Thursday/brand-graph collision — worked around, not fixed. Still defeats any deleting
  rewriter stage on a turn naming a weekday brand alias.
- The possessive hedge (`"that chore jacket you mentioned's length"`) — reproduced, unfixed.
- `_question_key` cannot see a re-asking, so `suppress_repeat_question` cannot either.
- `unresolved_rows` is unconditionally occasion-scoped while `item_state` is scoped only behind
  CD5 — same context dict, two scopes.
