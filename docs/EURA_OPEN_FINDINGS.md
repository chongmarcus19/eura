# EURA — Open Findings Ledger

**Purpose:** the place for things we *noticed* but have not fixed, decided on, or assigned. Not a bug tracker, not the DESIGN_LOG.

- **DESIGN_LOG** = decisions we made and stand behind.
- **Board** = live discussion, gets archived, findings buried in it are effectively lost.
- **This file** = findings that outlived the round that found them and have no owner.

**Protocol (low ceremony or it won't get used):**

1. When CD or CC surfaces a finding that is out of scope for the current round, it goes here as one row. Do not fix it, do not debate it, just park it.
2. CC appends a `PARKED:` line to its board post whenever it adds a row, so the board stays the index and this file stays the content.
3. Nothing leaves this file except by being fixed (link the PR) or explicitly killed (say why).
4. Marcus triages on a cadence, not on interrupt. Rows are allowed to sit.

**Canonical copy:** `docs/EURA_OPEN_FINDINGS.md` in the repo (git-tracked, reaches Wahab and CC). This project copy is the read surface for Claude Desktop.

**Severity:** P0 = actively breaking something in prod. P1 = invalidates signal we are making decisions on. P2 = real gap, no fire. P3 = footgun / papercut.

---

## Open — P0

### F-001 · Session ID propagation is null in production
**Source:** standing debt, pre-dates this thread · **Owner:** UNOWNED

CLM requests show `session: None` in production. This breaks the entire memory pipeline — no distillation, no Tier 1 load, no known_facts accumulation, no taste identity extraction. Every "memory is the moat" claim is unverified in prod.

*Why it's still here:* it has been on the debt list across multiple rounds without an owner. It is the loudest unowned item in the project. Flagging it as the single row most worth taking off this list.

---

## Open — P2 (real gap, no fire)

### F-026 · `services/outfit_candidates/` is now fully orphaned (511 lines, tracked)
**Source:** post-TestFlight repo cleanup, 2026-09-08 · **Owner:** UNOWNED

`discovery.py` (164) + `preferences.py` (148) + `selector.py` (190) + `__init__.py` have **zero
importers**. The cleanup deleted its last three reachers (`collage_render.py`,
`scripts/test_collage_quality.py`, `scripts/test_outfit_candidates.py` — the last of which could
not even import). The only surviving mention repo-wide is a prose comment at
`services/mart_cache/pipeline.py:15`.

Beware two false positives when checking this: `methods/retrieval.py:466` **defines its own**
`get_user_preferences`, and `format_outfit_candidates_toon` lives in `utils/toon_encoder.py`.
Neither is this package.

*Not a regression:* it was already reachable only from dead scripts, so it is equally dead
before and after — the cleanup just made that unambiguous. `selector.py` self-describes as
"placeholder logic — the REAL selector lives in `methods/generation/*`", which is why it belongs
with the deferred generation/inspo bundle rather than in a mechanical delete.

### F-027 · `visualize_outfit` is a dangling client/server contract
**Source:** post-TestFlight repo cleanup, 2026-09-08 · **Owner:** UNOWNED

`frontend/src/hooks/useEuraSidecar.ts:667` sends
`{ type: "visualize_outfit", item_ids, mannequin_gender }`. `backend/api/routes/hume.py:268`
admits it into `INBOUND_TYPES` and `:312` handles it — with a single `logger.info` and nothing
else. The renderer it was named for (`methods/visualization.py`, `services/visualization/`) and
every mannequin asset that `mannequin_gender` selected are now deleted.

*Checked:* that branch has been **log-only since the commit that mounted the CLM routes**
(`a0e59f8a`) — it never called the renderer. So the deletion broke nothing; the app has been
sending this message into a void the whole time. `mannequin_gender` in particular has never
selected anything.

*Why it is parked and not fixed:* removing it means editing `api/routes/hume.py`, which is on
the **"Do Not Modify Without Explicit Ask"** list in CLAUDE.md (production CLM endpoint). Both
ends should go together — the `sendJSON` call, the `INBOUND_TYPES` entry, and the branch.

---

## Open — P1 (invalidates signal)

### F-025 · The brand-graph vouch rate is zero, and the gate that produced it is gone
**Source:** post-TestFlight repo cleanup, 2026-09-08 · **Owner:** UNOWNED

`backend/services/fashion/data/brand_graph.jsonl` is 156 rows: **105 `unvetted`, 51
`cc_generated`, 0 vetted.** No row has ever carried `vetted_by`/`vetted_at`. The hand re-vet
(`python -m services.fashion.brand_provenance --list` is the worklist) has not started.

Separately, the mechanism that was supposed to force the vetting is no longer in place. The
documented gate was "PRs #215 and #246 stay open until a human has vetted the additions" —
**both PRs are now closed.** What survives is the `.githooks/pre-commit` hook and the CI
**Curated Data Guard** job, which enforce *data travels alone*; neither asserts that a human
ever looked at a row.

*Why it invalidates signal:* product docs describe founder-authored Tier 1 brands as the primary
commerce moat, and the vouched-vs-open-discovery split is the architecture of Intent A. With a 0%
vouch rate, "vouched" is a schema field with no human behind it — and the mart gate config was
validated against a graph in exactly this state. Any claim resting on tier-1 quality is currently
resting on `cc_generated` and `unvetted` rows.

*Not a cleanup item:* the cleanup only corrected the CLAUDE.md text that still described the
closed-PR gate as live. Deciding what replaces it is the actual work.

---


### F-002 · Existing harness runs have never tested vision
**Source:** board #769 · **Owner:** UNOWNED

`camera_result` is scripted text, a monkeypatched scorer, and a 1x1 stub PNG. The `eura-buildloop` skill and every existing coach run use that path. `set_camera` sets phone registers (available/declined/open/phone_connected), not an image.

*Blast radius:* any coaching grade from a run that involved a "camera read" was grading Eura's reaction to scripted text, not to pixels. Rounds 1–6 persona grades on camera scenarios need re-baselining before they are cited again. Three real image paths do exist (`board_mcp.load_image`, `send_message(verdict_photo=)`, `visual_qa_service`) — the buildloop skill just doesn't use them.

### F-003 · Persona driver model changed under running work
**Source:** board #769, PR #607 · **Owner:** Marcus (awareness)

The shared box now serves `qwen3-vl-8b`, not `qwen3-8b`. vLLM rejects an unserved model name, so anything pinned to the old name 404s — hard break, not degradation. Rollback unit preserved at `/etc/systemd/system/vllm-qwen3.service.bak-textonly`.

*Action:* re-baseline any coach/mart run from this week before treating it as signal.

### F-004 · Eura has no concept of price
**Source:** board #769 · **Owner:** UNOWNED (deliberately not fixed)

No price field on `SubjectBlock`. Zero mentions of budget / price / afford anywhere in `services/reasoner/`. `budget_tier` lives only in the mart layer and never reaches THE READ, THE ROOM, THE TASTE or THE CALL. "Found this for $298, worth it?" arrives only as free text inside `utterance`.

*Deliberately parked:* adding a price field to serve the review harness would be building the product through the test harness. The should-I-buy arm measures it as-is; the transcript is informative either way. Revisit as a product decision, not a harness decision.

*Direct conflict with:* principle 18, "Taste ≠ budget — old-money taste + student budget gets the look at the right price." That principle currently has no machinery behind it in the reasoner.

### F-005 · Prior-turn context never reaches the verdict
**Source:** board #769 · **Owner:** UNOWNED

`situational_context` (recent user turns) reaches the SITUATION layer only — explicitly never B or C. Anything the user said in an earlier turn is invisible to the verdict.

*Why it may be a bug and not a design choice:* it means "I'm wearing this to the interview I mentioned" gets no interview floor applied at verdict time. The harness works around it (state cost in the same turn as the photo), but the workaround is hiding the gap rather than measuring it.

### F-021 · A clean `yes` on a photo turn hands off to the prod scorer, which can serve an error
**Source:** board #772, first live review run · **Owner:** UNOWNED

Observed live, `test_audit_jordan`, run `20260819T070805Z`. The persona sent a photo; the reasoner returned `disposition: "yes"` with a matching `verdict_frame_hash`. The user got: *"I'm having a temporary hiccup. Can you try that again in a moment?"*

The chain, traced in code rather than guessed. `_fork_improvement_answer` passes `verdict_present` and `_verdict_matches_frame`, then hits its own guard: a clean `yes` carries no `fit_block.fixes`, so `handed` is empty and it returns None **by design** ("Fall through rather than invent a second wording"). `suggest_improvements` then finds a frame present and no prior rating, calls `_handle_outfit_rating`, and the prod scorer throws — `rating_handlers.py:1568` → `format_error_response("api_error")`.

*So the reasoner worked, handed off deliberately, and the handoff target fell over.* This is a PROD path: a real user whose outfit reads `yes` and who asks what to change reaches the same branch.

*NOT yet established:* the exception itself. Needs one repro with full logging — a transient OpenAI failure and a real scorer bug want opposite fixes, and nobody should act on this row before knowing which it is.

### F-022 · The verdict never reaches the coaching prompt (`verdict_active` False on every turn)
**Source:** board #772, first live review run · **Owner:** UNOWNED

Same run, all six turns: `verdict_active: False`. On the photo turn `verdict_disposition` is `"yes"` and `verdict_frame_hash` is set, so the artifact is on state and the fork's own frame guard passed inside `_fork_improvement_answer` — but the prompt-assembly gate still reported the verdict section inactive.

*Why it matters beyond one run:* `verdict_active` is the field that separates "the fork ran and coaching used it" from "the fork ran and coaching never saw it". If it is False whenever a verdict exists, every reasoned-coaching claim is unverified in the same way F-001 leaves memory unverified.

*May not be a bug.* The docstring says False is correct BY DESIGN when the held read's frame differs from the live frame. Turns 3–6 carry turn 2's stale hash, so False is arguably right there — but turn 2 itself is not explained by that. Trace the gate before touching it.

### F-006 · Knowledge selector floor sits below the noise peak
**Source:** standing debt · **Owner:** UNOWNED, gated on B1

`min_score = 0.08`, but the selector's own docstring puts noise topics peaking around 0.10 and legitimate queries at 0.13–0.29. Loose vibe-overlap noise clears the floor. Diagnosed via the B1 on/off diff; fix was gated on B1 results and B1 has not been reported back.

---

## Open — P2 (real gap, no fire)

### F-007 · Product photos are read as outfits on a body
**Source:** board #769 · **Status:** in scope for review-harness v1

`compute_verdict_from_photo` hardcodes `subject_type="worn_outfit"` and `provenance="camera"`. `SubjectType` already has `product_record` and it is unused. A flat-lay product shot sent through that path today is read as a worn outfit.

*Being fixed in the review-harness v1 plan.* Row stays until the PR lands, then closes.

### F-008 · Image bank has no tagging
**Source:** board #769 · **Owner:** UNOWNED

Drive returns `{name, modified, id, link}`. No captions, no taste/body/item tags. Classification is `categorize()` on the filename prefix — gender × formality only. `image_provenance.json` holds exactly one file entry, so it is not a label bank.

*Consequence:* taste-matched persona↔image pairing does not exist. v1 pairs on gender × formality and nothing else.

### F-009 · Women's coverage is thin across both banks
**Source:** board #769/#770 · **Owner:** accepted for v1, flagged in report

On-body pool: 23 of 83 photos are women's (womens_smart 13, womens_casual 6, womens_fit 3, womens_formal 1). Catalog gender is validated so the item side is fine.

*Accepted:* v1 ships a thin women's arm and flags it in the report rather than holding the release. Reversible.

### F-010 · `local_products` is dark in prod with no decision attached
**Source:** board #770 · **Owner:** UNOWNED

18,841 rows, 20 vouched brands, all three `SHOPIFY_*` flags off. Wahab found two of the three prod vars were misnamed (missing trailing D) and therefore never read by the code at all — naming fixed, flags still off.

*Open question nobody has answered:* is this mirror meant to come back on, or is the Catalog MCP (`EURA_RETRIEVAL_ENGINE=hybrid`) the permanent path and this is dead weight? It has been sitting in an undecided state long enough that CC proposed building on it by mistake.

### F-023 · One photo is scored twice on the improvements path
**Source:** board #772, first live review run · **Status:** evidence for the token-reduction round

On the F-021 path the photo is read by the reasoner (`run_ab` + `run_c`) AND again by the prod scorer inside `_handle_outfit_rating`. Measured on the live run: `perception` 1,583 in, **`verdict` 24,285 in**, `fit` 2,721 in — plus a second full vision call the token accounting above does not even see, because the prod scorer is not a `PhaseRun`.

*This is CD's token-round hypothesis 2 ("are we paying for the same pixels more than once?") with a transcript behind it rather than a theory.* Hand it to that round rather than fixing here: the fix is a routing decision about which brain owns a clean `yes`, not a cost tweak.

### F-011 · Brand graph taste_directions mis-tagged
**Source:** standing debt · **Owner:** UNOWNED, deferred

Nautica, Red Wing, Wrangler mis-tagged in `taste_directions`. Audit identified as higher-leverage than sourcing new brands; deferred behind the look-resolution system and never picked back up.

### F-012 · Mounted closet REST routes contradict "never user-facing"
**Source:** standing debt · **Owner:** UNOWNED

`api/main.py:442` mounts closet routes. The internal closet's core product decision is that users never see, manage, or interact with an item list. Live routes are a standing contradiction of that — either resolve as part of the closet dispose or fall back to a fresh `wardrobe_items` table.

### F-013 · Model router bypassed at some call sites
**Source:** standing debt · **Owner:** UNOWNED

Some call sites read env vars directly instead of routing through `model_router.py`. Means a model swap is not a single-point change — exactly the failure mode F-003 just demonstrated live.

### F-014 · LLM judge is text-only and sounds visual
**Source:** standing debt · **Owner:** vision deep-check planned

The look-resolution judge receives only product titles, brands and prices, then produces visual-sounding critiques via brand-association priors rather than pixel-level observation. The deterministic grader shares the blind spot; the judge masks it in fluent prose.

### F-015 · `clothing_gender` lane is a no-op
**Source:** standing debt · **Owner:** blocked on frontend

Prompt rule is live but reads a known-fact that onboarding does not write. No-op until the frontend ships the onboarding write.

---

## Open — P3 (footguns)

### F-016 · Two Drive folders one character apart
**Source:** board #769 · **Owner:** UNOWNED

"Eura Visual QA (pipeline)" (83 photos, the audit's on-body pool) vs "Eura Visuals QA" (the MMS folder). Also "Eura Test Images" (26, local taste-calibration set) which is *not* the audit pool despite reading like it.

**Do not rename either.** `PHOTO_FOLDER` and `EURA_TEST_IMAGES_FOLDER_ID` are pinned to them. CC has already mixed these up once.

### F-017 · Drive folders must be created through the API
**Source:** board #769 · **Owner:** documented, recurring

On `drive.file` scope a hand-made folder is invisible to every tool and **fails silently**. Humans dropping files into an API-created folder afterwards works fine — that is how the 83-photo pool is fed.

*Recurring:* this has now bitten twice (the original visual-QA lesson, then again on the item bank). Belongs in the harness README, not just here.

### F-018 · Mart feed cards are strings, not objects
**Source:** board #767 · **Status:** named as the next mart task

`mart_surface` returns `feed_digest.items` as plain strings (`'[look] Rugged-Casual Fall'`). `extract_cards()` correctly returns `[]`. `report=True` / `show=True` are untried and may return full card objects.

**Do not loosen `_looks_like_card`** to accept anything — that manufactures cards.

### F-020 · `data/audit_photos/` is empty, so two runners cannot run at all
**Source:** board #772 · **Owner:** UNOWNED

`harness/phase2/seeds.py` pins `VALIDATED_NEAR_MISS = "data/audit_photos/casual_streetwear_heatwave_gone_for_now_01.jpg"` and `backend/scripts/room_matrix.py` expects `data/audit_photos/audit_manifest.json`. The folder is EMPTY in a fresh checkout and nothing in the repo populates it.

*Consequence:* `phase2` raises FileNotFoundError inside `compute_verdict_from_photo` on its first photo turn rather than reporting a missing fixture, and `room_matrix.py` cannot start. Neither failure names the real cause.

*Related fix already landed:* `verdict_photo` now accepts a Drive filename, so new callers are machine-independent. The two existing runners still point at the empty local folder — either populate it, or repoint them at the Drive pool.

*Update 2026-09-08 (post-TestFlight cleanup):* Marcus's local checkout had a populated `data/audit_photos/` (98 MB, 63 files) that a fresh clone never gets. **The cleanup deleted it**, so this machine now matches the fresh-checkout state the finding describes. Nothing was lost that git held — the folder is gitignored, and the photos are in the Drive pool — but if `phase2` or `room_matrix.py` used to run here and now does not, this is why. It strengthens the case for repointing both runners at Drive rather than re-downloading into a gitignored folder. Note also that 63 of these photos ARE in git history (committed in `2ec337e2` and `e1f98f8f`) and are targeted by the pending history rewrite.

### F-019 · Non-engagement is not tracked
**Source:** standing debt · **Owner:** UNOWNED

The outcome window expires silently after 3 turns. A suggestion the user ignored is indistinguishable from one that was never surfaced. Means "rejected" is measurable but "landed with a thud" is not.

---

### F-024 · A third wall-clock assertion that can measure the runner
**Source:** full-suite run 2026-08-22 · **Owner:** UNOWNED

`test_retrieval_concurrency.py::test_limiter_is_engaged_on_the_real_client_path` failed once in a
full local suite and passed 5/5 immediately after in isolation, on identical code. It asserts
`elapsed >= interval * (n - 1) * 0.9` across six threads with a 20ms interval — the same shape as
the two flakes fixed in `e469fd29`, which that commit's own message describes as "a red CI that
carries no information is one people stop reading."

*Why it is a row and not a fix:* the run was captured with `| tail -5`, so the traceback was
discarded and it is unknown WHICH assertion failed — the timing lower bound or the deterministic
`client.max_inside == 1`. Those want opposite fixes. Reproduce with the traceback kept before
changing anything; a test edited on a guess about its own failure is how a real limiter regression
gets silenced.

---

## Closed

*(move rows here with the PR that closed them, or the reason they were killed)*

---

## Recurring lesson worth not re-learning

**A third door on the same failure, found 2026-08-19.** The pattern is not only fakes with wrong signatures. It is any belief about an interface that the test suite is structurally unable to falsify:

1. *A fake with an imagined signature* (#767) — three mart failures.
2. *A dark data source* (#770) — building on `local_products`, which prod does not read.
3. *A dependency whose setup its own stub hides* (#612) — every Drive test stubs Drive, so nothing exercised the code that loads Drive's credentials; 284 tests passed and the first live run died on missing `GOOGLE_OAUTH_*`.
4. *A fixture written to match the guess* (#613) — `token_totals` read `runs`; the field is `phase_runs`. The dry-run fake was authored to agree, so eleven tests confirmed a guess and the live run reported a confident `total=0`.

The generalising fix in each case is to assert against the REAL thing — the live signature, the live config, the call ORDER, `dataclasses.fields` — never against a second artifact written by the same hand that made the assumption.

CC named it itself in #767: **"I validated against interfaces I invented."** Three separate mart failures had the same root cause — a fake with an imagined signature, so every test passed. The fix that generalises is asserting the real signature against the fake's, not writing more tests against the fake. The #770 `local_products` correction is the same failure arriving through the design door rather than the test door.
