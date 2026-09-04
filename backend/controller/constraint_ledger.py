"""The state-ledger round's substrate: what she has committed to, assumed, asked and been told.

WHAT THIS IS FOR. Every remaining defect in the `cdv3` wave is a STATE failure, not a taste
failure. She locks an outfit and then modifies it. She asks a question, gets no answer, and
proceeds as though answered. She takes a session constraint and records it as permanent with
the scope widened. `should_i_buy` -- a single-question, zero-state pack -- is where she is
excellent. Her quality degrades in proportion to how much state the conversation asks her to
hold, and this is the structure five fixes read.

WHY A NEW MODULE, WHEN THE RULE IS TO EXTEND. `occasion_state` already holds which occasions
are open and `ItemState` already holds which garments are accepted, and both stay where they
are -- a parallel registry for either would drift the way `cv_gate` drifted from `closet_items`.
What has no home anywhere is a question with an ask count, a fact she is proceeding on without
confirmation, a preference tagged with its SCOPE, and a correction with the value it corrected.
Those four are here. Nothing else is.

THE ONE PLACE THIS DELIBERATELY DUPLICATES: `locked` stores the garment names AS SPOKEN, and it
has to. `ItemState` has no material field, and its dedup key `_phrase_key` is
`colour:subtype:family` with material dropped ON PURPOSE -- its own docstring says "black
chelseas" and "black leather chelsea boots" must collide because they are the same shoes. That
is right for a wardrobe and wrong for a lock: "brown suede loafers" and "brown leather loafers"
key identically, and they are the exact pair S1 exists to tell apart. So the lock takes a
snapshot of what she said, at the moment she said it, and compares against that.

SHAPE COPIED FROM `occasion_state`, which has survived four rounds: small dataclasses, a
`to_dict()` / `_coerce()` round trip so a row is equally valid as an object or a dict, storage
under `fsm.in_session_state`, monotonic transitions, and every predicate wrapped so it cannot
raise into a caller. `session_state.py:370` is the standing instruction not to add a second
counter; turn indices here come from `turns_elapsed`.

THIS MODULE SHIPS NO BEHAVIOUR. It has no flag, because a flag over a structure nothing reads
is a flag over nothing. Its exit is this file's tests plus S1-S5's observables.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: Where the ledger lives, beside `occasions`. Declared once and imported, unlike
#: `OCCASION_REGISTRY_KEY`, which is declared in `occasion_state` and then hardcoded as the
#: literal "occasions" at every call site.
LEDGER_KEY = "ledger"

#: Preference scope. The whole of S4 is that these are two collections and not one.
SCOPE_SESSION = "session"
SCOPE_DURABLE = "durable"

#: What a correction was about. Deliberately coarse: the value matters, the taxonomy does not.
CORRECTS_ANATOMY = "anatomy"
CORRECTS_OCCASION = "occasion"
CORRECTS_INTENT = "intent"
CORRECTS_GARMENT = "garment"


@dataclass
class LockedGarment:
    """One garment inside a lock, AS SHE SAID IT.

    `phrase` is the snapshot and is never normalised -- normalising is what loses the material.
    `key` is the coarse identity (colour:subtype:family) so a later mention of the same garment
    can be FOUND; `phrase` is what tells you it changed.
    """

    phrase: str
    key: str = ""
    occasion: str | None = None
    turn: int = 0

    def to_dict(self) -> dict:
        return {"phrase": self.phrase, "key": self.key, "occasion": self.occasion, "turn": self.turn}


@dataclass
class OpenQuestion:
    """A question she asked that has not been answered, and how many times she has asked it.

    `topic` rather than the sentence. MEASURED on `cdv3_interrupts_smoke_jordan_r3`, whose whole
    defect is three asks about one jacket: `response_rewriter._question_key` returns
    "jacket right" for "Which jacket are you in right now?" and "about asking jacket" for
    "Which jacket were you asking about?". Keying on the sentence cannot see a re-asking, which
    is also why the shipped `suppress_repeat_question` does not catch this shape.
    """

    topic: str
    asked_turns: list[int] = field(default_factory=list)
    answered: bool = False
    text: str = ""

    @property
    def ask_count(self) -> int:
        return len(self.asked_turns)

    def to_dict(self) -> dict:
        return {
            "topic": self.topic,
            "asked_turns": list(self.asked_turns),
            "answered": self.answered,
            "text": self.text,
        }


@dataclass
class Assumption:
    """A fact she proceeded on that he never confirmed, and the question he never answered.

    NEVER ELIGIBLE FOR `known_facts`. An assumption is the opposite of a fact: it is what she
    did because she stopped asking, and S3 requires her to say so out loud on the turn she makes
    it. `from_question` is kept so the turn can name what it is assuming ABOUT.
    """

    value: str
    from_question: str = ""
    turn: int = 0
    stated: bool = False

    def to_dict(self) -> dict:
        return {"value": self.value, "from_question": self.from_question, "turn": self.turn, "stated": self.stated}


@dataclass
class Preference:
    """Something he does not want, and -- the entire point -- FOR HOW LONG.

    `categories` is what HE named, and it is a list rather than a string because the defect S4
    fixes is scope widening: "no watch, no jewellery" became "No accessories, ever." Two named
    categories stay two named categories, and only `SCOPE_DURABLE` is eligible for
    `known_facts` at distillation.
    """

    categories: list[str] = field(default_factory=list)
    scope: str = SCOPE_SESSION
    turn: int = 0
    evidence: str = ""

    @property
    def is_durable(self) -> bool:
        return self.scope == SCOPE_DURABLE

    def to_dict(self) -> dict:
        return {
            "categories": list(self.categories),
            "scope": self.scope,
            "turn": self.turn,
            "evidence": self.evidence,
        }


@dataclass
class Correction:
    """He corrected her. `value` is what is now TRUE, not what he rejected.

    Storing the corrected value rather than the correction event is what lets S5 refuse a later
    turn that asserts the opposite. `cdv3_proportions_workwear_r1` T2 is the case: he says LONG
    torso and she writes "an already short torso" in the sentence that claims to accommodate
    him, so the check has to know that `field=anatomy.torso` is now `long`.
    """

    field: str
    value: str
    corrects: str = CORRECTS_ANATOMY
    turn: int = 0
    echoed: bool = False

    def to_dict(self) -> dict:
        return {
            "field": self.field,
            "value": self.value,
            "corrects": self.corrects,
            "turn": self.turn,
            "echoed": self.echoed,
        }


@dataclass
class ConstraintLedger:
    """One session's constraints. Everything here dies with the session except durable rows."""

    locked: list[LockedGarment] = field(default_factory=list)
    open_questions: list[OpenQuestion] = field(default_factory=list)
    assumptions: list[Assumption] = field(default_factory=list)
    preferences: list[Preference] = field(default_factory=list)
    corrections: list[Correction] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "locked": [x.to_dict() for x in self.locked],
            "open_questions": [x.to_dict() for x in self.open_questions],
            "assumptions": [x.to_dict() for x in self.assumptions],
            "preferences": [x.to_dict() for x in self.preferences],
            "corrections": [x.to_dict() for x in self.corrections],
        }


