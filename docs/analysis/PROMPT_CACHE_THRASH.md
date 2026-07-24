# Prompt-cache thrash on the coaching path — what it costs, what causes it, what to do

**Measured 2026-07-23** on one driven arc (`services.sysmodel.collect_driven`, 15 sessions,
51 coaching calls, real Sonnet 4.6 calls). Analysis only — nothing in the coaching path was
changed. Reproduce with the two tools in `backend/scripts/` (see [Reproducing](#reproducing)).

---

## 1. Numbers

The coaching system prompt is split in `services/llm/persona_client._anthropic_system_blocks()`
at `\n\n---\n\nSESSION CONTEXT`. Everything above the marker goes into **one** ephemeral
`cache_control` block (~17.9k tokens with `EURA_SHOP_ENABLED=true`); everything below is
re-read at full price every turn.

| | tokens | $ | |
|---|---:|---:|---|
| written to cache | 169,857 | $0.6370 | @ $3.75/MTok (1.25×) |
| read from cache | 718,303 | $0.2155 | @ $0.30/MTok (0.1×) |
| billed uncached (SESSION CONTEXT) | 222,437 | $0.6673 | @ $3.00/MTok |
| **total input** | | **$1.5198** | 15 sessions |

**10 writes / 51 calls = 20% miss rate.** Only the first write is unavoidable; the other nine
re-pay for a prefix that was supposed to stay cached.

> **Thrash tax: $0.5307 per arc — 35% of input spend, $0.0354/session.**

### Latency: there isn't a penalty

| | median | n |
|---|---:|---:|
| cache-hit turns | 2370 ms | 41 |
| cache-write turns | 2151 ms | 10 |

Write turns were **219 ms faster**. That is not a real effect either — output-length variance
swamps the prefill difference at this sample size. **The honest reading is that there is no
measurable latency cost. This is a money problem, not a speed problem**, and it should not be
sold internally as a latency win.

### Scale, not today's bill

$0.53/arc is rounding error while the founders drive every session. There are no users until
2026-09-04. The number that matters is the rate: at **$0.035/session**, 1,000 sessions/day is
**~$1,060/month** of pure waste. The fix below removes ~72% of it.

### Correction to the earlier reading

The 42%-miss figure came from the first 12 calls. Over the full arc it is 20% — but the earlier
number was measuring something real: **the thrash is front-loaded.** Six of ten writes land in
sessions 1–3, while `taste_identity` is still forming. Sessions 4–7 ran **16 consecutive hits**.
The waste concentrates in exactly the cold-start window where a real user forms their first
impression.

(The first three write sizes reproduced exactly — 16031 / 14655 / 18167 — confirming the arc is
deterministic until generated content starts to differ.)

---

## 2. Attribution

Because the stable half carries a **single** `cache_control`, any byte change anywhere in it
invalidates the whole block. **Cost per flip is constant** (~$0.062) regardless of how large the
section that flipped is. Causes rank by *frequency*, not size.

`scripts/cache_prefix_probe.py` toggles each gate against a baseline: **15 of 15 toggles move the
prefix.** The premise's "8 of 14 sections can flip" undercounts, because presence gates are not
the only mover — substituted *content* above the split moves it too.

Matching probe deltas against the arc gives clean attribution — several turns show token deltas
that match a section's measured size **exactly**:

| Rank | Cause | Evidence | Writes | Note |
|---|---|---|---:|---|
| 1 | **`taste_identity` — content** (anchor / `user_phrasing` / `taste_movement` substituted into the cached block) | writes with **no gate flip at all**; small deltas (+27, +22) | 3 | The formation/review lifecycle rewrites the anchor at session end, so the cached prefix changes on the *next* session's first turn |
| 2 | **`taste_identity` — presence gate** (confidence ≥ 0.5 AND non-empty anchor) | `has_taste_identity` True↔False | 2 | Probe: ±1,358 tok |
| 3 | **`voice_mode` drops when the camera opens** | Δ **exactly −1,376** on four separate turns; probe measures the section at **−1,376** | 2 | The other 2 were *hits* — both variants were still warm |
| 4 | **`escalation`** (leaving a `coaching_*` FSM state) | Δ **exactly −86**; probe measures +86 | 1 | 1 more was a hit |
| 5 | cold start | turn 1 | 1 | unavoidable |
| — | **unexplained** | turn 9, Δ +2,136 | 1 | see below |

**Two findings that change the picture:**

1. **The camera flip is largely self-healing.** Anthropic keeps both prefix variants cached
   concurrently, so flipping back to a previously-seen variant is a *hit*. Four camera flips
   produced only two writes. This is the cause the premise ranked first, and it is the *least*
   expensive of the real ones.

2. **The dominant cause is content, not sections.** `taste_identity` renders inside the cached
   block with `{synthesized_anchor}` / `{user_phrasing}` / `{taste_movement}` substituted per
   user, per session. Reordering sections cannot fix this — the data is volatile wherever the
   section sits. The same is true of `commerce_purchase`'s `{numbered_products}`: the probe shows
   **a new product search rewrites the prefix** (+363), because the shown-products stash lives
   above the split.

**Instrumentation gap.** One write (turn 9, +2,136) is not attributable from what is logged
today. `persona_client.py` already anticipates the missing instrument in its own comment — "a
hash that changed AND a non-zero write" — but **no prefix hash is emitted anywhere**. Logging
`sha256(stable)[:8]` next to `cache_write` would make every future write self-attributing. This
was deliberately *not* added here, because it would have required a second ~6-minute arc run.

---

## 3. Proposal

### Option A — second cache breakpoint at the core/conditional boundary — **recommended**

`build_coaching_prompt()` appends **all** of `_CORE_SECTIONS` before **any** conditional section.
So the cached block is already shaped `[stable core][volatile tail]`, with the volatile half
physically last — the layout prefix caching wants. Measured:

| | tokens | share |
|---|---:|---:|
| stable core (13 sections) | 12,918 | **72%** |
| volatile conditional tail | 5,028 | 28% |

Put a breakpoint at that boundary and a flip re-writes only the 28% tail:

| | per flip |
|---|---:|
| today | $0.0619 |
| with a 2nd breakpoint | $0.0173 |
| **saved** | **72%** |

Across the measured arc that is **~$0.38 of the $0.53 tax removed**, taking $0.0354/session to
~$0.0099.

**Why this is low risk — it is not the risky fix.** The premise flags moving sections as high
risk, and that is right: the file documents order as load-bearing for recency weighting
("inject 5C.2 BEFORE 5C.1", "camera_open … renders last"), so a reorder can change what she
*says*, not just what she costs. **This option moves nothing.** The rendered prompt stays
byte-identical — the only change is where a cache marker sits in the request. Recency weighting
is a property of token order, and token order is untouched.

Constraints checked: the core block is 12,918 tokens, clearing Sonnet 4.6's 2,048-token minimum
cacheable prefix (below it, caching silently no-ops); Anthropic allows 4 breakpoints/request and
this uses 2.

**Implementation, and the lane it lives in.** This can be done **entirely inside
`services/llm/persona_client.py`**, which is *not* on the do-not-modify list —
`_anthropic_system_blocks()` imports `_CORE_SECTIONS`/`_PROMPT_SECTIONS`, reconstructs the core
body, and splits on `startswith`. **Zero edits to `eura_coaching_system.py`.** It must fall back
to today's single-block behaviour if `startswith` fails, so that a future reorder degrades to the
current cost instead of silently mis-splitting — `scripts/cache_prefix_probe.py` already asserts
this invariant and should become a test.

*Residual risk:* it couples `persona_client` to two private names in the prompt module. The
alternative — a marker constant emitted by `build_coaching_prompt()` — is cleaner but touches the
coaching-prompt lane, so it needs an explicit ask. Recommend starting with the client-side split.

#### Shipped, and what it actually measured

Landed in `services/llm/persona_client._anthropic_system_blocks` (zero prompt-module edits), with
the deferred prefix-hash instrument alongside it. Re-measured on a second driven arc, 15 sessions
/ 51 coaching calls, `EURA_SHOP_ENABLED=true`:

| | baseline arc | with 2nd breakpoint |
|---|---:|---:|
| miss rate | 20% (10/51) | 25% (13/51) |
| avg tokens rewritten per write | ~16,986 | **5,692** (4,664 excl. cold start) |
| thrash tax | $0.5307 | **$0.1931** |
| per session | $0.0354 | **$0.0129** |

**$0.0354 → $0.0129/session — 64% removed, against a projected 72%.** The mechanism hit its
number; the headline missed it. Per *write* the saving is 73%, dead on the projection — but this
arc took 13 writes to the baseline's 10, so more cheap writes ate part of the win. The extra
flips are most likely the five commerce sections `EURA_SHOP_ENABLED=true` adds to the conditional
tail (the baseline arc's flag state is not recorded), not a regression: no write on either arc is
attributable to the core.

A same-arc counterfactual removes the cross-run config question entirely. Every write turn shows
`cache_read=12,911` — the core being read, not rewritten. Had those same 13 writes hit a single
breakpoint, they would have rewritten the whole prefix: **$1.7422 → $1.2077 of input on this arc,
$0.5345 saved (31% of total input spend).** Each write rewrote 32% of the prefix, against the 28%
predicted.

The instrument settles attribution outright: across all 51 calls there is exactly **one** core
hash (`16a123b7`) and 13 distinct tail hashes, and all 12 non-cold writes report `tail block
rebuilt`. The stable half never moved once. `cache_thrash_audit.py` now reads `prefix_hash` and
names the block, so the "unexplained +2,136" class of finding above is no longer possible.

Latency is unchanged, as predicted — write turns ran 41 ms *faster* than hit turns, which is
noise. This was never a latency problem.

### Option B — move volatile sections below the split — **high risk, do not start here**

Relocating `taste_identity` and the commerce sections into the volatile SESSION CONTEXT region
would eliminate their thrash entirely. It is also the change most likely to alter behaviour:
those sections' positions are load-bearing, `taste_identity` is the register-escalation
machinery, and `commerce_purchase` is explicitly documented as "ordered after `commerce_active`
so this override is recency-weighted".

It also barely pays. Moving a section below the split means paying full input for it on **every**
turn instead of 0.1× on most. For `taste_identity` (~1,358 tok, the cause of 5 of the 10 writes):
51 turns × 1,358 × $3.00/MTok = **$0.21 added**, against roughly 5 × $0.062 = **$0.31 saved** —
about break-even, and it gets worse the more turns a session runs. Option A captures 72% with no
behavioural risk at all, so there is no reason to reach for this one first.

### Option C — stop the small stuff from moving the prefix

Narrower follow-ons, each independently shippable:
- Move `commerce_purchase`'s `{numbered_products}` stash below the split. It is a data readback,
  not a rule, and every new search currently rewrites the prefix (+363).
- Cap/normalise `user_phrasing` rendering so an added quote (+8) does not invalidate ~18k tokens.

Both are prompt-lane edits and need an explicit ask.

### Not proposed

Do not raise the cache TTL to 1h. The writes here are **content-driven, not expiry-driven** —
sessions 4–7 held 17 consecutive hits, so the 5-minute TTL is not what is failing. A 1h TTL
doubles the write cost (2× vs 1.25×) and would make every flip *more* expensive.

### Worth more than all of the above

`billed uncached` is **$0.6673 — larger than the entire thrash tax.** The SESSION CONTEXT block
(~4.4k tokens/turn: transcript, knowledge, wardrobe) is re-read at full price on every turn.
Separate investigation, bigger prize.

---

## Reproducing

```bash
cd backend
python -m services.sysmodel.collect_driven /tmp/arc.json > /tmp/arc.log 2>&1   # ~6 min, real LLM calls
python scripts/cache_thrash_audit.py /tmp/arc.log        # economics + per-call attribution
EURA_SHOP_ENABLED=true python scripts/cache_prefix_probe.py   # what moves the prefix + where it splits
```

`EURA_SHOP_ENABLED` is **on in Railway and off by default locally**, and it gates five commerce
sections. Run the probe without it and half the table wrongly reads "no" — the same
env-not-repo trap as `CLOSET_INGEST_ENABLED` and `EURA_WEB_ENRICHMENT_ENABLED`.

Both scripts are read-only: they parse a log and call `build_coaching_prompt()`. Token counts come
from Anthropic's `count_tokens` endpoint (never tiktoken — that is OpenAI's tokenizer and
undercounts Claude by 15–20%).
