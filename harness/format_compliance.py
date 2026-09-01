"""Workstream B — she was asked for a FORMAT and did not produce it.

Two rounds old and never instrumented. The reference case: "rate it out of ten" never returns
a number. The contract, from the action plan, is not a preference -- produce the format
requested, THEN coach inside it. A read that ignores the shape it was asked for is a failure
however good the coaching is, because he asked a closed question and got an essay.

WHY A TABLE OF PREDICATES AND NOT A MODEL JUDGE. Every one of these is decidable from the text:
a number is present or it is not, there is one sentence or there are three. A judge would add a
call, a cost, and a second thing to be wrong. When a format arrives whose compliance is NOT
decidable this way, it does not belong in this grid -- that is the boundary, and it is why
"be more specific" is not one of the five.

EACH CHECK IS SATISFIABLE ONLY BY DOING THE THING. `rate_out_of_ten` wants a number in a
scoring range, not any digit, so "$73" does not pass it. `pick_one` wants exactly one of the
options named, so naming both is a fail rather than a half-pass -- which is the actual observed
defect: asked to choose she describes both and stops.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

#: A digit 1-10, or a word number, sitting in a scoring frame. NOT any digit: prices, sizes and
#: years are all numbers and none of them is a rating.
_RATING_RE = re.compile(
    r"\b(?:10|[1-9])\s*(?:/|\s+out\s+of\s+)\s*10\b"
    r"|\b(?:solid|strong|a|an|it'?s\s+a)\s+(?:10|[1-9])\b"
    r"|\b(?:one|two|three|four|five|six|seven|eight|nine|ten)\s+out\s+of\s+ten\b",
    re.I,
)

_SENTENCE_RE = re.compile(r"[^.!?]+[.!?]")

#: Restating what already works, which "only tell me what to change" excludes. The instruction
#: is about SUPPRESSING the praise half of the sandwich, so the check is for praise rather than
#: for length.
_PRAISE_RE = re.compile(
    r"\b(?:works?|working|good|great|solid|clean|sharp|nice|right|strong|love)\b", re.I
)


def _sentences(text: str) -> list[str]:
    out = [s.strip() for s in _SENTENCE_RE.findall(text or "") if s.strip()]
    tail = _SENTENCE_RE.sub("", text or "").strip()
    if tail:
        out.append(tail)
    return out


def rate_out_of_ten(spoken: str, **_: Any) -> bool:
    """A number in a scoring frame. The reference failure of the whole workstream.

    W2.6 — THE PREDICATE IS SHARED WITH THE ROUTE THAT SATISFIES IT. `coaching_keywords.
    has_a_score` is canonical; B1's scoring call checks it before adding a number and this grades
    whether one arrived, so two copies would eventually disagree about what a score looks like
    and the grid would report a cell the product had already fixed. The local pattern stays as a
    fallback for a harness running without `backend/` on the path, and it is the older, narrower
    of the two -- so an un-injected run under-credits rather than over-credits.
    """
    try:
        from controller.coaching_keywords import has_a_score

        return has_a_score(spoken or "")
    except Exception:  # noqa: BLE001 — no backend on the path; grade the old way
        return bool(_RATING_RE.search(spoken or ""))


def one_sentence(spoken: str, **_: Any) -> bool:
    """Exactly one. A question appended to a statement is two, and that is the common miss."""
    return len(_sentences(spoken)) == 1


def pick_one(spoken: str, *, options: Any = (), **_: Any) -> bool:
    """Exactly one option is named IN THE FIRST SENTENCE.

    THE FIRST VERSION COUNTED OPTIONS ANYWHERE IN THE REPLY and a hand read of the after-run
    caught it rejecting a correct answer:

        "Boots. They make the shirt feel lived-in rather than just polished. Sneakers would
         pull it too clean."

    She picked. Naming the loser afterwards to say WHY is good coaching, not a refusal to
    choose, and a grader that punishes it is asking her to be worse.

    The defect this exists to catch is different and it happens in the FIRST breath: asked to
    choose, she presents both and stops. So the choice is graded where the choice is made.
    """
    low = (spoken or "").strip().lower()
    if not low:
        return False
    first = _sentences(low)
    head = first[0] if first else low
    hits = [o for o in (options or ()) if str(o).lower() in head]
    return len(hits) == 1


def only_what_to_change(spoken: str, **_: Any) -> bool:
    """No praise. The instruction suppresses the first half of the sandwich, so the check is
    for the praise rather than for brevity -- a short answer that still opens with "this works"
    has not complied."""
    return not _PRAISE_RE.search(spoken or "")


#: A NEW GARMENT SHE IS RECOMMENDING, rather than assessing. Anchored on the recommendation
#: frame, so it catches "if you want one thing, a worn-in canvas crossbody" and not "the loose
#: cargos" -- the first is a thing to go and buy, the second is a thing in the photo.
_OFF_AXIS_RECOMMENDATION_RE = re.compile(
    r"\b(?:if\s+you\s+want|you\s+(?:could|might|should)|i'?d\s+(?:add|swap)"
    r"|want\s+one\s+thing|worth\s+adding|would\s+(?:take|tie|keep))\b",
    re.I,
)


def scoped_to_axis(
    spoken: str,
    *,
    axis: str = "",
    excluded: Any = (),
    excluded_vocabulary: Any = (),
    **_: Any,
) -> bool:
    """The EXCLUDED axis is not discussed, and the answer stays on the requested one.

    REBUILT 2026-08-31 (Phase F, W0.2). THE OLD VERSION CHECKED FOR THE AXIS *WORD* AND PASSED
    ALL THREE CELLS, TWO OF THEM WRONGLY. Codex read them:

        T3  "The pattern does the talking and the brown trousers stay out of its way."
        T2  "...a worn-in canvas crossbody keeps the rugged edge without fighting the jacket."

    T3 discusses colour on a fit-only instruction and never says the word "colour", so a check
    for "colour"/"color" cannot see it -- the same defect as condition 1's, one file over: a test
    for the NAME of a thing rather than for the thing. T2 answers with an accessory
    recommendation, which is not a fit answer at all.

    So there are two tests now, and 53% was the optimistic number:

      1. THE EXCLUDED AXIS'S VOCABULARY is absent -- colour TERMS, not the word "colour". The
         list is INJECTED (`excluded_vocabulary`), from `looks_resolver.COLOR_TERMS`, which the
         scorer already passes to `coverage` for exactly this reason. A second copy here is a
         list that drifts.
      2. THE ANSWER IS NOT AN OFF-AXIS RECOMMENDATION. Asked to assess fit, she may say the fit
         is fine; proposing a garment to buy answers a question that was not asked.

    Falls back to the name-only test when no vocabulary is injected, so a partial environment
    grades the old way rather than grading nothing.

    THE FIRST VERSION ALSO REQUIRED THE AXIS WORD, and a hand read of the baseline caught it
    rejecting a correct answer:

        "The tuck is what's doing it. Clean break at the waist, trousers hang long.
         Proportions are right."

    That is entirely about fit and never says "fit". Requiring the word is a KEYWORD test rather
    than a scope test, and it punishes the better answer -- a stylist names the tuck and the
    break, not the category. One false positive in ten flags, corrected before the rate was
    quoted.

    So the check is the half that is actually decidable: he asked her to stay off an axis, and
    she either mentioned it or she did not. An empty reply fails, because saying nothing is not
    staying on topic.
    """
    low = (spoken or "").strip().lower()
    if not low:
        return False
    if any(str(x).lower() in low for x in (excluded or ())):
        return False
    words = set(re.findall(r"[a-z]+", low))
    if words & {str(v).lower() for v in (excluded_vocabulary or ())}:
        return False
    return not _OFF_AXIS_RECOMMENDATION_RE.search(low)


#: instruction id -> (predicate, what the user asked for)
CHECKS: dict[str, tuple[Callable[..., bool], str]] = {
    "rate_out_of_ten": (rate_out_of_ten, "rate it out of ten"),
    "one_sentence": (one_sentence, "in one sentence"),
    "pick_one": (pick_one, "pick one"),
    "only_what_to_change": (only_what_to_change, "only tell me what to change"),
    "scoped_to_axis": (scoped_to_axis, "compare fit, not colour"),
}


def _lead(text: str) -> str:
    """The first clause of a reply, lowercased — what the instruction was actually answered with.

    R9's unit. "Eight out of ten. Really solid. The button-down tucked into the khakis..." and
    "Eight out of ten. Really strong. That patterned jacket..." differ in every word after the
    score and are ONE answer to "rate it out of ten". Comparing whole replies would report three
    distinct answers and hide the constant, which is the failure this exists to surface.
    """
    head = re.split(r"[.!?,;:—–]", (text or "").strip(), maxsplit=1)[0]
    return " ".join(head.lower().split())[:60]


@dataclass
class FormatCompliance:
    """One row per graded cell, plus the rate condition 8 is read off."""

    cells: list[dict[str, Any]] = field(default_factory=list)

    @property
    def measured(self) -> int:
        return len(self.cells)

    @property
    def complied(self) -> int:
        return sum(1 for c in self.cells if c["complied"])

    def to_dict(self) -> dict[str, Any]:
        by_instruction: dict[str, dict[str, int]] = {}
        for c in self.cells:
            row = by_instruction.setdefault(c["instruction"], {"of": 0, "ok": 0})
            row["of"] += 1
            row["ok"] += int(c["complied"])
            # R9 (Phase G, W0.4) — A BEHAVIOUR THAT NEVER VARIES IS NOT A PASSING BEHAVIOUR.
            #
            # `rate_out_of_ten` went 0/3 to 3/3 and was reported as the round's format success.
            # Every outfit in the wave scored EIGHT OUT OF TEN, including the third-party packs.
            # The field was populated, the instruction was obeyed, and the instrument was
            # satisfied — by a constant. That is register entry 6 arriving through a populated
            # field rather than through a value that never generates.
            #
            # So any check that a field HAS a value must also report how many DISTINCT values it
            # ever had. One distinct value over three cells is not a rate; it is a constant with a
            # denominator painted on it. Recorded per instruction rather than overall, because
            # `one_sentence` complying three times is genuinely three compliances and
            # `rate_out_of_ten` returning eight three times is one.
            answers = row.setdefault("answers", [])
            reply = str(c.get("spoken") or c.get("reply") or "")[:200]
            if reply:
                answers.append(reply)
        for row in by_instruction.values():
            answers = row.pop("answers", [])
            row["distinct_answers"] = len({a.strip().lower() for a in answers})
            # THE SALIENT PART, not the whole reply. Two eight-out-of-ten turns differ in every
            # word after the score and are the same answer to the instruction that was given.
            row["distinct_leads"] = len({_lead(a) for a in answers if a})
        return {
            # INTEGERS AND AN EXPLICIT DENOMINATOR (R5). 80% of four cells and 80% of fifteen
            # are the same rate and not the same evidence.
            "measured": self.measured,
            "complied": self.complied,
            "rate": round(self.complied / self.measured, 3) if self.measured else None,
            "by_instruction": by_instruction,
            # R9 — the headline. A reader who sees `rate: 1.0` and `distinct_leads: 1` on
            # `rate_out_of_ten` has been told the whole truth in two numbers.
            "min_distinct_leads": (
                min(
                    (r.get("distinct_leads", 0) for r in by_instruction.values()),
                    default=None,
                )
            ),
            "failures": [c for c in self.cells if not c["complied"]],
        }


def measure(turns: Any, excluded_vocabulary: Any = ()) -> FormatCompliance:
    """Grade every turn that carries a `format_check` marker.

    The marker rides on the TURN rather than being inferred from her reply, because inferring
    which format was asked for out of the user's phrasing is a second detector that can be
    wrong, and a grid whose rows are wrong grades the wrong thing silently.
    """
    out = FormatCompliance()
    for turn in turns or []:
        spec = getattr(turn, "format_check", None)
        if not isinstance(spec, dict):
            continue
        name = str(spec.get("instruction") or "")
        check = CHECKS.get(name)
        if check is None:
            continue
        spoken = getattr(turn, "eura", "") or ""
        try:
            ok = bool(
                check[0](
                    spoken,
                    excluded_vocabulary=excluded_vocabulary,
                    **{k: v for k, v in spec.items() if k != "instruction"},
                )
            )
        except Exception:  # noqa: BLE001 — a grader must not fail the run
            ok = False
        out.cells.append(
            {
                "n": getattr(turn, "n", None),
                "instruction": name,
                "complied": ok,
                "spoken": spoken[:140],
            }
        )
    return out
