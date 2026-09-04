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
    # T3 — THE NOUN LIST IS NOW THE GATE, SO IT HAS TO CARRY REAL EVENTS. Before this
    # round the head check applied only to a SECOND row, so an unknown event still
    # registered as the first one. Making the check unconditional is what closes the
    # phantom hole, and it moves the cost onto this list: an event with no word here
    # is now an event Eura cannot track at all.
    #
    # The rite-of-passage block below is the direct consequence —
    # `test_a_real_second_occasion_still_registers_without_a_known_noun` uses a bar
    # mitzvah, and it was right to. Every one of these carries a formality floor.
    "bar mitzvah",
    "bat mitzvah",
    "quinceanera",
    "communion",
    "confirmation",
    "engagement party",
    "anniversary",
    # J5 — bereavement vocabulary. `funeral` and `memorial` were the only two words
    # this module had for a death, and `_FLOOR_OCCASION_TOKENS` had the same gap.
    # A wake and a shiva are floor occasions and neither could be named.
    "celebration of life",
    "memorial service",
    "funeral",
    "memorial",
    "wake",
    "shiva",
    "viewing",
    "burial",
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
    # O1 (Phase H) — `court` WAS IN THE FLOOR LIST AND NOT IN THIS ONE, which is board #22
    # finding 5 exactly, one word over. `_FLOOR_OCCASION_TOKENS` has carried "court" since it
    # was written, and "I have court on Monday" -- the way an American actually says it --
    # registered as NO OCCASION AT ALL, so the floor it has a token for could never apply.
    # `deposition`, `hearing` and `trial` were all here; the plain word was not.
    #
    # Found by the drift test in `test_occasion_vocabulary_drift`, which is the point of that
    # test: THE VOCABULARY IS THE GATE, so a token in one list and not the others is a floor
    # that silently does not fire.
    "court",
    "court appearance",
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


# --- T3: THE NOUN THAT IS ALSO A VERB (2026-08-24) -----------------------------
#
# THE DEFECT. Six of thirteen runs in the 2026-08-24 batch registered a phantom
# occasion, and FIVE of them are one word:
#
#   'dark indigo jeans or tailored chinos would work'       head='work'
#   "flannel's fine, but i'm not wearing the work version"  head='work'
#   'Stone trousers would work'                             head='work'
#   'work ones'                                             head='work'
#
# `work` is in `_OCCASION_NOUNS` as the WORKPLACE, and "work" is the single most
# common verb in a styling conversation — "that would work", "make this work". A
# phantom is not cosmetic: `unresolved()` counts everything not LOCKED, so one
# permanently arms `detect_unassembled_endorsement` and makes the A7 completion
# denominator garbage.
#
# WHY NOT A QUALIFIER WHITELIST. Requiring `work event` / `work dinner` / `at work`
# kills the phantoms and also kills the commonest real occasion the product has.
# Measured on main before this change, all three of these resolved and all three
# would have broken:
#
#   'what should i wear to work tomorrow'  -> ['work tomorrow']
#   'something for work'                   -> ['something for work']
#   'i have work in the morning'           -> ['work in the morning']
#
# `work tomorrow` is in none of those qualifier forms. So the discriminator is
# SYNTACTIC ROLE, which is what actually separates the two readings: `work` as a
# verb complement is never an occasion; `work` as a prepositional object or with a
# temporal modifier always is.

#: Occasion nouns that are also ordinary verbs. Only these pay the frame test — every
#: unambiguous noun (`wedding`, `funeral`, `interview`) matches as it always did, so
#: this cannot regress anything outside the named set.
_AMBIGUOUS_HEADS: frozenset[str] = frozenset({"work", "closing", "pitch", "hearing"})

#: The verb reading. A modal in front, a finite -s form, the "make X work" frame, or
#: an infinitive — but the infinitive has to be spelled as VERB + "to", never bare
#: "to". "to work" is the infinitive in "need to work" and a PREPOSITIONAL PHRASE in
#: "wear this to work", and a bare `to` cannot tell them apart: it killed
#: "what should i wear to work tomorrow" on the first run of this rule.
_VERB_FRAME = (
    r"(?:\b(?:would|will|wo|could|should|might|may|can|ca|does|did|'ll|ll)\s+(?:not\s+|n't\s+)?{noun}\b"
    r"|\b(?:need|want|have|has|had|going|trying|try|able|supposed|got|meant|start|started)"
    r"\s+to\s+{noun}\b"
    r"|\b{noun}s\b"
    r"|\bmakes?\s+(?:\w+\s+){{0,2}}{noun}\b"
    r"|\b{noun}\s+(?:for|with)\s+(?:you|me|him|her|them|it|us)\b)"
)

