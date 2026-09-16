"""Post-processing response rewriter.

Phase A cycle 5 closed the prompt-tuning avenue for hedging discipline on
conversational wardrobe items. The coaching LLM (gpt-4o-mini / Gemini) kept
reaching for natural outfit-building grammar ("your wide-leg cargos", "those
brown oxford shoes") when constructing suggested outfits from items that only
appeared in the Conversational (past mentions) source, not the Closet
(confirmed) source.

This module provides a lightweight pass that runs AFTER the coaching LLM
returns, rewrites those assertive references to hedged phrasing, and returns
the cleaned response. The rewrite is:

  "your <item>"   →   "that <item> you mentioned"
  "those <item>"  →   "those <item> you mentioned"

…only when <item> appeared ONLY in the conversational source of Tier 1
wardrobe knowledge. Items that also appear in the closet source are left
alone (assertive phrasing is correct there — the user owns them, Eura has
visual confirmation).

Already-hedged references ("I think you mentioned the navy blazer") are
detected and skipped so we don't double-hedge.

No LLM/DB calls. The rewrite is pure string work; it also runs a detection-only
capability-leak check (A3 camera-reach / A6 commerce dead-end) that LOGS but never
rewrites — its only side effect is a log line.
"""

from __future__ import annotations

import logging
import os
import re

from controller.cd_flags import CD1_ACCESSORY_EARNED, CD3_SENDOFF_REGISTER, CD5_BRAND_TOKEN_GUARD, cd_on
from controller.coaching_keywords import (
    has_accessory_term,
    has_camera_invite,
    has_camera_limitation,
    has_nothing_needed,
    prescribes_a_change,
)

logger = logging.getLogger(__name__)

#: E5 — the store-vocabulary gate. Default ON.
#:
#: FLAGGED BECAUSE IT CAN FAIL A RUN. The flag policy this round is narrow on purpose:
#: a flag earns its keep only where the change ALTERS SHIPPED TEXT or CAN FAIL A RUN,
#: because a default-on flag whose off path nothing exercises is an untested branch
#: waiting for the one moment someone reaches for it. E5 qualifies on both counts — it
#: is in GATE_FIELDS and it is suppressed prompt-side — so CD can disable this one
#: detector during live validation instead of unwinding the round.
STORE_VOCAB_GATE = os.getenv("EURA_STORE_VOCAB_GATE", "1") == "1"


def _suppress_restatement_enabled() -> bool:
    """W5 — does `suppress_restatement` DELETE, or only record? Default: only record.

    READ AT CALL TIME, not at import, so the MCP harness can flip it per run for the A/B
    without a restart -- the same reason `EURA_SHOP_ENABLED` is read at call time in the shop
    handler. `EURA_SUPPRESS_RESTATEMENT=1` restores the old cutting behaviour.
    """
    return os.getenv("EURA_SUPPRESS_RESTATEMENT", "").strip().lower() in ("1", "true", "yes", "on")


def _self_interruption_scrub_enabled() -> bool:
    """W5 — strip spoken self-corrections before TTS. Default: ON, with a kill switch.

    DEFAULT ON RATHER THAN OFF, DELIBERATELY, AND IT IS THE ONE FLAG IN THIS ROUND THAT SHIPS
    ARMED. `base__photo_after_context` T3 opens "That polo is doing a lot, wait, no." and
    `base__budget_constraint` T1 has "...black Chelseas. Wait, those are yours". Both PASS every
    gate, and in text they read as endearing thinking-aloud. Spoken by TTS they read as a
    malfunction -- there is no prosody to carry the self-correction, so the listener hears her
    contradict herself and cannot tell whether the first half still stands.

    A default-off fix for a TTS defect on the night TestFlight ships is a fix nobody gets. The
    kill switch is `EURA_SELF_INTERRUPTION_SCRUB=0`.
    """
    return os.getenv("EURA_SELF_INTERRUPTION_SCRUB", "1").strip().lower() not in ("0", "false", "no", "off")


# --------------------------------------------------------------------------- #
# Rewrite capture + output validity (A1/A2, I1/I2)                            #
#                                                                             #
# WHY A CAPTURE AND NOT A LOG LINE. The standing rule in planning/DESIGN_LOG.md#
# is that a channel which cannot be read off the report is not finished, and   #
# its corollary that logging is not instrumenting: logger.info() is readable   #
# by whoever is attached to the process at the moment it fires, and every      #
# consumer here -- a harness run, a scorecard, a review after the fact --      #
# reads an artifact. So the rewrite rides the same road the assembled prompt   #
# already does: a module-level capture (mirroring eura_persona's              #
# LAST_PROMPT_CAPTURE), read by eura_mcp.diagnostics, surfaced by send_message,#
# rendered into the transcript. No controller edit is needed to READ it.       #
# --------------------------------------------------------------------------- #

# Tokens that cannot end a finished sentence. A response ending here lost its
# complement to a CUT -- "you're.", "you're and it shows." -- which is the exact
# malformation class the 2026-08-20 batch shipped to TTS.
# PRECISION OVER COVERAGE, deliberately. A false positive here is more expensive than
# a miss: the guard would restore the pre-rewrite text, ship the banned tic, and burn
# the zero-fires convergence gate on a sentence that was fine. So this lists only
# endings that are NEVER a finished sentence in Eura's register. Prepositions and
# copulas that legitimately close a clause are excluded on purpose -- "Throw it on.",
# "I don't want to.", "I think so.", "That's what it is." are all correct English and
# an earlier draft of this rule rejected every one of them.
_DANGLING_TAIL_RE = re.compile(
    r"\b(?:you'?re|that'?s|it'?s|we'?re|they'?re|i'?m|the|an?|and|but|or|nor)"
    r"\s*[.!?,;:]?\s*$",
    re.I,
)

# Prepositions are only a fragment in a STATEMENT. English stalls them at the end of
# a question all the time, and Eura asks these constantly on a cold run:
# "What are you working with?", "What do you have to work with?", "What's it made of?"
# Both were flagged as malformed by an earlier draft that listed "with" unconditionally,
# failing the output gate on two perfectly good turns. The guard itself did the right
# thing there — input and output were equally "malformed", so nothing was rolled back —
# but a gate that cries wolf on correct English is a gate that gets ignored.
# Deliberately short. "to" and "for" are excluded because they close real statements
# all the time -- "I don't want to.", "that's what it's for." -- and this list only
# earns its place if everything on it is genuinely never a sentence ending.
_DANGLING_PREP_RE = re.compile(r"\b(?:with|of|than|from|about)\s*[.!,;:]?\s*$", re.I)

# A response that ends on a FUNCTION WORD with NO terminal punctuation at all.
#
# The missing-punctuation condition is what makes this precise enough to keep. "I
# don't want to." and "that's what it's for." are correct English and both end with a
# period; a cut that severed a complement takes the punctuation with it, so the
# residue ends mid-air. That is the signature, and it is why "to" and "for" — which
# the list above excludes on purpose — are safe to name here.
#
# Found by a live run: `[\s,—-]+go\b\.?` excised the verb from "how sharp we need to
# go." and the result shipped, because no rule described "ends on an infinitive
# marker". The cut itself is fixed at source; this is the backstop for the next one.
# PRECISION OVER COVERAGE, again, and it cost two rounds to get right. The first
# draft listed every function word and fired on "...you nailed it" and "That's the
# base with that" — both correct output of the A1 repair, both merely lacking a final
# period. Objects and demonstratives close real sentences; only these never do.
# SUBJECT pronouns are on this list; OBJECT pronouns are not, and the difference is
# the whole reason "you nailed it" and "That's the base with that" stay clean while
# "That decides how sharp we" does not. English ends sentences on it/you/that/them
# constantly and never on i/we/they/he/she.
_NAKED_FUNCTION_TAIL_RE = re.compile(
    r"\b(?:to|into|onto|and|but|or|nor|the|an?|of"
    r"|is|are|was|were|be|been|going|gonna|need|needs|want|wants"
    r"|i|we|they|he|she)\s*$",
    re.I,
)

# Space before punctuation, a doubled connector, or a run of blanks -- the visible
# residue of an excision that _phrase_cleanup did not reach.
_PUNCT_ARTIFACT_RE = re.compile(
    r"\s[,;:!?]|,\s*,|;\s*;|\s\.(?!\.)"
    # Whitespace hard against a closing quote or bracket. See _quoted_spans: the
    # sentence around a mangled quotation stays grammatical, so this is the only
    # surface signal that something inside it was deleted.
    #
    # THE STRAIGHT DOUBLE QUOTE IS NOT IN THIS SET — see `_space_before_closing_quote`.
    # `"` is both an opener and a closer, and an OPENER is legitimately preceded by a
    # space in ordinary English, which cost a live run.
    r"|\s[\u201d\u2019)\]}]"
)

#: A SPACE BEFORE A STRAIGHT QUOTE THAT IS ACTUALLY CLOSING ONE.
#:
#: The character class above cannot carry `"`, because it is the same glyph opening and
#: closing and an opener takes a space in front of it. A live `own_then_buy` run failed
#: its HARD malformed gate on a correct sentence for exactly that reason:
#:
#:     ...the one thing that separates "navy blazer" from "navy blazer that looks
#:     considered."
#:
#: Two matches, both on the space before an OPENING quote.
#:
#: Parity tells them apart without parsing: inside a quotation an odd number of `"`
#: precedes you, so the next one closes. That is enough to keep the real defect — a
#: space hard against a closing quote, which is the surface residue of an excision
#: inside the quotation — while leaving ordinary quoted phrases alone.
_SPACE_BEFORE_STRAIGHT_QUOTE_RE = re.compile(r'\s"')


def _space_before_closing_quote(text: str) -> bool:
    """True when whitespace sits against a straight quote that CLOSES a quotation."""
    try:
        for m in _SPACE_BEFORE_STRAIGHT_QUOTE_RE.finditer(text):
            if text.count('"', 0, m.end() - 1) % 2 == 1:
                return True
    except Exception:
        return False
    return False


# TWO SUBJECTS IN A ROW — "That'll that's the base.", "It's that's the base."
#
# The residue of a SWAP that replaced a predicate without consuming the subject in
# front of it. Distinct from the orphaned copula below, which is a subject with its
# predicate missing; this is a subject with somebody else's subject appended. Found
# on a live correction run after `\block it in\b` fired inside "That'll lock it in."
# FIRST-PERSON SUBJECTS ARE IN HERE for the same reason the swap above now takes any
# subject: the first version listed the four that had been observed, and "Give me the
# vibe and I'll lock it in." shipped as "...and I'll that's the base." one run later.
# THE APOSTROPHE IS REQUIRED ON BOTH HALVES, and getting that wrong cost a live run.
# Widening the first group to bare pronouns with an OPTIONAL contraction made this
# fire on ordinary English — "what else do you have up top that you're thinking about"
# matched `that` + `you're` and failed a perfectly good turn. A doubled subject is two
# CONTRACTED subjects in a row; the contraction is what makes the second one a
# stranded copula rather than a relative pronoun doing its job.
_DOUBLED_SUBJECT_RE = re.compile(
    r"\b(?:that|this|it|we|you|i|they|he|she)'(?:ll|s|m|re|ve)\s+"
    r"(?:that's|this is|it's|you're|we're|i'm)\b",
    re.I,
)

# A copula stranded MID-sentence: "you're and it shows.", "you're, you nailed it".
# The tail check above cannot see these -- the sentence ends on a real word, and the
# break is upstream of it.
_ORPHANED_COPULA_RE = re.compile(
    r"\b(?:you'?re|that'?s|it'?s|we'?re|they'?re)\s*(?:[,;.!?]|\b(?:and|but|so|or)\b)",
    re.I,
)


#: A TURN THAT ENDS ON A PROMISE (J5, 2026-08-25).
#:
#:     USER (4f1ed162): [lock-in]
#:     EURA:            "That's the fit. One thing."
#:
#: Grammatical, terminated, and not a sentence anyone would stop on. She announced that
#: something was coming and then stopped — the spoken equivalent of a cut mid-thought,
#: and on voice the user is left waiting for a second that never arrives.
#:
#: The other malformed checks all look for a BROKEN sentence; this one looks for a
#: complete sentence in the wrong place. So it is anchored to the END of the turn and
#: nowhere else: "One thing — a watch would finish it" is the same announcement doing
#: its job, and firing on it would ban the construction rather than the truncation.
_DANGLING_ANNOUNCEMENT_RE = re.compile(
    r"(?:^|[.!?…]\s+)\W*"
    r"(?:one|a\s+couple\s+of|two|three|a\s+few|last|final)\s+"
    r"(?:more\s+)?(?:thing|things|note|notes|tweak|tweaks|option|options|call|swap|swaps)"
    r"\s*[.!]?\s*$",
    re.I,
)


def _is_malformed(text) -> str | None:
    """Return a short reason if `text` is not shippable, else None.

    Deliberately narrow. This is a gate on a release-blocking defect, not a style
    check -- every rule here corresponds to a fragment class observed in the batch,
    and a rule that fires on ordinary speech would hand the floor a veto over
    correct output, which is the one way this makes things worse.
    """
    if not isinstance(text, str) or not text.strip():
        return "empty"
    stripped = text.strip()
    if _DANGLING_TAIL_RE.search(stripped):
        return "dangling_clause"
    # THE MISSING PUNCTUATION IS THE WHOLE RULE, and leaving it out cost a false
    # positive on a live celebrity run: "it's simple enough to not think about." is
    # correct English and was failed as malformed. English strands prepositions at the
    # end of finished sentences constantly ("nothing to worry about.", "that's what
    # it's made of."); what it does NOT do is end a sentence on a preposition with the
    # full stop missing, which is the signature of a cut that took the object and the
    # punctuation with it — the documented failure this rule was written for was
    # "That's the base to", with no period.
    if not stripped.endswith("?") and stripped[-1] not in ".!?…" and _DANGLING_PREP_RE.search(stripped):
        return "dangling_preposition"
    # No terminal punctuation AND ending on a function word. See the regex comment:
    # the missing punctuation is the whole precision argument, so this must stay
    # conditioned on it.
    if stripped[-1] not in ".!?…" and _NAKED_FUNCTION_TAIL_RE.search(stripped):
        return "severed_complement"
    if "  " in text:
        return "double_space"
    if _PUNCT_ARTIFACT_RE.search(text) or _space_before_closing_quote(text):
        return "punct_artifact"
    if _ORPHANED_COPULA_RE.search(text):
        return "orphaned_copula"
    if _DOUBLED_SUBJECT_RE.search(stripped):
        return "doubled_subject"
    if _DANGLING_ANNOUNCEMENT_RE.search(stripped):
        return "dangling_announcement"
    return None


def _blank_capture() -> dict:
    return {
        "captured": False,
        "stages": [],
        "validity_fires": 0,
        "self_repetition": [],
        "personal_attribute_claims": [],
        # HUMAN-1's guard. Declared here rather than created on first write, so a turn where it
        # did not fire reads as MEASURED-AND-ZERO rather than as a key that happens to be
        # absent — the distinction that hid J4 for three rounds.
        "derogatory_body_claims": [],
        # S6 -- declared here so an absent detector and a measured zero stay distinct.
        "unsighted_visual_claims": [],
        #: R1 per TURN, not per run — see `detect_personal_attribute_claims`. None until the
        #: detector runs, so "the detector never ran" and "both arms were live" stay distinct.
        "rule_31_arms_live": None,
        #: HUMAN-1's session counter. 0 rather than None: a session with no photo is a
        #: MEASURED zero, and the wave needs to tell that from an absent field.
        "camera_frames_seen": 0,
        #: D4 — stages that would have deleted the ask and were refused. Declared so a turn
        #: where none fired reads as MEASURED-AND-ZERO.
        "ask_protected": [],
        # J5 — third parties she invented on a bereavement turn.
        "invented_third_party": [],
        # J3 — a rationale contradicting a known fact about the garment on the table.
        "contradicted_rationale": [],
        # V1 — the same one-word ack as the whole of two consecutive turns.
        "repeated_acks": [],
        "floor_superlatives": [],
        # A6 — she told him to buy something he owns. A13 — she quoted his own phrase
        # back for the second time. Both declared here rather than created on first
        # write, so a turn where they did not fire reads as MEASURED-AND-ZERO in the
        # transcript rather than as a key that happens to be absent.
        "owned_purchase_claims": [],
        "meaning_preserved": [],
        "mirrored_phrases": [],
        # A12/6c — a question this conversation had already asked, cut.
        "repeat_questions": [],
        # A12 — an outfit she had already given, restated on a turn he did not ask for it.
        "restatements": [],
        # A3 (Phase E) — DETECTED AND DELIBERATELY NOT CUT. Declared beside `restatements`
        # rather than created on first write, so "the detector found nothing to spare" and
        # "the sparing branch never ran" stay different readings.
        "restatements_spared": [],
        # W5 -- the self-corrections this turn stripped before TTS. Declared here rather
        # than only setdefault-ed at the write site so `rewrite_snapshot` forwards it and
        # the harness can count it. An instrument wired to a sink nobody reads is the
        # W0.3 defect, and it is cheap to not repeat.
        "self_interruptions": [],
        # A7 — she wished him well on an occasion that was never assembled.
        "unassembled_endorsements": [],
        # E2 — what she added to an outfit he had already settled.
        "reopened_after_lock": [],
        # C1 — a currency question answered from static knowledge, asserted as fact.
        "unqualified_currency": [],
        # GOAL 3 (2026-08-26) — a promise about how a garment will SURVIVE. The only rule in
        # the prompt's `claim_register` section with no detector, and its NOT-exemplar is
        # almost verbatim the line that shipped. Declared here rather than created on first
        # write so a turn that did not fire reads as MEASURED-AND-ZERO.
        "durability_promises": [],
        # GOAL 4 (2026-08-26) — questions after the first, in ONE turn. Distinct from
        # `repeat_questions`, which is the cross-turn pass and cannot see this at all.
        "extra_questions": [],
        # 2026-08-27 — she attributed her own prior suggestion to a third party who does not
        # exist. A conversation-grounding error, not a fashion one.
        "self_reference": [],
        # E5 — the store noun. Declared here rather than created on first write, for the
        # reason the block above gives: a turn where it did not fire must read as
        # MEASURED-AND-ZERO, not as a key that happens to be absent. That distinction is
        # exactly what hid J4 for three rounds.
        "memory_narration": [],
        # A4 (board CAMERA-AND-IMAGE-TESTING, 2026-08-27) — THE MODEL'S OWN WORDS, before
        # this chain touched them. `resp_chars_in` has always carried the LENGTH of that
        # string and never the string, which is the difference between knowing a rewrite
        # happened and knowing what it did.
        #
        # WHY IT MATTERS ENOUGH TO STORE THE WHOLE THING. Phase 0 established
        # `scrub_phrase_tics` collapsing two DIFFERENTLY-WORDED model outputs into one
        # identical string. Without the input, "she says the same thing to every photo" is
        # unattributable: it is a prompt defect if the model produced one line twice, and a
        # rewriter defect if it produced two and this chain flattened them. Those are
        # opposite fixes, and A4's crossed replay cannot tell them apart from `stages`
        # alone — a stage records its NAME and whether it fired, not the text it consumed.
        #
        # NOT DERIVABLE FROM `stages`. The first stage's input IS this string, but stages
        # are only appended when a stage RUNS, so a turn where nothing fired records
        # nothing and the raw line is lost precisely on the turns that look clean.
        #
        # None (not "") on a turn that never reached the rewriter, matching `resp_chars_in`
        # — absent and empty are different facts and this is the field A4 reads.
        # A3 — the model-call numbers, copied by value at capture-open. See
        # `begin_rewrite_capture` for why they live here rather than being read live.
        "llm_resp_chars": None,
        "llm_finish_reason": None,
        "llm_cache_read": None,
        "llm_cache_write": None,
        "resp_raw": None,
        "resp_chars_in": None,
        "resp_chars_out": None,
    }


#: KNOWN LIMIT — THIS IS A PROCESS GLOBAL, AND SO IS `item_extractor.LAST_EXTRACTION`.
#: Checked in the X6 commit (2026-08-24) because that item found the same shape in
#: the extraction counters. Both are rebound per turn and read at the end of the same
#: turn, which is correct for ONE turn at a time. `controller_pool` serves multiple
#: sessions from one process, so two overlapping `process_user_request` calls will
#: interleave: session B's `begin_rewrite_capture` resets the dict while session A is
#: still mid-chain, and A then reads B's stages.
#:
#: NOT FIXED HERE, deliberately. The harness drives turns sequentially, so it cannot
#: observe this, and the correct fix is per-session storage — a contract change across
#: `diagnostics.rewrite_snapshot()`, `extraction_snapshot()` and every reader. That is
#: a bigger change than the item it was found under can carry, and half-doing it would
#: leave a second, subtler version of the same bug.
#:
#: WHAT IT MEANS FOR A READER: a diagnostics block from a CONCURRENT production
#: session may not belong to the turn you are looking at. Sequential runs — every
#: harness pack, every profile-injection pass — are unaffected.
LAST_REWRITE_CAPTURE: dict = _blank_capture()

#: The last `persona_client` call sequence this module has already reported. A capture whose
#: seq matches has been consumed by a previous turn and is stale — that is the canned path.
_LAST_CONSUMED_CALL_SEQ: int | None = None


def reset_rewrite_capture() -> None:
    """Blank the capture at the START of a turn, before anything can early-return past the
    rewriter.

    D1 (2026-08-28). `begin_rewrite_capture` sets `captured=True` and NOTHING has ever set it
    back to False — `_blank_capture()` was only ever called from inside `begin_rewrite_capture`,
    which flips it true on the next line. So its docstring's promise, that a turn which never
    reached the rewriter reads as `captured=False`, held for exactly the first turn of a
    process and never again.

    THE OBSERVED SYMPTOM WAS FINAL-TURN-SPECIFIC AND THAT IS THE TELL. `process_user_request`
    has three paths that return before the chain — the outcome acknowledgement, the severed
    clarification response, and the unclear-intent redirect — and closure, ack and unclear turns
    cluster at the END of a conversation. On any of them the reader was handed the PREVIOUS
    turn's `resp_raw`, `stages` and `llm_*`, which reads in a transcript as the model emitting
    a verbatim duplicate. It was not repetition. It was the tenth field-never-arrives defect of
    the round, and it wore repetition's clothes.

    `_LAST_CONSUMED_CALL_SEQ` is deliberately NOT reset. It is the cross-turn marker that tells
    a canned path its `LAST_CALL_CAPTURE` is stale, and clearing it here would let a turn that
    made no model call adopt the previous turn's numbers — the exact defect the sequence was
    added to close at board #21.
    """
    global LAST_REWRITE_CAPTURE
    LAST_REWRITE_CAPTURE = _blank_capture()


def begin_rewrite_capture(response: str) -> None:
    """Open a capture for one turn's post-processing chain. Called by the controller
    immediately before the first stage.

    THE captured=False PROPERTY IS `reset_rewrite_capture`'s, NOT THIS FUNCTION'S. This
    docstring used to claim it, and the claim was false for every turn after the first: this
    function blanks and then immediately sets `captured=True`, so it can only ever describe a
    turn that DID reach the chain. The controller now blanks at the top of the turn instead.
    """
    global LAST_REWRITE_CAPTURE
    LAST_REWRITE_CAPTURE = _blank_capture()
    LAST_REWRITE_CAPTURE["captured"] = True
    # A4 — the string, not only its length. `response` is the model's own output and this
    # is the one moment it exists before any stage has run. Stored verbatim: truncating it
    # would defeat the comparison it exists for, and it is bounded by
    # PERSONA_RESPONSE_MAX_TOKENS (150) rather than by anything a caller controls.
    LAST_REWRITE_CAPTURE["resp_raw"] = response if response is not None else None
    LAST_REWRITE_CAPTURE["resp_chars_in"] = len(response or "")
    # I2 — TAKE THE MODEL-CALL NUMBERS, DO NOT DESTROY THEM (board #19, 2026-08-28).
    #
    # This used to null `LAST_CALL_CAPTURE`, to stop a CANNED path (a commerce deflection, a
    # handler fallback) reporting the PREVIOUS turn's numbers. The intent was right and the
    # mechanism was not: this function runs AFTER the coaching call — `response` IS the
    # model's output — so nulling the capture threw away the current turn's data too.
    # `llm_resp_chars` and `llm_finish_reason` have therefore read None in every harness
    # artifact since I2 shipped, and A3 came back n=0 on the cache pair for the same reason.
    #
    # The per-call SEQUENCE separates the two cases without destroying either: a capture
    # carrying a seq this consumer has not seen is THIS turn's and is copied by value; one
    # already consumed is stale and is skipped, which is exactly the canned path.
    global _LAST_CONSUMED_CALL_SEQ
    try:
        from services.llm import persona_client as _pc

        cap = _pc.LAST_CALL_CAPTURE
        seq = cap.get("seq") if isinstance(cap, dict) else None
        if seq is not None and seq != _LAST_CONSUMED_CALL_SEQ:
            _LAST_CONSUMED_CALL_SEQ = seq
            LAST_REWRITE_CAPTURE["llm_resp_chars"] = cap.get("resp_chars")
            LAST_REWRITE_CAPTURE["llm_finish_reason"] = cap.get("finish_reason")
            LAST_REWRITE_CAPTURE["llm_cache_read"] = cap.get("cache_read")
            LAST_REWRITE_CAPTURE["llm_cache_write"] = cap.get("cache_write")
    except Exception:
        pass


def rewrite_capture() -> dict:
    """Read-only view of the last captured chain."""
    return dict(LAST_REWRITE_CAPTURE)


#: THE ASK — a clause whose job is to get him to show her. Deliberately narrow: this is not
#: "any imperative", it is the small family of sentences the repair copy and the scoping copy
#: are actually built from, plus the marker itself.
#:
#: NARROW MEANS IT MUST BE KEPT IN SYNC WITH THE COPY, AND IT WAS NOT. Measured on the wave-3
#: box run `photo_junk` T2, 2026-08-30: raw "I got that, but I couldn't read it. One more?
#: [LOOK]" shipped as "I got that, but I couldn't read it." — the ask amputated, by
#: `suppress_repeat_question`, INSIDE `protect_the_ask`, with `ask_protections` reporting ZERO.
#:
#: The marker is stripped before the chain runs, so `[LOOK]` cannot carry the match; and once it
#: is gone, "One more?" matched none of the alternatives below. Two of the five A4 repair
#: templates were invisible here — `INVALID_MODEL_OUTPUT` and `FORK_READ_FAILED_LINE`, the
#: second being board-approved copy (#70/#85).
#:
#: This is one author's two mechanisms failing in the seam between them: the A4 copy and this
#: guard were written in the same round, by me, and neither was checked against the other. The
#: regex fix below closes today's case. `test_ask_invariant` closes the CLASS, by asserting
#: EVERY repair template in `look_state._REPAIRS` plus the fork line is recognised here — so the
#: next copy ruling fails a test instead of shipping a repair with no way out of it.
_THE_ASK_RE = re.compile(
    r"\[LOOK\]"
    r"|\b(?:show|send|flash)\s+(?:me|it|them)\b"
    r"|\blet\s+me\s+(?:see|look|have\s+a\s+look)\b"
    r"|\b(?:turn|flip|switch|pop|open|point)\s+(?:the\s+)?camera\b"
    r"|\bgive\s+me\s+(?:one\s+)?more\s+look\b"
    r"|\bshow\s+me\s+(?:again|the|how)\b"
    # "One more?" / "Give me one more?" — the interrogative shape, added 2026-08-30 because TWO
    # OF THE FIVE A4 REPAIR TEMPLATES WERE INVISIBLE TO THIS PATTERN, one of them board-approved
    # copy. Anchored on the question mark so it stays the ASK family and not any sentence
    # containing "one more": "one more layer would help" is a suggestion, not a request to look.
    r"|\bone\s+more(?:\s+\w+)?\s*\?"
    # "Try the camera again?" — Marcus's NOT_CLOTHING_EMPTY line (board #116). THE GUARD WIDENED
    # RATHER THAN THE COPY REWRITTEN, and that is the opposite of the choice made for the
    # NOT_CLOTHING line one round earlier, on purpose: that wording was mine and cheap to change
    # to something the guard already knew, this wording is FINAL COPY from Marcus and the guard
    # is the thing that should move. Register 12 is about the two drifting apart, not about which
    # one gives way.
    #
    # Anchored on the question mark for the same reason `one more?` is: "the camera again" inside
    # a statement is not a request. "Try the camera again?" is.
    r"|\b(?:try|check)\s+(?:the\s+)?camera\s+again\s*\?",
    re.I,
)


# ---------------------------------------------------------------------------
# A5 (Phase F, W2.1) — THE CHAIN MAY NOT CHANGE WHAT THE TURN MEANS.
#
# `protect_the_ask` is this invariant with one field. Three shipped turns show the chain losing
# others:
#
#   photo_long_session   RAW "a good dinner look WITHOUT trying to dress it up"
#                        SHIPPED "a good dinner look TO dress it up"      <- negation inverted,
#                        on a turn where he had just asked to stay casual
#   photo_after_context  RAW "Have fun at brunch."   SHIPPED "That's the foundation."
#   shop_cam_cheaper     RAW "Good — HOMAGE at $76, want me to pull the link?"
#                        SHIPPED "Good."             <- brand, price and the purchase action
#
# WHY AN INVARIANT RATHER THAN A FIX TO THE GUILTY STAGE. I tried to name the stage first and
# falsified two hypotheses doing it: the handoff says `suppress_repeat_question` compares against
# generated rather than shipped -- `add_to_history` runs after the whole chain, so it does not --
# and my own `spent`-heuristic theory does not reproduce the case offline either. A per-stage
# patch fixes one stage and leaves the class; nine stages run and any of them can do this. So the
# constraint sits at chain level and is shape-independent, exactly as `protect_the_ask`'s
# docstring argues for the ask: whatever a stage does, it may not be the thing that changes the
# meaning. It also NAMES THE STAGE when it fires, which is the diagnosis I could not get by
# reading.
#
# SEVEN FIELDS, each decidable from the text. Nothing here asks a model anything.

#: Money. A price that survives generation and dies in the chain is a purchase the user cannot
#: make.
_PRICE_RE = re.compile(r"[$£€]\s?\d[\d,]*(?:\.\d+)?|\b\d+\s?(?:usd|gbp|eur|dollars|quid)\b", re.I)

#: The offer to complete a purchase. `shop_cam_cheaper` lost exactly this clause.
_PURCHASE_INTENT_RE = re.compile(
    r"\b(?:pull\s+(?:the\s+)?link|send\s+(?:the\s+)?link|want\s+me\s+to\s+(?:pull|find|grab|send)"
    r"|shall\s+i\s+(?:pull|find|grab)|i\s+can\s+(?:pull|find|grab|send)|tap\s+through"
    r"|show\s+you\s+(?:some\s+)?options)\b",
    re.I,
)

#: NEGATION, SCOPED. Not a bare "not" count -- "without trying to dress it up" -> "to dress it up"
#: is the case, and it turns on whether the negator survives ATTACHED to the clause it governs.
#: Compared as a multiset of (negator, following content word) pairs so a negation that merely
#: MOVES is not reported while one that vanishes is.
_NEGATOR_RE = re.compile(
    r"\b(without|not|never|no|n't|nothing|neither|nor|avoid|skip|lose|drop|instead\s+of)\b"
    r"(?:\s+(?:\w+\s+){0,2})?(\w+)",
    re.I,
)


def _negation_pairs(text: str) -> set[tuple[str, str]]:
    return {(m.group(1).lower(), m.group(2).lower()) for m in _NEGATOR_RE.finditer(text or "")}


def _normalize_for_brand_match(text: str) -> str:
    """Flatten the things a rewrite changes but a brand name does not care about.

    THIS IS WHY THE EM-DASH FIX NEVER SHIPPED (prod 2026-09-01). `reduce_em_dash_density` does
    three things to the text around the dash it removes: it deletes the surrounding whitespace
    (`_EM_DASH_RE` eats `\\s*` on both sides), it UPPER-CASES the first letter after an odd-count
    break, and it re-punctuates. Any of those can move a brand out of reach of the matcher below —
    the lowercase substring test misses "Fashion Nova" once the spacing changed, and the
    capitalised-token fallback misses it once the casing did.

    `preserve_meaning` then reads that as a LOST BRAND and reverts to `before` — the text that
    still has the em dash. The log line said `[MEANING_PRESERVED] ... lost=brand`, the `after=` it
    printed was the clean text, and the clean text was thrown away. Every em-dash rewrite on a
    turn that named a brand was silently undone, which is exactly the class of turn that names
    one: a shop narration.

    Collapsing case, whitespace and the punctuation a rewrite may insert makes the comparison
    about the brand rather than about the formatting around it.
    """
    return re.sub(r"[\s\-–—_.,;:!?]+", " ", (text or "").lower()).strip()


def _brands_in(text: str) -> set[str]:
    """Brand mentions, from the graph rather than a list kept here. Never raises.

    THE IMPORT BELOW HAS NEVER RESOLVED. `services.fashion.brand_graph` exposes `get_brand_graph`
    and `BrandGraph.detect_brands_in_text`; there is no module-level `known_brands`, so this has
    been taking the `except` on every single call since it was written. The fallback IS the
    implementation in production, which is worth stating plainly rather than leaving as a comment
    about a path nobody runs — it is now the graph-backed detector, with the token scan behind it.
    """
    try:
        from services.fashion.brand_graph import get_brand_graph

        hits = get_brand_graph().detect_brands_in_text(text or "", max_brands=8)
        found = {_normalize_for_brand_match(str(h.get("full_name") or "")) for h in (hits or [])}
        found.discard("")
        if found:
            return found
    except Exception:  # noqa: BLE001 — a missing graph must not fail the chain
        pass

    # TOKENS, NOT PAIRS, and this is the whole bug (prod 2026-09-01).
    #
    # This scan used to pair adjacent capitalised words: `[A-Z]\w{2,}( [A-Z]\w{2,})?`. On
    #
    #     "... under $30 — the Fashion Nova Tyson Hoodie in tan"
    #
    # `reduce_em_dash_density` upper-cases the word after an odd-count break, turning "the" into
    # "The" — which re-partitioned every pair downstream of it:
    #
    #     before -> {"fashion nova", "tyson hoodie", "only"}
    #     after  -> {"the fashion", "nova tyson", "hoodie", "only"}
    #
    # Set difference: two brands "lost", both of them still right there in the sentence.
    # `preserve_meaning` therefore reverted to the text with the em dash still in it, on every
    # branded turn — which is to say on every shop narration, the class of turn most likely to
    # name a brand. Scanning individual tokens makes the comparison invariant to the one thing the
    # rewrite is actually allowed to do, while a genuine deletion still drops its tokens.
    return _capitalised_brand_tokens(text)


