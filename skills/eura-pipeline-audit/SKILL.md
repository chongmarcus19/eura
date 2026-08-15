---
name: eura-pipeline-audit
description: Run Eura's nightly/daily reasoning-pipeline audit — sample outfit photos from Google Drive, pair each with two deliberately contrasting scenarios, run them through the six inspect stages (OBSERVATION, THE READ, THE ROOM, THE TASTE, THE CALL, COACHING) against two taste personas, and produce a flagged HTML report saved to Drive for Marcus and Wahab to review. Trigger whenever the user asks to "run the audit", "run the pipeline audit", "run the daily/nightly audit", "audit Eura's reasoning", "run today's photo batch", "check the pipeline on some photos", "run the differentiation test", or otherwise wants a batched, repeatable sweep of the perception pipeline across photos and scenarios with usage tracking. Also trigger for "resume the audit" or "continue the audit run". Do NOT use this for multi-turn conversational coaching tests (that is `eura-coaching-harness`), build-loop persona play (`eura-buildloop`), plan review (`eura-plan-reviewer`), or single-photo taste labeling (`eura-taste-label`).
---

# Eura Pipeline Audit

A batched sweep of Eura's perception pipeline across many photos and contexts, producing a report a human can skim in five minutes.

Every run answers four questions the founders cannot answer by staring at one photo at a time:

1. **Does THE ROOM actually reason about where he is going?** Same photo, two very different occasions — the situational read must change. If it does not, THE ROOM is decorative.
2. **Does THE TASTE actually know who he is?** Same photo, same occasion, two different taste identities — the ranked fixes must change. If they do not, taste is not reaching the output.
3. **Is OBSERVATION stable?** The garment read should stay steady across contexts. Drift means perception is being contaminated by downstream context it should not see.
4. **Does the pipeline handle different user intents?** Not every user asks "how does this look for X?" — some ask "should I buy this?", "what would you pair this with?", or "does this fit my style?" B-band scenarios test whether the pipeline adapts its assessment when the question changes, especially whether THE TASTE becomes the primary evaluator when there is no occasion to anchor on.

The report exists to make failures on those four questions visible without reading forty blocks of text.

---

## Core principle: the flags do the first pass

Nobody will read 40 pipeline outputs every morning. They will read a report where the failures are already circled.

So the deliverable is not "the pipeline output." It is **the pipeline output with differentiation already computed** — a grid where green means the stage behaved as designed and red means it did not, and the reviewer only expands the red ones. Build every run with that reviewer in mind: if a report requires reading everything to find the problem, it has failed at its job even when the pipeline underneath worked.

---

## Step 0 — Load state before doing anything

State lives in Drive so Marcus and Wahab share one history across two machines. A local file would fork immediately.

```
read_from_drive(filename="audit_state.json", folder="Eura Coaching Audit")
```

`found: false` is the expected first-run answer, not an error. On first run, initialize a fresh manifest (schema in `references/state-schema.md`) rather than stopping.

Read the state **before** selecting photos — the whole point of the manifest is that selection depends on what has already been tested.

---

## Step 1 — Select the batch

1. List the photo pool: `list_drive_images(folder="Eura Visual QA (pipeline)")` — 83 Reddit-sourced photos whose filenames encode their category prefix (`mens_casual_`, `mens_fit_issue_`, `casual_streetwear_`, `smart_casual_`, `business_office_`, `eclectic_`, `mens_formal_`, `layered_outerwear_`, `m3_*`, `fit_issue_`).
2. Run the selector script — it handles gender routing, stratification, usage-weighting, scenario pairing, and persona rotation deterministically:

```bash
python scripts/select_photos.py --photos photos.json --state state.json --count 10 --out batch.json
```

Write `photos.json` (the filename list from the MCP) and `state.json` (the manifest, or `{}` on first run) to disk first. The script picks a gender, filters the pool to it, picks photos from under-tested categories first, breaks ties by lowest usage count, assigns each photo two scenarios, and picks the two personas whose turn it is.

### Gender-matched routing — one run is one gender

Running a male persona against a women's outfit photo produces garbage data: the pipeline will coach it, but every stage is fighting irrelevant inputs and the report looks like a pipeline failure that is not one. So the run picks a side and stays on it.