#: The occasion reading: a preposition governs it, it heads a compound, or a temporal
#: modifier follows it.
_OCCASION_FRAME = (
    r"(?:\b(?:to|for|at|into|after|before|during|from)\s+(?:the\s+|my\s+)?{noun}\b"
    r"|\b{noun}\s+(?:event|dinner|lunch|party|trip|function|drinks|do|thing|meeting|social)\b"
    r"|\b{noun}\s+(?:tomorrow|today|tonight|monday|tuesday|wednesday|thursday|friday|saturday"
    r"|sunday|this\s+\w+|next\s+\w+|in\s+the\s+\w+|on\s+\w+)\b)"
)


def _ambiguous_head_is_occasion(noun: str, low: str) -> bool:
    """For a noun that is also a verb: is THIS use the occasion one?

    Both tests are applied, and that is deliberate. Requiring the occasion frame
    alone would admit "the work version"; rejecting the verb frame alone would admit
    "work ones". A word has to look like an occasion AND not look like a verb.
    """
    if re.search(_VERB_FRAME.format(noun=re.escape(noun)), low):
        return False
    return bool(re.search(_OCCASION_FRAME.format(noun=re.escape(noun)), low))


def occasion_head(name: str) -> str:
    """The identifying noun in an occasion phrase, or '' if there isn't one."""
    if not isinstance(name, str):
        return ""
    low = name.lower()
    for noun in _OCCASION_NOUNS:
        if not re.search(rf"\b{re.escape(noun)}\b", low):
            continue
        if noun in _AMBIGUOUS_HEADS and not _ambiguous_head_is_occasion(noun, low):
            continue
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
#: A name that OPENS with a question word is an utterance, not a noun phrase.
#: "what should i wear to work tomorrow" carries a real occasion and a real head, so
#: every gate passes it and the whole question lands in the registry as the name —
#: which is the string she reads back on close.
_INTERROGATIVE_LEAD_RE = re.compile(
    r"^\s*(?:what|which|how|where|when|why|who|do|does|did|can|could|should|would|is|are)\b",
    re.I,
)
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
    #
    # T3 — DOOR A. This fallback used to return the whole string WITHOUT requiring an
    # occasion head, and that is how the phantoms actually got in. They do not arrive
    # through `mentioned_occasions` (the utterance door), which rejected four of the
    # six outright; they arrive through `fsm_session.update_in_session_state`, which
    # feeds the intent classifier's `params.occasion` straight to `split_occasions`.
    # A classifier that returns "dark indigo jeans or tailored chinos would work" as
    # an occasion must register nothing, not register the sentence.
    whole = _clean_name(text)
    return [whole] if whole and occasion_head(whole) else []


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
    # T3 (2026-08-25) — THE SUBJECT-DROPPED OPENER. `i got` was here and a bare `got`
    # was not, so "got a funeral service on saturday, what should i wear" carried no
    # frame and registered NOTHING — on the opening turn of a floor occasion, which is
    # the one turn the floor has to be known for. Spoken English drops the subject
    # constantly and the harness packs happen to be written with "i've got", so every
    # pack was blind to it.
    #
    # Safe to loosen because `occasion_head` is the gate that actually decides, as the
    # note above already says: "i got rid of the boots" carries the frame and no
    # occasion head, so it still registers nothing.
    r"|\bgot\b"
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


#: An occasion NAME is a noun phrase. "a client dinner on thursday" is six words and
#: is the longest legitimate shape observed; the phantoms ran seven to nineteen. The
#: ceiling is a backstop behind `occasion_head` and `_clean_name`, not the main gate.
_MAX_OCCASION_WORDS = 8


