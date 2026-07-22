"""
Tier 2 memory trigger detection.

Runs on the user's current turn BEFORE handler execution. Returns a
search string if the turn references a past session, else None.
Regex-based for speed and cost — firing on every turn would waste
~300ms + embedding cost. Trigger match rate in testing is ~5-10% of
turns, which is the right shape: Tier 2 is supposed to be opportunistic.

What we DO want to catch:
- "that interview outfit", "my Sarah's wedding look"           — named occasion
- "last time", "the fit I wore last week", "that thing before" — temporal anchor
- "remember when", "you helped me with", "remind me what"      — explicit recall

What we DON'T want to catch (false positives to avoid):
- "last" alone ("last chance"), "time" alone, "wore" without context
- Current-turn statements: "I just wore this", "I'm wearing the same thing"
"""

from __future__ import annotations

import re

# Temporal anchors that indicate a PAST session reference.
# Matched as whole phrases — "last time", not just "last".
_TEMPORAL_ANCHORS = re.compile(
    r"\b("
    r"last time|"
    r"last (week|night|session|weekend|month|year)|"
    r"the other (day|week|night|time)|"
    r"before|"
    r"previously|"
    r"a while (back|ago)|"
    r"earlier (this|today)|"
    r"a (day|week|month|couple) ago"
    r")\b",
    re.IGNORECASE,
)

# Named occasion with referential or possessive phrasing. Matches:
# - "that interview outfit" / "the wedding" (explicit article)
# - "Sarah's wedding" / "Dans birthday" (possessive, apostrophe optional
#   since STT drops them)
_OCCASION_WORDS = (
    r"interview|wedding|date|dinner|party|gala|event|ceremony|"
    r"funeral|meeting|presentation|brunch|lunch|trip|vacation|reunion|"
    r"graduation|birthday|photoshoot|shoot"
)

_REFERENTIAL_OCCASION = re.compile(
    # Explicit article form: "that interview", "the wedding from last week"
    r"\b(that|the|my)\s+([\w\s'-]{0,40}?)\b(" + _OCCASION_WORDS + r")\b"
    r"\s*(outfit|look|fit|thing|wear|attire)?",
    re.IGNORECASE,
)

_POSSESSIVE_OCCASION = re.compile(
    # Possessive form: proper noun (capitalized) ending in s or 's, OR any
    # word with an explicit apostrophe-s, immediately before the occasion.
    # Case-sensitive for the capital-letter branch — "this wedding" (lowercase
    # "this") is about a future event, not a past one, and must not match.
    r"\b("
    r"[A-Z][\w-]{2,}'?s"  # Proper noun: "Sarahs", "Dans", "Sarah's"
    r"|"
    r"\w+'s"  # Any word with apostrophe-s: "sister's", "mom's"
    r")\s+(" + _OCCASION_WORDS + r")\b",
)

# Explicit recall verbs.
#
# "remind me" is here because it is the most natural way a person asks for recall
# ("remind me which jacket we went with", "remind me, did I wear the navy one?") and its
# absence meant the single most obvious callback phrasing never fired Tier 2 on its own.
# The negative lookahead splits the two senses of the phrase: "remind me TO do X" is a
# to-do for the future, not a request to look at a past session, so it must not fire.
_EXPLICIT_RECALL = re.compile(
    r"\b("
    r"remind me(?!\s+to\b)|"
    r"remember (that|when|the)|"
    r"you helped me (with|pick|choose)|"
    r"you suggested|"
    r"we (talked|chatted) about|"
    r"we picked|"
    r"like we did|"
    r"what (did|about) (we|I) wore?|"
    r"what I wore (for|to|at|on|during)"
    r")\b",
    re.IGNORECASE,
)

# Guard against current-turn false positives: if the user is clearly talking
# about what they have on right now, don't fire Tier 2.
_PRESENT_TENSE_GUARD = re.compile(
    r"\b("
    r"right now|currently|i'?m wearing|i have on|i'?ve got on|"
    r"this outfit|this look|this fit|what i'?m wearing"
    r")\b",
    re.IGNORECASE,
)


def detect_tier2_trigger(user_input: str) -> str | None:
    """
    Returns a trigger string (what to search for in past sessions) if the
    input references a past session, else None.

    The returned string is fed to embed_text_for_memory() so it should
    preserve the semantic anchor — occasion names, temporal markers, or
    the user's own phrasing.
    """
    if not user_input:
        return None

    text = user_input.strip()

    # Present-tense statements short-circuit — they're about the live outfit,
    # not a memory.
    if _PRESENT_TENSE_GUARD.search(text):
        return None

    # Any of the anchor types fires the lookup.
    explicit = _EXPLICIT_RECALL.search(text)
    referential = _REFERENTIAL_OCCASION.search(text)
    possessive = _POSSESSIVE_OCCASION.search(text)
    temporal = _TEMPORAL_ANCHORS.search(text)

    if not (explicit or referential or possessive or temporal):
        return None

    # Prefer the most specific match for the embedded trigger string.
    if possessive:
        return possessive.group(0).strip()  # "Sarah's wedding" / "Dans birthday"
    if referential:
        return referential.group(0).strip()  # "that interview outfit"
    if explicit:
        return text  # explicit recall — embed the whole turn for richest signal
    if temporal:
        return text  # temporal alone is weaker signal; embed the whole turn

    return None