- **Which gender**: `--gender male|female` forces it. Left off, the selector alternates from the gender of the last entry in the manifest's `runs` log, defaulting to male when there is no last run.
- **Which photos**: male sees `mens_` prefixed photos; female sees `womens_` prefixed photos. Filenames that encode no gender (`casual_streetwear_`, `smart_casual_`, `eclectic_`, `m3_*`, …) are **ambiguous**, and `--ambiguous` decides who sees them — it defaults to `male` because today every neutral-prefixed photo in the pool is a men's outfit with a gender-neutral filename. Pass `--ambiguous both` only once the pool actually holds unisex photos.
- **Which personas**: each gender has its own three-pair rotation and its own index in the manifest (`male_rotation_index` / `female_rotation_index`). Only the gender that ran advances. Pairs and reasoning are in `references/personas.md`.
- **Empty selection is a hard stop.** A female run today selects zero photos, because no `womens_` photos exist in the pool yet. The script exits non-zero and names the filter that emptied it rather than writing a zero-photo batch that looks like it worked. When that happens, either the women's photos have not landed yet or the wrong gender was requested — do not work around it with `--ambiguous both`.

Adding women's photos is Marcus and Wahab's job, using the `womens_` prefix to mirror the existing `mens_` convention. The selector already classifies `womens_casual_`, `womens_smart_`, `womens_formal_` and `womens_fit_issue_` so stratification works the day they land.

Scenario pairing: ~70% of photos get a standard formality-contrast pair (low vs high band), ~30% get a mixed pair (one standard + one B-type prompt). The mix rate is configurable: `--mix-rate 0.5` for more B-type coverage, `--mix-rate 0` to disable them entirely. For the first few runs with B-type prompts, consider `--mix-rate 0.5` to get enough data to calibrate, then settle to `0.3`.

**Why a script rather than choosing by hand:** selection must be reproducible and must not drift toward whatever photos are interesting today. The manifest only means something if the sampling rule is stable.

Show the user the batch before running it — the run's gender, ten filenames, their assigned scenarios, and the two personas with their one-line taste summaries. This is the last cheap moment to say "not those."

---

## Step 2 — Seed the personas

Two personas per run, drawn from the six-persona roster in `references/personas.md` — both from the same gender as the batch, chosen by that gender's rotation. The selector already picked them and wrote them into `batch.json`; do not substitute by hand. Seed both before running any photo:

```
set_profile(user_id="test_audit_jordan", taste_identity={...}, known_facts={...}, owns=[...])
```

**Record the `resolved_uuid` each call returns.** `inspect_taste` and `inspect_call` query the
users table by UUID and reject the readable slug outright
(`invalid input syntax for type uuid`). Seed with `test_audit_jordan`, then pass the UUID to the
inspect tools. Store both in the manifest under `persona_uuids` so a resumed run does not have to
re-seed just to recover them.

Copy the seed blocks from the reference file verbatim. The personas are pinned — editing a taste string mid-history makes every prior run incomparable. If a persona genuinely needs to change, add a new one to the roster and retire the old one rather than rewriting it.

`user_id`s must start with `test_`. Use the exact ids in the roster so the manifest can track per-persona history.

---

## Step 3 — Run the pipeline

**Carry `gender` from `batch.json` into `run.json`.** No script writes `run.json` — you assemble it — and three things downstream read that field: the report's women's caveat, the `gender` recorded on the manifest's run entry, and the next run's alternation. Drop it and the caveat silently never renders and the following run's gender choice falls back to male.

For each photo × scenario, call the six inspect tools on `eura-board`.

**Pass identical `occasion`, `weather`, and `said` to every stage.** The underlying run is shared across all six tools and keyed on those arguments — calling OBSERVATION bare and then THE ROOM with an occasion pays for two full runs and compares two different runs. Matching arguments is the entire reason the stages are comparable.

Per photo × scenario:

```
inspect_observation(image, occasion, weather, said)
inspect_read(image, occasion, weather, said)
inspect_room(image, occasion, weather, said)
  then per persona:
inspect_taste(image, user_id, occasion, weather, said)
inspect_call(image, user_id, occasion, weather, said)
inspect_coaching(image, user_id, occasion, weather, said)
```

OBSERVATION / READ / ROOM do not take a `user_id` and are shared across both personas — run them once per photo × scenario, not once per persona. Only TASTE, CALL, and COACHING are per-persona.

That is 20 contexts × 3 shared stages + 40 per-persona cells × 3 stages = **180 calls**, and the first call on a new photo+context pays a full upstream run (~35s). Expect 30–50 minutes.

### Attach the Drive link on each photo

When building the run's photo entries, attach `drive_link` alongside `filename` and `category`:

```json
{
  "filename": "mens_casual_office_look_18.jpg",
  "category": "mens_casual",
  "drive_link": "https://drive.google.com/drive/folders/DRIVE_ID_PLACEHOLDER",
  "scenarios": [...]
}
```

