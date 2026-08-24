"""Did the conversation actually carry the person across?

The persona YAML says who this man is. Onboarding's whole job is to discover that
by talking to him. So the useful question after a run is not "does the transcript
read plausibly" — it is a diff: of everything true about him, how much did Eura
end up holding, and what fell on the floor?

That is what makes volume worth anything. Two hundred transcripts is a stack
nobody reads. Two hundred scorecards is a number that moves when an extractor
prompt changes, with the misses named.

WHAT THIS IS NOT: a quality judgement. It cannot tell you whether "clean but not
stiff" is a good anchor, whether she'd be pleasant to talk to, or whether the
questions are the right questions. It counts whether stated facts arrived. A run
can score 100% and still be a bad onboarding — for that, read the transcript.

MISSES ARE A STARTING POINT, NOT A VERDICT. Matching is textual, so a persona that
says "fast fashion" and an extraction that says "fast-fashion brands" reads as a
miss when it isn't one. Every miss carries the value it was looking for so a human
can tell the difference in a second.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .scenario import Persona

# Lanes an avoided thing can legitimately land in. A colour goes to
# `color_preferences.avoids` and everything else to
# `dislikes_constraints.attributes` — the split is the writer's, and a scorecard
# that only checked one would report false misses for half the vocabulary.
_AVOID_LANES = ("color_avoids", "disliked_attributes")


def _norm(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace, drop a trailing 's'.

    Crude on purpose. The alternative is fuzzy matching with a threshold, which
    turns every disagreement into an argument about the threshold instead of about
    the extraction.
    """
    cleaned = re.sub(r"[^a-z0-9 ]+", " ", str(text).lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:-1] if cleaned.endswith("s") and len(cleaned) > 3 else cleaned


def _mentions(haystack: Any, needle: str) -> bool:
    """Does `needle` appear anywhere in this value, however it's nested?"""
    target = _norm(needle)
    if not target:
        return False
    if isinstance(haystack, dict):
        return any(_mentions(v, needle) for v in haystack.values())
    if isinstance(haystack, (list, tuple)):
        return any(_mentions(v, needle) for v in haystack)
    hay = _norm(haystack)
    # ONE direction only: does the stored value contain what we were looking for?
    # The reverse ("wear" stored, "streetwear" expected) counts a fragment as a
    # hit, and a scorecard that over-reports is worse than one that under-reports
    # — an inflated score hides the fix that's needed, while a false miss only
    # costs someone ten seconds reading the value next to it.
    return bool(hay) and target in hay


# ---------------------------------------------------------------------------
# I7 — FACT WEIGHTING (2026-08-22).
#
# Every check has been worth exactly 1, so "he will not wear a tie" and "he likes
# bright accents" move the score by the same amount. They are not the same fact. A
# hard dislike, a fit constraint and a dress code are things Eura will be WRONG about
# in a way the user notices immediately; an aspirational slogan is colour on an
# anchor she can rebuild from the next conversation.
#
# WEIGHTS, NOT A CUTOFF. Dropping the light categories from the score would hide real
# regressions; leaving them at parity is what produced 50-77% with high variance
# between identical configurations, because the score moved on whichever slogan
# happened to survive. Both numbers are reported — flat for continuity with the
# 2026-08-19/20 runs, weighted as the one to steer on.
#
# The values are a first pass and are meant to be argued with. They are in one table
# for that reason.
_WEIGHTS: dict[str, float] = {
    "avoids": 3.0,  # a hard dislike. Getting this wrong is the visible failure.
    "fit": 3.0,  # fit constraints — wrong here means clothes that do not work.
    "identity": 2.0,  # occupation/location drive dress codes and availability.
    "life": 2.0,  # life context — the occasions he actually dresses for.
    "colour": 1.5,  # what he reaches for. Real, and recoverable if missed.
    "phrasing": 1.0,  # his own words. The payload that outlives the anchor...
    "anchor": 1.0,  # ...and the anchor itself, which is rebuilt every few sessions.
}
_DEFAULT_WEIGHT = 1.0


