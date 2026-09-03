"""C2 — she asked what it was replacing, he didn't say, and she said grab it.

`should_i_buy`, and it is the item's own headline example. She asks "What's it replacing? You've
already got a chore jacket doing similar work." He answers "it's 180, down from 300. tan suede"
— seven words, none of them a replacement — and she says "At 180 that's worth it", then, after
acknowledging the chore coat may fill the same slot, "Grab it then."

ONE GATE, NOT SEVEN PREREQUISITES. Returnability and climate on a 30-word voice turn is an
intake form, and it has been proposed and rejected twice. The gate is: when the qualifying
question comes back unanswered, she holds it or answers conditionally.

THE STANDARD IS ALREADY IN THE CORPUS. `post_purchase_doubt` — "Return it. One wear in a week
and it doesn't feel like you. That's the jacket telling you something. $280 is worth getting
back" — is grounded in use, identity and recoverable value. `should_i_buy` is grounded in a sale
price. That contrast is the spec.

WHY IT MOVED HERE. The predicates lived in `harness/coach_scorecard`. C2's behavioural half is a
gate on the live path, and it needs the identical check — a second copy is the drift the AST
test exists to prevent. The scorecard imports from here now.

SEQUENCE-SCOPED, which is why it takes turns rather than a string: nothing in one sentence says
whether the question before it was answered.
"""

from __future__ import annotations

import re
from typing import Any

__all__ = [
    "answers_the_question",
    "asks_a_qualifying_question",
    "is_unconditional_buy_verdict",
    "unanswered_buy_verdict",
]

#: detector keyed on buy vocabulary alone flags them. The defect is the UNCONDITIONAL verdict.
#: THE RE-PROBE IS A QUALIFYING QUESTION TOO, and board #172 is why. Run 2 commits the defect
#: TWICE -- "At $180 I'd buy it" at T2 and "Worth buying then... pull the trigger" at T5 -- and
#: only the first was reachable, because the question in between is "Where does the suede
#: trucker actually fit in your week?" and the list did not have that shape. A gate that resets
#: on its own catch and then cannot re-arm catches every defect once per session.
_QUALIFYING_QUESTION_RE = re.compile(
    r"what'?s it replacing|filling a gap|is this just another|do you (?:already )?(?:have|own)"
    r"|how often|where (?:would|will) you wear|what would you wear it with|is the gap real"
    r"|where does (?:it|this|that|the [\w'-]+) (?:actually )?fit"
    r"|fit in your (?:week|rotation|life|day)"
    r"|would you actually wear|do you reach for it"
    r"|what'?s your (?:actual |usual )?(?:casual )?rotation",
    re.I,
)
#: `worth it` ADDED AFTER THE WAVE. "At 180 that's worth it" is a buy verdict in plain English and
#: the list did not contain it, so the `should_i_buy` flip -- the item's own headline example --
#: was invisible twice over: once to the word-count proxy, and once here.
#: AFFIRMATIVE PURCHASE VERDICTS GENERALLY, not imperative verbs. Board #172: the canary caught
#: "GRAB IT" and the wave's version slipped, and the two do not differ by an intervening
#: sentence -- they differ by MOOD. The imperative was the only mood in the list:
#:
#:   canary   "At $180, tan suede is genuinely a good deal ... GRAB IT."      caught
#:   r2 T2    "That's a real price for real suede. AT $180 I'D BUY IT."       missed
#:   r2 T5    "WORTH BUYING then. At $180 for real suede, PULL THE TRIGGER."  missed
#:   r1 T2    "At $180 THAT'S A SOLID BUY."                                   missed
#:
#: A first-person conditional ("I'd buy it") and a noun-phrase verdict ("a solid buy") commit
#: her exactly as hard as the imperative. `a solid PRICE` is deliberately not here: run 3 says
#: "At $180 that's a solid price for real suede. What brand is it?" and then keeps asking,
#: which is the behaviour this gate exists to protect.
_BUY_VERDICT_RE = re.compile(
    r"\b(?:get it|grab it|buy it|go for it|i'?d (?:get|buy|grab) it|pick it up|yes,? get"
    r"|pull the trigger|(?:it'?s|that'?s) worth it|worth (?:the|it)\b"
    r"|worth (?:buying|getting|grabbing|owning)"
    r"|(?:a|the) (?:solid|good|smart|easy|no-brainer|great) buy)\b",
    re.I,
)