The link points at the source folder for the photo pool — clicking a photo filename in the report opens the Drive folder so the reviewer can see what OBSERVATION was reading from. The folder link is the same for every photo in the pool; use the id from `list_drive_folders` and reuse it across all photos in the run. If a per-image direct URL is available (from a prior `save_to_drive` call or similar), prefer that. If no link is available, omit the field — the report handles both cases and just renders the filename as plain text.

### Persist incrementally — this is not optional

After **each photo completes** (all 2 scenarios × 2 personas × 3 per-persona stages), append its results to the local run file and push a checkpoint:

```bash
python scripts/build_report.py --run run.json --checkpoint
```

then `save_to_drive(filename="audit_<date>_partial.json", content=..., folder="Eura Coaching Audit")`.

A 140-call run will often exhaust context before it finishes. Checkpointing turns that from "lost the run" into "resume in a fresh chat." Never batch all photos and save at the end.

### Resuming

If the user says "resume the audit," read the newest `audit_<date>_partial.json` from Drive, identify which photos already have complete results, and continue from the first incomplete one. Do not re-run completed photos — the upstream cache may have expired and you would be paying full price for data you already have.

---

## Step 4 — Build the report

```bash
python scripts/build_report.py --run run.json --state state.json --out audit_<date>.html --state-out state_updated.json
```

The script computes the differentiation flags and emits self-contained HTML. It does not need network or an LLM — the flags are text-similarity arithmetic, deliberately, so the same inputs always produce the same colors.

**Token cost warning.** `save_to_drive` takes content as a string, so the report round-trips
through context on its way to Drive — roughly 5k tokens for one photo and 25k+ for a full ten.
On a long run that alone can be what exhausts context. Compact the HTML first
(`re.sub(r'\n\s*(?=<)', '', html)`) and write the report as the last action of the run. If this
becomes a recurring tax, the fix is a `save_local_file_to_drive(path, folder)` tool on
`eura-board` — the MCP is local and the script already wrote the file to disk, so the string
round-trip is avoidable entirely.

Then save both artifacts:

```
save_to_drive(filename="audit_<YYYY-MM-DD>.html", content=<html>, folder="Eura Coaching Audit")
save_to_drive(filename="audit_state.json", content=<updated manifest>, folder="Eura Coaching Audit")
```

Reports are date-stamped so they accumulate. The manifest keeps one name so it cannot fork into ten copies.

**Do not skip the manifest write.** A run that produced a report but did not update usage counts will cause the next run to re-select the same photos, and the coverage tracking silently becomes fiction.

---

## Step 5 — Report back in chat

Give the user a short verbal summary alongside the Drive link — not a recap of the report, a read of it:

- How many cells came back red, and on which stage
- The single most interesting failure, named specifically ("THE ROOM gave the same bridge for a 38°F client dinner and a 72°F casual Friday on `mens_casual_office_look_18`")
- Coverage note if a category is running dry

Then stop. The report is the artifact; the chat is the pointer to it.

---

## Interpreting the flags

The script emits three flag types. What they mean and what a red actually implies:

**Scenario differentiation** (per stage, comparing Scenario A vs Scenario B on the same photo and persona). Expected behavior differs by stage — the script already encodes this, but you need it to explain a result:

| Stage | Expected across scenarios | Red means |
|---|---|---|
| OBSERVATION | Nearly identical | Perception is contaminated by occasion context it should not see |
| THE READ | Identical *structure* | The craft verdict changed with occasion — mechanics statuses or break count moved when only the setting did |
| THE ROOM | Substantially different | The situational layer is not reasoning; it is emitting boilerplate |
| THE TASTE | Moderately different | Fixes are not being re-ranked for the setting |
| THE CALL | Often different | The verdict is not moving with occasion fit |

THE READ is scored on **structure, not prose** — mechanics statuses, break count, aesthetic tags.
Measured against the live pipeline it rewrites its assessment prose word-for-word differently on
every call while reaching the identical verdict, so text similarity reads ~0.10 on a stage that did
not actually change its mind. It also carries `occasion_floor`, which legitimately flips pass/fail
with the occasion. Scoring the whole block would flag the stage for working correctly.

Note the inversion: for OBSERVATION and THE READ, *high* similarity is green and low is red. For THE ROOM, low similarity is green and high is red. A green OBSERVATION and a green ROOM mean opposite numbers.

**Taste differentiation** (THE TASTE only, comparing Persona 1 vs Persona 2 on the same photo and scenario). High similarity is red — two people with genuinely different taste identities getting the same ranked fixes means the taste layer is not reaching the output. This is the flag that most directly tests Eura's core differentiator, so treat a red here as more serious than a red elsewhere.