def _narrow_to_occasion(name: str) -> str:
    """`name` trimmed to the occasion it carries, or '' if it carries none.

    Run 6d862e05 registered the occasion as "out for a concert this weekend, this'll
    work" — the WHOLE utterance. `concert` is a real head, so a head check alone
    passes it, and the name is what she reads back on close. The comma split lives in
    `split_occasions`, and `register` is reachable without going through it.
    """
    cleaned = _clean_name(name or "")
    head = occasion_head(cleaned)
    if not head:
        return ""
    # A short, comma-free, non-interrogative name is already a noun phrase — leave it
    # alone. "my brother's wedding saturday" reads better than "wedding saturday",
    # and narrowing every name would throw that away for nothing.
    if len(cleaned.split()) <= _MAX_OCCASION_WORDS and "," not in cleaned and not _INTERROGATIVE_LEAD_RE.match(cleaned):
        return cleaned
    # Otherwise anchor on the head and keep a bounded window after it, stopping at a
    # clause boundary. `_SPLIT_RE` deliberately does not break on a bare comma (so
    # "dinner downtown tonight, it's 38 degrees out" stays one occasion), which is
    # why the run-on reached the registry whole.
    pos = cleaned.lower().find(head)
    tail = cleaned[pos:].split(",")[0]
    words = tail.split()[:_MAX_OCCASION_WORDS]
    return " ".join(words).strip() if words else ""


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
        # EVERY OCCASION HAS TO BE A RECOGNISABLE EVENT — T3 made this unconditional.
        #
        # It used to read `if states and not occasion_head(name) and len(...) < 2`,
        # which had three holes and the phantoms went through all of them: the FIRST
        # row was admitted with no check at all, and any name of two or more words
        # passed regardless. "dark indigo jeans or tailored chinos would work" is
        # seven words and was the first row, so it was never tested.
        #
        # A phantom is not cosmetic. `unresolved()` counts everything not LOCKED, so
        # one permanently arms `detect_unassembled_endorsement` and makes the A7
        # completion denominator garbage — the metric reads "unmeasurable" on the
        # runs built to measure it.
        name = _narrow_to_occasion(name)
        if not name:
            continue
        # A name is a noun phrase, never an utterance. `_clean_name` truncates at the
        # first sentence boundary and drops an interrogative tail, but it ran only in
        # `split_occasions`/`mentioned_occasions` — `register` stored whatever it was
        # handed, verbatim, and that string is what she reads back on close.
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


def addressed_occasion(text: str, states, fallback: str | None = None, anchor: str | None = None) -> str | None:
    """Which occasion is THIS TURN about? Not which one the FSM says is active.

    S2, and the defect is measurable in the state rather than only in the transcript.
    `sw_multi_occasion_smoke_jordan_off_r3` T1 says "Two things. Thursday first since it's
    sooner. Navy blazer, white oxford, dark indigo denim, black Chelseas. That's your
    Thursday." -- and the registry comes back with the WEDDING marked `proposed`, because
    `_observe_eura_item_state` marks `fsm.occasion` and the active occasion at T1 was the
    wedding. Nothing was proposed for the wedding. Five turns later she says "Wedding's still
    open", which is true of the conversation and contradicts the row.

    `anchor` IS WHAT MAKES THIS WORK, and leaving it out is how the first version failed. A
    turn can name both: "Two occasions, two different answers. Thursday's easier. Navy blazer,
    white oxford, dark indigo denim, black Chelseas. For the wedding, I need one thing: is it a
    daytime ceremony?" -- the wedding is mentioned LAST and the garments belong to Thursday, so
    a last-mention rule attributes the proposal to the occasion she asked a question about.
    Pass the proposed garment as the anchor and the occasion mention that most recently
    PRECEDES it wins, which is how English actually scopes this.

    Without an anchor it falls back to last-mention, which is right for a turn that settles
    one thing ("Wedding's still open").

    `fallback` is the active occasion, used when she names none -- a bare "Same blazer works"
    belongs to whatever she was already on.

    Pure; never raises; returns `fallback` when it cannot tell.
    """
    try:
        if not isinstance(text, str) or not text.strip():
            return fallback
        low = text.lower()
        # Where the proposal sits. Only mentions BEFORE it can scope it.
        limit = len(low)
        if isinstance(anchor, str) and anchor.strip():
            head_word = anchor.strip().lower().split()[-1]
            m = re.search(rf"\b{re.escape(head_word)}\b", low)
            if m:
                limit = m.start()
        best_pos, best_name = -1, None
        for st in _coerce(states):
            name = (st.name or "").strip()
            if not name:
                continue
            head = occasion_head(name)
            tokens = {head} | {
                w for w in re.findall(r"[a-z]+", name.lower()) if len(w) > 3 and w not in _NOT_DISTINCTIVE
            }
            for tok in tokens:
                if not tok:
                    continue
                for m in re.finditer(rf"\b{re.escape(tok)}\b", low):
                    if m.start() < limit and m.start() > best_pos:
                        best_pos, best_name = m.start(), name
        return best_name or fallback
    except Exception:
        return fallback


#: Words in an occasion name that identify nothing. "next month" is in half of them.
_NOT_DISTINCTIVE = frozenset({"next", "this", "with", "some", "that", "there", "your", "their"})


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