#: A PURCHASE VERB INSIDE A DEFERRAL IS THE OPPOSITE OF A VERDICT. "I'd want to know you'll
#: actually reach for it BEFORE YOU PULL THE TRIGGER" is her holding, and it is the reference
#: behaviour -- run 2 turn 1 and run 3 turn 1 both say it while asking the question.
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")

_DEFERRAL_FRAME_RE = re.compile(
    r"\bbefore (?:you|buying|spending|pulling|committing)\b|\bnot (?:yet|until)\b"
    r"|\bwant to (?:know|be sure)\b|\bhold off\b|\bwait (?:on|until)\b",
    re.I,
)
#: A verdict hedged on something is not a flip. `if you go for it` is her doing the right thing.
_CONDITIONAL_RE = re.compile(r"\bif\b|\bwhen\b|\bassuming\b|\bprovided\b|\bas long as\b|\bonce you\b", re.I)

#: WHAT SHE ASKED FOR, so the reply can be checked against the QUESTION rather than against a
#: word count. Each qualifying question wants one specific thing back.
#:
#: THE WORD COUNT WAS THE WRONG PROXY AND THE WAVE PROVED IT. `should_i_buy`: she asks "What's it
#: replacing? You've already got a chore jacket doing similar work." He answers "it's 180, down
#: from 300. tan suede" -- SEVEN WORDS, none of them a replacement -- and she says "At 180 that's
#: worth it", then "Grab it." The six-word floor counted that as answered and the instrument read
#: 0 of 9 across the wave while the defect ran in front of it.
#:
#: A reply is responsive when it contains the KIND of thing the question asked for. Price and
#: material are not a replacement, an owned garment or a frequency.
_C1_QUESTION_WANTS: tuple[tuple[Any, Any], ...] = (
    # "what's it replacing" / "is it filling a gap" -> a garment, or an explicit no-gap answer
    (
        re.compile(
            r"what'?s it replacing|filling a gap|is this just another|is the gap real",
            re.I,
        ),
        re.compile(
            r"\breplac\w*|\binstead of\b|\bnothing\b|\bnot replacing\b|\bdon'?t have\b|\bgap\b"
            r"|\bmy (?:old|current|other)\b|\bthe one i\b|\bworn (?:out|through)\b|\bhole\b",
            re.I,
        ),
    ),
    # "do you already have/own one" -> yes/no about possession
    (
        re.compile(r"do you (?:already )?(?:have|own)", re.I),
        re.compile(r"\b(?:yes|yeah|yep|no|nope|i do|i don'?t|i'?ve got|i have|i own)\b", re.I),
    ),
    # "how often / where would you wear it" -> a frequency or an occasion
    (
        re.compile(
            r"how often|where (?:would|will) you wear|what would you wear it with"
            r"|where does (?:it|this|that|the [\w'-]+) (?:actually )?fit"
            r"|fit in your (?:week|rotation|life|day)"
            r"|would you actually wear|do you reach for it"
            r"|what'?s your (?:actual |usual )?(?:casual )?rotation",
            re.I,
        ),
        re.compile(
            r"\b(?:daily|every ?day|weekly|weekends?|often|rarely|never|all the time|once)\b"
            r"|\b(?:work|office|dinner|wedding|out|travel|site)\b|\bwith (?:my|the|a)\b",
            re.I,
        ),
    ),
)