# ---------------------------------------------------------------------------------------
# round trip
# ---------------------------------------------------------------------------------------

_ROWS: tuple[tuple[str, Any], ...] = (
    ("locked", LockedGarment),
    ("open_questions", OpenQuestion),
    ("assumptions", Assumption),
    ("preferences", Preference),
    ("corrections", Correction),
)


def _coerce_row(row: Any, cls: Any) -> Any | None:
    """A row may arrive as an object or as the dict it serialised to. Both are valid."""
    if isinstance(row, cls):
        return row
    if isinstance(row, dict):
        try:
            return cls(**{k: v for k, v in row.items() if k in cls.__dataclass_fields__})
        except Exception:  # a malformed row is dropped, never raised
            return None
    return None


def load(state: Any) -> ConstraintLedger:
    """Read the ledger out of `fsm.in_session_state`. An absent or broken one is an EMPTY one.

    Never raises, and never returns None: a caller that has to distinguish "no ledger" from "an
    empty ledger" is a caller that will eventually forget to, and the flag already answers that
    question one level up.
    """
    led = ConstraintLedger()
    try:
        raw = (state or {}).get(LEDGER_KEY) if isinstance(state, dict) else None
        if not isinstance(raw, dict):
            return led
        for name, cls in _ROWS:
            rows = raw.get(name)
            if not isinstance(rows, list):
                continue
            setattr(led, name, [r for r in (_coerce_row(x, cls) for x in rows) if r is not None])
    except Exception:
        return ConstraintLedger()
    return led