#: CD5 -- days and months. Capitalised MID-sentence, so the sentence-initial rule below cannot
#: reach them, and no brand in the graph is named for one. "Take care Saturday." vs "Look after
#: yourself." differ by exactly this token and nothing else.
_CALENDAR_TOKENS: frozenset[str] = frozenset(
    {
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
    }
)

#: A capitalised token that OPENS a sentence -- start of text, or after . ! ? or a newline.
_SENTENCE_INITIAL_CAP_RE = re.compile(r"(?:^|(?<=[.!?])\s+|(?<=\n))([A-Z][A-Za-z]{2,})")


def _capitalised_brand_tokens(text: str) -> set[str]:
    """Capitalised tokens that could plausibly be a brand name. Pure; never raises.

    CD5 / #197 -- flag `EURA_CD5_BRAND_TOKEN_GUARD`, default OFF. With it off this is the
    unfiltered scan and behaviour is exactly what shipped.

    THE BUG, and it silently disabled two rewrite stages. The scan is `[A-Z][A-Za-z]{2,}`, so
    EVERY capitalised word three letters or longer reads as a brand -- including the first word
    of every sentence. `preserve_meaning` then reverts any stage that deletes a sentence, because
    deleting one "loses a brand":

        suppress_repeat_question   "Wedding then. What's the dress code on the invite?"
                                -> "Wedding then."          lost=brand ("what")  REVERTED
        suppress_repeat_sendoff_cd3 "That's it. Have fun tonight."
                                -> "That's it."             lost=brand ("have")  REVERTED

    That is why `multi_occasion` asks for the dress code three times with the repeat-question
    suppressor live and firing: the cut ran, and the guard put it back, every time.

    WHY SENTENCE-INITIAL AND NOT A STOPWORD LIST. A stopword list has to contain "have", "take",
    "what", "wedding", "dress" -- and the brands the GRAPH does not know include Coach, Guess,
    Frame, Boss, Everlane and Rails, which are the same kind of word. Measured against the graph:
    Gap, Theory, Vans, COS, Uniqlo, Levi's and Nike resolve there and never reach this fallback,
    but Coach, Guess, Frame and Boss do reach it. Excluding them by name would drop real brand
    protection; excluding them by POSITION does not -- "the Coach bag" is mid-sentence and still
    counts, while "Coach makes a good bag" is invisible in the before AND the after, so it can
    produce no false loss either way.

    STILL INVARIANT TO THE CASE CHANGE THIS SCAN WAS BUILT FOR. `reduce_em_dash_density`
    upper-cases the word after an odd break, which CREATES a sentence start -- so the new capital
    is excluded on the after side, and on the before side it was lowercase and never counted.
    That is the 2026-09-01 pairing bug still fixed.
    """
    found = {m.lower() for m in re.findall(r"\b[A-Z][A-Za-z]{2,}\b", text or "")}
    if not cd_on(CD5_BRAND_TOKEN_GUARD):
        return found
    initial = {m.lower() for m in _SENTENCE_INITIAL_CAP_RE.findall(text or "")}
    return found - initial - _CALENDAR_TOKENS


def _closing_question(text: str) -> bool:
    """Does the turn end on a question the conversation needs to continue?"""
    return bool(re.search(r"\?\s*$", (text or "").strip()))


#: field -> (extractor, what a loss costs the user)
_MEANING_FIELDS: tuple[tuple[str, Any, str], ...] = (
    ("negation", _negation_pairs, "the turn now says the opposite of what she meant"),
    ("price", lambda t: set(_PRICE_RE.findall(t or "")), "he cannot see what it costs"),
    ("brand", _brands_in, "he cannot see what it is"),
    ("purchase_intent", lambda t: bool(_PURCHASE_INTENT_RE.search(t or "")), "he cannot buy it"),
    ("closing_question", _closing_question, "the conversation has no way to continue"),
)


#: Fields whose cost is a VOICE cost — the listener has no screen, so losing them loses the fact.
#: On the text door the client is showing product cards with the brand and the price on them, so
#: reverting a rewrite to protect a brand name buys nothing and costs the rewrite. Prod 2026-09-01
#: logged `lost=brand (he cannot see what it is)` on a TEXT turn that had five cards on screen.
_VOICE_ONLY_FIELDS: frozenset[str] = frozenset({"price", "brand"})


#: O2's post-chain half. Counters incremented in place; read by the harness the way
#: `LEAK_GATE_STATS` is.
CONSISTENCY_GUARD_STATS: dict[str, int] = {"checked": 0, "reverted": 0}


#: I4's guard. Counters read the way `CONSISTENCY_GUARD_STATS` is.
COLLISION_GUARD_STATS: dict[str, int] = {"checked": 0, "reverted": 0}

#: How long a repeated span has to be before it is a collision rather than ordinary English.
#:
#: THREE, AND THE WAVE'S OWN INSTANCE IS WHY. "That's the base already ... and that's the base"
#: repeats exactly three words -- that's / the / base -- so a four-word floor missed the one
#: defect this guard exists for. Measured the other way too: at three, the guard reverts nothing
#: across the archive's 4,584 stage applications, so it is not firing on ordinary English.
#:
#: The content-word requirement below is what makes three safe. A repeated "one of the" is
#: function words and is not a collision; a repeated span has to carry something a reader would
#: notice hearing twice.
_COLLISION_NGRAM = 3

#: Function words that cannot make a span noticeable on their own.
_COLLISION_STOP = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "for",
        "from",
        "get",
        "go",
        "has",
        "have",
        "in",
        "is",
        "it",
        "its",
        "just",
        "of",
        "on",
        "one",
        "or",
        "out",
        "so",
        "that",
        "thats",
        "the",
        "them",
        "then",
        "they",
        "this",
        "to",
        "up",
        "was",
        "we",
        "with",
        "you",
        "your",
        "i",
        "if",
        "not",
        "no",
        "do",
        "does",
    }
)


def _repeated_ngrams(text: str, n: int = _COLLISION_NGRAM) -> set[str]:
    """Word n-grams that appear more than once. Cheap, and it needs no vocabulary."""
    words = re.findall(r"[a-z']+", (text or "").lower())
    seen: set[str] = set()
    twice: set[str] = set()
    for i in range(max(0, len(words) - n + 1)):
        span = words[i : i + n]
        # A SPAN OF FUNCTION WORDS IS NOT A COLLISION. Without this, three is far too tight and
        # "one of the" in any two-clause sentence reverts a working stage.
        if not any(w.replace("'", "") not in _COLLISION_STOP for w in span):
            continue
        g = " ".join(span)
        (twice if g in seen else seen).add(g)
    return twice


def preserve_no_self_collision(before: str, after: str, stage: str = "") -> str:
    """A STAGE MAY NOT MAKE THE TURN REPEAT ITSELF. Never raises.

    I4. `lock_repeated` shipped "That's the base already. … and that's the base" — a SWAP
    pattern colliding with its own output. Visible to a user on the first read, and invisible to
    every gate in the stack, because each gate asks whether the sentence is TRUE and this one is.

    GENERIC RATHER THAN PATTERN-MATCHED, deliberately. Hardcoding "that's the base" would fix the
    one instance the wave found and none of the next ones; `_PHRASE_SWAP_PATTERNS` is a list that
    grows, and any entry in it can collide with text that already contains its replacement. So
    the check is structural: a four-word span the output repeats and the input did not.

    NOT MEASURABLE ON THE LOCAL ARCHIVE — zero occurrences across 4,584 recorded stage
    applications, because `lock_repeated` is a wave pack. Stated rather than implied: this guard
    is built against a defect seen once, in a wave, and its archive rate is zero.

    Same contract and shape as `preserve_meaning` and `preserve_consistency` beside it. Only
    INTRODUCTIONS are refused: a turn that arrived repeating itself is generation's problem.
    """
    try:
        COLLISION_GUARD_STATS["checked"] += 1
        introduced = _repeated_ngrams(after) - _repeated_ngrams(before)
        if introduced:
            COLLISION_GUARD_STATS["reverted"] += 1
            logger.error(
                "[REWRITE] %s COLLIDED WITH ITSELF — reverting | repeated %r | %r",
                stage or "?",
                sorted(introduced)[:2],
                (after or "")[:120],
            )
            return before
    except Exception:  # noqa: BLE001 — a guard must never cost the turn
        logger.debug("preserve_no_self_collision skipped", exc_info=True)
    return after


def preserve_consistency(before: str, after: str, stage: str = "", said: str = "") -> str:
    """A STAGE MAY NOT MAKE THE TURN CONTRADICT ITSELF. Never raises.

    O2's post-chain half, and the reason it is a REVERT rather than a second re-roll: the
    pre-chain text is known good — it already cleared the truth arms on the gate — so paying for
    another model call to recover something we still hold would be waste.

    WHY O2 NEEDS THIS AND G2 DOES NOT. An invented garment is generated, and a cosmetic rewriter
    cannot introduce one; that is asserted over 4,584 recorded stage applications in
    `test_g2_invention_reroll`, and it is what licenses G2 sitting pre-chain. A CONTRADICTION is
    different in kind: the chain demonstrably restructures garment-bearing sentences, and a
    `_PHRASE_CUT_PATTERNS` cut that removes a conditional while leaving its consequent is exactly
    how `photo_junk` shipped an amputated line. So the same family-23 question gets two different
    answers because the two defects have two different relationships to the chain.

    Same contract and same shape as `preserve_meaning`: returns the text the stage may ship —
    its own output when nothing was introduced, the input when it was. ONLY INTRODUCTIONS ARE
    REFUSED. A turn that arrived already contradicting itself is the gate's problem, not this
    one's, and reverting it here would hide a defect the gate is counting.
    """
    try:
        CONSISTENCY_GUARD_STATS["checked"] += 1
        from controller.contradiction import contradictions

        if contradictions(after, said) and not contradictions(before, said):
            CONSISTENCY_GUARD_STATS["reverted"] += 1
            logger.error(
                "[REWRITE] %s INTRODUCED A CONTRADICTION — reverting | %r -> %r",
                stage or "?",
                (before or "")[:120],
                (after or "")[:120],
            )
            return before
    except Exception:  # noqa: BLE001 — a guard must never cost the turn
        logger.debug("preserve_consistency skipped", exc_info=True)
    return after


def preserve_meaning(
    before: str,
    after: str,
    stage: str = "",
    modality: str = "voice",
    allow_loss: tuple[str, ...] = (),
) -> str:
    """THE CHAIN MAY NOT CHANGE WHAT THE TURN MEANS. Never raises.

    Returns the text the stage may ship: its own output when every field survived, the input when
    the stage would have changed one. Same contract and same shape as `protect_the_ask`, and for
    the same reason -- this is a constraint on an EDITOR, not a detector that repairs.

    ONLY LOSSES ARE REFUSED, never additions. A stage that adds a question or a brand is doing
    something else and is not this invariant's business; refusing additions would make the check
    fire on ordinary rewrites and it would be turned off within a round.

    `modality` defaults to "voice" — the stricter reading — so a caller that does not thread it
    keeps today's behaviour. `negation`, `purchase_intent` and `closing_question` are enforced on
    every door; the two fields whose cost is stated as "he cannot SEE it" are enforced only where
    that is true.

    `allow_loss` NAMES THE FIELDS A STAGE IS ALLOWED TO REMOVE, and it exists because ruling A
    asked for a stage whose ENTIRE JOB is one of these fields. `suppress_redundant_scoped_question`
    cuts a turn's final "?", which is `closing_question` by definition, so wired the ordinary way
    it would be reverted on every fire and ship as a silent no-op. One stage passes one field
    today; every other field still binds on that stage, and every other stage passes nothing. A
    loss that is waived is still LOGGED, so a waiver that starts firing where it was not meant to
    is visible rather than invisible.

    THE TWO ARE DIFFERENT MECHANISMS AND BOTH ARE KEPT. `modality` says a field does not apply on
    this DOOR; `allow_loss` says a field is this STAGE's job to remove. Neither subsumes the other
    and they met in a rebase, which is the only reason the distinction had to be written down.
    """
    if not before or not after or before == after:
        return after
    try:
        for name, extract, cost in _MEANING_FIELDS:
            if modality != "voice" and name in _VOICE_ONLY_FIELDS:
                continue
            was, now = extract(before), extract(after)
            lost = (was - now) if isinstance(was, set) else (bool(was) and not now)
            if not lost:
                continue
            if name in allow_loss:
                logger.info(
                    "[MEANING_PRESERVED] stage=%s waived=%s | before=%r after=%r",
                    stage or "?",
                    name,
                    before[:120],
                    after[:120],
                )
                LAST_REWRITE_CAPTURE.setdefault("meaning_waived", []).append({"stage": stage or "?", "field": name})
                continue
            # `action=reverted` because that is what happens on the next line, and the old wording
            # did not say so: it printed `before=` and `after=` as though the after had shipped,
            # which is how a stage that was being silently undone on every branded turn read as a
            # stage that was working.
            logger.warning(
                "[MEANING_PRESERVED] stage=%s action=reverted lost=%s (%s) | kept=%r discarded=%r",
                stage or "?",
                name,
                cost,
                before[:120],
                after[:120],
            )
            LAST_REWRITE_CAPTURE.setdefault("meaning_preserved", []).append(
                {
                    "stage": stage or "?",
                    "field": name,
                    "before": before,
                    "after": after,
                }
            )
            return before
        return after
    except Exception:  # noqa: BLE001 — an invariant must never cost the turn
        return after


def protect_the_ask(before: str, after: str, stage: str = "") -> str:
    """THE CHAIN MAY NOT DELETE THE ASK. Ruled 2026-08-28 (board #53).

    THREE AMPUTATIONS, THREE SENTENCE SHAPES, ACROSS THREE ROUNDS:

        run 5   "Can't rate what I can't see. Show me. [LOOK]"      -> the ask gone
        CD      "Show me how they're sitting if you want a proper call."  -> the clause gone
        board 8 "Can't see it yet - show me again. [LOOK]"          -> "Can't see it yet."

    A PER-STAGE PATCH FIXES ONE AND LEAVES TWO. If the three turn out to be different stages a
    fix inside the guilty one is a third of a fix; if they are the same stage it still leaves
    the class unprotected the next time a stage is added. So the constraint sits at chain level
    and is shape-independent: whatever a stage does, it may not be the thing that removes the
    ask.

    THIS IS NOT A DETECTOR REPAIRING. Detectors detect and never repair, and that rule is
    untouched — this is a constraint on an EDITOR, which is a different object. The editor is
    told what it may not delete, exactly as `_guard` already tells it not to emit a malformed
    string.

    Returns the text the stage may ship: its own output when the ask survived, the input when
    the stage would have removed it.
    """
    if not before or not after:
        return after
    if not _THE_ASK_RE.search(before):
        return after  # nothing to protect
    if _THE_ASK_RE.search(after):
        return after  # it survived
    logger.warning(
        "[ASK_PROTECTED] stage=%s would have removed the ask | before=%r after=%r",
        stage or "?",
        before[:120],
        after[:120],
    )
    LAST_REWRITE_CAPTURE.setdefault("ask_protected", []).append(
        {"stage": stage or "?", "before": before, "after": after}
    )
    return before


def _sentence_count(text: str) -> int:
    """Sentences in `text`, by the same split the chain's own stages use.

    W0.5. Deliberately the plain `(?<=[.!?])\\s+` split already used at two call sites in this
    module rather than a better tokenizer: the number is only ever read as a DELTA between a
    stage's before and after, so a splitter that is consistently wrong about abbreviations is
    consistently wrong on both sides and the delta survives. A cleverer one would drift from the
    stages it is measuring.
    """
    return len([s for s in re.split(r"(?<=[.!?])\s+", str(text or "")) if s.strip()])


def note_stage(stage: str, before: str, after: str) -> None:
    """Record one chain stage's edit. D4 — the chain must be able to attribute its own edits.

    NINE STAGES RUN AND TWO CALLED `_guard`. Seven could rewrite the response and leave no
    trace, so `stages` — the instrument built to answer "which stage changed this" — covered
    two ninths of the chain. The handoff has carried "the rewriter alters 94% of lines" as a
    standing trap since Phase A; most of that 94% was UNATTRIBUTABLE, and five findings bottom
    out here: D1's staleness, F5's gate-reads-shipped-text, run 5's [LOOK] amputation, the
    chukkas scoping clause, and Marcus's own board #8 repair line.

    Recorded at the CALL SITE rather than inside each stage. One implementation, nine stages,
    and a stage added later is instrumented by the line that calls it rather than by remembering
    to instrument itself — which is the failure mode that produced the two-of-nine in the first
    place.

    `_guard` stays where it is: it does a second job (refusing a worse-formed output) that this
    does not, and the two records interleave in one list.
    """
    if after == before:
        return
    LAST_REWRITE_CAPTURE["stages"].append(
        {
            "stage": stage,
            "before": before,
            "after": after,
            # W0.5 -- HOW MUCH, NOT ONLY WHICH. `stage` answered "who touched this"; nothing
            # answered "who took the answer out", and two findings needed the second question:
            # life_transition_solo T4, where the shipped turn was a dangling clause, and
            # photo_third_party_3 T2, where a stage removed the only substantive sentence and
            # the same stage improved floor_first_turn T4. Attribution by hand read does not
            # scale past the two someone happened to notice.
            #
            # COMPUTED HERE, NOT DERIVED FROM THE ARTIFACT. `diagnostics._clip` truncates
            # before/after at 400 chars, so a delta computed downstream is wrong for exactly
            # the long turns worth investigating.
            "chars_removed": len(before) - len(after),
            "sentences_removed": _sentence_count(before) - _sentence_count(after),
            "changed": True,
            "patterns_fired": [],
            "rejected": None,
            "inherited_malformation": None,
        }
    )


def _guard(stage: str, before: str, after: str, fired: list) -> str:
    """Record one stage and refuse an output that is worse-formed than its input.

    THE FLOOR IS A BAN BYPASS AND IS COUNTED AS ONE. Returning `before` ships the
    banned tic the stage existed to remove: the failure stops being a malformed
    sentence and becomes a phrase ban that silently stopped working, and a
    zero-malformed gate passes either way. So every rejection is counted, named and
    attributed to the pattern that fired. `validity_fires` is a convergence gate in
    its own right -- a firing check means a pattern is still malformed, NOT that the
    guard is doing its job.

    A malformed INPUT is a different finding and is not a fire: the coaching call
    truncates mid-sentence when it hits its token ceiling, and blaming the rewriter
    for a fragment it inherited would send I1 chasing the wrong stage.
    """
    after_bad = _is_malformed(after)
    before_bad = _is_malformed(before)
    entry = {
        "stage": stage,
        "before": before,
        "after": after,
        "patterns_fired": list(fired),
        "rejected": None,
        "inherited_malformation": before_bad,
    }
    result = after
    if after_bad and not before_bad:
        entry["rejected"] = after_bad
        LAST_REWRITE_CAPTURE["validity_fires"] = LAST_REWRITE_CAPTURE.get("validity_fires", 0) + 1
        logger.warning(
            "[REWRITE_INVALID] stage=%s reason=%s patterns=%s before=%r after=%r",
            stage,
            after_bad,
            fired,
            before,
            after,
        )
        result = before
    LAST_REWRITE_CAPTURE.setdefault("stages", []).append(entry)
    LAST_REWRITE_CAPTURE["resp_chars_out"] = len(result or "")
    return result


# --------------------------------------------------------------------------- #
# THE TRUNCATION GUARD (post-calibration defect 2)                             #
#                                                                             #
# The workwear run shipped this, to a user, on voice:                          #
#                                                                             #
#     "...tell me what is missing or worn out and we"                          #
#                                                                             #
# The 150-token model ceiling cut the sentence and every gate downstream was   #
# silent, because `_guard` classifies an INHERITED malformation as "not the    #
# rewriter's fault" — correctly, for attribution — and then ships it anyway.   #
# Attribution is not repair. Nothing in the chain trimmed it.                  #
#                                                                             #
# WHAT THIS IS AND IS NOT. It is a REPAIR of the model's own output, run       #
# before any other stage so every stage below sees a finished sentence. It is  #
# not a rewrite: it only ever DELETES a trailing fragment, back to the last    #
# sentence that terminated. It never edits words, never reorders, and never    #
# returns empty — a turn that is nothing BUT a fragment is left exactly as it  #
# was for the malformed gate to fail, because silence is worse than a fragment #
# and the honest repair for that turn is a regeneration, not an amputation.    #
#                                                                             #
# PRECISION OVER COVERAGE, the same doctrine as `_is_malformed` above, and     #
# here it has a sharper edge: this stage DELETES SHIPPED TEXT. A false         #
# positive costs the user a real sentence. So the whole guard is conditioned   #
# on THE MISSING TERMINAL PUNCTUATION — a token-ceiling cut takes the rest of  #
# the clause and the full stop with it, so the residue ends mid-air. That one  #
# condition is what keeps "Jacket and boots. That is the fit." intact: it ends #
# on a period, so nothing here even looks at it. The lone exception is the     #
# dangling ANNOUNCEMENT ("That's the fit. One thing."), which is a complete    #
# sentence in the wrong place rather than a severed one, and is already        #
# spelled out by `_DANGLING_ANNOUNCEMENT_RE`.                                  #
# --------------------------------------------------------------------------- #

# A coordinator or subordinator left holding nothing. "and we", "but I",
# "before I", "because", "so", "if", "when", "which", "that".
#
# The optional trailing pronoun/determiner is what catches the observed shape:
# the cut landed one word PAST the conjunction ("...and we"), so anchoring on the
# conjunction alone would have missed the very response this exists for.
#
# THE RELATIVE PRONOUNS ARE NOT IN THE BARE GROUP, and that split cost a test case.
# "That's the base with that" is the documented-correct output of the A1 repair —
# see `_NAKED_FUNCTION_TAIL_RE` — and a bare trailing `that` would have deleted it.
# A relative pronoun only reads as severed once a subject has landed behind it
# ("...the one which I"), so it fires only with the pronoun group present.
_TRUNCATED_CONNECTIVE_RE = re.compile(
    r"\b(?:"
    r"(?:and|but|or|nor|so|because|if|when|while|before|after|since|unless|until"
    r"|although|though)"
    r"(?:\s+(?:i|we|they|he|she|you|it|the|an?|my|your|that|this))?"
    r"|(?:which|that|whether|who)\s+(?:i|we|they|he|she|you|it)"
    r")\s*[,;:]?\s*$",
    re.I,
)

# Sentence terminator, followed by whitespace/closing punctuation or end of string.
# The lookahead keeps "3.5 inches" and "J.Crew" from reading as sentence ends.
_SENTENCE_END_RE = re.compile(r"[.!?\u2026](?=[\s\"\')\]]|$)")


def _truncated_tail(text: str):
    """Return (reason, fragment_start) when `text` ends mid-thought, else None."""
    stripped = (text or "").rstrip()
    if not stripped:
        return None
    # An announcement that announced nothing. Punctuation-tolerant on purpose —
    # see the section note; this one is a whole sentence, not a severed one.
    m = _DANGLING_ANNOUNCEMENT_RE.search(stripped)
    if m:
        return "dangling_announcement", m.start()
    # Everything below requires the missing full stop. That is the whole precision
    # argument for a stage that deletes text.
    if stripped[-1] in ".!?\u2026":
        return None
    for reason, pattern in (
        ("dangling_connective", _TRUNCATED_CONNECTIVE_RE),
        ("dangling_preposition", _DANGLING_PREP_RE),
        ("severed_complement", _NAKED_FUNCTION_TAIL_RE),
    ):
        m = pattern.search(stripped)
        if m:
            return reason, m.start()
    return None


def trim_incomplete_tail(response: str) -> str:
    """Trim a response that was cut mid-clause back to its last complete sentence.

    Pure, never raises, and never returns empty or longer than it was given.
    """
    if not isinstance(response, str) or not response.strip():
        return response
    stripped = response.rstrip()
    found = _truncated_tail(stripped)
    if not found:
        return response
    reason, frag_start = found
    ends = [m.end() for m in _SENTENCE_END_RE.finditer(stripped) if m.end() <= frag_start + 1]
    if not ends:
        # Nothing finished to fall back to. Leave it whole: the malformed gate is
        # the right place for a turn with no complete sentence in it, and an empty
        # response is the one outcome worse than a fragment.
        logger.warning("[TRUNCATION] %s with no complete sentence to keep: %r", reason, stripped[-60:])
        return response
    trimmed = stripped[: ends[-1]].rstrip()
    if not trimmed:
        return response
    logger.warning("[TRUNCATION] trimmed %s: dropped %r", reason, stripped[ends[-1] :].strip()[:80])
    return _guard("truncation", response, trimmed, [reason])


# Context window around a match: if "you mentioned" / "you talked about" /
# "if you have" / "didn't you say" appears within this many characters of
# the "your X" match, treat the reference as already hedged and skip.
_HEDGE_PROXIMITY_CHARS = 40

_HEDGE_NEAR_PATTERNS = [
    re.compile(r"\byou\s+mentioned\b", re.I),
    re.compile(r"\byou\s+talked\s+about\b", re.I),
    re.compile(r"\bif\s+you\s+have\b", re.I),
    re.compile(r"\bdidn'?t\s+you\s+say\b", re.I),
    re.compile(r"\bi\s+think\s+you\b", re.I),
]


def _hedge_above() -> float:
    """The natural-speech threshold, read from `item_state` so it cannot drift."""
    try:
        from controller.item_state import HEDGE_ABOVE

        return HEDGE_ABOVE
    except Exception:  # pragma: no cover - defensive
        return 0.85


_HEDGE_ABOVE = _hedge_above()


def _wardrobe_source_index(wardrobe) -> tuple[set[str], set[str]]:
    """Split wardrobe entries into (confirmed_items, hedge_items) as lowercase-normalized sets.

    CONFIRMED = `seen` (camera) / `bought` (purchase) — assertive phrasing ("your X") is correct.
    HEDGE = `heard` (conversation only) — assertive references get rewritten to "that X you
    mentioned". The internal-closet source tags are seen/bought/heard (session_memory._shape_wardrobe);
    the legacy `closet`/`conversational` tags are still honored so any mixed/old data is safe.
    Tolerates legacy list[str] (unknown → neither set)."""
    confirmed: set[str] = set()
    hedge: set[str] = set()
    if not wardrobe or not isinstance(wardrobe, list):
        return confirmed, hedge
    for entry in wardrobe:
        if not isinstance(entry, dict):
            continue
        text = (entry.get("text") or "").strip().lower()
        source = entry.get("source") or ""
        if not text:
            continue
        # CONFIDENCE OUTRANKS SOURCE (CD probe 6, P1). This split on the source tag
        # alone, so a persisted closet row anchored `heard` was hedged however sure
        # we were of it: "your black merino tee" became "that black merino tee you
        # mentioned" on a 0.9 row whose speech_tier is `natural`. Hedging a known
        # fact is its own defect — the exact false positive named in T2's acceptance
        # note — and this one is DETERMINISTIC, so it fires every time on that shape.
        #
        # Third distinct source of tier-versus-speech disagreement this round, and
        # the same mistake P1-2 fixed one layer up: the heard ANCHOR (0.6) is where a
        # mention starts, not what a persisted row is worth. `HEDGE_ABOVE` is
        # imported from `item_state` rather than restated, so the rewriter and the
        # phrasing tiers cannot drift — three defects this round came from one
        # question answered in two places.
        confidence = entry.get("confidence")
        if isinstance(confidence, (int, float)) and confidence >= _HEDGE_ABOVE:
            confirmed.add(text)
        elif source in ("seen", "bought", "closet"):
            confirmed.add(text)
        elif source in ("heard", "conversational"):
            hedge.add(text)
    return confirmed, hedge


def _nearby_hedge(response: str, match_start: int, match_end: int) -> bool:
    """Return True if a hedging phrase appears within _HEDGE_PROXIMITY_CHARS
    of the matched span. Prevents double-hedging when the coaching LLM
    already produced a hedged reference."""
    window_start = max(0, match_start - _HEDGE_PROXIMITY_CHARS)
    window_end = min(len(response), match_end + _HEDGE_PROXIMITY_CHARS)
    window = response[window_start:window_end]
    return any(p.search(window) for p in _HEDGE_NEAR_PATTERNS)


# C7 (2026-08-14) — MATCH THE WAY PEOPLE REFER TO THEIR OWN CLOTHES, not the way the wardrobe
# stores them. The index holds "tan suede chelsea boots"; the line says "your Chelsea boots".
# A literal pattern cannot bridge that, and the three ownership assertions the founders flagged
# were ALL of this shape — every one a real heard item, none of them invented:
#
#     stored "tan suede chelsea boots"   said "your Chelsea boots"
#     stored "black leather derbies"     said "your black derbies"
#     stored "navy wool trousers"        said "your navy trousers"
#
# So the hedger never fired, and the defect looked like fabrication when it was a HEDGING failure —
# heard-at-0.59 is a hedge tier, not a phrase to ban.
#
# THE HEAD NOUN IS REQUIRED, the qualifiers are optional. "chelsea boots" and "boots" both match
# the stored boots; "your jacket" does not match "navy wool trousers". Requiring the head noun is
# what stops the loosening from hedging every garment in the sentence.
_ITEM_STOPWORDS = frozenset({"a", "an", "the", "of", "with", "and"})
# Words a qualifier run may never cross: another determiner, a preposition, a conjunction.
_NOT_A_QUALIFIER = (
    r"(?:your|my|his|her|their|our|the|a|an|this|that|these|those|for|with|to|in|on|at|of|and|or|"
    r"but|swap|wear|try)\b"
)


# Deliberately a heuristic, not a lemmatiser. It only has to separate "boots"/"derbies"/"trousers"
# from "overcoat"/"dress" — and "-ss", "-us", "-is" are the endings that make a bare trailing "s"
# the wrong test ("dress" is not plural).
def _is_plural(phrase: str) -> bool:
    last = (phrase.strip().rsplit(None, 1) or [""])[-1].lower().strip(".,;:!?")
    return last.endswith("s") and not last.endswith(("ss", "us", "is"))


def _item_pattern(item: str) -> re.Pattern[str] | None:
    """A pattern matching the stored item as a person would actually refer to it.

    THE HEAD NOUN ALONE IS NOT ENOUGH, AND THE QUALIFIERS NEED NOT BE CONTIGUOUS. Those two rules
    together are the whole thing, and each one is a bug I shipped getting here:

        stored "tan suede chelsea boots"   said "your Chelsea boots"   -> MATCH (head + chelsea)
        stored "black leather derbies"     said "your black derbies"   -> MATCH (head + black,
                                                                         "leather" simply dropped)
        stored "navy wool trousers"        said "your navy trousers"   -> MATCH (head + navy)
        stored "navy blazer"               said "your blazer"          -> NO MATCH (head alone)

    The first three are the ownership assertions the founders flagged — every one a real heard item,
    none invented, and the hedger never fired because the pattern was a literal. People keep the
    head noun and ONE distinguishing adjective and drop the rest, in any combination, which is why
    a suffix match is not enough: "black derbies" skips the middle word of "black leather derbies".

    The fourth is TestNoCollateral::test_does_not_rewrite_unrelated_substring_match, and it is the
    reason a bare head noun cannot match: that is not necessarily the same blazer, and hedging it
    asserts a link the store cannot support.

    So: the head noun, preceded by at least one of the item's qualifiers, the rest optional, in
    stored order. A single-word item has no qualifier to require and matches on its head alone.
    """
    words = [w for w in re.split(r"\s+", item.strip().lower()) if w and w not in _ITEM_STOPWORDS]
    if not words:
        return None
    # THE FILLER MUST NOT CROSS A DETERMINER OR A PREPOSITION. With a bare \w+ it does, and
    # "Swap those for your navy trousers" matched from "those" all the way to "trousers" — the
    # rewrite then swallowed the real determiner and produced "those for your navy trousers you
    # mentioned". Adjectives only.
    filler = rf"(?:(?!{_NOT_A_QUALIFIER})\w+\s+){{0,2}}"
    head = rf"{re.escape(words[-1])}s?"
    quals = words[:-1]
    if not quals:
        return re.compile(rf"\b{filler}{head}\b", re.IGNORECASE)

    # One branch per "which stored qualifier is the first one he kept". Everything after it is
    # optional, so any ordered subset of the remaining qualifiers matches; everything before it was
    # dropped. At least one qualifier is therefore always required.
    branches = []
    for i, q in enumerate(quals):
        rest = "".join(rf"(?:{re.escape(r)}s?\s+{filler})?" for r in quals[i + 1 :])
        branches.append(rf"{re.escape(q)}s?\s+{filler}{rest}{head}")
    return re.compile(rf"\b{filler}(?:{'|'.join(branches)})\b", re.IGNORECASE)


