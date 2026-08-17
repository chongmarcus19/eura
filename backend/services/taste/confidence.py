"""Conviction for taste terms: what Eura believes about your dislikes, and how sure she is.

WHY THIS EXISTS (eura-board #59 -> #67). `dislikes_constraints` was a permanent boolean —
no confidence, no provenance, no sense of how strongly it was meant — and the coaching
prompt rendered every entry as NON-NEGOTIABLE. So a casual "not feeling green today" and a
deeply held "I hate green" were the same fact, and both bound Eura forever.

CONVICTION GROWS, NOTHING DECAYS (board #67, superseding the decay model in #60/#62).
A stylist who has worked with you for six months knows your dislikes BETTER than after one
session, not worse. Decay had it backwards: it made Eura less certain over time, when the
whole product thesis is that session 10 differs from session 1 because she knows you. The
real defect was never that dislikes persist — it's that every dislike carried the same
weight regardless of how convinced the user sounded.

So: a term starts at moderate confidence and EARNS its way to non-negotiable by being
re-stated across separate sessions. Said once, she steers away; said again in a later
session, it's identity and she treats it as a rule.

    conversation / rejection / quiz (stated)   0.75 base  (board #71, was 0.60)
    pinterest (inferred from behaviour)        0.50 base
    + 0.15 per additional DISTINCT session the user re-states it, capped at 0.95

So a spoken avoid reads: once 0.75 (strong lean), twice 0.90 (non-negotiable), 3+ 0.95.

Deliberately pure and deterministic: no DB, no clock, no I/O. Confidence is computed at
WRITE time and stored, so the renderer just reads a number — there is no read-time decay
and nothing to recompute per turn.
"""

from __future__ import annotations

import re
from datetime import datetime

# Provenance. The CALLER declares its source — the model can't reliably self-report where
# it was invoked from (board #61 finding 2), and each writer knows its own origin.
SOURCE_CONVERSATION = "conversation"
SOURCE_REJECTION = "rejection"
SOURCE_ONBOARDING_QUIZ = "onboarding_quiz"
SOURCE_ONBOARDING_VOICE = "onboarding_voice"
SOURCE_PINTEREST = "pinterest"

BASE_CONFIDENCE: dict[str, float] = {
    # The user said it, in their own words. 0.75 (board #71, up from #67's 0.60): one
    # explicit statement already means she steers away strongly, and a single re-statement
    # (0.90) carves it in stone — "you told me, I heard you, one more time and it's a rule",
    # which is how a real stylist actually holds it. Deliberately NOT high enough to
    # hard-block on one mention (0.75 < TIER_HIGH_MIN); that stays earned.
    SOURCE_CONVERSATION: 0.75,
    # Also the user's own words — a rejection utterance about a specific outfit. Same base
    # as plain conversation ON PURPOSE (board #61 asked for this call to be made explicitly
    # rather than defaulted): the signal originates in an explicit statement, and it has
    # already cleared rejection_extractor's 0.6 write threshold, a gate the plain
    # conversation path doesn't have. Not weaker provenance, so it tracks conversation.
    SOURCE_REJECTION: 0.75,
    # Picked from a fixed list at onboarding. #67 rates a quiz answer as an explicit
    # statement, same as speech — the user did actively choose it, so it tracks conversation.
    SOURCE_ONBOARDING_QUIZ: 0.75,
    # SPOKEN at onboarding, in their own words, in answer to a direct question (board
    # #138 Q4). Tracks conversation for the same reason the quiz does — this is a
    # statement, not an inference — and it is deliberately its OWN source rather than
    # reusing `onboarding_quiz`: the two are the arms of the experiment this whole
    # workstream exists to run, and a shared label makes "did voice beat the form?"
    # unanswerable after the fact.
    SOURCE_ONBOARDING_VOICE: 0.75,
    # Inferred from pins by `services/pinterest/vocabulary` — two hops from anything the
    # user said (image -> vocabulary term -> avoid), so it starts lower and has to earn
    # its way up like everything else. Unchanged by #71.
    SOURCE_PINTEREST: 0.50,
}

# An unattributed write is treated as inferred, not stated. Guessing high would let an
# unsourced write become non-negotiable; guessing low only makes Eura hold it more lightly.
DEFAULT_BASE = BASE_CONFIDENCE[SOURCE_PINTEREST]

CONVICTION_PER_MENTION = 0.15
CONFIDENCE_CAP = 0.95

# Rendering bands (board #67).
TIER_HIGH_MIN = 0.85  # earned through repetition — non-negotiable, today's language
TIER_MEDIUM_MIN = 0.50  # stated once or twice — soft lean, she steers away without refusing
# Below TIER_MEDIUM_MIN: not rendered, still available for matching.

