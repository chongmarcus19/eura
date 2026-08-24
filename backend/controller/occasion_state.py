"""Multi-occasion tracking (A7, 2026-08-22).

THE FAILURE. The user raises two occasions, Eura separates them in turn 1, resolves
one, and the other is silently dropped. `coach-old_money-warm-241bee5e` closes with
"That dinner's going to go well" — endorsing an outfit that was never assembled.

THE STORAGE SHAPE WAS THE BUG, and it has to be fixed before the behaviour can be.
`FSMSession.occasion` is a single `Optional[str]` with two writers holding
contradictory policies: `fsm_session.update_in_session_state` overwrites it
unconditionally whenever the classifier extracts one, and `rating_handlers` writes
it once-if-empty. One slot cannot hold two occasions under either policy, so the
second one was never dropped by a decision — there was nowhere to put it.

So: `occasion` stays as the ACTIVE occasion (every existing reader keeps working,
including the A9 floor gate), and a registry alongside it carries every occasion the
session has raised, each with its own status:

    unresolved  — named, nothing proposed for it yet
    proposed    — she has put an outfit on the table
    locked      — the user accepted it

A9 NOTE (from the handoff, and it is the reason this lands before any floor work):
a floor keyed on a badly-tracked occasion field misfires. With two occasions in one
session, the floor must follow the ACTIVE one — a wedding floor applied to the
drinks half of the conversation is a false positive that teaches people to ignore
the gate.

Pure, regex-only, no I/O. Never raises.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

UNRESOLVED = "unresolved"
PROPOSED = "proposed"
LOCKED = "locked"


@dataclass
class OccasionState:
    name: str
    status: str = UNRESOLVED
    first_turn: int = 0
    last_turn: int = 0

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "status": self.status,
            "first_turn": self.first_turn,
            "last_turn": self.last_turn,
        }


#: Splits a compound occasion phrase into its parts. Conjunction/semicolon only —
#: "drinks with friends" must NOT split on "with", and "a wedding next month and a
#: client dinner on thursday" must split on exactly one "and".
#: SENTENCE BOUNDARIES SPLIT TOO (board #22 finding 5). "my brother's wedding is in
#: two weeks, outdoor afternoon ceremony. also have a deposition the day before"
#: registered ONLY the wedding: the splitter knew about conjunctions and not full
#: stops, so `_clean_name` truncated at the first "." and the deposition — a genuine
#: second occasion, raised in his first breath — never entered the registry, and
#: `unresolved_occasions` came back empty.
_SPLIT_RE = re.compile(r"\s*(?:\band\b|\bplus\b|\bthen\b|\balso\b|[;.!?]|,\s*(?=and\b))\s*", re.I)

#: Leading filler that carries no identity. Applied REPEATEDLY (see `_strip_lead`):
#: "i've got a wedding next month" needs two passes — the frame, then the article —
#: and a single `.sub` left the name as "a wedding next month", which then read as a
#: different occasion from "the wedding" everywhere a name was compared as a string.
_LEAD_RE = re.compile(
    r"^\W*(?:hey|so|ok(?:ay)?|alright|cool|right|yeah|yep|and|but|then|also"
    r"|i'?ve\s+got|i\s+have|i'?ve|i\s+got|got|going\s+to|attending"
    r"|what\s+about|how\s+about|back\s+to|let'?s\s+do|let'?s|have|also"
    # The residue of a leading "what should i wear for ..." after the question split:
    # "i wear for drinks with friends tonight" has to peel down to "drinks with
    # friends tonight" or the occasion is named after the question that asked about it.
    r"|i\s+wear|wear(?:ing)?|dress(?:ing)?|i"
    r"|a|an|the|my|our|for|to)\b\W*",
    re.I,
)


def _strip_lead(text: str) -> str:
    """Peel leading filler until nothing more comes off. Bounded, never loops."""
    prev = None
    out = (text or "").strip()
    while out and out != prev:
        prev = out
        out = _LEAD_RE.sub("", out, count=1).strip(" ,.;?!-—–")
    return out


#: The head noun of an occasion, used for matching a later reference back to it
#: ("let's do the dinner first" -> the client dinner). Ordered longest-first so
#: "client dinner" wins over "dinner" when both could match.
_OCCASION_NOUNS = (
    "client dinner",
    "business dinner",
    "client meeting",
    "job interview",
    "first date",
    "date night",
    "wedding",
    "funeral",
    "memorial",
    "interview",
    "graduation",
    "christening",
    "baptism",
    "dinner",
    "lunch",
    "brunch",
    "drinks",
    "party",
    "meeting",
    "presentation",
    "conference",
    # Board #22 finding 5 — a deposition is an occasion with a dress code and the list
    # had no word for it, so a genuine second occasion could not register even once the
    # splitter reached it.
    "deposition",
    "hearing",
    "trial",
    "arraignment",
    "closing",
    "pitch",
    "board meeting",
    "offsite",
    "funeral service",
    "rehearsal dinner",
    "gala",
    "reception",
    "date",
    "work",
    "office",
    "gym",
    "travel",
    "flight",
    "trip",
    "concert",
    "game",
    "birthday",
)


def occasion_head(name: str) -> str:
    """The identifying noun in an occasion phrase, or '' if there isn't one."""
    if not isinstance(name, str):
        return ""
    low = name.lower()
    for noun in _OCCASION_NOUNS:
        if re.search(rf"\b{re.escape(noun)}\b", low):
            return noun
    return ""


