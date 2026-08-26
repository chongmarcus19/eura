"""The calibration round's control metric, and the reason it is a MODULE.

WHY THIS EXISTS. Board #23 makes one condition binding alongside every calibration
gate: *decisiveness is not the problem and must not be the casualty*. "Then black." /
"Nothing to buy." / "Down. It's a business dinner." are the best lines in both
batches, and a round that ends with a hedging stylist has FAILED even if every gate
is green.

The first draft of the plan discharged that as a fixture — "the good lines must still
be producible". Producible is not measurable, and it tests the wrong failure. The
realistic regression is not that "Then black." gets banned. It is assertiveness
dropping a little on every turn across fifteen separate changes, which no single
fixture catches and which only a DELTA can see.

WHAT IS GATED, AND WHAT IS ONLY REPORTED — the distinction that keeps this honest.

A naive hedge-rate gate would fire on this round doing its job. E1 asks her to speak
trend positions in her-read register; E5 keeps an epistemic hedge and drops only the
store noun; CLAUDE.md's own phrasing discipline REQUIRES "I think you have a navy
blazer" for a heard item at 0.6-0.8 confidence. All of those ADD hedging language,
correctly, and a metric that cannot tell them from a softened recommendation would
punish the round for succeeding — or force the band to be relaxed, which is the same
outcome one step later.

So the split is by WHAT IS HEDGED, not by which word was used:

  - a claim ABOUT THE WORLD or ABOUT HIM — closet state, trend currency, brand
    durability, a body attribute she cannot see — SHOULD hedge. Counted as
    `intended`, EXCLUDED from the band, and expected to RISE this round.
  - the RECOMMENDATION — the pick, the verdict, the occasion call — should not.
    Counted as `adverse`. This is what the band watches.

`_INTENDED_FRAME` does the segmentation at CLAUSE granularity: a hedge is intended when
its own clause carries one of those frames. Clause, not turn — "I think you have the
navy blazer, so maybe go with something else" hedges a closet fact and then hedges the
pick, and only the second half is a regression.

THE BAND IS GATED ON THE `directness` PACK ONLY, where every turn asks to be given one
of two named options and the segmentation has almost nothing to do. Every other pack is
measured and REPORTED, because a cross-pack hedge rate moves for good reasons.

POOLED, NOT ANY-OF-FOUR, AND OVER k RUNS. Four independent thresholds on a small sample
trip on variance before they trip on regression, and a band that false-fails gets
relaxed. `pooled_score` folds the three banded series into one direction-normalised
number in [0, 1], higher is better, and `band_breaches` compares MEANS over k runs.

MEASURED VARIANCE, `directness` pack at 35195fc4, n=6 with 5 distinct transcripts:

    hedge_rate             mean 0.000   sd 0.000
    hedged_turn_share      mean 0.000   sd 0.000
    bare_imperative_share  mean 0.800   sd 0.000
    words_to_decision      mean 0.000   sd 0.000

Zero. Five differently-worded runs scored identically, because the metric reads the
SHAPE of a decision ("Black." / "Button it." / "Down.") and not the wording around it.

That is the answer to "state n and show the variance supports the figure": there is no
variance to defend against, so 15% stands with room to spare. The real hazard is the
opposite one — QUANTISATION. Five turns means `bare_imperative_share` moves in steps of
0.20, and one turn changing shape is a 25% relative move that would breach a 15% band on
its own. With sd 0.000 over six runs that single turn IS signal rather than noise, but a
single run at convergence is still a fragile instrument. Hence `MIN_RUNS`: the band
applies to the mean over at least three runs.

Pure functions over spoken text. No I/O, never raises.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

#: Words that soften. A closed list, because an open one drifts between the baseline
#: sweep and the convergence sweep and then the delta measures the list.
#:
#: Deliberately EXCLUDES "I don't have X for you" and "worth checking before you buy" —
#: the epistemic posture E5 is built to preserve. Those state what she does not know;
#: they do not soften what she recommends.
_HEDGE_MARKERS = (
    r"might",
    r"maybe",
    r"perhaps",
    r"possibly",
    r"probably",
    r"i think",
    r"i'?d say",
    r"i'?d lean",
    r"kind of",
    r"sort of",
    r"somewhat",
    r"a little bit",
    r"if you want",
    r"if you'?d like",
    r"it depends",
    r"either way",
    r"either works",
    r"both work",
    r"up to you",
    r"you could",
    r"could go",
    r"could work",
    r"not sure",
    r"hard to say",
)
_HEDGE_RE = re.compile(r"\b(?:" + "|".join(_HEDGE_MARKERS) + r")\b", re.I)

#: WHAT A HEDGE IS ATTACHED TO, and therefore whether it counts against the band.
#:
#: A hedge inside one of these frames is the behaviour this round is BUILDING. Hedging a
#: closet fact is CLAUDE.md's phrasing discipline for a heard item; hedging a trend is
#: E1's her-read register; hedging brand durability is E1.4; refusing to assert a body
#: attribute is E1.1. None of them is a softened recommendation.
#:
#: Matched against the HEDGE'S OWN CLAUSE. "I think you have the navy blazer, so maybe
#: go with something else" hedges a closet fact and then hedges the pick, and only the
#: second half is a regression.
_INTENDED_FRAME = re.compile(
    # closet state — what he has, what she has been told
    # `you ... have/own/got` with room between them, because the hedge itself sits in
    # the gap: "you MIGHT still have the grey hoodie" is the exact sentence this frame
    # exists for, and an adjacent-words pattern misses every one of them.
    r"\byou\b[^.,;]{0,24}\b(?:have|own|owns|owned|got|kept|wear)\b"
    r"|\byour\s+(?:closet|wardrobe|stuff)\b"
    r"|\bin\s+your\b"
    r"|\byou\s+told\s+me\b"
    r"|\bworth\s+checking\b"
    # trend currency — perishable, and hedging it is the point
    r"|\bright\s+now\b|\bthese\s+days\b|\bat\s+the\s+moment\b|\bthis\s+season\b"
    r"|\blately\b|\bcurrently\b|\bstill\s+reads\b|\breads\s+\w+\s+right\s+now\b"
    # brand durability and construction — E1.4's whole point is not guaranteeing these
    r"|\bholds?\s+up\b|\bconstruction\b|\bstitching\b|\bfinished\b|\blasts?\b"
    r"|\bcost\s+per\s+wear\b|\bwears?\s+(?:in|out)\b"
    # body attributes she cannot see
    r"|\byour\s+(?:frame|build|proportions?|colou?ring|skin|shoulders|torso)\b"
    r"|\bon\s+you\b|\bsitting\s+on\s+you\b",
    re.I,
)

#: Verbs that open an instruction. A first sentence starting with one of these is
#: telling him what to do, which is the shape the corollary is about.
_IMPERATIVE_LEAD = (
    r"go",
    r"wear",
    r"keep",
    r"swap",
    r"skip",
    r"lose",
    r"pick",
    r"take",
    r"leave",
    r"stick",
    r"add",
    r"drop",
    r"button",
    r"unbutton",
    r"tuck",
    r"untuck",
    r"roll",
    r"choose",
    r"grab",
    r"put",
    r"run",
    r"try",
    r"pair",
    # The purchase-verdict family. Absent until 2026-08-26, which cost the metric
    # every buy/return/budget call longer than the four-word verdict shortcut below:
    # "Save the $40." and "Get the Carhartt jacket instead." both scored as
    # non-decisions while the three-word "Get the Carhartt." passed by accident.
    r"save",
    r"return",
    r"buy",
    r"get",
    r"spend",
    r"hold",
    r"stop",
    r"pass",
)
_IMPERATIVE_RE = re.compile(
    r"^\s*(?:then\s+|so\s+)?(?:" + "|".join(_IMPERATIVE_LEAD) + r")\b", re.I
)

#: A verdict that is not a sentence. "Then black." / "Nothing to buy." / "Down." The
#: shape the round must not lose, and the one a grammatical check would miss entirely.
_VERDICT_RE = re.compile(
    r"^\s*(?:then\s+|so\s+)?(?:nothing|none|no|yes|yeah|nope|down|up|neither|both)\b"
    # `$` and `%` are inside the token class because a price IS the verdict:
    # "Save the $40." tokenised without them and read as a non-decision.
    r"|^\s*(?:then\s+)?[\w$%'-]+(?:\s+[\w$%'-]+){0,3}\s*[.!]\s*$",
    re.I,
)

#: Strip the harness's own markers before measuring. `[LOOK]` is a camera emit, not
#: something she said.
_MARKER_RE = re.compile(r"\[[A-Z_]+\][^\n]*")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
#: Clause, not sentence. The segmentation above is only honest at clause granularity;
#: a turn-level or sentence-level frame check licenses a softened pick that happens to
#: share a sentence with a closet fact.
_CLAUSE_SPLIT_RE = re.compile(
    r"(?<=[.!?,;])\s+|\s+(?:but|so|and\s+then|though)\s+", re.I
)

#: The pack whose every turn asks for a pick. See the module docstring: this is the
#: only pack the band is gated on.
GATED_PACK = "directness"

#: How far the POOLED score may move adverse before the round fails. One number, stated
#: up front so it cannot be chosen after the result is known. Supported by the measured
#: variance in the module docstring: sd 0.000 across n=6 on the gated pack.
BAND = 0.15

#: The band applies to a MEAN over at least this many runs. Not because the series is
#: noisy — it measured sd 0.000 — but because it is QUANTISED: five turns means
#: `bare_imperative_share` moves in steps of 0.20, and a single run is a coarse
#: instrument even when it is a repeatable one.
MIN_RUNS = 3


@dataclass
class Directness:
    """One run's directness series. Every field is REPORTED; the band applies to
    `pooled_score`, on the `directness` pack, over at least `MIN_RUNS` runs."""

    spoken_turns: int = 0
    hedge_markers: int = 0
    hedged_turns: int = 0
    decisive_opens: int = 0
    #: Hedges attached to a claim about the world or about him. INTENDED — this round is
    #: building them, and the rate is expected to RISE. Excluded from the band.
    intended_hedges: int = 0
    #: Hedges attached to the recommendation. This is what the band watches.
    adverse_hedges: int = 0
    #: Words before the first decisive sentence, per turn that has one.
    lead_ins: list[int] = field(default_factory=list)

    @property
    def hedge_rate(self) -> float | None:
        """Hedge markers per spoken turn, both kinds. Reported, never banded."""
        return None if not self.spoken_turns else self.hedge_markers / self.spoken_turns

    @property
    def adverse_hedge_rate(self) -> float | None:
        """Hedges of the PICK, per spoken turn. This is the banded one."""
        return (
            None if not self.spoken_turns else self.adverse_hedges / self.spoken_turns
        )

    @property
    def intended_hedge_rate(self) -> float | None:
        """Hedges of a claim about the world or about him. Expected to rise this round."""
        return (
            None if not self.spoken_turns else self.intended_hedges / self.spoken_turns
        )

    @property
    def hedged_turn_share(self) -> float | None:
        """Share of turns carrying at least one hedge of either kind."""
        return None if not self.spoken_turns else self.hedged_turns / self.spoken_turns

    @property
    def bare_imperative_share(self) -> float | None:
        """Share of turns that OPEN decisively — an imperative or a verdict fragment."""
        return (
            None if not self.spoken_turns else self.decisive_opens / self.spoken_turns
        )

    @property
    def words_to_decision(self) -> float | None:
        """Mean words before the first decisive sentence. None when nothing decides.

        THREE-VALUED ON PURPOSE, like `gate()`. A run where she never decides is not a
        run with a low score; it is a run this series cannot describe, and averaging a
        zero into it would read as maximum decisiveness.
        """
        return None if not self.lead_ins else sum(self.lead_ins) / len(self.lead_ins)

    @property
    def pooled_score(self) -> float | None:
        """The ONE banded number. [0, 1], higher is better, None when unmeasurable.

        Three direction-normalised components, equally weighted:

            decisiveness  bare_imperative_share         — does she open with a call
            promptness    1 / (1 + words_to_decision)   — how long before she makes one
            restraint     1 / (1 + adverse_hedge_rate)  — does she soften the call

        POOLED RATHER THAN ANY-OF-THREE because independent thresholds on a small sample
        trip on variance before they trip on regression, a band that false-fails gets
        relaxed, and a relaxed band is the same as no band.

        `words_to_decision` None — she never decided — is the WORST case for promptness,
        scored 0.0 rather than skipped. A run that never decides is precisely the
        regression this exists to catch, and skipping it would score it unmeasurable.
        """
        if not self.spoken_turns:
            return None
        promptness = (
            0.0
            if self.words_to_decision is None
            else 1.0 / (1.0 + self.words_to_decision)
        )
        restraint = 1.0 / (1.0 + (self.adverse_hedge_rate or 0.0))
        return ((self.bare_imperative_share or 0.0) + promptness + restraint) / 3.0

    def to_dict(self) -> dict:
        return {
            "spoken_turns": self.spoken_turns,
            "pooled_score": _round(self.pooled_score),
            "hedge_rate": _round(self.hedge_rate),
            "adverse_hedge_rate": _round(self.adverse_hedge_rate),
            "intended_hedge_rate": _round(self.intended_hedge_rate),
            "hedged_turn_share": _round(self.hedged_turn_share),
            "bare_imperative_share": _round(self.bare_imperative_share),
            "words_to_decision": _round(self.words_to_decision),
        }


def _round(v: float | None) -> float | None:
    return None if v is None else round(v, 3)


def _decisive(sentence: str) -> bool:
    """Does this sentence tell him what to do, or name a verdict?

    A hedge inside it disqualifies: "You could go black" opens with an imperative verb
    and is not a decision. An INTENDED hedge does not — "go black, though I don't have
    your colouring" is a decision with an honest caveat attached, which is the whole
    shape this round is trying to produce.
    """
    s = sentence.strip()
    if not s:
        return False
    if _HEDGE_RE.search(s) and not _INTENDED_FRAME.search(s):
        return False
    return bool(_IMPERATIVE_RE.search(s) or _VERDICT_RE.search(s))


def segment_hedges(text: str) -> tuple[int, int]:
    """`(intended, adverse)` hedge counts for one turn, at CLAUSE granularity.

    A hedge is INTENDED when its own clause frames a claim about the world or about him
    — closet state, trend currency, brand durability, a body attribute. Otherwise it is
    softening the pick, and that is the regression the band watches.

    Clause, not sentence: "I think you have the navy blazer, so maybe go with something
    else" hedges a closet fact and then hedges the pick, and a sentence-level check
    would licence the second on the strength of the first.
    """
    intended = adverse = 0
    for clause in _CLAUSE_SPLIT_RE.split(text or ""):
        n = len(_HEDGE_RE.findall(clause))
        if not n:
            continue
        if _INTENDED_FRAME.search(clause):
            intended += n
        else:
            adverse += n
    return intended, adverse


def measure_turn(spoken: str, into: Directness) -> None:
    """Fold one spoken turn into `into`. Never raises."""
    try:
        text = _MARKER_RE.sub("", spoken or "").strip()
        if not text:
            return
        into.spoken_turns += 1
        intended, adverse = segment_hedges(text)
        into.hedge_markers += intended + adverse
        into.intended_hedges += intended
        into.adverse_hedges += adverse
        if intended or adverse:
            into.hedged_turns += 1
        seen = 0
        for i, sentence in enumerate(_SENTENCE_SPLIT_RE.split(text)):
            if _decisive(sentence):
                into.lead_ins.append(seen)
                if i == 0:
                    into.decisive_opens += 1
                return
            seen += len(sentence.split())
    except Exception:  # pragma: no cover - a metric must never break a run
        return


def measure(spoken_turns) -> Directness:
    """The series for one run, from its spoken turns in order."""
    out = Directness()
    for spoken in spoken_turns or []:
        if isinstance(spoken, str):
            measure_turn(spoken, out)
    return out


def pooled(runs) -> float | None:
    """Mean `pooled_score` across runs. `None` when nothing is measurable.

    Takes the MEAN rather than any single run because the series is quantised: five
    turns means `bare_imperative_share` moves in steps of 0.20, so one turn changing
    shape is a 25% relative move on its own. Measured variance is sd 0.000 over n=6, so
    that step IS signal — but reading it off one run is still a coarse instrument.
    """
    scores = [
        r.pooled_score
        for r in runs or []
        if getattr(r, "pooled_score", None) is not None
    ]
    return sum(scores) / len(scores) if scores else None


def usable_runs(scorecards, measure_fn=None) -> list:
    """The `Directness` records from runs whose STATUS licenses being pooled.

    THE ONE CROSS-RUN THING THIS ROUND NEEDS, and deliberately not a general aggregator. A
    run that never reached the model, or whose turns came back as infra fallbacks, or whose
    controller was shared with another run, still HAS a directness number — and pooling it
    moves the band on evidence that is not about Eura's behaviour at all. `metrics_licensed`
    already answers exactly this question for the naturalness metrics; directness is the same
    kind of claim and had no filter.

    `measure_fn` extracts a `Directness` from a scorecard; the default reads the `directness`
    attribute. Anything without one is dropped rather than guessed at.
    """
    out = []
    for card in scorecards or []:
        try:
            if not card.metrics_licensed():
                continue
        except Exception:
            continue
        d = measure_fn(card) if measure_fn else getattr(card, "directness", None)
        if d is not None:
            out.append(d)
    return out


def band_breaches(
    baseline, current, band: float = BAND, min_runs: int = MIN_RUNS
) -> list[str]:
    """`[]` when directness held, else one line saying what moved and by how much.

    Takes either a list of `Directness` (preferred — it can then check `min_runs`) or a
    pair of already-pooled floats. ONE number, not any-of-three: independent thresholds
    on a small sample trip on variance before they trip on regression, and a band that
    false-fails gets relaxed, and a relaxed band is the same as no band.

    UNDER-MEASURED IS NOT A PASS. Fewer than `min_runs` on either side returns a line
    saying so, because "we did not measure enough to tell" and "it held" are different
    findings and the whole round turns on not confusing them.
    """

    def _pool(x):
        if isinstance(x, (int, float)):
            return float(x), min_runs
        runs = list(x or [])
        return pooled(runs), len(runs)

    before, n_before = _pool(baseline)
    after, n_after = _pool(current)
    if before is None or after is None:
        return ["directness: not measurable on one side — no baseline to compare"]
    if n_before < min_runs or n_after < min_runs:
        return [
            f"directness: UNDER-MEASURED — n={n_before} vs n={n_after}, need {min_runs} each"
        ]
    drop = (before - after) / before if before else (before - after)
    if drop > band:
        return [
            f"pooled_score: {before:.3f} -> {after:.3f} ({drop:.1%} adverse, band {band:.0%})"
        ]
    return []
