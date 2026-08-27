"""Brand-graph schema: the controlled vocabulary + validator that makes the graph
safely extensible.

The graph today carries 66 distinct, free-text `best_categories` tokens — four
ways to say "knit" (knitwear / sweaters / cashmere_sweaters / cable_knit_sweaters),
several for sneakers (sneakers / sambas / trail_runners), six for trousers. That
fragmentation is why brand_gate can't reliably match a category to brands: it's
comparing against an un-normalized free-text field.

This module fixes that WITHOUT editing Marcus's data:

  - CANONICAL_CATEGORIES   the controlled garment taxonomy the gate matches on.
  - CATEGORY_ALIASES       free-text token -> canonical (absorbs the existing 66).
  - canonical_category()   resolve any token; None if it doesn't map yet.
  - validate_entry()       lint ONE record (required fields, valid tier / taste /
                           categories, parseable price) -> errors + warnings.
  - validate_graph_file()  lint the whole .jsonl; report drift + duplicate slugs.

New brands become gate-usable the moment they're added, as long as their
best_categories resolve here — and the linter tells you exactly what doesn't.
The graph data itself stays Marcus's to edit; this is read-only tooling over it.

Run the linter:  cd backend && python -m services.fashion.brand_graph_schema
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

# --- Controlled vocabularies ----------------------------------------------------

# The taste directions the IDF selector + brand_gate reason over. Keep in sync with
# what the graph actually uses; an unknown tag on a brand is a warning (it won't
# contribute to taste matching).
TASTE_DIRECTIONS: frozenset[str] = frozenset(
    {
        # --- the original ten -------------------------------------------------------------
        "casual-default",
        "classic",
        "minimalist",
        "streetwear",
        "fashion-forward",
        "workwear",
        "prep",
        "creative",
        "outdoor",
        "athletic",
        # --- board 73: eleven more, because ten could not discriminate 138 brands ----------
        #
        # MEASURED BEFORE PROPOSED. Every token below was checked against the graph for DEPTH
        # (how many existing rows can carry it) before it was accepted, because IDF is
        # log(N/(df+1))+1 and a token on ONE row scores 5.23 against `classic`'s 1.74 — three
        # times the weight, on a lane too shallow to fill `max_brands=6`. `western` was cut for
        # exactly that (wrangler alone). The row counts below are from that measurement.
        #
        # These are DISTINCTIONS, not synonyms. Each one exists because two brands the graph
        # currently reads as identical are not:
        "heritage",  # 15 — provenance and tradition. Filson is heritage; Carhartt is workwear.
        "staples",  # 13 — the essential AS the identity (Kotn, ASKET). Not `minimalist`, which
        #                  is an aesthetic choice rather than a category identity.
        "business-casual",  # 10 — a real self-description ("I dress business-casual"), and
        #                  MEASURED to be a different set from classic+prep: bonobos/theory/
        #                  tommy_hilfiger sit in it, ralph_lauren/drakes do not. I argued this
        #                  was an occasion rather than a taste; the data said otherwise.
        "tailored",  # 9 — construction-led. NOT `tailoring`, which is a CANONICAL_CATEGORY;
        #                  see assert_taste_category_disjoint below for why that matters.
        "contemporary",  # 8 — trend-aware and modern without being avant-garde.
        "gorpcore",  # 7 — outdoor AS FASHION. Arc'teryx styled with trousers is not Patagonia
        #                  on a trail, and the vocabulary could not tell them apart.
        "avant-garde",  # 6 — deconstruction. Splits `creative`, which covered Comme des
        #                  Garçons and Percival alike.
        "japanese-workwear",  # 5 — repro/amekaji. Pure Blue Japan and Carhartt both read
        #                  `workwear` today, which is the flattening this token exists to stop.
        "scandi",  # 3 — Northern European restraint. `minimalist` is restraint WITHOUT
        #                  provenance; this is restraint with one.
        "coastal",  # 3 — and it already existed as a USER word that resolved to
        #                  `casual-default`, the least discriminating tag in the set.
        "romantic",  # 0 — ships EMPTY by ruling. Depth arrives with the women's authoring
        #                  pass; the token has to exist before that pass can use it.
        # --- board 102: the twelfth, named by Marcus -----------------------------------------
        "print-led",  # 11 — PRINT AND COLOUR AS THE POINT. `creative` is a process claim and
        #                  `fashion-forward` a timing one; neither says that the pattern IS the
        #                  garment's argument, so Farm Rio, Ganni and Supreme all flattened into
        #                  the same pair. Marcus rejected `maximalist` (it implies volume and
        #                  excess, which is not what Ganni or Stine Goya are) and `bold-color`
        #                  (misses the print half) — both survive as ALIASES, so the user who
        #                  says the rejected word still resolves.
        #
        #                  NOT A WOMEN'S TOKEN: 9 of the 11 carriers are men's houses. It was
        #                  found by a women's aesthetic whose lane resolved to NOTHING, and most
        #                  of its work lands on Dev.
    }
)

# Who a brand SELLS TO — the field `select_brands` filters on so a women's brand cannot
# appear in a men's feed (board 26 piece 2). A LIST, because a brand can legitimately serve
# both and 23 of our 28 routable GID houses do.
#
# Every row lacking the field is defaulted to ["men"] at LOAD (`brand_graph._enrich`), never by
# editing the curated file. That default is an assumption — "no row says otherwise" — not a
# verified fact, and it is wrong in the SAFE direction for every house that also sells womenswear
# until the re-author pass corrects them.
GENDERS: frozenset[str] = frozenset({"men", "women"})

# Which side a brand LEANS, for RANKING later. Deliberately a SECOND field rather than a richer
# `genders`: filtering ("does this brand sell womenswear") and leaning ("which line is the strong
# one") are two questions, and one field answering two questions is the failure mode this codebase
# produced five instances of in one round. A.P.C. is genuinely balanced; Alex Mill sells both but
# its men's line is the stronger one. A list cannot say that.
#
# NOT WIRED TO ANY BEHAVIOUR. Schema and default only, carried now so the imminent re-author pass
# over the womenswear houses is ONE editorial pass instead of two.
GENDER_LEANS: frozenset[str] = frozenset({"men", "women", "balanced"})

# Plural and WIRE spellings normalise rather than silently deleting a brand. A row reading
# `["womens"]` would otherwise pass validation (the key exists, so the default never applies) and
# match NEITHER a men's spec nor a women's — the brand would vanish from every feed with no error.
# That vocabulary is not hypothetical: `services/mart_cache/gap_mapper.py` already uses `genders`
# with `mens`/`womens`, and `catalog_client` speaks male/female on the wire.
GENDER_ALIASES: dict[str, str] = {
    "man": "men",
    "mens": "men",
    "men's": "men",
    "male": "men",
    "woman": "women",
    "womens": "women",
    "women's": "women",
    "female": "women",
    "ladies": "women",
}

# Base price tiers. Compound "X_to_Y" ranges (entry_to_premium) are accepted by
# splitting on "_to_" and validating each half. `value` = cheap-but-real
# fast-fashion (SHEIN tier): real goods, low quality/ethics, carries a `caveat` and
# is only surfaced when the user signals budget/preference/function (2026-06-11
# brand-safety policy) — never a taste vouch.
BASE_TIERS: frozenset[str] = frozenset({"value", "entry", "entry_plus", "accessible", "premium", "luxury"})


# --- Invariant: taste and budget are SEPARATE axes -----------------------------
# A brand's PRICE tier (BASE_TIERS) and its TASTE directions (TASTE_DIRECTIONS) are
# distinct vocabularies and MUST stay disjoint. Budget is resolved from price/tier
# and the user's spend — never from taste; ranking is by taste fit — never by price
# tier. Keeping them separate is what makes "old-money taste on a student budget"
# answerable: show the look at his price (aspiration_alternatives), never priced-out
# or dumbed-down. The two token sets overlapping would let a tier be read as a taste
# tag (or vice versa), silently merging the axes — so we forbid it structurally and
# check at import, not just in a test.
def assert_taste_budget_disjoint() -> None:
    """Guarantee the price-tier and taste vocabularies never overlap. Raises if a
    future edit puts the same token in both — the one way the axes could merge in
    the data model. Called at import; also covered by a test."""
    overlap = BASE_TIERS & TASTE_DIRECTIONS
    if overlap:
        raise AssertionError(
            f"taste/budget separation violated: {sorted(overlap)} appear in BOTH BASE_TIERS "
            "and TASTE_DIRECTIONS. Price tier and taste are separate axes — keep them disjoint."
        )


assert_taste_budget_disjoint()

# The canonical garment taxonomy brand_gate matches a need against. Deliberately
# coarse — one shelf per token — because the gate's job is "is this brand good at
# THIS kind of thing," not micro-merchandising.
CANONICAL_CATEGORIES: frozenset[str] = frozenset(
    {
        # tops
        "tees",
        "shirts",
        "polos",
        "knitwear",
        "sweatshirts",
        # bottoms
        "trousers",
        "chinos",
        "denim",
        "shorts",
        "joggers",
        # outerwear
        "outerwear",
        # footwear
        "sneakers",
        "boots",
        "dress_shoes",
        "sandals",
        # formal
        "suits",
        "blazers",
        "tailoring",
        # layering / underlayers
        "basics",
        "loungewear",
        "activewear",
        # extras
        "accessories",
        "leather_goods",
        # Board 90. The taxonomy was men-first and could not name the single most important
        # women's garment: `canonical_category("dresses")` returned None, so a brand could not
        # claim the shelf and — because `best_categories` decides CONSIDERATION rather than
        # ranking — a dress house would never have been looked at. `blouses` is deliberately
        # NOT here: it collapses into `shirts` honestly, and a dress collapses into nothing.
        "dresses",
        "skirts",
    }
)


def assert_taste_category_disjoint() -> None:
    """The SECOND axis guard, added at board 73 because the class nearly shipped twice in one post.

    `luxury` was proposed as a taste direction and is a BASE_TIER — `assert_taste_budget_disjoint`
    above caught that structurally, at import, exactly as designed. Then `basics` and `tailoring`
    were proposed, and BOTH are CANONICAL_CATEGORIES: a brand row would have carried the same token
    in `best_categories` and in `taste_directions` meaning two different things — a shelf it is good
    at, versus what it looks like. Nothing would have caught it. One of the two was my own proposal,
    written in the same post where I flagged the other.

    So the category axis gets what the budget axis already had. A taste is what a brand LOOKS LIKE,
    a category is what it SELLS, a tier is what it COSTS: three vocabularies, three questions, and
    the only durable way to keep them apart is to make the overlap unrepresentable rather than to
    remember. Called at import, like its sibling — a test alone would not stop an import-time
    mistake from reaching a running process."""
    overlap = CANONICAL_CATEGORIES & TASTE_DIRECTIONS
    if overlap:
        raise AssertionError(
            f"taste/category separation violated: {sorted(overlap)} appear in BOTH "
            "CANONICAL_CATEGORIES and TASTE_DIRECTIONS. A category is what a brand SELLS and a "
            "taste is what it LOOKS LIKE — keep them disjoint (e.g. `tailored`, not `tailoring`)."
        )


assert_taste_category_disjoint()

# Free-text token -> canonical category. Absorbs every best_categories token
# currently in the graph plus the obvious synonyms a new entry might use. Extend
# this (not the gate) when a new flavor of an existing shelf shows up.
CATEGORY_ALIASES: dict[str, str] = {
    # dresses / skirts (board 90)
    "dress": "dresses",
    "midi_dress": "dresses",
    "maxi_dress": "dresses",
    "mini_dress": "dresses",
    "slip_dress": "dresses",
    "knit_dress": "dresses",
    "skirt": "skirts",
    "midi_skirt": "skirts",
    "mini_skirt": "skirts",
    "maxi_skirt": "skirts",
    # tees
    "tee": "tees",
    "t-shirts": "tees",
    "tshirts": "tees",
    "pocket_tees": "tees",
    "graphic_tees": "tees",
    "printed_tees": "tees",
    "undershirts": "tees",
    "henleys": "tees",
    # shirts
    "shirt": "shirts",
    "oxford_shirts": "shirts",
    "camp_collar_shirts": "shirts",
    "printed_shirts": "shirts",
    "western_shirts": "shirts",
    "flannels": "shirts",
    "rugby_shirts": "shirts",
    "button_ups": "shirts",
    "overshirts": "shirts",
    # polos
    "polo": "polos",
    # knitwear
    "knits": "knitwear",
    "sweaters": "knitwear",
    "cashmere_sweaters": "knitwear",
    "cable_knit_sweaters": "knitwear",
    "merino": "knitwear",
    "cardigans": "knitwear",
    # sweatshirts / fleece-as-sweat
    "hoodies": "sweatshirts",
    "crewnecks": "sweatshirts",
    "tech_fleece": "sweatshirts",
    # trousers
    "pants": "trousers",
    "dress_pants": "trousers",
    "cargo_pants": "trousers",
    "trousers_tailored": "trousers",
    "non_denim_pants": "trousers",
    # "workwear" is really a taste tag, but the model often emits it as a category
    # for brands like Dickies/Carhartt; map the work garments to their shelf so the
    # entry validates (work pants are the archetypal workwear piece).
    "workwear": "trousers",
    "work_pants": "trousers",
    "coveralls": "trousers",
    "work_shirts": "shirts",
    "work_jackets": "outerwear",
    # chinos
    "chino": "chinos",
    # denim
    "jeans": "denim",
    "raw_denim": "denim",
    # shorts
    "baggies_shorts": "shorts",
    "swim_shorts": "shorts",
    # joggers / track
    "track_pants": "joggers",
    "sweatpants": "joggers",
    # outerwear (umbrella)
    "coats": "outerwear",
    "jackets": "outerwear",
    "trucker_jackets": "outerwear",
    "chore_coats": "outerwear",
    "detroit_jackets": "outerwear",
    "acg_outerwear": "outerwear",
    "shells": "outerwear",
    "rain_shells": "outerwear",
    "softshells": "outerwear",
    "puffer_vests": "outerwear",
    "insulation": "outerwear",
    "fleece": "outerwear",
    "parkas": "outerwear",
    "field_jackets": "outerwear",
    "waxed_jackets": "outerwear",
    # footwear
    "samba": "sneakers",
    "sambas": "sneakers",
    "spezial": "sneakers",
    "trail_runners": "sneakers",
    "new_balance_collabs": "sneakers",
    "originals_line": "sneakers",
    "running_shoes": "sneakers",
    "shoes": "sneakers",  # bare "shoes" most often means sneakers in this graph
    "dress_boots": "boots",
    "chelsea_boots": "boots",
    "work_boots": "boots",
    "derbies": "dress_shoes",
    "oxfords": "dress_shoes",
    "loafers": "dress_shoes",
    "clogs": "sandals",
    "slides": "sandals",
    "flip_flops": "sandals",
    "footwear": "sneakers",  # bare "footwear" -> the most common shelf
    "shoes_general": "sneakers",
    # formal
    "suit": "suits",
    "suiting": "suits",
    "formalwear": "suits",
    "blazer": "blazers",
    "sport_coats": "blazers",
    # layering
    "basics_on_sale": "basics",
    "basics_where_uniqlo_wins_on_price": "basics",
    "heattech": "basics",
    "base_layers": "basics",
    "underwear": "basics",
    "lounge": "loungewear",
    "loungewear": "loungewear",
    "linen": "basics",
    # activewear
    "performance": "activewear",
    "base_layer": "activewear",
    # accessories
    "hats": "accessories",
    "caps": "accessories",
    "watch_hats": "accessories",
    "scarves": "accessories",
    "socks": "accessories",
    "belts": "accessories",
    "bags": "accessories",
    "eyewear": "accessories",
    "jewelry": "accessories",
    "ties": "accessories",
    "neckwear": "accessories",
    "pocket_squares": "accessories",
    # leather goods
    "leather": "leather_goods",
    # graph tokens that are real shelves but rare / experimental — map to nearest
    "trend_testing": "tees",
    "trend_silhouettes": "outerwear",
}

# How hard brand_gate should steer for a given CANONICAL category. Set per-category,
# not per-brand: a brand is only "steer-worthy" relative to a category (John Smedley
# steers for knit, is irrelevant to sneakers), and brand quality/safety is already
# carried by tier/value/caveat. Three modes:
#   steer — bias the search toward the curated allowlist (the proven-best behavior).
#   floor — no allowlist bias; keep open-web breadth + apply the budget/color and
#           legitimacy floors. The MECHANISM is built (and unit-tested), but it is
#           deliberately UNASSIGNED right now.
#   none  — behave like open intent: no curation at all (too thin to curate).
#
# WHY no category is `floor` (CC+CD decision, 2026-06-16): floor was measured twice
# (with and without the legitimacy filter) and lost to steer on broad categories.
# CD's diagnosis: the grader is circular — allowlist_compliance (0.30 weight) DEFINES
# "good" partly as "we curated it," so floor (open-web) structurally cannot win; it
# never got a fair trial. Floor's real value is the long tail broad categories can't
# cover, but we cannot evaluate it fairly until (1) the grader separates brand QUALITY
# from graph MEMBERSHIP and (2) measurement uses frozen SerpAPI fixtures (live
# timeout variance ~±0.013 drowns effects this size).
#
# BOTH PRECONDITIONS WERE MET AND THIS NOTE KEPT GATING ANYWAY (2026-08-27).
#
# (1) landed the SAME DAY the note was written, in the same commit that wrote it —
# `4c16050f` removed `"allowlist_compliance": 0.30` from `grader._WEIGHTS` and put
# `"legitimacy": 0.30` in its place. Membership is computed and reported, and carries
# ZERO weight; `tests/test_mart_harness.py::test_vouched_overall_weights_quality_not_membership`
# pins it. (2) landed too: `harness/fixtures/` holds recorded search + taste fixtures and
# `test_mart_frozen.py::test_frozen_replay_is_deterministic_across_runs` pins the replay.
#
# So the only thing still holding `floor` unassigned was this paragraph, for two months.
# That is worth naming rather than quietly deleting: a comment describing a blocker
# outlived the blocker, and nobody re-read the weights table because the prose was
# authoritative and specific. The 0.30 is not a live number and has not been since June.
#
# WHAT IS STILL TRUE, and what a floor assignment actually waits on: `record_fixture._CONFIGS`
# does not include `brand_gate_filtered_sourced` — the mart feed's own ship config — so that
# arm has never been evaluable offline at all. A missed fixture returns [] and scores 0 on
# every missed call. Record that arm first (and see the invariant test added alongside this
# change), then floor gets its fair trial on a deterministic replay.
#
# Until that record pass: steer + none only.
GATE_MODES: tuple[str, ...] = ("steer", "floor", "none")
_DEFAULT_GATE_MODE = "steer"
CATEGORY_GATE_MODE: dict[str, str] = {
    # none — too thin to curate; behave like open intent (steering 1-4 brands loses
    # to open web). Everything else defaults to `steer`.
    "polos": "none",
    "sandals": "none",
    "joggers": "none",
    "loungewear": "none",
}


def gate_mode_for(canonical_category: str | None) -> str:
    """Gate behavior for a canonical category. Defaults to `steer` (the measured-best
    behavior); only the genuinely-thin cells are `none`. `floor` exists as a mode but
    is currently unassigned (see the note on CATEGORY_GATE_MODE)."""
    if not canonical_category:
        return _DEFAULT_GATE_MODE
    return CATEGORY_GATE_MODE.get(canonical_category, _DEFAULT_GATE_MODE)


REQUIRED_FIELDS: tuple[str, ...] = ("brand", "tier", "price_range", "taste_directions", "best_categories")
# Authored on acceptance (Marcus's voice) — absence is a warning, not an error.
VOICE_FIELDS: tuple[str, ...] = ("eura_take", "quality_note")

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")
# Accept ASCII hyphen or Unicode en-dash (U+2013) - the graph uses both.
_EN_DASH = chr(0x2013)  # graph price_range strings use either ASCII '-' or U+2013
_PRICE_RANGE_RE = re.compile(r"\$?\s*(\d+)\s*-\s*\$?\s*(\d+)")


def canonical_category(token: str) -> str | None:
    """Resolve a free-text category token to its canonical form, or None if it
    doesn't map yet. Case/space/hyphen-insensitive."""
    if not isinstance(token, str) or not token.strip():
        return None
    norm = re.sub(r"[\s-]+", "_", token.strip().lower())
    if norm in CANONICAL_CATEGORIES:
        return norm
    return CATEGORY_ALIASES.get(norm)