@dataclass
class Check:
    """One fact that was true about the persona, and whether it survived."""

    category: str
    expected: str
    found: bool
    where: str = ""
    #: I7(a) — did the USER ever say it? None means there was no transcript to check
    #: against, which is different from "he never said it". A miss where he never said
    #: it is a FLOW problem (the conversation never asked); a miss where he did say it
    #: is an EXTRACTOR problem. They need opposite fixes and read identically without
    #: this field, which is why four rounds of onboarding scores could not be acted on.
    said: bool | None = None

    @property
    def weight(self) -> float:
        return _WEIGHTS.get(self.category, _DEFAULT_WEIGHT)

    @property
    def diagnosis(self) -> str:
        """What KIND of miss this is. '' when it is not a miss, or is unattributable."""
        if self.found:
            return ""
        if self.said is None:
            return ""
        return "extractor" if self.said else "never-said"

    def __str__(self) -> str:
        mark = "OK  " if self.found else "MISS"
        tail = f"  -> {self.where}" if self.found and self.where else ""
        if self.diagnosis:
            tail = f"  [{self.diagnosis}]"
        return f"  {mark}  {self.category:<12} (w{self.weight:g}) {self.expected}{tail}"


@dataclass
class Scorecard:
    checks: list[Check] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def hits(self) -> int:
        return sum(1 for c in self.checks if c.found)

    @property
    def total(self) -> int:
        return len(self.checks)

    @property
    def score(self) -> float:
        return round(self.hits / self.total, 3) if self.total else 0.0

    @property
    def weighted_score(self) -> float | None:
        """I7 — the score that treats a hard dislike as heavier than a slogan.

        None when there is nothing to weigh, never 0.0.
        """
        denom = sum(c.weight for c in self.checks)
        if not denom:
            return None
        return round(sum(c.weight for c in self.checks if c.found) / denom, 3)

    @property
    def misses(self) -> list[Check]:
        return [c for c in self.checks if not c.found]

    @property
    def extractor_misses(self) -> list[Check]:
        """He said it and it did not land. An EXTRACTOR problem."""
        return [c for c in self.checks if c.diagnosis == "extractor"]

    @property
    def never_said_misses(self) -> list[Check]:
        """It never came up. A FLOW problem — the conversation did not ask."""
        return [c for c in self.checks if c.diagnosis == "never-said"]

    def render(self) -> str:
        weighted = self.weighted_score
        lines = [
            "=" * 72,
            f"CARRIED ACROSS: {self.hits}/{self.total}  ({self.score:.0%} flat, "
            + (
                f"{weighted:.0%} weighted)" if weighted is not None else "n/a weighted)"
            ),
            "=" * 72,
        ]
        lines += [str(c) for c in self.checks]
        if self.extractor_misses or self.never_said_misses:
            lines += [
                "",
                "MISSES, SPLIT BY CAUSE — these need OPPOSITE fixes:",
                f"  extractor  {len(self.extractor_misses)}  he said it, it did not land "
                "-> extraction prompt",
                f"  never-said {len(self.never_said_misses)}  it never came up "
                "-> conversation flow / persona brief",
            ]
        if self.notes:
            lines += ["", "NOTES"] + [f"  - {n}" for n in self.notes]
        if self.misses:
            lines += [
                "",
                "Misses are textual — 'fast fashion' vs 'fast-fashion brands' reads as a",
                "miss and isn't one. Check the value before treating it as a defect.",
            ]
        return "\n".join(lines)


