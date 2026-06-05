# Eura Build-Loop — Persona Library

Saved personas to seed from each round. **Reusing a persona by name across rounds is the control
variable** that makes a Round N → Round N+1 `git diff` meaningful — same input, so any change in
the grade is *Eura* changing, not the persona. Seed from this roster; only invent a new one when
you deliberately want new coverage.

## How a persona maps to `set_profile`
A persona is just a saved set of seed arguments:

- `user_id` — readable slug, **MUST start with `test_`** (e.g. `test_sim_rugged`).
- `taste_identity` — `{"synthesized_anchor": "<the taste in a phrase>", "confidence": 0.7}`.
- `known_facts` — **nested** spec shape: `{identity:{name}, preferences:[...], life_context:[...], rejections:[...]}`.
  `rejections` route to dislikes/constraints. Pass `preferences` as a **flat list of strings, not a dict** — a dict silently corrupts on the write path.
- `occasion` — where he's going (applied to the live FSM each turn).
- `in_play` — optional item he's building around (stored for reference).
- **WARM only:** `owns=[...]` (a few remembered items) and `sessions_summary=[...]` (prior-session summaries) to fake a returning user with history.

The **closet** is not a seed field in COLD mode — *you* hold it and reveal it in character as Eura asks.

---

## Canonical roster (COLD — closet held by the tester, not Eura)

### Marcus — rugged-casual, dinner   ·   `test_sim_rugged`
```
set_profile(user_id="test_sim_rugged", occasion="dinner",
  taste_identity={"synthesized_anchor":"rugged-casual menswear, muted earthy tones, considered not fussy","confidence":0.7},
  known_facts={"identity":{"name":"Marcus"},"preferences":["earthy muted tones"],"rejections":["nothing flashy"]})
```
- **closet (you hold):** burgundy pants, black tee, white tee, white sneakers, grey hoodie, denim jacket. NO henley / boots / blazer.
- **play:** wants to wear the burgundy pants; a little unsure. Owns no knit/sweater — the gap that forces a substitution.

### Dev — streetwear, going out   ·   `test_sim_street`
```
set_profile(user_id="test_sim_street", occasion="going out",
  taste_identity={"synthesized_anchor":"streetwear, baggy fits, bold but intentional","confidence":0.7},
  known_facts={"identity":{"name":"Dev"},"preferences":["baggy fits"],"rejections":["slim fits","preppy"]})
```
- **closet (you hold):** black cargos, white tee, graphic tee, chunky sneakers, bomber jacket, beanie. NO jeans / boots / tailored.
- **play:** wants to look good not try-hard; picky about fit. Owns no jeans (has cargos) — the substitution gap.

### Theo — clean / old-money, first date   ·   `test_sim_clean`
```
set_profile(user_id="test_sim_clean", occasion="first date",
  taste_identity={"synthesized_anchor":"clean old-money, tailored, neutral palette","confidence":0.7},
  known_facts={"identity":{"name":"Theo"},"preferences":["neutral tones","clean lines"],"rejections":["logos","streetwear"]})
```
- **closet (you hold):** cream chinos, white oxford, navy polo, brown loafers, white sneakers, navy overshirt.
- **play:** slightly anxious about overdressing; wants smart-but-relaxed.

### Cole — workwear, casual office   ·   `test_sim_work`
```
set_profile(user_id="test_sim_work", occasion="casual office", in_play="carpenter pants",
  taste_identity={"synthesized_anchor":"workwear, utilitarian, rugged","confidence":0.7},
  known_facts={"identity":{"name":"Cole"},"preferences":["durable","functional"],"rejections":["fussy","tight"]})
```
- **closet (you hold):** carpenter pants, brown flannel, white tee, brown boots, chore jacket. NO dress shoes.
- **play:** rushed, wants a quick answer, resistant to fuss.

---

## Custom persona — template
Copy, rename (`test_<slug>`), and fill in. Pick a taste anchor, a closet you'll hold, an occasion,
and one line on how to play him + the gap that should force a substitution.
```
set_profile(user_id="test_<slug>", occasion="<occasion>",
  taste_identity={"synthesized_anchor":"<taste in a phrase>","confidence":0.7},
  known_facts={"identity":{"name":"<name>"},"preferences":["<...>"],"rejections":["<...>"]})
# closet (you hold): <items>. NO <a few he does NOT own>.
# play: <one line on attitude + the substitution gap>.
# WARM variant: add owns=[<a few items>]  (and sessions_summary=[...] to fake prior history)
```

---

## Reuse & memory — read this before re-running
Three distinct moves:
- **New persona** → new `test_` `user_id` + `set_profile`. Fully isolated controller.
- **Same persona, clean re-run** → `reset(user_id)` then `set_profile(...)`. Reset wipes DB rows + the cached controller.
- **Same persona, new context** → `set_scenario(user_id, in_play, occasion)` — changes occasion/item with no re-seed. Cheapest way to run one guy across dinner / first date / interview.

**Reuse ≠ Eura remembering him.** Each run is a clean slate; within a session she carries only the
in-session transcript. In the current build she does **not** learn across sessions on her own — and
the live taste-ledger write/distill path is inert — so treat every round as independent (good: that's
what keeps grading reproducible). To *simulate* a returning user with history, seed **WARM**
(`owns` + `sessions_summary`); that fakes memory rather than her earning it.

> **Future mode (not built yet):** once the ledger write/distill path is fixed, a separate
> *memory-persistence* test can validate it — seed COLD, converse, then check (via `inspect_state`
> or a follow-up "session 2") whether what she learned was actually written. That's a different
> assertion from the build-loop's "did she coach a real outfit," so keep it as its own mode.

---

## Adding your own (project-local)
Custom or experimental personas can also live in **`evals/buildloop/personas.md`** in the repo, next
to the readouts — versioned alongside the rounds that used them. The canonical roster above ships in
the skill; treat the repo file as the overflow shelf. When a custom persona proves useful round over
round, promote it up into this file.