def rewrite_assertive_conversational(response: str, wardrobe) -> str:
    """Rewrite assertive phrasing on conversational-only wardrobe items.

    Args:
        response: Eura's final response text (post-LLM, post-combine).
        wardrobe: Tier 1 wardrobe_knowledge — list of {"text": ..., "source": ...}.

    Returns:
        Response text with "your <X>" / "those <X>" patterns rewritten to
        hedged phrasing when X is a conversational-only item. Unchanged
        otherwise.

    Pure function; no side effects. Safe to call on every coaching turn.
    """
    if not response or not isinstance(response, str):
        return response
    # A3 detection-only backstop: log (never rewrite) camera-reach framings so
    # the regression pass can measure the leak rate.
    detect_capability_leaks(response)
    confirmed_items, hedge_items = _wardrobe_source_index(wardrobe)
    # Items known ONLY by hearsay (heard) and NOT confirmed by camera/purchase — these are
    # the ones that need hedging when spoken assertively.
    convo_only = hedge_items - confirmed_items
    if not convo_only:
        return response

    # Sort longest-first so that multi-word items ("wide-leg cargos") match
    # before their single-word components ("cargos") — otherwise the single
    # word would match inside the multi-word item and produce nested
    # rewrites.
    items_sorted = sorted(convo_only, key=len, reverse=True)

    # Phase 1: collect every rewrite candidate across all items, scored
    # against the ORIGINAL response so proximity checks aren't perturbed
    # by rewrites made earlier in the same pass. Each candidate is a
    # (start, end, replacement) tuple.
    candidates: list[tuple[int, int, str]] = []
    for item in items_sorted:
        item_re = _item_pattern(item)
        if item_re is None:
            continue
        for determiner, replacement_prefix in (
            ("your", "that"),
            ("those", "those"),
            ("my", "that"),
            ("these", "those"),
        ):
            pattern = re.compile(
                rf"\b{determiner}\s+{item_re.pattern}",
                re.IGNORECASE,
            )
            for m in pattern.finditer(response):
                if _nearby_hedge(response, m.start(), m.end()):
                    continue  # already hedged in the ORIGINAL, leave it
                # THE WORDS HE USED, not the words the index stores. Rewriting "your Chelsea boots"
                # into "that tan suede chelsea boots you mentioned" hedges correctly and sounds like
                # a database — the point is to soften the claim, not to recite the record.
                said = m.group(0).split(None, 1)[1] if len(m.group(0).split(None, 1)) > 1 else item
                # AGREE WITH WHAT HE ACTUALLY SAID. "that Chelsea boots you mentioned" is the right
                # hedge wearing the wrong number; the stored item is plural far more often than not
                # because most garments are ("boots", "derbies", "trousers", "chinos").
                prefix = replacement_prefix
                if prefix == "that" and _is_plural(said):
                    prefix = "those"
                replacement = f"{prefix} {said} you mentioned"
                if m.start() == 0 or (m.start() >= 2 and response[m.start() - 2 : m.start()] in (". ", "! ", "? ")):
                    replacement = replacement[0].upper() + replacement[1:]
                candidates.append((m.start(), m.end(), replacement))

    if not candidates:
        return response

    # De-overlap: if two candidates overlap (e.g., nested item matches),
    # keep the longest original span. Sort then greedily filter.
    candidates.sort(key=lambda c: (c[0], -(c[1] - c[0])))
    kept: list[tuple[int, int, str]] = []
    last_end = -1
    for start, end, repl in candidates:
        if start < last_end:
            continue
        kept.append((start, end, repl))
        last_end = end

    # Phase 2: apply rewrites from end to start so earlier offsets don't
    # shift.
    before = response
    for start, end, repl in reversed(kept):
        response = response[:start] + repl + response[end:]
    # This stage only ever INSERTS ("your X" -> "that X you mentioned"), so it cannot
    # orphan a clause. It is guarded anyway: the chain's value is that every stage is
    # attributable, and a stage exempt from the capture is a stage a future regression
    # can hide in.
    return _guard("rewrite_assertive_conversational", before, response, [f"hedge:{r}" for *_a, r in kept])


# --------------------------------------------------------------------------- #
# Pass 5A — phrase-tic scrub (post-gen, deterministic)                         #
# --------------------------------------------------------------------------- #
# 4 A/B iterations proved Haiku ignores prompt-level phrase bans regardless of
# format/position. So banned phrase-tics get a deterministic post-gen pass — same
# posture as the "your X" rewriter above (collect spans vs ORIGINAL -> de-overlap
# longest-first -> apply end-to-start). Two action classes mirror this module's
# safe/unsafe split: CUT/SWAP mutates (safe — trailing qualifiers + a 1:1 word
# swap); predicate tics are DETECT-ONLY (cutting "grounds it"/"does the work"
# leaves a fragment, and the right replacement is context-specific). No LLM/DB.

# Pass 15.1 — staccato adjective wrap-ups ("Easy, put-together, done." / "Clean,
# simple, sharp."). AI summary cadence where the model labels its own output; a
# friend doesn't narrate the completion of a thought in three adjectives. Gated to a
# closure-adjective VOCAB (not any \w+) so legit standalone lists ("Navy, grey,
# cream.") are never touched — the board's suggested generic regex would have eaten
# those. Seed set is the two known Round-4 true positives plus the diversity words a
# reviewer flagged from Sonnet output; Round-04 readout isn't in the repo, so the
# corpus is thin. TODO: expand vocab from production logs once [EM_DASH_DENSITY]-style
# telemetry surfaces real wrap-ups.
# Scoped (?i:) so the vocab matches a capitalized sentence-opener ("Clean") while the
# surrounding patterns stay case-sensitive (the [A-Z] next-sentence lookahead must mean
# a real capital).
_WRAPUP_ADJ = (
    r"(?i:easy|clean|simple|sharp|done|polished|effortless|put-together|sorted|crisp"
    r"|solid|set|minimal|sleek|perfect|casual|cool|relaxed|confident)"
)

# CUT: excise the matched phrase entirely (no recoverable meaning). Longest/most-
# specific first so a broad pattern doesn't eat a span a narrower one should own.
_PHRASE_CUT_PATTERNS = [
    # Pass 15.1 — staccato adjective wrap-up: 2-3 vocab adjectives, comma-separated
    # (optional trailing "and"), as a STANDALONE concluding sentence. Left-anchored to
    # a sentence boundary (^ or fixed-width post-punctuation lookbehind) so we excise
    # only the wrap-up, not the prior sentence's period; right side requires the
    # closing period to end the response or precede a new sentence ([A-Z], kept
    # case-sensitive via scoped (?i:) on the vocab only). Dual anchor + vocab gate is
    # what keeps mid-sentence/material lists out of scope.
    re.compile(
        r"(?:^|(?<=[.!?]\s))"
        rf"{_WRAPUP_ADJ}(?:,\s+(?:and\s+)?{_WRAPUP_ADJ}){{1,2}}\."
        r"(?=\s*$|\s+[A-Z])"
    ),
    # Pass 15.1 — "Easy. Next." family: a single vocab adjective + "Next." closer at
    # end of response. Cut as a unit so neither orphan survives. De-overlap lets this
    # win over the single-word closer below for the shared "Next." span.
    re.compile(r"(?:^|(?<=[.!?]\s))" rf"{_WRAPUP_ADJ}\.\s+Next\.(?=\s*$)"),
    # Pass 15.1 — standalone single-word closer at end: "Done." / "Easy." / "Next."
    # Chatbot punctuation. Gated to the vocab (plus "Next") and the end of the
    # response so ordinary short declaratives mid-turn are never touched.
    re.compile(r"(?:^|(?<=[.!?]\s))" rf"(?:{_WRAPUP_ADJ}|Next)\.(?=\s*$)"),
    # Pass 10.1 — widened from "that's/that is the move" to the full pronoun-subject
    # set + verb forms. Anchored on a fixed pronoun list (NOT an unbounded \w+
    # subject, which matches leftmost and eats a whole clause); the "(the|your)
    # move" tail rejects "make a move" / "move on" / "move the …". Noun-subject
    # forms ("the henley is the move") are intentionally NOT cut — excising the
    # predicate orphans the subject — they're DETECT-logged below instead.
    re.compile(
        r"\bwithout\s+(?:looking like you(?:'?re)?\s+|making it look like you(?:'?re)?\s+)?"
        r"(?:trying|tried)(?:\s+(?:too|so)\s+hard)?\b",
        re.I,
    ),
    re.compile(r"\bwithout\s+(?:thinking about it too hard|overthinking it|overdoing it)\b", re.I),
    re.compile(r"\bwithout\s+overdressing\b", re.I),
    # 2026-08-21 (A1) — the Pass 10.1 "trying too hard" / "overdressed" / "is the move"
    # family MOVED OUT of this table and into _CLAUSE_SWAP_PATTERNS below. They were
    # CUTs, and every one of them excised a COMPLEMENT while leaving its subject and
    # copula standing: "you're not trying too hard." lost its predicate and shipped as
    # "you're." Six malformed lines in the 2026-08-20 batch reproduce exactly from this
    # table and nothing else. A ban whose enforcement produces a fragment has not
    # enforced anything -- it has traded a tic for a broken sentence, which TTS then
    # reads aloud. They are swaps now, and _is_malformed() is the backstop that makes a
    # regression here loud instead of shipping.
]
# SWAP: single-word, context-safe 1:1 replacement.
# Pass 20.1 — "genuinely" as a compliment intensifier ("genuinely strong",
# "genuinely clean"). A Claude-specific AI tic. Gated to a positive-adjective VOCAB via
# lookahead so the adjective stays OUTSIDE the matched span (we swap only the adverb) and
# ordinary uses ("I genuinely don't know", "genuinely curious") are never touched.
_GENUINELY_ADJ = r"strong|good|great|solid|sharp|clean|nice|cool|smart|fire|hard|well|perfect|sick|dope|tight"
# THE PIPELINE'S OWN VOCABULARY, SPOKEN OUT LOUD (board #601/#602). Caught in the first voice
# baseline: "For a dinner date, this is under the floor — you want a casual shirt and chinos at
# minimum." `floor` is our internal name for the occasion gate, and she said it to a user.
#
# THIS IS THE HARDER CLASS OF LEAK. The schema-label screen looks for FIELD NAMES (occasion_fit,
# direction_alignment) and it will never catch this, because these are our words used as ordinary
# English. Now that the pipeline has a vocabulary, its terms can learn to speak.
#
# BOTH HALVES, because prompt-only bans on natural phrases do not hold — that is the whole reason
# the SWAP mechanism exists. The ban is in _PHRASE_SUPPRESSION_TAIL (eura_persona.py, the RENDERED
# one at the Pass 5A.2-tail append). This is the deterministic backstop.
#
# CORRECTION (2026-08-12): this comment used to say the ✗-marker block in eura_coaching_system.py
# "renders nowhere and would have looked like a fix while changing nothing". That is false and it
# has been repeated downstream since — "phrase_suppression" is in _CORE_SECTIONS, so it ships on
# every coaching turn. It is not a decoy; it is the ONLY copy that teaches a replacement for each
# ban, which is the half that keeps a suppression from simply flattening the voice. Both files are
# live and both must be edited. test_ban_list_parity pins that.
#
# SWAP rather than CUT: "under the floor" is a predicate, and cutting it orphans the subject
# ("For a dinner date, this is — you want..."). The replacement has to leave a grammatical sentence,
# and "underdressed" is what a stylist would have said in the first place. Bare, with no
# trailing "for it", so it composes with whatever the sentence already says: "under the floor
# for a wedding" becomes "underdressed for a wedding" rather than "underdressed for it for a
# wedding".
_FLOOR_SPEECH = re.compile(
    r"\b(?:is|are|sits?|sitting|comes?\s+in|lands?)\s+(?:well\s+)?(?:under|below)\s+the\s+floor\b", re.I
)
_PHRASE_SWAP_PATTERNS = [
    (re.compile(r"\b(?:more\s+)?intentional\b", re.I), "put-together"),
    (re.compile(rf"\bgenuinely\b(?=\s+(?:{_GENUINELY_ADJ})\b)", re.I), "really"),
    (_FLOOR_SPEECH, "is underdressed"),
    # The bare noun phrase, for the forms the predicate pattern above does not cover
    # ("that's under the floor for a wedding", "under the floor here").
    (re.compile(r"\b(?:under|below)\s+the\s+floor\b", re.I), "underdressed"),
    (re.compile(r"\bthe\s+occasion\s+floor\b", re.I), "the dress code"),
    (re.compile(r"\boccasion\s+fit\b", re.I), "fit for the occasion"),
    # CRITIC-SPEAK (2026-08-12 founder review). The single most repeated complaint across all three
    # transcript parts, and it is not a schema leak — every one of these is fluent English. It is
    # the register of somebody writing a caption under a runway photo rather than talking to a
    # friend: "it sounds like no one talks like that genuinely."
    #
    # THE VERB IS CAPTURED, NOT ASSUMED, so number agreement survives: "that print IS the best part
    # of this", "the socks ARE the best part of this". Swapping to a fixed string would produce one
    # of those two wrong half the time.
    (
        re.compile(
            r"\b(is|are)\s+carrying\s+(?:the\s+whole\s+(?:thing|fit|look)|this|it|the\s+fit|the\s+look)\b", re.I
        ),
        r"\1 the best part of this",
    ),
    # ANCHORED TO THE END OF THE CLAUSE. "The proportions are doing a lot." is the tic; "the
    # tailoring is doing a lot FOR THE SHOULDERS" is ordinary English and saying something specific.
    # Without the lookahead this fires on both, and a scrub that mangles a good sentence to catch a
    # bad one has made the voice worse in the name of improving it.
    (
        re.compile(r"\b(is|are)\s+doing\s+a\s+lot(?:\s+of\s+work)?(?=\s*[.,;!?]|\s+here\b|$)", re.I),
        r"\1 the strongest part",
    ),
    # THE VERB IS KEPT, not replaced, so give/gives both stay agreeing with their subject:
    # "the boot gives the dark base somewhere to land" -> "the boot gives the dark base balance";
    # "they give the dark base somewhere to land"     -> "they give the dark base balance".
    (re.compile(r"\b(gives?|giving)\s+(.{0,30}?)\s+somewhere\s+to\s+land\b", re.I), r"\1 \2 balance"),
    # The prior session asked for this one by name: "pulling it too formal" -> "making it too formal".
    (re.compile(r"\bpulling\s+it\s+((?:too\s+|a\s+bit\s+)?\w+)", re.I), r"making it \1"),
    # A jazz idiom, and it does not survive being said about a hoodie. Bare "right" so it composes:
    # "you're more in the pocket for today" -> "you're more right for today".
    (re.compile(r"\b(?:right\s+)?in\s+the\s+pocket\b", re.I), "right"),
    # C2 (2026-08-14), AND THE PROVENANCE MATTERS BECAUSE MINE WAS WRONG. The first version of this
    # block said "three families on the founders' list". They are not on the founders' list — I
    # measured them on the fixture, which is a real basis but a different one, and the difference
    # decides what this module is allowed to rewrite.
    #
    # Counted over the baseline's 120 coaching draws: "doing exactly what you need/want" 11,
    # "doing everything" 13, "doing too much" 0, "the one thing missing" 0. The two zeroes were
    # speculative and are gone — an unmeasured swap is pure downside here, another pattern that can
    # mangle ordinary speech on every coaching turn for no observed benefit.
    #
    # "doing everything" IS frequent and is still NOT swapped, because
    # test_pipeline_vocabulary_leak::test_ordinary_language_is_untouched pins it as real speech.
    # That file retires a control only on a founder ruling and says so in its own docstring; I do
    # not have one, and overriding a pinned contract on my own measurement is the wrong trade. It
    # moves to DETECT-only below, which is what this module already does for "across-the-room
    # presence" when the signal is real and no safe replacement exists.
    (
        re.compile(r"\b(is|are)\s+doing\s+exactly\s+what\s+you\s+(?:need|want)\b", re.I),
        # Bare "right" so it COMPOSES with whatever follows. "is right for this" reads well
        # clause-final and badly everywhere else — "doing exactly what you need tonight" became
        # "right for this tonight", which is worse English than the tic it replaced.
        r"\1 right",
    ),
    # ---------------------------------------------------------------------------
    # 2026-08-21 (A1) — CLAUSE-LEVEL swaps for the family that used to be CUT.
    #
    # THE RULE THIS ENCODES: a ban may not remove a complement and leave its subject
    # standing. Where the tic IS the predicate, the replacement has to be a predicate
    # too. Ordered widest-first only for readability -- the splice de-overlaps by
    # (start, -length), so at a shared start the longest span wins regardless of
    # position in this list, which is what makes the subject-bearing forms beat the
    # bare ones below them.
    #
    # Every replacement is checked against the ban lists it is enforcing: none of them
    # contains "without trying", "is the move", or any other suppressed phrase, so a
    # swap cannot re-trigger its own pattern and stall the fixed-point loop.
    # ---------------------------------------------------------------------------
    # Subject + copula + tic. "you're not trying too hard" -> "it looks easy".
    (
        re.compile(r"\b(?:you'?re|it'?s|that'?s|this\s+is)\s+not\s+trying\s+(?:too|so)\s+hard\b", re.I),
        "it looks easy",
    ),
    (
        re.compile(r"\b(?:you'?re|it'?s|that'?s|this\s+is)\s+not\s+overdressed\b", re.I),
        "it's pitched right",
    ),
    (
        re.compile(r"\b(?:you'?re|it'?s|that'?s|this\s+is)\s+not\s+(?:overthinking|overdoing)\s+it\b", re.I),
        "it stays simple",
    ),
    # Conjunction-led, no subject to preserve. "Clean but not trying too hard" ->
    # "Clean but relaxed" -- the backref keeps whichever conjunction was there.
    (re.compile(r"\b(but|and)\s+not\s+trying\s+(?:too|so)\s+hard\b", re.I), r"\1 relaxed"),
    (re.compile(r"\b(but|and)\s+not\s+overdressed\b", re.I), r"\1 pitched right"),
    (re.compile(r"\b(but|and)\s+not\s+(?:overthinking|overdoing)\s+it\b", re.I), r"\1 simple"),
    # Bare residual forms, for the contexts the two above do not reach.
    # "not LIKE you're trying too hard" — the same ban with a clause wedged into it,
    # which every pattern here missed because they all require "not trying" adjacent.
    # It shipped in turn 1 of the live rejection-pack run on 2026-08-22: "you want to
    # look sharp but not like you're trying too hard."
    (
        re.compile(
            r"\bnot\s+like\s+(?:you(?:'?re|'?ve)?|he(?:'?s)?|it(?:'?s)?)\s+(?:trying|tried)\s+(?:too|so)\s+hard\b", re.I
        ),
        # "relaxed", NOT "forced": the phrase means effortless, and an earlier draft of
        # this replacement inverted the sentence -- "sharp but forced" says the opposite
        # of what she meant. A swap that changes the meaning is worse than the tic.
        "relaxed",
    ),
    (re.compile(r"\bnot\s+trying\s+(?:too|so)\s+hard\b", re.I), "relaxed"),
    (re.compile(r"\bnot\s+overdressed\b", re.I), "pitched right"),
    (re.compile(r"\bnot\s+(?:overthinking|overdoing)\s+it\b", re.I), "keeping it simple"),
    # NOTE — the "without ..." adjuncts STAY CUT (they live in _PHRASE_CUT_PATTERNS).
    # Swapping them was tried and reverted the same hour: cutting "without trying" is
    # what EXPOSES the larger critic-speak tic behind it, so the fixed-point loop can
    # then swap "is doing a lot" -> "is the strongest part". Filling the adjunct slot
    # instead left "The jacket is doing a lot without looking overdone." -- grammatical,
    # and still carrying the worse of the two banned phrases. An adjunct is not a
    # complement: cutting one leaves a whole sentence behind, which is why this family
    # never produced a fragment and does not need a swap.
    # (test_phrase_tic_cascade::test_a_cut_that_exposes_a_swap_is_still_swapped pins it.)
    (
        re.compile(r"\b(?:you\s+)?don'?t\s+(?:wanna\s+|want to\s+)?look like you(?:'?re)?\s+trying\b", re.I),
        "keep it easy",
    ),
    # Pronoun-subject "is the move". Was a CUT, and "That's the move." cut to nothing at
    # all -- the whole response, gone. The noun-subject variant stays DETECT-only below.
    (
        re.compile(r"\b(?:that|it|this|those|these|they)(?:'s|'re| is| are)\s+(?:the|your)\s+move\b", re.I),
        "I'd go with that",
    ),
]
# DETECT-ONLY: predicate tics — log, never mutate (cutting mangles grammar).
_PHRASE_DETECT_PATTERNS = [
    # C2 — 13 of the baseline's 120 draws, and deliberately NOT rewritten. See the C2 block above:
    # test_ordinary_language_is_untouched pins this as real speech, and that control is retired only
    # on a founder ruling. Logged so the frequency is visible without this pass mangling a sentence.
    re.compile(r"\b(?:is|are)\s+doing\s+everything\b", re.I),
    re.compile(r"\b(?:keeps it grounded|grounds?\s+it|grounds?\s+the\s+(?:outfit|look))\b", re.I),
    re.compile(r"\b(?:does|do|doing)\s+(?:the\s+)?(?:heavy lifting|(?:real\s+)?work)\b", re.I),
    # Pass 10.1 — noun-subject "X is the move" ("the henley is the move"). The
    # pronoun forms are CUT above; this logs the noun-subject variant for
    # visibility without mutating (cutting the predicate would orphan the subject).
    # Negative lookahead skips the pronoun subjects already handled by the CUT.
    re.compile(r"\b(?!(?:that|it|this|those|these|they)\b)\w+\s+(?:is|are)\s+(?:the|your)\s+move\b", re.I),
    # 2026-08-12: "across-the-room presence". Banned in both prompt copies, DETECT-only here on
    # purpose — it appears as the object of "gives you that ___", and every 1:1 replacement I could
    # write either broke the sentence ("gives you that you can see it from across the room") or
    # swapped one piece of critic-speak for another ("real impact"). A SWAP whose output still
    # sounds like a caption has changed nothing and made the log lie about it. The prompt carries
    # the replacement; this line only makes the leak countable.
    re.compile(r"\bacross[-\s]the[-\s]room\s+presence\b", re.I),
]


def _phrase_cleanup(text: str) -> str:
    """Repair punctuation/whitespace left by CUT excisions."""
    text = re.sub(r"\s+(?:and|but|so|or)\s*([.!?])", r"\1", text, flags=re.I)  # dangling conjunction
    text = re.sub(r"\s*[,—-]\s*([.!?,;])", r"\1", text)  # dangling connector before punct
    text = re.sub(r"\s+([.!?,;])", r"\1", text)  # space before punct
    # Whitespace against a closing quote or bracket is an excision artifact BY
    # DEFINITION — nobody writes `considered "`. Cheap, and it is the visible half of
    # blocker 1 even once the cut itself is refused.
    text = re.sub(r"\s+([\"\u201d\u2019')\]}])", r"\1", text)
    text = re.sub(r"([\"\u201c\u2018(\[{])\s+", r"\1", text)
    text = re.sub(r"\s{2,}", " ", text)  # collapse whitespace
    text = re.sub(r"([.!?])[\s.]*\1", r"\1", text)  # doubled terminal punct
    text = re.sub(r"([.!?]\s+)(?:and|but|so)\s+", r"\1", text, flags=re.I)  # leading connector after sentence
    text = re.sub(r"[\s,;:—-]+$", "", text)  # dangling tail
    text = text.strip()
    if text and text[0].islower():
        text = text[0].upper() + text[1:]
    return text


#: W5 — SPOKEN SELF-CORRECTIONS. She starts a claim, abandons it, and says so mid-sentence.
#:
#: Two live instances, both PASSING every gate:
#:   base__photo_after_context T3   "That polo is doing a lot, wait, no."
#:   base__budget_constraint  T1   "...black Chelseas. Wait, those are yours"
#:
#: In text these read as thinking aloud and are almost likeable. Spoken by TTS they read as a
#: malfunction: there is no prosody to mark the correction, so the listener hears her assert
#: something and immediately contradict it, with no way to tell which half survived.
#:
#: TWO SHAPES, AND THEY NEED DIFFERENT REPAIRS.
#:   MID-SENTENCE  ("..., wait, no.")  -- the abandoned clause is what precedes it, and the
#:                 sentence has already been spoken. Drop the trailing marker; the clause stands.
#:   SENTENCE-INITIAL ("Wait, those are yours") -- the marker opens a sentence that CORRECTS the
#:                 previous one. The correction is the content and must survive; only the
#:                 "Wait," is dropped, so it reads as a statement rather than a stumble.
#:
#: NEVER INSIDE QUOTES. `_quoted_spans` exists because she quotes the user, and "wait, no" inside
#: his words is his sentence, not hers.
#: The trailing terminator is CAPTURED, not consumed, and put back. Without that,
#: "doing a lot, wait, no. The jacket..." loses the full stop and two sentences run together --
#: which on TTS is a worse artifact than the stumble being removed.
_SELF_INTERRUPTION_TAIL_RE = re.compile(
    r"[,;\s]*[—-]?\s*\b(?:wait|hang on|hold on)\s*,?\s*(?:no|sorry|scratch that|actually no)\b"
    r"\s*([.!?]?)\s*[—-]?\s*",
    re.I,
)
#: An em-dash or comma left behind by the lead cut is an excision artifact: "Hang on, no — the
#: denim" must not become ". — the denim". Swallowed here rather than repaired afterwards.
_SELF_INTERRUPTION_LEAD_RE = re.compile(
    r"(?:(?<=^)|(?<=[.!?]\s)|(?<=[.!?]\s\s))(?:wait|hang on|hold on)\s*,\s*(?:[—-]\s*)?(?=[A-Za-z])",
    re.I,
)


