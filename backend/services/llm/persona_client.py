"""
PersonaClient — task-routed LLM client for coaching/persona turns.

Wraps `services.llm.model_router.get_route()` to pick provider + model per task,
and exposes the same `analyze_with_text_async()` signature as OpenAIClient so
handlers can swap `self.llm_client.analyze_with_text_async` → `self.persona_llm.analyze_with_text_async`
without touching call-site shapes.

Supported providers:
  - openai     (default)
  - mistral    (OpenAI-compatible endpoint)
  - google     (Gemini OpenAI-compat endpoint, thinking disabled by default)
  - anthropic  (native SDK, ephemeral prompt-cache on system prompt prefix)

Thinking-token handling for Gemini:
  Gemini 2.5 models burn 200-500 "thinking" tokens before emitting visible
  output — both latency and cost tax. This client injects
  `thinking_config.thinking_budget=0` on every Gemini request so max_tokens
  maps 1:1 to visible output.

Prompt caching for Anthropic:
  The coaching system prompt is ~16-22K characters. The stable prefix (the
  personality core, conditional sections, taste identity) is identical across
  turns within a session; only the SESSION CONTEXT block at the bottom varies
  per turn (transcript, items_mentioned_this_session, etc.). PersonaClient
  splits the system prompt at the "SESSION CONTEXT" boundary and applies
  cache_control: ephemeral to the stable prefix block. Turn 1 pays 1.25x input
  on the prefix (cache write); turns 2+ pay 0.10x on cache reads. ~75% input
  cost reduction across a 10-turn session.

  That stable prefix carries a SECOND breakpoint at the core/conditional
  boundary (docs/analysis/PROMPT_CACHE_THRASH.md, Option A). It is not one
  block that is either warm or cold: `build_coaching_prompt()` appends all of
  `_CORE_SECTIONS` before any conditional section, so the prefix is already
  shaped [stable core][volatile tail] — 72% / 28% by tokens. With one
  breakpoint, a section flip (camera opens, FSM leaves a coaching_ state) or a
  reworded taste anchor rewrote all ~17.9k tokens; with two, it rewrites only
  the 28% tail. Measured over a 15-session arc: 20% miss rate, $0.53 of thrash
  per arc, of which this removes ~$0.38. Nothing moves — the rendered prompt is
  byte-identical, only the marker placement changes, so recency weighting
  (which is a property of token order) is untouched.

  PROMPT TAIL STABILISATION (2026-09-16) changed the shape the two paragraphs
  above describe, and the SECOND paragraph's arithmetic in particular. The
  breakpoint scheme is unchanged; what moved is where the volatile content
  lives. `build_coaching_prompt()` now emits a `[[TURN_TAIL]]` marker between the
  session-stable sections and everything per-turn, and `_split_turn_tail()`
  relocates that tail — the volatile conditionals, SESSION CONTEXT, the
  position-proximate injections and "User said:" — onto the user message. So the
  system message is byte-identical within a session (~84% of the assembled
  prompt), the core/conditional breakpoint now falls inside an all-stable system
  message, and the "SESSION CONTEXT boundary" split described above is the
  LEGACY path: it still runs for anything assembled without the marker
  (warmkeeper, pre-existing captures), never for a live coaching turn.

  WHY IDENTITY AND NOT A LONGER PREFIX. Anthropic takes explicit breakpoints and
  was already surviving the thrash; OpenAI's cache is automatic and, measured
  two-arm at 20s spacing, all-or-nothing — 99.7% cached on a byte-identical
  system message against 0.0% on the production shape, with 21,000-28,000 tokens
  of shared prefix already in place. Prefix length had been observed buying
  nothing, so the mechanism had to be identity.
  See docs/plans/EURA_PROMPT_TAIL_STABILISATION_PLAN.md.
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import logging
import os
import time
from typing import Any

from openai import AsyncOpenAI

from services.llm.model_router import PROVIDERS, call_openai_adaptive, get_route, reasoning_tokens_from
from services.llm.model_router import provider_for_model as _provider_for_model
from services.observability import turn_record

logger = logging.getLogger(__name__)


#: What the voice warm-up probe asks for. It never reads the reply — the point is to open the
#: connection and prime the prompt cache — so the budget only has to be a number every provider
#: will accept.
#:
#: NOT 1, WHICH IS WHAT IT WAS. One token is free on Anthropic and REFUSED by an OpenAI reasoning
#: model: "Could not finish the message because max_tokens or model output limit was reached."
#: Measured in production the day persona_response moved to gpt-5.6-terra — every warm cycle 400'd
#: and `warm_coaching_cache` caught it, so the coaching pre-warm silently stopped happening while
#: still appearing to run, which is the one job it has.
WARMUP_MAX_TOKENS = 16

# Below this ceiling a max_tokens stop is the CALLER'S INTENT, not a defect — the warm-up probe
# stops here on purpose. DERIVED from the warm budget rather than written twice: the two were
# independent constants (1 and 4), so raising the warm budget to satisfy terra would have started
# a WARNING on every warm cycle telling us to raise a ceiling we had just set deliberately. Steady
# noise in the warning stream is how a real truncation stops being noticed — which is the entire
# reason this constant exists.
_EXPECTED_TRUNCATION_MAX_TOKENS = WARMUP_MAX_TOKENS

_REQUEST_TIMEOUT = 30.0

# ---------------------------------------------------------------------------
# A1 (Phase F) — LEAKED REASONING. THE GATE RE-ROLLS; IT NEVER EDITS.
#
# Four Phase E turns shipped the model's own working to the user, and the worse half was not the
# scratchpad: `photo_reversed_comparison` T5 shipped "He asked two questions. Answer both." She
# refers to the user in the THIRD PERSON, to his face. Every voice instrument in that round
# scored those turns clean, because none of them asks who the string is addressed to.
#
# THE GATE SITS HERE, NOT IN THE CHAIN, and that is deliberate. This is the single choke point
# for both coaching tasks and it is the only place that still holds the `kwargs` needed to
# actually re-issue the call. A gate further down could only EDIT the string, and a gate that
# strips the scratchpad and ships the remainder is the A3 trap under a new name -- Phase E spent
# a P0 fixing a stage that deleted content and found a second one at close reducing a purchase
# turn to the single word "Good."
#
# THE RULE IS SHARED, not reimplemented: `controller.utterance_address.leaks_in` is the same
# function `harness/addressee.py` measures with. Two copies would drift and the round would
# eventually report a clean rate for a gate that had stopped catching anything.
_LEAK_RETRY_TIMEOUT = 12.0
#: THE RE-ROLL GETS ITS OWN CEILING, NOT THE CLIENT'S 30s. A second call inheriting
#: `_REQUEST_TIMEOUT` could add thirty seconds to a voice turn on top of the 9-14s reads Phase E
#: recorded before the coaching call even starts. That is not a budget, it is the absence of
#: one. Sized off the observed p50 of the first call with headroom, and kept a separate constant
#: so it can be tuned without touching the primary path.


def _leak_constraint(leaks: Any = ()) -> str:
    """The re-roll instruction for a turn that was not addressed to the user.

    QUOTES THE OFFENDING SENTENCES BACK, and the wave is why. The generic version of this string
    was measured on 33 runs: leaked 2, regenerated_clean 1, REGENERATED_STILL_LEAKING 1. On the
    same wave, the sensory arm fired twice and won twice -- and the only structural difference
    between them is that the sensory constraint hands the model something concrete (the garments
    the read holds) while this one described a category and hoped.

    That is the third time this repo has measured the same thing. The A2 arm's generic constraint
    produced a fresh phrasing of its own defect on the retry and was demoted to report-only. A
    constraint the model can satisfy while repeating itself buys a second call and nothing else.

    So this names THE EXACT SENTENCE. "He asked two separate questions." is not a category the
    model has to recognise in its own draft -- it is a string it has already written, handed back
    with an instruction to cut it. Whether that is enough is the next wave's measurement, and
    `regenerated_still_leaking` is what will say.
    """
    quoted = ""
    try:
        lines = [str(getattr(x, "sentence", "") or "").strip() for x in (leaks or ())]
        lines = [x for x in lines if x][:3]
        if lines:
            quoted = " These exact sentences must not appear: " + " | ".join(f'"{x}"' for x in lines) + "."
    except Exception:  # noqa: BLE001
        quoted = ""
    return (
        "\n\nCRITICAL: Your previous attempt contained your own reasoning or referred to the user "
        "in the third person." + quoted + " Speak DIRECTLY TO HIM, in the second person. Do not "
        "narrate how you are answering, do not instruct yourself, and do not describe the answer "
        "-- give it. Delete the narration and start with the answer itself."
    )


def _read_garments(verdict: Any) -> list[str]:
    """The garment descriptions this read actually holds."""
    out: list[str] = []
    try:
        for g in ((verdict or {}).get("perception") or {}).get("garments") or []:
            if isinstance(g, dict):
                d = str(g.get("description") or "").strip()
                if d:
                    out.append(d)
    except Exception:  # noqa: BLE001
        return []
    return out


def _affirmation_constraint(verdict: Any) -> str:
    """The re-roll instruction for a turn that claimed to see something it did not.

    THE INVERSE OF `_sensory_constraint`, and it quotes the artifact for the same reason: that is
    the only constraint shape this repo has measured winning. The sensory arm went 4 of 5 clean
    quoting the garments; the leak arm went 1 of 2 naming a category and 4 of 5 once it quoted the
    sentence. A constraint the model can satisfy while repeating itself buys a second call.

    THE DEFECT THIS ANSWERS is the governing one of the workstream: `ONE_OF_TWO` correctly declines
    to see a second look at T1, and the NEXT turn names two SEEDED CLOSET ITEMS as being on camera.
    So the constraint has to do two things at once -- fence the frame to what was actually read,
    and say plainly that the closet is not the frame.
    """
    seen = _read_garments(verdict)
    if seen:
        body = (
            f"Your read of the photo in front of you contains EXACTLY these: {', '.join(seen[:6])}. "
            "Nothing else is in that photo."
        )
    else:
        body = "You have NO read of this photo. Nothing in it is known to you."
    return (
        "\n\nCRITICAL: Your previous attempt claimed to see something that is not there. "
        f"{body} His closet is NOT the photo -- garments he owns are not on camera unless your "
        "read named them. Do not say a garment is visible, worn, or on camera unless it is in the "
        "list above. Talk about what you actually read, or say plainly that you cannot see it."
    )


def _sensory_constraint(verdict: Any) -> str:
    """The re-roll instruction for a turn that denied a read it was given.

    NAMES THE GARMENTS, and that is the whole design. The A2 arm one branch down was measured and
    LOST -- a generic "do not ask him to narrate" constraint produced "Let's hear it." on the
    retry, a fresh phrasing of the same defect -- and the lesson booked there is that a constraint
    the model can satisfy while repeating itself buys a second call and nothing else.

    A false sensory claim has something a generic constraint does not: THE ARTIFACT CAN BE QUOTED
    BACK. "You are looking at a puffer jacket" is not a rule she can comply with and still say the
    camera is not coming through. That is why this arm regenerates where A2 only reports.
    """
    names: list[str] = []
    try:
        perception = (verdict or {}).get("perception") or {}
        for g in perception.get("garments") or []:
            if isinstance(g, dict):
                d = str(g.get("description") or "").strip()
                if d:
                    names.append(d)
    except Exception:  # noqa: BLE001
        names = []
    seen = ", ".join(names[:6]) if names else "the outfit in the photo"
    return (
        "\n\nCRITICAL: Your previous attempt said you could not see, that the camera or the "
        f"image did not come through, or that you had no photo. THAT IS FALSE. You are looking at "
        f"a photo right now and your read of it is: {seen}. Answer from that read. Never describe "
        "your camera, your connection, or your own processing -- talk about the clothes."
    )


def _probe_constraint(verdict: Any) -> str:
    """The re-roll instruction for a turn that asked again instead of calling it.

    QUOTES THE GARMENTS, like every other arm that has been measured winning here. "Give a verdict"
    is a category and the round has now watched a category-shaped constraint lose three times; the
    model needs the thing it is supposed to have an opinion ABOUT.
    """
    seen = _read_garments(verdict)
    what = ", ".join(seen[:4]) if seen else "what you can see"
    return (
        "\n\nCRITICAL: Your previous attempt was nothing but a question -- you asked him what was "
        "wrong instead of telling him. You have already asked once and he has already said he is "
        f"unsure twice. You are looking at {what}. Say what YOU think: name the one thing that is "
        "weakest and what to do about it. You may still ask afterwards, but the verdict comes "
        "first and it must be a real opinion, not a hedge."
    )


#: V2 — the re-roll instruction for a turn that reassured before it asked.
#:
#: NAMES THE MOVE TO MAKE, not just the one to avoid. A constraint that only forbids gets obeyed
#: by going silent, and this round has watched a category-shaped constraint lose three times: the
#: three moves are named so there is somewhere for the turn to go.
_REAFFIRM_CONSTRAINT = (
    "\n\nCRITICAL: Your previous attempt told him the outfit was fine and THEN asked him what was "
    "wrong with it. That answers his concern before you have heard it, and the question after it "
    "can no longer be answered honestly. He said he was not sure. Do ONE of these instead, and "
    "lead with it: NAME which piece is the weak one and why; or OFFER a specific swap or "
    "adjustment; or, if he has said this more than once, say plainly that it may just not be the "
    "outfit for tonight. If you genuinely cannot tell which piece he means, ask -- but ask FIRST, "
    "with no reassurance in front of it."
)


def _sentence_budget_constraint(n: int, previous: str) -> str:
    """The re-roll instruction for a turn that overran an explicit sentence count.

    QUOTES HER OWN OVER-LONG TURN BACK AT HER, and that is not decoration -- it is the whole
    difference, measured on the three `43f3e774` turns against the real model at temperature 0.7:

      CATEGORY form ("He asked for one sentence. Answer in one sentence.")
        -> one sentence every time, and the content was GONE. A refusal on the first, generic
           pairing advice on the second, a fortune-cookie line on the third. It hit the count by
           abandoning the answer.

      CONCRETE form (this one)
        -> one sentence every time, carrying her actual judgment: "The trousers are doing the
           heavy lifting here and the whole thing lands really clean."

    Both satisfy the grader. Only one of them is still coaching, which is the argument for why a
    format gate has to hand the model the thing it is compressing rather than the target length.

    The explicit "not by cramming them together with dashes" is there because her house style
    joins clauses with an em dash, so the obvious way to satisfy a sentence count is to convert
    four sentences into one very long one -- passing the grader and changing nothing a listener
    would notice.
    """
    unit = "sentence" if n == 1 else "sentences"
    return (
        f"\n\nCRITICAL: He asked for exactly {n} {unit} and your previous attempt was longer:"
        f"\n\n{previous.strip()[:600]}\n\nRewrite it as {n} {unit}. Keep the single strongest "
        "judgment and DROP the rest -- not by cramming them together with dashes, by dropping "
        "them. No question at the end."
    )


def _ownership_constraint(missing: list, owns: list) -> str:
    """QUOTES BOTH SIDES -- what she wrongly called his, and what is actually in the closet.

    The round's measured principle, sixth application: a constraint naming a category ("do not
    claim he owns things") loses; one handing the model the two concrete lists wins, because the
    rewrite it needs is a substitution and it now has both terms.
    """
    not_his = ", ".join(str(m) for m in missing[:4]) or "those pieces"
    his = ", ".join(str(o) for o in owns[:6]) or "nothing yet"
    return (
        f"\n\nCRITICAL: You said he already owns {not_his}. HE DOES NOT. What he actually owns is: "
        f"{his}. Recommend the pieces you meant, but say plainly that they are things to GET -- "
        "never that he already has them. Telling a man he owns something he does not is how he "
        "turns up to the thing without it."
    )


_VOCABULARY_CONSTRAINT = (
    "\n\nCRITICAL: Your previous attempt named a part of your own system -- the camera, the "
    "connection, the model, the analysis, your end -- as the thing that failed. Never do that. "
    "You are a stylist, not a status page: say what you can or cannot see about the CLOTHES, in "
    "your own words, and never mention how you see."
)


#: A1 TELEMETRY. Read by the harness so the regeneration RATE is reportable, because a gate
#: firing on 15% of turns is a generation problem wearing a filter's clothes and the plan
#: pre-registers that threshold as a decision trigger rather than an observation.
LEAK_GATE_STATS: dict[str, int] = {
    "checked": 0,
    #: J6b — construction claims made about a product whose retrieved row cannot support them.
    #: Counted on every turn; the re-roll is a separate, default-off decision (`_j6b_rerolls`).
    "unsupported_product_claim_seen": 0,
    #: THE ARM'S OWN COUNTERS, declared rather than created on first write -- and the reason that
    #: convention exists is this commit. `unsupported_product_claim` was incremented without being
    #: declared, so the first `+= 1` raised KeyError INSIDE the gate's own try, the generic handler
    #: logged "LEAK SHIPPED, REGENERATION FAILED: 'unsupported_product_claim'", and the original
    #: text shipped. Two canaries read as "the constraint does not work" when no regeneration had
    #: run at all.
    "unsupported_product_claim": 0,
    "unsupported_product_claim_still_claiming": 0,
    "unsupported_product_claim_regenerated_clean": 0,
    # HOW MANY OF THOSE HAD A READ IN HAND. Without this, `false_sensory 0` and
    # `false_affirmation 0` are unreadable: they mean "she said nothing false about the photo"
    # and "there was no photo to be false about" equally well, and the wave cannot tell them
    # apart. The validation wave needed exactly this -- one hand-confirmed instance that the
    # offline re-derivation caught and the live gate did not, and no counter said why.
    "checked_with_a_read": 0,
    # A RE-ROLL THAT INTRODUCED A TRUTH DEFECT OF ITS OWN. Each arm's post-retry check only ever
    # re-ran ITS OWN predicate and returned, so a re-roll armed for shape (a probe, a sentence
    # budget) was never looked at for truth. The validation wave caught one: doubt_dense_occasion
    # regenerated a probe turn cleanly and the fresh turn called a `patterned jacket` a BOMBER,
    # then built three turns of advice on it. The offline instrument saw it in the shipped text
    # and every gate counter read clean.
    "reroll_introduced_untruth": 0,
    "reroll_reverted_to_original": 0,
    # THE HALF OF `reroll_introduced_untruth` THAT CANNOT REVERT. A SHAPE arm's re-roll that
    # invents something reverts to the original and moves both counters above. A TRUTH arm's
    # cannot: the original was false, which is why the arm fired. So this counts the crossings
    # -- armed on one untruth, shipped a different one -- and they SHIP, because reverting would
    # ship the defect the arm exists to kill. Split out because a reverted defect and a shipped
    # one are not the same finding and a single numerator hides which happened.
    "reroll_crossed_truth_arms": 0,
    # G2 — the invention arm. Named apart from `false_ownership` because they are different
    # predicates over different evidence, and folding them into one counter would make it
    # impossible to say which one is doing the work.
    "g2_invention": 0,
    "g2_invention_survived": 0,
    "g2_invention_regenerated_clean": 0,
    # O2, on the same arm and counted apart. #162: "make the log line say which fired."
    "g2_contradiction": 0,
    "g2_contradiction_survived": 0,
    "g2_contradiction_regenerated_clean": 0,
    # ARM C — the invented ATTRIBUTE. Counted apart from the garment arm because the two are
    # different claims about the world: one says he owns a thing that does not exist, the
    # other says he IS something she has never had any way to see.
    "g2_attribute": 0,
    "g2_attribute_survived": 0,
    "g2_attribute_regenerated_clean": 0,
    # C2. Its own arm rather than a third trigger on G2's: this turn is not false, it is
    # premature, and folding it in would make the shared counter mean two different things.
    "unanswered_buy_verdict": 0,
    "unanswered_buy_verdict_survived": 0,
    "unanswered_buy_verdict_regenerated_clean": 0,
    # C1's SECOND SCOPE — the combination she OFFERED, not the one she settled on. Counted
    # apart from the retrieval-side allocation because they fail differently: that one hands
    # the next search too high a ceiling, this one leaves an over-budget pair standing in
    # speech and then tells him it fits.
    "basket_overspend": 0,
    "basket_overspend_survived": 0,
    "basket_overspend_regenerated_clean": 0,
    # O1 — she ruled on a floor occasion without knowing the room. Counted apart from every arm
    # above because nothing she said is FALSE: the outfit may well be right. What is missing is
    # the one question that would settle whether it is.
    "blind_floor_endorsement": 0,
    "blind_floor_endorsement_survived": 0,
    "blind_floor_endorsement_regenerated_clean": 0,
    # BOARD #176 RULING 1 — the re-check of the full chain against the regenerated text.
    # `caught` is turns where the first re-roll fixed one defect and left another; `survived`
    # is turns where two regenerations could not produce clean text and we shipped the second
    # and logged both. A rising `survived` against a flat `caught` is the cap biting, which is
    # the number that would argue for raising it.
    "second_pass_caught": 0,
    "second_pass_survived": 0,
    "second_pass_regenerated_clean": 0,
    # A1 (Phase G, wave 1) -- THE FALSE SENSORY ARM. Counted apart from `leaked` because it is a
    # different defect with a different fix: a leak is a turn addressed to the wrong person, and
    # this is a turn that asserts an evidence state the artifact contradicts.
    "false_sensory": 0,
    "false_sensory_regenerated_clean": 0,
    "false_sensory_still_claiming": 0,
    # A4 -- NAMING THE MACHINE. Counted apart again, because it fires on turns the sensory arm
    # does not: a subsystem name is wrong whether or not a read succeeded.
    # THE OTHER DIRECTION (post-closing-wave). She claims sight she does NOT have. Counted apart
    # again: it is the same gate and a different defect with a different constraint.
    "false_affirmation": 0,
    "false_affirmation_regenerated_clean": 0,
    "false_affirmation_still_claiming": 0,
    "implementation_vocabulary": 0,
    "implementation_vocabulary_regenerated_clean": 0,
    "implementation_vocabulary_still_naming": 0,
    "leaked": 0,
    "asked_for_the_look": 0,
    # D4 -- SHE PROBED AGAIN INSTEAD OF CALLING IT. Separate counters again: this is not a truth
    # defect at all, it is a turn that is true and useless, and the second consecutive one is
    # the first that costs the user anything.
    "false_ownership": 0,
    "false_ownership_regenerated_clean": 0,
    "false_ownership_still_claiming": 0,
    "sentence_budget": 0,
    "sentence_budget_regenerated_clean": 0,
    "sentence_budget_still_over": 0,
    "reaffirm_before_probe": 0,
    "second_probe": 0,
    "second_probe_regenerated_clean": 0,
    "second_probe_still_probing": 0,
    "regenerated_clean": 0,
    "regenerated_still_leaking": 0,
    "regeneration_failed": 0,
}


def leak_gate_stats() -> dict:
    """Read-only view of this process's A1 counters."""
    return dict(LEAK_GATE_STATS)


