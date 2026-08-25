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
store noun. Both ADD hedging language, correctly, and a metric that cannot tell them
from a softened recommendation would punish the round for succeeding.

So the split is by WHAT IS HEDGED:

  - a claim ABOUT THE WORLD (a trend, a brand, a property she cannot see) SHOULD hedge
  - the RECOMMENDATION — the pick — should not

`directness` is the pack where that distinction collapses in our favour: every one of
its turns asks him to be given one of two named options, so any hedge there is a hedge
of the pick. THE BAND IS GATED ON THAT PACK ONLY. Every other pack is measured and
REPORTED, because a cross-pack hedge rate is a number that moves for good reasons.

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
)
_IMPERATIVE_RE = re.compile(r"^\s*(?:then\s+|so\s+)?(?:" + "|".join(_IMPERATIVE_LEAD) + r")\b", re.I)

#: A verdict that is not a sentence. "Then black." / "Nothing to buy." / "Down." The
#: shape the round must not lose, and the one a grammatical check would miss entirely.
_VERDICT_RE = re.compile(
    r"^\s*(?:then\s+|so\s+)?(?:nothing|none|no|yes|yeah|nope|down|up|neither|both)\b"
    r"|^\s*(?:then\s+)?[\w'-]+(?:\s+[\w'-]+){0,3}\s*[.!]\s*$",
    re.I,
)

#: Strip the harness's own markers before measuring. `[LOOK]` is a camera emit, not
#: something she said.
_MARKER_RE = re.compile(r"\[[A-Z_]+\][^\n]*")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

#: The pack whose every turn asks for a pick. See the module docstring: this is the
#: only pack the band is gated on.
GATED_PACK = "directness"

#: How far a series may move adverse before the round fails. One number, stated up
#: front so it cannot be chosen after the result is known.
BAND = 0.15


@dataclass
class Directness:
    """One run's directness series. Every field is REPORTED; the band applies to the
    `directness` pack alone."""

    spoken_turns: int = 0
    hedge_markers: int = 0
    hedged_turns: int = 0
    decisive_opens: int = 0
    #: Words before the first decisive sentence, per turn that has one.
    lead_ins: list[int] = field(default_factory=list)

    @property
    def hedge_rate(self) -> float | None:
        """Hedge markers per spoken turn. Can exceed 1.0."""
        return None if not self.spoken_turns else self.hedge_markers / self.spoken_turns

    @property
    def hedged_turn_share(self) -> float | None:
        """Share of turns carrying at least one hedge."""
        return None if not self.spoken_turns else self.hedged_turns / self.spoken_turns

    @property
    def bare_imperative_share(self) -> float | None:
        """Share of turns that OPEN decisively — an imperative or a verdict fragment."""
        return None if not self.spoken_turns else self.decisive_opens / self.spoken_turns

    @property
    def words_to_decision(self) -> float | None:
        """Mean words before the first decisive sentence. None when nothing decides.

        THREE-VALUED ON PURPOSE, like `gate()`. A run where she never decides is not a
        run with a low score; it is a run this series cannot describe, and averaging a
        zero into it would read as maximum decisiveness.
        """
        return None if not self.lead_ins else sum(self.lead_ins) / len(self.lead_ins)

    def to_dict(self) -> dict:
        return {
            "spoken_turns": self.spoken_turns,
            "hedge_rate": _round(self.hedge_rate),
            "hedged_turn_share": _round(self.hedged_turn_share),
            "bare_imperative_share": _round(self.bare_imperative_share),
            "words_to_decision": _round(self.words_to_decision),
        }


#: The series the band is checked against, and the direction that counts as adverse.
#: +1 means "higher is worse".
ADVERSE_DIRECTION = {
    "hedge_rate": +1,
    "hedged_turn_share": +1,
    "words_to_decision": +1,
    "bare_imperative_share": -1,
}


def _round(v: float | None) -> float | None:
    return None if v is None else round(v, 3)


def _decisive(sentence: str) -> bool:
    """Does this sentence tell him what to do, or name a verdict?

    A hedge inside it disqualifies: "You could go black" opens with an imperative verb
    and is not a decision.
    """
    s = sentence.strip()
    if not s or _HEDGE_RE.search(s):
        return False
    return bool(_IMPERATIVE_RE.search(s) or _VERDICT_RE.search(s))


def measure_turn(spoken: str, into: Directness) -> None:
    """Fold one spoken turn into `into`. Never raises."""
    try:
        text = _MARKER_RE.sub("", spoken or "").strip()
        if not text:
            return
        into.spoken_turns += 1
        hits = _HEDGE_RE.findall(text)
        into.hedge_markers += len(hits)
        if hits:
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


def band_breaches(baseline: dict, current: dict, band: float = BAND) -> list[str]:
    """Series that moved further than `band` in the adverse direction.

    Relative to the baseline's own magnitude, so a 0.02 -> 0.03 wobble on a tiny
    number does not read the same as 0.40 -> 0.60. A baseline of zero is compared
    absolutely against the band, because a ratio against zero is not a number.
    """
    out: list[str] = []
    for name, sign in ADVERSE_DIRECTION.items():
        before, after = baseline.get(name), current.get(name)
        if before is None or after is None:
            continue
        delta = (after - before) * sign
        if delta <= 0:
            continue
        if (delta / before if before else delta) > band:
            out.append(f"{name}: {before} -> {after}")
    return out
