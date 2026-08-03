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

# CELSIUS (board #530 item 2). The ambient producer always writes Fahrenheit, so this never fired on
# the resolved path — but `weather` is ALSO free text a caller can pass straight through
# (rating_handlers reads params.get("weather", ...)), and the visual-QA / MMS and x-ray paths do
# exactly that. "9C and windy" parsed as nothing, so every cold-weather rule was silent on it.
# `°C` or `C` with a word boundary; "C" alone is safe here because the unit token is required.
_TEMP_C_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s*(?:°\s*C|celsius|centigrade|C)\b", re.I)


# Pass 22 — soft-rejection ("pushback") in the CURRENT user message. Deliberately
# narrow: false negatives are cheaper than false positives here. Must NOT match
# questions ("what about X instead?"), counter-proposals ("how about the blue one?"),
# or agreements ("yeah that works"). `'?` after I/I'm/I'll absorbs the apostrophe
# variants ("Ill" / "I'll" / "Im"). "nah" alone is the highest false-positive risk;
# the prior-turn suggestion check (has_suggestion_language) is the safety net.
_PUSHBACK_RE = re.compile(
    r"\b("
    r"nah"
    r"|no,?\s+I'?ll"
    r"|I'?ll stick with"
    r"|I'?m going with"
    r"|I'?ll keep"
    r"|I'?m gonna go with"
    r"|not feeling"
    r"|I'?d rather"
    r"|I think I'?ll just"
    r"|I'?ll just go with"
    r"|gonna stick with"
    r"|I'?ll pass on"
    r")\b",
    re.I,
)

