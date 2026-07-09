"""Pinterest -> coaching vocabulary normalizer (PR B, BUG 2).

`user_style_dna.style_preferences` / `color_preferences` are written by TWO
producers with DISJOINT key vocabularies, and each consumer reads only one:

  * Coaching taste extraction (`closet_db.upsert_taste_extraction`) writes the
    COACHING vocabulary — `silhouette_preferences`, `pattern_preferences`,
    `formality_range` ({"low","high"}), `color_preferences.gravitates_toward`,
    `dislikes_constraints.attributes`, … — and it is the ONLY vocabulary the
    mart feed reads (`services/closet/profile.py` STYLE_TERM_LANES /
    COLOR_TERM_LANES).
  * Pinterest onboarding (`style_extractor.py`) emits its OWN keys —
    `overall_style`, `color_palette`, `style_keywords`, `preferred_fits`,
    `patterns`, `formality_range` (a STRING), `avoid`, `aesthetic_references`,
    … — and those are the ONLY keys the coaching PROMPT renders
    (`prompts/eura_coaching_system.py`).

Founder call: **Pinterest learns to speak coaching.** This module translates the
Pinterest extractor's output into the coaching vocabulary so the mart feed can
finally see Pinterest taste, WITHOUT dropping the original Pinterest keys the
coaching prompt still renders — hence the DUAL-WRITE: `taste_extraction` carries
the coaching-vocabulary keys (deep-merged by `upsert_taste_extraction`) and
`style_passthrough` carries the original Pinterest keys (shallow-merged by
`update_style_preferences`). Keeping the originals is what lets
`eura_coaching_system.py` stay untouched.

Pure + unit-testable: no DB, no I/O. The persistence wiring lives in `sync.py`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# --------------------------------------------------------------------------- #
# Formality parsing                                                           #
# --------------------------------------------------------------------------- #
# Coaching stores formality_range as {"low": <token>, "high": <token>} on an
# ORDERED scale. Pinterest emits a free STRING ("casual to smart-casual").
# We only accept endpoints that map to a KNOWN token — a wrong formality range
# is worse than none, so anything ambiguous is DROPPED (returns None).
#
# Ordered low -> high. The index doubles as the sort key so we can normalize
# "formal to casual" back into low/high order.
_FORMALITY_SCALE: tuple[str, ...] = (
    "loungewear",
    "athleisure",
    "casual",
    "smart_casual",
    "business_casual",
    "business",
    "formal",
    "black_tie",
)
_FORMALITY_INDEX = {tok: i for i, tok in enumerate(_FORMALITY_SCALE)}

# Common Pinterest phrasings -> canonical token. Keys are pre-normalized
# (lowercased, spaces/hyphens collapsed to single underscore).
_FORMALITY_ALIASES: dict[str, str] = {
    "loungewear": "loungewear",
    "lounge": "loungewear",
    "athleisure": "athleisure",
    "sporty": "athleisure",
    "casual": "casual",
    "everyday": "casual",
    "relaxed": "casual",
    "smart_casual": "smart_casual",
    "smartcasual": "smart_casual",
    "elevated_casual": "smart_casual",
    "business_casual": "business_casual",
    "business": "business",
    "workwear": "business",
    "professional": "business",
    "formal": "formal",
    "dressy": "formal",
    "black_tie": "black_tie",
    "blacktie": "black_tie",
    "black_tie_formal": "black_tie",
}

# Words that separate the two endpoints of a range (en/em dash + arrow included
# because Pinterest phrasing sometimes uses them).
_RANGE_SEPARATORS = (" to ", " through ", "-to-", "–", "—", "→", "..", " up to ")  # noqa: RUF001


def _normalize_token(raw: str) -> str:
    """Lowercase, strip, collapse runs of space/hyphen/underscore into one '_'."""
    s = raw.strip().lower()
    out: list[str] = []
    prev_sep = False
    for ch in s:
        if ch in " -_":
            if not prev_sep and out:
                out.append("_")
            prev_sep = True
        else:
            out.append(ch)
            prev_sep = False
    return "".join(out).strip("_")


def _to_formality_token(raw: str) -> str | None:
    """Map one endpoint phrase to a canonical formality token, or None."""
    tok = _normalize_token(raw)
    if not tok:
        return None
    if tok in _FORMALITY_INDEX:
        return tok
    return _FORMALITY_ALIASES.get(tok)


def parse_formality_range(raw: Any) -> dict[str, str] | None:
    """Parse a Pinterest formality string into coaching's {"low","high"} shape.

    "casual to smart-casual" -> {"low": "casual", "high": "smart_casual"}
    "smart casual"           -> {"low": "smart_casual", "high": "smart_casual"}
    "anything goes" / "" / None / non-str / >2 endpoints -> None (dropped)

    Endpoints are reordered onto the formality scale so low <= high regardless
    of the phrasing order ("formal to casual" normalizes correctly).
    """
    if not isinstance(raw, str):
        return None
    text = raw.strip().lower()
    if not text:
        return None

    # Split on the first separator that appears.
    parts: list[str] = [text]
    for sep in _RANGE_SEPARATORS:
        if sep in text:
            parts = [p for p in text.split(sep) if p.strip()]
            break

    if len(parts) == 1:
        tok = _to_formality_token(parts[0])
        if tok is None:
            return None
        return {"low": tok, "high": tok}

    if len(parts) != 2:
        # Ambiguous (three-plus endpoints, or split produced nothing) -> drop.
        return None

    low = _to_formality_token(parts[0])
    high = _to_formality_token(parts[1])
    if low is None or high is None:
        return None

    # Reorder onto the scale so low is genuinely the lower formality.
    if _FORMALITY_INDEX[low] > _FORMALITY_INDEX[high]:
        low, high = high, low
    return {"low": low, "high": high}


# --------------------------------------------------------------------------- #
# List cleaning                                                               #
# --------------------------------------------------------------------------- #
def _clean_terms(value: Any) -> list[str]:
    """Coerce a Pinterest value into a list of non-blank strings, deduped
    case-insensitively (first-seen casing wins). A bare string becomes a
    one-element list; None/empty/non-str members are dropped."""
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else [value]
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if not isinstance(item, str):
            continue
        s = item.strip()
        if not s:
            continue
        key = s.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return out


# Original Pinterest style keys preserved verbatim so the coaching prompt
# (`eura_coaching_system.py`, a do-not-edit file) keeps rendering. `avoid`
# (routed to dislikes_constraints) and `formality_range` (transformed to the
# {"low","high"} dict — its STRING form would clobber the dict under `||`) are
# DELIBERATELY excluded from the passthrough.
_PASSTHROUGH_KEYS: tuple[str, ...] = (
    "overall_style",
    "color_palette",
    "style_keywords",
    "preferred_fits",
    "patterns",
    "aesthetic_references",
    "seasonal_vibe",
    "brands_similar_to",
    "standout_elements",
)


@dataclass
class NormalizedPreferences:
    """Result of translating one Pinterest extractor payload.

    taste_extraction: coaching-vocabulary keys for
        `ClosetDatabase.upsert_taste_extraction` (deep-merge, appends to lists).
    style_passthrough: original Pinterest style_preferences keys for
        `ClosetDatabase.update_style_preferences` (shallow `||` merge) — keeps
        the coaching prompt's Pinterest block from going blank.
    """

    taste_extraction: dict[str, Any] = field(default_factory=dict)
    style_passthrough: dict[str, Any] = field(default_factory=dict)

    def is_empty(self) -> bool:
        return not self.taste_extraction and not self.style_passthrough


def normalize_pinterest_preferences(prefs: Any) -> NormalizedPreferences:
    """Translate a Pinterest extractor payload into the coaching vocabulary.

    Mapping (founder-approved):
      preferred_fits      -> style_preferences.silhouette_preferences
      patterns            -> style_preferences.pattern_preferences
      color_palette       -> color_preferences.gravitates_toward  (COLOR axis)
      avoid               -> dislikes_constraints.attributes
      formality_range str -> style_preferences.formality_range {"low","high"}
      aesthetic_references-> style_preferences.aesthetic_references (new lane;
                             also an original key, so it lives in passthrough)

    NOT carried into the coaching lanes (kept only as original passthrough keys
    where the extractor emits them): style_keywords, seasonal_vibe,
    standout_elements, brands_similar_to. `overall_style` is a taste ANCHOR, not
    a style term — it is preserved as a passthrough key but is NOT asserted as a
    coaching style preference (its proper home, users.taste_identity, is out of
    scope for this PR).
    """
    if not isinstance(prefs, dict):
        return NormalizedPreferences()

    taste: dict[str, Any] = {}

    fits = _clean_terms(prefs.get("preferred_fits"))
    if fits:
        taste["silhouette_preferences"] = fits

    patterns = _clean_terms(prefs.get("patterns"))
    if patterns:
        taste["pattern_preferences"] = patterns

    colors = _clean_terms(prefs.get("color_palette"))
    if colors:
        # COLOR axis (#173/#223): positive colors -> color_preferences, never
        # the style lane.
        taste["color_preferences"] = {"gravitates_toward": colors}

    avoid = _clean_terms(prefs.get("avoid"))
    if avoid:
        taste["dislikes_constraints"] = {"attributes": avoid}

    formality = parse_formality_range(prefs.get("formality_range"))
    if formality:
        taste["formality_range"] = formality

    # Passthrough: keep the original Pinterest keys verbatim.
    passthrough: dict[str, Any] = {}
    for key in _PASSTHROUGH_KEYS:
        if key not in prefs:
            continue
        val = prefs[key]
        if val in (None, "", [], {}):
            continue
        passthrough[key] = val

    return NormalizedPreferences(taste_extraction=taste, style_passthrough=passthrough)