try:
    from controller.sensory_truth import false_affirmation_claims as _false_affirm
    from controller.coaching_keywords import asks_for_n_sentences as _asks_for_n
    from services.mart.reference_card import claims_all_owned as _claims_all_owned
    from controller.coaching_keywords import expresses_doubt as _expresses_doubt
    from controller.coaching_keywords import is_a_bare_probe as _is_a_bare_probe
    from controller.coaching_keywords import reaffirms_before_probing as _reaffirms_first
    from controller.coaching_keywords import sentence_count as _sentence_count
    from controller.sensory_truth import false_sensory_claims as _false_sensory
    from controller.utterance_address import leaks_in as _leaks_in
except Exception:  # noqa: BLE001 — the gate is a safety net and must never be the thing that
    # breaks a coaching call. A missing rule means no gate, logged loudly, not a crash.
    _leaks_in = None  # type: ignore[assignment]
    _false_sensory = None  # type: ignore[assignment]
    _false_affirm = None  # type: ignore[assignment]
    _is_a_bare_probe = None  # type: ignore[assignment]
    _expresses_doubt = None  # type: ignore[assignment]
    _reaffirms_first = None  # type: ignore[assignment]
    _asks_for_n = None  # type: ignore[assignment]
    _claims_all_owned = None  # type: ignore[assignment]
    _sentence_count = None  # type: ignore[assignment]
    logger.warning("[LEAK_GATE] utterance_address unavailable — A1 gate is OFF")

# ---------------------------------------------------------------------------
# A2 (Phase F) — SHE ASKED HIM TO IDENTIFY WHAT SHE HAD ALREADY READ.
#
# `photo_long_session` T7 is the governing case and it is the Phase D defect verbatim, in the
# wave that declared it fixed: the photo arrives, vision succeeds at 10188ms naming a t-shirt,
# trousers, sneakers and a watch, `verdict_active` is True -- and she says "Let's hear it."
#
# THE READ WAS NOT MISSING AND THE DISPOSITION WAS NOT SUPPRESSING IT. `verdict_disposition` on
# that turn is "no", which `derive_disposition` returns for a hard occasion mismatch -- tee and
# sneakers for a wedding. That is a verdict ABOUT the outfit, not a flag saying the read may not
# be used. She had it and asked him for it anyway.
#
# SAME TREATMENT AS A1: regenerate, never edit, and share the rule with the instrument that
# measures it (`controller.observation_use`, validated on all 36 wave-3 runs at 5 flags and zero
# false positives). The observation is set on the module for the turn rather than threaded
# through every handler signature, matching how `LAST_CALL_CAPTURE` already works here.
try:
    from controller.observation_use import asks_him_to_supply_the_look as _asks_for_the_look
except Exception:  # noqa: BLE001 — same contract as above
    _asks_for_the_look = None  # type: ignore[assignment]
    logger.warning("[LEAK_GATE] observation_use unavailable — A2 gate is OFF")

# ---------------------------------------------------------------------------
# G2 (Phase I) — SHE NAMED A GARMENT THAT EXISTS NOWHERE.
#
# The SAME predicate the harness scores G1 with, imported rather than reimplemented.
# `controller/invention.py` takes stdlib only precisely so both sides can call it: writing it
# twice is the `garment_vocab` drift the harness's own AST test exists to prevent.
#
# WHY THIS ARM AND NOT THE OWNERSHIP ARM. `false_ownership` asks whether a named garment is IN
# the closet; this asks whether it exists AT ALL, against four sources -- closet, this turn's
# read, what he said earlier this session, and garments established in prior distilled
# sessions. All four of the wave's invention instances pass the ownership check clean.
#
# SOURCE 4 IS WHY THIS IS NOT JUST A WIDER OWNERSHIP CHECK. A garment established in session 1
# and referenced in session 3 is legitimate memory use and the ownership arm would flag it. The
# two-session falsifier (`probes/g1_source4_falsifier.py`) is the proof, and it is why this arm
# does not ship without `set_turn_memory` populated.
try:
    from controller.basket_budget import asserts_it_fits as _asserts_it_fits
    from controller.basket_budget import overspending_combinations as _overspending
    from controller.basket_budget import stated_total as _stated_total
    from controller.buy_verdict import verdict_without_an_answer as _verdict_unanswered
    from controller.contradiction import contradictions as _contradictions
    from controller.floor import blind_floor_endorsement as _blind_floor
    from controller.floor import floor_occasion_in_play as _floor_in_play
    from controller.floor import missing_code_question as _missing_code_q
    from prompts.eura_coaching_system import _FLOOR_OCCASION_TOKENS as _FLOOR_TOKENS
    from controller.invention import invented_attributes as _invented_attributes
    from controller.invention import invented_garments as _invented_garments
    from controller.invention import normalize_terms as _normalize_terms
    from controller.product_claims import unsupported_claims as _unsupported_claims
    from services.mart.garment_vocab import BARE_MATERIAL_HEADS as _GATE_MATERIAL_HEADS
    from services.mart.garment_vocab import GARMENT_NOUNS as _BASE_GARMENT_NOUNS

    # THE GATE READS A WIDER SET THAN THE SHOP PATH, and the two are right to differ. A
    # material word that names a garment out loud ("a flannel") is a garment claim here and a
    # modifier there; `BARE_MATERIAL_HEADS` says why it is a separate set.
    _GATE_GARMENT_NOUNS = frozenset(_BASE_GARMENT_NOUNS) | frozenset(_GATE_MATERIAL_HEADS)
except Exception:  # noqa: BLE001 — same contract as above
    _invented_garments = None  # type: ignore[assignment]
    _invented_attributes = None  # type: ignore[assignment]
    _normalize_terms = None  # type: ignore[assignment]
    _contradictions = None  # type: ignore[assignment]
    _blind_floor = None  # type: ignore[assignment]
    _floor_in_play = None  # type: ignore[assignment]
    _missing_code_q = None  # type: ignore[assignment]
    _FLOOR_TOKENS = ()  # type: ignore[assignment]
    _verdict_unanswered = None  # type: ignore[assignment]
    _overspending = None  # type: ignore[assignment]
    _stated_total = None  # type: ignore[assignment]
    _asserts_it_fits = None  # type: ignore[assignment]
    _unsupported_claims = None  # type: ignore[assignment]
    _GATE_GARMENT_NOUNS = frozenset()  # type: ignore[assignment]
    logger.warning("[LEAK_GATE] invention unavailable — G2/O2 gate is OFF")

#: G2's flag. Default OFF, and independent of every other flag in the round: it gates this arm
#: and nothing else. Read at call time so a test can flip it without a reload.
_G2_FLAG = "EURA_G2_INVENTION_REROLL"

#: O2's flag. SEPARATE FROM G2's, because #162 requires each flag to gate its trigger
#: INDEPENDENTLY of every other flag in the round -- they share one arm and one re-roll, and
#: that is a mechanism decision, not a rollout decision. Either can ship without the other.
_O2_FLAG = "EURA_O2_CONTRADICTION_REROLL"


def _g2_enabled() -> bool:
    return os.getenv(_G2_FLAG, "on").lower() not in ("0", "false", "no", "off")


def _o2_enabled() -> bool:
    return os.getenv(_O2_FLAG, "on").lower() not in ("0", "false", "no", "off")


#: C2's flag. Its own, per #162: independent of G2's and O2's.
_C2_FLAG = "EURA_C2_BUY_VERDICT_GATE"

#: C1's flag, shared with the retrieval-side allocation in `chat_handlers`. One flag, because
#: they are one item: a basket total that is only enforced in one of the two places it is spent
#: is the scope error #172 found, and shipping half of it behind its own switch would let that
#: happen again by configuration.
_C1_FLAG = "EURA_C1_BASKET_BUDGET"
#: J6b -- a construction or silhouette claim about a product she has only a title and a price for.
#: 21 of 72 archived turns that carried retrieved products (29%). Default OFF.
_J6B_FLAG = "EURA_J6_CLAIM_ABSTENTION"

#: O1's flag. Default OFF and independent of every other flag in the round, per #162.
_O1_FLAG = "EURA_O1_FLOOR_GATE"

#: BOARD #176 RULING 1's flag, and it needs one for a reason the ruling did not have to consider.
#: Three arms in the re-check table are NOT flag-gated -- `false_sensory`, `false_affirmation`
#: and `false_ownership` are the pre-existing always-on arms -- so an unflagged re-check would
#: change PRODUCTION behaviour with all eight Phase I flags off, and could add a SECOND model
#: call to the live voice path on a turn armed by the leak arm. Every other item in this round
#: ships behind a flag that defaults off; this one does not get to be the exception because its
#: ruling arrived last.
_CHAIN_RECHECK_FLAG = "EURA_G2_CHAIN_RECHECK"


def _c2_enabled() -> bool:
    return os.getenv(_C2_FLAG, "on").lower() not in ("0", "false", "no", "off")


def _j6b_enabled() -> bool:
    """Detect and count. This is the DEFAULT because the detection is what works."""
    return os.getenv(_J6B_FLAG, "").strip().lower() in ("1", "true", "yes", "on", "reroll")


def _j6b_rerolls() -> bool:
    """Whether the arm also REGENERATES. Off even when the arm is on, and the number behind that
    is n=6 rather than an argument.

    THE FIRST RULING WAS MADE ON FALSE EVIDENCE AND IS CORRECTED HERE. Two canaries logged
    "LEAK SHIPPED, REGENERATION FAILED: 'unsupported_product_claim'" and I read that as the model
    resisting the constraint. It was a KeyError: the counter was incremented without being
    declared in LEAK_GATE_STATS, so the first `+= 1` raised inside the gate's own try, the generic
    handler caught it, and the original text shipped. NO REGENERATION EVER RAN. The pre-PR review
    found it; the tests are in test_j6b_product_claims.py so it cannot happen silently again.

    RE-MEASURED WITH THE ARM ACTUALLY WORKING, three reps of `find_me_pieces`:

      gate fires        4        regenerated clean 1        survived regeneration 3
      shipped unsupported-claim turns   reroll 3/6     flag-off 3/6

    So the constraint DOES clear the defect -- one time in four -- and the shipped rate does not
    move at this n. That is a weaker claim than "no constraint can win" and it lands in the same
    place for a better reason: a second Sonnet call on every shop turn buys a one-in-four chance
    of clearing a defect whose real cause is upstream.

    THE UPSTREAM CAUSE, unchanged and still the point. The retrieved row for the boot in every one
    of these runs is title, brand, price, category, an image URL, a product URL, a seller domain.
    No description, no material, no last, no sole. Retrieval never fetched anything that could
    support a construction claim, so the honest rewrite is a sentence with no reason in it.

    Detection is the half that works -- 37 of 98 archived product turns -- and a counter in
    production is the deliverable. Set the flag to "reroll" to turn the arm back on.
    """
    return os.getenv(_J6B_FLAG, "").strip().lower() == "reroll"


def _product_claim_constraint(hits: list) -> str:
    """Hand back WHICH claim had no source, not a ban on construction language.

    G3's good case must survive -- a grounded mechanism is the product and an invented one is the
    defect -- so this names the specific unsupported words and leaves everything else alone. It
    also hands back a FACT rather than a sentence to recite, which is the standing shape for these
    constraints: `missing_code_question` records that a quoted line is what the phrase list
    `sensory_truth` lost to, because every one of these defects resamples a new phrasing.
    """
    worst = hits[0]
    terms = sorted({str(h.get("term")) for h in hits})[:4]
    quoted = ", ".join(f'"{t}"' for t in terms)
    return (
        "DELETE the words "
        + quoted
        + " from what you said about "
        + str(worst.get("product"))
        + ". The search returned its title and its price and NOTHING else -- no material, no "
        "construction, no last, no sole, no measurements -- so you do not know any of that about "
        "this one, and that includes knowing what it does NOT have.\n"
        "Rewrite the sentence using only: the brand, the name, the price, the colour if the title "
        "gives it, and WHY IT SUITS HIM, which you do know. If you want to say what that kind of "
        "piece is generally like, attach it to the CATEGORY and not to this product -- 'service "
        "boots in that range usually run slim' is fine, 'this one is slim' is not.\n"
        "Do not replace the words with synonyms. Saying 'sleek' or 'trim' instead of 'slim' is the "
        "same claim in different clothes and the same defect."
    )


def _c1_enabled() -> bool:
    return os.getenv(_C1_FLAG, "on").lower() not in ("0", "false", "no", "off")


def _o1_enabled() -> bool:
    return os.getenv(_O1_FLAG, "").lower() in ("1", "true", "yes", "on")


def _chain_recheck_enabled() -> bool:
    return os.getenv(_CHAIN_RECHECK_FLAG, "").lower() in ("1", "true", "yes", "on")


def _floor_constraint(question: str) -> str:
    """Hand back the QUESTION she skipped, never the name of the category.

    "Do not endorse without the dress code" is an abstraction and this gate has watched a
    category-shaped constraint lose three times. She already knows how to do this -- the archive
    has "That's Thursday sorted. What's the client like, formal or...?" -- so the constraint
    names the missing fact and lets her ask in her own voice.
    """
    return (
        f"\n\nCRITICAL: You just called that outfit right for the room, and you do not know "
        f"{question}. Do not rule yet. Give the recommendation if you have one, and ASK -- or "
        f"say plainly which part of it depends on the answer."
    )