def canonical_gender(token: str) -> str | None:
    """Resolve a free-text gender token to `men` / `women`, or None if it does not map.

    THE ONE READER for this normalisation — `_enrich` and `validate_entry` both call it, so a
    spelling that loads is a spelling that lints and vice versa. Two normalisations for one
    question is the seam this codebase keeps re-opening."""
    if not isinstance(token, str) or not token.strip():
        return None
    norm = re.sub(r"[\s_-]+", "", token.strip().lower())
    if norm in GENDERS:
        return norm
    return GENDER_ALIASES.get(norm) or GENDER_ALIASES.get(token.strip().lower())


def canonical_genders(tokens: Any) -> list[str]:
    """Resolve a row's `genders` list. Order-stable and de-duplicated; unmappable tokens are
    DROPPED here and surfaced by `validate_entry` — the same contract `canonical_categories` has.

    An all-unmappable list resolves to [] rather than to a default. `_enrich` decides what an
    unusable value becomes; this function only reports what the tokens mean."""
    out: list[str] = []
    for t in tokens or []:
        g = canonical_gender(t)
        if g and g not in out:
            out.append(g)
    return out


def canonical_categories(tokens: Any) -> set[str]:
    """Resolve a list of best/skip tokens to the set of canonical categories that
    map. Unmapped tokens are dropped (use validate_entry to surface them)."""
    out: set[str] = set()
    for t in tokens or []:
        c = canonical_category(t)
        if c:
            out.add(c)
    return out