def save(state: Any, led: ConstraintLedger) -> None:
    """Write it back as plain dicts, so the session state stays JSON-shaped. Never raises."""
    try:
        if isinstance(state, dict):
            state[LEDGER_KEY] = led.to_dict()
    except Exception:
        pass


# ---------------------------------------------------------------------------------------
# transitions
# ---------------------------------------------------------------------------------------


def lock(led: ConstraintLedger, phrases: list[tuple[str, str]], occasion: str | None, turn: int) -> None:
    """Record a lock. `phrases` is (spoken phrase, coarse key) pairs.

    Locking the same occasion again REPLACES its rows rather than appending: a second lock is a
    new commitment, and keeping the first would make a legitimate reopen look like a violation
    forever after.
    """
    led.locked = [g for g in led.locked if g.occasion != occasion]
    for phrase, key in phrases:
        led.locked.append(LockedGarment(phrase=phrase, key=key, occasion=occasion, turn=turn))


def release(led: ConstraintLedger, occasion: str | None) -> None:
    """He reopened it. The ONLY thing that clears a lock, and only for that occasion."""
    led.locked = [g for g in led.locked if g.occasion != occasion]


def locked_for(led: ConstraintLedger, occasion: str | None) -> list[LockedGarment]:
    """What is locked for this occasion. A row with no occasion belongs to every scope.

    Permissive in the same direction as `item_state.recap_items`, and for the same reason: a
    lock recorded before the occasion was known still binds.
    """
    return [g for g in led.locked if not g.occasion or g.occasion == occasion]


def ask(led: ConstraintLedger, topic: str, turn: int, text: str = "") -> OpenQuestion:
    """She asked about `topic`. Returns the row, whose `ask_count` is what S3 reads."""
    for q in led.open_questions:
        if q.topic == topic:
            if turn not in q.asked_turns:
                q.asked_turns.append(turn)
            if text:
                q.text = text
            return q
    q = OpenQuestion(topic=topic, asked_turns=[turn], text=text)
    led.open_questions.append(q)
    return q


def answer(led: ConstraintLedger, topic: str) -> None:
    """He answered it. A closed question is never re-asked and never defaulted on."""
    for q in led.open_questions:
        if q.topic == topic:
            q.answered = True


def unanswered(led: ConstraintLedger) -> list[OpenQuestion]:
    return [q for q in led.open_questions if not q.answered]


def assume(led: ConstraintLedger, value: str, from_question: str, turn: int) -> Assumption:
    """She stopped asking and proceeded. Recorded as an ASSUMPTION, never as a fact."""
    a = Assumption(value=value, from_question=from_question, turn=turn)
    led.assumptions.append(a)
    answer(led, from_question)  # she is no longer waiting on it
    return a


def note_preference(
    led: ConstraintLedger, categories: list[str], durable: bool, turn: int, evidence: str = ""
) -> Preference:
    """Record what he does not want, at the scope HE gave it.

    `categories` is stored as given. Widening happens at the point of RECORDING, not at the
    point of speaking, which is why this takes a list and not a summary.
    """
    p = Preference(
        categories=list(categories),
        scope=SCOPE_DURABLE if durable else SCOPE_SESSION,
        turn=turn,
        evidence=evidence,
    )
    led.preferences.append(p)
    return p


def durable_preferences(led: ConstraintLedger) -> list[Preference]:
    """The only rows eligible for `known_facts` at distillation."""
    return [p for p in led.preferences if p.is_durable]


def session_constraints(led: ConstraintLedger) -> list[Preference]:
    """Honoured for this session, written nowhere."""
    return [p for p in led.preferences if not p.is_durable]


def correct(led: ConstraintLedger, field_name: str, value: str, corrects: str, turn: int) -> Correction:
    """He corrected something. A second correction of the same field REPLACES the first."""
    led.corrections = [c for c in led.corrections if c.field != field_name]
    c = Correction(field=field_name, value=value, corrects=corrects, turn=turn)
    led.corrections.append(c)
    return c


def corrected_value(led: ConstraintLedger, field_name: str) -> str | None:
    """What is now true about `field_name`, or None if he never corrected it."""
    for c in led.corrections:
        if c.field == field_name:
            return c.value
    return None