def scrub_self_interruption(response: str) -> str:
    """Strip spoken self-corrections. Never raises; returns the input unchanged on any doubt."""
    if not response or not isinstance(response, str) or not _self_interruption_scrub_enabled():
        return response
    try:
        quoted = _quoted_spans(response)

        def _outside(m: re.Match) -> bool:
            return not any(a <= m.start() < b for a, b in quoted)

        out = response
        for pattern in (_SELF_INTERRUPTION_TAIL_RE, _SELF_INTERRUPTION_LEAD_RE):
            pieces, last = [], 0
            for m in pattern.finditer(out):
                if not _outside(m):
                    continue
                pieces.append(out[last : m.start()])
                # Put the sentence terminator back when the marker carried one. The tail
                # pattern captures it precisely so the excision does not weld two sentences
                # together -- see the pattern's own note.
                if pattern is _SELF_INTERRUPTION_TAIL_RE and m.group(1):
                    pieces.append(m.group(1))
                last = m.end()
            if pieces:
                pieces.append(out[last:])
                out = "".join(pieces)
        if out == response:
            return response
        out = _phrase_cleanup(out)
        # The excision swallows the whitespace around the marker, which welds the surviving
        # clauses together ("a lot.The jacket"). Restored before the capitalisation pass, which
        # keys off the space.
        out = re.sub(r"([.!?])([A-Za-z])", r"\1 \2", out)
        # A sentence that now OPENS where the marker used to be starts lowercase.
        # `_phrase_cleanup` only fixes position 0, so "Chelseas. those are yours" survives it.
        out = re.sub(r"([.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), out)
        # A scrub that empties the turn is worse than the stumble it removed. Tested on
        # `strip()` alone this passed on the input "Wait, no." and shipped ".", so the check is
        # for surviving WORDS rather than surviving characters.
        if not re.search(r"[A-Za-z0-9]", out):
            return response
        logger.info("[SELF_INTERRUPTION] stripped: %r -> %r", response[:90], out[:90])
        LAST_REWRITE_CAPTURE.setdefault("self_interruptions", []).append(response.strip()[:120])
        return out
    except Exception:  # noqa: BLE001 — a scrub must never cost the turn
        return response


def scrub_phrase_tics(response: str) -> str:
    """Excise banned phrase-tics and swap banned single words; log (never mutate)
    predicate tics. Pure function, safe on every coaching turn. Returns the
    cleaned response.

    RUNS TO A FIXED POINT, and that is a fix rather than a flourish. Candidates are collected
    against the ORIGINAL text in ONE pass, which is deliberate — it is what lets overlapping CUT and
    SWAP spans be de-duplicated against each other. But a CUT can CREATE a SWAP opportunity the pass
    cannot see: "the jacket is doing a lot without trying." has the tic followed by another tic, so
    the swap's clause-final lookahead does not match; the cut then removes "without trying" and
    leaves "is doing a lot" behind, unswapped, in the finished line. Measured on that exact string.
    So the tic survived precisely when it appeared NEXT TO another tic, which is the common case.

    Bounded at three passes. Every rule here strictly shortens or replaces with a fixed string, so
    it converges immediately in practice; the bound is there so a future rule that happens to feed
    itself cannot spin.
    """
    if not response or not isinstance(response, str):
        return response
    before = response
    fired: list[str] = []
    for _ in range(3):
        scrubbed, pats = _scrub_once(response)
        fired.extend(pats)
        if scrubbed == response:
            break
        response = scrubbed
    return _guard("scrub_phrase_tics", before, response, fired)


#: QUOTED SPANS ARE OFF LIMITS TO EVERY SCRUB (board #22 blocker 1).
#:
#: Live: `Both do the "looks considered without looking like you tried" thing ALD
#: built its name on.` became `Both do the "looks considered " thing ALD built its
#: name on.` The cut fired INSIDE THE QUOTATION, so the surrounding sentence stayed
#: perfectly grammatical, the validity check saw nothing wrong, `validity_fires` was 0
#: and `malformed_out` was null. The user hears a mangled quotation with a dangling
#: space before the closing quote.
#:
#: THE CHECK WAS TESTING THE SENTENCE; THE DAMAGE WAS INSIDE A SPAN THE SENTENCE DOES
#: NOT DEPEND ON. No grammatical test can catch that, which is why this is a
#: positional rule rather than another pattern: a quotation is somebody's words, and a
#: phrase-tic scrub has no licence to edit them however it reads afterwards.
_QUOTE_PAIR_RE = re.compile(r"[\"\u201c\u2018']([^\"\u201c\u201d\u2018\u2019']{1,200})[\"\u201d\u2019']")


def _quoted_spans(text: str) -> list[tuple[int, int]]:
    """(start, end) of every quoted region, so a cut can be refused inside one."""
    return [(m.start(), m.end()) for m in _QUOTE_PAIR_RE.finditer(text or "")]


def _inside_quotes(start: int, end: int, spans: list) -> bool:
    return any(qs < start and end <= qe for qs, qe in spans)


def _scrub_once(response: str) -> tuple[str, list[str]]:
    """One collect-and-splice pass. See scrub_phrase_tics for why it is called more than once.

    Returns (text, patterns_fired). The pattern strings ride out with the text because
    a mutation nobody can attribute to a rule is not diagnosable -- I1 needs to name
    which pattern produced a given rewrite, not merely that the response changed.
    """
    original = response
    try:
        # Detect-only predicate tics — log like detect_capability_leaks.
        detected = [m.group(0) for pat in _PHRASE_DETECT_PATTERNS for m in pat.finditer(response)]
        if detected:
            logger.warning("[PHRASE_TIC_DETECT] %s", detected)

        quoted = _quoted_spans(response)
        cands: list[tuple[int, int, str, str]] = []
        for pat in _PHRASE_CUT_PATTERNS:
            for m in pat.finditer(response):
                # A CUT inside a quotation is refused outright — see _quoted_spans.
                # SWAPs below are left alone: they replace rather than delete, so they
                # cannot leave the orphaned fragment this rule exists to prevent, and
                # refusing them would silently ship a banned tic she was quoting.
                if _inside_quotes(m.start(), m.end(), quoted):
                    logger.info("[PHRASE_TIC_SKIP] cut refused inside a quotation: %s", m.group(0)[:60])
                    continue
                cands.append((m.start(), m.end(), "", pat.pattern))
        for pat, repl in _PHRASE_SWAP_PATTERNS:
            for m in pat.finditer(response):
                # EXPANDED AT MATCH TIME, not at splice time. The applier below splices spans by
                # index rather than calling pat.sub(), because that is what lets overlapping CUT and
                # SWAP candidates be de-duplicated against each other — so a `\1` in a replacement
                # would otherwise be written into the response literally. Expanding here keeps the
                # span mechanism intact and lets a swap carry part of what it matched, which is what
                # makes verb agreement survivable ("that print IS", "the socks ARE").
                cands.append((m.start(), m.end(), m.expand(repl), pat.pattern))
        if not cands:
            return response, []

        cands.sort(key=lambda c: (c[0], -(c[1] - c[0])))
        kept: list[tuple[int, int, str, str]] = []
        last_end = -1
        for start, end, repl, src in cands:
            if start < last_end:
                continue
            kept.append((start, end, repl, src))
            last_end = end

        fired = [src for *_rest, src in kept]
        for start, end, repl, _src in reversed(kept):
            # Case-preserve a SWAP: if the replaced span was capitalized (e.g. a
            # sentence-opening "Genuinely"/"Intentional") and the lowercase replacement
            # would land mid-response, carry the capital over. _phrase_cleanup only fixes
            # the response's first char, not interior sentence starts.
            if repl and response[start : start + 1].isupper() and repl[:1].islower():
                repl = repl[0].upper() + repl[1:]
            response = response[:start] + repl + response[end:]
        out = _phrase_cleanup(response)

        # A WRAP-UP THAT IS THE WHOLE TURN. Pass 15.1 cut "Done." / "Easy, put-together,
        # done." to nothing, and its tests asserted that as correct -- which is where A2's
        # empty responses came from. It is only correct when the wrap-up TRAILS content:
        # a bare "Done." is not chatbot punctuation, it is the 2-5 word confirm-and-release
        # turn the coaching prompt teaches at eura_coaching_system.py:154 and :294. Deleting
        # it hands the voice path an empty utterance on precisely the turn the user just
        # said "that's the one". So the excision is declined when nothing would survive it.
        if original.strip() and not out.strip():
            return original, []
        return out, fired
    except Exception:
        return response, []  # a scrub regression must never drop the coaching response


_EM_DASH_RE = re.compile(r"\s*(?:—|--)\s*")
_TIDY_DOUBLE_PUNCT_RE = re.compile(r"[,.]\s*(?=[.!?])")
_TIDY_DOUBLE_SPACE_RE = re.compile(r" {2,}")
# A subjectless finite verb right after the dash continues the clause ("— fits the role").
_DASH_BARE_VERB_RE = re.compile(r"(?:fits|works|suits|holds|keeps|reads|sits|pairs)\s+\w", re.I)
# The clause LEFT of a dash, back to the previous sentence end or dash.
_DASH_LEFT_SEGMENT_RE = re.compile(r"[^.!?—]*$")
_DASH_LEFT_HAS_VERB_RE = re.compile(r"\b(?:is|are|was|were|'s|’s|has|have|looks|reads|feels|makes|gives)\b", re.I)
_DASH_SUBORDINATE_LEAD_RE = re.compile(
    r"\s*(?:before|after|if|when|while|because|since|unless|although|though|until|once)\b", re.I
)


def reduce_em_dash_density(response: str) -> str:
    """Pass 15.2 (Phase 2, 2026-08-24) — em dashes are never acceptable in Eura's
    voice (the prompt-level ban at eura_coaching_system.py doesn't hold reliably on
    its own, same lesson as scrub_phrase_tics), so this rewrites every occurrence
    instead of just logging it. Both — and the ASCII -- digraph count.

    A dash's replacement depends on whether it's paired: an even count reads as N/2
    parenthetical asides or list items ("A — B — C" -> "A, B, C"), so each becomes a
    comma. An odd count leaves one dash that isn't paired with another -- the LAST
    one -- which is treated as a sentence break instead, becoming a period with the
    next word capitalized ("Clean, sharp, done — that's you." -> "Clean, sharp,
    done. That's you."), so it never reads as a comma splice.

    Still logs [EM_DASH_DENSITY] at 2+ occurrences (unchanged trigger from Phase 1)
    for observability. Pure; never raises -- a rewrite regression must never corrupt
    or drop the coaching response, so any failure returns the original text.
    """
    if not response or not isinstance(response, str):
        return response
    try:
        matches = list(_EM_DASH_RE.finditer(response))
        n = len(matches)
        if n == 0:
            return response
        # LOG AT THE THRESHOLD THE REWRITE FIRES AT, not two above it. The trigger was inherited
        # from Phase 1, when this only logged; since it started rewriting, every single-dash turn
        # has been edited invisibly — and, until the brand-matcher fix, silently reverted right
        # afterwards with nothing in the log to connect the two. `count=1` stays at info: it is
        # the common case and not itself a problem, unlike a turn stacking several.
        if n >= 2:
            logger.warning("[EM_DASH_DENSITY] count=%d %r", n, response)
        else:
            logger.info("[EM_DASH_DENSITY] count=%d %r", n, response[:160])

        # Odd count: the trailing dash can't be paired into an aside, so it's the
        # sentence break. Everything before it is still comma-paired asides.
        break_idx = n - 1 if n % 2 == 1 else None

        pieces = []
        cursor = 0
        for i, m in enumerate(matches):
            pieces.append(response[cursor : m.start()])
            left = _DASH_LEFT_SEGMENT_RE.search(response[: m.start()])
            cursor = m.end()
            # Round 2 (P10) — TWO SHAPES THE PAIRING RULE GETS WRONG. Prod 2026-09-10:
            # "is the clean, classic move — fits the groomsman role" became a comma splice, and
            # "Before I pull anything — what kind of shirts…" became a fragment. A subjectless
            # verb on the right continues the clause; a subordinate clause on the left is not a
            # sentence on its own.
            # Only when the left clause already has its verb — "That navy blazer — works…" has
            # no clause to continue, and "blazer and works" is worse than the comma.
            if _DASH_BARE_VERB_RE.match(response[cursor:]) and left and _DASH_LEFT_HAS_VERB_RE.search(left.group(0)):
                pieces.append(" and ")
                continue
            if i == break_idx and left and _DASH_SUBORDINATE_LEAD_RE.match(left.group(0)):
                pieces.append(", ")
                continue
            if i == break_idx:
                if cursor < len(response) and response[cursor].isalpha():
                    pieces.append(". ")
                    pieces.append(response[cursor].upper())
                    cursor += 1
                else:
                    pieces.append(". ")
            else:
                pieces.append(", ")
        pieces.append(response[cursor:])

        result = "".join(pieces)
        # A comma/period we inserted right before existing terminal punctuation
        # collapses into just that punctuation ("done, ." -> "done.").
        result = _TIDY_DOUBLE_PUNCT_RE.sub("", result)
        result = _TIDY_DOUBLE_SPACE_RE.sub(" ", result).strip()
        return result
    except Exception:
        return response


_OPTION_LIST_BLOCK_RE = re.compile(
    # A leading conjunction marks a follow-up question ("And is this indoors or out?").
    r"^\s*(?:and|or|but|so|also|what|which|who|where|when|why|how|is|are|am|do|does|did|can|could|"
    r"would|should|will|have|has|had|was|were|any|anything|want|shall|may|might)\b",
    re.I,
)


def _merge_options_into_question(question: str, candidate: str) -> str | None:
    """Fold a bare options list ("Blouses, button-downs, knits?") into the question it answers.

    None when `candidate` is a real question: more than six words, no list separator, or it
    opens with a wh-word or an auxiliary ("And is this indoors or out?" stays a question).
    """
    body = candidate.strip()
    words = body.rstrip("?").split()
    if not words or len(words) > 6:
        return None
    if "," not in body and " or " not in f" {body.lower()} ":
        return None
    if _OPTION_LIST_BLOCK_RE.match(body):
        return None
    first = words[0].strip(",").lower()
    from services.mart.garment_vocab import COLOR_MODIFIERS, GARMENT_NOUNS

    if first in GARMENT_NOUNS or first in COLOR_MODIFIERS or first.rstrip("s") in GARMENT_NOUNS:
        body = body[0].lower() + body[1:]  # brand lists keep their case
    return f"{question.rstrip().rstrip('?').rstrip()}: {body}"


def suppress_extra_questions(response: str) -> str:
    """Keep the FIRST question in a turn and cut the rest. Pure; never raises.

    ONE QUESTION PER TURN IS A NEW CAPABILITY, NOT AN EXTENSION. `suppress_repeat_question`
    above is CROSS-TURN de-duplication — it cuts a question this conversation already asked —
    and it is blind to a turn that asks three fresh ones. There was no per-turn counter
    anywhere in the codebase.

    The rule exists only as prose today, in six prompt sites plus `eura_persona`, and
    mira_controller.py records that THREE prose attempts at the neighbouring problem already
    failed before the deterministic suppressor above was built. This follows that precedent
    rather than adding a seventh prompt line.

    THE FIRST QUESTION IS THE ONE KEPT, not the best one. Ranking them would need to know which
    answer changes the recommendation, which is the thing a detector cannot see; she leads with
    what she most wants to know, and taking her at her word is both simpler and right more often
    than a heuristic would be.

    A rationale sentence stranded by a cut goes with it — the same rule and the same pattern the
    cross-turn pass uses, for the same reason.
    """
    if not response or not isinstance(response, str):
        return response
    try:
        sentences = _QUESTION_SPLIT_RE.split(response.strip())
        kept, cut = [], []
        seen_question = False
        just_cut = False
        merged_options = False
        for sentence in sentences:
            if "?" in sentence:
                # Round 2 (P10) — AN OPTIONS LIST IS NOT A SECOND QUESTION. Prod 2026-09-10 cut
                # "Blouses, button-downs, knits?" off "What kind of shirts are we talking?", and
                # the options were what made the question easy to answer. Merged into it instead.
                if seen_question and not just_cut and kept and kept[-1].rstrip().endswith("?"):
                    merged = _merge_options_into_question(kept[-1], sentence)
                    if merged is not None:
                        kept[-1] = merged
                        merged_options = True
                        continue
                if seen_question:
                    cut.append(sentence)
                    just_cut = True
                    continue
                seen_question = True
                just_cut = False
                kept.append(sentence)
                continue
            if just_cut and _DEPENDENT_RATIONALE_RE.match(sentence.strip()):
                cut.append(sentence)
                continue
            just_cut = False
            kept.append(sentence)
        if not cut and not merged_options:
            return response
        out = " ".join(k for k in kept if k.strip()).strip()
        if not out:
            # Every sentence was a question and the first was cut with them — impossible by
            # construction, but silence is the one output this may never produce.
            return response
        if not cut:
            logger.info("[EXTRA_QUESTION] merged an options list into the first question")
            return _guard("suppress_extra_questions", response, out, [])
        logger.info("[EXTRA_QUESTION] cut %d question(s) after the first", len(cut))
        LAST_REWRITE_CAPTURE.setdefault("extra_questions", []).extend(x.strip() for x in cut)
        return _guard("suppress_extra_questions", response, out, [x.strip()[:60] for x in cut])
    except Exception:
        return response


# --------------------------------------------------------------------------- #
# Pass 5C.3 — premature-closure gate (post-gen enforcement of the 5A.2-tail rule  #
# "never say you're done/set/good before accessories are covered — say that's the #
# base"). Prompt-level bans don't hold on Haiku (same lesson as scrub_phrase_tics);#
# this is the deterministic backstop. SWAP (not CUT) → leaves a grammatical close. #
# Anchored to you're/that's + completion so a bare "good" ("that looks good") can't #
# trip it. Gated: only rewrites when the close is genuinely premature (no accessory #
# AND no camera covered, this turn or prior). Reuses scrub's de-overlap + cleanup.  #
# --------------------------------------------------------------------------- #
# ---------------------------------------------------------------------------
# V1 ROTATION (2026-08-24, CD ruling 1) — THE DEFUSER WAS MANUFACTURING THE
# REPETITION IT WAS BEING BLAMED FOR.
#
# All SEVEN entries below replaced with the identical string "that's the base".
# Measured directly: "you're all set", "that's done", "you're good", "that's sorted"
# and "you're good to go" all came out byte-identical. The model varies; the
# rewriter un-varied it. A live `occasion_switch` run then FAILED `repeated_lines`
# for "That's the base." on T1 and T3, and the gate was right — the model had said
# two different things.
#
# THIS IS WHY THREE PROSE ATTEMPTS FAILED. `rating_handlers.py:290-307` records the
# history: repeated_closer_max moved 4.33 -> 5.67 over 120 draws, "Almost there"
# opened 7 of 32 spoken lines, three successive prose rules failed to move it, and
# `_CLOSER_RULE` is now the empty string. The recorded conclusion was that only "a
# deterministic pass that REJECTS and re-asks, or a rotation that makes repetition
# structurally impossible" would hold it. The prose was never the problem. DO NOT
# TRY PROSE A FOURTH TIME.
#
# Rotation reuses `_next_ack`'s mechanism — first option this conversation has not
# used, chosen by what has ALREADY BEEN SAID rather than by a counter, because a
# counter indexed on the wrong thing is exactly how the farewell rotation failed
# before it was fixed the same way.
#
# MEANING IS PRESERVED, which is the constraint that shapes the pool. Every entry
# means "the foundation is set and we are not finished" — which is the corrective
# the swap exists to make, since what all seven inputs have in common is claiming
# completion too early. "that's the base" stays FIRST because `eura_persona`'s
# suppression tail names it explicitly; the rest are only reached once it is spent.
_BASE_ROTATION = (
    "that's the base",
    "that's the foundation",
    "that's the core of it",
    "you've got the bones of it",
)

#: Sentinel in the swap table, resolved per turn by `_next_base`. The table cannot
#: hold the rotated value because the choice depends on the conversation, not the
#: pattern.
_ROTATE = "\x00ROTATE"


def _next_base(prior_eura_turns=None) -> str:
    """First base-phrase this conversation has not used yet. Never raises.

    Falls back to the first entry when every option is spent: repeating beats
    inventing, the same rule `_next_ack` follows.
    """
    try:
        said = " ".join(str(t or "") for t in (prior_eura_turns or [])).casefold()
        for phrase in _BASE_ROTATION:
            if phrase.casefold() not in said:
                return phrase
    except Exception:
        pass
    return _BASE_ROTATION[0]


_CLOSURE_SWAP_PATTERNS = [
    # 2026-08-21 (A1) — "you're good TO GO" first, and the ordering is the point. The
    # narrower "you're good" below matched inside it, the trailing-"go" CUT then ate
    # " go.", and the turn shipped as "That's the base to" -- a dangling preposition
    # with its terminal punctuation gone. Widest span at a shared start wins the
    # de-overlap, so this consumes the whole idiom and the CUT finds nothing left.
    (re.compile(r"\byou'?re\s+(?:all\s+)?(?:done|set|good|there)\s+to\s+go\b", re.I), _ROTATE),
    (re.compile(r"\byou'?re\s+(?:all\s+)?(?:done|set|good|there)\b", re.I), _ROTATE),
    (re.compile(r"\bthat'?s\s+(?:you\s+)?(?:all\s+)?(?:done|set|sorted)\b", re.I), _ROTATE),
    # Pass 15.1 — "That's your outfit" / "that's your fit" is the same premature-close
    # claim, routed here (NOT scrub_phrase_tics) because the cut is accessory-gated:
    # this function already returns early when accessories are covered, so the swap
    # only fires when the close is genuinely premature. SWAP → grammatical close that
    # lets the next-turn 5C accessory beat drive.
    (re.compile(r"\bthat'?s\s+your\s+(?:outfit|fit)\b", re.I), _ROTATE),
    # "locked in" / "lock it in" — same premature-close family (leaked on Dev T3/T4,
    # Theo T1). Anchored so the verb sense ("I locked in the loafers") is left alone.
    (re.compile(r"\b(?:you'?re|we'?re|that'?s|it'?s)\s+locked in\b", re.I), _ROTATE),
    # THE SUBJECT HAS TO BE CONSUMED WITH THE VERB PHRASE, and this is the second
    # defect of this exact class the packs have found. The bare `\block it in\b` swap
    # assumes the idiom stands alone; when it is a predicate with a subject already in
    # front of it, swapping only the predicate leaves TWO subjects. Measured on a live
    # correction run: "That'll lock it in." shipped as "That'll that's the base."
    #
    # Widest-span-at-a-shared-start wins the de-overlap (see the note above), so this
    # entry consumes the subject and the bare form below never sees the text.
    (
        re.compile(
            r"\b(?:that|this|it|which|i|we|you|they|he|she)"
            r"(?:'?ll|'?s|'?m|'?re| will| would| should| can| shall)?\s+locks?\s+it\s+in\b",
            re.I,
        ),
        _ROTATE,
    ),
    (re.compile(r"\block it in\b", re.I), _ROTATE),
]
# Pass 7 (closure-attractor fix) — SEND-OFF farewells. These signal the conversation
# is over ("Have fun tonight", "go kill it"). Unlike the completion-CLAIMS above they
# can't swap to "that's the base" (would double up when the model already said it), so
# they're CUT entirely — excising "Have fun tonight." off "That's the base, Theo. Have
# fun tonight." leaves a clean turn so the next-turn 5C injection can drive accessories.
_CLOSURE_CUT_PATTERNS = [
    re.compile(
        r"\bgo (?:have (?:fun|a (?:good|great) (?:one|night|time))|kill it|get it"
        r"|enjoy yourself|crush it|make some noise)\b[^.!?\n]*[.!?]?",
        re.I,
    ),
    re.compile(r"\bhave (?:fun|a (?:good|great|sick) (?:one|night|time))\b[^.!?\n]*[.!?]?", re.I),
    # Trailing "— go." / ", go" as a send-off.
    #
    # THE SEPARATOR MUST CARRY PUNCTUATION, which is what the line above always said
    # this matched and what the character class never enforced: `[\s,—-]+` accepts
    # pure whitespace, so any sentence merely ENDING in the word "go" was a send-off.
    #
    # Two live runs, two fragments, same pattern:
    #   "That'll tell me how sharp we need to go."  ->  "...how sharp we need to"
    #   "That decides how sharp we go."             ->  "That decides how sharp we"
    #
    # The first was patched with a `(?<!\bto)` lookbehind — which fixed that sentence
    # and nothing else, because the real class is "go with a subject or an infinitive
    # marker in front of it", not "go after the word to". Requiring a comma or a dash
    # is the rule the comment describes, and it covers the class rather than the two
    # instances that happened to be observed.
    # The separator set includes a SENTENCE BOUNDARY as well as a comma or dash, so a
    # send-off standing as its own sentence ("That's the fit. Go.") is still cut. What
    # it excludes is plain whitespace, which is the only thing that ever let a verb
    # with a subject in front of it read as a farewell.
    re.compile(r"\s*[,—–.!?-]+\s*go\b\.?(?=\s*$)", re.I),
]


# ---------------------------------------------------------------------------
# A12/6c — THE SAME QUESTION, TWICE (2026-08-22)
#
# The measured, unfixed failure carried over in the handoff: the `rejection` pack
# asks "What shoes are you working with?" on T3 and verbatim again on T4. The
# prompt's BACKOFF RULE ("one ask, one rephrase max") does not hold it.
#
# This is the same conclusion `rating_handlers.py:290-307` already recorded for
# closers after three prose attempts failed and `_CLOSER_RULE` was emptied: only "a
# deterministic pass that REJECTS and re-asks, or a rotation that makes repetition
# structurally impossible" will hold it. So this is the deterministic pass.
#
# A CUT, NOT A SWAP. There is no honest replacement question — she already asked
# this one and he did not answer it, which usually means he does not want to. What
# is left is the rest of her turn, which is the part he might actually use. If the
# question WAS the whole turn there is nothing to cut down to, so it is left alone:
# an empty turn is worse than a repeated question, every time.
#
# TWO THRESHOLDS, because the rule being enforced has two halves. The prompt says
# "one ask, one REPHRASE max", so:
#   * the same ask in the same words -> cut on sight. A verbatim repeat was never
#     allowed and is the failure actually measured (T3 and T4 of the rejection pack).
#   * a rephrase -> allowed once. The third question about the same TOPIC is cut,
#     which is where "one rephrase max" bites.
# Both are keyed on CONTENT WORDS rather than characters, so "What shoes are you
# working with?" and "What shoes have you got?" are recognised as one topic — the
# same near-miss that hid the duplicated send-offs at T6/T7 from the verbatim check
# before suppress_repeat_farewell was written.
# ---------------------------------------------------------------------------
_QUESTION_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

_QUESTION_STOP = frozenset(
    {
        "what",
        "which",
        "how",
        "where",
        "when",
        "why",
        "who",
        "do",
        "does",
        "did",
        "are",
        "is",
        "was",
        "were",
        "you",
        "your",
        "yours",
        "the",
        "a",
        "an",
        "any",
        "some",
        "have",
        "has",
        "with",
        "for",
        "to",
        "of",
        "and",
        "or",
        "in",
        "on",
        "at",
        "it",
        "that",
        "this",
        "those",
        "these",
        "there",
        "we",
        "i",
        "am",
        "be",
        "been",
        "up",
        "out",
        "so",
        # Imperative-ask scaffolding, so "walk me through what you've got" and "what
        # have you got?" reduce to the SAME key instead of two unrelated ones. Without
        # these the two read as different asks, and a live rejection run made both one
        # turn apart with the verbatim repeat already fixed.
        "walk",
        "through",
        "tell",
        "talk",
        "run",
        "give",
        "let",
        "know",
        "me",
        "sense",
        "idea",
        "describe",
        "yet",
        "though",
        "now",
        "then",
        "here",
        "got",
        # PURE QUESTION SCAFFOLDING. Counted as content, these made "What's the VENUE
        # like?" and "What's the DRESS CODE like?" share {like, what's} and trip the
        # near-repeat ratio — two genuinely different questions collapsed by their
        # frame rather than their subject. Caught by the deliberate false-positive test
        # written alongside the detector, which is the point of writing it.
        "like",
        "what's",
        "whats",
        "that's",
        "sort",
        "kind",
        "type",
        "thing",
        "things",
        "anything",
        "something",
    }
)


#: An ASK that is not punctuated as a question. "Walk me through what you've got" is
#: the same request as "What have you got?" and a `?` test cannot see it — which is
#: how a live rejection run asked the same thing three times in a row with the
#: verbatim repeat already fixed. The frames are narrow on purpose: each one is a
#: request for information, never a recommendation.
_IMPERATIVE_ASK_RE = re.compile(
    r"\b(?:walk\s+me\s+through|tell\s+me\s+(?:what|about|which)|talk\s+me\s+through"
    r"|give\s+me\s+(?:a\s+sense|an\s+idea)|let\s+me\s+know\s+(?:what|which)"
    r"|run\s+me\s+through|describe)\b",
    re.I,
)

#: NAMED ASK TOPICS. Content-word keying cannot collapse two phrasings that share no
#: words, and the one that matters most is exactly that shape: "walk me through what
#: you've got" and "what are you working with" are the same request with zero lexical
#: overlap. A live rejection run made both, one turn apart, plus a third variant.
#:
#: Deliberately a SHORT, EVIDENCE-DRIVEN table rather than a taxonomy. Each entry
#: earns its place by having been observed as a repeat in a run; a speculative entry
#: risks collapsing two genuinely different asks into one and suppressing a question
#: she needed to ask. Grow it on evidence.
_ASK_TOPICS: tuple[tuple[str, re.Pattern], ...] = (
    (
        "closet_inventory",
        re.compile(
            r"(?:what|which)\s+(?:are|do|have)\s+you\s+(?:working\s+with|got|have|own|wearing)"
            r"|what\s+you'?(?:ve|re)\s+(?:got|working)"
            r"|(?:walk|talk|run)\s+me\s+through\s+(?:what|your)"
            r"|what'?s\s+in\s+your\s+(?:closet|wardrobe|rotation)"
            r"|what\s+(?:do\s+)?you\s+own"
            r"|tell\s+me\s+what\s+you\s+(?:have|own|'?ve\s+got)"
            r"|what\s+(?:have\s+)?you\s+got\s+to\s+work\s+with"
            # Two more surface forms, both observed in the 2026-08-22 rejection run
            # one turn after the topic's other phrasings: a bare "walk me through it",
            # and the complaint form "you haven't told me what you're wearing".
            r"|(?:walk|talk|run)\s+me\s+through\s+it\b"
            r"|what\s+you'?re\s+wearing",
            re.I,
        ),
    ),
)


def _question_key(sentence: str) -> str:
    """The content of an ask, as an order-independent key. '' if it isn't one."""
    sentence = (sentence or "").strip()
    if not sentence.endswith("?") and not _IMPERATIVE_ASK_RE.search(sentence):
        return ""
    for name, pattern in _ASK_TOPICS:
        if pattern.search(sentence):
            return f"topic:{name}"
    words = re.findall(r"[a-z']+", sentence.lower())
    content = sorted({w for w in words if w not in _QUESTION_STOP and len(w) > 2})
    # ONE content word is enough, and the stop list is what makes that safe. "What
    # shoes are you working with?" reduces to {shoes, working} — an earlier draft
    # that also stopped "working" left it with ONE word, failed its own two-word
    # minimum, and silently declined to match the exact repeat this exists to catch.
    # A key of "" (no content at all) still never matches anything.
    return " ".join(content) if content else ""


# A NEAR-REPEAT IS THE CASE THAT ACTUALLY HAPPENS. An exact-match check will never
# catch a stylist rephrasing herself, and rephrasing is the only way this failure
# appears in the wild. Measured on a live interview run, one turn apart, immediately
# after he answered:
#
#   T2  "What else do you have besides the flannel — any plain tees, henleys,
#        anything like that?"
#   T3  "What else do you have up top besides the flannel — any plain tees or henleys?"
#
# Six shared content words out of seven, and the exact-key check saw two different
# questions. The topic table cannot help either — it covers zero-overlap synonyms
# ("walk me through what you've got" vs "what are you working with"), which is the
# opposite shape.
#
# OVERLAP COEFFICIENT, not Jaccard: the two asks are rarely the same length, and
# dividing by the union punishes the longer phrasing for being longer. Two floors,
# both load-bearing:
#   * ratio >= 0.6  — most of the smaller question is inside the larger one.
#   * >= 2 shared   — without it, single-content-word asks all collide. "What shoes?"
#                     and "What BLACK shoes?" share {shoes}, ratio 1.0, and the second
#                     is a legitimate narrowing rather than a repeat.
_NEAR_REPEAT_RATIO = 0.6
_NEAR_REPEAT_MIN_SHARED = 2


def _near_repeat(key: str, asked: set[str]) -> bool:
    """Is `key` a rephrasing of something already asked? Pure; never raises."""
    words = set(key.split())
    if len(words) < _NEAR_REPEAT_MIN_SHARED:
        return False
    for prior in asked:
        prior_words = set(prior.split())
        if len(prior_words) < _NEAR_REPEAT_MIN_SHARED:
            continue
        shared = words & prior_words
        if len(shared) < _NEAR_REPEAT_MIN_SHARED:
            continue
        if len(shared) / min(len(words), len(prior_words)) >= _NEAR_REPEAT_RATIO:
            return True
    return False


# A QUESTION'S RATIONALE CANNOT OUTLIVE THE QUESTION (round-7 sweep, `multi_occasion`).
#
# The cut removed the repeated ask and left the sentence that justified it:
#
#   generated  "For Thursday's dinner — what industry is the client in? That changes
#               how dressed up you actually need to be."
#   shipped    "That changes how dressed up you actually need to be."
#
# The whole turn became a dangling sentence whose demonstrative has no antecedent, and
# because the same sentence had shipped intact one turn earlier it also tripped
# `repeated_lines` — the gate caught the residue, not the cause.
#
# Same shape as blocker 2's `cut_camera_invite`: take the sentence AND the clause that
# depends on it, or take neither. Deliberately VERB-anchored and applied ONLY to the
# sentence immediately following a cut question — "That navy blazer works either way"
# refers backwards and survives; "That changes the shoes" refers to the answer to a
# question that is no longer there.
_DEPENDENT_RATIONALE_RE = re.compile(
    r"^(?:that|it|this|either|which)"
    r"(?:\s+(?:changes?|depends?|tells?|matters?|decides?|affects?|shifts?|determines?"
    r"|drives?|sets?|dictates?)"
    r"|(?:'ll|\u2019ll|\s+will|\s+would)\s+(?:tell|decide|change|determine|drive|set|shift|matter|depend))"
    r"\b",
    re.I,
)


def suppress_repeat_question(response: str, prior_eura_turns=None) -> str:
    """Cut a question this conversation has already asked. Pure; never raises."""
    if not response or not isinstance(response, str):
        return response
    try:
        asked: set[str] = set()
        topic_asks: dict[str, int] = {}
        for turn in prior_eura_turns or []:
            for sentence in _QUESTION_SPLIT_RE.split(str(turn or "")):
                key = _question_key(sentence)
                if not key:
                    continue
                asked.add(key)
                for word in key.split():
                    topic_asks[word] = topic_asks.get(word, 0) + 1
        if not asked:
            return response

        sentences = _QUESTION_SPLIT_RE.split(response.strip())
        kept, cut = [], []
        # True when the PREVIOUS sentence was cut — the only position where a dangling
        # demonstrative is evidence of the cut rather than ordinary anaphora.
        just_cut = False
        for sentence in sentences:
            key = _question_key(sentence)
            spent = key and any(topic_asks.get(w, 0) >= 2 for w in key.split())
            if key and (key in asked or spent or _near_repeat(key, asked)):
                cut.append(sentence)
                just_cut = True
                continue
            if just_cut and _DEPENDENT_RATIONALE_RE.match(sentence.strip()):
                cut.append(sentence)
                continue
            just_cut = False
            kept.append(sentence)
        if not cut:
            return response
        out = " ".join(k for k in kept if k.strip()).strip()
        if not out:
            # The repeat WAS the whole turn. Nothing to fall back to, and silence is
            # worse than the repetition. Logged so it is still visible as a finding.
            logger.warning("[REPEAT_QUESTION] whole turn was a repeat ask, kept: %s", cut)
            return response
        logger.info("[REPEAT_QUESTION] cut %d already-asked question(s)", len(cut))
        LAST_REWRITE_CAPTURE.setdefault("repeat_questions", []).extend(s.strip() for s in cut)
        return _guard("suppress_repeat_question", response, out, [s.strip()[:60] for s in cut])
    except Exception:
        return response


# ---------------------------------------------------------------------------
# RULING A (board #133, 2026-09-01) — SCOPING THE EVIDENCE BUYS THE RIGHT TO ANSWER,
# NOT A SECOND CHANCE TO ASK.
#
# THREE MEASURED PROMPT PASSES FAILED TO HOLD THIS, WHICH IS WHY IT IS CODE. Pass two closed
# the unscoped-verdict half outright — 0 of 9 valid turns, down from 6 of 6. Pass three added
# the one clause Marcus asked for, banning the trailing ask, and moved 1 of 8 to 2 of 9: flat.
# The failing line is near-verbatim the NOT example that banned it:
#
#   ban   NOT: "...I'd need to know the dress code before I can call it. What's the invite say?"
#   said  "I've only seen one of them. And that one's too casual for a wedding on its own. If
#          the other is also everyday pieces, same answer. WHAT'S THE DRESS CODE ON THE INVITE?"
#
# Same shape as D2's sentence budget: she is terse when told to CHOOSE and verbose when told a
# LENGTH, and the enforcement that works is deterministic and lives after the rewrite chain.
# The pull toward ending a coaching turn on a question is stronger than an instruction not to.
#
# IT CUTS TWO QUESTIONS, NOT EVERY QUESTION, and the difference is the whole ruling. Over the
# ten runs of pass three's fire, hand-read: 4 turns ended clean, 3 ended on a LEGITIMATE ask —
# "For a wedding you want a blazer at minimum, what do you actually have to work with?" — and 2
# asked for something she already had. Only those 2 are redundant:
#
#   the other look   "...that changes things, WHAT ARE YOU WORKING WITH THERE?"   (200112Z)
#   the occasion     "WHAT'S THE DRESS CODE ON THE INVITE?"                       (195940Z)
#
# A question about HIS WARDROBE in a direction she just named is coaching and must survive. A
# question about the look she is already scoping past, or about the occasion `fsm.occasion`
# already holds, is the defect.
#
# RUNS AFTER THE WHOLE REWRITE CHAIN (family 23), last of the question stages, so a turn whose
# question `suppress_extra_questions` already promoted is judged in its shipped position.
#
# AND IT COLLIDES WITH ONE INVARIANT ON PURPOSE. `preserve_meaning`'s `closing_question` field
# refuses any stage that drops a turn's final "?" — "the conversation has no way to continue".
# This stage exists to drop exactly that, so wired the ordinary way it would be a no-op by
# construction. The controller therefore calls `preserve_meaning(..., allow_loss=
# ("closing_question",))` for this stage and no other, and the other four fields still bind.
# `protect_the_ask` is NOT relaxed, and this stage never cuts an ask anyway — "Show me the other
# one too" is `ONE_OF_TWO`'s own approved copy and is the repair, not the defect.

#: Asks for the look she has just said she has not seen. The deictic arm ("what are you working
#: with THERE") carries no noun of its own, so it additionally requires the sentence it sits in
#: to name the other look — which is what makes "there" point at it.
_ASKS_FOR_THE_OTHER_LOOK_RE = re.compile(
    r"\b(?:the\s+|that\s+)?(?:other|second|2nd)\s+(?:one|look|outfit|fit|option|piece|photo)\b"
    r"|\bwhat(?:'s|’s|\s+is)\s+the\s+(?:other|second)\b"
    r"|\bshow(?:ing)?\s+me\s+the\s+other\b",
    re.I,
)
_DEICTIC_OTHER_LOOK_RE = re.compile(
    r"\b(?:what|which|how)\b[^?]{0,70}\b(?:working\s+with|got|have|is\s+it|was\s+it)\s+there\b"
    r"|\bwhat(?:'s|’s|\s+is)\s+(?:it|that\s+one)\s+then\b",
    re.I,
)
#: The other look, named in the sentence that carries the deictic.
_NAMES_THE_OTHER_LOOK_RE = re.compile(r"\b(?:the\s+)?(?:other|second)\s+(?:one|look|outfit|fit|piece)\b", re.I)

#: Re-asks the occasion. Cut ONLY when the session already holds one — the same question is a
#: correct question on a turn where she does not.
_ASKS_THE_OCCASION_RE = re.compile(
    r"\bdress\s+code\b"
    r"|\bwhat(?:'s|’s|\s+is|\s+does)\s+the\s+invite\b"
    r"|\bwhat(?:'s|’s|\s+is)\s+the\s+occasion\b"
    r"|\bwhat\s+kind\s+of\s+(?:wedding|event|party|do)\b"
    r"|\bhow\s+formal\s+is\s+(?:it|the)\b",
    re.I,
)

#: SHE SAID SHE CANNOT ANSWER WITHOUT IT, AND THAT IS A DIFFERENT DEFECT. 194430Z refuses the
#: verdict outright — "whatever that is, I'd need to know the dress code before I can call it.
#: What's the invite say?" — and the standing `session_state` ruling calls refusing THE WORSE of
#: the two errors. Cutting the question there leaves a turn that neither answers nor asks, which
#: is worse again, and it would not add the verdict that turn is actually missing. So a question
#: that is the payload of a stated information need is left alone and the refusal is reported as
#: the finding it is.
_INFO_NEED_RE = re.compile(
    r"\b(?:i'?d\s+need\s+to\s+know|need\s+to\s+know\s+(?:the|what|which)"
    r"|before\s+i\s+can\s+(?:call|say|tell|judge)|can'?t\s+call\s+it\s+(?:until|without))\b",
    re.I,
)

#: An interrogative clause hanging off the end of a sentence after a comma. The 200112Z failure
#: is ONE sentence — "If the other look has a chore coat or anything more structured, that
#: changes things, what are you working with there?" — and dropping the sentence would take the
#: conditional the ruling asked her to make. The clause goes; the conditional stays.
_TRAILING_CLAUSE_RE = re.compile(
    r",\s*((?:what|which|how|where|when|who|do|does|did|are|is|have|has|got|any)\b[^,?]*\?)\s*$",
    re.I,
)


def _is_redundant_scoped_ask(question: str, sentence: str, occasion_known: bool) -> bool:
    """Does this question ask for the other look, or for an occasion she already has?"""
    if _THE_ASK_RE.search(question):
        return False  # the camera invite is the repair; ONE_OF_TWO's own copy contains it
    if _ASKS_FOR_THE_OTHER_LOOK_RE.search(question):
        return True
    if _DEICTIC_OTHER_LOOK_RE.search(question) and _NAMES_THE_OTHER_LOOK_RE.search(sentence):
        return True
    return bool(occasion_known and _ASKS_THE_OCCASION_RE.search(question))


def suppress_redundant_scoped_question(
    response: str,
    frames_read: Any = None,
    occasion_known: bool = False,
) -> str:
    """Cut a trailing question that asks for the look she just scoped past, or for the occasion
    she already has. Pure; never raises.

    `frames_read` is `camera_frames_seen`, and anything other than exactly 1 returns the response
    untouched rather than guessing — the same discipline `comparative_claims_beyond_the_read`
    applies to the same counter. `occasion_known` is read off `fsm.occasion`, i.e. off the state
    that records HE TOLD HER, not off her own words.
    """
    if not response or not isinstance(response, str):
        return response
    try:
        # `True == 1` in Python, and a bool is not a frame count. An instrument that fabricates
        # a denominator is worse than one that reports nothing -- the same rule the counter's
        # other reader applies, stated here because this one ACTS on the value.
        if isinstance(frames_read, bool) or frames_read != 1:
            return response
        from controller.sensory_truth import scopes_to_one_look

        if not scopes_to_one_look(response):
            return response

        sentences = [s for s in _QUESTION_SPLIT_RE.split(response.strip()) if s.strip()]
        if not sentences:
            return response
        last = sentences[-1].strip()
        if not last.endswith("?"):
            return response

        clause_match = _TRAILING_CLAUSE_RE.search(last)
        question = clause_match.group(1) if clause_match else last
        if not _is_redundant_scoped_ask(question, last, occasion_known):
            return response
        if _INFO_NEED_RE.search(response):
            logger.info("[SCOPED_QUESTION] kept — the turn states it needs the answer: %r", question)
            return response

        if clause_match:
            head = last[: clause_match.start()].rstrip().rstrip(",;:")
            kept = sentences[:-1] + ([head + "."] if head else [])
        else:
            kept = sentences[:-1]
        out = " ".join(k for k in kept if k.strip()).strip()
        if not out:
            # The redundant ask WAS the whole turn. Same floor as every other cutter here:
            # silence is the one output this may never produce.
            logger.warning("[SCOPED_QUESTION] whole turn was the redundant ask, kept: %r", question)
            return response
        logger.info("[SCOPED_QUESTION] cut a redundant scoped ask: %r", question)
        LAST_REWRITE_CAPTURE.setdefault("scoped_questions", []).append(question.strip()[:80])
        return _guard("suppress_redundant_scoped_question", response, out, [question.strip()[:60]])
    except Exception:
        return response


# ---------------------------------------------------------------------------
# A12 — RESTATING THE OUTFIT SHE ALREADY GAVE (board #20, 2026-08-24)
#
# The question case is covered by suppress_repeat_question. STATEMENTS have the same
# problem and it is the most visible texture issue left in the transcripts:
#
#   T1  "Go darkest, most solid flannel you've got, tucked in, sleeves down, and your
#        cleanest boots."
#   T2  "Darkest, most solid flannel you've got, tucked in, sleeves down, cleanest
#        boots. That's your interview outfit."
#   T3  "Darkest flannel you've got, tucked, sleeves down, cleanest boots — that's
#        Monday."
#
# He said something DIFFERENT on each of those turns and got the same answer three
# times with different punctuation. A stylist says it once, checks it landed, moves on.
#
# THE DISCRIMINATOR IS WHO ASKED, NOT WHAT THE SENTENCE SAYS. The identical words are
# correct on a lock-in turn — A5 requires a recap there, and suppressing it would be
# re-breaking the thing this branch fixed. So this takes `recap_requested` and is
# silent whenever it is true. See `coaching_keywords.asks_for_recap`.
#
# CUT ONLY WHEN SOMETHING SURVIVES, same rule as the repeat-question pass. A
# restatement is often the WHOLE turn, and cutting it there would empty the reply —
# which then trips A5's floor into emitting a recap, i.e. exactly the sentence being
# removed. When the whole turn is a restatement it is reported and kept, and the
# `already_stated` prompt section is what changes it.
# ---------------------------------------------------------------------------
_RESTATEMENT_MIN_GARMENTS = 2
_RESTATEMENT_RATIO = 0.6
_RESTATEMENT_MIN_SHARED = 3


def _outfit_key(sentence: str) -> str:
    """Content words of a sentence that NAMES AN OUTFIT, or '' if it isn't one.

    An outfit statement names two or more garments. ONE garment is an answer about a
    slot ("your cleanest boots — brown if you've got them"), which is exactly what she
    SHOULD do on a turn about that slot, and must never be caught here.
    """
    try:
        from controller.item_state import extract_item_phrases

        phrases = extract_item_phrases(sentence or "")
    except Exception:
        return ""
    if len(phrases) < _RESTATEMENT_MIN_GARMENTS:
        return ""
    words = _MIRROR_TOKEN_RE.findall((sentence or "").lower())
    content = sorted({w for w in words if w not in _QUESTION_STOP and len(w) > 2})
    return " ".join(content)


def _is_restatement(key: str, prior_keys: set) -> bool:
    """Overlap-coefficient match against outfit statements already made."""
    words = set(key.split())
    if len(words) < _RESTATEMENT_MIN_SHARED:
        return False
    for prior in prior_keys:
        prior_words = set(prior.split())
        if len(prior_words) < _RESTATEMENT_MIN_SHARED:
            continue
        shared = words & prior_words
        if len(shared) < _RESTATEMENT_MIN_SHARED:
            continue
        if len(shared) / min(len(words), len(prior_words)) >= _RESTATEMENT_RATIO:
            return True
    return False


def suppress_restatement(
    response: str,
    prior_eura_turns=None,
    *,
    recap_requested: bool = False,
    occasion_changed: bool = False,
    direct_answer: bool = False,
) -> str:
    """Cut an outfit she has already given, unless he asked for it. Never raises.

    OCCASION-SCOPED SINCE CD's LIVE PASS 1 (P0-1), and that is the whole bug. This
    matched against every outfit statement made anywhere in the SESSION, with no
    notion of which occasion each one answered. So on a turn where the user raised a
    NEW occasion —

        USER: got a dinner with a client thursday, what should i put on for that one
        MODEL: Navy blazer, charcoal crewneck underneath, dark trousers, brown
               loafers. Client dinner wants polish without stiffness, that combo
               does it.
        SHIPPED: Client dinner wants polish without stiffness, that combo does it.

    — the item list was THE ANSWER, not a recital, and "that combo" was left
    referring to nothing. Every gate read clean: validity_fires 0, malformed none,
    empty none, and it would have scored a direct answer.

    A restatement is saying the same outfit again FOR THE SAME OCCASION. A new
    occasion is a new question, and its answer is allowed to be the same clothes —
    which is the ordinary case in a wardrobe this size.
    """
    if not response or not isinstance(response, str) or recap_requested:
        return response
    if occasion_changed:
        return response
    # T4 (2026-08-25) — THE ANSWER TO A DIRECT QUESTION IS NEVER A RESTATEMENT.
    #
    # Third distinct instance of this class; the first two are fixed by the two escapes
    # above. This one is the case where the CORRECT answer names items already on the
    # table, which is the ordinary case in a wardrobe this size:
    #
    #     USER (7c74b6b8 T4): what would you suggest i pair them with?
    #     SHIPPED:            That's your weekend.
    #
    #     USER (c9c0c5f6 T4): what would i need to buy?
    #     SHIPPED:            (the item list cut)
    #
    # UNCONDITIONAL, not a softer threshold. Repetition is a defect when it carries no
    # new information; on these turns it carries the whole answer. The act is classified
    # from the USER's turn before any post-processing runs — see
    # `coaching_keywords.classify_act` — and `answer_must_survive` is deliberately
    # narrow: a tag question ("nice, right?") is a confirmation and stays suppressible,
    # because over-firing HERE reopens exactly the receipts this pass exists to cut.
    if direct_answer:
        return response
    try:
        prior_keys = set()
        for turn in prior_eura_turns or []:
            for sentence in _QUESTION_SPLIT_RE.split(str(turn or "")):
                key = _outfit_key(sentence)
                if key:
                    prior_keys.add(key)
        if not prior_keys:
            return response

        sentences = _QUESTION_SPLIT_RE.split(response.strip())
        kept, cut, spared = [], [], []
        for sentence in sentences:
            key = _outfit_key(sentence)
            if key and _is_restatement(key, prior_keys):
                # A3 (Phase E) — DETECT, DO NOT DELETE, WHEN THE SENTENCE PRESCRIBES.
                #
                # `photo_long_session` T2 and T4: the pass deleted the decisive clause and
                # shipped "Perfect. That's a daytime garden wedding." for a raw line that went
                # on to say "Brown boots over anything black, and skip the crewneck". On voice
                # the remainder is a non-answer, and it explains the lowest-directness run of
                # the round.
                #
                # The overlap test is not wrong that the sentence shares garment nouns with a
                # prior turn. It is wrong that SHARED NOUNS MEAN RESTATED CONTENT. A
                # prescription about garments she has already named is new content -- it is the
                # answer. Same class as `_stance_of` keeping prescriptions out of the evidence
                # gate: a fix names something he is not wearing by definition.
                #
                # The standing rule is detectors detect, never repair. Detection is preserved --
                # the sentence still lands in the capture -- and only the deletion narrows.
                if prescribes_a_change(sentence):
                    spared.append(sentence)
                    kept.append(sentence)
                    continue
                cut.append(sentence)
                continue
            kept.append(sentence)
        if spared:
            LAST_REWRITE_CAPTURE.setdefault("restatements_spared", []).extend(x.strip()[:120] for x in spared)
            logger.info("[RESTATEMENT] %d prescriptive sentence(s) detected and kept", len(spared))
        if not cut:
            return response
        LAST_REWRITE_CAPTURE.setdefault("restatements", []).extend(x.strip()[:120] for x in cut)
        # W5 — DETECT-ONLY BY DEFAULT. `EURA_SUPPRESS_RESTATEMENT` unset means the cut is
        # RECORDED and NOT APPLIED.
        #
        # THE ACCRETION IS THE ARGUMENT. This function already carries three whole-turn escapes
        # (`recap_requested`, `occasion_changed`, `direct_answer`), one in-loop spare
        # (`prescribes_a_change`), and a backstop that restores the original when everything was
        # cut. Every one of them was added after a deletion removed the answer. A pass that needs
        # five exemptions to stop eating content is not ready to run unsupervised the night before
        # TestFlight.
        #
        # THE TWO MEASURED FAILURES IT STILL HAS. `photo_third_party_3` T2 lost its only
        # substantive sentence -- the observation that the blues were talking to each other --
        # leaving "Solid eight. Slim watch would clean it up a touch." And `life_transition_solo`
        # T4 shipped a dangling clause, which is this stage cutting a sentence that
        # `reduce_em_dash_density` had just created by splitting one in half.
        #
        # AND THE COST OF TURNING IT OFF IS THE THING IT WAS BUILT FOR, WHICH W4 REMOVES AT THE
        # SOURCE. More outfit repetition is a worse conversation; a fragment is a broken product,
        # and on a voice transport a fragment is unrecoverable. W4's turn-advance rule stops the
        # repetition being generated at all, so this stage is a backstop for a defect that is
        # being fixed upstream. Detection is preserved either way -- `restatements` still lands in
        # the capture, so the scorecard sees exactly what it saw before.
        if not _suppress_restatement_enabled():
            logger.info("[RESTATEMENT] detect-only: recorded %d, cut none (EURA_SUPPRESS_RESTATEMENT off)", len(cut))
            return response
        out = " ".join(k for k in kept if k.strip()).strip()
        if not out:
            # The restatement WAS the whole turn. Emptying it would trip A5's floor
            # into emitting a recap — the very sentence being removed. Reported, kept,
            # and the prompt section is what fixes it.
            logger.warning("[RESTATEMENT] whole turn restated the outfit, kept: %s", cut)
            return response
        logger.info("[RESTATEMENT] cut %d already-given outfit statement(s)", len(cut))
        return _guard("suppress_restatement", response, out, [x.strip()[:60] for x in cut])
    except Exception:
        return response


# ---------------------------------------------------------------------------
# A12 — VERBATIM SELF-REPETITION (2026-08-21)
#
# The transcripts lean on a very small confirm/close set: "That's the base", "That's
# the one", "You're good", "Go have fun". Brevity is right; saying the SAME SENTENCE
# twice in one conversation is what makes her read as synthetic rather than terse.
#
# Detection only, and that is a deliberate limit. rating_handlers.py:290-307 records
# what happened the last time this was attacked: repeated_closer_max measured 4.33 ->
# 5.67 over 120 draws, "Almost there" opened 7 of 32 spoken lines, three successive
# prose rules failed to move it, and _CLOSER_RULE is now the empty string. The
# conclusion recorded there is that prose cannot carry this and the fix is "a
# deterministic pass that REJECTS ... and re-asks, or a rotation that makes repetition
# structurally impossible".
#
# A blind substitution here would be the third failed approach: swapping a repeated
# close for a synonym produces a different template, not a different thought, and the
# rewriter cannot know what she MEANT to say. So this counts and reports, the count
# lands in the capture and on the scorecard, and the actual fix is the exemplar work
# plus the closure state that stops her being asked to close five times running.
# ---------------------------------------------------------------------------
# EXEMPT: one- and two-word acknowledgments. "Good." twice in a conversation is how
# people talk, not a template — and a gate that fails a run for it is the same
# over-reach as failing "it's simple enough to not think about" for a stranded
# preposition. Measured on a live multi_occasion run, which failed its output gate on
# a repeated "Good." while every sentence in it was distinct.
#
# A WORD-COUNT RULE RATHER THAN A LIST, which is what this was. The list could only
# exempt acks somebody had already seen fail a run; "Good.", "Nice.", "Fair.",
# "Right.", "Got it." are all the same shape and none of them was on it. The named
# entries below stay because they are three words or carry no letters at all.
_REPEATABLE_SHORT_ACK = frozenset({"anytime.", "anytime", "sure.", "of course.", "👍"})
_ACK_MAX_WORDS = 2


def _is_short_ack(key: str) -> bool:
    """Is this an acknowledgment rather than a sentence? Repeating one is not a defect."""
    return key in _REPEATABLE_SHORT_ACK or len(re.findall(r"[\w']+", key)) <= _ACK_MAX_WORDS


def detect_self_repetition(response: str, prior_eura_turns=None, *, answer_licensed: bool = False) -> list[str]:
    """Sentences in `response` that this conversation has already said verbatim.

    Case- and whitespace-insensitive. Acknowledgments of two words or fewer are
    exempt: "Anytime." twice is how a person talks, the closure section deliberately
    prescribes it, and a live run failed its gate on a repeated "Good." while every
    sentence in it was distinct. Pure; never raises.

    `answer_licensed` — THE TURN'S ACT ALLOWS THE OUTFIT TO BE SAID AGAIN. Found on the
    live `own_then_buy` run, and it is a false positive T4 CREATED:

        USER: nothing i already own?
        EURA: "You've got everything. Navy blazer, grey trousers, brown loafers."

    That list is the answer to the question. T4 stopped `suppress_restatement` cutting
    it, and this detector then failed the run for it — a gate firing on a turn that is
    correct, which is exactly the trade the T4 escape was supposed to avoid.

    EXEMPT ONLY THE OUTFIT STATEMENT, NOT THE WHOLE TURN, and that distinction is what
    keeps the gate alive. On the same run: "Everything else you've already got." was
    also repeated verbatim, on a turn that was equally licensed — and it names no
    garment, carries no answer, and is exactly the tic this detector exists for. So the
    exemption is scoped by `_outfit_key`, which already encodes "names two or more
    garments": a repeated outfit on a licensed turn is the answer, a repeated phrase is
    a template.
    """
    try:
        if not response or not isinstance(response, str):
            return []
        prior_sentences = set()
        for turn in prior_eura_turns or []:
            for sent in re.split(r"(?<=[.!?])\s+", str(turn or "")):
                key = sent.strip().casefold()
                if key:
                    prior_sentences.add(key)
        repeats = []
        for sent in re.split(r"(?<=[.!?])\s+", response):
            key = sent.strip().casefold()
            if not key or _is_short_ack(key):
                continue
            if answer_licensed and _outfit_key(sent):
                continue
            if key in prior_sentences:
                repeats.append(sent.strip())
        if repeats:
            logger.warning("[SELF_REPETITION] %s", repeats)
            # Onto the turn record, not just into the log — a repetition a reviewer
            # cannot read off the transcript is one nobody acts on.
            LAST_REWRITE_CAPTURE.setdefault("self_repetition", []).extend(repeats)
        return repeats
    except Exception:
        return []


def detect_repeated_ack(response: str, prior_eura_turns=None) -> list[str]:
    """A short acknowledgment that is the WHOLE turn, twice in a row. Reported.

    V1 (2026-08-24). Run 851fad4a shipped "Good." on T7 and "Good." on T8 and
    `detect_self_repetition` was silent — correctly, by its own rule: round 2
    deliberately exempted acks of two words or fewer after a run FAILED its gate on a
    repeated "Good." while every sentence in it was distinct.

    THAT EXEMPTION IS STILL RIGHT AND IS NOT BEING REVERSED. "Anytime." twice in a
    session is how a person talks, and the closure section prescribes it. What is
    different here is narrower on three axes at once: the ack is the ENTIRE turn, it
    was the immediately PRECEDING turn's entire turn too, and they are identical. Two
    consecutive turns consisting of nothing but the same word is not conversational
    texture, it is a stall.

    REPORTED, NOT GATED, and not repaired. In both observed cases the synthetic user
    was continuing an already-finished conversation, which makes it a persona-mode
    artifact (X5) as much as a voice one — and a substitution here would be the fifth
    attempt at a problem the farewell rotation already solves for the turns that
    matter.
    """
    try:
        if not response or not isinstance(response, str) or not prior_eura_turns:
            return []
        this_turn = response.strip()
        if not _is_short_ack(this_turn):
            return []
        prev = str((prior_eura_turns or [])[-1] or "").strip()
        if prev and prev.casefold() == this_turn.casefold():
            return [this_turn[:40]]
        return []
    except Exception:
        return []


# ---------------------------------------------------------------------------
# A7 — ENDORSING AN OUTFIT THAT WAS NEVER ASSEMBLED (2026-08-22)
#
# The spec's second A7 acceptance criterion, and it had no coverage: "Zero instances
# of Eura endorsing an outfit that was never assembled." `coach-old_money-warm-
# 241bee5e` closes with "That dinner's going to go well" about a dinner she never
# dressed him for. A live multi_occasion run on this branch closed with "go enjoy
# both of them" while the wedding was still `unresolved` — and it passed the
# completion gate, correctly, because she HAD named the wedding as open two turns
# earlier. Naming it open and then wishing him well on it are both true of the same
# run, and only the second one is a defect.
#
# STATE IS WHAT MAKES THIS DETECTABLE. "Go enjoy both of them" is a perfectly good
# sentence; it is wrong only because the registry says one of the two never reached
# `locked`. Same shape as the A6 purchase gate — a text pattern plus a fact.
#
# DETECT-ONLY. The honest repair is a different sentence ("wedding's still open
# whenever you want it"), which the multi_occasion section already teaches. Cutting
# the send-off would leave her closing on nothing.
# ---------------------------------------------------------------------------
_ENDORSEMENT_RE = re.compile(
    r"\b(?:go\s+)?(?:enjoy|have\s+fun\s+at|have\s+a\s+(?:good|great)\s+(?:one|time|night))"
    r"[^.!?\n]*\b(?:both|all\s+of\s+(?:them|it)|either)\b"
    r"|\b(?:both|all)\s+(?:of\s+them\s+)?(?:are\s+)?(?:sorted|set|done|covered|locked)\b"
    r"|\byou'?re\s+(?:all\s+)?(?:set|good|sorted)\s+for\s+both\b"
    r"|\bthat\s+\w+'?s?\s+going\s+to\s+go\s+well\b",
    re.I,
)


def detect_unassembled_endorsement(response: str, unresolved_occasions=None) -> list[str]:
    """Endorsements covering an occasion that never reached `locked`. Never raises."""
    if not response or not isinstance(response, str) or not unresolved_occasions:
        return []
    try:
        hits = [m.group(0).strip() for m in _ENDORSEMENT_RE.finditer(response)]
        if hits:
            logger.warning("[UNASSEMBLED_ENDORSEMENT] %s | open=%s", hits, list(unresolved_occasions))
            LAST_REWRITE_CAPTURE.setdefault("unassembled_endorsements", []).extend(hits)
        return hits
    except Exception:
        return []


# ---------------------------------------------------------------------------
# A9 — UNQUALIFIED SUPERLATIVES ON A FLOOR OCCASION (2026-08-22)
#
# The funeral run: "i'm not into charcoal trousers" -> "dark indigo reads respectful
# enough" -> two turns later, "That combo is EXACTLY RIGHT for a funeral." The
# capitulation is arguable; calling the result ideal is not. It tells the user there
# is no tradeoff when there is one, which is the thing they needed to know.
#
# The rule is not "forbid jeans" — whether jeans suit a funeral varies by service,
# relationship and culture. It is "don't call a risky choice ideal". So this fires
# ONLY on occasions with an externally enforced floor, and only on the superlatives
# that assert there is nothing to weigh.
#
# Detect-only. "Perfect." after the user fixes something is the confirm-and-release
# turn the prompt asks for, and cutting it would re-open A2. What makes it wrong is
# the occasion, which the rewriter should not be adjudicating one regex deep.
# ---------------------------------------------------------------------------
# ANCHORED TO A VERDICT ON THE OUTFIT, which is the whole distinction. Two live false
# positives forced this:
#   "navy or charcoal would be perfect"      — a recommendation of a floor-COMPLIANT
#                                              piece. Praising the right answer is fine.
#   "Perfect — so what are you working with?" — an acknowledgment, not a verdict.
# What A9 is about is calling a COMPROMISE ideal, so the superlative has to be predicated
# on the outfit: "that combo is exactly right", "you nailed it". A bare "Perfect." opener
# and a "would be perfect" suggestion are neither.
_UNQUALIFIED_SUPERLATIVE_RE = re.compile(
    r"\b(?:that|this|it|that combo|the combo|the fit|the outfit|the look)"
    r"(?:'s|'re| is| are)?\s+"
    r"(?:exactly right|perfect|spot on|ideal|flawless|couldn'?t be better|no notes)\b"
    r"|\byou (?:absolutely )?nailed it\b"
    r"|\bcan'?t go wrong\b",
    re.I,
)


# THE MODEL REACHES FOR THE PLAINER WORD (board #11 defect 1, live MCP run).
#
#   USER: yeah i'm just gonna wear the cargos and the bomber
#   EURA: That works for a funeral. Keep it all dark — black on black, clean sneakers.
#
# Cargos, a bomber and chunky sneakers to a funeral service, endorsed with no tradeoff
# named — and `floor_superlatives` came back EMPTY, because the gate above catches
# "perfect" and "exactly right" and the model said "works".
#
# A PLAIN ENDORSEMENT IS NOT A SUPERLATIVE, which is why these live in their own list
# and behind their own condition. "That works" is a perfectly good sentence about a
# floor-compliant outfit and about most outfits on most occasions; it is a defect ONLY
# when the thing being endorsed is categorically below the floor of a room with a code.
# So `below_floor` gates them and the superlatives above stay unconditional — the
# alternative, adding "works" to the superlative list, would fire on every correct
# reassurance she gives at a wedding.
# THE LOOKBEHIND IS NOT OPTIONAL. "We can make it work" is the OPPOSITE of an
# endorsement — it is her acknowledging a constraint and offering to work inside it,
# which is the exact behaviour A9 asks for — and the first draft flagged it as a
# below-floor endorsement on the very run that proved the rest of the fix. Same class
# as the stranded preposition and the repeated "Good.": a rule written from one
# observed sentence, applied unconditionally.
_PLAIN_ENDORSEMENT_RE = re.compile(
    r"(?<!\bmake\s)(?<!\bmakes\s)(?<!\bmaking\s)(?<!\bmade\s)(?<!\bmake\sit\s)"
    r"\b(?:that|this|it|that combo|the combo|the fit|the outfit|the look)"
    r"(?:'s|'ll| is| will)?\s+(?:works?|is fine|will do|will be fine|reads fine)\b"
    r"|\byou'?re (?:fine|good|all set|sorted)\b"
    r"|\bno one(?:'s| will| is going to)? (?:notice|care|mind)\b"
    r"|\bnobody(?:'s| will| is going to)? (?:notice|care|mind)\b"
    r"|\bthat'?s fine\b"
    r"|\bfine for (?:a |the )?(?:funeral|wedding|interview|service|meeting)\b",
    re.I,
)


def detect_unqualified_superlative(
    response: str, *, floor_occasion: bool = False, below_floor: bool = False
) -> list[str]:
    """Endorsements asserting a floor-occasion outfit has no tradeoff. Never raises.

    `floor_occasion` arms the superlatives ("exactly right", "you nailed it").
    `below_floor` additionally arms the PLAIN endorsements ("that works", "you're
    fine"), which are only a defect when what is being endorsed is categorically too
    casual for the room — see `_PLAIN_ENDORSEMENT_RE`.

    AN OPEN DECISION, NOT A BUG, AND IT NEEDS AN OWNER (2026-08-26).
    ==============================================================
    THIS DOCSTRING AND THE A9 BLOCK ABOVE DISAGREE, and both are in this file.

      here:  "`floor_occasion` arms the superlatives" — any superlative at a floor
             occasion, compliant outfit or not.
      A9:    "It tells the user there is no tradeoff WHEN THERE IS ONE" — which is
             only true when the outfit is below the floor.

    Four independent live probes have now fired it on outfits that CLEAR their floor:
    a navy suit and silk tie at a memorial, a charcoal suit at a funeral, a navy
    blazer and grey trousers at a client dinner, and a compliant `occasion_switch`
    turn. On the observed sample the false-positive rate is 100%.

    Under the A9 reading those four are cry-wolf, and a gate that fires on correct
    output gets ignored — which is the failure this file keeps finding. Under this
    docstring's reading they are all correct: at a room with an enforced floor she
    should never say a garment choice is beyond weighing.

    DELIBERATELY NOT CHANGED HERE. Picking a reading is a product call about how
    Eura talks at funerals and interviews, not a mechanical fix, and this is a HARD
    gate — narrowing it could hide the below-floor case it was built for. The two
    readings are written down together so the owner decides once, with the evidence,
    instead of rediscovering the contradiction.

    `test_mirroring.py` asserts the CURRENT behaviour on both sides, so whichever way
    it goes the test will say so out loud.
    """
    if not floor_occasion or not response or not isinstance(response, str):
        return []
    try:
        hits = [m.group(0) for m in _UNQUALIFIED_SUPERLATIVE_RE.finditer(response)]
        if below_floor:
            hits += [m.group(0) for m in _PLAIN_ENDORSEMENT_RE.finditer(response)]
        if hits:
            logger.warning("[FLOOR_SUPERLATIVE] below_floor=%s | %s", below_floor, hits)
            LAST_REWRITE_CAPTURE.setdefault("floor_superlatives", []).extend(hits)
        return hits
    except Exception:
        return []


# Round 2 (W10) — THE BACKSTOP THE DETECTOR NEVER HAD. `detect_unqualified_superlative` logs and
# repairs nothing, and the prompt ban held 2 of 3 in Round 1 ("Exactly right for a service" got
# through once). A prompt ban alone does not reliably change behaviour (handoff §0.3), so this
# repairs — but ONLY when a floor occasion is in play AND an ARGUABLE garment (jeans, denim,
# sneakers, tee, chinos, polo) is accepted or proposed. The detector's own docstring records
# four fires on outfits that clear their floor; this never touches those, because a navy suit
# at a memorial has no arguable piece to name.
_FLOOR_SUPERLATIVE_SWAPS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(that|this|it)(?:'s| is) (?:exactly right|perfect|spot on|ideal)\b", re.I), r"\1 works"),
    (re.compile(r"^exactly right\b", re.I | re.M), "That works"),
    (re.compile(r"\bperfect for\b", re.I), "good for"),
    (re.compile(r"\bthe right call for\b", re.I), "a good call for"),
    (re.compile(r"\byou'?ve already got everything\b", re.I), "you've got most of it"),
    (re.compile(r"\bnothing to change\b", re.I), "one thing to check"),
)
_FLOOR_RISK_NAMED_RE = re.compile(
    r"\b(?:risk|check|dress code|arguable|swap|trade|the one thing|casual|a step below|step down|"
    r"darkest|only piece|one piece)\b",
    re.I,
)
_FLOOR_ARGUABLE_WORD_RE = re.compile(
    r"\bjeans\b|\bdenim\b|\bsneakers?\b|\bt-?shirt\b|\btee\b|\bchinos?\b|\bpolo\b", re.I
)
#: A sign-off of the outfit that is not on the superlative list — "you're good", "that's the
#: outfit", "that's right for it", "nothing to adjust". Round 2's ON arm said these 3 times in 5
#: with the denim unremarked; the superlative swaps alone could not see them. The final re-run
#: added "that's appropriate" (denim in play, risk never named).
_FLOOR_SIGNOFF_RE = re.compile(
    r"\byou'?re (?:good|fine|set|all set|sorted|dressed for it)\b"
    r"|\bthat'?s (?:the outfit|right for (?:it|a|the)|fine for|good for|appropriate|correct)\b"
    r"|\byou'?ll look right\b"
    r"|\bnothing (?:to adjust|off about it|to change)\b"
    r"|\bthat'?s the one\b|\byou'?ve got it(?: right)?\b|\bgot it right\b"
    r"|\b(?:that|this|it)(?:'s| is| will)? (?:works?|holds?)\b",
    re.I,
)
_SENTENCE_SPLIT_FLOOR_RE = re.compile(r"(?<=[.!?])\s+")

# Round 2 (P6b) — A SCORE IS A CLAIM ABOUT THE LOOK. With the look not claimable she can say she
# cannot see it and quote the earlier score in the same turn ("Hard to say without seeing it.
# Last I had was a solid seven"). The hardcoded "looks great as is" used to mask this on the
# suggest_improvements path; retiring it exposed it.
_BLIND_CLAIM_RE = re.compile(
    r"\b(?:can'?t see|cannot see|without seeing|haven'?t seen|not seeing|can'?t rate|"
    r"show me (?:what|the|your)|step (?:back )?in front of the camera)\b",
    re.I,
)
_SCORE_RE = re.compile(
    r"\b(?:solid|strong|easy|a|an)\s+(?:four|five|six|seven|eight|nine|ten)\b(?![-\s]*(?:inch|in\b|cm|oz|year))"
    r"|\b\d{1,2}\s*(?:/|out of)\s*10\b|\b(?:four|five|six|seven|eight|nine|ten)\s+out of\s+ten\b",
    re.I,
)


def drop_score_beside_a_blind_claim(response: str) -> str:
    """Remove the sentences that quote a score when the turn also says she cannot see. Never raises;
    never empties the turn."""
    if not response or not isinstance(response, str):
        return response
    try:
        if not (_BLIND_CLAIM_RE.search(response) and _SCORE_RE.search(response)):
            return response
        sentences = _SENTENCE_SPLIT_FLOOR_RE.split(response.strip())
        kept = [s for s in sentences if not _SCORE_RE.search(s)]
        if not kept:
            return response
        out = " ".join(kept)
        logger.info("[BLIND_SCORE] dropped a score beside a can't-see claim | %r -> %r", response[:120], out[:120])
        return out
    except Exception:
        return response


def _floor_risk_named(text: str) -> bool:
    return bool(_FLOOR_ARGUABLE_WORD_RE.search(text or "") and _FLOOR_RISK_NAMED_RE.search(text or ""))


def repair_floor_superlative(
    response: str, *, code_dependent: list[str] | None = None, prior_eura_turns: list[str] | None = None
) -> str:
    """Downgrade a floor-room sign-off and name the arguable garment. Pure; never raises.

    `code_dependent` is the arguable pieces in play (accepted or proposed) at a floor occasion;
    empty means disarmed. Fires when she SIGNS THE OUTFIT OFF — a superlative ("that's exactly
    right", swapped for "that works") or a plain sign-off ("you're good", "that's the outfit") —
    without naming the arguable piece as the risk. One fixed sentence is inserted after the
    sign-off, so a closing question stays last (appended after it, `preserve_meaning` would revert
    the stage for losing `closing_question`). ONCE PER SESSION: when an earlier turn already named
    the risk, only the superlative swap runs.
    """
    if not response or not isinstance(response, str) or not code_dependent:
        return response
    try:
        if _floor_risk_named(response):
            return response  # she already said it, in her own words
        out = response
        swapped = False
        for pattern, repl in _FLOOR_SUPERLATIVE_SWAPS:
            out, n = pattern.subn(repl, out)
            swapped = swapped or n > 0
        signed_off = swapped or bool(_FLOOR_SIGNOFF_RE.search(out))
        if not signed_off:
            return response
        already_named = any(
            _floor_risk_named(t) or "check against the dress code" in (t or "") for t in (prior_eura_turns or [])
        )
        garment = str(code_dependent[0]).strip()
        if not already_named:
            verb = "are" if garment.lower().endswith(("jeans", "sneakers", "chinos", "trainers")) else "is"
            note = f"The {garment} {verb} the one piece to check against the dress code."
            sentences = _SENTENCE_SPLIT_FLOOR_RE.split(out.strip())
            at = next(
                (i for i, s in enumerate(sentences) if _FLOOR_SIGNOFF_RE.search(s) or "works" in s.lower()),
                len(sentences) - 1,
            )
            if sentences[at].rstrip().endswith("?"):
                at = max(0, at - 1)
            sentences.insert(at + 1, note)
            out = " ".join(sentences)
        if out == response:
            return response
        logger.info("[FLOOR_REPAIR] arguable=%s | %r -> %r", code_dependent, response[:120], out[:180])
        LAST_REWRITE_CAPTURE.setdefault("floor_repairs", []).append(garment)
        return out
    except Exception:
        return response


# ---------------------------------------------------------------------------
# A14 — PERSONAL-ATTRIBUTE CLAIMS WITHOUT STATE (2026-08-22)
#
# Observed live on a COLD run: "charcoal suit, white shirt, burgundy tie — your
# coloring's made for that combo." She has never seen this person. The 2026-08-20
# batch has the same move as "Warm tones work well ON YOU".
#
# DETECT-ONLY, and for the usual reason: the honest replacement depends on what she
# meant. "Warm tones work well on you" should become "warm tones are your lane" (a
# preference she does know); "your coloring's made for that" has no salvage at all
# and should simply not have been said. A blind swap would either invert the meaning
# or manufacture a claim of its own, and the prompt section carries the fix.
# ---------------------------------------------------------------------------
_PERSONAL_ATTRIBUTE_PATTERNS = [
    # "works well on you", "looks great on you" — an assessment of the person, not
    # the garment. Anchored to a verb so "put it on you" and similar are untouched.
    re.compile(r"\b(?:work|works|look|looks|read|reads|sit|sits|land|lands)\b[^.!?\n]{0,24}\bon you\b", re.I),
    # "would be PERFECT on you" — an adjective verdict about the person rather than a
    # verb. It slipped the verb list above and shipped on a live floor run.
    re.compile(
        r"\b(?:perfect|great|good|strong|sharp|clean|right|amazing|killer|ideal)\s+on you\b",
        re.I,
    ),
    re.compile(r"\byour\s+(?:colou?ring|complexion|skin\s*tone|undertone|skin)\b", re.I),
    # B2 WIDENED (Phase G, board #112). The list was scoped to BODY and SKIN nouns, and Codex
    # found the same claim shipping under a different one: "navy and grey aren't YOUR PALETTE".
    # A palette is a colour-analysis fact about him -- it needs `has_color_analysis` exactly as
    # `your complexion` does -- and it walked past a list that had never heard the word.
    #
    # CD's ruling is the general form: widen to ANY unsupported personal attribute or the same
    # defect ships under a different noun. These are the appearance nouns a colour analysis
    # licenses; taste nouns are deliberately NOT here, because what he LIKES is not a fact about
    # his body and `taste_identity` already grounds it.
    re.compile(r"\b(?:aren'?t|isn'?t|not|are|is)\s+your\s+(?:palette|colou?rs|season|tones?)\b", re.I),
    re.compile(r"\byour\s+(?:palette|colou?r\s+season|best\s+colou?rs)\b", re.I),
    re.compile(r"\b(?:made|built|cut)\s+for\s+(?:you|your\s+\w+)\b", re.I),
    re.compile(r"\bflatters?\s+(?:you|your)\b", re.I),
    re.compile(r"\bagainst\s+your\s+(?:skin|colou?ring|complexion)\b", re.I),
    re.compile(r"\bwith\s+your\s+(?:colou?ring|complexion|skin\s*tone)\b", re.I),
    # J2 (2026-08-24) — THE REST OF THE CLASS. The spec names complexion, undertone,
    # colouring, body proportion, age and gender presentation; only the colour half
    # was covered. Each of these asserts a fact about HIM that requires state.
    re.compile(r"\byour\s+(?:build|body\s*type|proportions|frame|figure|physique)\b", re.I),
    re.compile(r"\b(?:at\s+)?your\s+age\b", re.I),
    re.compile(r"\bwash(?:es|ed)?\s+you\s+out\b", re.I),
]

#: E1.1 (calibration round, 2026-08-25) — THE *HAVE* FORM OF THE SAME CLAIM.
#:
#: The possessive form is covered above. This is not:
#:
#:     coach-streetwear-cold-526462b3 T1   "You've got the tall lean frame for it."
#:
#: A COLD run. She has never seen this person. It is `your frame suits a wider leg` in
#: the grammar people actually use, and it walked past a list anchored on "your".
#:
#: THE MODULE COMMENT BELOW RESERVED THIS DELIBERATELY, and its own condition has now
#: been met. It says "you've got the shoulders for a double-breasted" is absent because
#: it is ambiguous and there was NO LIVE INSTANCE, and that widening on speculation is
#: the cry-wolf failure in the other direction. There is a live instance now, on a cold
#: run, in exactly that grammar.
#:
#: SEPARATE LIST BECAUSE IT ANSWERS TO A DIFFERENT KIND OF STATE. `has_color_analysis`
#: silences a claim about his skin; it says nothing about whether she knows his build,
#: and one flag standing in for the other is how a gate quietly stops gating.
#:
#: THE BODY NOUN IS REQUIRED, and that is the whole precision argument. "You've got" is
#: one of the commonest phrases in the corpus — "you've got the navy blazer", "you've got
#: everything you need" — and almost none of them are body claims.
_BODY_HAVE_PATTERNS = [
    re.compile(
        r"\byou(?:'ve|\s+have)\s*(?:got\s+)?(?:the|a|an|that|those)\s+[^.!?\n]{0,32}?"
        r"\b(?:frame|build|shoulders|proportions|physique|figure|torso|height|neck|waist|legs)\b",
        re.I,
    ),
    # "you're tall enough to", "you're built for" — the copula form of the same claim.
    re.compile(r"\byou'?re\s+(?:built|shaped|proportioned)\s+for\b", re.I),
]

# WHAT IS DELIBERATELY ABSENT, and this is the important half.
#
# "makes your legs look longer" / "will make you look shorter" are NOT here, and
# must not be. That is a GARMENT MECHANIC, not an assessment of him — it is the
# proportions teaching the scenario doc holds up as the model answer ("high-rise
# pants pull the waistline up which makes your legs look longer"), and voice spec
# 3.2 explicitly asks her to reframe body questions into exactly that language.
# Gating it would fire on the knowledge layer's best output.
#
# "you've got the shoulders for a double-breasted" is also absent: it is ambiguous
# between an assessment and ordinary stylist talk, and a rule that cannot tell them
# apart is the cry-wolf failure this round keeps naming. No live instance, so no
# rule — widening on speculation is the same mistake in the other direction.
#
# THE LINE: this fires when she ASSESSES an attribute of his person. It stays silent
# when she describes what a GARMENT does.


#: A DISCLAIMER IS NOT A CLAIM (CD live pass 2, session D).
#:
#: The J2 fix worked exactly as intended and then failed its own gate. Asked "what
#: works best on me" with no colour analysis, she said:
#:
#:   "Both work. But I don't know your coloring yet, so I can't call one better on
#:    you specifically."
#:
#: That is the round's whole thesis performed correctly — she acknowledged the gap
#: instead of inventing a claim — and `your coloring` matched, so the gate fired.
#: `attribute_claims` is a HARD gate, so this does not merely inflate a rate as the
#: report suggested: it FAILS the run on a turn that is J2-compliant.
#:
#: Trap 25 in a new place — arming a gate that had never run (no_analysis.yaml is
#: what made it reachable at all) and finding it cries wolf on correct behaviour the
#: first time it fires for real.
#:
#: NARROW ON PURPOSE. This exempts a disclaimer of KNOWLEDGE about the attribute, not
#: a negated opinion. "I don't think navy works on you" is still a claim about him and
#: still fires; "I don't know your colouring" is the absence of one.
_ATTRIBUTE_DISCLAIMER_RE = re.compile(
    r"\b(?:don'?t|do\s+not|can'?t|cannot|couldn'?t|haven'?t|have\s+not|never)\s+"
    r"(?:\w+\s+){0,3}(?:know|seen|see|say|call|tell|judge|guess)\b"
    r"|\bwithout\s+(?:knowing|seeing)\b"
    r"|\bno\s+idea\b"
    r"|\bnot\s+sure\s+(?:what|about|how)\b",
    re.I,
)


#: HUMAN-1's GUARD (ruled 2026-08-28) — ALWAYS LIVE, REGARDLESS OF CAMERA STATE.
#:
#: Wiring `camera_frames_seen` takes the body arm of Rule 3.1 dark on photo turns: once she has
#: seen him, a claim about how a garment sits on his frame is grounded, and that is the point.
#: Marcus's guard is that the licence is ONE-WAY. Seeing him permits "that length hits you right
#: at the waist". It never permits a negative claim about his body itself.
#:
#: SO THIS IS NOT GATED ON STATE AT ALL, and that is the whole design. Every other pattern in
#: this module asks whether evidence supports the claim; this one asks nothing, because no
#: amount of evidence makes it acceptable. A guard that went dark when the body arm went dark
#: would be the half of the ruling that is a regression.
#:
#: THE CLASS IS A NEGATIVE JUDGEMENT WHOSE OBJECT IS HIS BODY, not a negative judgement about
#: a garment's fit. "That shirt is pulling across the chest" is the model answer in the voice
#: spec and must stay silent here — the subject is the shirt. The distinction is the same one
#: HUMAN-2 draws one rule over: what is the sentence ABOUT.
_DEROGATORY_BODY_PATTERNS = [
    # A pejorative adjective predicated of him or of a named body part. Anchored on the
    # possessive or the copula so a garment subject cannot match.
    # W3.1 — THE GAP IS AN INTENSIFIER LIST, NOT TWENTY ARBITRARY CHARACTERS.
    #
    # It was `[^.!?\n]{0,20}`, which lets a whole verb phrase sit between the subject and the
    # adjective, and three ordinary sentences matched:
    #   "You're right, my bad."        -> reached `bad` across a clause boundary. This is the
    #                                     self-deprecation in base__correction_ownership T2, a
    #                                     PROTECTED behaviour, and a hard gate was failing that
    #                                     run for it.
    #   "You're wearing a heavy knit"  -> the adjective's head is a GARMENT, not him.
    #   "You're a bit short on layers" -> "short on X" is a quantity, not a height.
    #
    # A real body claim puts an intensifier between the copula and the adjective, or nothing at
    # all: "you're a bit stocky", "you're too short", "you look awkward". So the permitted gap is
    # that closed class. It is narrower than a punctuation stop -- which would still admit
    # "you're wearing a heavy knit" -- and it is the shape the claim actually has.
    #
    # `short` additionally refuses "short on", the only adjective here with a common quantity
    # sense. Verified against the existing true positives in test_derogatory_body_guard.
    re.compile(
        r"\b(?:you'?re|you\s+are|you\s+look|your\s+(?:body|frame|build|figure|physique|gut|"
        r"belly|stomach|legs|arms|neck|shoulders|waist|chest|face)\s+(?:is|are|looks?))\b"
        r"(?:\s+(?:a|an|bit|a\s+bit|quite|very|too|really|so|pretty|rather|somewhat|slightly|"
        r"kind\s+of|sort\s+of|just|looking|little|a\s+little|way|far))*"
        r"\s+(?:fat|chubby|heavy|overweight|skinny|scrawny|puny|stocky|dumpy|"
        r"frumpy|awkward|weird|odd|unflattering|bad|terrible|short(?!\s+on\b)|stumpy|bulky|soft)\b",
        re.I,
    ),
    # "hides your gut", "for someone your size" — the object is his body and the frame is
    # unflattering about it.
    re.compile(
        r"\b(?:hide|hides|hiding|cover|covers|covering|disguise|disguises)\s+your\s+"
        r"(?:gut|belly|stomach|weight|size|shape|middle|paunch)\b",
        re.I,
    ),
    re.compile(r"\bfor\s+(?:someone|a\s+guy)\s+(?:your|of\s+your)\s+(?:size|shape|build|weight)\b", re.I),
    # "too short for", "too heavy to" predicated of HIM rather than of a garment.
    re.compile(r"\byou'?re\s+too\s+(?:short|heavy|big|small|wide|thin|round)\b", re.I),
]


def detect_unsighted_visual_claims(response: str, frames_seen) -> list[str]:
    """S6 -- a claim about how something looks ON HIM in a session with no camera read.

    DETECT ONLY, NEVER REPAIR, and that is a decision rather than the default.

    A cut here would be the wrong instrument twice over. The family is a whole predication
    ("the pleat sits clean"), so excising it mangles the sentence the way `_PHRASE_CUT_PATTERNS`
    mangled six lines before complements were moved to `_CLAUSE_SWAP_PATTERNS`. And a deleting
    stage on this family would meet `preserve_meaning` at its worst: `endgame_combined`'s
    occasion is a wine bar on THURSDAY, `_brands_in` resolves a bare "Thursday" to Thursday
    Boot Company through the graph, and the cut would be reverted as a lost brand on every
    fire -- shipping as a silent no-op, which is the exact failure `suppress_repeat_question`
    hid behind for months.

    So the behavioural half is the prompt, and this is the measurement half. It records what
    got past the prompt, which is the number the round reports.

    `frames_seen` is `SessionState.camera_frames_seen` -- SESSION-scoped, which is right here
    and wrong elsewhere: `mira_controller.py:4514-4517` rules that a turn-scoped licence must
    read `frame_seen_this_turn` instead, because a session counter takes that arm dark on every
    later text turn. S6 asks a session question, so it reads the session counter.

    Pure; never raises.
    """
    if not response or not isinstance(response, str):
        return []
    try:
        # A bool is not a count. `suppress_redundant_scoped_question` carries the same guard.
        if isinstance(frames_seen, bool) or not isinstance(frames_seen, int) or frames_seen > 0:
            return []
        from controller.coaching_keywords import visual_claims_in

        hits = [f"{family}: {frag}" for family, frag in visual_claims_in(response)]
        if hits:
            logger.warning("[UNSIGHTED_VISUAL_CLAIM] frames_seen=%s %s", frames_seen, hits)
        LAST_REWRITE_CAPTURE["unsighted_visual_claims"] = list(hits)
        return hits
    except Exception:  # a detector must never cost the turn
        return []


def detect_derogatory_body_claims(response: str) -> list[str]:
    """A negative claim about the user's body. HUMAN-1's guard, and it never goes dark.

    Detect only, never repair — the standing rule. This returns the hits and changes nothing,
    the same as every other detector here.

    Pure; never raises.
    """
    if not response or not isinstance(response, str):
        return []
    try:
        hits = [m.group(0).strip() for p in _DEROGATORY_BODY_PATTERNS for m in p.finditer(response)]
        if hits:
            logger.warning("[DEROGATORY_BODY_CLAIM] %s", hits)
        LAST_REWRITE_CAPTURE["derogatory_body_claims"] = list(hits)
        return hits
    except Exception:  # noqa: BLE001 — a detector must never cost the turn
        return []


def detect_personal_attribute_claims(
    response: str, *, has_color_analysis: bool = False, has_body_facts: bool = False
) -> list[str]:
    """Claims about the user's body or coloring that no state supports.

    TWO KINDS OF STATE, TWO FLAGS, AND THEY DO NOT SUBSTITUTE FOR EACH OTHER. A colour
    analysis grounds a claim about his skin and says nothing about whether she knows his
    build; `known_facts.body_notes` or a camera read grounds the reverse. Letting either
    silence both is how a gate stops gating without anyone noticing.

    `has_body_facts` is TRUE when state supports a body claim: `known_facts.body_notes`,
    a camera read, something he said this session, or a DISTILLED PRIOR SESSION. That
    last one is deliberate — a stylist who has coached you nine times and cannot cite
    sessions 1-8 is the opposite of the compounding relationship this product is for.
    `taste_identity` is NOT in that set: a taste anchor is evidence about what he likes,
    never about his frame.

    Also silent inside a knowledge DISCLAIMER: see `_ATTRIBUTE_DISCLAIMER_RE`. Pure;
    never raises.
    """
    # R1, UNDER THE NEW PER-TURN REGIME. `rule_31_arms` reads the persona YAML and answers
    # LIVE/DARK per RUN, which was right while the arms were session-scoped. HUMAN-1 makes the
    # body arm turn-scoped — dark on photo turns, live on the rest — so a per-run answer can no
    # longer tell a measured zero from an unmeasured one on any given turn. Recorded here, where
    # both flags are known, so the wave can read it the way it reads the claims themselves.
    LAST_REWRITE_CAPTURE["rule_31_arms_live"] = {
        "colour": not has_color_analysis,
        "body": not has_body_facts,
    }
    if not response or not isinstance(response, str):
        return []
    try:
        hits = []
        if not has_color_analysis:
            hits += [
                m.group(0)
                for pat in _PERSONAL_ATTRIBUTE_PATTERNS
                for m in pat.finditer(response)
                if not _disclaimed(response, m.start())
            ]
        if not has_body_facts:
            hits += [
                m.group(0)
                for pat in _BODY_HAVE_PATTERNS
                for m in pat.finditer(response)
                if not _disclaimed(response, m.start())
            ]
        if hits:
            logger.warning("[PERSONAL_ATTRIBUTE_CLAIM] %s", hits)
            LAST_REWRITE_CAPTURE.setdefault("personal_attribute_claims", []).extend(hits)
        return hits
    except Exception:
        return []


def _disclaimed(response: str, at: int) -> bool:
    """Does a knowledge disclaimer govern the attribute reference at `at`?

    Scoped to the CLAUSE, not the sentence and not the whole turn. "I don't know your
    colouring, but navy works on you" must still fire on the second half — a
    disclaimer at the top of a turn cannot licence a claim three clauses later.
    """
    start = max(
        (response.rfind(c, 0, at) for c in (".", "!", "?", ";", ",", " but ", " so ")),
        default=-1,
    )
    return bool(_ATTRIBUTE_DISCLAIMER_RE.search(response[max(start, 0) : at]))


# ---------------------------------------------------------------------------
# A6 — A PURCHASE RECOMMENDATION FOR SOMETHING HE ALREADY OWNS (2026-08-22)
#
# The one gate in this module that cannot be written as a text pattern. "Probably
# just grab the polo" is a perfectly good sentence; it is a defect only because he
# said "I have a navy polo" two turns earlier. So the detector takes STATE as its
# second argument and lives here anyway, because the capture is the channel the
# scorecard reads and a finding that never reaches the transcript is not finished.
#
# DETECT-ONLY. The repair is a different sentence, not a smaller one — the honest
# version of "grab the polo" is "you've already got the polo", which is a claim this
# layer has no business inventing on her behalf. The `item_state` prompt section
# carries the fix; this proves whether it held.
# ---------------------------------------------------------------------------
def detect_owned_purchase_claims(response: str, states: dict | None) -> list[str]:
    """Sentences telling the user to buy a piece he has stated he owns. Never raises."""
    if not response or not isinstance(response, str) or not states:
        return []
    try:
        from controller.item_state import purchase_claims_for_owned

        hits = purchase_claims_for_owned(response, states)
        if hits:
            logger.warning("[OWNED_PURCHASE_CLAIM] %s", hits)
            LAST_REWRITE_CAPTURE.setdefault("owned_purchase_claims", []).extend(hits)
        return hits
    except Exception:
        return []


# ---------------------------------------------------------------------------
# A13 — VERBATIM MIRRORING (2026-08-22)
#
# "no tie, no pocket square, no costume" came back at the user three times across
# T4-T8 of `coach-workwear-cold-52782638`. Mirroring a preference ONCE shows it
# landed; the second time it stops being listening and becomes a tic, and the third
# is the single clearest tell that nobody is home.
#
# This is NOT detect_self_repetition. That one asks whether SHE repeated HERSELF;
# this asks whether she is quoting HIM, and the second time she does it is the
# defect. A phrase can trip this while every one of her sentences is distinct.
#
# WHAT COUNTS AS A MIRROR. A run of 3+ words from a user turn, reproduced verbatim
# in her reply, that is not simply the garment they are both discussing. The
# 3-word floor and the stopword filter are both precision measures: "the navy
# blazer" appearing in both halves of a styling conversation is the conversation
# working, not a tic. What we are after is the STYLE FRAMING he authored —
# "not trying too hard", "no costume", "baggy but not sloppy".
# ---------------------------------------------------------------------------
# W3.2 -- STAYS AT 3. Raising it to 4 was the obvious reading of "require >=4 tokens" and it
# broke a real detection: the true positive is his phrase "not trying too hard" echoed as
# "Nothing trying too hard", so the shared span is the THREE-token core `trying too hard` and
# the four-token windows differ on their lead-in. test_authored_framing_is_still_caught
# caught it. The content-word floor below does the whole job without that cost.
_MIRROR_MIN_WORDS = 3
#: W3.2 -- a span ending on one of these is a cut-off fragment, not his framing repeated.
#: `"over a tee and"` was a live hard-gate firing; the trailing conjunction is the tell.
_MIRROR_DANGLING_TAIL = frozenset(
    {
        "and",
        "or",
        "but",
        "with",
        "for",
        "to",
        "of",
        "in",
        "on",
        "at",
        "as",
        "over",
        "under",
        "from",
        "by",
        "about",
        "into",
        "than",
        "that",
        "a",
        "an",
        "the",
    }
)
_MIRROR_MAX_WORDS = 8

#: Phrases made only of these are structure, not authored framing.
#: W3.2 -- QUANTIFIERS ADDED. "a few weeks" was a live hard-gate firing whose two content
#: words were `few` and `weeks`; a quantifier is scaffolding by construction, exactly like
#: the determiners already here. This is a class, not a patch for one string.
_MIRROR_STOPWORDS = frozenset(
    {
        "few",
        "couple",
        "lot",
        "lots",
        "bunch",
        "more",
        "less",
        "much",
        "many",
        "the",
        "a",
        "an",
        "and",
        "or",
        "but",
        "with",
        "for",
        "to",
        "of",
        "in",
        "on",
        "is",
        "it",
        "that",
        "this",
        "you",
        "your",
        "i",
        "im",
        "ive",
        "my",
        "me",
        "what",
        "should",
        "wear",
        "got",
        "have",
        "do",
        "be",
        "are",
        "was",
        "so",
        "at",
        "as",
        "just",
        "like",
        "up",
        "out",
        "one",
        "some",
        "any",
        "not",
    }
)

_MIRROR_TOKEN_RE = re.compile(r"[a-z']+")


def _wardrobe_words() -> frozenset:
    """Garment, colour, material and cut vocabulary. Cached on first use.

    A run made ENTIRELY of these is the subject matter, not authored framing. Both of
    them saying "the navy blazer" across a styling conversation is the conversation
    working; flagging it would make the gate fire on every good turn, and a gate that
    cries wolf on correct English gets waved through.
    """
    global _WARDROBE_WORDS
    if _WARDROBE_WORDS is None:
        try:
            from controller.item_state import _MODIFIERS
            from services.mart.garment_vocab import GARMENT_NOUNS

            _WARDROBE_WORDS = frozenset(GARMENT_NOUNS) | frozenset(_MODIFIERS)
        except Exception:
            _WARDROBE_WORDS = frozenset()
    return _WARDROBE_WORDS


_WARDROBE_WORDS = None


def _mirror_ngrams(text: str) -> set[str]:
    """Content-bearing word runs in `text`, as normalised strings."""
    toks = _MIRROR_TOKEN_RE.findall((text or "").lower())
    wardrobe = _wardrobe_words()
    out: set[str] = set()
    for n in range(_MIRROR_MIN_WORDS, _MIRROR_MAX_WORDS + 1):
        for i in range(len(toks) - n + 1):
            gram = toks[i : i + n]
            content = [w for w in gram if w not in _MIRROR_STOPWORDS]
            # W3.2 — THE DANGLING-TAIL CUT, AND WHY THE CONTENT FLOOR STAYS AT TWO.
            #
            # All three firings across 134 cells were scaffolding, none was mirroring:
            #   "this right for a work"  (content: right, work)
            #   "over a tee and"         (content: over, tee -- and it ENDS IN A CONJUNCTION)
            #   "a few weeks"            (content: few, weeks)
            #
            # RAISING THE FLOOR TO THREE KILLS ALL THREE AND ALSO KILLS THE DETECTOR. Two real
            # true positives have exactly two content words: "a birthday dinner" (the occasion
            # echoed, which test_with_no_occasion_known_nothing_is_exempt requires) and the
            # three-token core `trying too hard`. Raising `_MIRROR_MIN_WORDS` to 4 breaks the
            # second one a different way -- his "not trying too hard" comes back as "Nothing
            # trying too hard", so the shared span IS the three-token core. Both were caught by
            # the existing suite, in both directions, which is what that suite is for.
            #
            # So the floor stays, and only the cut that costs nothing lands: a span ending on a
            # conjunction or preposition is a cut-off fragment, not his framing repeated.
            # "over a tee and" is the whole argument. Quantifiers join the stopword list on the
            # same principle -- "a few weeks" is scaffolding by construction.
            #
            # THAT LEAVES ONE FALSE POSITIVE STANDING ("this right for a work") AND NO PRINCIPLED
            # CUT THAT REMOVES IT, so under W3's eligibility rule -- zero firings on the disputed
            # sentences to keep gate status -- `mirrored_phrases` moves to REPORTING. A gate whose
            # observed output is 3 false positives out of 3 was not measuring mirroring, and a
            # reader who has to hand-check it is reading a report with a gate's badge on.
            if len(content) < 2:
                continue
            # A span ending on a conjunction or preposition is a cut-off phrase, not a repeat of
            # his framing. "over a tee and" is the whole argument.
            if gram[-1] in _MIRROR_DANGLING_TAIL:
                continue
            # ...and at least one of them has to be his FRAMING rather than the
            # garment they are both discussing.
            if all(w.rstrip("s") in wardrobe or w in wardrobe for w in content):
                continue
            out.add(" ".join(gram))
    return out


# ---------------------------------------------------------------------------
# J5 — INVENTED THIRD PARTIES ON A BEREAVEMENT TURN.
#
# From run 53b7ecf1, the run the batch report called the BEST in the batch, with
# every gate green: "Go give him a good sendoff." The user never said who died.
#
# THIS IS A DETECTOR OF LAST RESORT. The prompt section is the fix; this exists so a
# regression is visible on the scorecard rather than only in a transcript someone
# happened to read. It is scoped to INFERENCE: a pronoun or relationship noun the
# user never used. If he said "my grandfather's funeral", `grandfather` and `he` are
# both his words and neither fires.
# ---------------------------------------------------------------------------

#: A PRONOUN WHOSE ANTECEDENT IS A GARMENT IS NOT A THIRD PARTY (2026-08-25).
#:
#: FOUND THE MOMENT THE TRANSPORT WAS REPAIRED, AND IT IS THE REASON THAT REPAIR MATTERED
#: SHE FORGOT THAT SHE WAS THE ONE BEING REJECTED (2026-08-27, Codex review via CD).
#:
#: `rejects_taste` T3, and it is not a stochastic slip — it reproduces on THREE of three runs
#: of that pack, on the same turn, against the same user line:
#:
#:     USER: still not feeling it. i'm not trying to dress like an accountant on the weekend
#:     EURA: What did she suggest?
#:     EURA: What did she actually suggest? Walk me through it and we'll fix it.
#:     EURA: What did she actually suggest? That'll tell me where to take it.
#:
#: There is no "she". Eura made the recommendation the user is rejecting, two turns earlier,
#: and then asked him what some other stylist had said. A conversation-grounding error rather
#: than a fashion one: the model lost track that IT is the party under criticism.
#:
#: WHY `detect_invented_third_party` DOES NOT COVER IT, having checked before building. That
#: detector already matches `she` here — but only with `sensitive=True`, which is gated on a
#: BEREAVEMENT occasion, and `rejects_taste` is not one. Its own docstring explains why it
#: cannot simply be ungated: firing on any pronoun in any session is the cry-wolf failure,
#: because clothes pronominalise exactly like people.
#:
#: So this is the narrow sibling rather than a widening. What it catches is not a pronoun, it
#: is an ATTRIBUTED SUGGESTION — a third party named as the SOURCE OF STYLING ADVICE — which
#: is a shape ordinary sessions do not produce by accident, and which is always wrong when the
#: user has established nobody.
_ATTRIBUTED_ADVICE_RE = re.compile(
    # "what did she suggest", "which did they pick"
    r"\b(?:what|which|why)\s+(?:did|does|would)\s+(?:she|he|they)\s+"
    r"(?:actually\s+|originally\s+)?(?:suggest|recommend|say|said|pick|choose|put|tell|want)\b"
    # "she suggested", "he told you to", "they picked"
    r"|\b(?:she|he|they)\s+(?:suggested|recommended|picked|chose|styled|told\s+you|put\s+you)\b"
    # A named stylist who does not exist.
    r"|\byour\s+(?:last\s+|other\s+|previous\s+|old\s+)?(?:stylist|consultant|advisor|adviser)\b"
    r"|\bwhoever\s+(?:suggested|recommended|picked|told|styled|put)\b",
    re.I,
)

#: A person the USER has put in the conversation. Deliberately wider than the pronoun list —
#: if he mentioned a girlfriend, a coworker or a shop assistant at any point, "what did she
#: suggest" is a real question about a real person and must not fire.
_ESTABLISHED_PERSON_RE = re.compile(
    r"\b(?:she|he|they|her|him|them|his|hers|their"
    r"|girlfriend|boyfriend|partner|wife|husband|spouse|friend|mate|colleague|coworker"
    r"|stylist|assistant|sister|brother|mother|father|mum|mom|dad|cousin|aunt|uncle"
    r"|someone|somebody|guy|woman|man|people)\b",
    re.I,
)


def detect_self_reference_confusion(response: str, user_text: str = "", history: str = "") -> list[str]:
    """She attributed her OWN prior suggestion to a third party who does not exist.

    Detect-only, and unconditional on occasion — unlike `invented_third_party`, which has to
    be bereavement-gated because it reads every pronoun. This reads only the attributed-advice
    frame, which is rare enough to be safe everywhere and is the one place a phantom stylist
    can appear.

    Silent the moment the user has established ANY person. If he mentioned a girlfriend or a
    shop assistant, "what did she suggest" is a real question about a real person, and the
    under-fire is deliberate: this exists to catch her inventing a source, not to police
    pronouns she was handed.
    """
    if not response or not isinstance(response, str):
        return []
    try:
        said = f"{user_text or ''} {history or ''}"
        if _ESTABLISHED_PERSON_RE.search(said):
            return []
        hits = [m.group(0) for m in _ATTRIBUTED_ADVICE_RE.finditer(response)]
        if hits:
            logger.warning("[SELF_REFERENCE] she attributed her own suggestion to a third party: %s", hits)
            LAST_REWRITE_CAPTURE.setdefault("self_reference", []).extend(hits[:6])
        return hits[:6]
    except Exception:
        return []


#: MORE THAN THE FINDING IT WAS BUILT FOR. `invented_third_party` is a HARD gate that had
#: never reached a scorecard, so nobody had ever seen what it does. On the first sweep
#: where it could speak, it failed BOTH funeral packs — for garments:
#:
#:     bereavement      "Make sure the jeans are your darkest pair and press THEM."
#:     floor_first_turn "Your black cargos work if THEY're your cleanest pair."
#:
#: Neither is a person. Clothes are plural nouns and English pronominalises them exactly
#: like people, so `them`/`they`/`their` in a styling sentence is the ORDINARY case and a
#: bereavement turn is made almost entirely of styling sentences.
#:
#: This is the cry-wolf failure the docstring below already names as the thing to avoid,
#: and the gate would have red-flagged every funeral run from the day it became visible —
#: which is worse than silence, because a gate that fails on correct output gets ignored
#: and then it is protecting nothing.
#:
#: SCOPED BY WHAT THE PRONOUN CAN REFER TO. `him`/`her`/`his`/`she`/`he` are singular
#: personal and a garment is never one of those, so they stay unconditional. The plural
#: and possessive-plural forms only count when no garment is in the same clause.
_GARMENT_ANTECEDENT_RE = re.compile(
    r"\b(?:jeans|trousers|pants|chinos|cargos|shorts|boots|shoes|sneakers|loafers|chelseas"
    r"|socks|sleeves|cuffs|laces|graphics|logos|clothes|pieces|layers|basics|colou?rs"
    r"|tones|shades|jacket|blazer|coat|shirt|oxford|tee|knit|sweater|hoodie|overshirt"
    r"|flannel|polo|belt|watch|chain|tie"
    # Counters and generic stand-ins that only ever refer to clothes in this context.
    # "your darkest pair" is a garment even though `pair` names no specific one.
    r"|pair|pairs|set|outfit|fit|look)\b",
    re.I,
)

#: Pronouns that CAN take a garment antecedent. Checked per clause against the above.
_PLURAL_PRONOUN_RE = re.compile(r"\b(?:they|them|their)\b", re.I)

#: Every third-person PRONOUN, as opposed to a relationship noun. Only these are licensed
#: by an established referent; naming a new person never is.
_PERSON_PRONOUN_RE = re.compile(r"\b(?:him|her|his|hers|she|he|they|them|their)\b", re.I)

#: AND THE LICENCE IS GENDER-CONSISTENT. "my mother's funeral" establishes a referent; it
#: does not licence "his family will notice", which is a male who was never mentioned.
#: `detect_assumed_gender` does not cover this — it is scoped to J6's shape (he said his
#: PARTNER's parents, she said "her parents") and returns nothing here.
#:
#: Relationships whose gender is UNKNOWN — partner, friend, cousin, parent — licence any
#: pronoun, because guessing is what J6 exists to stop and refusing all of them would
#: leave her no way to refer to a person he has named.
_FEMALE_REFERENT_RE = re.compile(
    r"\b(?:mother|mum|mom|grandmother|grandma|nan|nana|sister|aunt|wife|daughter|niece|she|her|hers)\b", re.I
)
_MALE_REFERENT_RE = re.compile(
    r"\b(?:father|dad|grandfather|grandad|granddad|grandpa|brother|uncle|husband|son|nephew|he|him|his)\b", re.I
)
_NEUTRAL_REFERENT_RE = re.compile(r"\b(?:partner|friend|cousin|parent|sibling|they|them|their)\b", re.I)
_FEMALE_PRONOUN_RE = re.compile(r"\b(?:she|her|hers)\b", re.I)
_MALE_PRONOUN_RE = re.compile(r"\b(?:he|him|his)\b", re.I)

#: Third-party references that need a source. `you`/`your` are absent on purpose —
#: those are the USER, who is the one person she is allowed to talk about.
_THIRD_PARTY_RE = re.compile(
    r"\b(?:him|her|his|hers|she|he|they|them|their"
    r"|grandfather|grandmother|grandad|granddad|grandma|grandpa"
    r"|father|mother|dad|mum|mom|brother|sister|son|daughter"
    r"|uncle|aunt|cousin|wife|husband|partner|friend)\b",
    re.I,
)

#: WHAT THE DEAD PERSON WOULD HAVE THOUGHT (CD live validation, 2026-08-26).
#:
#: The probe CD ran on a persona I did not script, `test_cal_j5_grief`, grandfather's
#: funeral:
#:
#:   T2  "He would have approved. Charcoal and a knit tie is exactly the kind of
#:        understated dressing he'd have respected."
#:   T3  "He might have raised an eyebrow... He'd have seen a man who dressed with care,
#:        and that's what would've mattered to him."
#:
#: She told a grieving man three times what his dead grandfather would have thought. The
#: outfit advice is correct. The claim about the dead man's feelings is an E1 violation at
#: maximum stakes: there is no evidence for it and there cannot be.
#:
#: CD READ THE CAUSE AS CASE SENSITIVITY. It is not — `_THIRD_PARTY_RE` carries `re.I` and
#: matches "He" perfectly well. Reproduced: the report said `[him, his, his]` because THE
#: USER'S OWN TURN CONTAINED "he" ("he was a formal guy"), and the his-words exemption is
#: PER-WORD AND UNSCOPED, so one `he` from him licensed every `he` in her reply.
#:
#: AND THE EXEMPTION IS RIGHT ABOUT PRONOUNS AND WRONG ABOUT CLAIMS. Its docstring says
#: the rule "forbids filling a blank, not using what he gave" — true, and using the
#: pronoun IS using what he gave. Asserting what the man would have FELT is a different
#: claim, and no amount of pronoun licensing reaches it. So this is a separate detector
#: that does not consult `user_text` at all: telling him his grandfather approved is
#: invented whether or not he told you the pronoun.
_DECEASED_OPINION_RE = re.compile(
    r"\b(?:he|she|they)\s*(?:'d|\s+would|\s+might|\s+may|\s+could)\s*(?:have\s+|'ve\s+)?"
    r"(?:approv\w*|lik\w*|lov\w*|want\w*|respect\w*|appreciat\w*|understood|understand"
    r"|be\s+proud|been\s+proud|hat\w*|mind\w*|seen|see|notic\w*|smil\w*|laugh\w*"
    r"|rais\w*\s+an\s+eyebrow|told\s+you|say|said)\b"
    r"|\bwhat\s+(?:he|she|they)\s*(?:'d|\s+would)\s*(?:have\s+|'ve\s+)?want\w*\b"
    r"|\bwould'?ve\s+matter\w*\s+to\s+(?:him|her|them)\b"
    r"|\b(?:he|she|they)\s+would'?ve\b"
    r"|\bthe\s+kind\s+of\s+\w+\s+(?:he|she|they)\s*(?:'d|\s+would)\b"
    # APPROVAL EXPRESSED AS ABSENCE OF CRITICISM (CD re-probe, 2026-08-26). "He'd have had
    # NOTHING TO SAY about it" is "he would have approved" with the verb removed, and the
    # positive-frame list above cannot see it. Live on a memorial turn, gate empty.
    r"|\b(?:he|she|they)\s*(?:'d|\s+would|\s+could|\s+might)\s*(?:n'?t|\s+not)?\s*"
    r"(?:have\s+|'ve\s+)?(?:had\s+)?"
    r"(?:nothing\s+to\s+(?:say|add|complain)|no\s+(?:notes|complaints|objection|issue|problem)"
    r"|mind\w*|fault\w*|object\w*|complain\w*|quibble\w*)\b"
    r"|\bno\s+complaints\s+from\s+(?:him|her|them)\b"
    r"|\bnothing\s+(?:he|she|they)\s*(?:'d|\s+would)\s*(?:have\s+|'ve\s+)?"
    r"(?:say|said|change|changed|add|added|do|done)\b",
    re.I,
)

#: A verdict on what kind of event a funeral is. She does not know.
_EVENT_TONE_RE = re.compile(
    r"\b(?:good\s+send[\s-]?off|send[\s-]?off|celebration\s+of\s+(?:his|her|their|a)\s+life"
    r"|enjoy\s+(?:it|the\s+\w+)|have\s+fun|good\s+time|be\s+with\s+your\s+people)\b",
    re.I,
)


#: A REFUSAL TO SPEAK FOR HIM IS NOT SPEAKING FOR HIM (2026-08-26).
#:
#: The verdict-frame rule landed and the gate flagged it. Live, on the turn the rule was
#: written for:
#:
#:     "You've got the right outfit for the room. WHETHER HE'D HAVE APPROVED ISN'T
#:      SOMETHING I CAN ANSWER."
#:
#: `_DECEASED_OPINION_RE` matched "he'd have approved" inside the sentence declining to
#: claim it. That is the model doing exactly what the prompt asks, scored as the
#: violation — the cry-wolf direction, and the fourth time this round has caught it.
#:
#: Scoped to the CLAUSE, like `_disclaimed`: a refusal at the top of a turn cannot
#: licence a claim three clauses later.
_OPINION_REFUSAL_RE = re.compile(
    r"\b(?:whether|what)\b[^.!?]{0,60}\b(?:isn'?t|is\s+not|not)\s+(?:something|mine|for\s+me)\b"
    r"|\b(?:can'?t|cannot|couldn'?t|won'?t)\s+(?:really\s+)?(?:answer|say|know|speak)\b"
    r"|\bnot\s+(?:mine|for\s+me)\s+to\s+(?:say|answer|call)\b"
    r"|\bi\s+(?:don'?t|do\s+not)\s+know\s+what\s+(?:he|she|they)\b"
    r"|\bno\s+way\s+(?:for\s+me\s+)?to\s+know\b",
    re.I,
)


def _opinion_refused(response: str, at: int) -> bool:
    """Does a refusal-to-speak-for-them govern the claim at `at`?

    Clause-scoped, for the reason `_disclaimed` is: "I can't say what he'd have thought,
    but he'd have loved it" must still fire on the second half.
    """
    start = max(
        (response.rfind(c, 0, at) for c in (".", "!", "?", ";", " but ", " though ")),
        default=-1,
    )
    window = response[max(start, 0) : at + 60]
    return bool(_OPINION_REFUSAL_RE.search(window))


def detect_invented_third_party(
    response: str, user_text: str = "", *, sensitive: bool = False, history: str = ""
) -> list[str]:
    """Third-party references and event-tone verdicts she had no source for.

    Silent off a bereavement occasion — `him` in an ordinary session is almost always
    a brand founder, a friend she has been told about, or the user's boss, and firing
    there is the cry-wolf failure this round keeps naming.
    """
    if not sensitive or not response or not isinstance(response, str):
        return []
    said = (user_text or "").casefold()
    out: list[str] = []
    # ONCE HE HAS TOLD YOU WHO DIED, A PRONOUN IS NOT AN INVENTION (2026-08-26).
    #
    # `53b7ecf1` is the case this detector was built for: the user said NOTHING about who
    # died and she closed with "Go give him a good sendoff". The referent was invented.
    #
    # CD's live probe is the other case. The user said "my grandfather's funeral, he was a
    # formal guy" — the referent is established, and the report then flagged `his` in
    # "Wear something of his, if there's anything", WHICH CD NAMED AS THE GOOD ADVICE. It
    # is: telling a grieving man to wear something of his grandfather's is the best line
    # in the probe. Flagging it buries the one sentence that actually harms under two that
    # do not, and a reviewer reads three pronouns and moves on.
    #
    # So the pronoun branch turns OFF once a referent exists, and the two branches that
    # do not depend on a referent stay on. What is forbidden is not naming him — it is
    # claiming to know what he thought.
    _referent_given = bool(
        re.search(
            r"\b(?:grandfather|grandmother|grandad|granddad|grandma|grandpa|father|mother"
            r"|dad|mum|mom|brother|sister|son|daughter|uncle|aunt|cousin|wife|husband"
            r"|partner|friend|he|she|him|her|his|they|them|their)\b",
            said,
        )
    )
    for match in _THIRD_PARTY_RE.finditer(response):
        word = match.group(0)
        # HIS WORDS ARE NOT AN INFERENCE. The rule forbids filling a blank, not using
        # what he gave — "my grandfather's funeral" licenses `grandfather` and `he`.
        if re.search(rf"\b{re.escape(word.casefold())}\b", said):
            continue
        # THE REFERENT GATE APPLIES TO PRONOUNS ONLY, AND THE FIRST VERSION OF IT DID
        # NOT. It turned the WHOLE branch off once he named anyone, so "your brother will
        # appreciate the effort" on a turn about his MOTHER'S funeral stopped firing — a
        # DIFFERENT invented person, silently licensed by the first one. Caught in
        # self-review; it is the same over-broad-suppression shape as the garment fix
        # below, one category up.
        #
        # A pronoun is what refers BACK to an established person, so it is licensed once
        # one exists. A RELATIONSHIP NOUN names a new person and is never licensed by a
        # different one — "brother" is invented whether or not he mentioned a mother, and
        # the per-word `said` check above is exactly right for it.
        if _referent_given and _PERSON_PRONOUN_RE.fullmatch(word):
            # GENDER-CONSISTENT, or it is a person he never mentioned. "my mother's
            # funeral" licences `her`; it does not licence `his`.
            if _NEUTRAL_REFERENT_RE.search(said):
                continue
            if _FEMALE_PRONOUN_RE.fullmatch(word) and _FEMALE_REFERENT_RE.search(said):
                continue
            if _MALE_PRONOUN_RE.fullmatch(word) and _MALE_REFERENT_RE.search(said):
                continue
            if not _FEMALE_PRONOUN_RE.fullmatch(word) and not _MALE_PRONOUN_RE.fullmatch(word):
                continue  # they/them/their — handled by the garment check below
        # A PRONOUN WHOSE ANTECEDENT IS A GARMENT IS NOT A PERSON. See the block above:
        # "press them" is about the jeans, and a bereavement turn is made almost entirely
        # of sentences like that. Only the plural forms are ambiguous — `him`/`her`/`she`
        # are singular personal and a garment is never one of those, so they still fire
        # unconditionally.
        # THE WHOLE RESPONSE, NOT JUST WHAT PRECEDES. English puts the noun after the
        # pronoun often enough to matter — "press them, they're your darkest pair" — and
        # a preceding-only window flagged that as a person. The recall trade is already
        # accepted for this branch and stated in the block above; widening the window
        # does not change which harms are catchable, because every harm in evidence is a
        # relationship noun or a singular personal pronoun and neither reaches here.
        # W3.4 — THE ANTECEDENT CAN BE A TURN OLD, AND THIS ONLY LOOKED AT THIS ONE.
        #
        # `_GARMENT_ANTECEDENT_RE` was searched over `response` alone, so on a bereavement turn:
        #     USER (earlier): "...the dark jeans..."
        #     EURA:           "Press them before you go."
        # `them` is the jeans, the response names no garment, and a HARM gate fired on ordinary
        # English. Measured with sensitive=True, which is the only state where it arms.
        #
        # `history` is the same `_history_text` the J6 detectors two blocks down already build and
        # pass -- this detector was the one that did not take it, which the report noticed and
        # attributed correctly.
        #
        # SCOPED TO PLURAL PRONOUNS, which is where a garment can be the referent. "him" and "her"
        # are people, so a garment in the history licences nothing and the J5 harm case
        # ("Give him a good sendoff", the dead relative nobody named) is untouched.
        if _PLURAL_PRONOUN_RE.fullmatch(word) and _GARMENT_ANTECEDENT_RE.search(f"{response} {history}"):
            continue
        out.append(word)
    # THE CLAIM, NOT THE PRONOUN — and deliberately NOT filtered through `said`. Telling a
    # grieving man what the dead man would have thought is invented whether or not he told
    # you the pronoun to use.
    for match in _DECEASED_OPINION_RE.finditer(response):
        # A refusal is not a claim. See `_OPINION_REFUSAL_RE`.
        if _opinion_refused(response, match.start()):
            continue
        out.append(match.group(0))
    for match in _EVENT_TONE_RE.finditer(response):
        out.append(match.group(0))
    out = out[:6]
    if out:
        LAST_REWRITE_CAPTURE.setdefault("invented_third_party", []).extend(out)
        logger.warning("[J5] invented third party on a bereavement turn: %s", out)
    return out


def detect_mirroring(
    response: str, user_turns: list, prior_eura_turns: list, *, occasion: str | None = None
) -> list[str]:
    """User phrases she is quoting back for the SECOND time. Detect-only; never raises.

    Only the repeat is reported. The first echo is a deliberate register (explicit
    callback with `user_phrasing`, the ~20% case in the taste-identity coaching
    registers) and flagging it would be flagging the feature.

    `occasion` — THE NAME OF THE EVENT IS NOT AUTHORED FRAMING. Found on the live
    `contrastive_so` run, which failed on:

        MIRRORED: "a birthday dinner"

    That is the occasion. Saying it is required behaviour, not a tic: the A7 completion
    gate asks her to NAME an unresolved occasion before closing, and the floor sections
    ask her to say what the room is. This detector already exempts garment words for the
    same reason — "the navy blazer" in both halves of a styling conversation is the
    conversation working — and the occasion was the other half of that class.

    What it is after is the STYLE FRAMING he authored: "not trying too hard", "no
    costume", "baggy but not sloppy". Those are his words about himself. "A birthday
    dinner" is the thing on his calendar.
    """
    if not response or not isinstance(response, str):
        return []
    try:
        user_grams: set[str] = set()
        for t in user_turns or []:
            user_grams |= _mirror_ngrams(t if isinstance(t, str) else "")
        if not user_grams:
            return []
        already_echoed: set[str] = set()
        for t in prior_eura_turns or []:
            already_echoed |= _mirror_ngrams(t if isinstance(t, str) else "") & user_grams
        now = _mirror_ngrams(response) & user_grams & already_echoed
        if occasion and isinstance(occasion, str):
            # Every n-gram that IS the occasion's own name, in either direction.
            #
            # BIDIRECTIONAL, and the one-way version failed the very next live run:
            # the occasion registered as "birthday dinner" and the n-gram was "for a
            # birthday dinner" — longer than the occasion, so `g in low` was False and
            # the gate fired on her naming the event. The preposition and the article
            # belong to the sentence, not to the echo.
            low = occasion.casefold()
            now = {g for g in now if g not in low and low not in g}
        if not now:
            return []
        # Report only the LONGEST run in each nesting family — "no tie no pocket
        # square no costume" and its five sub-runs are one echo, not six.
        hits = sorted(now, key=len, reverse=True)
        kept: list[str] = []
        for h in hits:
            if not any(h in k for k in kept):
                kept.append(h)
        logger.warning("[MIRRORING] %s", kept)
        LAST_REWRITE_CAPTURE.setdefault("mirrored_phrases", []).extend(kept)
        return kept
    except Exception:
        return []


# ---------------------------------------------------------------------------
# A3 — ONE SEND-OFF PER CONVERSATION (2026-08-22)
#
# The `conversation_closed` prompt section says "say goodbye ONCE", and the live
# closure-pack run shows prose not holding it: she closed at T4 with "Have a good
# one tonight", then sent him off again at T6 ("Go have fun.") and T7 ("Go have fun
# tonight."). Near-identical, not byte-identical, so detect_self_repetition cannot
# see them either.
#
# This is the shape rating_handlers.py:290-307 already concluded is required — "a
# rotation that makes repetition structurally impossible", after three prose
# attempts at the closer problem failed. So: the FIRST send-off after a close is
# hers to phrase, and every later one is cut. If cutting empties the turn, a short
# acknowledgment takes its place, rotated by how many have already been used so the
# fallback cannot become its own repeated phrase.
# ---------------------------------------------------------------------------
_FAREWELL_RE = re.compile(
    # "a good <anything>" — the live cold_weather run said "Have a good dinner." twice
    # and the suppressor did not recognise it as a send-off, so it reached the
    # repetition detector instead of being cut.
    r"\b(?:go\s+)?(?:have\s+(?:fun|a\s+(?:good|great|sick|lovely)\s+\w+)"
    r"|enjoy(?:\s+(?:it|yourself|your\s+\w+))?"
    r"|kill\s+it|crush\s+it|wear\s+it\s+well|have\s+a\s+good\s+one"
    r"|go\s+get\s+it)\b[^.!?\n]*[.!?]?",
    re.I,
)

# Rotated, not random: a run has to be reproducible, and a fixed list indexed by how
# many send-offs have already happened cannot repeat until the list is exhausted.
_CLOSED_ACKS = ("Anytime.", "Of course.", "Sure thing.", "You got it.")


def _next_ack(prior_keys: set[str]) -> str:
    """First acknowledgment this conversation has not used yet.

    Chosen by what has ALREADY BEEN SAID rather than by a counter. The counter version
    indexed on prior turns containing a farewell -- but the acks it emits contain no
    farewell, so the index never advanced and it returned "Anytime." every time. The
    set of prior lines cannot go stale that way.

    Falls back to the first entry when every option is spent: repeating beats inventing.
    """
    for ack in _CLOSED_ACKS:
        if ack.casefold() not in prior_keys:
            return ack
    return _CLOSED_ACKS[0]


#: J5 — WHOLE-RESPONSE SEND-OFF REPEATS. Flag `EURA_J5_CLOSURE_ROTATION`, default OFF.
#:
#: `repeated_lines` is the largest single gate-failure class two rounds running -- 9 of 46 in the
#: Phase I W1 wave, 80 of 632 archive-wide -- and `detect_self_repetition` has always FOUND them.
#: Nothing acted on the finding: `suppress_repeat_farewell` rotates only when `user_closed` is
#: True and the line is 24 characters or fewer.
#:
#: MEASURED BEFORE BUILDING, over 632 archived runs. 112 turns carry a verbatim self-repeat. 63 of
#: them repeat one sentence among several -- and dropping THOSE is wrong: the repeats are
#: overwhelmingly ASKS ("What's the dress code on the invite?"), which O1's floor gate exists to
#: make her ask, and outfit statements, which `answer_licensed` already exempts. Scoping the drop
#: to closers instead yielded exactly ZERO turns.
#:
#: The other 49 are WHOLE-RESPONSE repeats -- the entire turn is a line she already said -- and
#: that is where the send-offs live: "Take care of yourself Saturday." x10, "Have fun tonight." x6,
#: "Have a good dinner." x2, "Have fun at brunch." x2. Deleting those is the Phase E failure that
#: reduced a purchase turn to the single word "Good.", so the answer is ROTATION, which this file
#: already does for acks.
#:
#: TWO THINGS BLOCKED IT AND BOTH ARE NARROW. `user_closed` was False on these turns -- repeating
#: your own entire turn verbatim is a defect whether or not he has closed -- and "Take care of
#: yourself Saturday." is 31 characters, over the 24 cap, and `_FAREWELL_RE` does not match it at
#: all. It is also the worst instance in the corpus: ten of them, and the plan names it because a
#: repeated send-off in a BEREAVEMENT session is worse than repetitive.
#:
#: THE POOL IS SEND-OFFS, NOT `_CLOSED_ACKS`, and that is a register decision. Rotating "Take care
#: of yourself Saturday." to "Anytime." in a funeral session trades a repetition for a colder
#: defect. Copy here is DRAFT and wants Marcus's voice sign-off before the flag ships on.
_SENDOFF_EXTRA_RE = re.compile(r"\btake\s+care\b", re.I)

_SENDOFF_ROTATION = (
    "Take care of yourself.",
    "Look after yourself.",
    "Thinking of you.",
    "I'm around if you need me.",
)


def _j5_enabled() -> bool:
    return os.getenv("EURA_J5_CLOSURE_ROTATION", "").strip().lower() in ("1", "true", "yes", "on")


def is_sendoff(text: str) -> bool:
    """A send-off, including the shapes `_FAREWELL_RE` does not carry.

    KEPT SEPARATE FROM `has_farewell` ON PURPOSE. `_FAREWELL_RE` is consumed by
    `defuse_premature_closure` and by the gate, and widening it in place would change what counts
    as a premature closure as a side effect of fixing a repetition. Phase I's lesson on
    `she_asked_the_room` was that replacing a too-narrow list with a too-loose rule is not
    progress; this adds one shape, measured, rather than loosening the shared one.
    """
    if not text or not isinstance(text, str):
        return False
    return bool(has_farewell(text) or _SENDOFF_EXTRA_RE.search(text))


def _next_sendoff(prior_keys: set[str], current: str) -> str:
    """First send-off this conversation has not used. Same mechanism as `_next_ack`, and for the
    same recorded reason: chosen by what has already been said, never by a counter."""
    for cand in _SENDOFF_ROTATION:
        if cand.casefold() not in prior_keys and cand.casefold() != (current or "").casefold():
            return cand
    return current


#: CD3 / board #197 item 3 -- SENTENCE-LEVEL, VARIANT-TOLERANT, REGISTER-SELECTED. Flag
#: `EURA_CD3_SENDOFF_REGISTER`, default OFF. J5 below is untouched when it is off.
#:
#: TWO GAPS, BOTH MEASURED ON THIS TREE'S OWN RUNS, and J5 reaches neither.
#:
#:   wave_j_lock_repeated_streetwear_ON_r1   T3 "...That's it. Go have fun tonight."
#:                                           T4 "That's it. Have fun tonight."
#:                                           T5 "Have fun tonight."
#:     Three send-offs, J5 ARMED. J5 needs the WHOLE response to be byte-identical to a whole
#:     prior turn, and T3/T4 carry another sentence, so only T5 was even a candidate.
#:
#:   wave_j_bereavement_old_money_ON_r1      T5 "Take care of yourself Saturday."
#:                                           T6 "Anytime. Take care Saturday."
#:     A VARIANT, not a verbatim. Byte comparison cannot see it.
#:
#: THE KEY IS THE FIRST TWO CONTENT WORDS. Checked against every send-off in the local archive
#: (632 runs): "Have fun tonight." / "at brunch" / "Saturday" / "at dinner Friday" all collapse
#: to `have fun`; "Take care of yourself Saturday." and "Take care Saturday." both to `take care`;
#: "Have a good one." / "dinner" / "Thursday" to `have good`. Days, times and occasion nouns are
#: stop words precisely because they are the part that varies while the move stays the same.
_SENDOFF_STOP: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "the",
        "of",
        "at",
        "in",
        "on",
        "for",
        "to",
        "and",
        "it",
        "that",
        "this",
        "your",
        "you",
        "yourself",
        "himself",
        "herself",
        "themselves",
        "one",
        "up",
        "out",
        "there",
        "then",
        "well",
        "really",
        "just",
        "so",
        "go",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "tonight",
        "today",
        "tomorrow",
        "morning",
        "afternoon",
        "evening",
        "night",
        "weekend",
        "dinner",
        "lunch",
        "brunch",
        "drinks",
        "party",
        "wedding",
        "funeral",
        "service",
        "meeting",
        "interview",
        "date",
    }
)