def _tier_ok(tier: Any) -> bool:
    if not isinstance(tier, str) or not tier.strip():
        return False
    parts = tier.strip().lower().split("_to_")
    return all(p in BASE_TIERS for p in parts)


def validate_entry(record: dict[str, Any]) -> dict[str, list[str]]:
    """Lint one brand record. Returns {'errors': [...], 'warnings': [...]}.

    Errors block gate-usability (missing required field, unknown best_category,
    bad tier, unparseable price). Warnings are drift/quality nudges (unknown taste
    tag, unresolved skip token, missing eura voice)."""
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(record, dict):
        return {"errors": ["record is not a JSON object"], "warnings": []}

    for f in REQUIRED_FIELDS:
        if not record.get(f):
            errors.append(f"missing required field {f!r}")

    slug = record.get("brand")
    if isinstance(slug, str) and slug and not _SLUG_RE.match(slug):
        errors.append(f"brand slug {slug!r} is not lowercase_snake_case")

    if "tier" in record and not _tier_ok(record.get("tier")):
        errors.append(f"tier {record.get('tier')!r} not in {sorted(BASE_TIERS)} (or X_to_Y)")

    pr = record.get("price_range")
    if isinstance(pr, str) and not _PRICE_RANGE_RE.search(pr.replace(_EN_DASH, "-")):
        errors.append(f"price_range {pr!r} does not parse to a $min-$max range")

    for t in record.get("taste_directions", []) or []:
        if t not in TASTE_DIRECTIONS:
            warnings.append(f"taste_direction {t!r} not in the controlled set (won't drive taste matching)")

    # Board 26 piece 2. WARN, never error, and `genders` is deliberately NOT in REQUIRED_FIELDS:
    # absence is the DEFAULTED state for every pre-existing row (`_enrich` applies ["men"] at load),
    # so erroring on it would fail the whole graph lint on day one. Same treatment
    # `taste_directions` gets above, for the same reason.
    #
    # An unmappable token is louder than an unknown taste tag, though, because the consequences
    # differ: an unknown taste tag merely fails to contribute to matching, while an unmappable
    # gender token makes the row match NEITHER a men's spec nor a women's — the brand disappears
    # from every feed. `_enrich` falls back rather than letting that happen; this says so out loud.
    for g in record.get("genders", []) or []:
        if canonical_gender(g) is None:
            warnings.append(
                f"gender {g!r} does not resolve to {sorted(GENDERS)} — the row would match no feed, "
                f"so it falls back to the default at load (add a GENDER_ALIAS if it is a real spelling)"
            )
    lean = record.get("gender_lean")
    if lean is not None and str(lean).strip().lower() not in GENDER_LEANS:
        warnings.append(f"gender_lean {lean!r} not in {sorted(GENDER_LEANS)} (nothing reads it yet — ranking, later)")

    for c in record.get("best_categories", []) or []:
        if canonical_category(c) is None:
            errors.append(f"best_category {c!r} does not map to a canonical category (add a CATEGORY_ALIAS)")

    for c in record.get("skip_categories", []) or []:
        # skip mixes garment tokens with anti-pattern phrases ("logo_heavy_tees");
        # only nudge on garment-looking tokens that don't resolve.
        if (
            canonical_category(c) is None
            and "_" in str(c)
            and not any(
                w in str(c)
                for w in ("anything", "logo", "trend", "formal", "fashion", "hype", "resale", "price", "full")
            )
        ):
            warnings.append(f"skip_category {c!r} doesn't resolve — anti-pattern phrase, or add an alias?")

    for f in VOICE_FIELDS:
        if not record.get(f):
            warnings.append(f"{f!r} not authored yet (Marcus authors on acceptance)")

    return {"errors": errors, "warnings": warnings}