#: An occasion NAME is a noun phrase, not an utterance. A live run stored the second
#: occasion as "client dinner thursday. what do i need to buy for these" — the whole
#: sentence, question and all — and that string is what she reads back on close
#: ("wedding's still open"), so a swallowed question becomes a spoken fragment.
#:
#: Truncation is at the first sentence boundary, then any interrogative tail is
#: dropped. Both are needed: the question can sit in its own sentence (above) or run on
#: from the occasion ("a client dinner thursday what should i wear").
_SENTENCE_END_RE = re.compile(r"[.!?]+")
_INTERROGATIVE_TAIL_RE = re.compile(
    r"\s*\b(?:what|which|how|where|when|why|who|do|does|did|can|could|should|would|is|are)\b.*$",
    re.I,
)


def _clean_name(text: str) -> str:
    """One occasion's NAME, trimmed out of whatever sentence carried it."""
    if not isinstance(text, str):
        return ""
    head = _SENTENCE_END_RE.split(text, 1)[0]
    trimmed = _INTERROGATIVE_TAIL_RE.sub("", head)
    # Only accept the trim if it left an occasion behind — "what about the wedding"
    # is ALL interrogative and trimming it to "" would lose a real reference.
    if occasion_head(trimmed):
        head = trimmed
    return _strip_lead(head)


def split_occasions(text: str) -> list[str]:
    """Distinct occasions named in one phrase, in order.

    Conservative: a segment only counts if it carries a recognisable occasion noun,
    so "dinner downtown tonight, it's 38 degrees out" stays ONE occasion rather than
    splitting on the comma into a weather report.
    """
    if not isinstance(text, str) or not text.strip():
        return []
    parts: list[str] = []
    for seg in _SPLIT_RE.split(text):
        seg = _clean_name(seg or "")
        if not seg or not occasion_head(seg):
            continue
        if seg not in parts:
            parts.append(seg)
    if parts:
        return parts
    # No split produced anything recognisable — the whole string is the occasion,
    # which is the ordinary single-occasion case ("drinks with friends tonight").
    whole = _clean_name(text)
    return [whole] if whole else []