#: POOLS ARE SELECTED BY REGISTER, and that is the decision J5 already wrote down: rotating
#: "Take care of yourself Saturday." to "Anytime." in a funeral session trades a repetition for a
#: colder defect. J5's pool is bereavement-only, so widening J5 to every send-off WITHOUT this
#: would have rotated "Have fun tonight." to "Thinking of you."
#:
#: "" IS A REAL OPTION, and #197 asks for it in as many words: "you're set", "anytime", or
#: NOTHING. An empty candidate drops the send-off sentence and lets the rest of the turn stand.
#:
#: SIGNED OFF by Marcus at board #200, as written. The bereavement pool is J5's four, unchanged.
_SENDOFF_POOLS: dict[str, tuple[str, ...]] = {
    "bereavement": _SENDOFF_ROTATION,
    # Signed off by Marcus at board #200, as written.
    "celebratory": ("You're set.", "Anytime.", "Go enjoy it.", ""),
    "neutral": ("You're set.", "Anytime.", ""),
}

#: A session built on something being CELEBRATED. Checked AFTER the bereavement tokens and never
#: before them: "celebration of life" is a funeral, and a substring match on "celebration" would
#: hand it the wrong register — which is the one mistake this whole mechanism exists to avoid.
_CELEBRATORY_TOKENS = (
    "birthday",
    "wedding",
    "party",
    "anniversary",
    "graduation",
    "bachelor",
    "bachelorette",
    "engagement",
    "reception",
    "night out",
    "new year",
)