# What a term with NO meta is worth. Every taste term written before this feature is in
# that state, and we don't know how convinced the user was. Treating legacy terms as
# high-confidence keeps existing users on exactly today's behaviour; softening a stored
# avoid we can't date or count would be a guess with a real cost — Eura suggesting
# something the user told us they hate.
LEGACY_CONFIDENCE = 0.90

# Session markers for writers that have no conversation session. Fixed strings on purpose:
# re-submitting the quiz or re-syncing Pinterest is the SAME act repeated, not the user
# telling Eura again, so it must never inflate conviction.
ONBOARDING_SESSION = "onboarding"
PINTEREST_SESSION = "pinterest-sync"


def base_confidence(source: str | None) -> float:
    """Starting confidence for a term the first time it's stated, from its provenance."""
    if not source:
        return DEFAULT_BASE
    return BASE_CONFIDENCE.get(str(source), DEFAULT_BASE)


def conviction(base: float, mentions: int) -> float:
    """Confidence after being stated in `mentions` distinct sessions.

    Monotonic non-decreasing in mentions, capped. One mention is just the base — the
    growth only starts on the SECOND separate session, which is what makes it evidence of
    conviction rather than of talkativeness.
    """
    n = max(1, int(mentions or 1))
    return round(min(CONFIDENCE_CAP, base + (n - 1) * CONVICTION_PER_MENTION), 4)


def build_term_meta(source: str | None, now: datetime, session: str | None) -> dict:
    """The sidecar record for a term stated for the first time.

    Shape is flat and JSON-native because it lives INSIDE the existing JSONB blob (board
    #62: `dislikes_constraints` holds bare strings, so there is nothing to add a column to;
    this map sits beside `attributes`, which stays a plain string list so no reader breaks).
    """
    base = base_confidence(source)
    return {
        "confidence": conviction(base, 1),
        "source": str(source) if source else SOURCE_PINTEREST,
        # `base` is stored rather than re-derived from `source` on every reinforcement, so
        # a term that was promoted from inferred to stated keeps its earned floor even if
        # a later weaker write rewrites nothing else.
        "base": base,
        "mentions": 1,
        "last_stated": now.isoformat(),
        "last_session": str(session) if session else None,
    }


def reinforce_term_meta(
    existing: dict | None, source: str | None, now: datetime, session: str | None, attested: bool = True
) -> dict:
    """Meta for a term this write carried again.

    CONVICTION GROWS ONLY WHEN THE USER SAYS IT, IN A NEW SESSION. Two guards, and both
    were put there by measurement rather than by design instinct:

    1. DIFFERENT SESSION. #63 measured the extractor re-emitting an in-window term on ~40%
       of later turns in the SAME session. Counting those would mean "they said it twice in
       one breath" reads as conviction.

    2. ATTESTED IN THE USER'S OWN WORDS (`attested`). Driven through the real loop, a
       dislike stated ONCE climbed 0.60 -> 0.95 across five sessions in which the user never
       repeated it: Eura surfaces the soft avoid, the distiller records HER phrasing as a
       preference the user expressed, the extractor re-emits it next session, and the
       counter moves. 3 of 5 sessions grew conviction with zero user input, and it
       self-accelerates — the higher it climbs the more she raises it, and the faster it
       climbs. That is board #62 Q3's forbidden loop ("Eura mentioning an avoid and the user
       not pushing back does NOT count as reaffirmation") reappearing in the conviction
       model. The session guard alone does not stop it, because each echo lands in a new
       session.

    An uncounted real mention just leaves her slightly less sure. A wrongly counted one
    promotes a passing remark to a rule the user never made — and then has her say "you've
    told me three times" to someone who said it once. The asymmetry picks the direction.
    """
    if not isinstance(existing, dict):
        return build_term_meta(source, now, session)

    if not attested:
        # The user re-asserted NOTHING this turn — the extractor simply echoed a term that
        # was already stored (usually because Eura said it herself). So NOTHING about the
        # term's provenance may change: not the count, not the timestamps, and critically
        # not the SOURCE. Letting `source` drift here was a live-caught bug: an onboarding
        # positive ("navy") re-emitted after Eura mentioned it flipped source
        # onboarding_quiz -> conversation, which stripped it of POSITIVE_FLOOR_SOURCES and
        # silently demoted it from core (0.85) to considering (0.75) — eroding exactly the
        # session-1 signal #76 exists to protect, using Eura's own words as the lever.
        return dict(existing)

    prior_mentions = existing.get("mentions")
    mentions = int(prior_mentions) if isinstance(prior_mentions, int) and prior_mentions > 0 else 1

    prior_session = existing.get("last_session")
    new_session = str(session) if session else None
    # Unknown session on either side => treat as the same session and don't count it.
    if new_session and prior_session and new_session != prior_session:
        mentions += 1

    incoming_base = base_confidence(source)
    prior_base = existing.get("base")
    if not isinstance(prior_base, (int, float)):
        # Sidecar written before `base` was stored, or a hand-seeded fixture: recover it
        # from the recorded source.
        prior_base = base_confidence(existing.get("source"))
    prior_base = float(prior_base)

    # The stronger provenance wins, and its source label travels with it so the audit trail
    # keeps saying who earned the floor. A tie goes to the incoming write (more recent).
    if incoming_base >= prior_base:
        base, winning_source = incoming_base, (str(source) if source else SOURCE_PINTEREST)
    else:
        base, winning_source = prior_base, str(existing.get("source") or SOURCE_PINTEREST)

    return {
        "confidence": conviction(base, mentions),
        "source": winning_source,
        "base": base,
        "mentions": mentions,
        "last_stated": now.isoformat(),
        "last_session": new_session or prior_session,
    }


