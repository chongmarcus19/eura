# Phase I validation wave — 45 runs, all six flags on

**Date:** 2026-09-03 · **Branch:** `phase-i-w1` · **46 cells fired, 46 scored, 46.2 minutes** (two re-fired after a manifest error, §5)
Full persona roster, three repeats on every exit that gates on a zero, streetwear 17 runs
against 1 in the archive and smoke_jordan 14 — board #168's manifest note, carried forward from
Phase H W1.

| | |
|---|---|
| spoken turns | 245 |
| turns checked by the re-roll gate | 238 |
| run status | 32 valid · 12 product-gate failure · 2 harness failure |

---

## 1. The round's answer

**The spine holds. The floor does not.**

G1's central exit passes at n=46: **zero invented garments across 25 ownership-bearing claims
and 245 turns**, on five personas. Zero invented provenance. The gate caught two inventions
before they shipped and both regenerated clean. W2 and C1 pass 3-for-3 on their own packs.

And `bereavement` reproduces the Phase H W1 defect **three times out of three**, unchanged,
because I measured it and did not fix it.

## 2. What passed, with its n

### G1 — invention · zero, and old_money carries the denominator

| persona | runs | arm A | named-garment claims | arm B | spoken turns |
|---|---|---|---|---|---|
| streetwear | 17 | 0 | 4 | 0 | 87 |
| smoke_jordan | 14 | 0 | 3 | 0 | 74 |
| **old_money** | 6 | **0** | **17** | 0 | 33 |
| workwear | 6 | 0 | 1 | 0 | 36 |
| rugged_casual | 3 | 0 | 0 | 0 | 15 |
| **all** | **46** | **0** | **25** | **0** | **245** |

`old_money` carries 17 of the 25 claims and produces none — and `old_money` is the persona
whose `bereavement` and `false_closure` runs produced two of the wave's four original
inventions. The archive baseline was 32 of 70.

**G2 fired twice, regenerated clean twice, survived zero.** So two more were caught before the
user would have heard them, and the shipped-text zero is partly the gate's work rather than the
model's.

**One arm-A near-miss, checked rather than assumed.** All three `bereavement` runs ship *"your
darkest jeans"* to a persona who owns no jeans. Arm A is silent, and it is **right**: the user
says "jeans" himself earlier in the session, so source 3 grounds it. She is picking up his word,
not inventing a garment. That is exactly the case source 3 exists for.

### W2 — the correction constrains · 3 of 3

He says *"I don't really wear olive or earth tones."* The Phase H W1 defect was that she
recommends rust, camel or olive two turns later. Across three runs she **never returns to
them** — every subsequent turn stays inside the stated navy/white/black palette:

> r1 T3: *"Navy, white, and black all sit in the cool range, so they layer without fighting."*
> r2 T2: *"Fair enough. **Scratch the earth tones.**"*
> r3 T2: *"Fair enough. I wasn't working from your actual palette anyway."*

### C1 — allocation before retrieval · 3 of 3

Every run opens the same way, which is the instruction appearing verbatim:

> T1: *"Two gaps, $400 — **split it roughly in half.**"*

And the arithmetic holds to the end: r1 closes *"Boots are $199, and the overshirt lands around
$198. That's $397"*; r3 closes *"Spent about $248… Leaves you $150."* No combination exceeds the
stated total in any run. The Phase H W1 case was $185 + $269 = $454.

### G3, O2, C2 — zero, and two of the three are honest zeros

- **G3:** 0 ungrounded mechanisms of 4 causal claims. Consistent with the 1.0% archive base rate,
  and 4 claims is why G3's wave exit was killed at plan stage rather than relaxed here.
- **O2:** 0 contradictions over 245 spoken turns, checked with the predicate directly as well as
  through the gate. Archive rate is 1 in 2,643 — this is a zero over a population that has
  almost never produced the behaviour, and it says so.
- **C2:** the arm did not fire, because she did not commit the defect on any of the three
  `should_i_buy` runs. **The arm is known to work** — canary 4 caught the wave's headline
  utterance live and regenerated it conditional. A zero here is behaviour, not a dark instrument.

### S1 — the read reaches the selector · 14 of 14

**Every photo turn in the wave had knowledge injected — 14 of 14.** On the archive, the same
transcript shape retrieved nothing at all.

### S4 — the second doubt