def score_run(
    persona: Persona, learned: dict[str, Any], transcript: str = ""
) -> Scorecard:
    """Compare what was true about the persona against what Eura ended up holding.

    `learned` is the post-run snapshot the driver already builds: known_facts,
    taste_identity, and the taste lanes. Pure — no database, no network — so the
    same function scores a live run, a replayed one, or a fixture.

    I7 — `transcript` is the USER's half of the conversation, and it is what splits a
    miss into its two causes. Optional: omitted, every `Check.said` is None and the
    card reports what it always reported. That is deliberate — "not checked" and "he
    never said it" are different findings, and collapsing them would put a fabricated
    diagnosis next to every miss on a run that had no transcript to read.
    """
    card = Scorecard()
    spoken = _norm(transcript) if transcript else ""

    def _said(value: str) -> bool | None:
        """Did the user's half of the conversation contain this? None = no transcript.

        Same crude normalisation the rest of this module uses, and the same argument
        for it: a fuzzy threshold turns every disagreement into an argument about the
        threshold instead of about the extraction.
        """
        if not spoken:
            return None
        target = _norm(value)
        return bool(target) and target in spoken

    def _check(
        category: str, expected: str, found: bool, where: str = "", probe: str = ""
    ) -> Check:
        return Check(category, expected, found, where, said=_said(probe or expected))

    kf = persona.known_facts or {}
    identity = kf.get("identity") or {}
    ti = persona.taste_identity or {}
    known = learned.get("known_facts") or {}
    taste_identity = learned.get("taste_identity") or {}

    # --- identity: the facts a stylist would remember about a person ---------
    for key in ("occupation", "location"):
        if identity.get(key):
            card.checks.append(
                _check(
                    "identity",
                    f"{key}={identity[key]}",
                    _mentions(known, identity[key]),
                    f"known_facts.{key}",
                    probe=str(identity[key]),
                )
            )

    # Body notes must arrive as GARMENT language ("shirts tight across the
    # chest"), never as a description of him, so this checks that SOMETHING landed
    # in body_notes rather than that his words came through unchanged.
    if identity.get("body_notes"):
        # The fit check asks whether SOMETHING landed, so there is no single value to
        # look for in the transcript — its `said` stays None rather than guessing.
        card.checks.append(
            Check(
                "fit",
                "body/fit notes captured",
                bool(known.get("body_notes")),
                "known_facts",
            )
        )

    if kf.get("life_context"):
        for item in (
            kf["life_context"]
            if isinstance(kf["life_context"], list)
            else [kf["life_context"]]
        ):
            card.checks.append(
                _check(
                    "life",
                    str(item),
                    _mentions(known, str(item)),
                    "known_facts.life_context",
                )
            )

    # --- what he won't wear -------------------------------------------------
    for rejection in kf.get("rejections") or []:
        where = next(
            (lane for lane in _AVOID_LANES if _mentions(learned.get(lane), rejection)),
            "",
        )
        card.checks.append(_check("avoids", str(rejection), bool(where), where))

    # --- what he reaches for ------------------------------------------------
    for colour in (persona.colors or {}).get("gravitates_toward") or []:
        card.checks.append(
            _check(
                "colour",
                str(colour),
                _mentions(learned.get("gravitates_toward"), colour),
                "gravitates_toward",
            )
        )

    # --- taste ---------------------------------------------------------------
    for phrase in ti.get("user_phrasing") or []:
        # His own words are the payload that outlives the anchor, so they're
        # checked against the phrasing store AND the style lane — either home
        # counts as carried across.
        found = _mentions(taste_identity.get("user_phrasing"), phrase) or _mentions(
            learned.get("aesthetic_references"), phrase
        )
        card.checks.append(
            _check(
                "phrasing",
                f'"{phrase}"',
                found,
                "taste_identity.user_phrasing",
                probe=str(phrase),
            )
        )

    card.checks.append(
        Check(
            "anchor",
            "an anchor was written",
            bool(taste_identity.get("synthesized_anchor")),
            "taste_identity",
        )
    )

    if taste_identity.get("synthesized_anchor"):
        card.notes.append(f'anchor: "{taste_identity["synthesized_anchor"]}"')
    if not taste_identity:
        card.notes.append(
            "no taste_identity written — check the anchor gate (2 extractions + 1 quote)"
        )

    return card