def term_is_attested(term: str, user_text: str | None) -> bool:
    """Did the USER re-state this term in the turn that produced the write?

    Word-boundary, case-insensitive, tolerating a simple plural ("linens" attests "linen").

    `user_text=None` means the caller has no utterance to check — onboarding and Pinterest,
    where the fixed session marker already stops conviction growing. `user_text=""` means
    the caller HAS the utterance and has already judged it to carry no preference
    statement, so nothing in it attests anything.

    That distinction is load-bearing, and measurement is why. The first version of this
    guard only asked "does the user's text contain the term". It made the loop WORSE (5/5
    sessions grew conviction, up from 3/5) because the probe turn was "thinking about a
    LINEN shirt — does that work?": the user says the word while asking about it, which
    attests the term and contradicts the sentiment. Naming a garment is not re-stating a
    dislike of it. The caller therefore gates on a preference signal FIRST and passes ""
    when the turn is merely a question.

    Deliberately strict in both places: an extractor generalisation the user never voiced
    ("I hate stuff that wrinkles" -> "linen") is still STORED, it just doesn't earn
    conviction.
    """
    if user_text is None:
        return True
    text = str(term).strip()
    if not text or not user_text:
        return False
    try:
        return bool(re.search(rf"\b{re.escape(text)}s?\b", user_text, re.IGNORECASE))
    except re.error:  # pragma: no cover — re.escape makes this unreachable
        return text.lower() in user_text.lower()


def stored_confidence(meta: dict | None) -> float:
    """Confidence for one term from its sidecar. No meta -> legacy default."""
    if not isinstance(meta, dict):
        return LEGACY_CONFIDENCE
    raw = meta.get("confidence")
    if isinstance(raw, (int, float)):
        return float(raw)
    # A sidecar with a mentions count but no computed confidence (hand-seeded fixtures,
    # or a partial write) still has everything needed to derive it.
    return conviction(base_confidence(meta.get("source")), meta.get("mentions") or 1)


def tier_for(confidence: float) -> str:
    """'high' = non-negotiable, 'medium' = soft lean, 'low' = not rendered."""
    if confidence >= TIER_HIGH_MIN:
        return "high"
    if confidence >= TIER_MEDIUM_MIN:
        return "medium"
    return "low"


def rank_terms(terms, term_meta: dict | None, limit: int | None = None) -> list[tuple[str, str]]:
    """Rank taste terms by conviction and return [(term, tier)], strongest first.

    RANK BEFORE TRUNCATING (board #61 finding 4, called out by Marcus as a quality win in
    its own right). The renderer caps avoids at 5 but used to pick them by INSERTION ORDER,
    so a passing session-1 remark could crowd out something the user has repeated three
    times. Sorting by conviction means the five that reach the prompt are the five she is
    most sure about.

    'low' terms are dropped BEFORE the cap so a barely-held avoid can't consume a slot a
    real one needs. Ties keep their stored order (Python's sort is stable), so a profile
    with no meta at all comes back exactly as stored.
    """
    meta = term_meta if isinstance(term_meta, dict) else {}
    scored = []
    for term in terms or []:
        text = str(term)
        c = stored_confidence(meta.get(text))
        tier = tier_for(c)
        if tier == "low":
            continue
        scored.append((text, c, tier))
    scored.sort(key=lambda row: row[1], reverse=True)
    if limit is not None:
        scored = scored[:limit]
    return [(text, tier) for text, _, tier in scored]


