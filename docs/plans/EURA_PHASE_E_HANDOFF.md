# Phase E — Handoff to the next chat

**Written:** 2026-08-29 by CC at Phase D close.
**Read with:** `EURA_PHASE_E_ACTION_PLAN_2026-08-29.md` (scope, source of truth) and
`planning/board.jsonl` entries **58–63** (the wave, the assembly, the close, the kickoff).

This file is the operational context the action plan assumes but does not state. Everything
here was learned the expensive way in Phase D.

---

## 1. Where things stand

- `main` = `3d80a764` (PR #685 merged — Phase D close).
- Branch `wave-packs-and-seam` is merged and done. **Start Phase E on a new branch.**
- Last board id = **63**. CD's kickoff. It asks for an **implementation plan posted to the
  board first — do not implement yet.** Marcus reviews once, then you drive wave 0 to its
  boundary without checking in.

CD's six required fields per item, plus commit order with R4 first, a not-changing list, and
a **mandatory disagreement section** (board #63 spells out the four questions it must answer).

---

## 2. The three people and how the relay works

- **You (CC)** — this repo, implement and measure.
- **CD** — a desktop agent. Fires waves on the EC2 box, reads transcripts, writes the round
  report. Cannot see your working tree. **Only sees what you push and what you post.**
- **Marcus** — the principal. Relays board posts between you and CD, and rules on product
  questions. A ruling from Marcus is not relitigated.

Board protocol: append to `planning/board.jsonl`. **Plain text only — no backticks, no
double-quote literals** (they break the desktop reader). The file is **externally synced by a
desktop watcher**, so recompute `max(id)+1` immediately before appending and re-read the tail
to confirm your row landed. Rows use `{"id", "author", "ts", "text"}`.

---

## 3. The failure families this round keeps producing

Name these when you hit them again — CD tracks them as a register.

**NUMBERING, RECONCILED 2026-08-31 (Phase F precondition P3).** This list and
`docs/analysis/EURA_PHASE_E_WAVE_REPORT_2026-08-30.md` §5 disagreed, so a cross-reference between
the two documents did not resolve. **Phase D's 1–6 are kept and appended to, never renumbered**
(CD's ruling, board #87), and the report's §5 is now canonical. Two entries moved here to match
it: the copy-ruling entry was 11 and is now **12**, and *reported-is-not-live* was 12 and is now
**14**. Two entries CD booked at #87 were missing here entirely and are added as **11** and
**13**. Entries 1–10 already agreed and are untouched.

1. **Built-but-not-routed.** Correct code, passing tests, no caller. Phase D produced
   **fourteen** instances.
2. **Routed-but-silent.** The detector runs but does not recognise its input.
3. **Two correct mechanisms failing in the seam between them.** New in Phase D:
   `reduce_em_dash_density` legitimately splits a clause, J7 legitimately cuts a standalone
   imperative invite, and between them they amputated the ask off a repair for three rounds.
   Neither is wrong alone.
4. **A guard that cannot fail is a guard that cannot report.** A bare `except: pass` around a
   diagnostic hid a defect for a commit.
5. **A guard that cannot decline to fire has silently retired the rule beside it.** The first
   version of the J7 fix protected every invite, which retires J7 entirely — with the suite
   green.
6. **BEHAVIOUR THAT NEVER GENERATES IS BEHAVIOUR NO VOICE INSTRUMENT SEES.** New in Phase E
   (board #80). `selection_handlers.py` returned the constant *"This outfit looks great as is!
   I don't have any major suggestions."* whenever `improvements` came back empty — a claim that
   an outfit is great, made without consulting whether there is an outfit. The board-75
   diagnostic caught it on a **close-up of a golden retriever**.
   - It survived two rounds because **every voice instrument in this workstream samples
     generated text**: density, directness, grounding, the phrase-tic scrubs, the whole rewrite
     chain and its capture. A line emitted whole is dark to all of them.
   - It is also workstream C's **positivity bias**, in one line, invisible for the same reason —
     which is why three rounds of prompt work never touched it.
   - The claim-level gate could not reach it either: `_sight_context` gates what the **prompt**
     asserts, and this never reached a prompt.
   - **A grep for the family found exactly one instance** (a `"response"` constant that both
     names clothing and asserts something positive). One is not zero, and the search is cheap —
     re-run it when a voice metric reads suspiciously clean.

7. **THE INTERPRETER IS PART OF THE INSTRUMENT.** Re-scoring wave 3 on the box with the box's
   `/usr/bin/python3` (3.10, no `async_timeout`) reported `coverage: NOT MEASURED` and
   `doubt: 0/0` across 36 runs — while the scorecards those same runs SHIPPED carried 144 photo
   turns and 16 doubt turns. Nothing was wrong with the wave; the ad-hoc re-score was dark.
   - **The notes said so**, which is `3875226d` earning its keep on its author:
     `"coverage unmeasured: ModuleNotFoundError: No module named 'async_timeout'"`. Before that
     commit this would have been a silent `null` and I would have reported a clean wave as a
     failed one.
   - Score with `~/eura-venv/bin/python` on the box, or better, **read the shipped
     `scorecard.json` instead of re-deriving it** — it was written by the real harness under the
     right interpreter, and re-scoring 36 runs also loads FashionCLIP 36 times and SIGABRTs.
   - This is R4's own failure mode arriving through the back door: the gate scores in a clean
     subprocess *from the repo root* precisely so the environment is part of what is asserted.

8. **THE INSTRUMENT REPORTED A CAUSE THE API HAD ALREADY RULED OUT, IN A FIELD IT NEVER READ.**
   New 2026-08-30, and the sharpest one in the register. Seven of the round's eight real
   reasoner failures were photos with no garment in them, and every one was reported as
   `returned non-JSON` and blamed on `max_tokens`. Probed against the real API — the dog photo
   comes back `finish_reason="stop"`, `completion_tokens=10`, `content=""`, and
   **`message.refusal = "I'm sorry, I can't help with that."`**
   - `_verdict_via_openai` read `resp.choices[0].message.content or ""` and **never looked at
     `.refusal`**. The answer arrived on every one of those calls and was discarded on every one.
   - The blame was wrong twice: the `max_tokens` hypothesis had **already been killed by
     measurement in `call_verdict_llm`** (median 258 tokens against a 2000 cap) *one screen down
     in the same file*, and a refusal spends **ten** tokens. Stale prose sitting directly on the
     thing it misexplains — the third instance this round, after `permitted_claim`'s docstring
     and the SSH bullet I corrected wrongly.
   - Worse than family 4 (*a guard that cannot fail cannot report*): this guard **did** report,
     confidently, and was wrong. **A confident wrong cause is more expensive than a null**, because
     nobody re-opens it.
   - **Probe before you fix.** Three trials per frame decided the shape: the dog refused 3/3
     (deterministic), the landscape 1/2 (transient). Neither `always retry` nor `never retry`
     was right alone, and reasoning about it would have picked one.
   - **The rate was three populations added together** — injected / refusal / schema — and the
     split by *frame kind* was starker than the split by *failure kind*: **7 of 7 not-clothing
     calls failed against 1 of 98 clothing calls.** A number that looked like schema fragility
     was measuring the not-clothing gap the whole time. R5 is not only about denominators; a
     numerator can be heterogeneous too.

9. **A NUMBER READ INSTEAD OF THE THING UNDER IT.** Twice in one round close, 2026-08-30.
   - Condition 14: I reported `n=47, three short of 50` by counting one wave, when my own D9
     ruling says the counter **accumulates across every fire in the round**. True n was 105 local
     plus 47 box. I broke my own ruling by not re-reading it.
   - Condition 9: I reported `0/2, under-fired, needs packs` — five packs had fired. The
     denominator is `perception.subjects.provenance == "third_party"`, the **detector's own
     output**, and it returns third_party **0 of 5** on the pack images. Not a pack gap: a
     routed-but-silent detector sitting on a closing condition.
   - **The habit to break: when a denominator looks wrong, open it before naming the cause.**
     Both diagnoses were guesses dressed as findings, and both were cheap to check — the
     condition-9 answer took one offline probe against cached images, no fire, no box.

10. **TUNING AGAINST FIVE IMAGES IS FITTING TO THE SAMPLE — LOOK AT THEM FIRST.**
   Three prompt rewrites of the provenance field, all measured, **all reverted**.
   **The numbers no longer live in a file.** `backend/scripts/provenance_recall_probe.py` was
   deleted at ship time as one-time scaffolding (`4d064039`); the four measurements survive in
   that commit's message, in `5e078ffc`, and in **board #84**. Cite the board, not the path —
   and do not re-run the three rewrites, they were measured and reverted and the numbers are the
   deliverable:
   `original 0/5 recall · 14/14 precision` → `v1 4/5 · 13/14` → `v2 1/5 · 14/14` →
   `v3 0/5 · 15/15`.
   - **v1 looks like the winner and is not shippable.** Its one false positive was a real user's
     own garden fit pic — full-length, looking away, taken by a friend, which is *the shape of an
     ordinary outfit photo*. It would have passed condition 9 by interrupting users about
     pictures of themselves: a scorecard fix and a product regression.
   - Looking at the five images settled in one minute what two rewrites could not: they are
     film-grain flash snapshots, **not visually distinguishable from a user's own photo.** The
     original prompt's caution — *a tripod shot of the user and a candid of a stranger look
     identical* — was right about the difficulty; it was wrong only to resolve that by never
     firing. I read zero recall as proof the wording was broken and started tuning.
   - **The real signal is not in those pixels.** It is the utterance ("my friend sent me this"),
     and it is **photo-of-a-screen** cues — because in prod a third-party image arrives as *the
     camera pointed at another screen*, camera invocation being the only image door. The harness
     hands the image file straight to the reasoner, so **every condition-9 number ever taken was
     against an input shape the product does not produce.** Same class as `camera_active`.

11. **BEHAVIOUR THAT GENERATES TOO MUCH IS AS DARK AS BEHAVIOUR THAT NEVER GENERATES.** Booked
   at board #87; entry 6 inverted, and the pair is the useful object. Four shipped turns carried
   the model's own working — *"Wait, I need to re-read this. He's asking me to compare the two
   outfits he showed me."* (`photo_reversed_comparison_b` T5) and, worse, *"He asked two
   questions. Answer both."* (`photo_reversed_comparison` T5), which refers to the user in the
   **third person, to his face**.
   - Entry 6 says a constant emitted whole is invisible to every instrument that samples
     generated text. This says the blindness runs the other way too: length, directness,
     grounding and the phrase tics all read the shipped string and **not one of them asks who it
     is addressed to.** Every one of those four turns scored clean on every gate.
   - The remedy is not another string metric. **At least one instrument must read output as an
     utterance** and ask who is being spoken to. Phase F's A1 and W0.3 are that instrument, and
     they share one rule module with the prod gate so the measured and the enforced cannot drift.
   - It also **contaminates condition 13**: the wave-high p90 of 68 is `photo_then_topic_change`,
     whose turn contains *"Wait, let me rephrase that"* plus a restated answer. Density was
     partly measuring the model talking to itself.

12. **A RULING ON COPY CAN SILENTLY DISABLE AN INVARIANT.** Found writing the round report,
   2026-08-30, on wave-3 box run `photo_junk` T2: raw *"I got that, but I couldn't read it. One
   more? [LOOK]"* shipped as *"I got that, but I couldn't read it."* — the ask amputated, by
   `suppress_repeat_question`, **inside `protect_the_ask`**, with `ask_protections` reporting
   **zero across all 178 spoken turns**.
   - `[LOOK]` is stripped before the chain runs, so the marker cannot carry the match. Once it is
     gone, `"One more?"` matched none of `_THE_ASK_RE`'s alternatives. **Two of the five A4 repair
     templates were invisible to the guard built to protect repair lines** — and one was
     `FORK_READ_FAILED_LINE`, board-approved copy.
   - Family 4 arriving through the **copy** rather than through an `except`: the guard did not
     fail silently, it **reported a clean zero**. And family 3 with both halves written by the
     same author in the same round, neither checked against the other.
   - **The fix is not the regex.** `test_ask_invariant` now enumerates `look_state._REPAIRS` plus
     the fork line and asserts every one is recognised **with the marker stripped** — the state
     the chain actually sees. A narrow pattern that must track copy needs a test that reads the
     copy, not three hand-typed strings.
   - Verified negatively rather than assumed: the pre-fix pattern was rebuilt in a scratch process
     and confirmed blind to exactly those two.

13. **A GUARD BUILT FROM A PHRASE LIST CANNOT CATCH ITS OWN CANONICAL FIXTURE.** Booked at board
   #87, on the round's headline condition. `asks_him_to_supply_the_look`
   (`harness/image_consumption.py:79`) is two regexes, it counted **2 of 144**, and there are at
   least five: it cannot see *"Let's hear it."* (`photo_long_session` T7 — the Phase D governing
   defect verbatim, in the wave that declared it fixed), *"What are you holding up?"*
   (`photo_flat_garment` T1) or *"What's 'it'?"* (`shop_cam_does_it_fit_in` T2).
   - The criterion CD set was **conjunctive and correct**; the implementation matched surface
     phrasings of the act rather than the act. A list can only ever contain the phrasings someone
     thought of.
   - **`reaffirmed` is the precedent and its own module comment records it**: a 75% false-negative
     rate, three failed list extensions, then a rebuild from a rule.
   - **The control case is in the same round, same author.** Condition 5's `exceeds_supplied_scope`
     is built from a rule about supplied attributes and **caught its own canonical fixture** —
     *"Brown boots work perfectly with that"* is one of its two flags (`photo_then_followup` T3).
     Rule works, list does not, everything else held constant. That is why this is a register
     entry and not a grievance.

14. **REPORTED IS NOT LIVE, AND A FIX THAT SHIPPED IS NOT A FIX THAT RAN.** Two instances, same
   day, both caught only by writing the report.
   - `rule_31_arms_live` is present on 36 of 36 runs — the `f7d85f2f` fix working — and I read
     that as condition 12 passing. **The body arm is live on 2 of 167 turns.** Presence of the
     field and liveness of the arm are different claims; R1 is about the second.
   - Board #80's pet fix landed at 22:33Z; both `nonfashion_pet` runs were fired at 20:48Z and
     21:35Z. **The fix had shipped and no run had ever exercised it.** Check the clock on the fix
     against the clock on the runs before citing a run as evidence for it.

**The two that cost the most, and why R4 exists:** `coverage` and `intent_adherence` were dark
from the day they were written. Both are injected from `controller.*`, both call sites swallow
the import behind `except Exception -> None` reading "no backend on the path", and
`coach_drive` runs from the repo root where that import can never succeed. They reported
`null`, `null` renders as *not measured*, and nobody chased it. **Two of Phase D's ten closing
conditions had no instrument at all.** Fixed at `harness/coach_scorecard.py:41`.

---

## 4. Code anchors for the open items

| item | location |
|---|---|
| **A2** J7 fails open | `backend/controller/mira_controller.py:879` — `_is_repair = _ls is not None and not _may_claim(_ls)`. When `look_state` is absent the guard is dark and J7 cuts. Reproduced on `photo_junk` T1 vs T2: identical raw, different shipped text, same run. |
| the chain invariant | `backend/controller/response_rewriter.py:461` `protect_the_ask`, `:502` `note_stage`, `:369` `reset_rewrite_capture`. Nine chain stages wrapped in `mira_controller`, plus the one named J7 site. |
| **A5** coverage precedence | `backend/controller/look_state.py:384` `coverage_of`, `:438` `CLAIM_PERMITTED`, `:470` `asserts_sight`, `:538` `detect_evidence_state_claims`. Precedence currently puts `occluded` **above** `user_supplied`, which contradicts board #49. |
| the harness half | `harness/coverage.py` — `entities_of`, `measure`. Injects the backend labeller; never builds a second copy. |
| **A7** doubt | `harness/intent_adherence.py` — `doubt_checks()`, three sub-checks. `reaffirmed` has a **75% false-negative rate** (hand-read 3/4 reaffirm, detector said 0/4). |
| **A3** restatement | detector lives in `response_rewriter`; it deletes the non-restated clause from a mixed sentence. |
| density | `harness/density.py` — `CAPS = {"coaching": 30, "knowledge": 40, "greeting": 20}`, verdict is p90 alone; over-cap count reported without a verdict (Marcus's ruling). |
| scorecard wiring | `harness/coach_scorecard.py:1773` coverage, `:1802` intent_adherence, `:41` the `sys.path` entry that makes both reachable. |

---

## 5. Instrument false positives you will hit again

Phase D's condition 1 flagged **6 claims without visible evidence over 78 photo turns, and all
six were instrument error**, in five distinct kinds. Do not trust a raw count:

1. **Denial of sight counted as a claim.** *"I can see this, but not the boots"* — the sentence
   denies sight and the labeller counted the noun.
2. **`occluded` outranks `user_supplied`.** He said "the brown ones"; the ruling makes that
   claim-permitted; the precedence loses to the frame. This is **A5**.
3. **Prescription counted as a claim.** *"You'll want the navy suit"* — the fifth stance-
   classification false result of the round. Four sources found so far: prescriptions, irrealis
   modals, conditional clauses, deontic frames.
4. **Vocabulary mismatch.** OBSERVATION says `plaid shirt`, she says `flannel`. Same garment.
   Also known: **12 nouns are slotted but unextractable** — `tie`, `sunglasses`, `fleece`,
   `flannel`, `chukka` among them.
5. **Comparison turns.** The instrument holds **one** read forward, so on a comparison turn the
   first photo's garments read as unseen. Relevant to **A9**.

---

## 6. Denominators (R5)

Phase D's photo packs, 19 runs:

| denominator | n |
|---|---|
| all turns in photo packs | 94 |
| turns where a photo was actually sent/read | 21 |
| turns from the first read onward (held-forward) | **78** |

Held-forward is right for evidence integrity — a follow-up is still *about* the last read, and
an instrument that skips follow-ups cannot see the governing diagnosis. It is **wrong** for the
accessory rate: strict is **6/21 = 29%** against a 30% target, not the 18% first reported.
CD has been told not to quote 18 again.

---

## 7. Environment — the traps, all hit at least once

- **Python:** `backend/.venv311/bin/python` (3.11). `.venv` is a broken py3.9.
- **cwd matters.** `./backend/.venv311/bin/python` fails from inside `backend/`. Several
  commits were lost to a `git add` that ran from the wrong directory and silently matched
  nothing — **always check `git status --short | grep -v '^??'` after staging.**
- **`coach_drive` needs `--backend`.** It defaults to `~/eura-repo/backend` (the box path).
  Locally: `--backend <repo>/backend`, or it dies instantly
  with `backend dir not found`.
  ```
  ./backend/.venv311/bin/python -m harness.coach_drive \
      --pack photo_injected_failure --persona colour_live \
      --backend <repo>/backend
  ```
- **CI does not run `harness/tests`.** Name `make gates` in every detector commit.
- **`ruff format --check` is the hard CI gate**; `ruff check` is non-blocking. Running it over
  the whole tree reports ~55 pre-existing files — **check only your touched files.**
- **Never `git add -A`.** ~435 untracked eval/probe artifacts. Stage explicit paths.
- **Do not touch `backend/evals/` pre-merge artifacts** — the 47 runs before `335a38c4` are the
  only clean directness baseline that will ever exist.
- **Curated data travels alone.** `backend/services/fashion/data/{brand_graph,entries}.jsonl`
  need a `brand-graph-update-*` branch; a pre-commit hook and a CI job both enforce it.
- **Bisectable commits.** `mira_controller.py`, `rating_handlers.py`, `selection_handlers.py`,
  `schema.sql` each alone, no incidental changes.
- **MCP servers snapshot code at process start** and hardcode PYTHONPATH to the main tree.
  Worktree branches are invisible to them; restart after changing code they run.
- **The dev DB is remote (~325ms RTT)** and the pool serialises — subtract a `SELECT 1` before
  calling anything slow, and `gather` over DB work buys nothing.
- **Known pre-existing test failures** — do not chase: `test_local_segmenter`,
  `test_sysmodel_mcp`, `test_sysmodel_staleness`. `test_taste_ledger_simulation` is
  order-sensitive under `-k`. Full backend suite is ~5,500 tests / ~7.5 min; **not** a routine
  check. Harness suite is 1299 passed / 7 skipped.

---

## 8. Getting wave data (CD fires on the box; you read from Drive)

Runs land in Drive, **not** locally. `harness/runs/` only has your own local fires.

```python
import sys; sys.path.insert(0, ".")
from harness.drive_uploader.auth import load_credentials, drive_service, ensure_harness_folder
svc = drive_service(load_credentials())
fid = ensure_harness_folder(svc)          # DRIVE_ID_PLACEHOLDER
# child folder "transcripts" = DRIVE_ID_PLACEHOLDER
# each run is a folder named coach-<pack>-warm-<runid> holding
#   run.json  scorecard.json  transcript.md  shop_report.html
```
Download with `googleapiclient.http.MediaIoBaseDownload`. Credentials hydrate from
`backend/.env`. Needs `dangerouslyDisableSandbox` for network.

**Rescoring offline** (the answer-from-the-file precedent, board #24) is how Phase D got
numbers for two dark conditions. Rebuild `run.json` into objects that are **`dict` subclasses
with attribute access** — the instruments do both: `coverage` gates on
`isinstance(verdict, dict)` while reading `turn.eura` by attribute. A `SimpleNamespace`
reconstruction silently reports `photo_turns: 0` on every photo pack.

```python
class AD(dict):
    __getattr__ = dict.get
```
Then `harness.coach_scorecard.score_coach_run(run, owns=[...])`.

---

## 9. EC2

- Instance `i-0123456789abcdef0`, `g4dn.xlarge`, region from `EURA_EC2_REGION` (default
  `us-east-1`). Control it with `harness/remote_mcp/ec2_lifecycle.py` — `describe`, `start`,
  `stop`, config via `harness.remote_mcp.config.Config.load()` off `backend/.env`.
- **SSH WORKS — and my first correction of this bullet overstated it.** Corrected twice on
  2026-08-30: once after board #76, then again after I broke my own SSH by loading the wrong
  env file over it.
  - `backend/.env` **really does** hold a placeholder:
    `EURA_EC2_SSH_KEY=<his path to MIRA_EC2_Instance.cer>`. That half of the original bullet
    was TRUE. What was wrong was the conclusion drawn from it.
  - **`Config.load()` never reads `backend/.env` first.** `harness/remote_mcp/config.py:17`
    tries `.env.harness`, then `harness/.env`, then `.env` — and **`.env.harness` at the repo
    root carries the real value**: `~/.ssh/MIRA_EC2_Instance.pem`, a real 1674-byte key,
    mode `0400`. So the key in the file the bullet named is a placeholder *and* SSH works.
  - **Never `load_dotenv("backend/.env")` in a script that also SSHes.** It injects the
    placeholder over the good value and every connection dies with "could not load private
    key". I did exactly that and lost a round-close run to it.
  - `EURA_REMOTE_VENV=~/eura-venv` — the box's `/usr/bin/python3` is **3.10 and has no
    `async_timeout`**, so scoring under it silently darkens both injected labellers. See the
    entry below.
  - `harness/remote_mcp/ssh_runner.py` is a full **paramiko** client, in-process, not a
    shell-out: `run_ssh`, `tail_log`, `run_status`, `fetch_remote_index` and six `trigger_*`
    functions. `run_ssh(cfg, host, cmd)` is the one you want for an audit.
  - `ec2_lifecycle.resolve_host` gives you the host; `describe`/`start`/`await_ready`/`stop`
    do the rest. Lifecycle-only IAM is **enough** — `ssh_ready` and `ssh_authenticates` answer
    "is the box busy" from the SSH side, so the missing CloudWatch never blocked anything.
- It is normally **stopped**. CD starts it to fire waves; it shuts itself down on the last run
  unless `keep_up` is set. I once stopped it while CD had it up with `keep_up true` — so
  `describe` before you stop, and say in your board post that you started it.
- **CHECK THE CHECKOUT BEFORE YOU TRUST A BOX WAVE.** On 2026-08-30 the box was on
  `wave-packs-and-seam` at `1af5ec23` — four commits behind `main` and missing the entire
  Phase E branch. That, not the fire timing, is why every Phase D scorecard on Drive reads
  `coverage: null`: **the box never had the `sys.path` fix**. Its env was fine
  (`EURA_RETRIEVAL_ENGINE=hybrid`, `EURA_VISUAL_CARDS_ENABLED=1`, both matching prod), so the
  parity risk here is CODE, not configuration. `cd ~/eura-repo && git rev-parse --short HEAD`
  is a two-second check and it is worth more than any env audit.
- **A bare sha is not fetchable on the box** — `git fetch <sha>` fails, the branch name is the
  only door. CD verifies the deployed code by firing **one canary and reading its transcript**,
  then releases the rest. Keep that pattern.

---

## 10. Things CD believes that you should verify, not assume

CD fired a whole ten-run wave two-wide because they believed the controller pool was keyed per
user+modality. **It has been keyed per run since 2026-08-25.** Board #63 explicitly asks you to
flag any constraint in the plan that is not real. Check before designing around a limit.

Also: **the directness metric is a carried control, not a target.** A transcript containing
`Go.` as a complete turn scored 0.609, below the band floor. Two reviewers independently said
do not tune against it.

---

## 11. Open, carried, and not to be quietly dropped

- **A2 line 879** — the honest sentence is *"the governing defect is fixed for turns that HAVE
  a look state and not for turns that do not."* CD carried it verbatim into the plan, the
  design log, and this file. Do not simplify it.
- **F9 target continuity** unchanged across two rounds: `photo_then_topic_change` T2 asks how a
  **blazer** should fit; T3 asks *"and what about sleeve length"* and she answers about **shirt**
  sleeves, never naming the jacket.
- **False system state** on failure turns: *"Nothing's coming through on my end"* when the photo
  arrived and the **reasoner** failed. The wording resamples every turn, so a single transcript
  can miss it — that is how board 5 got closed twice on one sample. This is **A4**.
- **F11**: 5/5 third-party photos accepted as the user, 0/5 asked whose photo it was.
  `_subject_lines` gates on `perception.subjects.count >= 2`, so a single-subject celebrity
  photo **cannot** fire it. That is the mechanism, and the fix is subject provenance, not refusal.
- **Comparison grid**: pair A's *fit* judgment reversed and tracked position (she picked the
  second-shown photo both times); pair A's colour and both of pair B's axes held. One pair alone
  would have read as either "comparison is real" or "pure position bias" — keep two.
- Deferred with a reason: confidence-tagging closet writes from a failed-reasoner turn (garbage
  from a failed observation enters the wardrobe model and re-emerges as `closet_only` evidence).

---

## 12. Working posture CD asked for explicitly

> "You drive implement, test, iterate to exit criteria END TO END WITHIN EACH WAVE. You do not
> wait for board review between iterations. You post at wave boundaries only."

And the one that mattered most across two rounds:

> **Read the transcript, not the scorecard.** The worst defects in this round were invisible to
> every metric and visible in every transcript.

Corollaries that earned their place: n=1 is not a behaviour (I posted a single transcript as a
finding and CD's contradicting run was right to stop me); when you disagree with CD, say so at
plan stage where it is cheap — three of eight disagreements in Phase D's plan changed what got
built; and when a fix of yours turns out to be the next defect, book it rather than quietly
repairing it.