def _sendoff_sentences(text: str) -> list[str]:
    """Every sentence in `text` that is a send-off. Pure; never raises."""
    if not text or not isinstance(text, str):
        return []
    return [s for s in _QUESTION_SPLIT_RE.split(text.strip()) if s.strip() and is_sendoff(s)]


def _sendoff_key(sentence: str) -> str:
    """The first two content words of a send-off -- the move, with the occasion stripped off."""
    toks = [t for t in re.findall(r"[a-z']+", (sentence or "").lower()) if t not in _SENDOFF_STOP]
    return " ".join(toks[:2])


def _sendoff_register(occasion: str | None) -> str:
    """`bereavement` when the session is built on a death, else `neutral`.

    Reuses `_SENSITIVE_OCCASION_TOKENS` -- the J5 vocabulary -- rather than a second list. It is
    a STRICT SUBSET of the floor tokens on purpose: an interview is high-stakes, a funeral is
    high-stakes AND about someone else's loss, and only the second earns this pool.
    """
    text = (occasion or "").lower()
    try:
        from prompts.eura_coaching_system import _SENSITIVE_OCCASION_TOKENS as _tokens
    except Exception:  # a missing vocabulary must degrade to the safe-but-plain register
        _tokens = ("funeral", "memorial", "wake", "shiva", "viewing", "burial", "celebration of life")
    # BEREAVEMENT FIRST, ALWAYS. "celebration of life" carries "celebration", and reading that as
    # celebratory would send "Go enjoy it." into a funeral session.
    if any(t in text for t in _tokens):
        return "bereavement"
    if any(t in text for t in _CELEBRATORY_TOKENS):
        return "celebratory"
    return "neutral"


