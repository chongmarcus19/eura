# Eura Founder-Review Harness — v1 Plan

**Status:** proposed, not built. Board ref #768 (CD's ask) → #769 (findings) → this doc.
**Date:** 2026-08-19

---

## 1. What this is

An autonomous harness that drives Eura through **multimodal conversations** across
representative personas, where the user side is played by **Qwen3-VL on EC2** — not by a
human and not by CD role-play. The sim user holds a persona (facts, taste, closet), talks to
Eura in a real multi-turn conversation, and **sends photos mid-conversation** with whatever
intent it forms after looking at them.

Output is a **flagged HTML transcript report on Drive** that a founder reads.

**The goal is realistic transcripts for human review. v1 does not grade.** That is CD's
explicit framing in #768 and it is load-bearing: an ungraded v1 lets the intent space stay
wide, and widening it later — once report columns and scorers key on two enums — is much
harder than starting wide.

### Non-goals for v1

- Automated scoring or pass/fail verdicts.
- Replacing `pipeline-audit` (one-shot stage inspection, no conversation).
- Replacing `eura-buildloop` (the CD-role-played version of this same loop).
- Touching `eura-sandbox`, which answers a different question (see §3).

---

## 2. Constraints discovered during investigation

**This section is the most valuable part of the document.** Each of these was found by
reading the code or measuring on the box, and each one silently breaks the harness if
forgotten. They are the reason to write a plan rather than start typing.

### 2.1 Eura has no concept of price

`SubjectBlock` carries **no price field**. There are zero mentions of budget / price / afford
anywhere in `services/reasoner/`. `budget_tier` lives **only** in the mart layer and never
reaches THE READ, THE ROOM, THE TASTE or THE CALL.

So `"found this for $298, worth it?"` reaches her **only as free text inside `utterance`**.
Whether she engages with cost is entirely whether the model notices it in prose.

*Implication:* this is a feature of the test, not a blocker. The should-I-buy arm measures
something we know a priori has no machinery behind it, so the transcript is informative either
way. But it must not be silently "fixed" by adding a structured price field — that would be
building the product through the test harness.

### 2.2 A price stated in an earlier turn is invisible to the verdict

`situational_context` (recent user turns) reaches the **SITUATION layer only** — the code
comments say explicitly it never reaches B or C.

*Implication (hard rule):* **the driver must state cost in the SAME TURN as the photo.**
A persona that mentions a price one turn earlier has, as far as the verdict is concerned,
not mentioned it at all.

### 2.3 The verdict seam hardcodes `worn_outfit`

`compute_verdict_from_photo` sets `subject_type="worn_outfit"`, `provenance="camera"`.
`SubjectType` already has `product_record`, and it is unwired.

*Implication:* a flat-lay product shot sent today is read as an outfit on a body — THE READ
will assess fit and proportion on a garment nobody is wearing. The should-I-buy arm needs this
seam widened, and that is a real (small) code change, not configuration.

### 2.4 The echo trap in the persona brief

If the brief hands the persona the same `taste_identity` string Eura holds, the persona
parrots her framing back at her and the transcript shows **agreement where there is only an
echo**.

*Implication (hard rule):* the brief carries the persona's **own facts in its own words** —
what it owns, what it likes, what it avoids. Never Eura's analysis of it.

### 2.5 The persona anchors her verdict when it pre-judges

Observed live on the first smoke test: unprompted, Qwen wrote *"i feel like it's too casual
for the place."* Realistic — users do this — but it hands Eura a hypothesis before she forms
her own.

*Implication:* pre-judging is a **deliberate knob** in the brief (`self_assess: on|off`), set
per scenario, not an accident. Some runs want it (realism); some want her read unanchored.

### 2.6 `camera_result` is not an image

It is scripted text plus a monkeypatched scorer plus a 1×1 stub PNG. `eura-buildloop` and
every existing coach run use it. **Nothing built on that path tests vision.**

### 2.7 Two separate product paths; only one is live

- `local_products` — local mirror of 20 vouched brands. All three `SHOPIFY_*` flags **off**
  in prod. **Dark.**
- **Shopify Global Catalog MCP** (`services/mart/retrieval/`) — live API over Shopify's whole
  index. `EURA_RETRIEVAL_ENGINE=hybrid` in prod (verified): Catalog first, SerpAPI fallback.

*Implication:* the item bank must be drawn from **the Catalog**, because that is what Eura can
actually surface. Sourcing from `local_products` would seed the sim user with products outside
her reach and every buy transcript would be about items she could never recommend.

*Also:* the Catalog is paced to **~2 calls/sec** (measured: concurrency 8 threw 429 on 41 of
50). The bank builder must respect the existing token bucket, not open its own connections.

### 2.8 Drive folders must be created through the API

On `drive.file` scope, a folder created by hand in a browser is **invisible to every tool** and
fails silently. This cost a round on the visual-QA build.

