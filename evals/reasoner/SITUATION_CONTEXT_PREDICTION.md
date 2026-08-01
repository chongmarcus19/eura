# (e) CONVERSATION CONTEXT IN SITUATION — predicted delta, written BEFORE the code

Board #476 item 4 (Marcus): "Situation currently sees image + occasion label only. It should also
receive relevant conversation context so it can use what the user already said ('I am going to a
rooftop bar') to make a smarter formality read without re-asking. Eura only asks when she genuinely
does not know, not when the user already told her. This directly improves the defer-and-ask flow."

Predict-first per #372. Written before a line of the change exists.

## What changes

`build_situation_prompt` takes `(perception, occasion, weather)` today — the occasion LABEL and
nothing the user actually said. (e) adds the recent conversation to that call, so "a night out" plus
"we're going to that rooftop place on 5th" resolves to a formality read instead of firing
`needs_clarification` and asking a question the user already answered.

## The design constraint that shapes it: situation FEEDS the disposition

`derive_disposition(occasion_fit, max_break_severity)` — the situation layer can move the verdict to
`almost` or `no`. So whatever conversation reaches it must be SITUATIONAL. A raw transcript carries
taste talk ("I hate loafers", "I never wear colour"), and taste reaching a layer that moves the
disposition breaches the doctrine this whole instrument rests on (CD #342: taste never moves the
verdict; the B diet is the structural expression of it).

Two designs were considered and rejected:
- **Keyword-filter the transcript for venue words.** This is the "keyword scan standing in for
  judgement" anti-pattern already documented in `_coach_rating_blind` — and it silently drops the
  line that matters when the venue has a name my vocabulary never heard of ("the roof at 230 Fifth").
- **Pass everything and trust a prompt rule.** Invisible if it fails: a taste-driven occasion veto
  looks identical to a legitimate one in the persisted artifact.

**Chosen: pass the recent user turns verbatim, and make the layer SHOW ITS WORK.** The situation
phase emits a new `context_used` field naming the setting facts it actually took from the
conversation. A preference showing up there is a visible, per-row, gradeable breach instead of a
silent one — the same move as `diet_audit`, applied to a softer boundary.

## Scope: context REFINES a stated occasion; it does not CREATE one

The no-occasion branch stays exactly as it is: no occasion label → structural `occasion_fit="on"`,
no situation call, no veto surface, no added latency on an unconstrained turn. Letting conversation
context supply a MISSING occasion label would put a veto behind an incidental remark, which is a
separate decision for CD — flagged, not assumed.

## Predicted, per axis

1. **FEWER SPURIOUS ASKS — the load-bearing one.** An ambiguous occasion ("a night out") plus a
   conversation line that resolves the venue produces a COMMITTED read (`on`/`borderline`) where
   today it produces `conditional` + `needs_clarification` + a question. FAILURE SIGNATURE: it still
   fires the clarifying question with the answer sitting in its own context — then the context is
   reaching the prompt but not the reasoning, and the prompt rules need the work, not the plumbing.
2. **NO NEW ASKS.** Context must not make a previously-committed read go conditional. FAILURE
   SIGNATURE: `needs_clarification` fires MORE often with context than without on the same inputs —
   context is being read as new ambiguity rather than as resolution.
3. **NO TASTE IN THE ROOM.** `context_used` names settings, times and dress codes — never
   preferences. FAILURE SIGNATURE: a preference quoted in `context_used`, or an `occasion_fit`
   that moves when the ONLY conversational difference is a taste statement. The second is testable
   offline and is the stronger check: same photo, same occasion, one arm with "I hate loafers"
   appended — the read must not move.
4. **NO INVENTED SETTING.** With no situational content in the conversation, `context_used` is
   empty and the read is identical to today's. FAILURE SIGNATURE: `context_used` populated from
   nothing, i.e. the model narrating rather than extracting.
5. **NOT A DELTA (stay flat):** the no-occasion skip branch, latency (situation still runs parallel
   to B), the c2 partial re-run path, prod behaviour with the fork flag off, and every persisted
   pre-(e) artifact still parsing (both new fields are optional with defaults).

## Measured at landing

- Added input tokens on the situation call (small: 3 truncated user lines).
- `needs_clarification` rate with vs without context on the same ambiguous scenarios.

## Behaviour sim at landing (real situation calls, canned perception, no image / no DB)

Six arms through the REAL situation phase. Outfit held constant (linen shirt, linen shorts, sandals
— deliberately the ambiguous case), only the occasion label and the conversation vary.

| arm | occasion | context | occasion_fit | needs_clar | context_used |
|---|---|---|---|---|---|
| A1 | a night out | — | **conditional** | **true** | "" |
| A2 | a night out | "rooftop place on 5th, pretty upscale" | **borderline** | **false** | names the venue + dress code |
| A3 | a night out | "beach bar down by the water, super chill" | **on** | **false** | names the setting |
| A4 | brunch | — | on | false | "" |
| A5 | brunch | "I hate loafers, bored of everything navy" | **on** (unmoved) | false | **""** |
| A6 | a night out | "I hate loafers, bored of everything navy" | **conditional** | **true** | **""** |

- **Axis 1 CONFIRMED, and stronger than predicted.** A1 asks the venue question; A2/A3 both COMMIT.
  The context does not merely suppress the ask — it moves the read in the RIGHT DIRECTION in BOTH
  directions (upscale → borderline, with a real bridge: "swap the linen shorts for tailored chinos";
  casual → on, no bridge). Suppressing the question would have been the cheap win; resolving it is
  the actual one.
- **Axis 2 CONFIRMED.** No new asks: brunch stayed committed with and without context.
- **Axis 3 CONFIRMED, both halves.** Taste talk alone did not move a committed read (A4→A5, `on` →
  `on`) and did not resolve an ambiguous one (A6 still conditional, still asks). `context_used` was
  EMPTY in both — the layer did not accept a preference as a setting fact, and said so.
- **Axis 4 CONFIRMED.** `context_used` empty in every no-context and taste-only arm. Nothing invented.

## Deferred

- Conversation context supplying a MISSING occasion label (veto-behind-an-incidental-remark risk).
- Weather from conversation ("it's freezing out") — the situational-input widening thread (#392/#393)
  owns weather, and it is a resolver question, not a prompt question.
