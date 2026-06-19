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

# Garment silhouette, tightest -> loosest. The men's-2026 default ("straight") is a
# VALUE here; which gender/category defaults to it is decided by a knowledge entry,
# never by this module.
CUTS: frozenset[str] = frozenset(
    {
        "skinny",
        "slim",
        "slim_tapered",
        "straight",
        "relaxed",
        "wide",
    }
)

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
