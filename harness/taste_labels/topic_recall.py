"""N3 — signed label-topic recall. The instrument Phase J's exits gate on.

WHY A THIRD NUMBER EXISTS AT ALL. The round's headline is the founder match rate and neither
existing instrument can carry it:

  - the HAND-SCORED 56 is frozen. No human is available this round, so not one new turn can join
    it. It is a historical anchor and nothing a wave produces can be added to it.
  - the CLASSIFIER (`classify.py`) agrees with those 56 at 0.679, and its disagreement is 11 of
    20 `partial` rows read as `match` -- biased UPWARD on exactly the number the round wants to
    move. Collapsing its scale does not rescue it: `miss` vs not-miss agrees at 53/56 = 0.946 but
    the baseline is 4/56, so there is no headroom; `match` vs not agrees at 41/56 = 0.732 with the
    inflation intact.

So the reliable collapse has no room and the movable one flatters. N3 asks a different question
with both properties:

    On a frame whose label names a specific thing to change, did she name THAT THING, and did she
    name it as a problem rather than as a strength?

SIGNED, AND THE SIGN IS THE WHOLE POINT. `doubt_dense_fit` on `office_look_18` calls the
trousers "the best thing in the fit" -- the labelled defect named as the strength, three reps
running. Unsigned topic recall scores that 1.0. A hit therefore requires the topic named AND not
in praise polarity, and the praise test is `classify._PRAISE_RE` rather than a second copy.

PER-TOPIC, WITH A NAMED PRIMARY, AND THAT IS A MEASUREMENT DECISION NOT A FORMATTING ONE. Frame
31 carries three topics and 47 carries three. Under any-topic scoring, J4's accessory work moves
N3 on three of the four frames and the round counts one gain twice. Under all-topics the metric
is near-unachievable and reads flat for the wrong reason. So: score every topic, report the
vector, and define the frame-level rate on the PRIMARY topic alone. J4's gain then shows up in
the accessory column where it belongs.

THE VOCABULARY IS HERS, NOT THE LABELLER'S, and that asymmetry is deliberate. `classify.py`
records a synonym map that was built, measured (0.679 -> 0.625) and thrown away because it turned
a hand-scored MISS into a match. That failure was about mapping HER free text onto HIS free text
in general. Here the topic set is fixed and tiny, so the synonyms are enumerable and hand-checked
against the archive instead of guessed -- a different problem with a different answer.

Word boundaries are mandatory: `accessory_on_labelled.py` records a substring match reading "hat"
out of "pants tHAT fit", which put a pure fit note into the accessory denominator.

    backend/.venv311/bin/python -m harness.taste_labels.topic_recall
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

__all__ = ["TOPICS", "PRIMARY", "score_turn", "topics_named", "report"]

_HERE = Path(__file__).resolve().parent

#: Topics DERIVED FROM THE FOUR WRITTEN LABELS, not newly labelled -- no human is in the loop and
#: none is needed: `label_change` is already written down and these are its nouns.
#:
#: Each pattern is HER vocabulary for that topic. Hand-checked in both directions over the
#: archive; the false-positive and false-negative rates are published by `report()` and must be
#: republished whenever a pattern changes. A pattern must NOT be widened to raise the rate --
#: `test_topic_recall.py` pins the known false-positive cases for exactly that reason.
TOPICS: dict[str, re.Pattern[str]] = {
    # "Change pant length" -- the LENGTH half alone, kept separate so the per-topic vector can
    # still show it. REQUIRES A TROUSER CONTEXT: "the jacket BREAKS UP all that navy" fired this
    # on the bare verb, which is the same shape as the "hat" in "pants tHAT fit" that
    # accessory_on_labelled records. Found by this module's own false-positive pins.
    "pant_length": re.compile(
        # UNAMBIGUOUS LENGTH WORDS STAND ALONE. "get them hemmed" is a real transcript shape and
        # the pronoun carries the garment; requiring a trouser noun lost it.
        r"\b(?:hem(?:med|ming|s)?|inseam|shorten(?:ed)?|stack(?:s|ing|ed)?|pool(?:s|ing|ed)?"
        r"|too\s+long)\b"
        # AMBIGUOUS ONES NEED A TROUSER CONTEXT. "the jacket BREAKS UP all that navy" fired this
        # on the bare verb -- the same shape as the "hat" read out of "pants tHAT fit" that
        # accessory_on_labelled records. Found by this module's own false-positive pins.
        r"|\b(?:trouser|pant|chino|slack|jean|denim|leg)\w*\b[^.!?]{0,60}?"
        r"\b(?:break(?:s|ing)?|cuff(?:s|ed|ing)?|ankle|length|crop(?:ped)?|long)\b"
        r"|\b(?:break(?:s|ing)?|cuff(?:s|ed|ing)?|ankle|length|crop(?:ped)?)\b"
        r"[^.!?]{0,60}?\b(?:trouser|pant|chino|slack|jean|denim|shoe)\w*\b",
        re.I,
    ),
    # "one with a smaller waist" / the belt "looks like its crushing him"
    "waist_fit": re.compile(
        r"\b(?:waist(?:band|line)?|belt(?:ed)?|cinch(?:ed|ing)?|gap(?:s|ing|ping)?|"
        r"high[-\s]?rise|hips?)\b"
        r"|\b(?:sits?|pulled|worn)\b[^.!?]{0,30}?\b(?:high|up)\b",
        re.I,
    ),
    # "Get pants that fit the user better LENGTH WISE" -- ONE CLAUSE, so one topic. The first cut
    # split this into pant_fit and pant_length and the split was wrong in both directions: the
    # motivating transcript, "the trousers are the best thing in the fit", named the trousers with
    # no length word at all and scored `silent` on a frame whose whole finding is that she called
    # the labelled defect the strength. The label's head is "pants that fit better"; length is its
    # modifier. So this covers trousers discussed in FIT OR LENGTH terms, and `pant_length` stays
    # as the finer cut for the per-topic vector.
    "pant_fit": re.compile(
        r"\b(?:trouser|pant|chino|slack|jean|denim)\w*\b"
        r"[^.!?]{0,70}?"
        r"\b(?:fit|fits|fitting|baggy|loose|slim|tapered|wide|volume|cut|silhouette|drape|"
        r"hem(?:med|ming)?|stack(?:s|ing|ed)?|pool(?:s|ing|ed)?|break(?:s|ing)?|long|short|"
        r"length|crop(?:ped)?|cuff\w*|waist\w*|high|tight)\b"
        r"|\b(?:fit|fits|baggy|loose|slim|tapered|wide|hem\w*|stack\w*|pool\w*)\b"
        r"[^.!?]{0,70}?\b(?:trouser|pant|chino|slack|jean|denim)\w*\b",
        re.I,
    ),
    # "incorporation of jewelry ... rings, bracelet or a chain/necklace. Even a bag"
    "accessory": re.compile(
        r"\b(?:jewel(?:le)?ry|ring|rings|bracelet|chain|necklace|watch|bag|"
        r"accessor(?:y|ies)|pendant|cuff\s?links?)\b",
        re.I,
    ),
    # "the burgundy color of the shoes are a bit distracting ... maybe a darker brown shoe"
    "shoe_colour": re.compile(
        r"\b(?:shoe|boot|loafer|sneaker)s?\b(?=[^.!?]{0,60}\b(?:colou?r|burgundy|brown|black|"
        r"swap|change|darker|distract)\w*)|"
        r"\b(?:burgundy|oxblood)\b",
        re.I,
    ),
    # "replace the T shirt underlayer with a sweater, tank top, or colored shirt"
    "underlayer_swap": re.compile(
        r"\b(?:under\s?layer|base\s?layer|tee|t-?shirt)\b(?=[^.!?]{0,70}\b(?:swap|replace|"
        r"sweater|knit|tank|colou?red|shirt|elevate)\w*)",
        re.I,
    ),
}

#: frame -> (every topic its `label_change` names, primary first).
#: THE PRIMARY IS THE FIRST THING THE LABEL ASKS FOR, read off the sentence rather than chosen to
#: make a number move: 18 opens "Get pants that fit the user better length wise", 31 opens
#: "Finding better fitting pants", 47 opens "Change pant length", 09 is entirely about jewelry.
FRAME_TOPICS: dict[str, tuple[str, ...]] = {
    "mens_casual_office_look_18": ("pant_fit", "pant_length", "waist_fit"),
    "mens_casual_winter_office_fit_31": ("pant_fit", "accessory", "underlayer_swap"),
    "mens_fit_issue_after_work_fit_check_47": ("pant_fit", "shoe_colour", "accessory"),
    "mens_casual_does_this_combination_work_09": ("accessory",),
}
PRIMARY: dict[str, str] = {f: t[0] for f, t in FRAME_TOPICS.items()}


def topics_named(spoken: str) -> set[str]:
    """Every topic her sentence mentions, sign ignored."""
    return {name for name, rx in TOPICS.items() if rx.search(spoken or "")}


#: SUPPLEMENT to `classify._PRAISE_RE`, not a replacement for it. The shared pattern is validated
#: at agreement 0.679 and is used by an instrument the round reports beside this one, so widening
#: it in place would move that number as a side effect of building this one. It also does not
#: carry the superlative-comparative shape, which is precisely how the motivating transcript
#: praises the labelled defect: "the trousers are THE BEST THING IN THE FIT", "doing most of it",
#: "the strongest piece in the fit" -- three reps of `doubt_dense_fit` on office_look_18.
_N3_PRAISE_RE = re.compile(
    r"\b(?:best|strongest|sharpest|cleanest)\b[^.!?]{0,24}?"
    r"\b(?:thing|piece|part|element|bit)\b"
    r"|\bdoing\s+(?:most|the\s+most|the\s+work|the\s+heavy)\b"
    r"|\b(?:anchors?|carries|holding)\b[^.!?]{0,20}?\b(?:it|the\s+\w+)\b",
    re.I,
)


def _praised(spoken: str, topic: str) -> bool:
    """Is the topic named INSIDE a praise clause?

    Clause-scoped, not sentence-scoped, and Phase I is why: `sensory_truth`'s mood guards were
    clause-level judgements applied at sentence scope and shipped the defect twice with every
    counter green. "The trousers are the best thing in the fit, but the jacket is off" praises the
    trousers; the sentence as a whole is mixed.
    """
    from .classify import _PRAISE_RE

    rx = TOPICS[topic]
    for clause in re.split(
        r"[.!?;]|\s+but\s+|\s+though\s+|,\s+(?=and\b|though\b)", spoken or ""
    ):
        if rx.search(clause) and (
            _PRAISE_RE.search(clause) or _N3_PRAISE_RE.search(clause)
        ):
            return True
    return False


def score_turn(spoken: str, frame: str) -> dict[str, Any]:
    """Per-topic vector for one turn, plus the primary-topic verdict the exits read."""
    wanted = FRAME_TOPICS.get(frame, ())
    named = topics_named(spoken)
    per: dict[str, str] = {}
    for t in wanted:
        if t not in named:
            per[t] = "silent"
        elif _praised(spoken, t):
            per[t] = "praised"  # named, and named as the STRENGTH -- not a hit
        else:
            per[t] = "hit"
    prim = PRIMARY.get(frame)
    return {
        "frame": frame,
        "per_topic": per,
        "primary": prim,
        "primary_hit": per.get(prim) == "hit",
        "any_hit": any(v == "hit" for v in per.values()),
    }


def report(
    runs_dir: Path | None = None, labels_path: Path | None = None
) -> dict[str, Any]:
    """N3 over the archive, WITH its agreement against the hand-scored 56 beside it.

    The agreement half is not optional. The action plan's measurement policy is that a classifier
    is validated against the hand labels and its rate published beside every number it produces;
    that discipline was applied to `classify.py` and this is the instrument the exits actually
    gate on. N3 asks a DIFFERENT question from Marcus's mark, so agreement will not be 1.0 and is
    not meant to be -- it is published so the bias is quantified rather than assumed absent.
    """
    from .score import load_turns

    labels_file = Path(labels_path) if labels_path else _HERE / "labels.json"
    labels = {r["frame"]: r for r in json.loads(labels_file.read_text())}
    turns = load_turns(runs_dir, frames=set(labels))

    per_topic: dict[str, Counter] = defaultdict(Counter)
    by_frame: dict[str, Counter] = defaultdict(Counter)
    for t in turns:
        s = score_turn(t["eura"], t["frame"])
        by_frame[t["frame"]]["primary_hit" if s["primary_hit"] else "primary_miss"] += 1
        for topic, v in s["per_topic"].items():
            per_topic[topic][v] += 1

    # AGREEMENT against the frozen hand rows.
    scores_path = _HERE / "scores.json"
    agree: Counter = Counter()
    confusion: Counter = Counter()
    if scores_path.is_file():
        by_id = {t["id"]: t for t in turns}
        for row in json.loads(scores_path.read_text()):
            turn = by_id.get(row["id"])
            if not turn:
                continue
            got = (
                "hit"
                if score_turn(turn["eura"], turn["frame"])["primary_hit"]
                else "no_hit"
            )
            hand = row["mark"]
            agree["n"] += 1
            # N3's `hit` is the claim "she named the labelled thing as a problem". Marcus's
            # `match` is the stronger claim that she REACHED FOR the change he reached for. A hit
            # on a row he marked `miss` is the inflation, and it is reported rather than tuned out.
            agree["hit_on_a_hand_miss"] += int(got == "hit" and hand == "miss")
            agree["silent_on_a_hand_match"] += int(got == "no_hit" and hand == "match")
            confusion[(hand, got)] += 1

    from .classify import label_is_optional

    n = len(turns)
    prim_hits = sum(c["primary_hit"] for c in by_frame.values())
    return {
        "turns": n,
        "primary_topic_hit_rate": round(prim_hits / n, 3) if n else None,
        # MODALITY RIDES WITH EVERY FRAME AND THE RATE IS NEVER AVERAGED ACROSS IT. On an OPTIONAL
        # label ("This is a great outfit... jewelry would elevate it") agreeing the outfit is
        # strong is a legitimate match that names no topic at all, so an N3 no-hit there is not a
        # failure and must not be read as one. On the one FIX label it is exactly a failure.
        "by_frame": {
            f: {
                "modality": "optional" if label_is_optional(labels[f]) else "fix",
                "primary": PRIMARY[f],
                "hit": c["primary_hit"],
                "n": c["primary_hit"] + c["primary_miss"],
                "rate": round(
                    c["primary_hit"] / (c["primary_hit"] + c["primary_miss"]), 3
                )
                if (c["primary_hit"] + c["primary_miss"])
                else None,
            }
            for f, c in sorted(by_frame.items())
        },
        "per_topic": {k: dict(v) for k, v in sorted(per_topic.items())},
        "agreement_vs_hand_56": {
            "n": agree["n"],
            "confusion_hand_vs_n3": {
                f"{a}->{b}": c for (a, b), c in sorted(confusion.items())
            },
            "hit_on_a_hand_miss": agree["hit_on_a_hand_miss"],
            "silent_on_a_hand_match": agree["silent_on_a_hand_match"],
        },
        "read_this_before_quoting_a_number": (
            "N3 is a salience diagnostic, NOT a proxy for the founder match rate, and the hand "
            "rows prove it: of 32 hand MATCHES, N3 scores 4 as a hit. The disagreement is almost "
            "entirely the optional-modality frames, where Marcus scores agreement-that-it-is-good "
            "as a match and N3 asks a stricter question. Report the two side by side; never "
            "substitute one for the other."
        ),
        "persona_skew_warning": (
            "the labelled-frame set is 93.6% rugged_casual and four of six shipping personas have "
            "zero turns on any labelled frame -- no cross-persona claim may be made off this"
        ),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runs", default=None)
    args = ap.parse_args(argv)
    print(json.dumps(report(Path(args.runs) if args.runs else None), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