def validate_graph_file(path: str | Path | None = None) -> dict[str, Any]:
    """Lint the whole brand_graph.jsonl. Reports per-brand errors/warnings,
    duplicate slugs, adjacency targets that don't exist, and the full set of
    best_categories tokens that don't yet map (the to-alias worklist)."""
    if path is None:
        path = Path(__file__).parent / "data" / "brand_graph.jsonl"
    path = Path(path)
    report: dict[str, Any] = {
        "path": str(path),
        "n_brands": 0,
        "n_errors": 0,
        "n_warnings": 0,
        "brands": {},
        "duplicate_slugs": [],
        "unmapped_best_categories": [],
        "missing_adjacency_targets": [],
    }
    if not path.exists():
        report["errors"] = [f"file not found: {path}"]
        return report

    seen: set[str] = set()
    slugs: set[str] = set()
    adjacency_refs: set[str] = set()
    unmapped: set[str] = set()

    with path.open("r", encoding="utf-8") as f:
        for line_num, raw in enumerate(f, start=1):
            line = raw.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as e:
                report["brands"][f"line_{line_num}"] = {"errors": [f"malformed JSON: {e}"], "warnings": []}
                report["n_errors"] += 1
                continue
            report["n_brands"] += 1
            slug = str(rec.get("brand", f"line_{line_num}"))
            if slug in seen:
                report["duplicate_slugs"].append(slug)
            seen.add(slug)
            slugs.add(slug)
            for adj in rec.get("adjacencies", []) or []:
                adjacency_refs.add(str(adj).strip().lower())
            for c in rec.get("best_categories", []) or []:
                if canonical_category(c) is None:
                    unmapped.add(str(c))
            res = validate_entry(rec)
            if res["errors"] or res["warnings"]:
                report["brands"][slug] = res
            report["n_errors"] += len(res["errors"])
            report["n_warnings"] += len(res["warnings"])

    report["unmapped_best_categories"] = sorted(unmapped)
    report["missing_adjacency_targets"] = sorted(adjacency_refs - slugs)
    return report


def _print_report(report: dict[str, Any]) -> int:
    print(f"brand_graph lint -- {report['path']}")
    print(f"  {report['n_brands']} brands | {report['n_errors']} errors | {report['n_warnings']} warnings")
    if report["duplicate_slugs"]:
        print(f"  DUPLICATE slugs: {report['duplicate_slugs']}")
    if report["unmapped_best_categories"]:
        print(f"  UNMAPPED best_categories (add CATEGORY_ALIASES): {report['unmapped_best_categories']}")
    if report["missing_adjacency_targets"]:
        print(f"  adjacency targets not in graph: {report['missing_adjacency_targets']}")
    for slug, res in report["brands"].items():
        if res["errors"]:
            print(f"  [ERROR] {slug}: {'; '.join(res['errors'])}")
    return 1 if report["n_errors"] else 0


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else None
    sys.exit(_print_report(validate_graph_file(path)))


if __name__ == "__main__":
    main()
