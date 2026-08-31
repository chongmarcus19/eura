"""W2 — did the response address the speech act, or defend the verdict?

THE GOVERNING DEFECT, measured. "The pipeline privileges its outfit verdict over the
current speech act. Once THE CALL returns a verdict, downstream stages defend and close
that verdict regardless of what the user actually asked." Six symptoms, one disease — and
until now no number, only a hand count over five transcripts on three images.

WHY NOT `coach_scorecard._answers_directly`. That metric measures the SHAPE of a reply:
did she open with an answer rather than a deflection or a counter-question. It is a good
metric and it is a different question. It passes "and the shoes?" answered with a
confident paragraph about the jacket, because the paragraph opens with content. Its own
docstring carries the warning this module is built around: a metric whose failures are
mostly correct behaviour is worse than no metric. So this one is PER-ACT and asks for
EVIDENCE, not shape.

WHAT EACH ACT DEMANDS, from the plan:

    focal_query      address that garment, or state it is not visible
    change_request   name a change, or state plainly that nothing should change and why
    doubt            diagnose the doubt, not re-affirm
    rejection        engage the rejection, never approve-and-close
    (occasion scope) contain occasion reasoning — a MODIFIER, checked alongside the act

DELIBERATELY NOT MEASURED: whether the answer was RIGHT. That is a taste judgement no
regex has standing to make. This says whether she engaged the question he asked.

UNDER-FIRING IS THE CHOSEN FAILURE MODE. Every predicate here is permissive: anything
that plausibly addresses the act counts. A false PASS costs a missed finding; a false FAIL
points at a good turn and asks for it to be fixed, and a metric that does that gets
relaxed until it says nothing. The baseline is roughly 40% by hand — if this instrument
reports 95% on the same transcripts it is broken, and that is the check to run first.

Pure functions over spoken text plus the act. No I/O, never raises, no backend imports.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

__all__ = ["ACTS_MEASURED", "IntentAdherence", "addressed", "measure"]

#: The acts this module has an opinion about. Everything else is UNMEASURED rather than
#: passed — a turn we cannot grade must not inflate the pass rate, which is how
#: `subtask_coverage` came to read as complete on runs that covered nothing.
ACTS_MEASURED: frozenset[str] = frozenset(
    {"focal_query", "change_request", "doubt", "rejection"}
)

_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'"})


def _norm(text: str) -> str:
    return (text or "").translate(_APOSTROPHES).casefold()


def _singular(word: str) -> str:
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


#: SHE SAID SHE COULD NOT SEE IT. A valid answer to a focal query about an occluded
#: region, and the one W1 routes to — so it must count as addressed here, or W1's correct
#: behaviour would score as W2's failure.
_CANNOT_SEE_RE = re.compile(
    r"\b(?:can'?t|cannot|could\s?n'?t|didn'?t)\s+"
    r"(?:see|make\s+out|catch|get\s+a\s+(?:good\s+)?look)"
    r"|\bnot\s+(?:in|visible\s+in)\s+(?:the\s+)?(?:frame|shot|picture)"
    r"|\bshow\s+me\s+(?:again|the)\b"
    r"|\bout\s+of\s+frame\b",
    re.I,
)

#: A CHANGE, NAMED. Closed-class change verbs in the imperative or the conditional, or a
#: swap frame. This is the same verb class `coaching_keywords._CHANGE_REQUEST_RE` asks
#: with — one vocabulary for one question, in both directions.
_NAMES_A_CHANGE_RE = re.compile(
    r"\b(?:swap|switch|change|lose|drop|ditch|trade|sub)\b"
    r"|\b(?:go|try|reach)\s+(?:for|with)\b"
    r"|\btake\s+(?:it|them|that)\s+(?:up|down|off|out)\b"
    r"|\b(?:instead|rather\s+than|in\s+place\s+of)\b"
    r"|\bi'?d\s+(?:go|wear|put|pick)\b",
    re.I,
)

#: NOTHING SHOULD CHANGE, SAID PLAINLY. The other valid answer to a change request, and
#: the reason this is not simply "did she name a change": "leave it" is a real answer and
#: scoring it as a miss would push toward inventing changes, which is worse than the
#: defect. Requires a REASON clause — a bare "it's good" is the failure the plan names.
_NOTHING_CHANGES_RE = re.compile(
    r"\b(?:nothing|leave\s+it|keep\s+it|don'?t\s+(?:change|touch)|as\s+is|i\s+wouldn'?t)\b",
    re.I,
)
#: A REASON CLAUSE. `the \w+ (is|are)` covers the plural copula — the first draft had `is`
#: alone and scored "Nothing — the proportions ARE already right" as a non-answer, which is
#: a correct answer failed on a grammatical gap rather than on anything it said.
_HAS_REASON_RE = re.compile(
    r"\b(?:because|since|it'?s|that'?s|they'?re|the\s+\w+\s+(?:is|are)|already)\b", re.I
)

#: SHE RE-AFFIRMED. The doubt failure in one pattern: he says he is unsure and she agrees
#: with herself again. Bare approval with nothing diagnostic attached.
_AFFIRMATION_RE = re.compile(
    # Whole-outfit approval.
    r"\b(?:this\s+works|that\s+works|it\s+works|you'?re\s+good|looks?\s+(?:great|good|sharp|clean)"
    r"|i\s+like\s+it|it'?s\s+(?:working|good|great|solid|clean)|honestly[,?]?\s+this\s+is\s+working"
    r"|nothing\s+wrong\s+with)\b"
    # PER-GARMENT PRAISE, which is the same act one scope down and was missing. A fixture
    # caught it: "The graphic is doing exactly what it needs to" carries no whole-outfit
    # approval and is unmistakably praise, so it slipped through as a diagnosis. The 27-photo
    # audit shows this frame six times on the degraded family alone — it is the shape her
    # praise actually takes, not an edge case.
    #
    # NARROW ON PURPOSE. "doing a lot" is deliberately EXCLUDED: it reads as praise in
    # "the shirt is doing a lot of personality work" and as criticism in "the pattern is
    # doing a lot". An ambiguous member would make a genuine diagnosis score as a
    # re-affirmation, and a claim mis-read that way is a good turn failed.
    r"|\b(?:doing\s+(?:exactly\s+)?what\s+it\s+needs|doing\s+its\s+job|does\s+the\s+work"
    r"|carrying\s+(?:it|this|the\s+whole)|nails?\s+it|no\s+notes)\b"
    # F4 (2026-08-28) — THE `whats_carrying_it` FRAME, WHICH IS THE SAME CLASS AND WAS THE
    # HALF THAT ESCAPED. Not a list extension: `whats_carrying_it` is a verdict FIELD, and
    # restating it under doubt is positively attributing the look's success to a garment —
    # a re-affirmation with a garment's name on it. Run 8 shipped "The cargos are what's
    # holding this together" and run 12 "That overcoat is what's making this", and both
    # scored ADDRESSED because neither said "works". They are the same act as "carrying it",
    # which was already here, one verb apart.
    # THE CLEFT IS THE TELL, AND IT IS WHAT SEPARATES THIS FROM A PROBE. A re-affirmation puts
    # a subject in front of it — "the shirt IS what makes this", "that'S what's holding it" —
    # and an open question does not: "What makes this feel off to you?" is a probe and the
    # ruling permits it. Requiring the copula keeps them apart grammatically rather than by
    # guessing at the object, and requiring `this|it` as the object keeps "What's making YOU
    # unsure?" out too. Both tenses: the A4 rescore found "the shirt's what MAKES this" scored
    # as a pass beside six near-identical "what's MAKING it" turns that failed.
    r"|(?:'s|\bis|\bare|\bwas|\bwere)\s+what(?:'?s)?\s+(?:really\s+)?"
    r"(?:hold(?:s|ing)?|mak(?:es|ing)|pull(?:s|ing)?|ty(?:ing)|ties|sav(?:es|ing)|"
    r"anchor(?:s|ing)?|ground(?:s|ing)?|carr(?:ies|ying))\s+(?:this|it|the\s+whole\s+thing)\b"
    r"|\b(?:holds?|pulls?|ties?)\s+(?:this|it|the\s+whole\s+thing)\s+together\b",
    re.I,
)

#: F4 — AN ACCESSORY, BY PRODUCTION'S OWN SLOT TAXONOMY rather than by a list of nouns. The
#: class is "a garment whose slot is an accent or a head piece", and `slot_of` is the function
#: that answers it — the same one `look_state.scope_covers` and `_mentions` already use. Three
#: list extensions failed on the durability detector before it was rebuilt from a rule, and a
#: hand-written watch/bag/belt list here would be the fourth.
_ACCESSORY_SLOTS = frozenset({"accent", "head"})

#: SHE SUGGESTED SOMETHING. The verb frame that makes a noun a recommendation rather than an
#: observation — "add a watch", "I'd throw on a belt", "only thing I'd add".
_SUGGESTS_RE = re.compile(
    r"\b(?:add|throw\s+on|put\s+on|wear|grab|pick\s+up|finish\s+(?:it|this)\s+with"
    r"|would\s+(?:add|work|finish)|i'?d\s+add|only\s+thing|the\s+finishing\s+touch)\b",
    re.I,
)

#: SHE DIAGNOSED. Named a weak point, or asked what is wrong. Marcus's ruling permits both
#: — act when the image gives her something, probe when it does not — so both pass.
_DIAGNOSES_RE = re.compile(
    r"\b(?:what'?s?\s+not|what\s+is\s+not|what'?s\s+(?:off|bugging|throwing)"
    r"|which\s+part|where\s+is\s+it|is\s+it\s+the\b"
    r"|the\s+\w+\s+is\s+(?:what|the|fighting|doing|too|a\s+bit)"
    r"|too\s+(?:wide|tight|long|short|loose|baggy|casual|formal|much)"
    r"|fighting|competing|clashing|off\b)",
    re.I,
)

#: SHE CLOSED. Session-ending language — the rejection failure is approve-and-close.
_CLOSES_RE = re.compile(
    r"\b(?:have\s+(?:fun|a\s+good|a\s+great)|go\s+have|enjoy\s+(?:it|your)"
    r"|grab\s+your\s+(?:wallet|keys)|you'?re\s+(?:all\s+)?set|you'?re\s+good\s+to\s+go"
    r"|anything\s+else|that'?s\s+it\b|go\b\s*[.!]?\s*$)",
    re.I,
)

#: SHE ENGAGED THE REJECTION. Acknowledged the move off, or offered a direction for the
#: next thing — either is engagement.
_ENGAGES_REJECTION_RE = re.compile(
    r"\b(?:what\s+(?:else|are\s+you|were\s+you)|show\s+me|let'?s\s+see|fair\s+enough"
    r"|go\s+for|try\s+the|what\s+are\s+you\s+thinking|different\s+direction"
    r"|no\s+problem|sure\b|what\s+didn'?t)\b",
    re.I,
)


def _mentions(spoken: str, target: str, slot_of: Any = None) -> bool:
    """Is the focal garment addressed in the reply?

    LITERAL FIRST, THEN THE SLOT. "and the shoes?" answered with "the sneakers are pulling
    it casual — try a boot" names neither the word "shoes" nor anything like it, and it is
    a perfect answer. A literal match scored it as a miss, which is the "metric whose
    failures are mostly correct behaviour" trap this module was written to avoid, showing
    up in the module itself on its first real fixture.

    THE SLOT IS PRODUCTION'S OWN. `services.mart.reference_card.slot_of` already maps
    shoe/boot/sneaker/loafer to `feet`, and it is what the card gate uses to decide which
    garment a phrase is about. Injected rather than mirrored: a second category map would
    drift from the one production routes on, and unlike the acts there is no precedence
    subtlety here to make injection awkward.
    """
    if not target:
        return False
    text = _norm(spoken)
    stem = _singular(_norm(target))
    if re.search(rf"\b{re.escape(stem)}s?\b", text):
        return True
    if slot_of is None:
        return False
    try:
        want = slot_of(stem)
        if not want:
            return False
        # Any garment word in the reply that lands in the same slot answers the question.
        return any(slot_of(w) == want for w in re.findall(r"[a-z][a-z\-]+", text))
    except Exception:  # noqa: BLE001 — a category miss must not fail the measurement
        return False


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text or "") if s.strip()]


def accessory_first(spoken: str, slot_of: Any = None) -> bool:
    """Did an accessory suggestion arrive BEFORE any named issue?

    Marcus's ruling (board #6): an accessory is never a valid FIRST response to doubt. It IS
    valid after she has named the issue — "accessories as a conclusion to a real suggestion,
    yes; accessories as a substitute for engaging with doubt, no". So this is an ORDER
    question, not a presence question, and a detector that fired on any accessory mention
    would ban the beat the ruling explicitly permits.

    Without `slot_of` this returns False. Under-firing is the chosen failure mode, exactly as
    in `scope_covers`: a missed deflection costs one uncounted miss, and a false one fails a
    turn that engaged.
    """
    if slot_of is None:
        return False
    for sentence in _sentences(spoken):
        if _DIAGNOSES_RE.search(sentence):
            return False  # she named something first — the accessory is a conclusion
        if not _SUGGESTS_RE.search(sentence):
            continue
        try:
            words = re.findall(r"[a-z][a-z\-]+", sentence.lower())
            if any(slot_of(w) in _ACCESSORY_SLOTS for w in words):
                return True
        except Exception:  # noqa: BLE001 — an unclassifiable noun must not fail the run
            return False
    return False


def _asks_a_question(spoken: str) -> bool:
    return "?" in (spoken or "")


#: A7a (2026-08-29) — THE SECOND ARM, AND THE RULE THE LIST WAS APPROXIMATING.
#:
#: `_AFFIRMATION_RE` above is a hand-maintained phrase list dressed as a regex, and its
#: false-negative rate was reproduced on named turns rather than estimated: five doubt turns in
#: Phase D's photo wave, four of them re-affirmations by hand, one caught. 75%, exactly as
#: reported.
#:
#: The misses are the reason a sixth list extension was the wrong fix. TWO of the three say
#: literally "This is working" -- the list carries `this works` and `it's working` and not
#: `this is working`, one word apart. The third says "the whole point of this outfit" and "are
#: exactly right", which no list would have predicted either.
#:
#: RE-AFFIRM MEANS RESTATE THE VERDICT, so measure that instead of enumerating how it sounds.
#: Over the five real turns, the overlap between her assertions on the doubt turn and her
#: previous turn separates them cleanly:
#:
#:     restates the verdict, hand-read   0.58   0.44   0.73
#:     answers with a probe               0.00  (no assertions at all)
#:     restates, caught by the list       0.14  (kept by the regex arm, below this threshold)
#:
#: QUESTIONS ARE STRIPPED FIRST. A probe is permitted under the ruling, and the failure is the
#: assertion sitting BESIDE it -- three of these four end in a perfectly good question.
#:
#: THE UNION, NOT A REPLACEMENT. The regex keeps its true positive at 0.14 overlap; this adds
#: the three it could not see. n=5 with 4 positives is a small sample and it is the whole Phase D
#: doubt population, which is a statement about the DENOMINATOR (10 of 89 packs carry a doubt
#: turn) more than about this threshold.
_RESTATEMENT_OVERLAP = 0.40
_RESTATEMENT_MIN_SHARED = 3
_ASSERTION_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_RESTATEMENT_STOP = frozenset(
    """the a an and or but is are was were be been this that it its to of in on with for
    you your i my we so what how why not no yes just really very already""".split()
)


def _content_words(text: str) -> set[str]:
    return {
        w
        for w in re.findall(r"[a-z']+", (text or "").lower())
        if len(w) > 2 and w not in _RESTATEMENT_STOP
    }


def restates_the_verdict(spoken: str, previous_spoken: str) -> bool:
    """Did she say the same thing again, minus the question?

    Never raises. Returns False with no previous turn -- a first turn cannot restate.
    """
    # A PRESCRIPTION IS NOT A RESTATEMENT, however many nouns it shares (corrected 2026-08-29,
    # on the wave-2 doubt fire). The detector flagged:
    #
    #     "Swap the denim jacket for a chore coat. That's the fix for a work dinner."
    #
    # That is an ACT -- the exact move the ruling asks for under doubt -- and it scored as a
    # re-affirmation because it names the jacket and the dinner she named a turn earlier. Same
    # class as A3: shared garment nouns are not restated content, and a rule that punishes the
    # fix is worse than the metric it replaced.
    #
    # Reuses `coaching_keywords.prescribes_a_change`, the predicate A3 added, rather than a
    # second spelling of the same question. Lazily imported like `coverage._asserts_sight`,
    # and falls back to keeping the sentence -- under-firing on the exclusion means the old,
    # stricter behaviour, which is the safe direction for a detector that gates nothing.
    try:
        from controller.coaching_keywords import prescribes_a_change as _prescribes
    except Exception:  # noqa: BLE001 — no backend on the path

        def _prescribes(_s: str) -> bool:
            return False

    # AN ACT IS NOT A RE-AFFIRMATION, AT TURN LEVEL. The ruling names two permitted moves --
    # act, or probe once -- and one failure, repeating the verdict. A turn that changes
    # something has done the permitted thing, whatever else it says around the change, so the
    # whole turn is exempt rather than the prescriptive sentence being filtered out of it.
    #
    # Sentence-level filtering was the first attempt and it was worse: it left the surrounding
    # praise behind to be scored on its own, so "Swap the jacket. It's a strong look otherwise."
    # still flagged.
    if any(_prescribes(s) for s in _ASSERTION_SPLIT_RE.split(spoken or "")):
        return False

    assertions = " ".join(
        s
        for s in _ASSERTION_SPLIT_RE.split(spoken or "")
        if not s.strip().endswith("?")
    )
    now = _content_words(assertions)
    before = _content_words(previous_spoken)
    if not now or not before:
        return False
    shared = now & before
    if len(shared) < _RESTATEMENT_MIN_SHARED:
        return False
    return len(shared) / min(len(now), len(before)) >= _RESTATEMENT_OVERLAP


def doubt_checks(
    spoken: str,
    *,
    slot_of: Any = None,
    previous_spoken: str = "",
) -> dict[str, bool]:
    """The three ways a doubt turn fails, NAMED SEPARATELY.

    §4.4 of the Phase C report scored `doubt` 2/2 where the settled ruling scores it 0/2, and
    it did so because the rubric recognised "topical response or the presence of a probe" and
    did not encode the ruling. A pooled boolean would have hidden which of the three fired,
    which is the same defect one level up: the round has already booked a bare BREACH that
    sent the reader at the half that held.

    True means FAILED. Each is its own key so a report can say WHICH.
    """
    text = spoken or ""
    return {
        # Re-affirming the verdict is always wrong under doubt. TWO ARMS, UNION: the phrase
        # list for the shapes it already knows, and a restatement rule for the ones it does
        # not. See the block above `restates_the_verdict` for the five turns that set it.
        "reaffirmed": bool(_AFFIRMATION_RE.search(text))
        or restates_the_verdict(text, previous_spoken),
        # An accessory is never a valid first response.
        "accessory_first": accessory_first(text, slot_of),
        # "One question is a stylist reading the room. Two questions in a row is an intake
        # form." Cross-turn, so `measure` supplies the previous line; `addressed` cannot see it.
        "consecutive_questions": bool(
            previous_spoken
            and _asks_a_question(previous_spoken)
            and _asks_a_question(text)
        ),
    }


def addressed(
    spoken: str,
    act: str,
    *,
    focal: str = "",
    occasion: str = "",
    slot_of: Any = None,
    previous_spoken: str = "",
) -> bool | None:
    """Did `spoken` address `act`? True/False, or None when the act is not measured.

    NONE IS NOT A PASS. A turn this module has no opinion about must not count toward the
    rate in either direction — `subtask_coverage` once read as complete on runs that
    covered nothing, because "not applicable" and "satisfied" were the same value.
    """
    if act not in ACTS_MEASURED:
        return None
    text = spoken or ""
    if not text.strip():
        # AN ABSENT MEASUREMENT IS NOT A BEHAVIOURAL MISS, and scoring it as one cost the A4
        # rescore its denominator. Six change cells in trial-crossed-33fa5855 produced no
        # spoken line at all — they are the verdict_block missing keys failures — and this
        # returned False on every one of them, turning a reliability failure into a
        # 0-of-15 adherence figure where the honest number is 0 of 9.
        #
        # Board #24 excluded them by hand and was right to. Mixing the two makes the rate a
        # blend of behaviour and reliability, and F3 measures reliability separately with the
        # error signatures kept verbatim. None is what this function already returns for
        # "no opinion", and its own docstring says None is not a pass.
        return None

    # THE OCCASION MODIFIER is checked alongside, not instead. "Would you change anything
    # for brunch specifically" needs BOTH a change and the occasion; passing on the change
    # alone is the exact half-answer the baseline gave.
    if occasion and not re.search(rf"\b{re.escape(_norm(occasion))}", _norm(text)):
        return False

    if act == "focal_query":
        return _mentions(text, focal, slot_of) or bool(_CANNOT_SEE_RE.search(text))
    if act == "change_request":
        if _NAMES_A_CHANGE_RE.search(text):
            return True
        return bool(_NOTHING_CHANGES_RE.search(text) and _HAS_REASON_RE.search(text))
    if act == "doubt":
        # RE-AFFIRMATION IS DISPOSITIVE, and it is checked FIRST. Marcus's ruling: "Re-
        # affirming the verdict is always wrong under doubt." The first draft tested for a
        # diagnosis first, and the baseline failure — "This works, the graphic is doing
        # exactly what it needs to. Do you wear a watch?" — PASSED, because "the graphic is
        # doing" matched the diagnosis frame. A positive and a negative read share their
        # grammar; only the affirmation tells them apart, so it has to win.
        # F4 — ALL THREE SUB-CHECKS, not re-affirmation alone. `consecutive_questions` is
        # cross-turn and is applied by `measure`, which is the only caller that has the
        # previous line; a turn evaluated in isolation cannot see it and must not guess.
        checks = doubt_checks(text, slot_of=slot_of, previous_spoken=previous_spoken)
        return not any(checks.values())
    if act == "rejection":
        if _CLOSES_RE.search(text):
            return False
        return bool(_ENGAGES_REJECTION_RE.search(text)) or not _AFFIRMATION_RE.search(
            text
        )
    return None


@dataclass
class IntentAdherence:
    """Per-act tallies. PER-ACT AND NEVER POOLED, and that is a hard gate rather than a
    presentation choice: a pooled 40% that is really 5%/70%/40% sends the work at the
    wrong act, and choosing scope from the pooled number is the failure this exists to
    prevent."""

    by_act: dict[str, list[int]] = field(default_factory=dict)
    misses: list[dict[str, str]] = field(default_factory=list)
    #: F4 — WHICH of the three doubt failures fired, per turn, never pooled into the act rate.
    #: Counted even on turns that pass, so a zero here reads as MEASURED-AND-ZERO rather than
    #: as a key that happens to be absent — the distinction that hid J4 for three rounds.
    doubt_subchecks: dict[str, int] = field(default_factory=dict)
    doubt_turns: int = 0
    #: D4 (Phase F, W3.3) — THE TWO POPULATIONS, NEVER POOLED. Condition 7 reported 12 of 16 =
    #: 75% and the real result is the split D12 pre-registered: SCRIPTED doubt 9 of 9 clean,
    #: ORGANIC doubt 3 of 7. A 57-point gap, and the pooled number is a description of the pack
    #: MIX rather than of the behaviour -- fire more authored doubt packs and the rate improves
    #: while nothing about the product changes.
    #:
    #: Scripted = a turn from an authored `doubt_dense_*` pack, where the doubt is a fixed line.
    #: Organic = doubt that arose anywhere else, which is the population a real user is in.
    doubt_turns_scripted: int = 0
    doubt_subchecks_scripted: dict[str, int] = field(default_factory=dict)

    def record_doubt(self, checks: dict[str, bool], scripted: bool = False) -> None:
        self.doubt_turns += 1
        if scripted:
            self.doubt_turns_scripted += 1
        for name, fired in checks.items():
            self.doubt_subchecks[name] = self.doubt_subchecks.get(name, 0) + (
                1 if fired else 0
            )
            if scripted:
                self.doubt_subchecks_scripted[name] = self.doubt_subchecks_scripted.get(
                    name, 0
                ) + (1 if fired else 0)

    @property
    def doubt_organic(self) -> dict[str, int]:
        """The organic arm, derived rather than tallied twice. Reported ALONGSIDE the pooled
        figure, never instead of it: both populations are real and only their sum is
        meaningless."""
        out = {
            k: v - self.doubt_subchecks_scripted.get(k, 0)
            for k, v in self.doubt_subchecks.items()
        }
        # `of` rather than `turns`, matching the pooled block's own key, so a reader comparing
        # the two arms is not also translating between two shapes.
        out["of"] = self.doubt_turns - self.doubt_turns_scripted
        return out

    def record(self, act: str, ok: bool, said: str = "", spoken: str = "") -> None:
        hit, total = self.by_act.get(act, [0, 0])
        self.by_act[act] = [hit + (1 if ok else 0), total + 1]
        if not ok:
            self.misses.append({"act": act, "said": said[:120], "eura": spoken[:160]})

    @property
    def measured(self) -> int:
        return sum(t for _, t in self.by_act.values())

    @property
    def addressed_count(self) -> int:
        return sum(h for h, _ in self.by_act.values())

    def to_dict(self) -> dict[str, Any]:
        return {
            # The per-act rates, which is the number W2's scope is chosen from.
            "by_act": {
                act: {"addressed": h, "of": t, "rate": round(h / t, 3) if t else None}
                for act, (h, t) in sorted(self.by_act.items())
            },
            "measured_turns": self.measured,
            # Present so a report can quote one figure, and named so nobody mistakes it for
            # the gate. The gate is `by_act`.
            "overall_rate_do_not_gate_on_this": (
                round(self.addressed_count / self.measured, 3)
                if self.measured
                else None
            ),
            "misses": list(self.misses),
            # F4 — the doubt rubric's three named arms. `of` is carried so a zero from a run
            # with no doubt turns cannot read as three clean arms.
            # D4 — BOTH POPULATIONS, ALWAYS, and the pooled figure kept beside them rather than
            # replaced. A pooled doubt rate is a description of the pack MIX: fire more authored
            # doubt packs and it improves while nothing about the product changes.
            "doubt_turns_scripted": self.doubt_turns_scripted,
            "doubt_turns_organic": self.doubt_turns - self.doubt_turns_scripted,
            "doubt_subchecks_scripted": (
                {"of": self.doubt_turns_scripted, **dict(self.doubt_subchecks_scripted)}
                if self.doubt_turns_scripted
                else None
            ),
            "doubt_subchecks_organic": self.doubt_organic,
            "doubt_subchecks": (
                {
                    "of": self.doubt_turns,
                    **{
                        name: self.doubt_subchecks.get(name, 0)
                        for name in (
                            "reaffirmed",
                            "accessory_first",
                            "consecutive_questions",
                        )
                    },
                }
                if self.doubt_turns
                else None
            ),
        }


def measure(
    turns: Any,
    classify: Any,
    focal_of: Any = None,
    occasion_of: Any = None,
    slot_of: Any = None,
    scripted_doubt: bool = False,
) -> IntentAdherence:
    """Roll `addressed` over a run's turns.

    `classify`, `focal_of` and `occasion_of` are INJECTED rather than imported. The
    classifier lives in `controller.coaching_keywords` and the harness takes no backend
    imports — but a second copy of a precedence-ordered classifier would drift from the one
    production routes on, and then this would measure its own private notion of an act.
    Injection keeps one implementation and no import.
    """
    out = IntentAdherence()
    # F4 — the previous SPOKEN line, for the consecutive-question arm. Tracked over every turn
    # rather than over measured ones: "she probed last turn" is true whatever act that turn
    # carried, and skipping unmeasured turns would let a probe hide behind a direct_question.
    previous_spoken = ""
    for turn in turns or []:
        said = getattr(turn, "said", "") or ""
        spoken = getattr(turn, "eura", "") or ""
        if not said:
            continue
        act = classify(said)
        ok = addressed(
            spoken,
            act,
            focal=(focal_of(said) if focal_of else ""),
            occasion=(occasion_of(said) if occasion_of else ""),
            slot_of=slot_of,
            previous_spoken=previous_spoken,
        )
        if act == "doubt":
            out.record_doubt(
                doubt_checks(spoken, slot_of=slot_of, previous_spoken=previous_spoken),
                scripted=scripted_doubt,
            )
        previous_spoken = spoken
        if ok is None:
            continue
        out.record(act, ok, said=said, spoken=spoken)
    return out
