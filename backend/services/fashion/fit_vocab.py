"""Shared fit / silhouette vocabulary — the single source of truth for cut and
sizing terms across the fashion layer.

Locked here once (board #93/#94) so the three consumers can't drift into three
different vocabularies:
  - knowledge-layer mart rules: `fit_default` + the cut named in a `query_hint`
    (e.g. men's jeans default -> "straight"); see entries.jsonl mart_rule blocks.
  - brand-graph `fit_profiles` (#92): a brand's actual cut per category per gender.
  - the mart query-shaping that reads both when constructing a SerpAPI query.

`CUTS` is the silhouette axis (#90's men's-default lives here as a value, not as a
hardcoded rule in code — the rule lives in the knowledge entry). `SIZING` is how a
garment runs vs its label size (fit_profiles only). Keep this list tight: a new cut
is a real editorial decision, not a synonym dump.
"""

from __future__ import annotations

import re

# Garment silhouette, tightest -> loosest. The men's-2026 default ("straight") is a
# VALUE here; which gender/category defaults to it is decided by a knowledge entry,
# never by this module.
#
# The ORDER is load-bearing (CD Pass D): `cut_distance` reads it as a silhouette axis so the
# mart can ask "how far is this result's cut from the one the query asked for" instead of
# matching a hand-authored word list. It was already documented as an axis and written in
# order; storing it as a tuple makes that contract real. CUTS stays a frozenset, so every
# existing `is_cut` / membership caller is unchanged.
CUT_ORDER: tuple[str, ...] = (
    "skinny",
    "slim",
    "slim_tapered",
    "straight",
    "relaxed",
    "wide",
)

CUTS: frozenset[str] = frozenset(CUT_ORDER)

_CUT_INDEX: dict[str, int] = {cut: i for i, cut in enumerate(CUT_ORDER)}

# How a product TITLE names a cut, mapped onto the canonical axis. This does NOT loosen the
# "keep CUTS tight" rule above — CUTS is still the editorial axis; this is a translation
# layer for the words retailers actually print. Retailers don't write "wide", they write
# "baggy" / "wide leg" / "loose fit", and that vocabulary gap is exactly what let a baggy
# trouser through a straight-fit query. Every key must be a plain restatement of ONE
# canonical cut — a new cut still belongs in CUT_ORDER, not here.
#
# `relaxed` vs `wide` is the one real judgment call. A relaxed cut is a straight leg with
# more room; a wide/baggy leg is a different silhouette. So "oversized"/"boxy" (a top cut
# generously, still not wide-leg) map to `relaxed`, while "baggy"/"wide leg"/"loose" map to
# `wide`. That keeps `relaxed` ONE step from `straight` — adjacent, so never dropped by a
# straight query — which is the behavior we want: a "relaxed straight" trouser is a
# legitimate answer to "straight fit trousers"; a baggy one is not.
CUT_SYNONYMS: dict[str, str] = {
    "skinny": "skinny",
    "super skinny": "skinny",
    "spray on": "skinny",
    "spray-on": "skinny",
    "slim": "slim",
    "super slim": "slim",
    "slim fit": "slim",
    "tapered": "slim_tapered",
    "slim tapered": "slim_tapered",
    "straight": "straight",
    "straight leg": "straight",
    "classic fit": "straight",
    # Roomy, but NOT a wide leg -> `relaxed`, one step from straight, therefore kept by a
    # straight query. Deliberately the conservative side: this guard DROPS items from a feed,
    # so an ambiguous cut word must not be the thing that removes a good result.
    "relaxed": "relaxed",
    "relaxed fit": "relaxed",
    "oversized": "relaxed",
    "boxy": "relaxed",
    "loose": "relaxed",
    "loose fit": "relaxed",
    # An explicitly wide silhouette -> two steps from straight, therefore dropped by a
    # straight query. "baggy" is the exact word that survived Theo's straight-fit trouser
    # search.
    "wide": "wide",
    "wide leg": "wide",
    "wide-leg": "wide",
    "baggy": "wide",
}
# NOT mapped, on purpose: "regular". It is a SIZE word at least as often as a fit word
# ("Regular 32x32", "Regular Size"), and because `contradicts_cut` requires EVERY named cut
# to contradict, a stray "regular" would resolve to `straight` and rescue a genuinely baggy
# title from the guard. An ambiguous token that can only ever suppress a drop is worse than
# no token.

# Longest phrase first, so "wide leg" wins over "wide" and "super slim" over "slim".
_SYNONYM_RE = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in sorted(CUT_SYNONYMS, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)

