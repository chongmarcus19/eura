"""Shared keyword scanners for Pass 5C conversation-state gates.

ONE definition of the accessory / garment-category / camera-invite / closure
vocabularies, imported by both the injection gates (`eura_persona.py`, 5C.1/5C.2)
and the post-gen closure rewriter (`response_rewriter.py`, 5C.3) so the two can't
drift. All pure, regex-only, no I/O — safe to call on every coaching turn.

v0 is a deliberately simple keyword scan (board id=22): it UNDER-fires by design
(a missed beat beats a wrong one). Known soft spots noted inline; upgrade path is
the structured FSM `in_session_state` if v0 proves noisy.
"""

from __future__ import annotations

import re

# Accessory mentions — if EITHER speaker has raised one, the beat is "covered"
# and we don't nag. ("watch" can collide with the verb "watch out"; that only
# suppresses an accessory ask, never forces a wrong one, so acceptable for v0.)
_ACCESSORY_RE = re.compile(
    r"\b(watch(?:es)?|chain|chains|ring|rings|bracelet|bracelets|necklace|necklaces"
    r"|jewel(?:ry|lery)|cuff ?links?|belt|hat|cap|beanie|sunglasses|shades)\b",
    re.I,
)

# Garment categories for "a full outfit has been proposed" = top AND bottom AND
# shoe all present. "oxford" lives in TOP (oxford shirt); shoe set omits it to
# avoid a double-count.
_TOP_RE = re.compile(
    r"\b(shirt|tee|t-shirt|tshirt|top|oxford|knit|sweater|sweatshirt|hoodie|flannel"
    r"|overshirt|polo|henley|jacket|blazer|coat|cardigan|vest)\b",
    re.I,
)
_BOTTOM_RE = re.compile(
    r"\b(pants|jeans|trousers|chinos|cargos|cargo|shorts|slacks|joggers|sweatpants)\b",
    re.I,
)
_SHOE_RE = re.compile(
    r"\b(shoes?|boots?|sneakers?|loafers?|trainers?|derbies|derby|brogues?|heels?"
    r"|sandals?|mules?)\b",
    re.I,
)

# Camera-invite phrasing Eura uses to offer a look (scan EURA turns only, so a
# user's "show me options" can't be misread as an already-made offer).
_CAMERA_INVITE_RE = re.compile(
    r"(show me|let me see|lemme see|slip it on|throw it on|how it'?s sitting"
    r"|see how it|see those|can i see|want(?:\s+to|na)\s+show me|show you)",
    re.I,
)


def has_accessory_term(text: str) -> bool:
    """True if any accessory is mentioned in `text`."""
    return bool(text) and bool(_ACCESSORY_RE.search(text))


def has_camera_invite(text: str) -> bool:
    """True if `text` contains a camera-invite phrase."""
    return bool(text) and bool(_CAMERA_INVITE_RE.search(text))


def has_full_outfit(text: str) -> bool:
    """True if `text` mentions a top AND a bottom AND a shoe (outfit proposed)."""
    if not text:
        return False
    return bool(_TOP_RE.search(text) and _BOTTOM_RE.search(text) and _SHOE_RE.search(text))