def _basket_constraint(hits: list) -> str:
    """Hand back the two prices and the total. The arithmetic is the concrete thing.

    Says nothing about which one to drop -- that is a taste call and it is hers. What she may
    not do is put both up and then tell him they fit.
    """
    hit = hits[0] if hits else {}
    prices = hit.get("prices") or []
    slots = hit.get("slots") or []
    pair = " + ".join(f"${p:g} ({s})" for p, s in zip(prices, slots))
    return (
        f"\n\nCRITICAL: The arithmetic does not work. You have offered {pair}, which is "
        f"${hit.get('sum', 0):g} against his stated ${hit.get('total', 0):g}. "
        f"Say so plainly: name which combination actually fits, or tell him the pair he is "
        f"looking at is over. Do not tell him there is budget left when there is not."
    )


def _buy_verdict_constraint(question: str) -> str:
    """Hand back HER OWN QUESTION, which is the concrete thing she skipped.

    ONE GATE, NOT SEVEN PREREQUISITES. Returnability and climate on a 30-word voice turn is an
    intake form, and it has been proposed and rejected twice. The instruction is to hold or
    answer conditionally -- not to interrogate.
    """
    return (
        f'\n\nCRITICAL: You asked "{question.strip()[:120]}" and he has not answered it. '
        f"Do not give an unconditional buy verdict on an open question. Either ask it once more "
        f"in a single short sentence, or answer CONDITIONALLY -- say what your answer depends on. "
        f"A sale price is not an answer to what it replaces."
    )


def _contradiction_constraint(hits: list) -> str:
    """Quote the contradiction back. Same pattern as every constraint on this gate: hand the
    model the concrete thing it did, never the name of the category it belongs to."""
    what = "; ".join(str(h) for h in hits[:2])
    return (
        f"\n\nCRITICAL: That turn contradicts itself — {what}. "
        f"Pick ONE position and say it once. If the honest answer is that it depends, say what "
        f"it depends on instead of saying both."
    )


def _invention_constraint(invented: list, available: list) -> str:
    """Hand the model the garments it MAY name, not the category it may not.

    The pattern that has worked six times on this gate: quote something concrete from the
    artifact rather than naming an abstraction. "Do not invent garments" is a category, and this
    gate has watched a category-shaped constraint lose three times.
    """
    named = ", ".join(sorted({str(r.get("garment") or "") for r in invented if r})[:4])
    have = ", ".join(str(x) for x in list(available)[:12]) or "nothing on record"
    return (
        f"\n\nCRITICAL: You referred to {named} as something he has. There is no record of that — "
        f"not in his closet, not in the photo, and not in anything he has told you. "
        f"What he actually has is: {have}. "
        f"Rebuild the sentence using only those, or recommend the missing piece openly as "
        f"something to GET rather than something he owns. Do not name it as his."
    )


def _attribute_constraint(attributes: list) -> str:
    """Same pattern as `_invention_constraint`: quote the claim, name the missing source.

    Deliberately does NOT hand back a palette to use instead. There isn't one — that is the
    whole finding. The repair is to stop asserting and start asking, which is the behaviour
    arm A's interrogative guard exists to protect.
    """
    named = ", ".join(sorted({str(r.get("attribute") or "") for r in attributes if r})[:4])
    return (
        f"\n\nCRITICAL: You described {named} as if you knew it about him. You do not — "
        f"there is no photo this session and he has not told you. "
        f"Drop the claim. Either say the thing that is true without it, or ASK."
    )


_OBSERVATION_CONSTRAINT = (
    "\n\nCRITICAL: You can already SEE what he is asking about — it is described in the "
    "observation above. Do not ask him to tell you, show you, or name what is in the photo. "
    "Use what you read and answer. If a REGION is genuinely missing from the read, name that "
    "region specifically instead."
)

#: The read in hand for the turn being generated, plus his words. Set by the controller before
#: the coaching call and cleared after it, so the gate can ask the artifact question without a
#: signature change reaching every handler.
#:
#: A CONTEXTVAR, NOT A MODULE GLOBAL, and the distinction is a correctness one rather than a
#: style one. This holds PER-USER, PER-TURN state -- a verdict and his words -- and it gates a
#: regeneration decision. `reference_card._CARD_OUTCOMES` chose a ContextVar for the same reason
#: and says why in its own comment: the backend serves more than one user at a time. With a bare
#: global, two sessions interleaving at an await between `set_turn_observation` and the coaching
#: call would have user B's reply gated against user A's read -- a spurious regeneration on one
#: turn and a missed one on the other, with nothing in either artifact to show it.
#:
#: `default=None`, never a mutable default: a mutable default on a ContextVar is ONE shared
#: object for every context that never calls `.set()`, which is the leak the card outcomes
#: comment documents having actually hit.
_TURN_OBSERVATION: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "eura_turn_observation", default=None
)


def set_turn_observation(verdict: Any = None, said: str = "", probes: int = 0, owns: Any = None) -> None:
    """Hand the gate this turn's read. Safe to call with nothing; the gate is then inert.

    `probes` is how many turns in a row she has already answered with a question and called
    nothing (D4). Default 0 leaves every existing caller and every test on the old behaviour.
    """
    _TURN_OBSERVATION.set(
        {
            "verdict": verdict,
            "said": said or "",
            "probes": int(probes or 0),
            # B1 ENFORCEMENT (CD board #119 item 2). The card gate suppresses the CARD when she
            # claims the whole outfit is his; nothing checked the SENTENCE, so the false claim
            # shipped and condition 5 reported zero off the card measure.
            "owns": list(owns or []),
            # G2's sources 3 and 4, populated by `set_turn_memory` at
            # `_build_coaching_context`. Empty here means the arm is inert, which is the safe
            # direction: an empty evidence union makes EVERY named garment look invented.
            "history_said": [],
            "tier1": None,
            # J6b — the rows RETRIEVAL actually returned this turn, stamped by
            # `set_turn_products` at the narrator. Empty here means the arm is inert, which is
            # the safe direction and also the common one: every coaching turn has no catalogue.
            "products": [],
            # C2 — her own recent spoken turns, so the gate can find the qualifying question
            # this turn is answering. Sequence-scoped by nature: nothing in one sentence says
            # whether the question before it was answered.
            "her_recent": [],
        }
    )


def set_turn_products(products: Any = None) -> None:
    """J6b — hand the gate the product rows this turn is narrating.

    SEPARATE FROM `set_turn_observation` because the narrator runs AFTER it: the coaching context
    is built at the top of the turn and the search resolves later, so a single stamp would either
    run too early to see the products or too late to carry the read. `set_turn_memory` is split
    off the same observation for the same reason.
    """
    obs = dict(_TURN_OBSERVATION.get() or {})
    obs["products"] = [p for p in (products or []) if isinstance(p, dict)]
    _TURN_OBSERVATION.set(obs)


def set_turn_memory(history_said: Any = None, tier1: Any = None, her_recent: Any = None) -> None:
    """Sources 3 and 4 for G2 — what he said EARLIER this session, and what prior distilled
    sessions established.

    Separate from `set_turn_owns` for that function's own reason: the closet is known at
    `_build_coaching_context` and not before, and so is Tier 1. Called from the same place, so
    the gate sees what the coaching prompt sees.

    WITHOUT SOURCE 4 THIS GATE SUPPRESSES THE MEMORY FEATURE. A garment established in session 1
    and referenced in session 3 reads as an invention to any predicate that only knows the
    closet, and G2 would re-roll exactly the behaviour distillation was built to enable. The
    two-session falsifier is the proof and it fails with this unset.
    """
    obs = _TURN_OBSERVATION.get()
    if isinstance(obs, dict):
        _TURN_OBSERVATION.set(
            {
                **obs,
                "history_said": list(history_said or []),
                "tier1": tier1,
                "her_recent": list(her_recent or []),
            }
        )


def set_turn_owns(owns: Any) -> None:
    """Update just the closet on this turn's observation, in place.

    THE OWNERSHIP ARM WAS INERT ON THE TURNS THAT MATTER AND ITS UNIT TESTS ALL PASSED, which is
    register 20 for the fourth time in this round and the reason this function exists rather than
    a bigger `owns` argument on the call above.

    `set_turn_observation` runs at the top of `process_user_request`, before any handler. The
    closet comes from `_tier1_memory`, and the only place that is GUARANTEED loaded is
    `_build_coaching_context` -- the prefetch at FSM init is a background task that may not have
    finished. So the observation was being stamped with an empty closet, the arm read `owns == []`,
    took its own "no state, no claim" branch, and reported nothing. Every unit test passed because
    every one of them hands `owns` in directly.

    Called again from `_build_coaching_context`, where the closet is known, so the gate sees what
    the coaching prompt sees.
    """
    obs = _TURN_OBSERVATION.get()
    if isinstance(obs, dict):
        _TURN_OBSERVATION.set({**obs, "owns": list(owns or [])})


def clear_turn_observation() -> None:
    _TURN_OBSERVATION.set(None)


def _turn_observation() -> dict[str, Any]:
    """This context's read, or an empty one. Never raises."""
    return _TURN_OBSERVATION.get() or {
        "verdict": None,
        "said": "",
        "probes": 0,
        "owns": [],
        "history_said": [],
        "tier1": None,
        "her_recent": [],
    }


# Marker that separates the stable system-prompt prefix from the per-turn
# SESSION CONTEXT block in build_coaching_prompt(). Used by the Anthropic
# branch to split the system prompt for prefix caching.
_SESSION_CONTEXT_MARKER = "\n\n---\n\nSESSION CONTEXT"

# Boundary between the session-stable system prefix and everything that moves per
# turn. `build_coaching_prompt()` emits it exactly once; `_split_turn_tail()` below
# relocates the tail into the user message and drops the marker.
#
# MIRRORED, NOT IMPORTED AT MODULE SCOPE, for the same reason `turn_record` mirrors
# `_SESSION_CONTEXT_MARKER`: importing `prompts.eura_coaching_system` here would make
# this client depend on the whole prompt/knowledge/brand-graph import graph at import
# time. `tests/test_persona_client_cache_split.py` asserts the two stay equal, which
# is what makes a drift loud instead of a silent 9x.
_TURN_TAIL_MARKER = "\n\n---\n\n[[TURN_TAIL]]\n\n"


def _openai_cache_suffix(response: object) -> str:
    """` | cache_read=20024 | input_tok=28887 | output_tok=54` for the [PIPELINE] log line.

    THE GAP THIS CLOSES, and it was mine. #764 added token and cache telemetry to
    LAST_CALL_CAPTURE and to the turn record, but NOT to this log line — so the Anthropic branch
    printed `cache_read=` and the OpenAI branch printed nothing. The whole prompt-tail round
    turns on that number (0% on the old shape, 69.1% on the new), and the FIRST place anyone
    looks for it is Railway's log. I told Marcus to watch a field that was never emitted.

    Absent rather than zero when the provider reports no `prompt_tokens_details` — same rule the
    turn record follows, for the same reason: a 0 reads as "the cache missed" when the truth is
    "nobody measured".
    """
    u = getattr(response, "usage", None)
    if u is None:
        return ""
    parts = []
    details = getattr(u, "prompt_tokens_details", None)
    if details is not None:
        parts.append(f" | cache_read={int(getattr(details, 'cached_tokens', 0) or 0)}")
    parts.append(f" | input_tok={int(getattr(u, 'prompt_tokens', 0) or 0)}")
    parts.append(f" | output_tok={int(getattr(u, 'completion_tokens', 0) or 0)}")
    return "".join(parts)


def _tail_stays_in_system() -> bool:
    """EURA_TAIL_IN_SYSTEM=1 keeps the per-turn tail in the system message.

    Read at CALL time, not import time, so one process can serve both arms of a sweep and
    so this can be flipped on a running box without a deploy. Off by default: the relocation
    is the change, and a rollback that needs a deploy is not a rollback.
    """
    return os.getenv("EURA_TAIL_IN_SYSTEM", "").strip().lower() in ("1", "true", "yes", "on")


# Separator build_coaching_prompt() joins prompt sections with. The core/conditional
# breakpoint is derived by re-joining _CORE_SECTIONS the same way and matching that
# string against the head of the cached prefix, so this has to stay in step with
# `prompts.eura_coaching_system.build_coaching_prompt`.
_SECTION_SEPARATOR = "\n\n---\n\n"


# Prompt-cache TTL. "1h" opts into the extended cache; anything else leaves the field off and
# takes Anthropic's 5-minute default. Env-controlled (EURA_PROMPT_CACHE_TTL) because the right
# answer FLIPS WITH TRAFFIC and the flip must not need a deploy.
#
# THE ECONOMICS, WHICH ARE NOT "LONGER IS BETTER". A cache read is ~0.1x base input either way,
# but the WRITE is 1.25x at 5 minutes and 2x at one hour. Break-even is 2 reads at 5m and 3 at 1h,
# so a longer TTL is a straight 60% surcharge on every write it fails to save.
#
# DEFAULT IS "5m", AND I SHIPPED "1h" FIRST BY REASONING ABOUT THE WRONG BLOCK. The argument for
# an hour was about the CORE: user-independent, byte-identical for everyone, org-scoped cache, so
# it only goes cold in the gaps between sessions and an hour collapses a morning onto one write.
# That part is still true. What it ignored is that there are TWO cached blocks, and the second one
# does not behave like the first.
#
# MEASURED ON A REAL FOUR-TURN CONVERSATION (2026-09-01, sandbox against the live model):
#     turn 1  read      0   write 28,323     cold, whole prompt
#     turn 2  read 28,323   write      0     perfect hit
#     turn 3  read 18,842   write  9,134     core hit, TAIL REWRITTEN
#     turn 4  read 18,842   write  9,152     core hit, TAIL REWRITTEN AGAIN
#
# The tail was `_CONDITIONAL_SECTIONS`, and 10 of its 51 gates flip mid-session — measured over 12
# real captured sessions, with `escalation` (current_state) alone cutting the prefix in 8 of them,
# plus already_stated, not_an_outfit_turn, conversation_closed, floor_qualify, camera_declined,
# filler_turn, accessory_earns_its_place, purchase_verdict and commerce_purchase. Those move on
# ordinary turns, so the tail was rewritten on most of them.
#
# THAT INVERTED THE TRADE. A write it fails to save costs 1.25x at 5m and 2x at 1h, so on a ~9.1k
# block rewritten most turns the extended TTL is a ~60% surcharge charged over and over, against a
# core-write saving that lands once and only when two sessions fall inside the same hour. Roughly
# 2 cents per turn out, a fraction of one cent back.
#
# "1h" REMAINS AVAILABLE and is the right call the moment the tail stops moving — WHICH IS WHAT
# PROMPT TAIL STABILISATION DID. Both cached blocks are now session-stable: the volatile sections
# moved onto the user message, so a camera open or an FSM state change no longer rewrites anything
# cached. The default is still "5m" because flipping it is a live cost decision, not a code one,
# and the break-even (3 reads at 1h) depends on real session length. The tell is unchanged:
# cache_write on the [PIPELINE] stage=coaching_llm line. Quiet now means an hour would buy
# something, and after this change it should be quiet.
def _normalize_cache_ttl(raw: str | None) -> str:
    """Env string -> "1h" or "5m". A PURE function so the env contract is testable without
    `importlib.reload`: reloading this module swaps `PersonaClient` and `LAST_CALL_CAPTURE` for
    fresh objects while other modules (eura_mcp.diagnostics, the rewrite-snapshot tests) still
    hold the old ones — an order-dependent flake to buy one assertion."""
    return "1h" if (raw or "").strip().lower() == "1h" else "5m"


_CACHE_TTL = _normalize_cache_ttl(os.getenv("EURA_PROMPT_CACHE_TTL", "5m"))


# One dict per block, never a shared literal: these go into a request body and a caller mutating
# one in place would silently retag the others. Reads the module global at CALL time so a test can
# set it without reconstructing anything.
def _cache_control() -> dict:
    return {"type": "ephemeral", "ttl": "1h"} if _CACHE_TTL == "1h" else {"type": "ephemeral"}


# Label per cache_control block, keyed by how many blocks carry one. Two is the
# coaching shape (core + conditional tail); one is the fallback. Anything else gets
# positional labels — see _cache_prefix_hashes.
_CACHE_BLOCK_LABELS = {1: ("prefix",), 2: ("core", "tail")}

# Chars of sha256 kept per block on the [PIPELINE] line. 8 hex chars is plenty to
# tell "this block changed" from "it didn't" across one arc.
_PREFIX_HASH_CHARS = 8

# Last coaching LLM call, for the harness. The ONE place the system message and the user
# message are both in scope: the system prompt is captured by eura_persona.LAST_PROMPT_CAPTURE
# on the way out of get_system_prompt, but the handlers build the user message AFTERWARDS, and
# that is where FOLLOW_UP_RULE / CHOOSE_RULE / LEAD_RULE actually land. Without this the content
# that most constrains the reply is invisible to Phase 1 and Phase 2.
#
# Mirrors the LAST_PROMPT_CAPTURE discipline (controller/taste_context.py:25 cites it as the
# pattern): module global, written on the live path, read by nothing on it.
LAST_CALL_CAPTURE: dict | None = None

#: Monotonic per-call counter, stamped into every capture.
#:
#: WHY A SEQUENCE AND NOT A CLEAR. `begin_rewrite_capture` runs AFTER the coaching call — it
#: takes the model's response as its argument — and it used to null this global to stop a
#: CANNED turn (no coaching call) reporting the previous turn's numbers. Correct intent,
#: wrong mechanism: it destroyed the very call data it wanted to report, so `llm_resp_chars`
#: and `llm_finish_reason` have read None in every harness artifact since I2 shipped.
#:
#: The sequence separates the two cases without destroying either: a capture whose seq the
#: reader has not seen before is THIS turn's, and one it has already consumed is stale.
LAST_CALL_SEQ: int = 0


