# Slice 2 — the split, written down BEFORE any prompt edit

Ordered at board #520: *"Layering splits: proportion-layering stays in THE READ (mechanics.layering),
warmth-layering goes to THE ROOM. Write down the split before editing any prompt."*

This is that document. It is code-grounded, and it changes the shape of slice 2 in three ways. No
prompt has been edited.

The three tails in scope, all in `controller/eura_persona.py`:
`_LAYERING_ADD` (466), `_OCCUPATION_CALIBRATION` (409), `_WEATHER_LAYER_16_1_{MILD,COLD,DEEP_COLD}`
(734–752). The strip vehicle already exists and is empty: `FORK_STRIPPED_TAILS` in
`prompts/eura_coaching_fork.py:53`, whose own comment already names these three as slice 2's content.

---

## 1. `_LAYERING_ADD` splits THREE ways, not two — and leaves a residue that belongs to neither layer

#516 framed it as "layering as PROPORTION is THE READ's, layering FOR WARMTH is THE ROOM's. One
coaching rule, two homes." Reading the actual text, it is three, and the third is the one that would
have been mis-filed:

| clause | what it is really about | home |
|---|---|---|
| *"Bomber's not too much — it makes the fit look more intentional"* | silhouette / craft | **THE READ** (`mechanics.layering`) |
| *"Layering is a dimension to coach up, not a complication to remove"* | craft stance | **THE READ** |
| *"heat is the main [reason to drop]"* / *"if you're gonna get hot… skip it"* | warmth + comfort | **THE ROOM** |
| *"when a layer feels wrong FOR THE OCCASION"*, *"Denim jacket too formal → flannel, overshirt"* | formality register | **THE ROOM** |

So the split line is not *proportion vs warmth*. It is **proportion vs (warmth + occasion-formality)**.
Both non-proportion clauses land in THE ROOM, which is why it still resolves to two homes — but
anyone implementing from #516's wording would look for a warmth clause, find the denim-jacket line,
and have nowhere to put it.

### The residue, and it is the slice-1 trap again

**ADD-NOT-SUBTRACT IS A PRESCRIPTION, AND NEITHER LAYER EMITS PRESCRIPTIONS.**

- `mechanics.layering` is an *assessment* + a status. It describes what the layering is doing. It has
  no way to say "prefer a swap over a drop."
- THE ROOM emits occasion fit, clashes and a bridge. It can say a layer is wrong for the room. It
  cannot say the correction should be a different layer rather than none.
- THE TASTE's `fixes` can carry *"swap to an overshirt"* — but the **bias that produces** that fix
  rather than *"lose the jacket"* is a rule about how fixes are generated, not a fact about the
  outfit.

