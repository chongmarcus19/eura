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

# Pass 21 — WARMTH accessories only (scarf/gloves/beanie/etc.). A SEPARATE vocabulary
# from _ACCESSORY_RE above, used to gate the cold/blend 5C.1 tiers: a style accessory
# (tie, watch) raised in a 38°F scene must NOT suppress the scarf/gloves ask. `hat`/
# `beanie` overlap with _ACCESSORY_RE by design — the two regexes are independent.
_WARMTH_ACCESSORY_RE = re.compile(
    r"\b(scarf|scarves|gloves?|beanie|beanies|hat|hats"
    r"|earmuffs?|mittens?|ear ?warmers?)\b",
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

# 5C.2 FIT-INVITE phrasing — Eura offering a look at the ASSEMBLED outfit ("how
# it's sitting"). Pass 12.1 narrowed this from the old broad "show me" set so the
# EARLY 12.1 piece-invite ("show me what you've got on") no longer trips it —
# otherwise a 12.1 offer would suppress the late 5C.2 beat (board's independence
# requirement). The 12.1 piece-invite has its own detector, has_vague_camera_suggest.
# The `it(?:'?s| is)?` alternation covers "how it's / how its / how it is sitting".
# Scan EURA turns only, so a user's "show me options" can't read as an offer.
_CAMERA_INVITE_RE = re.compile(
    r"(how it(?:'?s| is)?\s+(?:sitting|looking|coming together)"
    r"|how it all (?:looks|sits)"
    r"|how it looks on you"
    r"|how the fit (?:looks|sits)"
    r"|see how it(?:'?s| is)?\s+(?:sitting|looking))",
    re.I,
)

# 12.1 PIECE-INVITE phrasing — Eura offering the camera EARLY to see individual
# pieces the user can't describe ("show me what you've got on"). Kept SEPARATE from
# the 5C.2 fit-invite above so the two beats suppress independently: a 12.1 offer
# must not block the later 5C.2 offer. Used only by has_vague_camera_suggest as
# 12.1's own "already offered" check.
_VAGUE_CAMERA_SUGGEST_RE = re.compile(
    r"(show me what you(?:'?ve| have| ')?\s*(?:got|have)(?:\s+on)?"
    r"|show me what you'?re (?:working with|wearing|in)"
    r"|(?:flip|turn|switch) (?:the |your )?camera on"
    r"|want(?:\s+to|na)?\s+(?:show me|see) what you (?:have|'?ve got|got)"
    r"|easier than describing it)",
    re.I,
)

# Pass 12.1 vague-description detection. A garment mention is "vague" when a
# category word (top/bottom/shoe) appears with no fit / texture / silhouette / brand
# detail nearby — "blue sweater," "black pants." Color does NOT make it specific
# (and isn't required at all — "a sweater" is even vaguer); _SPECIFICITY_RE nearby is
# the only disqualifier. Brand-proximity is approximated by the word list only — a
# full brand-graph lookup would need I/O (this module is pure/regex-only), so the
# gate's 2+ threshold is the real under-fire backstop against a missed brand.
_SPECIFICITY_RE = re.compile(
    r"\b(slim|oversized|cropped|wide|baggy|tapered|boxy|fitted|relaxed|straight[- ]?leg"
    r"|cable[- ]?knit|merino|linen|corduroy|flannel|ribbed|suede|leather|denim|cotton"
    r"|wool|silk|cashmere|tweed|chambray|satin"
    r"|crew[- ]?neck|v[- ]?neck|henley|turtleneck|mock[- ]?neck|button[- ]?down|polo"
    r"|oxford|double[- ]?breasted|quarter[- ]?zip)\b",
    re.I,
)


# Pass 16.1 — Fahrenheit temperature in a weather string. Rendered form is "58°F"
# (format_weather), but also accept "58F", "58 degrees", "fahrenheit"; allow a leading
# minus. Number is captured; the unit token is required so bare counts don't false-match.
_TEMP_RE = re.compile(r"(-?\d+)\s*(?:°\s*F|degrees?|fahrenheit|F)\b", re.I)


def has_accessory_term(text: str) -> bool:
    """True if any accessory is mentioned in `text`."""
    return bool(text) and bool(_ACCESSORY_RE.search(text))


def has_warmth_accessory_term(text: str) -> bool:
    """True if a warmth accessory (scarf/gloves/beanie/hat/etc.) is mentioned in `text`.
    Pass 21 — separate from has_accessory_term so the cold/blend 5C.1 tiers gate on
    warmth coverage only, not on a style accessory like a tie."""
    return bool(text) and bool(_WARMTH_ACCESSORY_RE.search(text))


def has_camera_invite(text: str) -> bool:
    """True if `text` contains a camera-invite phrase."""
    return bool(text) and bool(_CAMERA_INVITE_RE.search(text))


def has_full_outfit(text: str) -> bool:
    """True if `text` mentions a top AND a bottom AND a shoe (outfit proposed)."""
    if not text:
        return False
    return bool(_TOP_RE.search(text) and _BOTTOM_RE.search(text) and _SHOE_RE.search(text))


def has_vague_camera_suggest(text: str) -> bool:
    """True if `text` contains a 12.1 PIECE-invite ("show me what you've got on").
    Separate from has_camera_invite (5C.2 fit-invite) so the two beats suppress
    independently — a 12.1 offer must not block the later 5C.2 offer."""
    return bool(text) and bool(_VAGUE_CAMERA_SUGGEST_RE.search(text))


def extract_temperature_f(text: str) -> int | None:
    """Pull a Fahrenheit integer from a session-context weather string (Pass 16.1).

    Handles the rendered "58°F, clear" / "58°F" forms plus "58F", "58 degrees",
    and negatives ("0°F", "-5°F"). Returns the FIRST match's int (the rendered
    format leads with the temp), or None when absent/unparseable — so the default
    "mild"/"unknown" strings safely yield no temperature. Pure, no I/O."""
    if not text or not isinstance(text, str):
        return None
    m = _TEMP_RE.search(text)
    return int(m.group(1)) if m else None


def count_vague_garment_mentions(text: str) -> int:
    """Count garment mentions that are "vague" — a top/bottom/shoe category word with
    no fit / texture / silhouette / brand detail within ~5 words. "blue sweater" and
    "black pants" each count 1; "charcoal merino crewneck" counts 0. Under-fires by
    design (board id=22): a nearby specificity term disqualifies the mention."""
    if not text:
        return 0
    count = 0
    for cat_re in (_TOP_RE, _BOTTOM_RE, _SHOE_RE):
        for m in cat_re.finditer(text):
            window = text[max(0, m.start() - 30) : m.end() + 30]
            if _SPECIFICITY_RE.search(window):
                continue  # fit/texture/silhouette/brand nearby → specific, not vague
            count += 1
    return count