#: An occasion being INTRODUCED, as opposed to referred to. Registration needs this
#: frame because the head-noun scan alone is far too eager — "what works for a
#: dinner jacket" is not a dinner.
#:
#: WHY THIS EXISTS AT ALL. The registry was originally fed only from the classifier's
#: extracted `params.occasion`, which is a single string. On a live multi_occasion run
#: the user opened with "i've got a wedding next month and a client dinner on
#: thursday" and the classifier returned "wedding" — so the dinner was never
#: registered, the multi-occasion section never rendered, and the A7 gate reported
#: "not measurable" on the one run built to measure it. The utterance said both.
_INTRO_RE = re.compile(
    r"\b(?:i'?ve\s+got|i\s+have|i'?ve|i\s+got|there'?s|we'?ve\s+got"
    r"|going\s+to|attending|coming\s+up|wear\s+(?:to|for)|dress\s+for"
    # Board #22 finding 5 — "my brother's wedding is in two weeks" carried none of the
    # frames above, so an opener that raised TWO occasions registered neither. The
    # frame list is the cheap half of the gate; `occasion_head` is the half that
    # actually decides, so a looser frame costs little.
    r"|\bmy\b|\bhave\b|\bis\s+(?:in|on|next|this)\b"
    r"|what\s+about|\bfor\b)",
    re.I,
)


def mentioned_occasions(text: str) -> list[str]:
    """Occasions the user is INTRODUCING in `text`, in order.

    Two conditions, both required: the utterance carries an introduction frame, and
    the segment carries a recognisable occasion noun. Conservative in the usual
    direction — a missed occasion leaves today's behaviour (one slot, one occasion),
    a wrong one puts an event on his calendar that he never mentioned and then asks
    him about it before he can close.
    """
    if not isinstance(text, str) or not text.strip():
        return []
    if not _INTRO_RE.search(text):
        return []
    out: list[str] = []
    for seg in _SPLIT_RE.split(text):
        seg = (seg or "").strip()
        if not seg or not occasion_head(seg):
            continue
        # Trim the question half. "i've got a wedding next month — what should i wear"
        # names one occasion, not an occasion called "what should i wear" — and the
        # question can sit on EITHER side ("what should i wear for drinks tonight"),
        # so take the part that carries the occasion rather than the first part.
        parts = [p for p in re.split(r"\s*[—–-]{1,2}\s+|\s*\bwhat\s+should\b", seg) if occasion_head(p)]
        seg = _clean_name(parts[0] if parts else seg)
        # Trailing scaffolding that is not part of the event's name.
        seg = re.sub(r"\s*\b(?:coming up|coming|is coming)\b\s*$", "", seg, flags=re.I).strip(" ,.;?!")
        if seg and occasion_head(seg) and seg not in out:
            out.append(seg)
    return out


def register(registry: list, names, turn: int) -> list[OccasionState]:
    """Add any occasion in `names` the registry doesn't already carry. Returns it.

    Matched by HEAD NOUN, not by string equality: "a client dinner on thursday" and
    "the dinner" are the same event, and registering them separately is how one
    session ends up reporting three unresolved occasions it only ever had two of.
    """
    states = _coerce(registry)
    for name in names or []:
        if not isinstance(name, str) or not name.strip():
            continue
        name = name.strip()
        idx = _match_index(states, name)
        if idx is not None:
            states[idx].last_turn = turn
            continue
        # A SECOND OCCASION HAS TO BE A RECOGNISABLE EVENT. The first row is the
        # session's subject and takes whatever the classifier extracted; a second row
        # is a CLAIM that changes behaviour — it renders the multi_occasion section
        # and arms the A7 completion gate — so it has to clear a higher bar.
        #
        # Measured: on the closure pack the classifier returned occasion="casual" at
        # T2, `split_occasions` fell through to its whole-string branch, and the run
        # failed A7 for "closing with casual unresolved". A descriptor is not an event.
        if states and not occasion_head(name) and len(name.split()) < 2:
            continue
        states.append(OccasionState(name=name, first_turn=turn, last_turn=turn))
    return states


def _heads_match(a: str, b: str) -> bool:
    """Do two occasion heads name the same event?

    Whole-word containment, not equality. "the dinner" heads as `dinner` and "a
    client dinner on thursday" heads as `client dinner` — the same event under two
    names, and requiring equality registered them as two, which is how one session
    reports three unresolved occasions it only ever had two of.
    """
    if not a or not b:
        return False
    if a == b:
        return True
    long, short = (a, b) if len(a) >= len(b) else (b, a)
    return re.search(rf"\b{re.escape(short)}\b", long) is not None