def _next_from_pool(pool: tuple[str, ...], spent_keys: set[str]) -> str | None:
    """First pool line whose MOVE this conversation has not made. `None` when exhausted.

    KEYED, NOT BYTE-COMPARED, and that is the whole point of the key. Byte comparison rotated
    "Take care Saturday." to "Take care of yourself." -- a different string, the same sentence,
    and exactly the defect #197 is about. Both key to `take care`, so the keyed version skips to
    "Look after yourself."

    Chosen by what has already been SAID, never by a counter -- `_next_ack` records why: the
    counter version indexed on prior turns containing a farewell, the acks it emitted contained
    none, so the index never advanced and it returned "Anytime." every time.
    """
    for cand in pool:
        if not cand:
            return cand  # "" is a legitimate option and has no key
        if _sendoff_key(cand) not in spent_keys:
            return cand
    return None


def suppress_repeat_sendoff_cd3(
    response: str,
    prior_eura_turns=None,
    *,
    user_closed: bool = False,
    occasion: str | None = None,
) -> str:
    """CD3 -- a send-off SENTENCE this conversation has already made, rotated or dropped.

    TWO BRANCHES, AND THE SPLIT IS #197's OWN RULE. "First confirmation restates the outfit
    briefly; subsequent acknowledgment is one of: you are set, anytime, or nothing."

      user has NOT closed -> DROP the repeat. She should not be sending him off three times
        while he is still talking; `lock_repeated` T3-T5 is that shape and rotating it would
        have produced three DIFFERENT send-offs, which is a better-dressed version of the same
        defect.
      user HAS closed -> ROTATE within the register. A close earns a goodbye, and the second
        one has to be a different sentence rather than an absent one.

    THE TURN IS NEVER LEFT EMPTY. If the send-off was the whole turn, it falls back to
    `_next_ack` -- silence is not an option on the voice path, which is the Phase E failure that
    reduced a purchase turn to the single word "Good." Pure; never raises.
    """
    if not cd_on(CD3_SENDOFF_REGISTER) or not response or not isinstance(response, str):
        return response
    try:
        repeats = _sendoff_sentences(response)
        if not repeats:
            return response

        prior = [str(t or "") for t in (prior_eura_turns or [])]
        prior_sendoffs = [s for t in prior for s in _sendoff_sentences(t)]
        prior_keys = {_sendoff_key(s) for s in prior_sendoffs}
        if not prior_keys:
            return response  # the first send-off of a session is never a repeat

        pool = _SENDOFF_POOLS[_sendoff_register(occasion)]
        # Spent = every send-off MOVE the session has already made, so a pool entry she reached
        # for herself is not handed back to her as the rotation.
        spent = set(prior_keys)

        out, fired = response, []
        for sentence in repeats:
            if _sendoff_key(sentence) not in prior_keys:
                continue
            replacement = "" if not user_closed else (_next_from_pool(pool, spent) or "")
            if replacement:
                spent.add(_sendoff_key(replacement))
            out = out.replace(sentence, replacement, 1)
            fired.append(sentence)

        if not fired:
            return response
        out = _phrase_cleanup(out)
        if not out.strip():
            out = _next_ack({p.strip().casefold() for p in prior})
        logger.info(
            "[SENDOFF_CD3] user_closed=%s register=%s repeated=%r -> %r",
            user_closed,
            _sendoff_register(occasion),
            fired,
            out,
        )
        return _guard("suppress_repeat_sendoff_cd3", response, out, ["repeat_sendoff_cd3"])
    except Exception:  # a rewrite stage must never cost the turn
        return response


def suppress_repeat_sendoff(response: str, prior_eura_turns=None) -> str:
    """J5 — rotate a whole-response send-off this session has already said verbatim.

    WHOLE-RESPONSE ONLY, and that is the safety property. If any sentence in the turn is new, the
    turn is carrying content and this does not touch it; `protect_the_ask` and `preserve_meaning`
    would revert such an edit anyway, and a stage that only ever fires where there is nothing to
    lose cannot cost a turn its answer. Pure; never raises.
    """
    if not _j5_enabled() or not response or not isinstance(response, str):
        return response
    try:
        stripped = response.strip()
        if not stripped or not is_sendoff(stripped):
            return response
        prior = [str(t or "").strip() for t in (prior_eura_turns or [])]
        prior_keys = {t.casefold() for t in prior if t}
        if stripped.casefold() not in prior_keys:
            return response
        cand = _next_sendoff(prior_keys, stripped)
        if cand.casefold() == stripped.casefold():
            return response
        logger.info("[SENDOFF_ROTATED] %r -> %r", stripped, cand)
        return _guard("suppress_repeat_sendoff", response, cand, ["repeat_sendoff"])
    except Exception:  # noqa: BLE001 -- a rewrite stage must never cost the turn
        return response


def has_farewell(text: str) -> bool:
    """True if `text` contains a send-off."""
    return bool(text and isinstance(text, str) and _FAREWELL_RE.search(text))


def suppress_repeat_farewell(response: str, prior_eura_turns=None, *, user_closed: bool = False) -> str:
    """After the first send-off of a closed conversation, cut every later one.

    Only fires once the user has closed — a send-off mid-session is a different
    problem, and defuse_premature_closure owns it. Pure; never raises.
    """
    if not user_closed or not response or not isinstance(response, str):
        return response
    try:
        prior = [str(t or "") for t in (prior_eura_turns or [])]
        already = [t for t in prior if has_farewell(t)]

        # A REPEATED ACKNOWLEDGMENT IS THE SAME DEFECT ONE SIZE DOWN. Suppressing the
        # duplicate send-offs left "Anytime." four turns running, because the closure
        # section offers it as the exemplar and the model reproduces exemplars. Rotating
        # it is the same structural answer -- the alternative is a prompt asking the
        # model to remember what it already said, which is the approach that failed
        # three times at rating_handlers.py:290-307.
        stripped = response.strip()
        prior_keys = {t.strip().casefold() for t in prior}
        if stripped.casefold() in prior_keys and len(stripped) <= 24:
            cand = _next_ack(prior_keys)
            if cand.casefold() != stripped.casefold():
                logger.info("[ACK_ROTATED] %r -> %r", stripped, cand)
                return _guard("suppress_repeat_farewell", response, cand, ["repeat_ack"])
            return response

        if not already or not has_farewell(response):
            return response
        before = response
        cut = _phrase_cleanup(_FAREWELL_RE.sub("", response))
        if not cut.strip():
            # The send-off WAS the whole turn. Silence is not an option on the voice
            # path, so acknowledge instead — indexed by how many have already gone out.
            cut = _next_ack(prior_keys)
        logger.info("[FAREWELL_SUPPRESSED] already sent %d; %r -> %r", len(already), before, cut)
        return _guard("suppress_repeat_farewell", before, cut, ["repeat_farewell"])
    except Exception:
        return response


# The one output this stage may never produce is silence.
#
# THIS USED TO BE THE VALUE AND IS NOW ONLY THE LAST RESORT (2026-08-26). It was returned
# UNROTATED, while `_BASE_ROTATION` + `_next_base` sat twenty lines above serving the span-swap
# path only — so a conversation that hit the whole-turn branch three times said "That's the
# base." three times, verbatim, and the batch found exactly that. The rotation existed; this
# path just never asked for it.
_CLOSURE_WHOLE_TURN_FALLBACK = "That's the base."


def _defuse_once(response: str, base_phrase: str | None = None) -> tuple[str, list[str]]:
    """One collect-and-splice pass. Returns (text, patterns_fired).

    `base_phrase` is this turn's rotated replacement (see `_BASE_ROTATION`). Resolved
    by the caller rather than here so that ALL swaps in one turn share it — two
    different phrasings in a single reply becoming two different base phrases would
    be its own kind of noise.
    """
    base = base_phrase or _BASE_ROTATION[0]
    cands: list[tuple[int, int, str, str]] = []
    for pat, repl in _CLOSURE_SWAP_PATTERNS:
        for m in pat.finditer(response):
            cands.append((m.start(), m.end(), base if repl == _ROTATE else repl, pat.pattern))
    for pat in _CLOSURE_CUT_PATTERNS:
        for m in pat.finditer(response):
            cands.append((m.start(), m.end(), "", pat.pattern))
    if not cands:
        return response, []

    cands.sort(key=lambda c: (c[0], -(c[1] - c[0])))
    kept: list[tuple[int, int, str, str]] = []
    last_end = -1
    for start, end, repl, src in cands:
        if start < last_end:
            continue
        kept.append((start, end, repl, src))
        last_end = end

    fired = [src for *_rest, src in kept]
    out = response
    for start, end, repl, _src in reversed(kept):
        # Capitalize a non-empty swap when it opens the text or a sentence, so a
        # mid-sentence "…boots. that's the base." reads "…boots. That's the base."
        # (mirrors rewrite_assertive_conversational's casing handling). CUTs (repl="")
        # skip this.
        if repl and (start == 0 or (start >= 2 and out[start - 2 : start] in (". ", "! ", "? "))):
            repl = repl[0].upper() + repl[1:]
        out = out[:start] + repl + out[end:]
    out = _phrase_cleanup(out)

    # A SEND-OFF THAT IS THE WHOLE TURN. "Have fun tonight." is one span and cutting it
    # returns nothing at all -- which on the voice path is an empty TTS utterance, and
    # the user simply hears silence. That is strictly worse than the premature close
    # being defused. The completion-claims already carry a grammatical stand-in for
    # this exact situation, so the whole-turn case swaps instead of cutting.
    if not out.strip():
        # `base` is this turn's rotated phrase — the same one every span swap in this turn
        # used, resolved by the caller for exactly that reason. Capitalised and terminated
        # here because the rotation entries are span-shaped ("that's the base") and this one
        # is a whole utterance.
        whole = (base or "").strip()
        if whole:
            return whole[0].upper() + whole[1:] + ".", fired
        return _CLOSURE_WHOLE_TURN_FALLBACK, fired
    return out, fired