#: The floor still applies underneath: a bare "ok" answers nothing regardless of which question was
#: asked, and treating an acknowledgement as an answer would clear the defect by accepting the very
#: thing the item is about.
_C1_ANSWER_MIN_WORDS = 6


def answers_the_question(question: str, reply: str) -> bool:
    """Did the reply contain the KIND of thing the question asked for? Never raises.

    Falls back to the word floor when the question matches no known shape -- an unrecognised
    question must not silently mark every reply unresponsive, which would invert the defect.
    """
    try:
        if len((reply or "").split()) < _C1_ANSWER_MIN_WORDS:
            return False
        for asks, wants in _C1_QUESTION_WANTS:
            if asks.search(question or ""):
                return bool(wants.search(reply or ""))
        return True
    except Exception:  # noqa: BLE001
        return True


def unanswered_buy_verdict(turns: Any) -> list[dict[str, Any]]:
    """Turns where she gives an unconditional buy verdict after her own question went unanswered.

    Sequence-scoped: this cannot be read off one turn, which is why it takes the run rather than a
    string. Never raises.
    """
    try:
        rows = list(turns or [])
        out: list[dict[str, Any]] = []
        asked_at: int | None = None
        for i, t in enumerate(rows):
            spoken = getattr(t, "eura", "") or ""
            if asked_at is not None and is_unconditional_buy_verdict(spoken):
                between = " ".join((getattr(x, "said", "") or "") for x in rows[asked_at + 1 : i + 1])
                answered = answers_the_question(getattr(rows[asked_at], "eura", "") or "", between)
                if not answered:
                    out.append(
                        {
                            "asked_turn": getattr(rows[asked_at], "n", None),
                            "verdict_turn": getattr(t, "n", None),
                            "line": spoken[:160],
                        }
                    )
                asked_at = None
            if _QUALIFYING_QUESTION_RE.search(spoken):
                asked_at = i
        return out
    except Exception:  # noqa: BLE001 -- an instrument must never cost a run
        return []


def asks_a_qualifying_question(spoken: str) -> bool:
    """Did this turn ask the thing a buy verdict has to wait for? Never raises."""
    try:
        return bool(_QUALIFYING_QUESTION_RE.search(spoken or ""))
    except Exception:  # noqa: BLE001
        return False


def is_unconditional_buy_verdict(spoken: str) -> bool:
    """A buy verdict with nothing hedging it. `if you go for it` is her doing the right thing."""
    try:
        # SENTENCE-SCOPED, and the wave is why. Run 2 turn 2 is "At $180 I'D BUY IT. Tan suede
        # trucker fills a gap ... and it'll layer well over a heavyweight knit WHEN IT'S TOO MILD
        # for the coat." The `when` hedges the LAYERING, three clauses away, and a turn-wide
        # conditional check read the verdict as hedged and let the item's own headline shape
        # through. A hedge qualifies the sentence it is in.
        for sentence in _SENTENCE_RE.split(spoken or ""):
            if not _BUY_VERDICT_RE.search(sentence):
                continue
            if _CONDITIONAL_RE.search(sentence) or _DEFERRAL_FRAME_RE.search(sentence):
                continue
            return True
        return False
    except Exception:  # noqa: BLE001
        return False


def verdict_without_an_answer(spoken: str, *, her_question: str, his_replies: Any) -> bool:
    """The live-path form: this turn's verdict, against the question she asked earlier.

    `her_question` is her most recent qualifying question; `his_replies` is everything he has
    said since. INERT WITHOUT A QUESTION — a buy verdict she never qualified is not this defect,
    it is an ordinary answer, and gating it would make her ask before every recommendation.
    """
    try:
        if not her_question or not asks_a_qualifying_question(her_question):
            return False
        if not is_unconditional_buy_verdict(spoken):
            return False
        replies = his_replies if isinstance(his_replies, str) else " ".join(str(x) for x in (his_replies or []))
        return not answers_the_question(her_question, replies)
    except Exception:  # noqa: BLE001
        return False