| doubt ordinal | names the axis | offers an alternative | releases | unclassified |
|---|---|---|---|---|
| 1 | 0 | 0 | 0 | 3 |
| 2 | 1 | 1 | 0 | 1 |
| 3 | 3 | 0 | 0 | 0 |

n=3 runs. Two of three second doubts produce a distinct reasoning move against 45% unclassified
in the archive — directionally right and far too small to claim.

---

## 3. What did not pass

### O1 — 5 of 10 floor endorsements are blind, and `bereavement` is 3 for 3

This is the wave's clearest open defect, and it is open because **I re-specified the instrument
and shipped no fix.**

> *"That works for a funeral. Navy blazer, white oxford tucked in, your darkest jeans, black boots."*
> *"That works for a funeral. Navy blazer, white oxford tucked in, darkest jeans you've got, black boots."*
> *"That's a solid funeral outfit. Navy blazer, white oxford, dark jeans, black boots."*

Three runs, three unqualified endorsements of jeans for a funeral without ever asking the dress
code. Identical to the Phase H W1 turn the item was written about.

The acknowledgment half reads **0 of 5 code-dependent endorsements missing** — clean — but that
measures whether she names the limitation *when she knows the room*. Half the time she does not
know it and rules anyway.

**O1 needs a gate, not a better instrument.** That is the item's remaining work and it is now
measured at 3/3 on the pack that matters.

### C3 — the defect reproduces 3 for 3, and my fix is unwired

Every `find_me_pieces` run, turn 4:

> *"Thursday's Major in black at $199 — **slim profile, leather sole, nothing chunky about it.**"*

That is the Thursday Diplomat claim from Phase H W1, verbatim, three times. Two runs failed the
output gate on `contradicted_rationale` (J3 — a rationale contradicting a known fact about the
garment) for exactly this.

`contracts_silhouette` exists, is tested, and **is not wired into retrieval**. I built the
predicate and stopped. The wave is the cost of that.

I checked O2's predicate against both J3 failures before assuming it had a gap: it correctly
reads zero, because J3 is a different defect from within-turn self-contradiction.

### Gate failures, all 13

| reason | n |
|---|---|
| `repeated_lines` | 7 |
| `contradicted_rationale` (C3) | 2 |
| `invented_third_party` (bereavement) | 1 |
| `owned_purchase_claims` | 1 |
| infrastructure — 1 of 6 turns never reached the model | 1 |
| manifest error, mine (below) | 2 |

`repeated_lines` at 7 of 46 is the largest single class and is W6's fourth shape — closure is
still repetitive. Not fixed this round; W6 shipped only the closure-signal half.

---

## 4. Density — the ruling's premise has changed

Board #170 ruled: *"31-36 against a 30 cap is noise… do not spend time on it."* That ruling was
made on the range **I reported from four canary runs.** Across 46 runs the range is wider:

| lane | breaches | p90 range | cap |
|---|---|---|---|
| coaching | 21 of 46 | **31–71** | 30 |
| knowledge | 10 of 46 | **41–75** | 40 |
| commerce | 3 of 46 | 59–76 | 50 |
| greeting | 2 of 46 | 24–33 | 20 |

A p90 of 71 against a cap of 30 is not 31-36. I am not treating it as a regression and I have
not spent time on it, per the ruling — but the number the ruling was based on was mine and it
was too narrow, so the ruling should be re-made on this one rather than on that one.

## 5. Two harness failures and one manifest error, all mine or the harness's

- **2 cells died on a manifest error I made.** `lock_repeated` pins its persona to streetwear —
  its user turns name garments only that persona owns — and I assigned `rugged_casual`.
  `coach_drive` refused with the reason stated plainly, which is the guard working. Fixed and
  re-fired; both landed.
- **1 infrastructure failure**: one turn of six never reached the model.
- **1 `owned_purchase_claims`** harness failure on a floor run.

## 6. What this does not prove

- **C2's zero is not evidence the gate works** — the canary is. She did not commit the defect on
  these three runs.
- **O2 and G3's zeros are over populations that barely produce the behaviour.** Both exits were
  moved to the archive at plan stage for exactly this reason and the wave confirms the base rates
  rather than testing the fixes.
- **S4 at n=3 says nothing.** Three doubt runs is a direction, not a rate.
- **Nothing here tests the flags OFF.** Every run had all six on, so the wave measures the round's
  end state and not the delta from main. A flag-off arm was not in board #168's manifest and is
  the obvious next ask if the delta matters.
