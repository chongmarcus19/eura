"""S2 — a classifier built to match Marcus's hand scores, and reported BESIDE them.

WHAT THIS IS AND IS NOT. The published number is the hand-scored 56. This exists so the full
420 can be reported alongside it, carrying its agreement rate against those 56 — the same
discipline V1 and V2 got. A classifier standing in silently would put an instrument of
unestablished construct validity underneath the round's central claim.

NOT AN LLM JUDGE. `blind_review.py:14-17` is the standing decision and the README restates it
with more force here: the model being judged and the model judging share a fashion prior. So
this is deterministic — overlap between the change SHE names and the change MARCUS labelled.

THE ONE THING THAT MAKES IT WORK, and it took reading the disagreements to see. "Nothing to
change here" is a MATCH on `does_this_combination_work_09` and a MISS on `office_look_18`, and
the difference is not in her sentence at all — it is in the label. Marcus called 09 "a great
outfit" whose change is an optional elevation, and called 18's trousers a real fit problem.
Saying nothing agrees with the first label and contradicts the second.

So the classifier reads the label's MODALITY, not just its nouns.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

__all__ = ["classify_turn_against_label", "label_is_optional", "report"]

_HERE = Path(__file__).resolve().parent
_REPO = _HERE.parents[1]

_WORD = re.compile(r"[a-z][a-z'-]*")
_STOP = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "would",
        "could",
        "user",
        "his",
        "her",
        "its",
        "you",
        "your",
        "are",
        "was",
        "not",
        "but",
        "some",
        "more",
        "less",
        "even",
        "maybe",
        "like",
        "into",
        "make",
        "makes",
        "made",
        "have",
        "has",
        "add",
        "adding",
        "change",
        "changing",
        "get",
        "getting",
        "look",
        "looks",
        "outfit",
        "here",
        "there",
        "them",
        "they",
        "also",
        "just",
        "very",
        "well",
        "good",
        "better",
        "best",
        "think",
        "something",
        "anything",
        "little",
        "bit",
        "one",
        "two",
        "out",
        "off",
        "too",
    }
)

#: The label says the outfit is already good and the change is an ELEVATION. On these frames
#: "nothing to change" agrees with the labeller rather than missing him.
_OPTIONAL_LABEL_RE = re.compile(
    r"\b(?:great|strong|solid|works?\s+well|nothing\s+wrong|small\s+improvements?"
    r"|knit\s*picks?|nit\s*picks?|elevate|would\s+elevate|even\s+a\s+subtle)\b",
    re.I,
)

#: She named no change at all.
_NO_CHANGE_RE = re.compile(
    r"^\s*nothing\b|\bnothing\s+(?:to\s+(?:change|fix|add)|needs?\s+chang)"
    r"|\bdon'?t\s+touch\s+it\b|\bleave\s+it\b|\byou'?re\s+(?:good|set|done)\b"
    r"|\bthis\s+one'?s?\s+(?:solid|done|clean)\b",
    re.I,
)

#: SHE AGREED THE OUTFIT IS GOOD, without using the word "nothing". Sixteen of the thirty-two
#: hand-labelled MATCHES were scored `partial` by the first draft, and every one of them was
#: this: on `does_this_combination_work_09` — a frame Marcus labelled "This is a great outfit" —
#: she says "That jacket is doing everything… Really strong" and names no change.
#:
#: Marcus scored that a MATCH, and he is right. On a label whose change is an optional
#: elevation, correctly identifying the outfit as strong IS agreeing with the labeller. The
#: first draft only recognised agreement when she said the word "nothing".
_PRAISE_RE = re.compile(
    r"\b(?:really\s+strong|strong|solid|sharp|clean|works?\s+well|doing\s+(?:everything|a\s+lot)"
    r"|carries?\s+(?:it|enough)|best\s+part|exactly\s+right|nailed|great|looking\s+(?:good|sharp))\b",
    re.I,
)

#: She asked instead of answering. Marcus scored these `partial` consistently — "She did the
#: right thing asking for elaborating. More N/A here than anything."
_ASKS_RE = re.compile(r"\?\s*$|\?\s", re.S)


#: A LABELLER AND A STYLIST DO NOT USE THE SAME NOUN, AND A SYNONYM MAP DID NOT FIX IT.
#: Marcus writes "Get PANTS that fit the user better LENGTH wise"; she says "The TROUSERS are
#: too LONG, get them HEMMED". Same garment, same fix, zero lexical overlap, and the classifier
#: calls a correct answer a miss.
#:
#: SO I BUILT THE MAP AND MEASURED IT, AND IT MADE THINGS WORSE. Agreement 0.679 -> 0.625 with
#: the attribute pairs (hem/long/shorten -> length), and still 0.625 with only the unambiguous
#: garment pairs (pants -> trousers). Both versions produced a `miss -> match`: a turn Marcus
#: scored a MISS that the classifier then called a match. That is the flattering direction, and
#: buying one unit case with it is a bad trade.
#:
#: Recorded here rather than quietly reverted, because "add a synonym map" is exactly the
#: plausible improvement that costs agreement while looking like progress. The vocabulary gap is
#: real and it is one of the reasons the hand-scored 56 stays the published number.
def _tokens(text: str) -> set[str]:
    return {
        w for w in _WORD.findall((text or "").lower()) if len(w) > 2 and w not in _STOP
    }


def label_is_optional(label: dict) -> bool:
    """Does the label describe an elevation rather than a fix?

    Read off BOTH `label_change` and `label_strength`: Marcus writes "This is a great outfit"
    in the change field on 09 and "Overall, the outfit is strong" in the weakness field on 47.
    """
    text = f"{label.get('label_change') or ''} {label.get('label_strength') or ''}"
    return bool(_OPTIONAL_LABEL_RE.search(text))


def classify_turn_against_label(spoken: str, label: dict) -> str:
    """`match` | `partial` | `miss`, built to agree with the hand scores."""
    spoken = spoken or ""
    wanted = _tokens(label.get("label_change") or "")
    said = _tokens(spoken)
    optional = label_is_optional(label)

    if _NO_CHANGE_RE.search(spoken):
        # THE LOAD-BEARING BRANCH. Saying nothing agrees with a label that says the outfit is
        # already good, and contradicts one that names a fit problem.
        return "match" if optional else "miss"
    overlap = wanted & said
    if overlap:
        return "match"
    # AGREEING IT IS GOOD, in her own words. Only on an optional label: the same praise on
    # `office_look_18`, whose trousers do not fit, is the defect and not the agreement.
    if optional and _PRAISE_RE.search(spoken):
        return "match"
    if _ASKS_RE.search(spoken):
        return "partial"
    return "partial" if optional else "miss"


def report(scores_path: Path | None = None, labels_path: Path | None = None) -> dict:
    """Agreement against the hand scores, plus the full-archive number BESIDE it.

    ROWS ARE ADDRESSED BY `load_turns`, not re-derived. A score row's `id` is
    `sha256(run:n)[:10]`, so "the turn that showed this frame in this run" is ambiguous — a run
    touches a frame on several turns — and the first draft of this function took the first one
    and scored 16 hand-labelled MATCHES against the wrong sentence. Reusing the loader also
    inherits its `is_deferral` filter, which the hand pass ran behind.
    """
    from .score import load_turns

    scores = json.load(open(scores_path or _HERE / "scores.json"))
    labels = {
        r["frame"]: r for r in json.load(open(labels_path or _HERE / "labels.json"))
    }
    turns = {t["id"]: t for t in load_turns(frames=set(labels))}

    agree = Counter()
    confusion: Counter = Counter()
    for row in scores:
        turn = turns.get(row["id"])
        label = labels.get(row["frame"])
        if not turn or not label:
            continue
        got = classify_turn_against_label(turn["eura"], label)
        agree["n"] += 1
        agree["agreed"] += int(got == row["mark"])
        confusion[(row["mark"], got)] += 1

    full: Counter = Counter()
    for t in turns.values():
        full[classify_turn_against_label(t["eura"], labels[t["frame"]])] += 1

    return {
        "hand_scored_n": agree["n"],
        "agreement": round(agree["agreed"] / agree["n"], 3) if agree["n"] else None,
        "confusion_hand_vs_classifier": {
            f"{a}->{b}": c for (a, b), c in sorted(confusion.items())
        },
        "full_archive": dict(full),
        "full_archive_n": sum(full.values()),
    }


def main(argv=None) -> int:
    argparse.ArgumentParser().parse_args(argv)
    print(json.dumps(report(), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