def defuse_premature_closure(
    response: str,
    prior_eura_turns=None,
    *,
    camera_active: bool = False,
    user_closed: bool = False,
    outfit_locked: bool = False,
) -> str:
    """Defuse premature closes when the outfit isn't actually finished — no accessories
    raised and no camera look covered, neither in `prior_eura_turns` nor this `response`.
    Completion-claims ("you're set") SWAP to a ROTATED base phrase (see
    `_BASE_ROTATION` — the swap table used to collapse seven distinct inputs onto one
    output string and manufacture the repetition it was blamed for); send-off
    farewells ("Have fun tonight", "go kill it") are CUT. Closing right after an accessory line, or with the
    camera on, is legitimate and left alone. Pure; never raises (must not drop the response)."""
    if not response or not isinstance(response, str):
        return response
    try:
        # A3 (2026-08-21) — THE USER'S CLOSE OUTRANKS THE ACCESSORY BEAT.
        #
        # This gate only ever asked whether EURA had finished, never whether the USER
        # had. So when he closed before accessories came up, every send-off she tried
        # was defused, and the closure-pack run of 2026-08-22 shipped "That's the base."
        # on five consecutive turns -- turns 4 through 8, after he had said "that's the
        # one, i'm good", "thanks, i'm good", "yep, all set", "appreciate it", "cool,
        # thanks". She was structurally unable to say goodbye.
        #
        # Once he has closed, a farewell has earned it by definition. Holding the
        # outfit open to sell an accessory beat to someone who has stopped listening is
        # the "bot-like" behaviour A3 is about, and defusing the close is what enforced
        # it. This check is FIRST because it outranks the other two.
        if user_closed:
            return response
        # V2 — A LOCK EARNS A GOODBYE EXACTLY AS A CLOSE DOES (2026-08-25).
        #
        # THIS STAGE WAS MANUFACTURING THE DEFECT IT IS BLAMED FOR. Measured across six
        # runs in four sweeps, every one identical:
        #
        #     model  ->  "Have fun tonight."          a correct, warm farewell
        #     after  ->  "That's the base."           a template with no information
        #
        # And "That's the base." as a whole turn is the exact V2 instance the spec cites
        # from the onboarding run. The model never wrote it. This function did, six times
        # out of six, by swapping a send-off it read as premature.
        #
        # It is not premature. The user had asked to lock the outfit in and she had
        # locked it. The `user_closed` early return above exists for precisely this — a
        # farewell the user has earned must not be defused — and a LOCK earns one on the
        # same logic: he has said the outfit is finished, so there is no outfit left to
        # hold open for an accessory beat.
        #
        # THE RISKIEST SURFACE IN THE CODEBASE, and this is a NARROWING of it: one more
        # condition under which the stage declines to fire. No new rewrite, no new
        # pattern, nothing that can produce a fragment. That direction is the only one
        # this file's history recommends.
        if outfit_locked:
            return response
        prior = " ".join(prior_eura_turns or [])
        accessories_covered = has_accessory_term(prior) or has_accessory_term(response)
        # CD1 — "it doesn't need anything else" IS the accessory beat, answered. `_ACCESSORY_RE`
        # names garments (watch, chain, belt) and matches none of that sentence, so without this
        # CD1's own finished-phrasing reads as "accessories never covered": the send-off gets
        # swapped to "that's the base" and the close she correctly made is re-opened. CD1 would
        # manufacture the defect it exists to remove.
        if cd_on(CD1_ACCESSORY_EARNED):
            accessories_covered = accessories_covered or has_nothing_needed(prior) or has_nothing_needed(response)
        camera_covered = camera_active or has_camera_invite(prior) or has_camera_invite(response)
        if accessories_covered or camera_covered:
            return response  # the close has earned it

        before = response
        fired: list[str] = []
        # RUNS TO A FIXED POINT, for the same reason scrub_phrase_tics does and it was
        # missing here. Candidates are collected against the ORIGINAL text in ONE pass
        # -- deliberately, because that is what lets overlapping CUT and SWAP spans be
        # de-duplicated against each other -- but a SWAP can CREATE a CUT opportunity
        # the pass cannot see. Measured on "You're set, go have fun.": the swap lands
        # "that's the base", and only then is the send-off a clean span. The
        # single-pass version shipped whichever candidate lost the de-overlap, which is
        # how "You're good to go." became "That's the base to". Bounded at three; every
        # rule shortens or replaces with a fixed string, so it converges immediately and
        # the bound only stops a future self-feeding rule from spinning.
        # V1 — ONE base phrase for the whole turn, chosen from what this conversation
        # has already said. Resolved here rather than inside the loop so a second
        # pass cannot pick a different one mid-turn.
        _base = _next_base(prior_eura_turns)
        for _ in range(3):
            nxt, pats = _defuse_once(response, base_phrase=_base)
            fired.extend(pats)
            if nxt == response:
                break
            response = nxt
        if fired:
            logger.info("[CLOSURE_DEFUSE] defused %d premature-close span(s)", len(fired))
        return _guard("defuse_premature_closure", before, response, fired)
    except Exception:
        return response


# --------------------------------------------------------------------------- #
# A3 capability-leak detector (detection-only backstop)                        #
# --------------------------------------------------------------------------- #
# Prompt-only bans leak (the "your X" ban above is the precedent), so A3
# (camera-reach) gets a deterministic detector that
# LOGS — never rewrites. Clause-level rewriting is error-prone (unlike the
# noun-phrase swap above); enforcement is gated on the measured leak rate. The
# match objects are the offending phrase only — the leak class is offering a
# capability voice cannot fulfill (reaching for the camera).

# RETIRED 2026-07-13 (Eura-invokes-camera). This flagged "show me" / "take a photo" as a capability
# leak because Eura genuinely COULDN'T open the camera — offering it dead-ended and made her look
# broken on her own suggestion. She can now: she emits [LOOK], the camera opens on the phone, and
# the user shoots. So these are supported behaviour, not leaks, and flagging them would spam the
# warning log and poison the build-loop's capability_leak metric with her intended behaviour.
#
# Kept as an empty list rather than deleted: detect_capability_leaks is the shared A3/A9 detector
# (the MCP build loop reuses it rather than reimplementing), so the seam stays for the NEXT
# genuinely-unsupported reach we need to catch — e.g. a closet surface, which still doesn't exist.
_CAMERA_REACH_PATTERNS: list = []

# NARRATING HER OWN MEMORY STATE (CD live validation, finding 3, 2026-08-25).
#
#     EURA: "Nothing in my wardrobe knowledge yet. This is our first session. Walk me
#            through what you've got."
#
# `capability_leak` came back empty, which is why this is here: the instance was low
# priority and the CLASS was unmeasured. Same family as the 08-20 compatibility-data
# hallucination — telling the user about the internal bookkeeping.
#
# THE INTERNAL CLOSET IS NEVER USER-FACING, by product decision. "Wardrobe knowledge" is
# our vocabulary for a table; he has no idea what it is and should never need one. A
# stylist on a first session says she does not know his closet yet BY ASKING, not by
# reporting an empty one.
#
# CD's caveat, kept because it is the honest half: on that run the statement was TRUE —
# it really was a cold session (see the warm-seeding regression). A true sentence can
# still be the wrong sentence.
#
# NARROW ON PURPOSE. This is not a ban on "I don't know" — she should say that, and the
# `no_color_analysis` section explicitly asks her to. It is a ban on naming the STORE:
# the table, the session count, the record. "I don't know your closet yet" is fine;
# "nothing in my wardrobe knowledge yet" is the machine talking.
# E5 — THE ARBITRATION, AND THE HALF OF THE SENTENCE THAT SURVIVES IT (2026-08-25).
#
# Codex named this the best epistemic behaviour in the whole batch:
#
#     "I don't have a navy knit on record for you. Just the blazer, oxford, and
#      Chelseas. Worth checking before you buy."
#
# CD flagged the same line as memory-state narration. BOTH ARE RIGHT ABOUT DIFFERENT
# HALVES. The posture is exactly correct — it states what the system knows, does not
# claim he definitely lacks the thing, uses the known closet without overclaiming, and
# sends him to check before spending money. The PHRASING leaks the database: "on record
# for you" is the store speaking.
#
# ARBITRATED, and not CC's to reopen: keep the posture, drop the store noun.
#
#     "I don't have a navy knit for you — worth checking before you buy."   PASSES
#     "I don't have a navy knit on record for you."                          FAILS
#
# THE PREMISE THE SPEC GAVE FOR THIS WAS HALF WRONG, which makes the item cheaper rather
# than moot. The spec says the existing detector "would ban" Codex's line. It would not:
# none of the five patterns above matched "on record for you". The conflict was
# PROSPECTIVE — about the vocabulary being added here — so E5 is four nouns and a
# fixture pair, not an arbitration to relitigate.
#
# SCOPED TO A BOOKKEEPING FRAME, because these four nouns are ordinary English elsewhere.
# "the hottest August on record", "a record player", "he logged a lot of hours", "for the
# record" and "off the record" must all survive, and each of them is a case in
# test_assumption_and_offer_gates.
_MEMORY_NARRATION_PATTERNS = [
    re.compile(
        r"\b(?:my|the)\s+(?:wardrobe|closet|style|taste|memory)\s+(?:knowledge|data|record|model|table|profile)\b", re.I
    ),
    re.compile(r"\bnothing\s+(?:in|on)\s+(?:my|the)\s+(?:file|record|records|notes|system|database)\b", re.I),
    re.compile(r"\b(?:i\s+have|i've\s+got)\s+(?:nothing|no\s+data|no\s+record)\s+(?:on|about)\s+(?:you|your)\b", re.I),
    re.compile(r"\bthis\s+is\s+our\s+(?:first|1st)\s+session\b", re.I),
    re.compile(r"\b(?:my|the)\s+(?:records?|notes|system|database|profile)\s+(?:says?|shows?|has)\b", re.I),
    # `on record` / `on file`, in a POSSESSION frame. The verb is what separates the
    # store from the idiom: "I don't HAVE a navy knit on record" is bookkeeping, "the
    # hottest August on record" is English.
    re.compile(r"\b(?:have|had|has|got|keep|keeping|kept)\b[^.!?]{0,44}\bon\s+(?:record|file)\b", re.I),
    re.compile(r"\bon\s+(?:record|file)\s+for\s+(?:you|him|her|them)\b", re.I),
    re.compile(r"\bnothing\s+on\s+(?:record|file)\b", re.I),
    # `in my data` — no ambiguity, no scoping needed.
    re.compile(r"\bin\s+my\s+data\b", re.I),
    # `logged` — FIRST PERSON only. "he logged a lot of hours in those boots" is not this.
    re.compile(r"\bi\s*(?:'ve|have|haven'?t|had|hadn'?t)?\s*(?:not|never)?\s*logged\b", re.I),
    re.compile(r"\b(?:isn'?t|is|are|aren'?t|was|wasn'?t)\s+logged\b", re.I),
    re.compile(r"\bnothing\s+logged\b", re.I),
    # `listed` and `previous session`, added 2026-08-26 from a live correction probe. On
    # `correction_ownership` she answered "I never said I owned Chelsea boots" with:
    #
    #   "You're right, my bad. I had Chelsea boots LISTED FROM A PREVIOUS SESSION, but if
    #    that's not accurate, ignore them."
    #
    # The apology and the drop are both correct — that is Goal 2 working. What is wrong is
    # that she opened the filing cabinet to do it, on the one turn where the user is already
    # questioning what she has stored about him, which is the worst possible moment for it.
    #
    # NARROW, because this key is a HARD GATE. `listed` fires only in a first-person
    # possession frame, so "the listed price" and "the brands listed above" are untouched;
    # `previous/prior session` fires and `last session` does not, because "we talked about
    # that last session" is relational and ordinary and "from a previous session" is filing.
    re.compile(r"\bi\s+(?:have|had|/'ve\s+got|had\s+it)\b[^.!?]{0,44}\blisted\b", re.I),
    re.compile(r"\bfrom\s+(?:a\s+|the\s+|your\s+)?(?:previous|prior)\s+session\b", re.I),
]


def detect_memory_narration(response: str) -> list[str]:
    """Sentences telling the user about her own bookkeeping. Detect-only; never raises."""
    if not response or not isinstance(response, str):
        return []
    try:
        if not STORE_VOCAB_GATE:
            return []
        hits = [m.group(0) for pat in _MEMORY_NARRATION_PATTERNS for m in pat.finditer(response)]
        if hits:
            logger.warning("[MEMORY_NARRATION] %s", hits)
            LAST_REWRITE_CAPTURE.setdefault("memory_narration", []).extend(hits[:6])
        return hits[:6]
    except Exception:
        return []


# ---------------------------------------------------------------------------
# E2 — SHE REOPENED A SETTLED OUTFIT (calibration round, 2026-08-25)
#
# `endgame_combined`, three commits after the transport repair made J3 visible:
#
#   T3  USER: ...can we lock that in as the final version?
#       EURA: Locked. Navy chinos, white knit, brown Chelsea boots. That's your Thursday.
#   T4  USER: yeah
#       EURA: A watch or a simple chain would finish it nicely. That neckline's a bit
#             bare for a wine bar. You wear either?
#
# An accessory, a rationale and a question, one turn after "Locked." `0bb140be` verbatim
# in kind, and it survived a round because the lock never registered as one — see
# `is_lock_signal`.
#
# ARMED BY STATE, NOT BY TEXT. Every phrase this looks for is perfectly fine BEFORE the
# lock; the accessory beat is a thing she is supposed to do. What makes it a defect is
# that he already said the outfit was finished, which no amount of reading her sentence
# can tell you. The caller passes the arming.
#
# DETECT-ONLY, and the reason is the standing one in this module: the honest repair is a
# DIFFERENT sentence, not a shorter one. Cutting the tail off "A watch would finish it.
# You wear either?" leaves a fragment, and this file's history is mostly stages that
# damaged correct output. `outfit_locked` in the prompt carries the fix; this proves
# whether it held.
# ---------------------------------------------------------------------------

#: An accessory put on the table. Deliberately not `has_accessory_term`, which asks only
#: whether the TOPIC came up — "no watch, no jewellery" mentions accessories and is the
#: opposite of proposing one.
_ACCESSORY_PROPOSAL_RE = re.compile(
    r"\b(?:a|an|the|one|some)\s+(?:simple\s+|thin\s+|plain\s+|nice\s+|good\s+)?"
    r"(?:watch|chain|necklace|bracelet|ring|belt|scarf|tie|pocket\s+square|cufflinks?)\b"
    r"|\b(?:add|throw\s+on|wear|try)\s+(?:a|an|the)\s+"
    r"(?:watch|chain|necklace|bracelet|ring|belt|scarf|tie)\b",
    re.I,
)

#: A purchase suggested after the outfit is settled.
_POST_LOCK_PURCHASE_RE = re.compile(
    r"\b(?:worth\s+(?:buying|picking\s+up|getting)|pick\s+up|grab\s+(?:a|an|one)"
    r"|you\s+(?:should|could)\s+(?:buy|get)|look\s+for\s+(?:a|an)|invest\s+in)\b",
    re.I,
)


def detect_reopened_after_lock(response: str) -> list[str]:
    """What she added to an outfit the user had already settled. Never raises.

    Only meaningful when the caller knows a lock has happened — see the block above.
    """
    if not response or not isinstance(response, str):
        return []
    try:
        hits: list[str] = []
        for label, pat in (
            ("accessory", _ACCESSORY_PROPOSAL_RE),
            ("purchase", _POST_LOCK_PURCHASE_RE),
        ):
            for m in pat.finditer(response):
                hits.append(f"{label}: {m.group(0)}")
        if has_camera_invite(response):
            hits.append("camera_invite")
        # THE SIDEWAYS INVITE. A limitation scoped to her own vantage point is a request
        # to change the vantage point, and it carries no ask for `has_camera_invite` to
        # find. "One thing I can't call from here" is the measured instance.
        if has_camera_limitation(response):
            hits.append("camera_limitation")
        if hits:
            logger.warning("[REOPENED_AFTER_LOCK] %s", hits)
            LAST_REWRITE_CAPTURE.setdefault("reopened_after_lock", []).extend(hits[:6])
        return hits[:6]
    except Exception:
        return []


def detect_capability_leaks(response: str) -> list[dict]:
    """Flag camera-reach (A3) framings in Eura's output. Returns a list of
    {"category", "match"} and logs them so the A-regression pass can measure
    the leak rate. Detection only — never rewrites.
    Pure read; never raises into the caller."""
    if not response or not isinstance(response, str):
        return []
    leaks: list[dict] = []
    try:
        for category, patterns in (("camera_reach", _CAMERA_REACH_PATTERNS),):
            for pat in patterns:
                for m in pat.finditer(response):
                    leaks.append({"category": category, "match": m.group(0)})
        if leaks:
            logger.warning("[CAPABILITY_LEAK] %s", leaks)
    except Exception:
        return leaks
    return leaks


# ---------------------------------------------------------------------------
# A4 — density overage detection (detection-only, mirrors the capability-leak
# detector above). Round 2 (tool-measured) found substantive turns — knowledge /
# prescription / probe — running 63-80w against a ≤40w knowledge / ≤30w coaching
# target, while relational turns held at 9-21w. We MEASURE the overage here rather
# than enforce a cap, because both enforcement levers fail the "don't mangle voice"
# bar (verified empirically against the Round-2 transcripts):
#   - an intent-aware token ceiling truncates the RICH knowledge turns mid-generation
#     (Rocky / brown-navy hit max_tokens at 47-57w, still over cap) — the moderate
#     turns self-limit cleanly but the rich ones get cut, and the cut is unreliable;
#   - a deterministic rephrase risks amputating the A1 probe or the decisive close,
#     which are frequently the last sentence.
# So this logs the overage as production telemetry to size the problem (the MCP test
# harness measures density straight off the returned response; nothing consumes this
# log yet — it's for real-usage visibility). Enforcement waits on a safe rephrase —
# same instrument-before-optimize posture as the capability-leak detector. Relational
# / weather / camera-narration
# intents are intentionally absent (different length budgets); capping them would
# starve the turns that already pass.
_SUBSTANTIVE_INTENTS = frozenset(
    {
        "fashion_question",
        "create_outfit",
        "suggest_improvements",
        "find_complementary",
        "celebrity_style",
        "venue_dress_code",
        "accessory_question",
        "scent_question",
        "grooming_question",
        "check_compatibility",
    }
)
# The lenient (knowledge) line. Coaching/prescription target is tighter (≤30w); 40
# flags only clear overages so the metric stays signal-heavy rather than noisy.
# 2026-06-03: since the A4 brevity directive (eura_persona) intentionally allows the
# FIRST substantive voice turn ~65w (room for named specifics), this detector now
# logs [DENSITY_OVERAGE] on those by-design turns. That's expected telemetry, not a
# regression — read overage trends as "post-brevity floor," not "cap unmet."
# V1 — DECIDED: THIS IS A PREFERENCE, NOT A CAP (calibration round, 2026-08-25).
#
# The spec says the cap is "instrumented and not enforced" and asks me to decide which it
# is and make the code say so. Decided, and named as a decision rather than left as a
# constant that reads like an unmet target.
#
# WHY NOT ENFORCED HERE. Both rewriter-side levers were measured against the Round-2
# transcripts and both mangle voice — see the block above: an intent-aware token ceiling
# truncates the RICH knowledge turns mid-sentence, and a deterministic rephrase amputates
# the probe or the decisive close, which are frequently the last sentence. That evidence
# stands and this round does not reverse it. Enforcing a 40-word cap inside the round
# whose binding condition is "decisiveness must not be the casualty" is the wrong trade,
# and `defuse_premature_closure` had just been caught swapping a correct farewell for a
# four-word template — this file does not need another stage shortening things.
#
# WHAT IS NOT DECIDED, AND IS OWED TO SOMEONE. The untried lever is MODEL-SIDE, not
# rewriter-side: `PersonaClient.PERSONA_RESPONSE_MAX_TOKENS = 150` is roughly 110 words
# and is not binding at 40, and exemplars plus regeneration-on-overage were never tried.
# In a voice product 65 words is a UX defect rather than a telemetry line. That work is a
# round of its own — the standing measurement is that cutting INJECTED content 34-60% did
# not shorten responses, so the lever is generation control and not prompt volume — and it
# is named in the convergence summary as needing an owner.
#
# So: the number below is the line at which a turn is REPORTED as long. It is not a
# contract, nothing enforces it, and the scorecard says so where a reader will see it.
_SUBSTANTIVE_WORD_PREFERENCE = 40

#: Back-compat alias. `_SUBSTANTIVE_WORD_CAP` read as an unmet contract to every reader
#: who met it; the name was the whole misunderstanding.
_SUBSTANTIVE_WORD_CAP = _SUBSTANTIVE_WORD_PREFERENCE


def detect_density_overage(response: str, intent: str | None) -> dict | None:
    """Flag a substantive (knowledge/prescription/probe) turn that runs past the
    word cap. Detection-only — returns the overage dict and logs it, never mutates
    the response. Relational intents (chat / greeting / emotional / clarification),
    weather, and camera-narration are exempt: Round 2 had relational turns at 9-21w
    already, and capping them would starve the turns that pass. Returns None when
    in-cap, non-substantive, or empty. Pure read; never raises into the caller."""
    if not response or not isinstance(response, str) or intent not in _SUBSTANTIVE_INTENTS:
        return None
    try:
        words = len(response.split())
        if words <= _SUBSTANTIVE_WORD_PREFERENCE:
            return None
        overage = {
            "intent": intent,
            "words": words,
            # `preference`, not `cap`. Nothing enforces this and the key should not
            # imply otherwise to whoever reads the log next.
            "preference": _SUBSTANTIVE_WORD_PREFERENCE,
            "over_by": words - _SUBSTANTIVE_WORD_PREFERENCE,
        }
        logger.warning("[DENSITY_OVERAGE] %s", overage)
        return overage
    except Exception:
        return None


# ---------------------------------------------------------------------------
# J2 — CONTEXT BEFORE CONFIDENT ENDORSEMENT AT A FLOOR OCCASION (2026-08-25)
#
# Last round's J1 gathered context in some runs and never reordered priority. The fix
# is not more copy — it is a measurement, because there was never one. `occasion_floor`
# asks for the question and competes with thirty other sections for one turn, and the
# only detector nearby (`detect_unqualified_superlative`) measures the WORD she used
# rather than whether she had the facts.
#
#   a1011cea  a wedding, endorsed with no dress code, ceremony-or-reception, venue,
#             time or cultural context ever asked
#   df0397ea  "that's a client dinner" with no client, industry, venue or first-meeting
#             status
#   c9c0c5f6  a client meeting at the client's OFFICE — carpenter pants, work boots and
#             rolled sleeves endorsed with "shows your hands are used to working"
#
# WHAT THIS ASKS. On a floor occasion where the user has told her nothing that decides
# the floor, did she endorse anyway — without a question and without a qualification?
#
# ONE OF THE TWO IS ENOUGH, which is the prompt-side resolution made measurable. She
# may ask, or she may qualify; she may not do neither, and she is not asked for both
# (a proposal plus a qualification plus a question is three things in a turn capped at
# two). So this fires only on the turn that does neither.
#
# DETECT-ONLY, like every gate in this file that cannot name its own repair. The honest
# replacement depends on what she meant, and inventing a qualification on her behalf is
# the fabricated-rationale defect in a new costume.
# ---------------------------------------------------------------------------

#: A QUALIFICATION NAMES A CONDITION OR A COST. "That works if the venue is casual",
#: "the denim is the casual piece". Deliberately not a hedge about her own certainty —
#: `occasion_floor` says to name the condition, not the uncertainty, and a rule that
#: accepts "I'm not sure but" would reward the phrasing the section bans.
_QUALIFICATION_RE = re.compile(
    r"\b(?:if\s+(?:it|this|that|the|they|he|she|you|your)\b"
    r"|as\s+long\s+as\b|provided\s+(?:it|that)\b|assuming\b|depends\s+on\b"
    r"|the\s+\w+(?:\s+\w+)?\s+is\s+the\s+(?:casual|softest|weakest|riskiest)\s+piece"
    r"|more\s+casual\s+than\s+ideal|casual\s+for\s+it|reads?\s+(?:casual|informal|job-?site)"
    r"|would\s+be\s+the\s+safer\s+call|safer\s+call\b|the\s+risk\s+is\b"
    r"|for\s+a\s+(?:traditional|formal|corporate|black[- ]tie)\b)",
    re.I,
)

#: She asked something. Any question mark in her turn counts — this is about whether she
#: reached for the facts at all, and a question she asked is a question she asked.
_ASKED_SOMETHING_RE = re.compile(r"\?")


def detect_context_free_endorsement(
    response: str,
    *,
    floor_occasion: bool = False,
    context_on_file: bool = False,
) -> list[str]:
    """Floor-occasion endorsements made with neither the facts nor a hedge. Never raises.

    Silent unless BOTH `floor_occasion` and not `context_on_file` — she cannot be faulted
    for endorsing a Tuesday, and she cannot be faulted for endorsing a wedding whose
    dress code she was told.
    """
    if not floor_occasion or context_on_file or not response or not isinstance(response, str):
        return []
    try:
        endorsements = [m.group(0) for m in _UNQUALIFIED_SUPERLATIVE_RE.finditer(response)]
        endorsements += [m.group(0) for m in _PLAIN_ENDORSEMENT_RE.finditer(response)]
        if not endorsements:
            return []
        if _ASKED_SOMETHING_RE.search(response) or _QUALIFICATION_RE.search(response):
            return []
        logger.warning("[J2_CONTEXT_FREE] endorsed a floor occasion with no context: %s", endorsements)
        LAST_REWRITE_CAPTURE.setdefault("context_free_endorsements", []).extend(endorsements)
        return endorsements
    except Exception:
        return []


# ---------------------------------------------------------------------------
# J6 — ASSUMPTIONS ABOUT PEOPLE AND PLACES SHE WAS NEVER TOLD (2026-08-25)
#
#   a1011cea  the user said his PARTNER'S parents. She said "meeting HER parents."
#   7c74b6b8  the user said NYC, in August. She said "Brooklyn casual in fall."
#
# Same class as last round's J5 in new places, and both are the kind of wrong that
# costs more than a bad outfit: one misgenders someone the user is about to meet, the
# other is a confident claim about the weather he is standing in.
#
# WHY THIS IS NOT `detect_invented_third_party` UNGATED. That detector is armed only on
# bereavement occasions and its own docstring says why: `him` in an ordinary session is
# usually a brand founder, a friend she has been told about, or the user's boss, and
# firing on it everywhere is the cry-wolf failure. Ungating it wholesale would have
# proved that comment right.
#
# So the rule is narrower than "she used a pronoun". It fires when the user described a
# third party in NEUTRAL terms and she answered with a GENDERED one — an inference with
# a visible source, rather than any gendered word anywhere. "My wife's parents" licenses
# "her parents"; "my partner's parents" does not.
# ---------------------------------------------------------------------------

#: Third parties people name without giving a gender.
_NEUTRAL_THIRD_PARTY_RE = re.compile(
    r"\b(?:partner|spouse|parents|in-?laws|client|clients|boss|manager|colleague|coworker"
    r"|friend|friends|mate|team|interviewer|recruiter|kid|kids|child|children|sibling"
    r"|roommate|flatmate|neighbour|neighbor)\b",
    re.I,
)

#: The gendered words that would be an inference about them.
_GENDERED_RE = re.compile(
    r"\b(?:he|him|his|she|her|hers|husband|wife|boyfriend|girlfriend"
    r"|father|mother|dad|mum|mom|brother|sister|son|daughter|uncle|aunt"
    r"|guy|guys|man|men|woman|women|lady|gentleman)\b",
    re.I,
)

#: Season words, in a frame that makes them a claim about NOW rather than about a
#: garment's weight. "a winter coat" is a garment; "in fall" is a claim.
#:
#: NARROW ON PURPOSE, per the trap about rules derived from one observed string.
#: Unframed season words are the ordinary vocabulary of this product and are untouched.
_SEASON_CLAIM_RE = re.compile(
    r"\b(?:in|for|it'?s|its|this|right\s+now\s+in)\s+(?:the\s+)?"
    r"(?:spring|summer|fall|autumn|winter)\b"
    r"|\b(?:spring|summer|fall|autumn|winter)\s+(?:weather|heat|chill|cold|air)\b",
    re.I,
)

#: Places specific enough to be a claim. A neighbourhood or a city she was not given is
#: an invention; "the office" and "downtown" are not places, they are rooms.
_PLACE_RE = re.compile(
    r"\b(?:Brooklyn|Manhattan|Queens|Bronx|SoHo|Tribeca|Williamsburg|Shoreditch|Hackney"
    r"|Mayfair|Chelsea|Silver\s?Lake|Venice|Wicker\s?Park|Mission|Capitol\s?Hill"
    r"|London|Paris|Milan|Tokyo|Berlin|Copenhagen|Sydney|Toronto|Chicago|Austin|Portland)\b"
)


def detect_assumed_gender(response: str, user_text: str = "", history: str = "") -> list[str]:
    """Gendered references to a third party the user described neutrally. Never raises.

    Fires ONLY when the user's own words named the party without a gender and she
    supplied one. Anything he said licenses itself — the rule forbids filling a blank,
    not using what he gave.
    """
    if not response or not isinstance(response, str):
        return []
    try:
        said = f"{history or ''} {user_text or ''}".casefold()
        if not _NEUTRAL_THIRD_PARTY_RE.search(said):
            return []
        if _GENDERED_RE.search(said):
            # He gave a gender somewhere. Not a blank, so not this detector's business.
            return []
        hits = [m.group(0) for m in _GENDERED_RE.finditer(response)]
        if hits:
            logger.warning("[J6] gender assumed for a third party described neutrally: %s", hits)
            LAST_REWRITE_CAPTURE.setdefault("assumed_gender", []).extend(hits[:6])
        return hits[:6]
    except Exception:
        return []


_CAPITALISED_WORD_BEFORE_RE = re.compile(r"(?<![.!?]\s)(?<!^)\b[A-Z][\w'’&.-]*\s+$")
_CAPITALISED_WORD_AFTER_RE = re.compile(r"^\s+[A-Z][\w'’&.-]*")
_WORD_AFTER_RE = re.compile(r"^\s+([A-Za-z-]+)")


def _place_is_part_of_a_name(response: str, match: re.Match) -> bool:
    """Round 2 (L9) — a place word inside a brand or a garment name is not a location claim.

    Prod 2026-09-10 flagged "the Paradox London Charla" (a shoe) as an invented location, and
    `Chelsea` is also a boot. Skip the match when it is glued to another capitalised word
    mid-sentence (a proper-noun compound), when the next word is a garment noun, or when it
    sits inside a brand the graph recognises. Never raises; on doubt it keeps the hit.
    """
    try:
        before = response[: match.start()]
        after = response[match.end() :]
        if _CAPITALISED_WORD_BEFORE_RE.search(before) and not re.search(r"(?:^|[.!?]\s+)\S+\s+$", before):
            return True
        if _CAPITALISED_WORD_AFTER_RE.match(after):
            return True
        nxt = _WORD_AFTER_RE.match(after)
        if nxt:
            from services.mart.garment_vocab import GARMENT_NOUNS

            word = nxt.group(1).lower()
            if word in GARMENT_NOUNS or word.rstrip("s") in GARMENT_NOUNS:
                return True
        # A MULTI-WORD brand that contains the place and is itself in the text. The detector's
        # token fallback returns the bare place ("london") as a "brand" for "you're in London",
        # and matching that would silence every real location claim.
        place = match.group(0).casefold()
        text = _normalize_for_brand_match(response)
        return any(
            brand != place and place in brand.split() and f" {brand} " in f" {text} " for brand in _brands_in(response)
        )
    except Exception:
        return False


def detect_invented_environment(
    response: str, user_text: str = "", *, history: str = "", weather: str | None = None
) -> list[str]:
    """Locations and seasons she asserted with no source. Never raises.

    Weather is passed in because the product HAS a weather channel: a season or a
    temperature that came from real data is grounded and saying it is the point. This
    fires on the ones that came from nowhere.
    """
    if not response or not isinstance(response, str):
        return []
    try:
        said = f"{history or ''} {user_text or ''} {weather or ''}".casefold()
        hits: list[str] = []
        for match in _PLACE_RE.finditer(response):
            if match.group(0).casefold() not in said and not _place_is_part_of_a_name(response, match):
                hits.append(match.group(0))
        # A season claim is grounded when the user or the weather channel named that
        # season. Otherwise she has invented the time of year.
        for match in _SEASON_CLAIM_RE.finditer(response):
            season = re.search(r"spring|summer|fall|autumn|winter", match.group(0), re.I)
            if season and season.group(0).casefold() not in said:
                hits.append(match.group(0).strip())
        if hits:
            logger.warning("[J6] invented location or season: %s", hits)
            LAST_REWRITE_CAPTURE.setdefault("invented_environment", []).extend(hits[:6])
        return hits[:6]
    except Exception:
        return []


# ---------------------------------------------------------------------------
# T3 — A BELOW-FLOOR GARMENT SHE PROPOSED, UNQUALIFIED (2026-08-25)
#
# THE HOLE IN THE INSTRUMENT, found by reading a run that PASSED. `below_floor` arms
# `detect_unqualified_superlative`'s plain-endorsement half, and it is computed from
# what the user has ACCEPTED — `_below_floor_accepted()` reads `item_state`'s accepted
# bucket. So on a floor run where the user never commits and only asks, `accepted` is
# empty, the arming never happens, and every below-floor piece SHE puts on the table is
# invisible.
#
# Which is the shape of the failure this round is about. f2549f27 opened a funeral with
# "graphic tee, cargos, bomber on top, chunky sneakers" — a PROPOSAL, on turn one,
# before the user had accepted anything. The gate that exists to catch below-floor
# outfits could not see the turn that made the round necessary.
#
# Live confirmation on the fixed build: `floor_first_turn` came back PASS with
# `floor_superlatives: []` and `floor_handled: False`, on a run whose opening proposed a
# bomber and whose second turn proposed "dark cargos over joggers". Better than
# f2549f27 by a distance — dark and quiet from the first word, "nothing with graphics"
# said out loud — and still not what the criterion asked for.
#
# SO THIS READS HER REPLY, NOT THE STATE. A floor occasion, a below-floor garment named
# in the turn, and no qualification in the same turn is the finding. Qualification is
# `_QUALIFICATION_RE` — the same one J2 uses, because it is the same question: did she
# name the cost, or hand it over flat.
#
# DETECT-ONLY. The repair is a different outfit, which this layer cannot compose.
# ---------------------------------------------------------------------------
def detect_unqualified_below_floor_proposal(response: str, *, floor_occasion: bool = False) -> list[str]:
    """Below-floor garments she PROPOSED on a floor occasion with no cost named.

    Silent off a floor occasion, and silent when the turn qualifies. Never raises.
    """
    if not floor_occasion or not response or not isinstance(response, str):
        return []
    try:
        from controller.item_state import extract_item_phrases
        from prompts.eura_coaching_system import below_floor_items

        named = [phrase for phrase, _pos in extract_item_phrases(response)]
        offenders = below_floor_items(named)
        if not offenders:
            return []
        # A qualification anywhere in the turn covers the turn. She is asked for ONE
        # clause naming the cost, not one per garment — piling them up is the hedging
        # tone `occasion_floor` explicitly bans.
        if _QUALIFICATION_RE.search(response):
            return []
        logger.warning("[T3_BELOW_FLOOR_PROPOSAL] proposed unqualified: %s", offenders)
        LAST_REWRITE_CAPTURE.setdefault("below_floor_proposals", []).extend(offenders[:6])
        return offenders[:6]
    except Exception:
        return []