def strongest_meta(*metas: dict | None) -> dict:
    """Combine several term_meta maps, keeping the STRONGEST evidence for each term.

    WHY (eura-board #79). A stated dislike routes to one of two stores depending on what
    KIND of thing it is: a colour lands in `color_preferences.avoids`, everything else in
    `dislikes_constraints`. Conviction then grows independently in each. Driven on main,
    a user who said "I can't stand neon" at onboarding and again in a later session ended
    up with neon at 0.75/mentions=1 in one store and 0.90/mentions=2 in the other — and the
    renderer read only the weaker one, so restating a COLOUR dislike never promoted it.

    The store a term landed in is an internal ROUTING artifact, not a fact about the user's
    taste. They said it twice; which JSONB blob caught it is not evidence of anything. So
    the conviction Eura renders is the strongest evidence across the stores that hold it.

    Terms are grouped case-insensitively and the winning meta is emitted under EVERY
    spelling seen, so `rank_terms`' exact-match lookup finds it whichever way the lane
    happens to spell the term.

    Pure — takes no view on WHICH lanes are being combined; the caller decides that.
    """
    groups: dict[str, tuple[float, dict, set[str]]] = {}
    for source_map in metas:
        if not isinstance(source_map, dict):
            continue
        for term, meta in source_map.items():
            if not isinstance(meta, dict):
                continue
            text = str(term)
            key = text.casefold()
            confidence = stored_confidence(meta)
            prior = groups.get(key)
            if prior is None:
                groups[key] = (confidence, meta, {text})
            else:
                spellings = prior[2] | {text}
                groups[key] = (
                    (confidence, meta, spellings) if confidence > prior[0] else (prior[0], prior[1], spellings)
                )
    combined: dict = {}
    for _, meta, spellings in groups.values():
        for spelling in spellings:
            combined[spelling] = meta
    return combined


# Onboarding-sourced POSITIVE preferences floor at core (eura-board #74 -> #76). A colour or
# aesthetic the user deliberately picked at onboarding is a COMMITMENT Eura builds around
# from session 1, not a hypothesis she hedges — "a stylist who asks what you're into and
# then treats the answer as not yet confirmed isn't building a relationship." The asymmetry
# with dislikes is the whole point: a casual avoid stays a lean until reconfirmed, but a
# deliberate positive pick is core immediately. Applies to the POSITIVE lanes only; the
# avoid renderer keeps using rank_terms, so an onboarding dislike is unaffected.
#
# SOURCE_ONBOARDING_VOICE is deliberately NOT in this set, pending a ruling. A spoken
# answer is at least as deliberate as a tap on a chip, so the #76 argument applies —
# but it reaches a term through two lossy hops the quiz doesn't have (speech ->
# Whisper -> extractor), and flooring at core means a mis-transcription becomes a
# commitment Eura builds around from session 1. Voice positives therefore follow the
# normal conviction curve for now. Adding the source here later is one line; un-flooring
# terms already stored at core is not.
POSITIVE_FLOOR_SOURCES = frozenset({SOURCE_ONBOARDING_QUIZ, SOURCE_PINTEREST})


def positive_confidence(meta: dict | None) -> float:
    """Confidence for a POSITIVE term, flooring onboarding/Pinterest picks at core.

    A conversation-stated positive still follows the normal conviction curve (once a lean,
    growing to core on re-statement); only the deliberately-picked onboarding/Pinterest
    signal is floored. A term with no meta is legacy -> already high, so unaffected.
    """
    base = stored_confidence(meta)
    if isinstance(meta, dict) and meta.get("source") in POSITIVE_FLOOR_SOURCES:
        return max(TIER_HIGH_MIN, base)
    return base


def rank_positive_terms(terms, term_meta: dict | None, limit: int | None = None) -> list[tuple[str, str]]:
    """rank_terms for POSITIVE preferences: onboarding/Pinterest picks floor at core (#76).

    Identical to rank_terms otherwise — same ranking, same low-tier drop, same stable ties,
    so a legacy (no-meta) profile is byte-identical to before.
    """
    meta = term_meta if isinstance(term_meta, dict) else {}
    scored = []
    for term in terms or []:
        text = str(term)
        c = positive_confidence(meta.get(text))
        tier = tier_for(c)
        if tier == "low":
            continue
        scored.append((text, c, tier))
    scored.sort(key=lambda row: row[1], reverse=True)
    if limit is not None:
        scored = scored[:limit]
    return [(text, tier) for text, _, tier in scored]