# How far apart two cuts may sit on the axis before one CONTRADICTS the other. 1 = adjacent
# (straight vs relaxed) and is tolerated: retailers use adjacent cut words loosely for the
# same garment. 2+ is a genuinely different silhouette (straight vs wide/baggy, straight vs
# slim) — and note 2 is exactly where the authored trend rules already draw the tight-side
# line, since they exclude `slim` from a `straight` default.
_CONTRADICTION_STEPS = 2


def cut_distance(a: str, b: str) -> int | None:
    """Steps between two canonical cuts on the silhouette axis, or None when either is not a
    canonical cut. Symmetric: cut_distance("straight", "wide") == 2."""
    ia, ib = _CUT_INDEX.get(a), _CUT_INDEX.get(b)
    if ia is None or ib is None:
        return None
    return abs(ia - ib)


def cuts_in_text(text: str) -> set[str]:
    """Every canonical cut named in free text, resolved through CUT_SYNONYMS. Word-bounded,
    so 'slim' never fires inside another word and 'baggy trouser' resolves to {'wide'}."""
    if not text:
        return set()
    return {CUT_SYNONYMS[m.group(1).lower()] for m in _SYNONYM_RE.finditer(text)}


def contradicts_cut(text: str, target: str) -> bool:
    """True when `text` names a cut at least `_CONTRADICTION_STEPS` from `target` on the axis.
    Used by the mart's fit guard against a product TITLE, and by query-shaping against the
    user's TASTE string.

    Two deliberate non-contradictions:
      - Text naming NO cut. 'Charcoal Wool Trouser' says nothing about silhouette; dropping it
        would gut the result set for the majority of titles, which omit the cut word.
      - Text naming SEVERAL cuts, only some of them distant. `all` here is exactly "the NEAREST
        named cut is still far" — a title that admits any close reading is not a contradiction.
        'Levi's 513 Slim Straight Leg Jean' is a literal straight-leg jean, and under `any` the
        'slim' token alone would drop it from a straight query. Hence `all`, not `any`."""
    named = cuts_in_text(text)
    if not named or target not in _CUT_INDEX:
        return False
    return all((d := cut_distance(c, target)) is not None and d >= _CONTRADICTION_STEPS for c in named)


# The retailer phrase to append to a SEARCH query to POSITIVELY steer toward a canonical cut. Used
# when a user's taste re-points a rule's fit_default to their own (looser) cut (CD Pass B): arming
# the post-fetch guard alone isn't enough, because `_apply_fit_guard`'s min_results backfill floor
# would re-admit the very straight results it dropped — the query itself has to ask for the loose
# cut so the pool comes back correct. One phrase per canonical cut; keep it a plain restatement of
# the cut, the same discipline as CUT_SYNONYMS (a new cut belongs in CUT_ORDER, its phrase here).
CUT_QUERY_HINT: dict[str, str] = {
    "skinny": "skinny",
    "slim": "slim fit",
    "slim_tapered": "tapered",
    "straight": "straight fit",
    "relaxed": "relaxed fit",
    "wide": "wide leg",
}


def query_hint_for(cut: str) -> str:
    """The SEARCH-query phrase for a canonical cut (e.g. 'wide' -> 'wide leg'), '' if not a cut."""
    return CUT_QUERY_HINT.get(cut, "")


def looser_taste_cut(taste: str, rule_default: str) -> str | None:
    """The single cut a user's taste asks for when it is strictly LOOSER than a rule's default — the
    cut to re-point fit_default toward (CD Pass B). Returns None when the taste is silent, names more
    than one cut (ambiguous), names a cut that is NOT looser than the default, or the default isn't a
    canonical cut.

    Directional on purpose: re-steering only toward the loose side is what lets a 'baggy' user arm
    the guard for `wide`, while a 'skinny' user does NOT re-arm it toward a dated cut — that tight
    side stays governed by the rule's `exclude_terms` trend floor, never by a taste-driven steer."""
    di = _CUT_INDEX.get(rule_default)
    if di is None:
        return None
    named = cuts_in_text(taste)
    if len(named) != 1:
        return None
    cut = next(iter(named))
    ci = _CUT_INDEX.get(cut)
    if ci is None or ci <= di:
        return None
    return cut


# How a brand/garment runs relative to its label size — for brand-graph fit_profiles.
SIZING: frozenset[str] = frozenset(
    {
        "runs_small",
        "true_to_size",
        "runs_large",
    }
)

# Who a fit rule / profile applies to. `unisex` = the rule is not gender-scoped.
GENDER_SCOPES: frozenset[str] = frozenset({"men", "women", "unisex"})


def is_cut(value: str) -> bool:
    """True if `value` is a canonical cut term."""
    return value in CUTS


def is_sizing(value: str) -> bool:
    """True if `value` is a canonical sizing term."""
    return value in SIZING


def is_gender_scope(value: str) -> bool:
    """True if `value` is a valid gender scope for a fit rule / profile."""
    return value in GENDER_SCOPES