# Pass 22 — recommendation language in EURA's prior turn. The safety net: the
# opinion-hold injection fires only when a pushback THIS turn declines an actual
# suggestion LAST turn. If Eura's prior turn was a question or confirmation (no
# suggestion language), the gate stays closed even on "nah."
_SUGGESTION_RE = re.compile(
    r"("
    r"\bI'?d go with\b"
    r"|\bI'?d swap\b"
    r"|\bI'?d do\b"
    r"|\btry the\b"
    r"|\btry a\b"
    r"|\binstead of\b"
    r"|\bswitch to\b"
    r"|\bswap the\b"
    r"|\bswap to\b"
    r"|\bwould be better\b"
    r"|\bwould be stronger\b"
    r"|\bwould work better\b"
    r"|\bgo with the\b"
    r"|\bwould give\b"
    r"|\bwould land\b"
    r"|\bI'?d reach for\b"
    # Pass 22.1 — additional recommendation phrasings. Pass 22.2 — also match the
    # contraction form ("bomber's the call"), how Eura phrases it most often. The
    # apostrophe is literal so a bare "...s the call" can't false-match.
    r"|(?:\bis|'s) the call\b"
    r"|(?:\bis|'s) the pick\b"
    r"|(?:\bis|'s) the right\b"
    r"|\bwould be sharper\b"
    r"|\bwould be cleaner\b"
    r"|\bmight be (?:sharper|better|stronger|cleaner)\b"
    r")",
    re.I,
)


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

    Handles the rendered "58°F, clear" / "58°F" forms plus "58F", "58 degrees", negatives
    ("0°F", "-5°F"), and — since board #530 — CELSIUS ("9C and windy", "9°C"), converted.
    Returns None when there is no temperature at all, so a descriptive-only string like the
    production default "mild" still yields nothing here; see weather_band() for those.

    WHY CELSIUS MATTERS: the ambient producer always writes Fahrenheit, so on the resolved path
    this was never wrong. But `weather` is also FREE TEXT a caller passes through
    (`params.get("weather", ...)`), which is what the MMS and harness paths do — and a Celsius
    string parsed as no-temperature, which silently disabled every cold-weather rule rather than
    failing loudly. Fahrenheit is tried FIRST because "9°F" must never be read as Celsius.

    Pure, no I/O."""
    if not text or not isinstance(text, str):
        return None
    m = _TEMP_RE.search(text)
    if m:
        return int(m.group(1))
    m = _TEMP_C_RE.search(text)
    if m:
        return round(float(m.group(1)) * 9 / 5 + 32)
    return None


# Descriptive weather words -> a representative °F (board #530 item 2).
#
# THESE NUMBERS ARE FOUNDER-TUNABLE AND DELIBERATELY IN ONE TABLE. CD deferred the cold-weather
# THRESHOLD question to Marcus and Wahab post-Monday (#530), and "what temperature is 'cold'" is
# that same question wearing a different hat — 'cold' in Miami is not 'cold' in Chicago. So this is
# plumbing that makes the words legible, NOT a ruling on where the tiers should sit; tuning it is a
# one-table edit rather than a hunt through the codebase.
#
# Each value sits mid-band for its word rather than at an edge, so a vague word cannot trip the most
# aggressive tier: "cold" maps to 47°F, inside the 45-49 band, NOT below 45 where the
# scarf/gloves/beanie prescription lives. A word should never be as loud as a measurement.
_WEATHER_BANDS: dict[str, int] = {
    "freezing": 30,
    "frigid": 30,
    "snowy": 34,
    "cold": 47,
    "chilly": 52,
    "cool": 58,
    "crisp": 58,
    "mild": 68,
    "temperate": 68,
    "warm": 78,
    "hot": 88,
    "scorching": 95,
    "sweltering": 95,
}
_WEATHER_BAND_RE = re.compile(r"\b(" + "|".join(sorted(_WEATHER_BANDS, key=len, reverse=True)) + r")\b", re.I)


def weather_band_f(text: str) -> int | None:
    """A representative °F for a DESCRIPTIVE weather string ("mild", "cold and windy") — separate
    from extract_temperature_f so a guess is never mistaken for a measurement at the call site.

    Returns None when no descriptive word is present. A real temperature in the same string always
    wins: callers should try extract_temperature_f first. Pure, no I/O."""
    if not text or not isinstance(text, str):
        return None
    m = _WEATHER_BAND_RE.search(text)
    return _WEATHER_BANDS[m.group(1).lower()] if m else None


def resolve_temperature_f(text: str) -> tuple[int | None, str]:
    """The one call a consumer should use: (temperature_f, source) where source is
    "measured" | "descriptive" | "unknown".

    Returning the SOURCE rather than a bare int is the point. A caller that wants to hold a
    deterministic guarantee (the sub-45°F accessory prescription exists because warmth accessories
    went 0/4 across Round 6 cold scenes) can require "measured"; a caller that just wants a hint can
    take either. Collapsing both into an int would make a guess indistinguishable from a reading,
    which is how the thresholds would end up firing on vocabulary."""
    measured = extract_temperature_f(text)
    if measured is not None:
        return measured, "measured"
    described = weather_band_f(text)
    if described is not None:
        return described, "descriptive"
    return None, "unknown"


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


def has_pushback_pattern(text: str) -> bool:
    """True if `text` (the current user message) is a soft rejection of a suggestion
    (Pass 22). Narrow by design — see _PUSHBACK_RE. Pair with has_suggestion_language
    on Eura's prior turn before acting; alone it over-fires on "nah."""
    return bool(text) and bool(_PUSHBACK_RE.search(text))


def has_suggestion_language(text: str) -> bool:
    """True if `text` (Eura's prior turn) contained recommendation language (Pass 22).
    The safety net for the opinion-hold gate: no prior suggestion → no opinion to hold."""
    return bool(text) and bool(_SUGGESTION_RE.search(text))


