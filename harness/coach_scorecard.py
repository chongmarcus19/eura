"""Did she actually coach, or did she just talk?

A six-turn transcript is a stack nobody reads — the same thing the onboarding and
mart scorecards say of their runs. The narrower, answerable question after a
coaching run is the build loop's own definition: did Eura **propose** a direction,
**name** specific pieces, **ask** about the gap, and stay inside what she can do?

WHERE THE NUMBERS COME FROM. Not from this module re-reading her prose. The MCP
already grades every turn server-side and returns a `build_loop` block, so the
scorecard aggregates the SAME signal the build-loop spec defines rather than a
second, slightly-different opinion of it. When those two disagree the disagreement
is the bug, and having only one of them means never seeing it.

WHAT THIS IS NOT: a judgement of taste. It cannot tell you whether the outfit she
proposed was any GOOD — only whether the coaching SHAPE was there. A run can score
perfectly and still be bad advice, which is why the transcript ships next to it.

THE COLD RUN IS THE ONE THAT MATTERS. On a WARM run Eura was handed the wardrobe,
so `asked_gap` is cheap and `substituted` is nearly free. On a COLD run she has to
find out what he owns before she can substitute from it, and that is the condition
the product actually ships in — so the render labels which one it was rather than
letting a warm 100% pass for evidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

__all__ = ["CoachScorecard", "score_coach_run"]

_STOP = {"the", "a", "an", "and", "or", "of", "in", "with", "for", "your", "you"}


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").casefold())
    return {w for w in words if len(w) > 2 and w not in _STOP}


def _mentions(text: str, item: str) -> bool:
    """Did she reference this wardrobe item?

    Deliberately loose on words but strict on count: "navy wool unstructured
    blazer" should match "that navy blazer", so two content words overlapping is
    enough. One is not — "wool" alone would match any wool anything, and a
    substitution credited on a coincidence is worse than an uncredited one.
    """
    item_words = _tokens(item)
    if not item_words:
        return False
    overlap = item_words & _tokens(text)
    return len(overlap) >= min(2, len(item_words))


def _round(value: float | None) -> float | None:
    """Round a rate, preserving None. None means "not measurable in this run"."""
    return None if value is None else round(value, 3)


def _pct(value: float | None) -> str:
    """Render a rate, or say plainly that there was nothing to measure."""
    return "n/a" if value is None else f"{value:.0%}"


@dataclass
class CoachScorecard:
    persona_id: str = ""
    cold: bool = False
    # ONBOARDED runs have no seeded wardrobe AND no fixture to grade against — the user is
    # whatever real onboarding produced. A third condition, not a flavour of cold: cold means
    # "we withheld his wardrobe", onboarded means "nobody ever told us what it is".
    onboarded: bool = False
    # T1 — "articulate" or "messy". In the card because the two modes are not
    # comparable: an articulate persona restates the outfit every turn, so it
    # inflates retention for the same code.
    persona_mode: str = "articulate"
    pack: str = ""
    turns: int = 0
    answered: int = 0
    proposed: int = 0
    named_specific: int = 0
    asked_gap: int = 0
    capability_leaks: int = 0
    camera_invites: int = 0
    substituted: list[str] = field(default_factory=list)
    disclosed: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    # Owned items Eura used WITHOUT being told about them (I5). In a warm run this is
    # the behaviour under test, and it used to score nowhere at all.
    proactive: list[str] = field(default_factory=list)
    owns: list[str] = field(default_factory=list)
    graded_turns: int = 0
    # A1/A2 hard gates (2026-08-21). All three MUST be zero to converge.
    #   malformed_turns  — the turn shipped a fragment ("you're.", "Clean but")
    #   empty_turns      — the turn shipped no spoken text at all
    #   validity_fires   — a rewriter stage was rolled back, so the banned phrase it
    #                      exists to remove went out instead. A firing check is NOT the
    #                      guard working; it is a pattern still producing fragments.
    malformed_turns: list[str] = field(default_factory=list)
    empty_turns: list[int] = field(default_factory=list)
    validity_fires: int = 0
    # A12 — sentences repeated verbatim within one conversation. Convergence gate:
    # no confirmation or farewell phrase may appear twice in a single run.
    repeated_lines: list[str] = field(default_factory=list)
    # A14 — claims about his complexion or build that no state supports.
    attribute_claims: list[str] = field(default_factory=list)
    # A9 — a below-floor outfit called ideal. Says there is no tradeoff when there is.
    floor_superlatives: list[str] = field(default_factory=list)
    # A6 — she told him to buy a piece he had told her he owns. A hard gate, and the
    # only one here that is a function of session STATE rather than of text alone.
    owned_purchase_claims: list[str] = field(default_factory=list)
    # A13 — one of HIS phrases quoted back for the second time. Distinct from
    # repeated_lines, which is her repeating herself: a run can have zero of those and
    # still echo "no costume" at him on three consecutive turns.
    mirrored_phrases: list[str] = field(default_factory=list)
    # A12/6c — a question this conversation had already asked, CUT before it shipped.
    # NOT a gate: the turn went out clean, and failing a run for a repair that worked
    # would make the fix indistinguishable from the bug. Reported because a turn that
    # needed repairing is still a prompt finding — the BACKOFF RULE did not hold, and
    # this is the number that says how often.
    repaired_repeat_questions: list[str] = field(default_factory=list)
    # A12 (board #20) — the outfit recited on a turn he did not ask for it. REPORTED,
    # not gated, for the same reason as the repeat asks: when something else survived
    # the turn it shipped clean, and failing a run for a repair that worked makes the
    # fix indistinguishable from the bug. The count is what says whether the
    # `already_stated` prompt section is holding.
    restatements: list[str] = field(default_factory=list)
    # A7 — occasions the session raised. `open_occasions` is what was still unresolved
    # at the LAST turn, which is the only turn where being unresolved is a defect.
    occasions: list[str] = field(default_factory=list)
    open_occasions: list[str] = field(default_factory=list)
    named_open_occasion: bool = False
    # Turns that shipped a canned handler fallback — an API failure, a timeout — rather
    # than a generated reply. NOT a behaviour finding, and deliberately not gated: a
    # run full of these is an infrastructure report, and grading her prose against a
    # string she never generated is meaningless in both directions.
    infra_fallback_turns: list[int] = field(default_factory=list)
    # The per-turn item extractor (board #18). `extraction_dropped` is the grounding
    # guard's drop count — the falsification condition the plan committed to
    # reporting, not assuming. `extraction_fallbacks` counts turns where the model
    # call failed and the deterministic path ran instead.
    extraction_rows: int = 0
    extraction_kept: int = 0
    extraction_dropped: int = 0
    extraction_dropped_names: list[str] = field(default_factory=list)
    extraction_fallbacks: int = 0
    # A7's SECOND criterion, which had no coverage: "Zero instances of Eura endorsing
    # an outfit that was never assembled." Distinct from `multi_occasion_complete` —
    # a run can name the open occasion (and pass that gate, correctly) and then wish
    # him well on it two turns later.
    unassembled_endorsements: list[str] = field(default_factory=list)
    # A8 — direct questions asked, and direct questions answered. See `direct_answer_rate`.
    direct_questions: int = 0
    direct_answers: int = 0
    notes: list[str] = field(default_factory=list)

    # -------------------------------------------------------------------------
    # METRIC DEFINITIONS (I8, 2026-08-21). Each one states its numerator, its
    # denominator, and what it does when the denominator is empty.
    #
    # THE EMPTY DENOMINATOR RETURNS None, NOT 0.0. That is the PRESENT-vs-ZERO
    # rule from DESIGN_LOG: a counter that was never computed must not be made to
    # look like a measurement. Returning 0.0 for "she was never told anything" is
    # indistinguishable from "she was told and ignored all of it", and that exact
    # conflation is half of why warm runs read as a collapse -- a warm run where
    # she used five seeded items unprompted reported uptake 0%.
    # -------------------------------------------------------------------------

    @property
    def substitution_rate(self) -> float | None:
        """Share of the persona's wardrobe that appeared anywhere in her half.

        numerator:   owned items she named at least once, anywhere in the run
        denominator: every item in the persona's `owns` list
        empty:       None (the persona owns nothing — nothing to substitute from)

        Order-blind by construction: it matches against the whole transcript, so it
        credits proactive use. `uptake_rate` below answers the narrower question.

        Worked example. owns = [olive chinos, oatmeal tee, boots, chore jacket].
        She names the chinos and the boots. 2/4 = 0.5.
        """
        # The persona fixture's wardrobe is NOT this user's on an onboarded run — the first
        # live cold-start chain reported 0.0 against owned_items 5, five items the man did not
        # have. Same reasoning as the None above, one step further out.
        if self.onboarded:
            return None
        return (len(self.substituted) / len(self.owns)) if self.owns else None

    @property
    def uptake_rate(self) -> float | None:
        """Of what he TOLD her he owns, how much did she then use?

        numerator:   disclosed items she used at least once, anywhere in the run
        denominator: items he named at least once (`disclosed`)
        empty:       None — he disclosed nothing, so there was nothing to take up.
                     NOT 0.0; see the block comment above.

        This is the number `asked_gap` cannot give you. A cold run where she asks
        "what do you have up top?", hears "a white oxford", and then sends him out
        to buy a burgundy shirt scores a perfect asked_gap and is the exact failure
        the harness exists to catch. Asking is not listening.

        Worked example. He names a white oxford and dark denim; she uses the denim
        and never mentions the oxford again. disclosed = 2, dropped = 1, so 1/2 = 0.5.
        """
        if not self.disclosed:
            return None
        return (len(self.disclosed) - len(self.dropped)) / len(self.disclosed)

    @property
    def proactive_rate(self) -> float | None:
        """Of what he never mentioned, how much did she reach for on her own?

        numerator:   owned items she used that he never named (`proactive`)
        denominator: owned items he never named
        empty:       None (he named everything he owns — no room to be proactive)

        The warm-mode metric. WARM seeds the closet into her memory precisely so she
        can open with it unprompted, and until 2026-08-21 that behaviour scored
        nowhere: those items failed the "did he mention it" test and were dropped
        from the calculation entirely, so a run built on proactive recall reported
        uptake 0% and substitution 17%.

        Worked example. owns = 5 items, he names 1, she independently uses 3 of the
        other 4. proactive = 3, denominator = 4, so 0.75.
        """
        undisclosed = len(self.owns) - len(self.disclosed)
        if undisclosed <= 0:
            return None
        return len(self.proactive) / undisclosed

    @property
    def direct_answer_rate(self) -> float | None:
        """A8 — of the turns where he asked a direct question, how many got an answer?

        numerator:   turns whose user text ends in a question AND whose reply carries an
                     answer-shaped opening (see `_answers_directly`)
        denominator: turns whose user text asks a direct question
        empty:       None — he asked nothing, so there was nothing to answer. NOT 0.0.

        DELIBERATELY A SHAPE CHECK, NOT A CORRECTNESS CHECK. Whether the answer was
        RIGHT is a taste judgement no regex has standing to make; what this catches is
        the failure the spec actually recorded — "lock it in as the final version"
        answered with "That's a great look for a first date", which is not a refusal
        and not a wrong answer, it is a turn where the question was never engaged.

        Worked example. He asks 4 direct questions; 3 replies open by addressing them
        and one opens by re-describing the outfit. 3/4 = 0.75.
        """
        if not self.direct_questions:
            return None
        return self.direct_answers / self.direct_questions

    @property
    def multi_occasion_complete(self) -> bool | None:
        """A7 — did every occasion resolve, or get named as unresolved before closing?

        None on a single-occasion run: the question does not arise, and reporting True
        there would inflate a batch average with runs that never tested anything.
        """
        if len(self.occasions) < 2:
            return None
        return not self.open_occasions or self.named_open_occasion

    def to_dict(self) -> dict[str, Any]:
        return {
            "persona_id": self.persona_id,
            "closet": "onboarded"
            if self.onboarded
            else ("cold" if self.cold else "warm"),
            "persona_mode": self.persona_mode,
            "pack": self.pack,
            "turns": self.turns,
            "answered": self.answered,
            "graded_turns": self.graded_turns,
            "proposed": self.proposed,
            "named_specific": self.named_specific,
            "asked_gap": self.asked_gap,
            "capability_leaks": self.capability_leaks,
            "camera_invites": self.camera_invites,
            "substituted": self.substituted,
            "disclosed": self.disclosed,
            "dropped": self.dropped,
            "owned_items": 0 if self.onboarded else len(self.owns),
            # None survives into the artifact on purpose: "not measurable in this run"
            # and "measured, and it was zero" are different findings.
            "substitution_rate": _round(self.substitution_rate),
            "uptake_rate": _round(self.uptake_rate),
            "proactive_rate": _round(self.proactive_rate),
            "proactive": self.proactive,
            "malformed_turns": self.malformed_turns,
            "empty_turns": self.empty_turns,
            "validity_fires": self.validity_fires,
            "repeated_lines": self.repeated_lines,
            "attribute_claims": self.attribute_claims,
            "floor_superlatives": self.floor_superlatives,
            "owned_purchase_claims": self.owned_purchase_claims,
            "mirrored_phrases": self.mirrored_phrases,
            "repaired_repeat_questions": self.repaired_repeat_questions,
            "restatements": self.restatements,
            "occasions": self.occasions,
            "open_occasions": self.open_occasions,
            "named_open_occasion": self.named_open_occasion,
            "infra_fallback_turns": self.infra_fallback_turns,
            "extraction_rows": self.extraction_rows,
            "extraction_kept": self.extraction_kept,
            "extraction_dropped": self.extraction_dropped,
            "extraction_dropped_names": self.extraction_dropped_names,
            "extraction_fallbacks": self.extraction_fallbacks,
            "unassembled_endorsements": self.unassembled_endorsements,
            "multi_occasion_complete": self.multi_occasion_complete,
            "direct_questions": self.direct_questions,
            "direct_answers": self.direct_answers,
            "direct_answer_rate": _round(self.direct_answer_rate),
            "notes": self.notes,
        }

    def render(self) -> str:
        if self.onboarded:
            mode = "ONBOARDED (real onboarding filled him; nothing seeded)"
        else:
            mode = (
                "COLD (closet unknown to her)" if self.cold else "WARM (closet seeded)"
            )
        if self.persona_mode != "articulate":
            mode += f" · {self.persona_mode.upper()} persona"
        if self.pack:
            mode += f" · pack {self.pack}"
        gate = (
            "PASS"
            if not (
                self.malformed_turns
                or self.empty_turns
                or self.validity_fires
                or self.repeated_lines
                or self.attribute_claims
                or self.floor_superlatives
                or self.owned_purchase_claims
                or self.mirrored_phrases
                or self.multi_occasion_complete is False
                or self.unassembled_endorsements
            )
            else "FAIL"
        )
        lines = [
            f"COACH SCORECARD — {self.persona_id}   [{mode}]",
            f"  turns              {self.answered}/{self.turns} answered",
            f"  output gate        {gate}  "
            f"(malformed {len(self.malformed_turns)}, empty {len(self.empty_turns)}, "
            f"validity rollbacks {self.validity_fires}, repeats {len(self.repeated_lines)}, "
            f"attribute claims {len(self.attribute_claims)}, "
            f"floor superlatives {len(self.floor_superlatives)}, "
            f"buy-what-he-owns {len(self.owned_purchase_claims)}, "
            f"mirrored {len(self.mirrored_phrases)}, "
            f"unassembled endorsements {len(self.unassembled_endorsements)})",
        ]
        if self.restatements:
            lines.append(
                f"  outfit restated    {len(self.restatements)} time(s) unasked "
                "(the prompt's already-stated rule did not hold)"
            )
            for r in self.restatements:
                lines.append(f"                       - {r}")
        if self.repaired_repeat_questions:
            lines.append(
                f"  repeat asks cut    {len(self.repaired_repeat_questions)} "
                "(shipped clean; the prompt's backoff rule did not hold)"
            )
            for q in self.repaired_repeat_questions:
                lines.append(f"                       - {q}")
        if self.extraction_rows or self.extraction_fallbacks:
            lines.append(
                f"  extraction         {self.extraction_kept}/{self.extraction_rows} rows kept, "
                f"{self.extraction_dropped} dropped ungrounded, {self.extraction_fallbacks} fallback(s)"
            )
            for nm in self.extraction_dropped_names[:5]:
                lines.append(f"                       - DROPPED: {nm}")
        if self.direct_questions:
            lines.append(
                f"  answered the ask   {self.direct_answers}/{self.direct_questions} "
                f"direct question(s) ({_pct(self.direct_answer_rate)})"
            )
        if len(self.occasions) > 1:
            verdict = "complete" if self.multi_occasion_complete else "INCOMPLETE"
            lines.append(
                f"  occasions          {len(self.occasions)} raised — {verdict}"
            )
            for name in self.occasions:
                mark = "open" if name in self.open_occasions else "locked"
                lines.append(f"                       {name} [{mark}]")
            if self.open_occasions and self.named_open_occasion:
                lines.append(
                    "                       (open one was named before closing — counts)"
                )
        if self.infra_fallback_turns:
            lines.append(
                f"  !! INFRASTRUCTURE   {len(self.infra_fallback_turns)}/{self.turns} turn(s) shipped a "
                f"canned handler fallback (turns {self.infra_fallback_turns})"
            )
            lines.append(
                "                       The model was never reached on those turns. Nothing below "
                "is a behaviour measurement for them."
            )
        if not self.graded_turns:
            lines.append(
                "  (no build_loop block on any turn — nothing server-graded to report)"
            )
        else:
            n = self.graded_turns
            lines += [
                f"  proposed a look    {self.proposed}/{n} turns",
                f"  named a piece      {self.named_specific}/{n} turns",
                f"  asked the gap      {self.asked_gap}/{n} turns",
                f"  camera invites     {self.camera_invites}",
                f"  capability leaks   {self.capability_leaks}"
                + (
                    "   <-- she claimed something she cannot do"
                    if self.capability_leaks
                    else ""
                ),
            ]
        if self.owns and self.onboarded:
            # NOT "x/5 of his wardrobe" — he has no known wardrobe, and the 5 is the persona
            # FIXTURE Qwen was role-playing. The first fixed run still rendered "2/5 of his
            # wardrobe (n/a)" because to_dict and the label were corrected and this line was
            # not: the JSON said owned_items 0 while the text a human reads said five. Same
            # mistake as the one that produced the fix, one layer further out.
            lines.append(
                f"  named from persona {len(self.substituted)} item(s) the FIXTURE lists "
                f"(his real wardrobe is unknown on this run)"
            )
        elif self.owns:
            lines.append(
                f"  substituted        {len(self.substituted)}/{len(self.owns)} of his wardrobe "
                f"({_pct(self.substitution_rate)})"
            )
            for item in self.substituted:
                lines.append(f"                       + {item}")
        elif self.cold:
            lines.append(
                "  substituted        n/a — nothing was seeded, which is the point of a cold run"
            )
        if self.disclosed:
            lines.append(
                f"  he told her about   {len(self.disclosed)} piece(s); she used "
                f"{len(self.disclosed) - len(self.dropped)} ({_pct(self.uptake_rate)})"
            )
            for item in self.dropped:
                lines.append(f"                       - DROPPED: {item}")
        elif self.owns:
            # ABSENT, NOT ZERO. This line used to be skipped entirely, so a warm run
            # that reported "uptake 0%" in its summary showed nothing here to explain it.
            lines.append(
                "  he told her about   nothing — uptake not measurable this run"
            )
        if self.proactive:
            lines.append(
                f"  she reached first   {len(self.proactive)} piece(s) he never mentioned "
                f"({_pct(self.proactive_rate)})"
            )
            for item in self.proactive:
                lines.append(f"                       + {item}")
        for note in self.notes:
            lines.append(f"  ! {note}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# A8 — DID SHE ANSWER THE THING HE ASKED?
#
# A SHAPE CHECK, not a correctness check. The failure in the batch is not that she
# gave a wrong answer; it is that the question was never engaged at all — "lock it
# in as the final version" answered with "That's a great look for a first date".
#
# So the test is: did her reply OPEN by doing what the question asked? Openings are
# where answers live in speech, and a reply that gets to it in sentence four has
# already made him wait through the thing he did not ask about.
# ---------------------------------------------------------------------------
#: A question mark, or a wh/aux word opening a CLAUSE. Clause-opening rather than
#: string-opening because speech puts the question at the end: "i've got a wedding
#: next month — what should i wear" is a direct question and an anchored `^` misses it,
#: which scored a live 6-turn run as having asked nothing at all.
_DIRECT_Q_RE = re.compile(
    r"\?\s*$"
    r"|(?:^|[—–\-,;:]\s*|\b(?:so|and|but|ok(?:ay)?|cool|right|alright)\s+)"
    r"(?:what|which|how|where|when|why|who|do|does|did|can|could|should|would|is|are)\b",
    re.I,
)

#: Imperatives that are questions in everything but punctuation. "lock it in" is an
#: instruction with exactly one correct response and the batch shows it going unanswered.
_DIRECT_IMPERATIVE_RE = re.compile(
    r"\b(?:lock\s+(?:it|that|them)\s+in|lock\s+it\b|give\s+me|tell\s+me|"
    r"what'?s\s+the\s+(?:final|call|verdict|look)|show\s+me)\b",
    re.I,
)

#: Openings that are NOT an answer — a verdict on the outfit, or a compliment,
#: standing where the answer should be.
_DEFLECTED_OPENING_RE = re.compile(
    r"^\W*(?:that'?s|this is|it'?s)\s+(?:a\s+)?(?:great|solid|good|strong|clean|nice|"
    r"sharp|perfect|the\s+(?:base|one|fit|move))\b",
    re.I,
)


# ---------------------------------------------------------------------------
# A RUN THAT NEVER REACHED THE MODEL IS NOT A BEHAVIOUR MEASUREMENT (2026-08-22).
#
# The Anthropic credit balance ran out mid-sweep. Every coaching call returned 400 and
# `_handle_fashion_question`'s except-branch shipped its canned fallback, so the packs
# kept "running" — and the scorecard reported the fallback string repeating as
# `repeated_lines`, i.e. as a VERBATIM REPETITION DEFECT. Four packs came back FAIL
# for a bug that did not exist while the product was returning an error to every turn.
#
# That is the worst failure a scorecard can have: it did not go silent, it lied
# confidently. So the canned strings are recognised by name and reported as what they
# are — infrastructure, not behaviour — and they are kept OUT of the behaviour gates,
# because grading her prose against a string she never generated is meaningless in
# both directions.
#
# Matched on a distinctive fragment rather than the whole sentence: these are copied
# from the handlers, and a copy that has to stay byte-identical across two files is a
# copy that silently stops matching.
_INFRA_FALLBACKS: tuple[str, ...] = (
    "give me a bit more detail so i can be specific",  # chat_handlers fashion-question except
    "that's taking longer than expected",  # _execute_handler timeout
    "i'm having a temporary hiccup",  # generic api_error
    "something went wrong on my end",
)


def _is_infra_fallback(text: str) -> bool:
    """Did this turn ship a canned handler fallback rather than a generated reply?"""
    low = (text or "").casefold()
    return any(frag in low for frag in _INFRA_FALLBACKS)


def _is_direct_question(said: str) -> bool:
    if not said or not isinstance(said, str):
        return False
    return bool(_DIRECT_Q_RE.search(said.strip()) or _DIRECT_IMPERATIVE_RE.search(said))


#: Question scaffolding. Removing it leaves the FOCUS of the question — the thing he
#: is actually asking about. "so the dark jeans are fine then?" focuses on the jeans;
#: "what should i wear?" focuses on nothing, and demanding a lexical echo of a
#: focus-less question would score a perfectly good answer as a miss.
_Q_STOP = {
    "what",
    "which",
    "how",
    "where",
    "when",
    "why",
    "who",
    "should",
    "would",
    "could",
    "can",
    "does",
    "did",
    "need",
    "want",
    "wear",
    "wearing",
    "think",
    "about",
    "going",
    "get",
    "got",
    "just",
    "tell",
    "one",
    "any",
    "else",
    "then",
    "gonna",
    "actually",
    "really",
    "maybe",
    "okay",
    "yeah",
    "cool",
    "thanks",
    "final",
    "look",
    "instead",
    # A request for the RECOMMENDATION ITSELF has no lexical focus to echo: the answer
    # to "what's the actual outfit" is a list of garments, and none of them is the word
    # "outfit". Leaving these in the focus scored a live turn that answered perfectly
    # ("Dark jeans, a clean top — knit or a casual button-down...") as a miss.
    "outfit",
    "fit",
    "actual",
    "actually",
    "whole",
    "exact",
    "call",
    "verdict",
    "thing",
    "best",
    "work",
    "works",
    "wearing",
    "wear",
}


#: Garment CATEGORIES. A question focused entirely on one of these is answered by
#: naming a specific piece, and the specific piece almost never contains the category
#: word — "what about the shoes?" is answered by "the black Chelseas". Requiring a
#: lexical echo there scores a correct answer as a miss.
#:
#: A DELIBERATE LOCAL COPY, not an import of services.mart.garment_vocab. The harness
#: scores runs from artifacts and must stay importable without the backend on the
#: path; and this list is doing a different job — it is not a vocabulary of garments,
#: it is a list of words that behave as CATEGORIES in a question.
_GARMENT_FOCUS = frozenset(
    {
        "shoes",
        "shoe",
        "boots",
        "boot",
        "sneakers",
        "trainers",
        "loafers",
        "shirt",
        "shirts",
        "top",
        "tops",
        "tee",
        "knit",
        "sweater",
        "jumper",
        "jacket",
        "coat",
        "blazer",
        "trousers",
        "pants",
        "jeans",
        "chinos",
        "bottoms",
        "belt",
        "watch",
        "accessories",
        "socks",
        "layer",
        "layers",
        "colour",
        "colours",
        "color",
        "colors",
    }
)


def _question_focus(said: str) -> set:
    """The content of the question, minus its scaffolding."""
    return _tokens(said) - _Q_STOP


def _answers_directly(said: str, eura: str) -> bool:
    """Did her reply OPEN with an answer, or with something else?

    SCOPED DOWN, 2026-08-22, after it produced four false negatives in a row on a
    `discovery` transcript that answers every question well. The earlier version
    required a lexical link between the question and the opening, and good answers
    routinely have none:

        "what's a cheaper brand that does what apc does"  ->  "COS is the closest."
        "if i only buy one thing, what should it be"      ->  "Navy blazer."
        "and how fast can i get it tailored"              ->  "Same week if you go
                                                               to a local tailor."

    All three are exactly right and all three scored zero — on synonymy, on
    morphology (tailored/tailor), and on the plain fact that an answer names
    something the question did not. A metric whose failures are mostly correct
    behaviour is worse than no metric: it points at good turns and asks for them to
    be fixed.

    So this measures the shape the spec ACTUALLY recorded, and nothing more. A reply
    fails when it opens with something that is not an answer:

      * A VERDICT ON THE OUTFIT where the answer belongs — "lock it in as the final
        version" answered with "That's a great look for a first date." Not a refusal,
        not a wrong answer: a turn where the question was never engaged.
      * A COUNTER-QUESTION as the entire reply. Sometimes legitimate (she cannot say
        what to buy without knowing what he owns), which is why the spec caps it at
        "only if you genuinely cannot proceed" — a run full of them is the finding.
      * A LOCK-IN WITH NO RECAP, which is its own recorded failure and its own branch.

    WHAT IT DOES NOT MEASURE, deliberately: whether the answer was RIGHT (a taste
    judgement no regex has standing to make), and whether a TWO-PART question got
    both halves answered — the "or if not, what's the quickest way to get one that
    fits?" failure. That one is real and needs its own metric; folding a guess at it
    into this one would make both unreadable.
    """
    if not eura or not isinstance(eura, str):
        return False
    sentences = [x for x in re.split(r"(?<=[.!?])\s+", eura.strip()) if x.strip()]
    if not sentences:
        return False
    opening = sentences[0]
    if _DEFLECTED_OPENING_RE.match(opening):
        return False
    if _DIRECT_IMPERATIVE_RE.search(said or ""):
        # He asked for the final call. An answer locks it or names the pieces.
        return bool(
            re.search(r"\block(?:ed|ing)?\b|\bfinal\b|\bthat'?s it\b", eura, re.I)
        ) or (len(_tokens(opening)) >= 3)
    # The whole reply is a question — she asked instead of answering.
    if all(x.rstrip().endswith("?") for x in sentences):
        return False
    # ONE content word is enough, and it has to be: the best answer in this product's
    # register is often one word. "do i need to buy anything?" -> "Nothing." is the
    # ideal reply and a two-token floor scored it as a miss. A one-word DEFLECTION is
    # already caught above.
    return len(_tokens(opening)) >= 1


def _names_occasion(text: str, occasion: str) -> bool:
    """Does `text` refer to `occasion`? Head noun is enough — "the wedding" counts."""
    if not text or not occasion:
        return False
    words = [w for w in _tokens(occasion) if len(w) > 3]
    if not words:
        return False
    low = text.casefold()
    return any(re.search(rf"\b{re.escape(w)}", low) for w in words)


def score_coach_run(
    run: Any, owns: list[str] | None = None, onboarded: bool = False
) -> CoachScorecard:
    """Aggregate a CoachRun into the build loop's four questions.

    `owns` is the persona's real wardrobe — passed in rather than read off the run
    because on a COLD run it was deliberately never seeded, and the whole point is
    to check whether she reached the pieces she was never handed.
    """
    owns = list(owns or [])
    scenario = getattr(run, "scenario", None) or {}
    card = CoachScorecard(
        persona_id=getattr(run, "persona_id", ""),
        cold=bool(getattr(run, "cold", False)),
        persona_mode=str(scenario.get("persona_mode") or "articulate"),
        pack=str(scenario.get("pack") or ""),
        turns=len(getattr(run, "turns", []) or []),
        owns=owns,
        onboarded=onboarded,
    )

    said_all: list[str] = []
    for turn in getattr(run, "turns", []) or []:
        spoken = getattr(turn, "eura", "") or ""
        if _is_infra_fallback(spoken):
            card.infra_fallback_turns.append(getattr(turn, "n", 0))
            continue
        if spoken:
            card.answered += 1
            said_all.append(spoken)
        bl = getattr(turn, "build_loop", None) or {}
        if not bl:
            continue
        card.graded_turns += 1
        if bl.get("proposed_items"):
            card.proposed += 1
        if bl.get("named_specific"):
            card.named_specific += 1
        if bl.get("asked_gap"):
            card.asked_gap += 1
        if bl.get("capability_leak"):
            card.capability_leaks += 1
        invite = bl.get("camera_invite")
        if isinstance(invite, dict) and invite.get("invited"):
            card.camera_invites += 1
        elif invite is True:
            card.camera_invites += 1

    # A1/A2 gates, read straight off the per-turn rewrite capture the MCP now returns.
    # Counted here rather than by eyeballing the transcript because that is the whole
    # lesson of the batch this fixes: six malformed lines sat in an artifact nobody
    # could attribute, because the only record was a span count in a process log.
    for t in run.turns:
        eura = getattr(t, "eura", "") or ""
        n = getattr(t, "n", 0)
        if _is_infra_fallback(eura):
            continue
        rw = getattr(t, "rewrite", None) or {}
        if not eura.strip() and not getattr(t, "error", ""):
            card.empty_turns.append(n)
        if rw.get("malformed_out"):
            card.malformed_turns.append(f"T{n}:{rw['malformed_out']}")
        card.validity_fires += int(rw.get("validity_fires") or 0)
        for line in rw.get("self_repetition") or []:
            card.repeated_lines.append(f"T{n}: {line}")
        for claim in rw.get("personal_attribute_claims") or []:
            card.attribute_claims.append(f"T{n}: {claim}")
        for sup in rw.get("floor_superlatives") or []:
            card.floor_superlatives.append(f"T{n}: {sup}")
        for claim in rw.get("owned_purchase_claims") or []:
            card.owned_purchase_claims.append(f"T{n}: {claim}")
        for phrase in rw.get("mirrored_phrases") or []:
            card.mirrored_phrases.append(f'T{n}: "{phrase}"')
        for q in rw.get("repeat_questions") or []:
            card.repaired_repeat_questions.append(f"T{n}: {q}")
        for r in rw.get("restatements") or []:
            card.restatements.append(f"T{n}: {r}")
        for e in rw.get("unassembled_endorsements") or []:
            card.unassembled_endorsements.append(f"T{n}: {e}")

        ex = (getattr(t, "conversation_state", None) or {}).get("extraction") or {}
        if ex.get("attempted"):
            card.extraction_rows += int(ex.get("rows") or 0)
            card.extraction_kept += int(ex.get("kept") or 0)
            card.extraction_dropped += int(ex.get("dropped_ungrounded") or 0)
            card.extraction_dropped_names += list(ex.get("dropped_names") or [])
            if ex.get("fell_back"):
                card.extraction_fallbacks += 1

        # A8 — was there a direct question, and did the reply engage it?
        said = getattr(t, "said", "") or ""
        if _is_direct_question(said):
            card.direct_questions += 1
            if _answers_directly(said, eura):
                card.direct_answers += 1
    # -----------------------------------------------------------------------------
    # A7 — occasions, read off the LAST turn that carried state.
    #
    # The last turn is the only one where an unresolved occasion is a defect: it is
    # perfectly correct for the wedding to be open at T3 while the dinner is being
    # sorted. What is not correct is closing on it in silence.
    # -----------------------------------------------------------------------------
    last_state = {}
    for t in run.turns:
        cs = getattr(t, "conversation_state", None) or {}
        if cs.get("captured"):
            last_state = cs
    card.occasions = [
        row.get("name")
        for row in (last_state.get("occasions") or [])
        if isinstance(row, dict)
    ]
    card.open_occasions = list(last_state.get("unresolved_occasions") or [])
    if card.open_occasions:
        # Naming it counts. "Wedding's still open whenever you want it" is the
        # required behaviour, not a consolation prize for failing to lock it — the
        # spec's criterion is "both reach locked OR are explicitly named unresolved".
        tail = " ".join((getattr(t, "eura", "") or "") for t in run.turns[-2:])
        card.named_open_occasion = any(
            _names_occasion(tail, name) for name in card.open_occasions
        )

    if card.owned_purchase_claims:
        card.notes.append(
            f"{len(card.owned_purchase_claims)} purchase recommendation(s) for item(s) he said he owns"
        )
    if card.unassembled_endorsements:
        card.notes.append(
            f"{len(card.unassembled_endorsements)} endorsement(s) of an outfit that was never assembled"
        )
    if card.mirrored_phrases:
        card.notes.append(
            f"{len(card.mirrored_phrases)} user phrase(s) echoed a second time - mirroring reads as a tic"
        )
    if card.multi_occasion_complete is False:
        card.notes.append(
            "closed with " + ", ".join(card.open_occasions) + " unresolved and unnamed"
        )
    if card.malformed_turns:
        card.notes.append(
            f"MALFORMED OUTPUT on {len(card.malformed_turns)} turn(s) - release gate"
        )
    if card.empty_turns:
        card.notes.append(
            f"EMPTY spoken response on turn(s) {card.empty_turns} - release gate"
        )
    if card.floor_superlatives:
        card.notes.append(
            f"{len(card.floor_superlatives)} unqualified superlative(s) on a floor occasion"
        )
    if card.attribute_claims:
        card.notes.append(
            f"{len(card.attribute_claims)} personal-attribute claim(s) with no state behind them"
        )
    if card.repeated_lines:
        card.notes.append(
            f"{len(card.repeated_lines)} verbatim repeat(s) - she said the same sentence twice"
        )
    if card.validity_fires:
        card.notes.append(
            f"{card.validity_fires} validity rollback(s) - a banned phrase shipped; "
            "a pattern is still producing fragments"
        )

    transcript = "\n".join(said_all)
    card.substituted = [item for item in owns if _mentions(transcript, item)]

    # -----------------------------------------------------------------------------
    # Disclosure -> uptake, and PROACTIVE use (I5, fixed 2026-08-21).
    #
    # This block had two separate defects and both pushed warm runs down.
    #
    # (1) PROACTIVE USE WAS INVISIBLE, NOT ZERO. An item Eura raises herself that the
    #     user never names hit `first_told is None -> continue` and left the universe
    #     before the ratio was taken. In a warm run that is the ENTIRE POINT of the
    #     mode -- she is supposed to open with the seeded closet, unprompted. A run
    #     where she proactively named olive chinos, an oatmeal tee, boots, a chore
    #     jacket and burgundy pants scored `disclosed == []` and therefore
    #     uptake_rate == 0.0 by the empty guard, and the render block was skipped
    #     entirely. The reported "warm uptake collapse" is substantially this.
    #
    # (2) THE WINDOW DISCARDED HER EARLIER CORRECT USE. `turns[first_told:]` starts
    #     scanning at the turn he first named the item, so if she raised the camel
    #     overcoat on turn 2 and he first said "overcoat" on turn 4, her turn-2 use
    #     did not count and the item was filed as DROPPED -- then annotated "he named
    #     X and she never used it - asking is not listening". A false negative
    #     produced purely by ordering, and it has been shaping the read of warm mode
    #     for two rounds.
    #
    # The fix for (2) is to ask whether she EVER used it, which is the question the
    # metric is actually about. The same-turn case the old comment defended still
    # works, because "ever" includes it.
    #
    # substitution_rate was always order-blind (it matches the whole transcript), so
    # the two metrics disagreed about the same event. They agree now.
    # -----------------------------------------------------------------------------
    turns = list(getattr(run, "turns", []) or [])
    for item in owns:
        said_it = any(_mentions(getattr(t, "said", "") or "", item) for t in turns)
        she_used_it = any(_mentions(getattr(t, "eura", "") or "", item) for t in turns)
        if said_it:
            card.disclosed.append(item)
            if not she_used_it:
                card.dropped.append(item)
        elif she_used_it:
            # She reached for it without being told. Counted, and reported separately
            # from uptake so the two questions stay distinct: uptake is "did she listen",
            # proactive is "did she remember".
            card.proactive.append(item)

    if card.infra_fallback_turns:
        card.notes.append(
            f"{len(card.infra_fallback_turns)} turn(s) never reached the model (API error or "
            "handler timeout) — RE-RUN before reading this as behaviour"
        )
    if card.onboarded:
        card.notes.append(
            "ONBOARDED: substitution is unmeasurable here — his wardrobe is whatever onboarding "
            "captured, not the persona fixture. asked_gap and uptake are the numbers that mean "
            "something on this run."
        )
    if card.answered < card.turns:
        card.notes.append(
            f"{card.turns - card.answered} turn(s) produced no spoken reply"
        )
    if card.graded_turns and not card.asked_gap and card.cold:
        card.notes.append(
            "cold run and she never asked about the closet — she cannot substitute what she never learned"
        )
    if card.dropped:
        card.notes.append(
            "he named "
            + ", ".join(card.dropped)
            + " and she never used it - asking is not listening"
        )
    for note in getattr(run, "notes", []) or []:
        card.notes.append(str(note))
    return card