def _match_index(registry, name: str) -> int | None:
    """Index in `registry` of the occasion `name` refers to, or None.

    Returns an INDEX rather than the object so `mark` can write through to a row
    whether the registry holds live objects or `to_dict` rows — the two forms both
    reach this module (session state carries objects, diagnostics carries rows) and
    a version of `mark` that only understood one silently no-opped on the other.
    """
    if not isinstance(registry, list) or not name:
        return None
    states = _coerce(registry)
    if len(states) != len(registry):
        # A junk row shifted the alignment; fall back to name-only matching.
        return None
    head = occasion_head(name)
    for i, st in enumerate(states):
        if _heads_match(head, occasion_head(st.name)):
            return i
    low = name.lower().strip()
    for i, st in enumerate(states):
        if st.name.lower() == low or low in st.name.lower() or st.name.lower() in low:
            return i
    return None


def find(registry, name: str) -> OccasionState | None:
    """The registered occasion `name` refers to, as a value view."""
    idx = _match_index(registry, name)
    return _coerce(registry)[idx] if idx is not None else None


def mark(registry, name: str, status: str, turn: int = 0) -> None:
    """Advance one occasion's status. Never regresses — locked stays locked."""
    idx = _match_index(registry, name)
    if idx is None:
        return
    row = registry[idx]
    current = row.status if isinstance(row, OccasionState) else (row.get("status") or UNRESOLVED)
    order = {UNRESOLVED: 0, PROPOSED: 1, LOCKED: 2}
    new_status = status if order.get(status, 0) >= order.get(current, 0) else current
    if isinstance(row, OccasionState):
        row.status = new_status
        if turn:
            row.last_turn = turn
    elif isinstance(row, dict):
        row["status"] = new_status
        if turn:
            row["last_turn"] = turn


def unresolved(states: list[OccasionState]) -> list[str]:
    """Occasions that never reached `locked`. What must be named before closing."""
    return [st.name for st in _coerce(states) if st.status != LOCKED]


def summary(states: list[OccasionState]) -> list[dict]:
    return [st.to_dict() for st in _coerce(states)]


def _coerce(registry) -> list[OccasionState]:
    """Accept either live objects or `to_dict` rows — session state round-trips."""
    if not isinstance(registry, list):
        return []
    out: list[OccasionState] = []
    for row in registry:
        if isinstance(row, OccasionState):
            out.append(row)
        elif isinstance(row, dict) and row.get("name"):
            out.append(
                OccasionState(
                    name=row["name"],
                    status=row.get("status") or UNRESOLVED,
                    first_turn=int(row.get("first_turn") or 0),
                    last_turn=int(row.get("last_turn") or 0),
                )
            )
    return out


#: "let's do the dinner first" / "so what about the wedding" — the user steering to
#: one of the occasions already on the table. Deliberately requires a steering frame
#: rather than a bare mention, so recapping "the dinner outfit" doesn't re-focus.
_FOCUS_RE = re.compile(
    r"(?:let'?s\s+(?:do|start\s+with|talk\s+about|sort)"
    r"|what\s+about|how\s+about|back\s+to|first\s+up"
    r"|start\s+with|focus\s+on|move\s+on\s+to|onto)\s+(?:the\s+|a\s+|my\s+)?([a-z\s]{3,30})",
    re.I,
)


def focus_target(text: str, states: list[OccasionState]) -> str | None:
    """Which registered occasion the user just steered to, or None."""
    if not isinstance(text, str) or not text.strip():
        return None
    for m in _FOCUS_RE.finditer(text):
        st = find(_coerce(states), m.group(1).strip())
        if st is not None:
            return st.name
    return None


#: The key this module owns on `fsm.in_session_state`.
OCCASION_REGISTRY_KEY = "occasions"