### 2.9 The persona model and the served model name are coupled

`vllm_client.DEFAULT_MODEL` must equal `--served-model-name` in `vllm-qwen3.service`. vLLM
404s a model name it is not serving, so a mismatch breaks **every** turn rather than degrading
it. Currently `qwen3-vl-8b` on both sides (PR #607).

### 2.10 Measured vision costs

| | |
|---|---|
| Prompt tokens per image @896px | **625** |
| Per turn, warm | **~1.4s** |
| First call after restart | ~48s (CUDA-graph capture) |
| Cold boot | adds a `torch.compile` pass; `await_vllm`'s 300s timeout may be too tight |

**896px is a cost/quality knob**, not a magic number — it sets both the token bill and the read
quality. It becomes a documented constant.

---

## 3. Build boundary

**Extend `harness/`. Do not extend `eura-sandbox`.**

The autonomous Qwen loop already exists at `harness/coach_loop.py::run_coach_loop` — it seeds a
persona, carries N turns, records intent / knowledge_fired / latency, persists an artifact, and
handles COLD/WARM. It already drives both servers.

`eura-sandbox` is the **lifetime simulator** (show → coach → feed → react → delta → arc_report,
closet+taste in the real DB, mart ledger in local JSON). Its question is *does taste and the
feed evolve correctly over months*, not *was this coaching turn good*. Also `sandbox_coach`
accepts `camera_result` but not `verdict_photo`, so the real-image path isn't plumbed through it
anyway.

### Do not duplicate

| Surface | Relationship |
|---|---|
| `eura-buildloop` | The CD-role-played version of this loop. Its **grading rubric is reusable** as the founder's review checklist. The loop is not. |
| `pipeline-audit` | One-shot stage inspection, no conversation. Leave alone. Its **Drive upload + report shape** are reusable; its scoring is not. |
| `coach_loop` | The text-only ancestor. v1 should **extend rather than fork** it where practical. |

---

## 4. Architecture

```
review_run.py  (entry point, EC2)
   │
   ├── review_bank.py ──── outfit bank:  Drive "Eura Visual QA (pipeline)" (83)
   │                                      + founder folders (local, per-person)
   │                       item bank:    Catalog snapshot → Drive "Eura Test Items"
   │                                      + items_manifest.json
   │
   ├── review_loop.py ──── per persona:
   │      seed via ProfileMCP.set_profile (COLD/WARM)
   │      loop N turns:
   │        - driver decides: text turn, or send an image (and which)
   │        - if image: resolve bytes, downscale to 896px
   │        - Qwen sees the image → writes its own turn (intent emerges)
   │        - parse intent from the turn → subject_type
   │        - send_message(text=..., verdict_photo=...) through eura_mcp
   │        - record turn + image id + diagnostics
   │      end_session
   │
   └── review_report.py ── flagged HTML → Drive, + replay log JSON
```

### Seams that must change

1. **`VLLMClient.generate`** — accept content parts (text + `image_url` data URI), not just
   strings. ~10 lines. Text-only calls must keep working unchanged.
2. **`verdict_photo` accepts a Drive name.** `board_mcp.pipeline_inspect.load_image(name, folder)`
   already resolves Drive-first with a local fallback — **lift and reuse it**, do not write a
   second resolver.
3. **`product_record` subject type** in `compute_verdict_from_photo`, selected by parsed intent.

---

## 5. Intent: exploratory, not two enums

**The harness controls which image *type* enters the conversation (coverage). Qwen decides what
to *ask* about it (realism). The report labels intent post-hoc.**

Why not two fixed intents:

- The two types exercise **different pipeline paths** (`worn_outfit` vs `product_record`), so
  intent is a real input, not just a label — but it should be *derived from what the persona
  said*, not dictated to it.
- Fixed intents would hardcode `subject_type`, so we would **never discover a mis-route on an
  ambiguous photo** — which is exactly the bug worth finding.
- The sharpest failures live in the ambiguous middle. A bare *"how does this look"* already
  hits the Case-A occasion gate in prod.

**Floor:** the driver must send at least N images per conversation, or it drifts into chit-chat
and never sends one.

**Parse, don't trust.** Intent is extracted from the persona's turn by the harness. An
unparseable turn defaults to `worn_outfit` **and is flagged in the report** — never silently
guessed.

---

## 6. Data banks

### 6.1 Outfit (on-body)

- **Drive `Eura Visual QA (pipeline)`** — 83 photos. mens_casual 29, womens_smart 13,
  mens_fit_issue 12, mens_smart 11, womens_casual 6, womens_fit 3, mens_formal 2,
  womens_formal 1.
- **Founder folders** — Wahab's and Marcus's own photos, kept **separate per person**, local
  first. These have no third-party rights question and grow over time.

⚠️ Do **not** confuse `Eura Visual QA (pipeline)` (the audit pool) with `Eura Visuals QA` (the
MMS folder) or `Eura Test Images` (26, local calibration set). Do not rename any of them —
`PHOTO_FOLDER` and `EURA_TEST_IMAGES_FOLDER_ID` are pinned.

Pairing today is by **filename prefix only** (`categorize()`: gender × formality). There are no
captions or taste tags. Filenames carry real semantic signal (Reddit titles), which is enough
for selection.

### 6.2 Item (should-I-buy)

Built from **live Catalog queries** (engine = hybrid), snapshotted to a **new API-created** Drive
folder `Eura Test Items`, with `items_manifest.json` generated in the same loop.

Manifest per item: `filename, title, brand, price, currency, product_url, image_url,
need_category, gender, query, captured_at`.

Why snapshot rather than fetch live at run time: live URLs rot, and a replayable run needs
stable bytes. The snapshot is stamped with the query and date so it is honest about being a
point-in-time view of a live index.

Stratify ~40–60 across gender × category × price band. Respect the ~2 calls/sec bucket.

---

## 7. Report

Flagged HTML to Drive, same visual shape as the audit report (self-contained, inline CSS — that
is what lets CD publish it as an artifact).

Per turn: persona, what was said, whether an image was sent (thumbnail + Drive link),
**parsed intent**, Eura's reply, and diagnostics (`intent`, `knowledge_fired`, `latency_ms`,
`build_loop`, verdict presence).