This is exactly what got slice 1 reverted (#442 → #444): `styling_knowledge` was stripped whole,
turned out to be B-duplicated mechanics **plus founder coaching rules B cannot supply**, and had to
come back. The add-not-subtract stance and its four delivery examples are founder coaching rules.

**RECOMMENDATION: `_LAYERING_ADD` is NOT a whole-tail strip.** The occasion and heat *triggers* move;
the add-not-subtract *stance* and its examples stay in the coaching prompt. If the tail is put in
`FORK_STRIPPED_TAILS` as a unit, Eura loses her subtract-bias correction on every reasoned turn and
the failure will be invisible — the fix she gives will still be a valid fix, just the wrong shape.

---

## 2. Weather: no input widening needed, but the move converts a GUARANTEE into a JUDGEMENT

#516 recorded that the weather-emission step disappears because THE ROOM already receives weather.
**That is true of the schema and it is not the whole cost.**

Verified: both surfaces read the same free-text string.
- Tail: `extract_temperature_f(coaching_context["weather"])` (`eura_persona.py:896`)
- THE ROOM: `SubjectBlock.weather`, from `params.get("weather", state.context.get("weather", "mild"))`
  (`rating_handlers.py:1011`)

So no information is lost in the move. Three things change anyway:

**(a) A deterministic tier becomes model judgement.** The tail is an `if` on a parsed integer with
founder-authored thresholds and prescriptions: `<45°F` → heavier layer **plus scarf/gloves/beanie**,
`45–49` → heavier layer, "not optional at this temperature", `50–64` → include a layer, silent `≥65`.
THE ROOM is a language model reading a string. Moving this makes cold-weather coverage *likely*
instead of *guaranteed*. The scarf/gloves/beanie tier exists precisely because warmth accessories
went **0/4 across Round 6 cold scenes** — it is a documented fix for a measured failure, and it is
the piece most likely to evaporate.

**(b) The firing condition changes.** The tail is gated on `not _prior_substantive_turn` — it fires
on the FIRST substantive turn only, so the layer lands in the opening proposal. THE ROOM runs on
every reasoned turn. Moving the rule silently widens when it can speak.

**(c) A pre-existing gap, found while checking this and NOT caused by slice 2:**
`extract_temperature_f` returns `None` for `"mild"` (the production default), for `"cold"`, and for
**`"9C and windy"` — Celsius is not parsed at all.** So 16.1 is already silent whenever weather is
unresolved or metric. That is worth its own commit on its own merits; it should not be entangled with
a strip, per the #377 §4 precedent for the dangling-pointer defect.

**RECOMMENDATION:** if weather moves, THE ROOM's prompt must carry the thresholds and the
accessory prescription explicitly, not merely receive a temperature. And the strip should be gated on
a measurement that the deep-cold accessory behaviour survives — otherwise we are trading a measured
fix for an untested one.

---

## 3. Occupation genuinely bisects, and one half is BLOCKED

`_OCCUPATION_CALIBRATION` is two rules in one tail:

**Half (a) — "if you KNOW their occupation, use it to calibrate."** *No input exists.*
`build_situation_prompt(perception, occasion, weather, conversation)` — THE ROOM receives the
garments, the occasion, the weather, and the last three user turns. **It never receives
`known_facts`.** CD ruled at #509 that Eura asks and the answer becomes a known fact via distillation
— which means the answer lands somewhere THE ROOM cannot see. This half is blocked on widening THE
ROOM's inputs, which is the "situational-input widening" already on the queue.

It is also the piece #393 §4 flagged as requiring genuine **inference** (free-text occupation → a
dress-code bar), where CD recommended keying on occasion deterministically and treating occupation as
an optional curated refinement rather than free-text inference. That ruling has not been revisited
since #509 changed the source, and it should be, because the two are in tension: #509 makes
occupation a *known fact he told us*, which is a much better input than inference over free text.

**Half (b) — "if you DON'T know it and the occasion is work, ask ONE plain question, then commit."**
*Has a home today.* THE ROOM already emits `needs_clarification`, `hinges_on` and
`clarifying_question` — the defer-and-ask path built at c1. This half can move now.

**RECOMMENDATION: bisect it.** (b) moves in slice 2. (a) waits for the input widening, and needs
#393 §4 re-ruled against #509 first.

---

## 4. Consequently, slice 2 is not one step

| step | scope | blocked? |
|---|---|---|
| **2a** | occupation half (b) — the ASK — into THE ROOM's clarification path | no |
| **2b** | weather triggers into THE ROOM, thresholds and accessories carried explicitly | no, but see §2 — needs a measurement gate |
| **2c** | `_LAYERING_ADD`'s occasion + heat triggers; the add-not-subtract stance STAYS | no |
| **2d** | occupation half (a) — the calibration | **BLOCKED** on situational-input widening + a re-ruling of #393 §4 against #509 |
| **—** | `extract_temperature_f` Celsius/unknown gap | its own commit, its own merits, not part of a strip |

Nothing here contradicts the #507 ruling that weather and occupation belong to THE ROOM. It says the
move is four pieces with different readiness, one of them blocked, plus a pre-existing bug found on
the way — and that a whole-tail strip of `_LAYERING_ADD` would repeat slice 1.

## 5. What I am NOT doing without a ruling

Editing any prompt. #520 asked for the split in writing first, and §1's residue and §2's
guarantee-to-judgement trade are both founder-facing calls rather than implementation details.