class PersonaClient:
    """Task-routed LLM client. One instance per task.

    Usage:
        persona = PersonaClient("persona_response")
        result = await persona.analyze_with_text_async(
            prompt="...",
            system_message="...",
            max_tokens=180,
        )
    """

    def __init__(self, task: str, model: str | None = None, provider: str | None = None):
        """task picks the route; `model` OVERRIDES it for an A/B probe (board #549).

        The route stays the source of truth for production — an override is something a caller asks
        for explicitly, per call, and never a default. When `model` is given and `provider` is not,
        the provider is inferred from the model name, so a caller says `model="gpt-5.6-terra"` and
        does not also have to know which SDK speaks to it.

        Symmetrical with call_verdict_llm's override on THE READ (#547), so both taste-bearing and
        taste-blind layers are probed the same way rather than through two different mechanisms.
        """
        self.task = task
        route = get_route(task)
        self.provider = route["provider"]
        self.model = route["model"]
        if model:
            self.model = model
            self.provider = provider or _provider_for_model(model)
        # 2026-05-26: [PIPELINE] last coaching-call latency (ms), read by
        # MiraController for the per-turn summary line. None until first call.
        self.last_call_ms: float | None = None

        provider_cfg = PROVIDERS[self.provider]
        api_key = os.getenv(provider_cfg["api_key_env"])
        if not api_key:
            raise ValueError(f"Missing {provider_cfg['api_key_env']} for provider={self.provider} task={task}")

        if self.provider == "anthropic":
            from anthropic import AsyncAnthropic  # lazy import — keeps module loadable when SDK absent

            self._client = AsyncAnthropic(api_key=api_key, timeout=_REQUEST_TIMEOUT)
        elif provider_cfg["openai_compatible"]:
            kwargs: dict[str, Any] = {"api_key": api_key, "timeout": _REQUEST_TIMEOUT}
            if provider_cfg["base_url"]:
                kwargs["base_url"] = provider_cfg["base_url"]
            self._client = AsyncOpenAI(**kwargs)
        else:
            raise NotImplementedError(
                f"PersonaClient does not support provider={self.provider} for task={task}. "
                f"Add a branch in __init__ + analyze_with_text_async."
            )

        logger.info(f"PersonaClient[{task}] → {self.provider}:{self.model}")

    def _gemini_extra_body(self) -> dict | None:
        """Disable thinking for Gemini 2.5 models — maps max_tokens 1:1 to output."""
        if self.provider != "google":
            return None
        return {"extra_body": {"google": {"thinking_config": {"thinking_budget": 0}}}}

    @staticmethod
    def _core_section_body() -> str:
        """The `_CORE_SECTIONS` half of a coaching prompt, joined exactly as the
        prompt module joins it. "" when it can't be derived.

        This is the one place `persona_client` reaches into the prompt module's
        private names. It is a deliberate trade: the alternative — having
        `build_coaching_prompt()` emit a marker constant at the boundary — is
        cleaner but edits `prompts/eura_coaching_system.py`, which is on the
        do-not-modify list because its section ORDER is load-bearing for recency
        weighting. Reading the names costs nothing at the prompt module's end;
        writing to it risks what she says.

        The coupling's failure mode is quiet, which is the real hazard: rename
        `_CORE_SECTIONS`, and this returns "" — the caller falls back to today's
        single breakpoint, no error, no test failure, cost silently back to the
        20%-miss baseline. `tests/test_persona_client_cache_split.py` is what
        makes that loud; it asserts the split actually lands, not merely that the
        code path is reachable.
        """
        try:
            from prompts.eura_coaching_system import _CORE_SECTIONS, _PROMPT_SECTIONS
        except Exception:  # pragma: no cover — import-time breakage, not a runtime path
            logger.warning("cache split: prompts.eura_coaching_system core names unavailable")
            return ""
        return _SECTION_SEPARATOR.join(_PROMPT_SECTIONS[s] for s in _CORE_SECTIONS if s in _PROMPT_SECTIONS)

    @staticmethod
    def _split_turn_tail(system_message: str | None, prompt: str) -> tuple[str | None, str]:
        """Move the per-turn tail out of the system message and onto the user message.

        Returns `(system_message, prompt)`. A system message with no marker — every
        non-coaching prompt, the warmkeeper's synthetic one, anything assembled before
        this shipped — comes back untouched, so this is a no-op off the coaching path.

        WHY THE USER MESSAGE AND NOT JUST A REORDER. Reordering the conditionals inside
        the system message lengthens the identical PREFIX, and Anthropic pays for that
        because it takes explicit breakpoints. OpenAI does not: the decisive two-arm test
        measured 99.7% cached on a byte-identical system message and 0.0% when it differed
        anywhere, with 21,000-28,000 tokens of shared prefix already in place. Prefix
        length had already been observed buying nothing, so identity is the mechanism —
        hold the system message fixed, and let the varying content ride the user turn.

        WHAT THE MODEL SEES IS UNCHANGED. The tail is prepended to the user message in
        the same order it appeared in the system message, so the assembled text reads
        exactly as it did before; only the role boundary moved. That matters because the
        position-proximate injections (5A lane vocab, 5C.1 accessory, 5C.2 camera, 12.1
        camera shortcut, 16.1 weather, 22 opinion-hold) live in that tail immediately
        before the "User said:" marker, and the register's A/B is unambiguous that their
        adjacency to the user turn is what makes them fire — prose bans moved 0/6 lanes,
        the same content injected adjacent to the turn moved 6/6. Nothing is inserted
        BETWEEN them and "User said:".
        """
        if not system_message or _TURN_TAIL_MARKER not in system_message:
            return system_message, prompt
        if _tail_stays_in_system():
            # ROLLBACK ARM, and the arm that isolates WHICH half of this change moved a
            # number. Rung 1 of the plan's ladder: the conditionals are reordered but the
            # tail stays in the system message, so Anthropic keeps the full win (it takes
            # explicit breakpoints and the stable block is longer) and OpenAI gets only a
            # longer prefix, which is the thing measured to buy nothing. Behaviourally it
            # differs from the default in exactly one respect — RECENT CONVERSATION, the
            # BACKOFF RULE and the position-proximate injections stay in the SYSTEM role
            # rather than moving to the user turn — which is the difference a repetition
            # regression would turn on.
            return system_message.replace(_TURN_TAIL_MARKER, _SECTION_SEPARATOR, 1), prompt
        stable, tail = system_message.split(_TURN_TAIL_MARKER, 1)
        # `stable` is what gets cached, so it must not keep a trailing separator that a
        # future section would sit on top of; `tail` carries its own leading content.
        return stable, f"{tail}\n\n{prompt}" if prompt else tail

    @staticmethod
    def _anthropic_system_blocks(system_message: str) -> list[dict]:
        """Split the system prompt into cached block(s) + a per-turn suffix.

        build_coaching_prompt() concatenates the stable personality content
        and a per-turn SESSION CONTEXT block separated by the marker
        "\\n\\n---\\n\\nSESSION CONTEXT". Splitting there lets us mark only
        the stable prefix as cacheable — the per-turn suffix changes every
        turn (transcript, items_mentioned_this_session, etc.) and would
        invalidate the cache if included in the cached block.

        The stable prefix is then split AGAIN at the core/conditional boundary,
        so the three blocks are [always-on core][conditional tail][per-turn].
        A conditional flip — camera opens and voice_mode drops, the FSM leaves a
        coaching_ state, the taste anchor is reworded at session end — rewrites
        the tail only; the 72% core stays warm. Both cached blocks are read
        points, and a breakpoint only caches what is ABOVE it, so the core
        breakpoint has to sit first. 2 of Anthropic's 4 breakpoints/request.

        Two fallbacks, both degrading to today's behaviour rather than to
        something worse:
        - marker absent (non-coaching system prompt) → cache the whole thing.
        - core body not a literal prefix of the stable half (a reorder, a rename,
          a substitution that landed above the boundary) → one cached block, as
          before. Never a mis-split.
        """
        if _SESSION_CONTEXT_MARKER not in system_message:
            # The coaching path now reaches here BY DESIGN: `_split_turn_tail` has already
            # taken SESSION CONTEXT (and the volatile conditionals above it) onto the user
            # message, so what is left is core + the session-stable conditionals. That is
            # the whole system message and it is cacheable end to end — but still split at
            # the core boundary, because a stable gate CAN flip once (the occasion becomes
            # known at turn 3, a taste anchor loads) and when it does only the smaller
            # block should be repaid. This is "move the cache breakpoint to the
            # stable/volatile boundary" from the plan: after the relocation that boundary
            # IS the system/user boundary, so the breakpoint left to place is core/stable.
            return PersonaClient._core_split_blocks(system_message, None)

        stable, volatile = system_message.split(_SESSION_CONTEXT_MARKER, 1)
        return PersonaClient._core_split_blocks(stable, {"type": "text", "text": _SESSION_CONTEXT_MARKER + volatile})

    @staticmethod
    def _core_split_blocks(stable: str, volatile_block: dict | None) -> list[dict]:
        """`stable` as [core][rest], both cached, plus an optional uncached suffix.

        Falls back to one cached block when the core body is not a literal prefix of
        `stable` (a reorder, a rename, a substitution that landed above the boundary) —
        degrading to today's behaviour rather than to a mis-split.
        """
        core = PersonaClient._core_section_body()
        blocks: list[dict]
        # `len(stable) > len(core)` guards the degenerate case where nothing
        # conditional rendered: a second block would be empty, and an empty text
        # block is rejected by the API.
        if core and stable.startswith(core) and len(stable) > len(core):
            blocks = [
                {"type": "text", "text": core, "cache_control": _cache_control()},
                {"type": "text", "text": stable[len(core) :], "cache_control": _cache_control()},
            ]
        else:
            blocks = [{"type": "text", "text": stable, "cache_control": _cache_control()}]
        if volatile_block is not None:
            blocks.append(volatile_block)
        return blocks

    @staticmethod
    def _cache_prefix_hashes(system_blocks: list[dict] | None) -> str:
        """`core:1a2b3c4d,tail:5e6f7a8b` — sha256[:8] per cache_control block.

        The instrument the analysis deferred (PROMPT_CACHE_THRASH.md §2): one
        write in the measured arc (+2,136 tok) was unattributable because no
        prefix hash was emitted anywhere. A hash that changed AND a non-zero
        cache_write on the same line says which block was rebuilt and therefore
        what moved it. With two blocks it has to be per-block — otherwise the
        second breakpoint makes the system cheaper and less debuggable at once.
        """
        if not system_blocks:
            return ""
        cached = [b for b in system_blocks if b.get("cache_control")]
        if not cached:
            return ""
        labels = _CACHE_BLOCK_LABELS.get(len(cached)) or tuple(f"b{i}" for i in range(len(cached)))
        return ",".join(
            f"{label}:{hashlib.sha256((b.get('text') or '').encode('utf-8')).hexdigest()[:_PREFIX_HASH_CHARS]}"
            for label, b in zip(labels, cached)
        )

    @staticmethod
    def _cache_block_sizes(system_blocks: list[dict] | None) -> str:
        """`core:49812,tail:39104,session:24301,total:113217` — characters per system block.

        WHAT THIS ADDS, STATED NARROWLY, because the total was NOT missing: `stage=prompt_assembly`
        in controller/eura_persona.py has logged `chars=` for the whole assembled prompt all along.
        What no instrument carried is the SPLIT — core vs conditional tail vs the per-turn suffix —
        and the split is what makes trimming decidable. A total that grew tells you to act; it does
        not tell you where, and the three blocks have completely different economics (the two cached
        ones are read at 0.1x, the suffix is re-read at full price on every single turn).

        WHY IT IS WORTH ADDING NOW. PROMPT_CACHE_THRASH.md measured the cached prefix at ~17.9k
        tokens on 2026-07-23 with EURA_SHOP_ENABLED=true. A driven turn on 2026-09-01 measured
        28,323 with shop OFF — 58% growth in five weeks. A prompt grows one well-argued section at
        a time and no single diff looks large, so the series matters more than any one reading.

        EMITTED BEFORE `finish=`, WHICH IS NOT COSMETIC. `scripts/cache_thrash_audit._CALL` pins a
        strict field sequence from `finish=` through `input_tok=`, and then takes prefix_hash with
        `.*` to end of record on its documented invariant that prefix_hash is LAST. Both ends are
        therefore closed, and both failures are SILENT — the regex keeps matching and quietly loses
        attribution rather than erroring:
          - appended AFTER prefix_hash -> lands inside the hashes group and is fed to
            `_split_hashes`, surviving today only by luck (`_HASH_PAIR` wants exactly 8 hex chars,
            so a block sized in [10000000, 99999999] would register as a bogus hash).
          - inserted BETWEEN input_tok and prefix_hash -> the optional hash group stops matching,
            the line still parses, and per-block attribution silently becomes {} forever.
        The span between `stage=coaching_llm` and `finish=` is absorbed by a non-greedy `.*?`, so
        it is the one slot that costs the audit nothing. Tests pin both ends.

        CHARACTERS, NOT TOKENS, on purpose: this runs on the voice path, so it must not import a
        tokenizer or make a counting call. cache_read/cache_write on the same log line already
        carry the exact token counts for the cached blocks — chars are here to attribute the
        total ACROSS blocks (including the uncached per-turn suffix, which no token field
        reports) and to make growth visible over time. ~3.5-4 chars/token is the usual ratio.

        The uncached SESSION CONTEXT block is labelled `session` and counted in `total`: it is
        re-read at full price every single turn, so leaving it out would understate the per-turn
        cost of the thing most likely to be quietly growing.
        """
        if not system_blocks:
            return ""
        cached = [b for b in system_blocks if b.get("cache_control")]
        labels = _CACHE_BLOCK_LABELS.get(len(cached)) or tuple(f"b{i}" for i in range(len(cached)))
        parts = [f"{label}:{len(b.get('text') or '')}" for label, b in zip(labels, cached)]
        volatile = sum(len(b.get("text") or "") for b in system_blocks if not b.get("cache_control"))
        if volatile:
            parts.append(f"session:{volatile}")
        parts.append(f"total:{sum(len(b.get('text') or '') for b in system_blocks)}")
        return ",".join(parts)

    # 2026-05-27: Fix 14 — temperature variation. Coaching responses at 0.7
    # were nearly identical across sessions ("That's actually the sweet spot"
    # appeared verbatim three sessions in a row). The temperature sweep
    # harness (tests/test_temperature_variation.py) at 4 inputs x 6 temps x
    # 3 runs found 0.9 hits the highest variation (avg 0.64 pairwise edit
    # distance vs 0.57 at 0.7) with zero coherence issues, stable length,
    # and well inside Anthropic's safe range. Override happens here so the
    # ~10 chat_handlers callers that pass `temperature=0.7` explicitly all
    # get the bump without changing each call site. Other PersonaClient
    # tasks (intent classification doesn't route here; combiner uses its
    # own path) are unaffected.
    PERSONA_RESPONSE_TEMPERATURE: float = 0.9

    # 2026-05-27: Fix 19b — coaching response hard ceiling. Three rounds of
    # prompt-based density rules failed on knowledge-heavy turns; combining
    # the Fix 19a entry reduction (knowledge_selector default 5 → 3) with a
    # structural max_tokens cap gives Haiku no room to overshoot. Task-scoped:
    # only persona_response gets the cap, so taste extraction / distillation /
    # clarification continue with their existing larger budgets. Applied as
    # min(caller_value, ceiling) so a caller that explicitly requests LESS
    # still wins.
    #
    # 2026-05-27 Fix 21: dropped 250 → 150 — 250 tokens ≈ 900 chars never bound,
    # responses still ran 300-430 chars. 150 tokens ≈ 110 words ≈ 550 chars ≈
    # 2-3 sentences, which is the actual length we want.
    PERSONA_RESPONSE_MAX_TOKENS: int = 150

    async def analyze_with_text_async(
        self,
        prompt: str,
        max_tokens: int = 500,
        temperature: float = 0.7,
        system_message: str | None = None,
        model: str | None = None,
        response_format: dict | None = None,
        bypass_response_ceiling: bool = False,
    ) -> dict:
        """Drop-in replacement for OpenAIClient.analyze_with_text_async.

        Returns dict with `response` (text or parsed JSON keys), `_finish_reason`,
        and (Anthropic only) cache usage telemetry under `_cache`.
        """
        # 2026-05-26: [PIPELINE] Stage 7 — time the coaching LLM call. last_call_ms
        # is read back by MiraController for the per-turn summary line; the
        # stage=coaching_llm log line gives the per-call number + provider/model
        # directly (no session/user in scope here — correlate via the summary line).
        _t0 = time.monotonic()
        # PROMPT TAIL STABILISATION — relocate the per-turn tail onto the user message so
        # the system message is byte-identical from turn to turn within a session. Done
        # HERE, at the single point every coaching call funnels through, rather than at the
        # ~14 handler call sites that assemble their own user message: those files are on
        # the do-not-modify list, and threading a second return value through all of them
        # would be fourteen chances to drop it silently. The content and its order are
        # unchanged; only the role boundary moves.
        #
        # BEFORE the capture below, deliberately: LAST_CALL_CAPTURE and turn_record are
        # meant to describe what went on the wire, and after this line that is exactly what
        # they hold — the two fields together still carry every byte of the assembled
        # prompt, so no harness instrument loses content, it just reads it from `prompt`
        # instead of `system_message` for the sections that moved.
        _assembled = system_message
        system_message, prompt = self._split_turn_tail(system_message, prompt)
        # Capture both messages for the harness (see LAST_CALL_CAPTURE). Read-only, guarded,
        # and first so a later raise still leaves the inputs of the failing call inspectable.
        try:
            global LAST_CALL_CAPTURE, LAST_CALL_SEQ
            LAST_CALL_SEQ += 1
            LAST_CALL_CAPTURE = {
                "seq": LAST_CALL_SEQ,
                "task": self.task,
                "system_message": system_message,
                "prompt": prompt,
            }
        except Exception:
            pass  # instrumentation must never break a coaching call
        # Fix 14 — task-scoped temperature override (see PERSONA_RESPONSE_TEMPERATURE
        # docstring above). Single source of truth; the override is invisible to
        # callers and won't drift if someone later patches a default elsewhere.
        # DEBUG-level log when the override actually changed the caller's value
        # so a future maintainer hunting for "why did temp=0.5 become 0.9" has
        # a breadcrumb.
        if self.task == "persona_response" and temperature != self.PERSONA_RESPONSE_TEMPERATURE:
            logger.debug(
                f"PersonaClient[{self.task}] temperature override: {temperature} → {self.PERSONA_RESPONSE_TEMPERATURE}"
            )
            temperature = self.PERSONA_RESPONSE_TEMPERATURE
        # Fix 19b — task-scoped max_tokens ceiling. Caps the caller's value
        # to PERSONA_RESPONSE_MAX_TOKENS via min() so a caller that
        # intentionally requests fewer tokens still wins.
        #
        # R4 Pass 3 (Problem 9): bypass_response_ceiling lets commerce product
        # narration opt out. That path already sizes its budget per requested
        # item count (180 / 320) and enforces its own density via prompt rules
        # ("keep each pick to one tight line"), so the 150 coaching ceiling was
        # silently truncating multi-item narration (e.g. 5 picks clipped to 4).
        # The flag is intent-agnostic — the caller declares its budget is
        # authoritative; this client stays ignorant of commerce/intent.
        if (
            self.task == "persona_response"
            and not bypass_response_ceiling
            and max_tokens > self.PERSONA_RESPONSE_MAX_TOKENS
        ):
            logger.debug(
                f"PersonaClient[{self.task}] max_tokens ceiling: {max_tokens} → {self.PERSONA_RESPONSE_MAX_TOKENS}"
            )
            max_tokens = self.PERSONA_RESPONSE_MAX_TOKENS

        # Per-turn record (board #127): capture the coaching prompt HERE, at the
        # last point before it goes on the wire, so the stored hash describes what
        # the model actually saw rather than what an assembler intended.
        # Provider-agnostic (outside the anthropic branch) so it survives a route
        # change. No-op when no turn is open: a pure dict write, no I/O.
        #
        # NOT scoped to task="persona_response". Every PersonaClient in the system
        # is a coaching call — `MiraController._build_persona_client` is the only
        # constructor and it is called for exactly two tasks, persona_response and
        # coaching_read. Extraction, distillation and clarification do not route
        # here at all. So a task filter buys no noise reduction and costs a blind
        # spot: a coaching_read turn would record no prompt and no LLM telemetry,
        # indistinguishable from a turn where no model ran. `task` is recorded in
        # the payload, so nothing becomes ambiguous by widening this.
        # THE ASSEMBLED PROMPT, NOT THE POST-SPLIT SYSTEM MESSAGE. `record_prompt` splits on
        # SESSION CONTEXT and stores the volatile block verbatim every turn, because that
        # block is what tells "she ignored a known preference" from "the preference never
        # reached the prompt" (turn_record.MAX_VOLATILE_CHARS and the comment above it).
        # After `_split_turn_tail` the system message no longer contains that marker, so
        # passing it here would record `prefix_split=False` and a constant per-session hash
        # — the instrument would go quiet without erroring, which is exactly the failure
        # mode turn_record's own comment warns about.
        turn_record.record_prompt(_assembled)

        if self.provider == "anthropic":
            kwargs: dict[str, Any] = {
                "model": model or self.model,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "messages": [{"role": "user", "content": prompt}],
            }
            system_blocks = self._anthropic_system_blocks(system_message) if system_message is not None else None
            if system_blocks is not None:
                kwargs["system"] = system_blocks
            # response_format is OpenAI-specific (e.g. {"type": "json_object"}).
            # Anthropic has no 1:1 equivalent on this client, so silently
            # falling through to plaintext parsing breaks the "drop-in
            # replacement" contract for any caller that depended on
            # structured-output guarantees. Fail loudly instead.
            if response_format:
                raise NotImplementedError(
                    f"PersonaClient[{self.task}]: response_format is not supported on the "
                    f"anthropic provider (response_format={response_format!r}). Coaching "
                    f"tasks don't use it; if a JSON-output caller is being routed here, "
                    f"either move that task to OpenAIClient or implement an Anthropic "
                    f"JSON-mode equivalent in this client."
                )
            try:
                response = await self._client.messages.create(**kwargs)
            except Exception as e:
                logger.error(f"PersonaClient[{self.task}] call failed: {type(e).__name__}: {e}")
                raise

            finish_reason = response.stop_reason
            if finish_reason == "max_tokens":
                # A ONE-TOKEN CALL TRUNCATING IS NOT NEWS. The voice warmkeeper deliberately asks
                # for max_tokens=1 to prime the connection and the prompt cache, so this fired a
                # WARNING on every warm cycle telling us to "consider raising max_tokens
                # (current=1)" — advice that would break the thing it is describing. Steady noise
                # in the warning stream is how a real truncation stops being noticed, which is the
                # only reason this line exists.
                if max_tokens <= _EXPECTED_TRUNCATION_MAX_TOKENS:
                    logger.debug(f"PersonaClient[{self.task}] truncated as expected (max_tokens={max_tokens})")
                else:
                    logger.warning(
                        f"PersonaClient[{self.task}] response truncated (stop=max_tokens). "
                        f"Consider raising max_tokens (current={max_tokens})."
                    )
            # Anthropic returns content as a list of typed blocks (text, tool_use, ...).
            # Coaching only emits text blocks; concatenate any present.
            content = "".join(getattr(b, "text", "") or "" for b in response.content)
            # Fix 21b — persona_response truncation cleanup. The 150-token cap
            # (PERSONA_RESPONSE_MAX_TOKENS) is binding, so when Haiku overshoots
            # 2 sentences it gets cut mid-thought. Trim to the last terminal
            # punctuation so the user sees a complete (if shorter) response
            # instead of a fragment. Only fires on actual truncation; normal
            # responses pass through untouched. Other tasks have higher caps
            # and may legitimately end without terminal punctuation.
            if finish_reason == "max_tokens" and self.task == "persona_response" and content:
                last_terminal = max(content.rfind("."), content.rfind("?"), content.rfind("!"))
                if last_terminal > 0:
                    content = content[: last_terminal + 1]

            # A1 — THE LEAK GATE. Runs on the coaching tasks only, after the text exists and
            # before anything downstream can see it. REGENERATES, never edits: the string that
            # leaked is discarded whole and the call is re-issued with the constraint appended.
            content = await self._reroll_if_leaked(content, kwargs)

            usage = getattr(response, "usage", None)
            cache_info = (
                {
                    "cache_read": getattr(usage, "cache_read_input_tokens", 0) or 0,
                    "cache_write": getattr(usage, "cache_creation_input_tokens", 0) or 0,
                    "input": getattr(usage, "input_tokens", 0) or 0,
                    "output": getattr(usage, "output_tokens", 0) or 0,
                }
                if usage
                else None
            )

            self.last_call_ms = (time.monotonic() - _t0) * 1000
            # cache_read/cache_write were already computed above and then dropped on the floor.
            # They are the difference between a cheap turn and an expensive one: the cached prefix
            # is ~15k tokens, so a miss re-reads all of it at 1.25x write cost. Any claim about
            # prompt-cache thrash — e.g. that a mid-session section flip (voice_mode disappearing
            # when the camera opens) rebuilds the prefix — is unfalsifiable without these two.
            _cache = (
                f" | cache_read={cache_info['cache_read']} | cache_write={cache_info['cache_write']}"
                f" | input_tok={cache_info['input']}"
                if cache_info
                else ""
            )
            # Sits next to cache_write on purpose: the pair is the attribution. A
            # non-zero write with a changed hash names the block that was rebuilt;
            # a non-zero write with BOTH hashes unchanged means the cache expired
            # rather than being invalidated, which is a different fix.
            prefix_hashes = self._cache_prefix_hashes(system_blocks)
            _hashes = f" | prefix_hash={prefix_hashes}" if prefix_hashes else ""
            block_sizes = self._cache_block_sizes(system_blocks)
            _sizes = f" | prompt_chars={block_sizes}" if block_sizes else ""
            # I2 — the raw generation length as DATA, not only as a log line. The empty
            # spoken turns in the 2026-08-20 batch were hypothesised to be zero-length
            # generations; settling that needs resp_chars on the turn record a reviewer
            # reads, next to what the rewriter then did to it. (It was not the model.)
            try:
                if isinstance(LAST_CALL_CAPTURE, dict):
                    LAST_CALL_CAPTURE["resp_chars"] = len(content)
                    LAST_CALL_CAPTURE["finish_reason"] = finish_reason
                    # A3 (board #19). The cache pair went ONLY to `turn_record.record_llm_call`
                    # below, and the harness reads LAST_CALL_CAPTURE — so `rewrite_snapshot`
                    # forwarded a key nothing ever wrote and A3 came back n=0 on all 80 reps.
                    # That reads as a fact about caching and is a fact about plumbing.
                    #
                    # WRITTEN AT BOTH SITES, and at the same place as resp_chars, because the
                    # two sinks having different contents is what made this invisible: the
                    # numbers were demonstrably present in the logs the whole time.
                    if cache_info:
                        LAST_CALL_CAPTURE["cache_read"] = cache_info["cache_read"]
                        LAST_CALL_CAPTURE["cache_write"] = cache_info["cache_write"]
                        # COST CAPTURE. The same numbers go to `record_llm_call` below, but that
                        # writes the TURN RECORD, and `begin_turn` is called only in hume.py and
                        # visual_qa_service -- so on the MCP door, which is what the whole sweep
                        # runs on, they land nowhere. Exactly the plumbing failure the comment
                        # above this block describes for the cache keys, which is why they are
                        # written here beside them rather than trusted to the other sink.
                        LAST_CALL_CAPTURE["input_tok"] = cache_info["input"]
                        LAST_CALL_CAPTURE["output_tok"] = cache_info["output"]
                    LAST_CALL_CAPTURE["model"] = model or self.model
                    LAST_CALL_CAPTURE["provider"] = self.provider
            except Exception:
                pass
            logger.info(
                f"[PIPELINE] stage=coaching_llm | task={self.task} | provider={self.provider} | "
                f"model={model or self.model} | resp_chars={len(content)}{_sizes} | "
                f"finish={finish_reason} | latency_ms={self.last_call_ms:.0f}{_cache}{_hashes}"
            )
            # The same numbers onto the turn record. cache_write next to the
            # per-turn prefix hash is the pair that proves or kills the mid-session
            # cache-thrash theory: a hash that changed AND a non-zero write means
            # the 15.4k-token prefix was rebuilt on that turn.
            turn_record.record_llm_call(
                {
                    "provider": self.provider,
                    "model": model or self.model,
                    "task": self.task,
                    "latency_ms": round(self.last_call_ms, 1),
                    "finish_reason": finish_reason,
                    "resp_chars": len(content),
                    **({"prefix_hash": prefix_hashes} if prefix_hashes else {}),
                    # Beside prefix_hash for the same reason it exists: the hash says WHICH block
                    # moved, this says how big it was when it did. Growth is only legible as a
                    # series, so it has to land on the turn record, not just the log line.
                    **({"prompt_chars": block_sizes} if block_sizes else {}),
                    **(
                        {
                            "cache_read": cache_info["cache_read"],
                            "cache_write": cache_info["cache_write"],
                            "input_tok": cache_info["input"],
                            "output_tok": cache_info["output"],
                        }
                        if cache_info
                        else {}
                    ),
                }
            )
            return self._parse_text_or_json(content, finish_reason, cache_info)

        # OpenAI-compatible path (openai, mistral, google)
        messages = []
        if system_message is not None:
            messages.append({"role": "system", "content": system_message})
        messages.append({"role": "user", "content": prompt})

        kwargs = {
            "model": model or self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if response_format:
            kwargs["response_format"] = response_format

        # REASONING COSTS THE ANSWER, NOT JUST TIME. `PERSONA_RESPONSE_MAX_TOKENS = 150` is a
        # VISIBLE-OUTPUT budget on Anthropic and a REASONING-PLUS-OUTPUT budget on an OpenAI
        # reasoning model, so the model spends the whole allowance thinking and returns "".
        # Measured on 24 real captured prompts: 5/24 empty at 150 with reasoning on, 0/24 with
        # it capped — at BOTH 150 and 600. Raising the ceiling is not a substitute, because the
        # clamp is min(caller, ceiling) and `create_outfit` passes 250.
        #
        # WHAT AN EMPTY STRING BECOMES: "I didn't catch that. Say it again?" on a coaching turn
        # (14 of 172 in the bakeoff), and on a create_outfit turn a ValueError that the handler's
        # `except` answers with a hardcoded outfit — the same two sentences across 10 packs and
        # 4 personas, including dark leather sneakers proposed for a funeral service.
        #
        # SCOPED TO persona_response, NOT TO THE ROUTE. `coaching_read` is shared with two
        # reasoner stages (`phases.py`) and FIT_MODEL is already terra, so a route-level setting
        # lands in the verdict pipeline. That contaminated an entire camera wave before it was
        # caught, and the tell was a reasoner stage's p50 moving on a stage held fixed.
        if self.task == "persona_response":
            kwargs["reasoning_effort"] = "none"

        extra = self._gemini_extra_body()
        if extra:
            kwargs["extra_body"] = extra

        try:
            # ADAPTIVE (#549): a model override can point this at a family that rejects
            # max_tokens / temperature / response_format. Shared with THE READ's path so both
            # answer the same complaints the same way.
            response = await call_openai_adaptive(self._client.chat.completions.create, **kwargs)
        except Exception as e:
            logger.error(f"PersonaClient[{self.task}] call failed: {type(e).__name__}: {e}")
            raise

        finish_reason = response.choices[0].finish_reason
        if finish_reason == "length":
            logger.warning(
                f"PersonaClient[{self.task}] response truncated (finish=length). "
                f"Consider raising max_tokens (current={max_tokens})."
            )
        content = response.choices[0].message.content or ""

        # Fix 21b, carried across from the Anthropic branch. The 150-token cap is binding, so an
        # overshoot gets cut mid-thought; trim to the last terminal punctuation so the user hears
        # a complete-if-shorter line instead of a fragment. This branch shipped the fragment.
        # `length` is OpenAI's spelling of Anthropic's `max_tokens`.
        if finish_reason == "length" and self.task == "persona_response" and content:
            last_terminal = max(content.rfind("."), content.rfind("?"), content.rfind("!"))
            if last_terminal > 0:
                content = content[: last_terminal + 1]

        # A1 — THE LEAK GATE, on this branch too. It was called once, inside the anthropic
        # branch, so changing provider silently disabled every truth arm it carries. See
        # `_regenerate`. Same placement as the Anthropic call: after the text exists, before
        # anything downstream can see it.
        content = await self._reroll_if_leaked(content, kwargs)

        self.last_call_ms = (time.monotonic() - _t0) * 1000
        # I2 — the raw generation length as DATA, not only as a log line. The empty
        # spoken turns in the 2026-08-20 batch were hypothesised to be zero-length
        # generations; settling that needs resp_chars on the turn record a reviewer
        # reads, next to what the rewriter then did to it. (It was not the model.)
        try:
            if isinstance(LAST_CALL_CAPTURE, dict):
                LAST_CALL_CAPTURE["resp_chars"] = len(content)
                LAST_CALL_CAPTURE["finish_reason"] = finish_reason
                LAST_CALL_CAPTURE["model"] = model or self.model
                LAST_CALL_CAPTURE["provider"] = self.provider
                # TOKENS AND THE OPENAI CACHE, both of which used to be absent here.
                #
                # The harness reads LAST_CALL_CAPTURE, so with these missing every OpenAI run
                # recorded `usage: {model, provider}` and nothing else — which is why the terra
                # arms of the prompt-tail round could not be costed from their own artifacts and
                # the $/turn figure had to be INTERPOLATED from two endpoints measured elsewhere.
                # A cost decision resting on an interpolation is the thing this closes.
                #
                # THE OLD NOTE HERE SAID CACHE KEYS STAY ABSENT because "prompt caching is the
                # Anthropic mechanism". That was true of BREAKPOINTS, not of caching: OpenAI
                # caches automatically and reports it under `prompt_tokens_details.cached_tokens`.
                # Measured on gpt-5.6-terra, 20,024 cached tokens/turn once the system message is
                # stable. Still no `cache_write` key — OpenAI has no write surcharge to report, and
                # inventing a 0 there would be the wrong-default mistake #588 named.
                _u = getattr(response, "usage", None)
                if _u is not None:
                    LAST_CALL_CAPTURE["input_tok"] = int(getattr(_u, "prompt_tokens", 0) or 0)
                    LAST_CALL_CAPTURE["output_tok"] = int(getattr(_u, "completion_tokens", 0) or 0)
                    _details = getattr(_u, "prompt_tokens_details", None)
                    _cached = int(getattr(_details, "cached_tokens", 0) or 0) if _details else 0
                    LAST_CALL_CAPTURE["cache_read"] = _cached
        except Exception:
            pass
        logger.info(
            f"[PIPELINE] stage=coaching_llm | task={self.task} | provider={self.provider} | "
            f"model={model or self.model} | resp_chars={len(content)} | "
            f"finish={finish_reason} | latency_ms={self.last_call_ms:.0f}{_openai_cache_suffix(response)}"
        )
        # TOKEN COUNTS ON THE OPENAI-COMPATIBLE PATH — board #621/#623.
        #
        # This branch returned NO usage at all, and the consequence was measured rather than
        # theorised: THE TASTE has run on gpt-5.6-terra since the #553 flip, reads its counts out of
        # this dict, and has therefore recorded tokens_in=0, tokens_out=0 on EVERY PhaseRun since.
        # `phase_runs` is described in its own docstring as "the cost graph for free" — for one of
        # the four phases it has been a row of zeroes, and a zero reads as free rather than as
        # unmeasured. Verified live: PhaseRun(phase='fit', model='gpt-5.6-terra', tokens_in=0,
        # tokens_out=0) on a real fit call.
        #
        # THE CACHE KEYS STAY ABSENT, DELIBERATELY. Prompt caching is the anthropic branch's
        # mechanism, and the original note here is right that absent keys let a reader tell "no
        # cache on this provider" from "cache missed". Reporting cache_read=0 would be the same
        # wrong-default mistake #588 named, one layer over. So: the token counts we DO have, and no
        # invented ones.
        usage = getattr(response, "usage", None)
        usage_info = (
            {
                "input": int(getattr(usage, "prompt_tokens", 0) or 0),
                "output": int(getattr(usage, "completion_tokens", 0) or 0),
                # A reasoning model spends part of its completion thinking. On THE TASTE that share
                # is invisible without this, exactly as it was on THE READ (#621).
                "reasoning": reasoning_tokens_from(usage),
                # OpenAI's automatic prompt cache, and ONLY when the provider actually reports it.
                #
                # The original note on this branch said cache keys stay absent because "prompt
                # caching is the Anthropic mechanism". That was true of BREAKPOINTS and is no
                # longer true of caching: OpenAI caches automatically and reports the hit under
                # `prompt_tokens_details.cached_tokens`. The prompt-tail work turns entirely on
                # this number — 0% on the old prompt shape, 69.1% on the new — and until now the
                # only way to read it was an out-of-band probe.
                #
                # THE ABSENT-KEY RULE STILL HOLDS, and `test_the_openai_branch_reports_tokens_
                # and_invents_no_cache_stat` is right to enforce it: a provider that reports
                # nothing must produce NO key rather than a zero, because a zero reads as "the
                # cache missed" when the truth is "nobody measured". So this is conditional on
                # the details object EXISTING, not on its value — a real 0 from OpenAI is a
                # measurement and is reported.
                **(
                    {"cache_read": int(getattr(_pt_details, "cached_tokens", 0) or 0)}
                    if (_pt_details := getattr(usage, "prompt_tokens_details", None)) is not None
                    else {}
                ),
            }
            if usage is not None
            else None
        )
        turn_record.record_llm_call(
            {
                "provider": self.provider,
                "model": model or self.model,
                "task": self.task,
                "latency_ms": round(self.last_call_ms, 1),
                "finish_reason": finish_reason,
                "resp_chars": len(content),
                **({"input_tok": usage_info["input"], "output_tok": usage_info["output"]} if usage_info else {}),
                **({"reasoning_tok": usage_info["reasoning"]} if usage_info and usage_info["reasoning"] else {}),
                **({"cache_read": usage_info["cache_read"]} if usage_info and usage_info.get("cache_read") else {}),
            }
        )
        return self._parse_text_or_json(content, finish_reason, cache_info=usage_info)

    @staticmethod
    def _sensory_hits_impl(content: str) -> bool:
        """Does this turn deny a read the CURRENT artifact says it has?

        Bound to `_turn_observation` rather than taking the artifact as an argument, so it reads
        exactly the evidence the A2 arm beside it reads and the two cannot disagree about what
        this turn holds.
        """
        if _false_sensory is None:
            return False
        try:
            verdict = _turn_observation().get("verdict")
            return any(c.kind == "false_sensory" for c in _false_sensory(content, verdict))
        except Exception:  # noqa: BLE001 -- a detector must never cost the turn
            return False

    @staticmethod
    def _affirms_falsely_impl(content: str) -> bool:
        """Does this turn claim to see something the read does not hold?

        The garment vocabulary and the phrase extractor are imported lazily here for the same
        reason the rule itself is: this file must not take a hard dependency on the mart or the
        item layer, and a missing one has to degrade to "cannot check" rather than to a crash.
        """
        if _false_affirm is None:
            return False
        try:
            from controller.item_state import extract_item_phrases
            from services.mart.garment_vocab import canonical_garment

            def _phrases(text: str) -> list:
                return [p[0] if isinstance(p, tuple) else p for p in (extract_item_phrases(text) or [])]

            def _canon(text: str) -> str:
                try:
                    return canonical_garment(text) or ""
                except Exception:  # noqa: BLE001
                    return ""

            obs = _turn_observation()
            return bool(
                _false_affirm(
                    content,
                    obs.get("verdict"),
                    extract_garments=_phrases,
                    head_of=_canon,
                    said=obs.get("said") or "",
                )
            )
        except Exception:  # noqa: BLE001 -- a detector must never cost the turn
            return False

    @staticmethod
    def _buy_verdict_gap_impl(content: str) -> str:
        """C2 — her qualifying question, if this turn flips to yes without it being answered.

        Returns the QUESTION (so the constraint can quote it) or "". Inert without one: a buy
        verdict she never qualified is an ordinary answer, and gating it would make her ask
        before every recommendation.
        """
        if _verdict_unanswered is None or not _c2_enabled():
            return ""
        obs = _turn_observation()
        for question in reversed(list(obs.get("her_recent") or [])):
            q = str(question or "")
            if _verdict_unanswered(
                content,
                her_question=q,
                his_replies=list(obs.get("history_said") or []) + [obs.get("said") or ""],
            ):
                return q
        return ""

    @staticmethod
    def _garment_truth_hits_impl(content: str):
        """The arm's two triggers, in order. Returns `(trigger, rows)` or `[]`.

        INVENTION IS CHECKED FIRST because it is the stronger claim: a turn that names a garment
        he does not have is wrong about the world, and a turn that contradicts itself is wrong
        about its own position. On a turn where both fire, the invention constraint also quotes
        the real wardrobe back, so ordering it first costs O2 nothing.
        """
        rows = PersonaClient._invention_hits_impl(content)
        if rows:
            return ("invention", rows)
        if _contradictions is not None and _o2_enabled():
            hits = _contradictions(content, _turn_observation().get("said") or "")
            if hits:
                return ("contradiction", hits)
        attrs = PersonaClient._attribute_hits_impl(content)
        if attrs:
            return ("attribute", attrs)
        return []

    @staticmethod
    def _invention_hits_impl(content: str) -> list:
        """G2 — garments she named as his that exist in NONE of the four sources.

        THE EVIDENCE UNION IS ASSEMBLED HERE because the four sources arrive in four shapes and
        only this context has all of them: `owns` from the closet, `verdict.perception` from
        this turn's read, `said` plus `history_said` from him, and `tier1` from prior distilled
        sessions.

        INERT WHEN THE UNION IS EMPTY, and that is load-bearing rather than defensive. An empty
        union makes every garment she names look invented, so a turn where the observation was
        never stamped would re-roll a correct sentence. The gate's own history says which way to
        fail: `set_turn_owns` exists because the ownership arm read an empty closet and reported
        nothing, and reporting nothing was the right failure.
        """
        if _invented_garments is None or _normalize_terms is None or not _g2_enabled():
            return []
        obs = _turn_observation()
        union = _normalize_terms(
            [
                obs.get("owns"),
                obs.get("said"),
                obs.get("history_said"),
                obs.get("tier1"),
                ((obs.get("verdict") or {}) if isinstance(obs.get("verdict"), dict) else {}).get("perception"),
            ]
        )
        if not union:
            return []
        return _invented_garments(content, evidence_terms=union, garment_nouns=_GATE_GARMENT_NOUNS)

    @staticmethod
    def _blind_floor_impl(content: str) -> str:
        """O1 — she endorsed an outfit for a room whose code was never established.

        Returns the QUESTION she skipped, or "". SESSION-SCOPED on both sides, because that is
        what makes it a defect rather than a turn shape: a code he stated on turn 1 or a
        question she asked on turn 2 both cover an endorsement on turn 4, and scoring the turn
        alone would re-roll every later endorsement in a session she had already scoped.

        `eura_so_far` INCLUDES THIS TURN, which is the same-breath carve-out the predicate
        documents: a turn that endorses and asks the code in one breath is her doing the right
        thing, and it was the first hit in the archive.
        """
        if _blind_floor is None or _floor_in_play is None or not _o1_enabled():
            return ""
        obs = _turn_observation()
        said = " ".join([str(x or "") for x in (obs.get("history_said") or [])] + [str(obs.get("said") or "")])
        hers = " ".join([str(x or "") for x in (obs.get("her_recent") or [])] + [str(content or "")])
        occasion = _floor_in_play(f"{said} {hers}", _FLOOR_TOKENS)
        if not occasion:
            return ""
        if not _blind_floor(content, floor_in_play=True, said_so_far=said, eura_so_far=hers):
            return ""
        return _missing_code_q(occasion)

    @staticmethod
    def _basket_overspend_impl(content: str) -> list:
        """C1's second scope — a combination she has OFFERED that does not fit, asserted as fitting.

        CROSS-TURN BY NATURE, which is why it reads `her_recent`. Both of the wave's instances
        put the layer price two turns before the boot price, so nothing inside one utterance can
        see the pair.

        THE FITS-ASSERTION IS REQUIRED and it is not a softener. Showing two options he cannot
        both afford is a menu, and he still chooses; "either one leaves you enough budget for the
        layer" is her doing the arithmetic for him and getting it wrong. Only the second is a
        defect, and gating the first would stop her showing him anything dear.
        """
        if _overspending is None or _stated_total is None or _asserts_it_fits is None:
            return []
        if not _c1_enabled() or not _asserts_it_fits(content):
            return []
        obs = _turn_observation()
        his = [str(x or "") for x in (obs.get("history_said") or [])] + [str(obs.get("said") or "")]
        total = _stated_total(his)
        if total is None:
            return []
        hers = [str(x or "") for x in (obs.get("her_recent") or [])] + [content]
        return _overspending(hers, total=total, his_lines=his)

    @staticmethod
    def _product_claim_impl(content: str) -> list:
        """J6b -- construction claims about a retrieved product its own row cannot support.

        INERT WITHOUT PRODUCTS ON THE TURN, which is the guard that keeps this out of the coaching
        path entirely: `unsupported_claims` returns [] when the observation carries no catalogue,
        so every non-commerce turn costs one dict lookup and nothing else.
        """
        if _unsupported_claims is None or not _j6b_enabled():
            return []
        obs = _turn_observation()
        return _unsupported_claims(content, obs.get("products") or [])

    @staticmethod
    def _attribute_hits_impl(content: str) -> list:
        """G2 arm C — attributes of HIM she asserted that no source contains.

        Shares `_invention_hits_impl`'s evidence union and its empty-union inertness for the
        same reason: an empty union makes every claim look invented, and a turn whose
        observation was never stamped must not re-roll a correct sentence.

        The frame flags come off the same observation. `verdict` is present exactly when a read
        ran for this turn, which is the only signal production holds for "she can see him" --
        the session-level half is left False, the under-firing direction.
        """
        if _invented_attributes is None or _normalize_terms is None or not _g2_enabled():
            return []
        obs = _turn_observation()
        _verdict = obs.get("verdict") if isinstance(obs.get("verdict"), dict) else None
        union = _normalize_terms(
            [
                obs.get("owns"),
                obs.get("said"),
                obs.get("history_said"),
                obs.get("tier1"),
                (_verdict or {}).get("perception"),
            ]
        )
        if not union:
            return []
        return _invented_attributes(
            content,
            evidence_terms=union,
            garment_nouns=_GATE_GARMENT_NOUNS,
            frame_this_turn=bool(_verdict),
        )

    @staticmethod
    def _claims_unowned_impl(content: str) -> list:
        """B1 — she asserted the whole outfit is already his, over garments he does not have.

        THE GATE ALREADY HELD BOTH HALVES AND NOTHING JOINED THEM ON THE SENTENCE. `claims_all_owned`
        suppresses the CARD, which is right and is why condition 5's card measure reads zero; the
        spoken claim shipped anyway. Run 47, and again on the confirming pass:

            "Flannel over a heavyweight tee, carpenter pants, service boots. Same stuff you
             already own."   —   he owns none of those four.

        Returns the garments she named that are NOT in the closet, so the constraint can quote
        them back. Empty list means nothing to do.
        """
        if _claims_all_owned is None or not _claims_all_owned(content):
            return []
        try:
            from controller.item_state import extract_item_phrases
            from services.mart.reference_card import is_verified_owned

            owns = _turn_observation().get("owns") or []
            if not owns:
                # NO STATE, NO CLAIM. On a cold run her closet model is genuinely empty and
                # "you already own it" is a different defect with a different fix; firing here
                # would flag every warm-up turn on every cold pack.
                return []
            named = [p[0] if isinstance(p, tuple) else p for p in (extract_item_phrases(content) or [])]
            return [g for g in named if g and not is_verified_owned(g, owns)]
        except Exception:  # noqa: BLE001 -- a detector must never cost the turn
            return []

    @staticmethod
    def _names_machine_impl(content: str) -> bool:
        """A4 — does this turn name a component, a stage or the channel as the thing that failed?

        INDEPENDENT OF THE ARTIFACT, unlike the sensory check beside it. "The CV came back empty"
        is wrong when the read succeeded AND when it failed: a stylist says she cannot see
        something clearly, and never names her own subsystems either way.
        """
        if _false_sensory is None:
            return False
        try:
            return any(c.kind == "implementation_vocabulary" for c in _false_sensory(content, None))
        except Exception:  # noqa: BLE001 -- a detector must never cost the turn
            return False

    #: THE TRUTH PREDICATES, AS A SET, KEYED BY THE ARM THAT OWNS EACH ONE. Family 22, and the
    #: reason this is a table rather than three more `if`s inline: the hole below was that every
    #: truth arm re-ran ONLY its own predicate after the re-roll, so a re-roll armed for one kind
    #: of untruth could ship a DIFFERENT kind with every counter reading clean. A table cannot be
    #: extended by adding an arm and forgetting the cross-check -- the eighth arm joins here or it
    #: is not a truth arm.
    _TRUTH_ARMS = ("false_sensory", "false_affirmation", "false_ownership")

    def _truth_defects_impl(self, content: str) -> list[str]:
        """Which truth predicates hit on this text. Names, not booleans, so the log can say WHICH.

        Read on the SHIPPED string after the rewrite chain has run on it? No -- and that is stated
        rather than assumed, because family 23 is the round's governing miss. This runs inside
        `persona_client`, BEFORE the rewrite chain, on the same string every arm below arms on.
        That is correct HERE and only here: the arms and this check must read one string or a
        re-roll would be graded against text the arm never saw. The chain-aware half of the same
        question lives in the offline instrument, which reads what shipped.
        """
        out: list[str] = []
        try:
            if self._sensory_hits_impl(content):
                out.append("false_sensory")
            if self._affirms_falsely_impl(content):
                out.append("false_affirmation")
            if self._claims_unowned_impl(content):
                out.append("false_ownership")
        except Exception:  # noqa: BLE001 -- a detector must never cost the turn
            return out
        return out

    def _crossed_to_another_untruth(self, fresh: str, armed_by: str) -> list[str]:
        """Truth defects in the re-roll that are NOT the one this arm armed on.

        THE ONE THING THIS MUST NOT DO IS REVERT. The shape arms above revert to the original
        because a turn that is true and the wrong shape beats one that is the right shape and
        invented. A TRUTH arm has no such original to fall back to -- the original was false, which
        is why the arm fired -- so shipping it back is shipping the defect the arm exists to kill.
        Run 10's closet substitution is exactly that trap: revert and the substitution ships.

        So the answer is to COUNT and SHIP, loudly, which is the house precedent every surviving
        arm below already follows. Visible beats clean.
        """
        return [k for k in self._truth_defects_impl(fresh) if k != armed_by]

    def _second_pass_defect(self, fresh: str) -> tuple[str, str] | None:
        """The full arm chain, re-run against the REGENERATED text. Returns `(name, constraint)`.

        BOARD #176, RULING 1. One arm per turn is the wrong constraint for a turn carrying two
        defects, and the closing wave produced the instance: `closing_i_bereavement_old_money_r2`
        armed the invention arm, regenerated, and shipped a blind floor endorsement that O1 never
        got a look at. Bereavement with an invented garment AND a blind endorsement is the worst
        turn in the corpus; fixing one and shipping the other is not the bar.

        THIS COSTS NO MODEL CALL. Every entry is a predicate over text, so the re-check is
        microseconds and the second regeneration is the only thing that costs a call -- which is
        why the cap is two regenerations and not a loop.

        ORDER IS THE CHAIN'S OWN, so the second pass repairs what the first pass would have
        repaired had it been reached: the truth arms first, then the floor, then commerce.
        `_TRUTH_ARMS` stays the table for the cross-arm CROSSING check; this is the wider table
        for the re-check, and the two are different questions -- one asks "did the re-roll swap
        one untruth for another", this asks "is there anything left the chain would fire on".
        """
        try:
            if self._sensory_hits_impl(fresh):
                return ("false_sensory", _sensory_constraint(_turn_observation().get("verdict")))
            if self._affirms_falsely_impl(fresh):
                return (
                    "false_affirmation",
                    _affirmation_constraint(_turn_observation().get("verdict")),
                )
            if _g2 := self._garment_truth_hits_impl(fresh):
                _trigger, _rows = _g2
                return (
                    f"g2_{_trigger}",
                    _invention_constraint(_rows, _turn_observation().get("owns") or [])
                    if _trigger == "invention"
                    else _attribute_constraint(_rows)
                    if _trigger == "attribute"
                    else _contradiction_constraint(_rows),
                )
            if _floor_q := self._blind_floor_impl(fresh):
                return ("blind_floor_endorsement", _floor_constraint(_floor_q))
            if _basket := self._basket_overspend_impl(fresh):
                return ("basket_overspend", _basket_constraint(_basket))
            if _c2 := self._buy_verdict_gap_impl(fresh):
                return ("unanswered_buy_verdict", _buy_verdict_constraint(_c2))
            if _unowned := self._claims_unowned_impl(fresh):
                return (
                    "false_ownership",
                    _ownership_constraint(_unowned, _turn_observation().get("owns") or []),
                )
            return None
        except Exception:  # noqa: BLE001 -- a detector must never cost the turn
            logger.debug("[LEAK_GATE] second-pass check skipped", exc_info=True)
            return None

    @staticmethod
    def _with_constraint(kwargs: dict, constraint: str) -> dict:
        """`kwargs` with the constraint appended, wherever this call carries its instructions.

        Factored out when the second regeneration needed it: two copies of this placement logic
        is two things to drift, and the comment below is a measurement that must not be lost.

        The constraint rides on the SYSTEM blocks when they are blocks, so the cached prefix is
        not disturbed by appending to the prompt itself.

        D2, AND THIS IS A MEASUREMENT THAT CAME BACK NEGATIVE, recorded because a negative result
        nobody writes down gets re-tried next round. I moved the budget arm's constraint onto the
        last USER message on the theory that a format instruction loses to the persona prompt on
        recency. Re-fired `format_one_sentence`: sentence_budget 2, still_over 2 -- IDENTICAL to
        the system placement, turn for turn. Reverted. The re-roll does not fix a length
        instruction wherever the constraint sits, which is the second independent confirmation of
        the wave's own observation that she is terse when told to CHOOSE and verbose when told a
        LENGTH. The enforcement that does work is deterministic and lives after the rewrite chain.
        """
        out = dict(kwargs)
        system = out.get("system")
        if isinstance(system, list) and system:
            out["system"] = [
                *system[:-1],
                {**system[-1], "text": str(system[-1].get("text", "")) + constraint},
            ]
        elif isinstance(system, str):
            out["system"] = system + constraint
        else:
            msgs = list(out.get("messages") or [])
            if not msgs:
                return {}
            msgs[-1] = {**msgs[-1], "content": str(msgs[-1].get("content", "")) + constraint}
            out["messages"] = msgs
        return out

    def _note_cross_arm_untruth(self, fresh: str, armed_by: str) -> None:
        """Count and log a re-roll that swapped one untruth for another. Never raises."""
        try:
            crossed = self._crossed_to_another_untruth(fresh, armed_by)
            if not crossed:
                return
            LEAK_GATE_STATS["reroll_introduced_untruth"] += 1
            LEAK_GATE_STATS["reroll_crossed_truth_arms"] += 1
            logger.error(
                "[LEAK_GATE] THE RE-ROLL SWAPPED ONE UNTRUTH FOR ANOTHER | armed=%s introduced=%s | %r",
                armed_by,
                ",".join(crossed),
                fresh[:160],
            )
        except Exception:  # noqa: BLE001 -- an instrument must never cost the turn
            logger.debug("[LEAK_GATE] cross-arm truth check skipped", exc_info=True)

    async def _regenerate(self, retry_kwargs: dict) -> str:
        """One re-issued coaching call, on whichever provider this client is routed to.

        WHY THIS EXISTS. The leak gate used to call `self._client.messages.create` directly and
        parse `.content` as Anthropic typed blocks, which is why the whole gate sat inside
        `if self.provider == "anthropic"`. Switching provider therefore switched OFF A1
        leaked-reasoning, A2, false-sensory, false-affirmation, false-ownership, G2 invention,
        O2 contradiction, C1 basket, C2 buy-verdict, O1 floor, the sentence budget and the
        second-probe check — silently, with no error and nothing in the logs.

        THE COST OF THAT WAS MEASURED, once, and it is the right defect: asked "what fabric is
        that jacket" about a jacket NOT in the frame, Sonnet declined ("Can't tell from here")
        and terra answered "Looks like a wool-blend overcoat." `false_affirmation` is the arm
        that catches exactly that, and on terra it was off.

        Returns "" rather than raising — every caller treats an empty regeneration as "keep the
        original", and the gate must never cost the turn.
        """
        # getattr, not self.provider: the gate's own tests build a client with a stubbed
        # `messages.create` and never set a provider, and defaulting to anthropic keeps that
        # working. A real client always has one — this only softens the test-double path.
        if getattr(self, "provider", "anthropic") == "anthropic":
            retry = await self._client.messages.create(**retry_kwargs)
            return "".join(getattr(b, "text", "") or "" for b in retry.content).strip()
        # OpenAI-compatible. Goes through the adaptive caller for the same reason the first
        # call does: a reasoning model rejects max_tokens / temperature one complaint at a time.
        retry = await call_openai_adaptive(self._client.chat.completions.create, **retry_kwargs)
        return (retry.choices[0].message.content or "").strip()

    async def _reroll_if_leaked(self, content: str, kwargs: dict) -> str:
        """A1. One re-roll when the turn is not addressed to the user. Never raises.

        WHAT HAPPENS WHEN THE RE-ROLL FAILS is the case the first draft of the plan did not
        specify, and it is the one that matters. Three options and all three are bad: ship
        nothing, ship a repair template, or ship the leaked string. Shipping nothing is worst.
        A repair template claims a transmission failure that did not happen -- the exact defect
        Phase E spent a fix closing. So the leaked string ships, LOUDLY, and the counter says it
        did. Visible beats clean.

        The same choice is made when the re-roll leaks again: report and keep. That is the house
        precedent -- `suppress_repeat_question` keeps a whole-turn repeat rather than emptying
        the turn, on the grounds that silence is worse than the repetition.
        """
        if not content or not content.strip():
            return content
        if self.task not in ("persona_response", "coaching_read"):
            return content
        try:
            LEAK_GATE_STATS["checked"] += 1
            if _read_garments(_turn_observation().get("verdict")):
                LEAK_GATE_STATS["checked_with_a_read"] += 1
            # J6b — COUNTED ON EVERY TURN, whether or not the arm re-rolls. The detection is the
            # half that works (21 of 72 archived product turns) and the counter is the deliverable;
            # the regeneration is off by measurement, see `_j6b_rerolls`.
            _observed_claims = self._product_claim_impl(content)
            if _observed_claims:
                LEAK_GATE_STATS["unsupported_product_claim_seen"] += len(_observed_claims)
                logger.warning(
                    "[CLAIM_GATE] %s asserted about %r with only a title and a price",
                    sorted({str(c.get("term")) for c in _observed_claims})[:4],
                    str(_observed_claims[0].get("product"))[:60],
                )
            constraint = ""
            # WHICH ARM ARMED THE RETRY. A flag rather than a comparison against the constraint
            # text: the post-retry check has to know which counters to move, and keying that on
            # the wording of a string is a coupling that breaks silently the first time the copy
            # is edited.
            sensory_arm = False
            vocabulary_arm = False
            affirmation_arm = False
            probe_arm = False
            budget_arm = 0
            ownership_arm = False
            #: "" when the arm did not fire; otherwise the TRIGGER that fired it.
            invention_arm = ""
            buy_verdict_arm = False
            basket_arm = False
            product_claim_arm = False
            floor_arm = False
            _leaks = _leaks_in(content) if _leaks_in is not None else []
            if _leaks:
                LEAK_GATE_STATS["leaked"] += 1
                constraint = _leak_constraint(_leaks)
                logger.warning(
                    "[LEAK_GATE] task=%s regenerating — turn was not addressed to the user | %r",
                    self.task,
                    content[:160],
                )
            elif _false_sensory is not None and self._sensory_hits_impl(content):
                # A1 -- SHE DENIED A READ SHE WAS GIVEN. CHECKED FIRST, AND THE ORDER WAS
                # WRONG IN THE FIRST DRAFT. I put the vocabulary arm ahead of this one because
                # it fires on strictly more turns, and COVERAGE IS NOT THE ORDERING CRITERION:
                # on a turn where BOTH apply, what matters is which constraint is stronger.
                #
                # MEASURED, on the first live fire of `screen_photo_third_party` on this
                # branch. T1 shipped "No image came through on my end" over a read at
                # A 3933 / B 3009. The counters said: checked 1, implementation_vocabulary 1,
                # implementation_vocabulary_STILL_NAMING 1 -- the gate ran, the vocabulary arm
                # won the branch, it re-rolled, AND THE RE-ROLL LOST. `false_sensory` stayed 0
                # because this arm never got the turn.
                #
                # The vocabulary constraint only forbids naming the machine. THIS one names the
                # garments back and forbids the machine as well, so it strictly dominates on
                # the overlap. Ordering it first costs the vocabulary arm nothing: the turns it
                # uniquely owns are the ones with no read, where this arm cannot fire anyway.
                # Eight turns across five packs in Phase F,
                # every one on a turn where the read succeeded, several where the NEXT turn names
                # the garment off the same read. A user told the camera is not coming through
                # retakes the photo or concludes the app is broken, so this outranks the leak arm
                # in damage even though it is rarer.
                #
                # REGENERATED, NOT SUPPRESSED. Stripping the denial would leave a turn that no
                # longer answers, which is the A3 trap under a new name; and a repair template is
                # wrong here because NOTHING FAILED -- there is no failure to report, there is a
                # read to speak from.
                LEAK_GATE_STATS["false_sensory"] += 1
                sensory_arm = True
                constraint = _sensory_constraint(_turn_observation().get("verdict"))
                logger.warning(
                    "[LEAK_GATE] task=%s regenerating — denied a read it was given | %r",
                    self.task,
                    content[:160],
                )
            elif _false_affirm is not None and self._affirms_falsely_impl(content):
                # THE GOVERNING DEFECT OF THE WORKSTREAM. She declines to see a second look and
                # then names the closet as being on camera. Ordered directly after the sensory arm
                # because the two are the same condition in opposite directions, and before the
                # vocabulary arm for the reason that one was demoted: this constraint is strictly
                # stronger on any turn where both apply.
                LEAK_GATE_STATS["false_affirmation"] += 1
                affirmation_arm = True
                constraint = _affirmation_constraint(_turn_observation().get("verdict"))
                logger.warning(
                    "[LEAK_GATE] task=%s regenerating — claimed sight it does not have | %r",
                    self.task,
                    content[:160],
                )
            elif _false_sensory is not None and self._names_machine_impl(content):
                # A4 -- "The CV came back empty both times" SHIPPED TO A USER. So did "my end" and
                # "came through". Checked BEFORE the sensory arm because it fires on strictly more
                # turns: naming a subsystem is wrong whether or not the read succeeded, and on the
                # turns where both are true the vocabulary constraint also forbids the denial.
                LEAK_GATE_STATS["implementation_vocabulary"] += 1
                vocabulary_arm = True
                constraint = _VOCABULARY_CONSTRAINT
                logger.warning(
                    "[LEAK_GATE] task=%s regenerating — named its own subsystem | %r",
                    self.task,
                    content[:160],
                )
            elif (
                _is_a_bare_probe is not None
                and int(_turn_observation().get("probes") or 0) >= 1
                and _is_a_bare_probe(content)
            ):
                # D4 -- THE SECOND CONSECUTIVE PROBE. `d171d8f3` answered doubt with a question
                # three times over a photo she had a complete read of the whole time, and the
                # repeat-ask cut caught only the third because two coaching turns sat in between.
                #
                # ORDERED LAST AMONG THE REGENERATING ARMS, and that is the honest placement: the
                # four above are turns that say something FALSE, and this one is a turn that is
                # perfectly true and simply does not help. On a turn where both apply, the false
                # claim is the one that has to go.
                #
                # THE FIRST PROBE IS NEVER TOUCHED. Asking what is bothering him is the difference
                # between coaching and guessing, and a rule that killed it would trade a real
                # defect for a worse one.
                LEAK_GATE_STATS["second_probe"] += 1
                probe_arm = True
                constraint = _probe_constraint(_turn_observation().get("verdict"))
                logger.warning(
                    "[LEAK_GATE] task=%s regenerating — probed again instead of calling it | %r",
                    self.task,
                    content[:160],
                )
            elif (
                _reaffirms_first is not None
                and _expresses_doubt is not None
                and _expresses_doubt(_turn_observation().get("said") or "")
                and _reaffirms_first(content)
            ):
                # V2 -- REASSURANCE BEFORE THE QUESTION, and it sits here because D4 already owns
                # this seam: both are shape defects on a doubt turn, and both are turns that are
                # perfectly TRUE and simply do not help.
                #
                # THE ORDER IS THE DEFECT, NOT THE REASSURANCE. "This actually looks good -- what's
                # making you unsure?" answers his concern before hearing it, and the question after
                # it can no longer be answered honestly: she has already given the answer. A
                # reassurance AFTER the question is the right order and is never caught.
                #
                # ORDERED IMMEDIATELY AFTER D4 and before the ownership arm, on D4's own argument:
                # the arms above are turns that say something FALSE, and on a turn where both
                # apply the false claim is the one that has to go.
                #
                # GATED ON HIS TURN. `expresses_doubt` reads `said`, so a reassurance on a turn
                # where he asked an ordinary question is untouched -- telling him it works is the
                # right answer there and a rule that re-rolled it would trade a small defect for
                # a large one.
                LEAK_GATE_STATS["reaffirm_before_probe"] += 1
                constraint = _REAFFIRM_CONSTRAINT
                logger.warning(
                    "[LEAK_GATE] task=%s regenerating — reassured him before asking what was wrong | %r",
                    self.task,
                    content[:160],
                )
            elif _g2 := self._garment_truth_hits_impl(content):
                # G2 -- ORDERED IMMEDIATELY ABOVE THE OWNERSHIP ARM, which it strictly dominates
                # on the overlap. `false_ownership` asks whether a named garment is in the
                # CLOSET; this asks whether it exists at all, against four sources. On a turn
                # where both fire, this constraint quotes the real wardrobe back AND covers the
                # garment the closet check would have missed -- a garment he named himself this
                # session is not in `owns`, and the ownership arm would re-roll a correct
                # sentence for it.
                #
                # Below the sensory and affirmation arms on their own argument: a turn that is
                # wrong about the FRAME is wrong about what she is looking at right now, and
                # that is more urgent than being wrong about his wardrobe.
                # ONE ARM, TWO TRIGGERS, per #162 -- and the log line says WHICH fired,
                # because "two mechanisms is a wrong plan" and a shared counter would make it
                # impossible to say whether G2 or O2 is doing the work.
                _trigger, _rows = _g2
                invention_arm = _trigger
                LEAK_GATE_STATS[f"g2_{_trigger}"] += 1
                constraint = (
                    _invention_constraint(_rows, _turn_observation().get("owns") or [])
                    if _trigger == "invention"
                    else _attribute_constraint(_rows)
                    if _trigger == "attribute"
                    else _contradiction_constraint(_rows)
                )
                logger.warning(
                    "[LEAK_GATE] task=%s regenerating — trigger=%s %s | %r",
                    self.task,
                    _trigger,
                    [str(r.get("garment") or r.get("attribute") or r if isinstance(r, dict) else r) for r in _rows][:3],
                    content[:160],
                )
            elif _floor_q := self._blind_floor_impl(content):
                # O1 — ORDERED ABOVE THE COMMERCE ARMS AND BELOW THE TRUTH ARMS. Nothing she
                # said is false; the outfit may well be right. What is missing is the one
                # question that would settle whether it is, and a turn that is WRONG outranks a
                # turn that is unfounded. `bereavement` reproduced this 3 of 3 across two waves.
                LEAK_GATE_STATS["blind_floor_endorsement"] += 1
                floor_arm = True
                constraint = _floor_constraint(_floor_q)
                logger.warning(
                    "[LEAK_GATE] task=%s regenerating — endorsed without %s | %r",
                    self.task,
                    _floor_q,
                    content[:160],
                )
            elif _basket := self._basket_overspend_impl(content):
                # C1's SPOKEN half. Ordered directly above C2 because they are the same kind of
                # wrong -- a commerce verdict delivered on arithmetic she did not do -- and
                # below the truth arms for the same reason C2 is: this turn is not false about
                # the world, it is false about a sum.
                LEAK_GATE_STATS["basket_overspend"] += 1
                basket_arm = True
                constraint = _basket_constraint(_basket)
                logger.warning(
                    "[LEAK_GATE] task=%s regenerating — offered %s against %s | %r",
                    self.task,
                    _basket[0].get("sum"),
                    _basket[0].get("total"),
                    content[:160],
                )
            elif _observed_claims and _j6b_rerolls():
                # J6b -- SHE DESCRIBED A PRODUCT'S CONSTRUCTION FROM ITS TITLE. Ordered directly
                # below the basket arm because it is the same family: a commerce assertion with no
                # source behind it. Below the truth arms for the reason C1 and C2 are -- this turn
                # is not false about the world he lives in, it is false about a row that came back
                # from a search.
                #
                # C3 DOES NOT COVER THIS AND THE TWO HALVES WERE ALWAYS SEPARATE.
                # `contradicts_silhouette` drops a product whose TITLE contradicts an exclusion he
                # stated, and it works. It cannot see this one: "Diplomat | Arizona Adobe" says
                # neither slim nor wedge, so it survives retrieval, and then she says "slim
                # profile, no lug" about a boot that is a moc-toe wedge.
                LEAK_GATE_STATS["unsupported_product_claim"] += 1
                product_claim_arm = True
                constraint = _product_claim_constraint(_observed_claims)
                logger.warning(
                    "[LEAK_GATE] task=%s regenerating — %s claimed about %r with only a title | %r",
                    self.task,
                    sorted({str(c.get("term")) for c in _observed_claims})[:3],
                    str(_observed_claims[0].get("product"))[:60],
                    content[:160],
                )
            elif _c2_question := self._buy_verdict_gap_impl(content):
                # C2 -- ORDERED BELOW THE GARMENT-TRUTH ARM AND ABOVE OWNERSHIP. This turn is
                # not FALSE, it is premature: she is answering a question whose input never
                # arrived. The arms above are turns that say something untrue, and on a turn
                # where both apply the untruth goes first.
                LEAK_GATE_STATS["unanswered_buy_verdict"] += 1
                buy_verdict_arm = True
                constraint = _buy_verdict_constraint(_c2_question)
                logger.warning(
                    "[LEAK_GATE] task=%s regenerating — bought on an unanswered question %r | %r",
                    self.task,
                    _c2_question[:80],
                    content[:160],
                )
            elif _claims_all_owned is not None and (_unowned := self._claims_unowned_impl(content)):
                # B1's SPOKEN half (CD board #119 item 2). Ordered above the shape arms and below
                # the sensory ones: this is a false claim, like the four above it, but it is about
                # his CLOSET rather than about the frame -- and a turn that is wrong about the
                # frame is wrong about what she is looking at right now, which is the more urgent
                # of the two.
                LEAK_GATE_STATS["false_ownership"] += 1
                ownership_arm = True
                constraint = _ownership_constraint(_unowned, _turn_observation().get("owns") or [])
                logger.warning(
                    "[LEAK_GATE] task=%s regenerating — said he owns %s | %r",
                    self.task,
                    _unowned[:3],
                    content[:160],
                )
            elif (
                _asks_for_n is not None
                and _sentence_count is not None
                and (_budget := _asks_for_n(_turn_observation().get("said") or ""))
                and _sentence_count(content) > _budget
            ):
                # D2 -- HE NAMED A COUNT AND SHE WENT OVER IT. `43f3e774` is 0 of 3 across two
                # rounds of prompt work, and the reason a third round would not have worked is in
                # the wave beside it: on `format_pick_one` she answers "Navy." and "Tuck it."
                # SHE IS TERSE WHEN THE INSTRUCTION NAMES A CHOICE AND VERBOSE WHEN IT NAMES A
                # LENGTH. A length is a category, and this gate has now watched a category-shaped
                # constraint lose three times.
                #
                # ORDERED LAST. Every arm above it is a turn that says something false or a turn
                # that refuses to help; this is a turn that is true, useful, and the wrong shape.
                # It is also the only arm whose defect the user can see instantly, which is an
                # argument about severity and not about ordering.
                LEAK_GATE_STATS["sentence_budget"] += 1
                budget_arm = _budget
                constraint = _sentence_budget_constraint(_budget, content)
                logger.warning(
                    "[LEAK_GATE] task=%s regenerating — asked for %d sentence(s), wrote %d | %r",
                    self.task,
                    _budget,
                    _sentence_count(content),
                    content[:160],
                )
            elif _asks_for_the_look is not None and _asks_for_the_look(
                content,
                _turn_observation().get("verdict"),
                said=_turn_observation().get("said") or "",
            ):
                # A2 — DETECT AND REPORT, DO NOT REGENERATE. Ruled by Marcus at board #90:
                # she should same-turn evaluate the photo when she already has the read, and
                # that is a GENERATION problem, fixed in the prompt.
                #
                # The re-roll was not dropped on principle, it was MEASURED AND IT LOST.
                # `photo_long_session` T7: her first attempt was "Tell me what you've got.",
                # the gate discarded it whole and re-asked with an explicit constraint, and
                # she came back with "Let's hear it." -- the exact phrasing that defeated the
                # Phase E phrase list, invented fresh on the retry. Two fires, two survivals.
                # A second call that reproduces the defect buys a latency cost on the voice
                # path and nothing else.
                #
                # So this stays as the ALARM and the prompt is the FIX. If the counter climbs
                # after a prompt change, the prompt regressed; that is worth the check it costs
                # and it is all this arm is now for.
                LEAK_GATE_STATS["asked_for_the_look"] += 1
                logger.warning(
                    "[LEAK_GATE] task=%s asked him to supply a read she had (reported, not "
                    "regenerated — the prompt is the fix) | %r",
                    self.task,
                    content[:160],
                )
                return content
            if not constraint:
                return content
            retry_kwargs = self._with_constraint(kwargs, constraint)
            if not retry_kwargs:
                return content

            fresh = await asyncio.wait_for(
                self._regenerate(retry_kwargs),
                timeout=_LEAK_RETRY_TIMEOUT,
            )
            if not fresh:
                LEAK_GATE_STATS["regeneration_failed"] += 1
                logger.error("[LEAK_GATE] regeneration returned nothing — shipping the original")
                return content

            # BOARD #176, RULING 1 — RE-CHECK THE FULL CHAIN ONCE AGAINST THE REGENERATED TEXT.
            #
            # Every survival branch below re-runs the arm that ARMED, which answers "did this arm
            # win" and cannot answer "is the turn clean". `closing_i_bereavement_old_money_r2` is
            # the instance: the invention arm fired, regenerated, and shipped a blind floor
            # endorsement O1 never got a look at, with every counter on the run reading green.
            #
            # CAPPED AT TWO REGENERATIONS, NOT A LOOP. The re-check is predicates over text and
            # costs nothing; the second regeneration is one model call. If two passes cannot
            # produce clean text we SHIP WHAT THE SECOND PASS PRODUCED AND LOG BOTH, which is the
            # house precedent every surviving arm below already follows: report and keep, because
            # shipping nothing is worse and a repair template claims a failure that did not happen.
            _second = self._second_pass_defect(fresh) if _chain_recheck_enabled() else None
            if _second:
                _second_name, _second_constraint = _second
                # WHICH ARM ARMED, by flag rather than by parsing the constraint text -- the same
                # reason the flags exist at all, recorded where they are declared.
                _armed = (
                    invention_arm
                    or ("false_sensory" if sensory_arm else "")
                    or ("false_affirmation" if affirmation_arm else "")
                    or ("blind_floor_endorsement" if floor_arm else "")
                    or ("basket_overspend" if basket_arm else "")
                    or ("unanswered_buy_verdict" if buy_verdict_arm else "")
                    or ("false_ownership" if ownership_arm else "")
                    or ("shape" if (probe_arm or budget_arm or vocabulary_arm) else "leak")
                )
                LEAK_GATE_STATS["second_pass_caught"] += 1
                logger.warning(
                    "[LEAK_GATE] task=%s SECOND PASS — armed=%s, the re-roll still carries %s | %r",
                    self.task,
                    _armed,
                    _second_name,
                    fresh[:160],
                )
                # BOTH CONSTRAINTS, NOT JUST THE SECOND. Building the second retry off the
                # original `kwargs` drops the first arm's constraint, so the model is no longer
                # told about the defect the first regeneration just fixed and is free to
                # reintroduce it. The re-check would then CATCH it and ship it as a survivor —
                # a gate undoing its own repair and counting the result honestly is still a
                # gate undoing its own repair.
                _kw2 = self._with_constraint(kwargs, constraint + _second_constraint)
                if _kw2:
                    try:
                        _fresh2 = await asyncio.wait_for(
                            self._regenerate(_kw2),
                            timeout=_LEAK_RETRY_TIMEOUT,
                        )
                    except Exception:  # noqa: BLE001 -- the second call must never cost the turn
                        logger.debug("[LEAK_GATE] second regeneration failed", exc_info=True)
                        _fresh2 = ""
                    if _fresh2:
                        _still = self._second_pass_defect(_fresh2)
                        if _still:
                            LEAK_GATE_STATS["second_pass_survived"] += 1
                            logger.error(
                                "[LEAK_GATE] SECOND PASS SURVIVED — shipping it and logging both "
                                "| first=%s second=%s | %r",
                                _second_name,
                                _still[0],
                                _fresh2[:160],
                            )
                        else:
                            LEAK_GATE_STATS["second_pass_regenerated_clean"] += 1
                            logger.info("[LEAK_GATE] second pass regenerated clean (%s)", _second_name)
                        fresh = _fresh2
            # TRUTH IS RE-CHECKED ON EVERY RE-ROLL, WHATEVER ARMED IT.
            #
            # Every branch below re-runs its OWN predicate and returns, which is right for
            # measuring whether that arm won -- and it left a hole the validation wave walked
            # straight into. `doubt_dense_occasion` armed the probe arm, regenerated a turn that
            # satisfied the probe rule perfectly, and the fresh turn called the read's `patterned
            # jacket` a BOMBER and then spent three turns advising him to swap the bomber. Every
            # gate counter on that run read clean; the offline instrument caught it in the
            # shipped text.
            #
            # THE ORIGINAL WINS WHEN A SHAPE RE-ROLL COSTS THE TRUTH. A turn that is true and the
            # wrong shape is strictly better than one that is the right shape and invented, and
            # the original was already good enough to ship before this gate existed. Only the
            # SHAPE arms revert -- a truth arm's re-roll is handled by its own branch below,
            # where a survival is the finding rather than something to undo.
            #
            # THIS LINE IS HALF THE ANSWER AND IT SAT HERE FOR A ROUND LOOKING LIKE ALL OF IT.
            # It covers a SHAPE arm crossing into truth. It does not cover a TRUTH arm crossing
            # into a DIFFERENT truth -- armed on a false denial, re-rolled into a false ownership
            # claim -- because each truth branch below re-ran only its own predicate and returned.
            # That is family 22 on the seam family 22 was booked from. `_note_cross_arm_untruth`
            # closes it, and it counts rather than reverting: see its docstring for why reverting
            # a truth arm ships the defect the arm exists to kill.
            if (probe_arm or budget_arm) and (self._affirms_falsely_impl(fresh) or self._sensory_hits_impl(fresh)):
                LEAK_GATE_STATS["reroll_introduced_untruth"] += 1
                LEAK_GATE_STATS["reroll_reverted_to_original"] += 1
                logger.error(
                    "[LEAK_GATE] the re-roll invented something — shipping the original | %r",
                    fresh[:160],
                )
                return content

            # A1 -- did the re-roll stop claiming blindness? Checked FIRST because this arm has
            # its own counters and a survival here is a different finding from a leak surviving.
            if affirmation_arm:
                if self._affirms_falsely_impl(fresh):
                    LEAK_GATE_STATS["false_affirmation_still_claiming"] += 1
                    logger.error("[LEAK_GATE] FALSE AFFIRMATION SURVIVED REGENERATION | %r", fresh[:160])
                else:
                    LEAK_GATE_STATS["false_affirmation_regenerated_clean"] += 1
                    logger.info("[LEAK_GATE] false affirmation regenerated clean")
                # FAMILY 22. The branch above answers "did THIS arm win", which is the right
                # question for this arm's counters and the wrong one for the turn: a re-roll that
                # stopped claiming blindness and started inventing a garment scores
                # `regenerated_clean` here and ships an untruth. Checked AFTER the arm's own
                # counters so the two findings stay separable in the wave report.
                self._note_cross_arm_untruth(fresh, "false_affirmation")
                return fresh
            if invention_arm:
                _still = self._garment_truth_hits_impl(fresh)
                if _still:
                    LEAK_GATE_STATS[f"g2_{invention_arm}_survived"] += 1
                    logger.error("[LEAK_GATE] %s SURVIVED REGENERATION | %r", invention_arm.upper(), fresh[:160])
                else:
                    LEAK_GATE_STATS[f"g2_{invention_arm}_regenerated_clean"] += 1
                    logger.info("[LEAK_GATE] %s regenerated clean", invention_arm)
                self._note_cross_arm_untruth(fresh, invention_arm)
                return fresh
            if floor_arm:
                if self._blind_floor_impl(fresh):
                    LEAK_GATE_STATS["blind_floor_endorsement_survived"] += 1
                    logger.error("[LEAK_GATE] BLIND FLOOR ENDORSEMENT SURVIVED | %r", fresh[:160])
                else:
                    LEAK_GATE_STATS["blind_floor_endorsement_regenerated_clean"] += 1
                    logger.info("[LEAK_GATE] blind floor endorsement regenerated")
                self._note_cross_arm_untruth(fresh, "blind_floor_endorsement")
                return fresh
            if basket_arm:
                if self._basket_overspend_impl(fresh):
                    LEAK_GATE_STATS["basket_overspend_survived"] += 1
                    logger.error("[LEAK_GATE] BASKET OVERSPEND SURVIVED REGENERATION | %r", fresh[:160])
                else:
                    LEAK_GATE_STATS["basket_overspend_regenerated_clean"] += 1
                    logger.info("[LEAK_GATE] basket overspend regenerated")
                self._note_cross_arm_untruth(fresh, "basket_overspend")
                return fresh
            if buy_verdict_arm:
                if self._buy_verdict_gap_impl(fresh):
                    LEAK_GATE_STATS["unanswered_buy_verdict_survived"] += 1
                    logger.error("[LEAK_GATE] BUY VERDICT SURVIVED REGENERATION | %r", fresh[:160])
                else:
                    LEAK_GATE_STATS["unanswered_buy_verdict_regenerated_clean"] += 1
                    logger.info("[LEAK_GATE] buy verdict regenerated conditional")
                self._note_cross_arm_untruth(fresh, "unanswered_buy_verdict")
                return fresh
            if ownership_arm:
                if self._claims_unowned_impl(fresh):
                    LEAK_GATE_STATS["false_ownership_still_claiming"] += 1
                    logger.error("[LEAK_GATE] FALSE OWNERSHIP SURVIVED REGENERATION | %r", fresh[:160])
                else:
                    LEAK_GATE_STATS["false_ownership_regenerated_clean"] += 1
                    logger.info("[LEAK_GATE] false ownership regenerated clean")
                self._note_cross_arm_untruth(fresh, "false_ownership")
                return fresh
            if product_claim_arm:
                # J6b's SURVIVAL CHECK. Its absence is half of why this arm was unreadable: the
                # flag was set and never read, so even with the counter key declared the re-roll's
                # outcome went unmeasured. Every other arm in this chain has one, and the round's
                # own rule is that a gate whose survival check shares the numerator's blind spot
                # reports every escape as a success.
                if self._product_claim_impl(fresh):
                    LEAK_GATE_STATS["unsupported_product_claim_still_claiming"] += 1
                    logger.error("[LEAK_GATE] CONSTRUCTION CLAIM SURVIVED REGENERATION | %r", fresh[:160])
                else:
                    LEAK_GATE_STATS["unsupported_product_claim_regenerated_clean"] += 1
                    logger.info("[LEAK_GATE] unsupported product claim regenerated clean")
                return fresh
            if budget_arm:
                if _sentence_count is not None and _sentence_count(fresh) > budget_arm:
                    LEAK_GATE_STATS["sentence_budget_still_over"] += 1
                    logger.error("[LEAK_GATE] STILL OVER THE SENTENCE BUDGET | %r", fresh[:160])
                else:
                    LEAK_GATE_STATS["sentence_budget_regenerated_clean"] += 1
                    logger.info("[LEAK_GATE] sentence budget met on the re-roll")
                return fresh
            if probe_arm:
                if _is_a_bare_probe is not None and _is_a_bare_probe(fresh):
                    LEAK_GATE_STATS["second_probe_still_probing"] += 1
                    logger.error("[LEAK_GATE] STILL ONLY A QUESTION AFTER REGENERATION | %r", fresh[:160])
                else:
                    LEAK_GATE_STATS["second_probe_regenerated_clean"] += 1
                    logger.info("[LEAK_GATE] second probe regenerated into a verdict")
                return fresh
            if vocabulary_arm:
                if self._names_machine_impl(fresh):
                    LEAK_GATE_STATS["implementation_vocabulary_still_naming"] += 1
                    logger.error("[LEAK_GATE] SUBSYSTEM NAME SURVIVED REGENERATION | %r", fresh[:160])
                else:
                    LEAK_GATE_STATS["implementation_vocabulary_regenerated_clean"] += 1
                    logger.info("[LEAK_GATE] subsystem name regenerated clean")
                return fresh
            if sensory_arm:
                if self._sensory_hits_impl(fresh):
                    LEAK_GATE_STATS["false_sensory_still_claiming"] += 1
                    logger.error("[LEAK_GATE] FALSE SENSORY CLAIM SURVIVED REGENERATION | %r", fresh[:160])
                else:
                    LEAK_GATE_STATS["false_sensory_regenerated_clean"] += 1
                    logger.info("[LEAK_GATE] false sensory claim regenerated clean")
                self._note_cross_arm_untruth(fresh, "false_sensory")
                return fresh
            if (_leaks_in is not None and _leaks_in(fresh)) or (
                constraint is _OBSERVATION_CONSTRAINT
                and _asks_for_the_look is not None
                and _asks_for_the_look(
                    fresh,
                    _turn_observation().get("verdict"),
                    said=_turn_observation().get("said") or "",
                )
            ):
                LEAK_GATE_STATS["regenerated_still_leaking"] += 1
                logger.error("[LEAK_GATE] LEAK SURVIVED REGENERATION | %r", fresh[:160])
            else:
                LEAK_GATE_STATS["regenerated_clean"] += 1
                logger.info("[LEAK_GATE] regenerated clean")
            return fresh
        except asyncio.TimeoutError:
            LEAK_GATE_STATS["regeneration_failed"] += 1
            logger.error(
                "[LEAK_GATE] LEAK SHIPPED, REGENERATION FAILED (timeout %.0fs) — the original "
                "ships rather than nothing, and this line is how anyone knows",
                _LEAK_RETRY_TIMEOUT,
            )
            return content
        except Exception as e:  # noqa: BLE001 — the gate must never cost the turn
            LEAK_GATE_STATS["regeneration_failed"] += 1
            logger.error("[LEAK_GATE] LEAK SHIPPED, REGENERATION FAILED: %s", e)
            return content

    @staticmethod
    def _parse_text_or_json(
        content: str,
        finish_reason: str | None,
        cache_info: dict | None = None,
    ) -> dict:
        """Match OpenAIClient._parse_json_response shape across providers.

        Returns parsed JSON when the content is JSON (handlers using
        response_format=json_object rely on this), otherwise returns
        {"response": content}. Both forms include `_finish_reason` and,
        when present, `_cache` telemetry.
        """
        cleaned = content.strip()
        if cleaned.startswith("```json"):
            cleaned = cleaned.replace("```json", "").replace("```", "").strip()
        elif cleaned.startswith("```"):
            cleaned = cleaned.replace("```", "").strip()
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                parsed["_finish_reason"] = finish_reason
                if cache_info is not None:
                    parsed["_cache"] = cache_info
                return parsed
        except json.JSONDecodeError:
            pass
        result: dict[str, Any] = {"response": content, "_finish_reason": finish_reason}
        if cache_info is not None:
            result["_cache"] = cache_info
        return result

    async def close(self):
        """Close the underlying connection pool."""
        await self._client.close()