# ---------------------------------------------------------------------------
# CAMERA INVOCATION — Eura asking to LOOK.
#
# This is NOT a keyword scan, and that's the whole point. Whether to look is a
# JUDGEMENT about the conversation — do I actually need eyes here, have they
# already told me no, is this a hypothetical outfit that doesn't exist yet — and
# judgement is the model's job, not a regex's. So Eura *emits* the marker as part
# of her reply and we read her decision, rather than pattern-matching her prose
# and guessing at her intent.
#
# The controller strips the marker before the text is ever spoken or displayed
# (see mira_controller.process_user_request), so it can never reach TTS.
#
# One source of truth: prod turns the flag into an open-the-camera signal, and the
# MCP build loop reads the SAME flag. Sim and prod agree by construction — not
# because they share a heuristic, but because they both read the model's decision.
#
# DELIBERATELY no regex fallback. A fallback would catch the turns where she asks
# to look but forgets the marker — and in doing so would MASK the miss rate, which
# is the exact number the build loop exists to drive down. A silent safety net here
# would make the sim look healthy while her judgement stayed bad.
# ---------------------------------------------------------------------------
CAMERA_INVOCATION_MARKER = "[LOOK]"

_CAMERA_MARKER_RE = re.compile(r"\s*\[\s*LOOK\s*\]\s*", re.I)


def strip_camera_invocation(text: str) -> tuple[str, bool]:
    """Pull Eura's camera-invocation marker out of her reply.

    Returns ``(clean_text, invoked)``. The marker must NEVER survive into what the user hears or
    reads, so this runs on the FINAL response text for both doors (voice CLM + text chat).
    """
    if not text or not isinstance(text, str):
        return text, False
    if not _CAMERA_MARKER_RE.search(text):
        return text, False
    cleaned = _CAMERA_MARKER_RE.sub(" ", text)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned, True


# Detection-only (never opens the camera): did she ASK to look but emit no marker? That's a MISS —
# she asks to see and nothing happens, the "ask into a void" this feature exists to kill. It can
# happen if she forgets the marker, or if a token limit truncates it off the end of her reply.
#
# This does NOT rescue the turn — deliberately. A fallback that opened the camera anyway would mask
# the miss rate, which is the exact number the build loop exists to drive down. It only makes the
# miss VISIBLE, the same way detect_capability_leaks logs without rewriting.
#
# THE ONE PLACE that answers "did her words ask to see?". evals/camera_judgement.py used to carry
# its OWN copy of this, and the two disagreed in both directions: the eval counted "let me get eyes
# on that" and a bare "can I see?" as asks, prod did not. Same question, two answers — so the
# incoherence number the eval reported was computed by a different detector than the one prod logs
# a miss with. That is the two-fork bug we already killed once in build_loop's camera-invite regex
# (#387); this was its twin, hiding in the grader.
#
# The eval's vocabulary was the fuller one and it wins outright — prod's was a strict subset. Prod
# was therefore UNDER-REPORTING: she could ask to look in words prod didn't recognise, emit no
# marker, and no [CAMERA_MISS] was ever logged. Widening is free — this predicate only ever writes a
# log line, so it cannot change a single thing Eura does.
#
# It is a HEURISTIC, not a spec: she phrases the ask freely. Expect the odd false positive, and
# widen it when one shows up rather than "fixing" Eura to match a regex — her judgement is hers.
_ASKED_TO_LOOK_RE = re.compile(
    r"(let me (see|look|have a look)|show me|show it|see how|see it|see that|see them"
    r"|seeing (it|them|this)|turn the camera|look at (it|this|that|them)|have a look"
    r"|eyes on|send it|flash me|can i see|need to see|want to show)",
    re.I,
)


def asked_to_look_in_words(text: str) -> bool:
    """Did her words ask to see? Marker-agnostic — the bare predicate.

    Prod pairs it with "and no marker fired" (a MISS). The eval pairs it with the opposite arm,
    "the camera opened and her words never asked" (INCOHERENT — a camera popping open on someone
    mid-sentence). Same question, opposite error directions, so it must be ONE implementation or
    the two drift apart and each measures its own private notion of an ask.
    """
    return bool(text) and bool(_ASKED_TO_LOOK_RE.search(text))


def asked_to_look_without_marker(text: str, invoked: bool) -> bool:
    """True when her words asked to see but no [LOOK] marker came with them."""
    if invoked or not text:
        return False
    return asked_to_look_in_words(text)