**Flags are descriptive, not evaluative** in v1 — "no image sent this run", "intent unparseable",
"empty reply", "price stated but no verdict", "camera invite fired". They point a founder at
turns worth reading. They do not score.

`build_report.py`'s **scoring is not reusable** (stage-differentiation arithmetic on a different
run shape). Its Drive upload path and report styling are.

**Replay log:** full turn sequence plus Drive file ids, so any run reruns against the same
images. Note that Qwen runs at `temperature=0.8`, so replay reproduces *inputs*, not outputs —
that is what #768 asks for.

---

## 8. Work breakdown

| # | Piece | Parallel? | Notes |
|---|---|---|---|
| 1 | `VLLMClient` content parts | ✅ independent | Small, well-defined. Text path must not regress. |
| 2 | Item bank builder + manifest | ✅ independent | Catalog queries → Drive. Own the rate limit. |
| 3 | `review_report.py` | ✅ independent | Consumes a fixed run-JSON schema; can be built against a fixture. |
| 4 | `verdict_photo` Drive resolution + `product_record` | ⚠️ small, touches `eura_mcp` | Reuse `load_image`. |
| 5 | `review_loop.py` + driver image decisions | ❌ core | Tightly coupled; holds every §2 constraint. |
| 6 | `review_run.py` entry + EC2 wiring | ❌ depends on 5 | Mirror `pipeline_audit/run.py`. |
| 7 | Adversarial review | ✅ after | Independent agents trying to break it. |

**Sequencing:** agree this doc → 1, 2, 3 in parallel → 4 → 5 → 6 → 7.

Items 1–3 are good subagent work: self-contained with clear interfaces. **Item 5 is not** — it
is one design carrying all of §2, and splitting it across agents that don't share that context
is where quality leaks.

---

## 9. Assumptions (decided, not asked)

1. **Women's arm ships thin.** Outfits 23/83, items skew male. Flagged in the report rather than
   held back. Reversible.
2. **Runs on EC2** through `eura-profile-injection`, like `coach_loop` — that is where Qwen lives
   and where the diagnostics come from.
3. **v1 is ungraded**, per #768.
4. **Default run shape:** 4 personas × 8 turns, ≥2 images per conversation.

### Cost — needs a founder number

The pipeline audit measured **210,546 tokens for 3 photos** (~17.5K per cell). That is *Eura's*
spend; Qwen is free.

A conversation harness is a different shape: more turns, but not every turn carries a photo. At
4 personas × 8 turns the rough order is **comparable to one audit run**, plus live Catalog/SerpAPI
spend **if** shop turns are enabled.

**Proposal:** shop turns (`shop_for_item`, i.e. "can you find something cheaper") are behind a
flag, **off by default** in v1, because they add live commerce spend per turn. Turn on
deliberately for a run that is specifically testing the cheaper-alternative behaviour.

---

## 10. Open rulings

1. **Licence / provenance** on Catalog product images. Founder call. Board #668/#669 requires
   `source / license / captured / role` on every sourced test image — the manifest can be that
   record. Founder photos sidestep this entirely for the on-body bank.
2. **Cost ceiling per run** (§9).

---

## 11. Deferred to v2

- Grading / scorecard.
- **Persona derived from the photo** — build the persona from what is visibly worn, then check
  whether Eura's read of that same photo agrees. A nice self-consistency test, but it inverts
  the seeding order and is not v1.
- Multi-profile A/B harness.
- Captioning the outfit bank (superseded by vision, but still the fallback if the VL model is
  ever rolled back).