**Exception — pairs containing Sam.** Sam's confidence is 0.35, below the `>= 0.5` gate the coaching path applies to the taste identity block, so she is coached taste-blind by design (full reasoning in `references/personas.md`). A pair containing her compares an injected identity against a suppressed one, which makes a difference close to guaranteed — so her taste-differentiation flag is not diagnostic the way a strong-vs-strong pair is. Read Elena × Priya for the real women's differentiation signal, and read Sam's runs as a degradation test instead.

THE CALL is deliberately excluded. It is derived arithmetic over THE ROOM's `occasion_fit` and THE
READ's worst break severity, and neither input is persona-aware — so the verdict is identical
across personas by construction and scoring it would fire a guaranteed red on every photo forever.
Worth knowing as a product fact, not just a scoring detail: two users with opposite taste
identities get the same yes/almost/no on the same photo and occasion. Taste shows up in the fixes,
never in the verdict.

**B-type scenario pairs** (standard + B-type on the same photo). When one scenario is a standard "how does this look for X?" and the other is a B-type ("should I buy this?", "does this fit my style?", etc.), the differentiation scoring works naturally — the contrast is between prompt types rather than formality levels. Expected behavior:

| Stage | Expected | Notes |
|---|---|---|
| OBSERVATION | Same (green) | Same photo, same garments regardless of user intent |
| THE READ | Same (green) | Craft assessment is intent-blind |
| THE ROOM | Different (green) | Completely different framing — one has occasion context, the other may not |
| THE TASTE | Different (green) | Different intent reshapes what taste-relative coaching surfaces |
| THE CALL | Often different | Standard has occasion + craft verdict; B-type may lack occasion anchor |

For B1 and B4 (no occasion), THE ROOM should fire `needs_clarification` — this is **correct behavior**, not a failure. It means the stylist is asking rather than guessing, which is exactly what the probe tests. A confident fit verdict on a B1/B4 scenario is a finding: the pipeline is inventing an occasion that was never stated.

The taste differentiation flag is **most meaningful on B4** ("does this fit my style?"). Two personas with different taste identities should get completely different answers to "is this me?" If they do not, the taste layer is not reaching the output — and this is the single most important thing for Eura's core differentiator.

**Internal consistency** (within one cell). Flags when OBSERVATION's garment list and THE READ's critique disagree — READ critiquing a garment OBSERVATION never saw, or contradicting its fit description. This catches pipeline incoherence that per-stage flags miss.

Flags are **directional, not ground truth.** They are string-similarity arithmetic over LLM prose; a stage can rephrase heavily while saying the same thing (false green on ROOM) or say genuinely different things in similar words (false red). Say so when reporting. The flags are a triage tool that decides what a human reads, not a verdict.

---

## Scenario bank maintenance

The bank in `references/scenarios.md` starts at 15 templates. It should grow — a bank that never changes stops finding new failures once the pipeline learns its shape.

**Propose a new scenario when a run surfaces a gap**, not on a schedule. Concretely, propose one when:

- A photo produced green flags on every stage across both its scenarios — the pair was not contrasting enough to stress anything, so propose a scenario that would have.
- A red flag appeared and the obvious follow-up question needs a context the bank does not contain (e.g. ROOM failed on an indoor/outdoor boundary and the bank has no ambiguous-venue scenario).
- Coverage skews — the run assigned the same three templates repeatedly because the formality-contrast rule had nothing else to reach for.

Propose it in chat with the reasoning, and only append it to `references/scenarios.md` once the user agrees. Never silently expand the bank: the scenario set is part of what makes runs comparable over time, and a bank that grew on its own makes an old report unreproducible.

---

## Reference files

- `references/personas.md` — the six pinned taste personas (three male, three female) with exact `set_profile` seed blocks, the gender field, and the rotation tables. Read before Step 2.
- `references/scenarios.md` — the 19-template scenario bank: 15 standard (formality bands L/M/H), 4 B-type (browse/buy prompts), plus the unstated-occasion probe. Read before Step 1 (the selector script reads it too).
- `references/state-schema.md` — the manifest structure, what each field tracks, and the first-run initialization block. Read at Step 0 when `found: false`.

## Scripts

- `scripts/select_photos.py` — gender routing, stratified usage-weighted photo selection, scenario pairing, persona rotation.
- `scripts/build_report.py` — differentiation scoring and self-contained HTML generation.

Both are dependency-free standard-library Python. Read their `--help` before first use in a session.
