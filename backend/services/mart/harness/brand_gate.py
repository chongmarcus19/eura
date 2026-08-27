"""brand_gate — the selection ranker that puts taste INTO the search.

Today's engine matches the literal query words and returns whatever Google ranks;
taste never enters. brand_gate fixes that for VOUCHED intent by selecting
category-appropriate brands from the curated graph and biasing a single search
call toward them. It is deliberately staged and cheap:

  - Vouched only.  Open intent (the user named a product/brand) BYPASSES the gate
    entirely and hits raw_serpapi — never drop a named product.
  - Selection is the quality-bearing step.  Pick brands whose `best_categories`
    cover the spec's category, drop those whose `skip_categories` exclude it, keep
    only brands reachable under the budget CEILING, then rank by how well the
    brand's DISTINCTIVE taste directions fit the user.
  - Distinctiveness via IDF.  `casual-default` sits on 22/30 brands and washes out
    the discriminating tag; weighting taste overlap by inverse document frequency
    (log(N/df)) across the graph lets a rare match (outdoor, athletic) outweigh the
    universal one. Same distinctiveness principle the knowledge selector leans on —
    not hand-tuned per tag.
  - Budget is a CEILING, not a target.  Resolution order: explicit per-query number
    -> learned spend (known_facts) -> authored cold-start band. A well-priced item
    under the ceiling is a valid pick; we never bias toward pricier brands.
  - Category-fit-or-requery.  If no graph brand covers the category (suiting, boots
    today), we do NOT return random off-category brands — we re-query the open web
    (tightened) and let raw retrieval handle it.

Cost: the bias path is the SAME single search call, just brand-constrained (the
`brands` OR-filter SearchService already supports) — zero extra calls. The
per-brand hybrid ("Drake's lambswool crewneck" as N separate lookups) is the
escalation we measure toward, NOT built here.

The brand graph is used READ-ONLY (it is Marcus's curated data).
"""

from __future__ import annotations

import logging
import math
import re
from typing import Any

from services.fashion.brand_graph_schema import TASTE_DIRECTIONS
from services.fashion.rejection_lexicon import rejected_brand_slugs
from services.mart.aesthetic_vocab import AESTHETIC_VOCAB

logger = logging.getLogger(__name__)


# Spec category cell -> the brand-graph `best_categories` token to match on.
# Unmapped categories can't be gated and fall through to open-web requery.
_CATEGORY_TO_GRAPH: dict[str, str] = {
    # legacy starter_v1 cells (vibe-named)
    "suiting": "suits",
    "rugged_outerwear": "outerwear",
    "streetwear_sneakers": "sneakers",
    "old_money_knit": "knitwear",
    "boots_dress_shoes": "boots",
    "trousers": "trousers",
    "overshirt": "shirts",
    "denim": "denim",
    "shirt": "shirts",
    # garment-neutral cells (core_v1 persona-varied set): category is the garment,
    # the persona lives in user_context.taste_identity (taste != the cell name).
    "sneakers": "sneakers",
    "boots": "boots",
    "knitwear": "knitwear",
    "outerwear": "outerwear",
    "shirts": "shirts",
    "tees": "tees",
    "chinos": "chinos",
    "sweatshirts": "sweatshirts",
    # `hoodies` is its own SPEC cell (so taxonomy.py can send the Hoodies node aa-1-13-13 instead
    # of the Sweatshirts sibling, which excludes every hoodie) but it shares the graph's ONE
    # sweatshirt shelf. Same split the accessory cells below already make: which taxonomy node the
    # retrieval call carries is a different decision from which brands the gate steers to, and
    # re-cutting the brand graph is brand-graph work, deferred.
    "hoodies": "sweatshirts",
    # `polos` splits off `shirts` for the same taxonomy reason and shares the graph's shirts shelf.
    "polos": "shirts",
    "accessories": "accessories",
    # Board 90. Without this a `dresses` need resolves to no graph category, `select_brands`
    # returns "no graph-category mapping" and bypasses the gate entirely — the shelf would exist
    # in the schema and be unreachable in practice, which is the state the whole pass exists to end.
    "dresses": "dresses",
    "skirts": "skirts",
    # R5 Pass C §23 — the three first-class accessory categories map to the SAME graph category the
    # umbrella did. The split is about which taxonomy node the retrieval call carries, not about
    # which brands the gate steers to: the graph has one `accessories` cell and re-cutting it is
    # brand-graph work, which is deferred.
    "belts": "accessories",
    "scarves": "accessories",
    "hats": "accessories",
    "suits": "suits",
    # casual categories (CD #118): sweatpants maps to the canonical `joggers` shelf.
    "shorts": "shorts",
    "sweatpants": "joggers",
    # NOT MAPPED, deliberately (CD Pass C): `watches` and `jewelry`. The brand graph carries no
    # watch or jewelry brands and has no shelf for either — `jewelry` is only an ALIAS onto
    # `accessories`, whose 20 brands are belt/bag/hat labels (Supreme, Vans, Timberland, Gucci).
    # Mapping them there would steer a watch query at Supreme, which is worse than not gating:
    # unmapped falls through to `_tighten_query`'s open-web requery, anchored on the category
    # noun below. Map them once the graph grows a real watch/jewelry shelf.
}

# A noun to tighten the open-web requery with when the gate finds no graph brand,
# so "first proper charcoal business suit" still anchors on the garment.
_CATEGORY_NOUN: dict[str, str] = {
    "suiting": "suit",
    "rugged_outerwear": "jacket",
    "streetwear_sneakers": "sneakers",
    "old_money_knit": "sweater",
    "boots_dress_shoes": "boots",
    "trousers": "trousers",
    "overshirt": "overshirt",
    "denim": "jeans",
    "shirt": "shirt",
    "sneakers": "sneakers",
    "boots": "boots",
    "knitwear": "sweater",
    "outerwear": "jacket",
    "shirts": "shirt",
    "tees": "t-shirt",
    "chinos": "chinos",
    "sweatshirts": "sweatshirt",
    "hoodies": "hoodie",
    "polos": "polo shirt",
    "accessories": "accessory",
    # R5 Pass C §23. Load-bearing on the open-web requery path, which anchors on this noun.
    "belts": "belt",
    "scarves": "scarf",
    "hats": "hat",
    "suits": "suit",
    "shorts": "shorts",
    "sweatpants": "sweatpants",
    # CD Pass C: load-bearing, not cosmetic — watches/jewelry are unmapped in _CATEGORY_TO_GRAPH,
    # so the open-web requery is their ONLY retrieval path and this noun is what anchors it.
    "watches": "watch",
    "jewelry": "jewelry",
}

# Authored cold-start price ceilings per category (USD). ONLY used when the spec
# carries no explicit budget and no learned spend is available — a ceiling for
# "what this category usually costs," not a target to spend up to.
# Bands revised CD #118 (board #118, Marcus-approved) toward taste-quality floors:
# tees 45->70, shirts 100->130, denim 130->160, boots 220->280, sneakers 150->165,
# sweatshirts 90->120, accessories 80->100. Legacy vibe-named twins synced to match
# their garment equivalent (streetwear_sneakers/boots_dress_shoes/shirt). knitwear/
# trousers/outerwear unchanged (correctly cut luxury). NEW casual categories: shorts/
# sweatpants (jorts fold into shorts).
_CATEGORY_PRICE_BAND: dict[str, float] = {
    "suiting": 600.0,
    "rugged_outerwear": 300.0,
    "streetwear_sneakers": 165.0,
    "old_money_knit": 200.0,
    "boots_dress_shoes": 280.0,
    "trousers": 150.0,
    "overshirt": 160.0,
    "denim": 160.0,
    "shirt": 130.0,
    "sneakers": 165.0,
    "boots": 280.0,
    "knitwear": 200.0,
    "outerwear": 300.0,
    "shirts": 130.0,
    "tees": 70.0,
    "chinos": 110.0,
    "sweatshirts": 120.0,
    # Same band as sweatshirts — they are the same shelf at the same price points. An unbanded
    # category resolves to ceiling=None (no ceiling at all), so this has to exist before `hoodies`
    # can be offered as a cell.
    "hoodies": 120.0,
    # Same band as shirts — a polo is a shirt at shirt prices.
    "polos": 130.0,
    "accessories": 100.0,
    # R5 Pass C §23. A belt and a scarf sit above the old umbrella's 100 because the umbrella
    # averaged them against socks and bags; a hat sits below it. An unbanded category resolves to
    # ceiling=None, which is NO ceiling at all rather than a default, so every one of these has to
    # exist before the category can be offered.
    #
    # RATIFIED 2026-08-10, all three Marcus's numbers.
    "belts": 120.0,
    "scarves": 120.0,
    "hats": 80.0,
    "suits": 600.0,
    "shorts": 80.0,
    "sweatpants": 100.0,
    # CD Pass C, first-class categories. Without a band these resolve to ceiling=None, which is
    # NO ceiling at all (not a default) — the same query then admits a $2,995 coat. Marcus-set.
    "watches": 250.0,
    "jewelry": 150.0,
}


def has_price_band(category: str) -> bool:
    """True when `category` carries an authored cold-start ceiling. A category WITHOUT one
    resolves to ceiling=None — no ceiling at all, not a safe default — so callers use this to
    tell a BOUNDED category from an unbounded one before letting a Need through."""
    return category in _CATEGORY_PRICE_BAND


def price_band_for(category: str | None) -> float | None:
    """The authored cold-start ceiling for `category`, or None when it has no band.

    The public accessor for `_CATEGORY_PRICE_BAND`. Only the `has_price_band` boolean was
    exported before, so a caller wanting the VALUE had to import a private name — and the one
    caller that wants it is `grader.grade_price_sanity`, which needs the number to judge the
    FLOOR direction (a $14 "wool overcoat" is a counterfeit or a dropship listing) rather than
    the ceiling direction the budget filter already enforces.
    """
    if not category:
        return None
    return _CATEGORY_PRICE_BAND.get(category)


# Map free-text taste_identity fragments to brand-graph taste_direction tags.
# Substring match against the lowercased taste string; a graph tag named
# literally in the string is also picked up directly.
_TASTE_ALIASES: dict[str, set[str]] = {
    "old-money": {"prep", "classic"},
    "old money": {"prep", "classic"},
    # Board 73: gains its own token. Additive — the classic/workwear resolution it has
    # carried since the beginning is kept, so nobody loses a lane they had yesterday.
    "heritage": {"classic", "workwear", "heritage"},
    "rugged": {"workwear", "outdoor"},
    "workwear": {"workwear"},
    "streetwear": {"streetwear"},
    "minimalist": {"minimalist"},
    "smart-casual": {"classic", "minimalist"},
    "smart casual": {"classic", "minimalist"},
    "classic": {"classic"},
    "prep": {"prep"},
    "creative": {"creative"},
    # Board 73. This was the clearest case for promotion: a real user word that resolved
    # ONLY to `casual-default`, the least discriminating tag in the vocabulary. Keeps it.
    "coastal": {"casual-default", "coastal"},
    "relaxed": {"casual-default"},
    "outdoor": {"outdoor"},
    "athletic": {"athletic"},
    # R3 Pass B (Marcus M3, row 2). "trendy" is a style POSTURE, not a price class or a merchant
    # tier, so it resolves here rather than through the rejection lexicon — forcing it into a brand
    # list would have meant authoring an arbitrary mapping. `fashion-forward` is the graph tag that
    # carries the posture. This makes "no trendy" enforceable by the mechanism that already exists:
    # the gate's pool exclusion, and `resolved: true` via the tag path rather than the lexicon path.
    "trendy": {"fashion-forward"},
    "trend-driven": {"fashion-forward"},
    # R4 Pass B (B2, CD board id 40 — Marcus's ruling). The two terms Marcus's own pivot was made
    # of. He said "less rugged workwear, I want more tailored and refined pieces now"; the away half
    # resolved and steered, and BOTH positive terms resolved to the empty set, so the direction he
    # actually stated reached the generation prompt and nothing else — not the gate, not the score
    # ledger, not the rerank. Five drops of mass-tier fill followed and read as "the feed ignored
    # him". Marcus's wording on the mapping: "these fit classic or anything along the old money,
    # formal axis."
    #
    # NOT the general `_parse_taste` rework — that is Pass C's, and this is deliberately four rows of
    # vocabulary rather than a mechanism change. Blast radius measured across all eleven roster
    # profiles before landing: `richard` is the ONLY taste_identity whose resolution moves ([] ->
    # {classic}); `theo` and `claire` already contain "tailored" and already resolve to
    # {classic, prep}, so this adds nothing there, and the other eight are untouched.
    # `refined` carries minimalist as well as classic (CD board id 44, revised after the id 42
    # measurement). `tailored` is a CONSTRUCTION word and sits on the formal axis alone; `refined`
    # is a RESTRAINT word, and restraint is what `minimalist` names in this vocabulary — it is why
    # Sunspel and Asket carry it and Ralph Lauren does not. The look-candidate consequence decided
    # it: under {classic} alone Richard's candidate list is Old-Money Weekend ONLY, so the ranker
    # has nowhere to move and he has to pay a card tap to reach Minimalist Smart-Casual — the look
    # his own ledger converged to at wk1 on a single positive.
    "tailored": {"classic", "tailored"},  # board 73: gains the token, keeps `classic`
    "refined": {"classic", "minimalist"},
    # R4 Pass C (C3, CD board id 18). Not a rejection term — the same vocabulary hole seen from the
    # other end. `techwear` resolved to the empty set, which is why Kai's taste string resolved to
    # NOTHING on both cold channels, which is why `_serve_nothing`'s positive look floor was gated
    # off for him and `EURA_MART_LOOK_SERVE_NOTHING` looked broken on his arc. One missing alias, two
    # symptoms, three board posts.
    #
    # {outdoor, streetwear} rather than the wider set, measured both ways first:
    #   coverage — of the twelve brands a person means by "techwear", the graph carries five
    #     (arcteryx, stone_island, nike, salomon, the_north_face). {outdoor, streetwear} covers 5/5.
    #     Adding `minimalist` still covers 5/5 while selecting 17 MORE graph brands, so it buys
    #     dilution and no reach.
    #   look candidates — the check that actually gated this, because the alias MOVES Kai onto the
    #     positive floor and a lane with no look above 0.0 would empty his look slot every drop,
    #     which is precisely what the has_lane gate exists to prevent. Measured: Streetwear-Everyday
    #     and Rugged-Casual Fall both score 0.50, so he clears it. Adding `minimalist` puts a third
    #     look in the same tie and discriminates less, not more.
    #   blast radius — kai is the ONLY roster profile whose resolution moves, 1 of 11. Same shape
    #     as B2, and measured the same way before landing.
    #
    # HONEST LIMIT, recorded rather than papered over: this makes `techwear` and `gorpcore` near
    # synonyms in a ten-tag vocabulary that cannot express "technical urban" as distinct from
    # "technical outdoor". And seven of the twelve techwear brands have no graph row at all
    # (acronym, veilance, and_wander, guerrilla_group, cp_company, y3, descente) — so the TERM now
    # resolves while the GRAPH still cannot serve the lane deeply. That second half is brand-graph
    # authoring and is Marcus's.
    "techwear": {"outdoor", "streetwear"},
    # --- board 73: the eleven new tokens, reachable from a user's own words ------------------
    #
    # A token nothing can RESOLVE to is inert however correctly it validates, so every new
    # direction gets its phrasings here. `test_every_controlled_token_is_reachable_from_a_users_own_words`
    # (landed at board 71 step 1) fails on any token that ships without them — which is the whole
    # reason that test exists.
    #
    # ADDITIVE, NEVER SUBTRACTIVE, matching Marcus's re-tagging amendment. Where a phrase already
    # resolved to something, the new token JOINS it rather than replacing it: nobody's existing
    # resolution shrinks, so no user silently loses a lane they had yesterday. `coastal` and
    # `gorpcore` are the two that matter — both were already user words collapsing onto a broad tag,
    # and both keep that tag while gaining their own.
    "staples": {"staples"},
    "basics": {"staples"},
    "essentials": {"staples"},
    "wardrobe staples": {"staples"},
    "elevated basics": {"staples", "minimalist"},
    "business casual": {"business-casual"},
    "business-casual": {"business-casual"},
    "sartorial": {"classic", "tailored"},
    "suiting": {"tailored"},
    "contemporary": {"contemporary"},
    "modern": {"contemporary"},
    # `gorpcore` also arrives through AESTHETIC_VOCAB below, which UPDATES rather than overwrites —
    # so the outdoor tag it carried since R4 P3 survives and the specific token is added beside it.
    "gorpcore": {"outdoor", "gorpcore"},
    "gorp core": {"outdoor", "gorpcore"},
    "gorp-core": {"outdoor", "gorpcore"},
    "avant-garde": {"avant-garde"},
    "avant garde": {"avant-garde"},
    "deconstructed": {"avant-garde", "creative"},
    "experimental": {"avant-garde", "creative"},
    "japanese-workwear": {"japanese-workwear"},
    "japanese workwear": {"japanese-workwear"},
    "japanese denim": {"japanese-workwear"},
    "amekaji": {"japanese-workwear"},
    "repro": {"japanese-workwear"},
    # NO `selvedge` ALIAS, and the omission is deliberate. Adding one converted it from a FABRIC
    # MODIFIER (which routes onto shirts/trousers/knitwear) into a taste tag, and `route` collapsed
    # from "modifier" to "none" — a working mechanism destroyed to reach a token that four other
    # phrasings already reach. R5 Pass F's truncation test caught it. A fabric is not a lane.
    "scandi": {"scandi"},
    "scandinavian": {"scandi"},
    "nordic": {"scandi"},
    "romantic": {"romantic"},
    "prairie": {"romantic"},
    # Board 70/73: an ALIAS, deliberately not a token. It collapses onto the same rows `romantic`
    # and `scandi` will claim, so it earns a token only once brands exist that are french-girl and
    # nothing else.
    "french girl": {"romantic", "minimalist", "classic"},
    "french-girl": {"romantic", "minimalist", "classic"},
    "parisian": {"romantic", "minimalist", "classic"},
    # --- board 102: print-led ---------------------------------------------------------------
    # The lane that resolved to NOTHING. CD's maximalist persona — "bold prints and color,
    # statement dresses, playful maximalism, party pieces" — matched zero of 21 tokens, so she got
    # no lane, no steer, and (after the fit floor) not even a floor, because the floor deliberately
    # requires the lane to HAVE tokens. This is what makes the floor reachable for her at all.
    #
    # `maximalist` and `bold color` are ALIASES, not tokens: Marcus rejected both names and this is
    # how the word he rejected still works for the user who says it.
    "print-led": {"print-led"},
    "print": {"print-led"},
    "prints": {"print-led"},
    "printed": {"print-led"},
    "bold print": {"print-led"},
    "bold prints": {"print-led"},
    "bold color": {"print-led"},
    "bold colour": {"print-led"},
    "colourful": {"print-led"},
    "colorful": {"print-led"},
    "statement": {"print-led"},
    "maximalism": {"print-led"},
    "maximalist": {"print-led"},
    "pattern": {"print-led"},
}

# Board R4 P3 — fold the aesthetic vocabulary's taste tags in as the SINGLE SOURCE OF TRUTH, so the
# query-rewrite shelf (aesthetic_vocab.product_terms) and the brand steer (these tags) can't drift.
# Each aesthetic alias resolves to its taste_tags; a pre-existing manual entry is preserved and only
# augmented (setdefault), so "old money"/"streetwear"/etc. keep their hand-tuned tags. This is what
# lets "gorpcore" finally steer to outdoor brands (Arc'teryx/Salomon/Patagonia) instead of resolving
# to the empty set.
for _aes_entry in AESTHETIC_VOCAB.values():
    _aes_tags = set(_aes_entry.get("taste_tags") or ())
    for _aes_alias in _aes_entry.get("aliases") or ():
        _TASTE_ALIASES.setdefault(_aes_alias.lower(), set()).update(_aes_tags)

# DERIVED, not re-listed (board 71 step 1). This was a hand-maintained copy of
# `brand_graph_schema.TASTE_DIRECTIONS` — ten string literals that happened to equal the schema's
# ten, by luck rather than by construction, with nothing anywhere making them agree.
#
# The seam has teeth because of what reads this set. `_parse_taste` matches a user's taste string
# against it VERBATIM (the loop below the aliases), so a token added to the schema alone would
# validate on a brand row, rank through IDF, and still be unreachable the moment a user named it
# exactly — a vocabulary that half-exists. That is the same shape as `coverage_thin` vs `thin`,
# `garment` vs `canonical_garment(title)`, and the category-noun vs garment-key seam: two lists for
# one question, the agreement enforced by a comment.
#
# Landed on its own, BEFORE the taste-direction expansion that would have hidden it, and it is a
# provable no-op today — the two sets are equal right now, which is exactly why this is the moment
# to make that structural instead of coincidental.
_GRAPH_TAGS = set(TASTE_DIRECTIONS)


def _parse_taste(taste_identity: str) -> set[str]:
    """Resolve a free-text taste identity to graph taste_direction tags."""
    low = (taste_identity or "").lower()
    tags: set[str] = set()
    for fragment, mapped in _TASTE_ALIASES.items():
        if fragment in low:
            tags |= mapped
    # Also catch a graph tag named verbatim (e.g. "fashion-forward").
    for tag in _GRAPH_TAGS:
        if tag in low:
            tags.add(tag)
    return tags


# R5 PASS F (symptom 1). Board id 41 measured the allowlist reaching the generation PROMPT and
# never binding retrieval: across two personas and eight allowlist slots, the only neighbours that
# arrived were ones the persona's lane was already serving, and the drop degraded because the prompt
# widened the query without widening the constraint.
#
# THE BONUS IS THE SAME SHAPE AS THE OTHER THREE SIGNALS and lands on the same `fit` scale, because
# `select_brands`' own docstring says membership in the returned list is the only lever that reaches
# the search. A brand in the allowlist is already ELIGIBLE — it is a graph brand — it is simply not
# PREFERRED, since ranking is taste-fit only and a lateral neighbour carries no taste signal the
# ranker can see.
#
# W_DIRECTION-SIZED, matching `_toward_verdict` and `_category_verdict`, so a stated adjacency is
# worth about what a stated direction is worth and the three compete rather than one dominating.
def _adjacency_verdict(slug: str, allowlist: set[str], *, default_score: float) -> float:
    """The bonus a brand earns for being an answer to "who else makes things like X" — or 0.0.

    Membership, not similarity. The graph already decided these brands are adjacent; this function
    only decides whether that decision reaches the OR-filter.
    """
    return default_score if slug and slug in allowlist else 0.0


def _away_verdict(
    dirs: set[str],
    away_tags: set[str],
    tag_scores: dict[str, float],
    *,
    drop_at: float,
    default_penalty: float,
) -> tuple[str, float]:
    """How the away lane treats one candidate: ("keep" | "demote" | "drop", penalty).

    R3 Pass G (Marcus ruling, board id 16). This replaces a HARD DROP. "Less should mean there
    should not be as much of that item or brand, but not necessarily none of it unless a user says
    no more." The old branch removed every brand whose taste_directions touched an away tag, at any
    strength — measured identical at no-score, soft (-3), strong (-5) and eliminate (-10), because
    the gate never read the score ledger at all. That defeated the entire band structure the
    magnitude classifier exists to produce, and on Marcus's "less rugged workwear" it deleted 37% of
    the graph including every affordable tailoring house.

    WHAT A DEMOTE MEANS HERE, because it is not what it means anywhere else. `select_brands` returns
    an OR-FILTER passed whole to the search, so ORDER inside it reaches nothing — only MEMBERSHIP
    does (see the note in `select_brands`). A demote is therefore a fit PENALTY that sinks the brand
    to the bottom of the ranking and lets the `max_brands` cut decide. Measured, that produces the
    ruling's sentence with no special-casing: a deep shelf (outerwear 68 candidates, shirts 44,
    suits 21 — against 6 slots) cuts the demoted brand, and a thin lane (sweatpants, 1 candidate)
    keeps it. Much less of it, not none of it.

    THE SCORE IS READ SIGNED, not as a magnitude, and that is deliberate (E3: the drop is a
    threshold on a LIVE value, never a latch). The legacy `away` list and the score ledger can
    disagree — a user says "less rugged workwear" and later "actually more of that" — and the list
    still carries the term while the ledger has gone positive. The ledger wins: a non-negative score
    on every matched tag is `keep`. Without this the demote would outlive the correction, which is
    the failure E5 names on the seeding path.

    MAX-MAGNITUDE ACROSS MATCHED TAGS, NEVER SUM (E8) — `min()` over signed scores is exactly that
    on the negative side. Brands carry 2.42 tags on average, so summing would punish BREADTH rather
    than lane membership, which is the tag-mass defect `lane_purity` exists to fix one layer up.

    NO SCORES AT ALL -> `default_penalty`. A plain profile, a frozen A/B arm and every non-Mart
    caller carry `away` as a bare list with no ledger behind it. They keep working at the weight the
    classifier assigns a plainly-stated dial-down, because that is what an unmagnitude'd away term
    almost always was. Silently disarming them would be the paired-implementation shape again: one
    channel fixed, the other reading as a clean zero.
    """
    matched = dirs & away_tags
    if not matched:
        return "keep", 0.0
    signed = [tag_scores[t] for t in matched if t in tag_scores]
    if not signed:
        return "demote", default_penalty
    worst = min(signed)
    if worst >= 0.0:
        return "keep", 0.0
    return ("drop" if worst <= drop_at else "demote"), abs(worst)


def _brand_verdict(slug: str, brand_scores: dict[str, float], *, drop_at: float) -> tuple[str, float]:
    """How the BRAND ledger treats one candidate: ("keep" | "drop", score magnitude).

    R5 PASS E (symptom 2, Marcus's 36a ruling). `select_brands` read `mart_scores["tag"]` and
    `["cat"]` and never `["brand"]`. Its only removal predicates were a rejection-lexicon hit on the
    name or an eliminate-band TAG score, so a brand the user had dialled down four times sat in the
    OR-filter at full strength and what eventually removed it was the engine's POST-FETCH exclude —
    after the search had already spent a slot on it.

    Marcus, board id 59: "A user who dislikes a brand four times has given a clearer signal than
    someone who checked a box once at onboarding. The current system weights the onboarding checkbox
    at more than double. That is backwards." This is the seam where that stops being true.

    THE STRUCTURAL MIRROR OF `_away_verdict`, minus the tag intersection: the slug IS the key, so
    there is no set to match and no max-over-matched-tags to take. Everything else is deliberately
    identical — the score is read SIGNED so a later positive ends the demote rather than leaving it
    to outlive its correction, and the drop is a threshold on a live value rather than a latch.

    NO DEFAULT PENALTY, and that is the one asymmetry with `_away_verdict`. That function falls back
    to `default_penalty` because a plain profile carries `away` as a bare list with no ledger behind
    it — an unmagnitude'd term that still means something. There is no such thing as an unmagnitude'd
    brand score: absence here means the user has never reacted to this brand, which is not evidence
    of anything. A default would invent a verdict for every brand in the graph.

    NO DEMOTE BAND, and its absence is the ruling (Marcus, board id 71/74). This returned a third
    state until the first curve attempt, and it was the wrong shape for this layer: the gate is a
    membership filter, so a fit penalty here is invisible on a thin lane and total on a deep one and
    is never the "ranked lower but eligible" the ruling asks for. See `BRAND_GATE_AT`. The soft band
    lives at `engine._candidate_score`, post-fetch, where ranking actually means something — so a
    brand above the threshold is returned UNTOUCHED here and ranked down there.

    The dead branch was REMOVED rather than left unreachable, per CD: a half-live verdict is a trap
    for the next pass.
    """
    score = brand_scores.get(str(slug or "").strip().lower())
    if score is None or score > drop_at:
        return "keep", 0.0
    return "drop", abs(score)


def _toward_verdict(
    dirs: set[str],
    toward_tags: set[str],
    tag_scores: dict[str, float],
    idf: dict[str, float],
    *,
    default_score: float,
) -> float:
    """How much the POSITIVE lane lifts one candidate brand's fit. R4 Pass B (B3).

    The structural mirror of `_away_verdict` directly above, and it exists because that function had
    no counterpart: `away` was read at the pool and `toward` was not read there at all, though it
    rides the same `spec.user_context["mart_signals"]` dict. Measured consequence, on Marcus at wk8
    with the rugged lane correctly demoted: every surviving brand scored fit 0.0, so the ONLY
    remaining discriminator was `distinct` — the brand's own tag mass — and the gap a dial-down
    opened was refilled by whichever graph brand happened to carry the most tags.

    ON THE FIT SCALE, NOT THE SCORE SCALE, AND THAT IS THE ONE ASYMMETRY WITH `_away_verdict`.
    The away penalty subtracts the raw ledger score (up to 10.0) from a `fit` that is a sum of IDF
    weights (2.05-2.96 per tag). Mirroring that literally on the positive side was measured and
    rejected: a +5.0 bonus flattened Marcus's entire wk8 top-six into an exact tie in all three
    categories, handing the decision straight back to `distinct` — i.e. it re-created the tag-mass
    defect on the positive side, which is the defect this function exists to remove. Scaling by
    `idf(tag)` instead keeps the bonus commensurable with the thing it competes against: a toward
    signal is worth at most "the brand genuinely being in that lane", never more.

    THE POSITIVE SIDE IS BOUNDED AND THE NEGATIVE SIDE IS NOT. Ratified for the look ranker
    (`feed_blend.LOOK_POSITIVE_CAP`) and honoured here: sinking an off-lane brand costs at worst a
    correct brand ordered below another correct one, while over-promoting one costs the slot. The
    bound is the direction's own total IDF (see the ceiling note below), and the ledger score can
    only scale the bonus DOWN — a +40 tag buys no more than a +5 one.

    TWO DIFFERENT QUANTITIES, TWO DIFFERENT RULES, AND CONFLATING THEM WAS A BUG THIS FUNCTION
    SHIPPED WITH. The SCORE is taken max-magnitude, never summed (E8/G8): brands carry 2.42 taste
    directions on average, so summing scores ranks on the brand's own BREADTH. The IDF WEIGHT is
    SUMMED, exactly as the `fit` line this bonus is added into has always summed it — because it is
    not measuring the brand's breadth, it is measuring how much of the USER'S STATED DIRECTION the
    brand covers. A tag outside that direction contributes nothing at all, so a five-tag brand gains
    no advantage from having five tags.

    Measured, and it is why the distinction is not academic. Marcus says "more tailored and refined"
    -> {classic, minimalist}. Under max-weight, A.P.C. (classic AND minimalist — both halves of what
    he asked for) scored exactly the same as Uniqlo (minimalist alone), because idf(minimalist) is
    the larger of the two and max discards the rest. Worse, every classic-only house — Burberry,
    Drake's, Todd Snyder — was pushed out of the top `max_brands` entirely, so the rarer of his two
    terms SILENCED the other. Summing puts A.P.C. and Alex Mill on top, where a brand matching the
    whole direction belongs, and drops Uniqlo behind them.

    THE CEILING IS STRUCTURAL, not a clamp: `matched` is a subset of `toward_tags`, so the weight
    can never exceed the total IDF of the direction the user actually stated. There is no separate
    cap constant because there is nothing left for one to do — and a clamp that can never fire would
    read as a bound while enforcing nothing.

    SIGNED, so a term the user later reversed stops lifting with no latch (E3), exactly as
    `_away_verdict` reads its scores signed so a demote does not outlive its correction.

    NO SCORES AT ALL -> `default_score`, mirroring `_away_verdict`'s `default_penalty`: a plain
    profile or a frozen arm carries `toward` as a bare list with no ledger behind it, and silently
    disarming those callers is the paired-implementation shape this pass keeps finding.

    Returns 0.0 when nothing matches. The caller SUPPRESSES this entirely on a demoted brand — see
    the call site for why that is a safety property rather than a behavioural one.
    """
    matched = dirs & toward_tags
    if not matched:
        return 0.0
    best = max((tag_scores.get(t, default_score) for t in matched), default=0.0)
    if best <= 0.0:  # the ledger has gone neutral or negative on every matched tag
        return 0.0
    weight = sum(idf.get(t, 0.0) for t in matched)
    return weight * min(1.0, best / default_score if default_score else 1.0)


# R4 Pass D (D1). The most a CATEGORY affinity may add to `fit`. Deliberately about half the
# WEAKEST tag IDF (measured: classic 1.926, athletic 2.955), so a garment-role signal can reorder
# brands that taste has left level and can never outweigh the brand genuinely being in the user's
# lane. CD board id 21: "not enough to flood the feed with boots. Enough to tilt the footwear slot
# toward that register over time."
_CAT_AFFINITY_CAP = 1.0


def _category_verdict(
    best: set[str],
    cat_scores: dict[str, float],
    graph_cat: str,
    *,
    default_score: float,
) -> tuple[float, list[str]]:
    """How much the CATEGORY AFFINITY ledger lifts one candidate brand's fit, and on which shelves.

    R4 Pass D (D1). The third verdict beside `_away_verdict` and `_toward_verdict`, reading the
    `cat` channel a like now writes.

    THE GATED CATEGORY IS EXCLUDED, and it is excluded because including it is PROVABLY INERT
    rather than because it is untidy. `select_brands` only admits a brand when `graph_cat` is among
    its canonical `best_categories` — measured across all 13 multi-brand graph cells the 21 need
    labels collapse to, every pooled brand carries it, so `cat_scores[graph_cat]` is the same
    number for every candidate (the sweep is a test, not a claim), and adding a
    constant to every member of a list cannot reorder it. Scoring it would produce a bonus that
    reads as an effect in the trace while changing no output at all.

    WHAT DOES DISCRIMINATE is the brand's OTHER shelves against the rest of the ledger: for a boots
    need, a house the user also responds to in knitwear outranks one they have never reacted to.
    That is "tilt toward that register", and it is the only non-inert reading available at a gate
    whose pool is category-filtered by construction. Measured on the boots pool (n=24) against an
    affinity of {knitwear: 1.0, outerwear: 0.5}, it splits the pool 6 / 13 / 5.

    A CONSEQUENCE WORTH STATING PLAINLY, because it is not what the board's example implies: a user
    whose only category signal is `boots` gets NO lift on the boots need. The signal cannot say
    anything there that the gate does not already know. It acts on the OTHER slots.

    POSITIVE SCORES ONLY. A negative category score is not evidence against a brand that merely
    stocks the shelf, and no signal writes one today — the negative path is brand-level by ruling
    (D3). Summing negatives here would invent a demote nobody asked for.

    Bounded like `_toward_verdict`: the ledger scales the bonus DOWN toward zero and never past
    `_CAT_AFFINITY_CAP`, so a long-accumulated affinity buys no more than a fresh strong one.
    """
    overlap = sum(s for c in best - {graph_cat} if (s := cat_scores.get(c, 0.0)) > 0.0)
    if overlap <= 0.0:
        return 0.0, []
    on = sorted(c for c in best - {graph_cat} if cat_scores.get(c, 0.0) > 0.0)
    return _CAT_AFFINITY_CAP * min(1.0, overlap / default_score if default_score else 1.0), on


def _idf_weights(graph: Any) -> dict[str, float]:
    """Inverse document frequency of each taste_direction across the graph:
    idf(tag) = log(N / df(tag)). High for rare/distinctive tags, low for the
    near-universal `casual-default`. Computed read-only from the graph."""
    brands = list(getattr(graph, "brands", {}).values())
    n = len(brands) or 1
    df: dict[str, int] = {}
    for rec in brands:
        for t in {str(t).strip().lower() for t in rec.get("taste_directions", []) or [] if isinstance(t, str)}:
            df[t] = df.get(t, 0) + 1
    # +1 smoothing in the denominator keeps weights finite and strictly positive.
    return {tag: math.log(n / (count + 1)) + 1.0 for tag, count in df.items()}


def _lower_set(values: Any) -> set[str]:
    return {str(v).strip().lower() for v in (values or []) if isinstance(v, str)}


def _slug(name: str) -> str:
    """Match a free-text brand name to a graph slug ('A.P.C.' -> 'a_p_c')."""
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def infer_spend_from_owned(spec: Any, graph: Any, graph_cat: str | None = None) -> float | None:
    """Infer the user's typical spend from brands he OWNS/mentions, via the graph's
    price_max. Per-category when those owned brands cover graph_cat, else across all
    owned. Uses the MEDIAN so a single splurge/gift doesn't drag the posture up
    (owned != willing-to-spend-again). Returns None when there's no usable signal.

    This is a SOFT posture signal, never a hard cap: it only fills the `learned_spend`
    slot in resolve_budget_ceiling, where a user's explicit budget_max still wins, and
    it is derived from PRICE only — taste never feeds it (taste != budget).

    FUTURE HARDENING (CD, 2026-06-16): a single owned brand is likely a gift/hand-me-
    down (a student "owns a Barbour" he was given), so it shouldn't set the posture.
    When Mart purchase history exists, weight self-selected purchases above
    conversational mentions, and weight multiple owned brands in a category above a
    lone item. The median already blunts one outlier; full weighting is a later pass."""
    owned = (spec.user_context or {}).get("owned_brands") or []
    if not owned or graph is None:
        return None
    from services.fashion.brand_graph_schema import canonical_categories

    brands = getattr(graph, "brands", {})
    in_cat: list[float] = []
    overall: list[float] = []
    for name in owned:
        rec = brands.get(_slug(name))
        if not rec:
            continue
        pmax = rec.get("price_max")
        if not isinstance(pmax, (int, float)):
            continue
        overall.append(float(pmax))
        if graph_cat and graph_cat in canonical_categories(rec.get("best_categories")):
            in_cat.append(float(pmax))
    pool = sorted(in_cat or overall)
    if not pool:
        return None
    mid = len(pool) // 2
    return pool[mid] if len(pool) % 2 else (pool[mid - 1] + pool[mid]) / 2.0


def resolve_budget_ceiling(spec: Any, learned_spend: float | None = None, *, graph: Any = None) -> float | None:
    """Per-category CEILING. Order: explicit per-query budget -> learned spend
    (known_facts; passed in by the caller when available) -> spend INFERRED from the
    user's owned brands (when a graph is given) -> authored cold-start band
    (mid-range default). Returns None only when the category is unknown and nothing
    was given. Taste never enters here (taste != budget)."""
    return resolve_budget_ceiling_with_source(spec, learned_spend, graph=graph)[0]


def resolve_budget_ceiling_with_source(
    spec: Any, learned_spend: float | None = None, *, graph: Any = None
) -> tuple[float | None, str]:
    """Same resolution as `resolve_budget_ceiling`, but also returns WHICH rung of the
    order produced the ceiling ('explicit' | 'learned_spend' | 'owned_brands' |
    'cold_start_band' | 'none') — diagnostics only, so the report can show a human WHY a
    given Need was capped where it was (board #107)."""
    explicit = (spec.constraints or {}).get("budget_max")
    if explicit is not None:
        try:
            return float(explicit), "explicit"
        except (TypeError, ValueError):
            pass
    if learned_spend is not None:
        return float(learned_spend), "learned_spend"
    if graph is not None:
        inferred = infer_spend_from_owned(spec, graph, _CATEGORY_TO_GRAPH.get(spec.category))
        if inferred is not None:
            return inferred, "owned_brands"
    band = _CATEGORY_PRICE_BAND.get(spec.category)
    return band, ("cold_start_band" if band is not None else "none")


def _aspiration_inverse(graph: Any) -> dict[str, set[str]]:
    """Invert the graph's `aspiration_alternatives` edges (board #113/#114). The stored
    edges point value->premium (a value brand lists the pricier brands it aspires to:
    uniqlo -> [cos, arket, asket]). Inverting gives, for a PREMIUM brand, the set of
    cheaper precursors that aspire to it (cos -> {uniqlo, everlane, zara}) — the value
    counterparts the gate substitutes DOWN to when the premium brand is over budget."""
    inv: dict[str, set[str]] = {}
    for rec in getattr(graph, "brands", {}).values():
        src = rec.get("brand")
        if not src:
            continue
        for tgt in rec.get("aspiration_alternatives") or []:
            inv.setdefault(str(tgt), set()).add(str(src))
    return inv


def _tie_key(scored_row: tuple[float, float, dict[str, Any]]) -> tuple[int, str]:
    """How a TIED fit is broken, and the one hard requirement is that it never reads a taste tag.

    Board 82 (Marcus, option A3). Returns `(-routable, slug)` for ascending sorts.

    THE INVARIANT THIS EXISTS FOR: adding a taste direction to a brand must not change what gets
    selected for a user whose lane does not contain that direction. `distinct` — the sum of a
    brand's tag IDFs — violated it on every re-tag, because it reads exactly the field being
    edited. Anything derived from `taste_directions` fails the same way, which is why the measured
    alternative of a per-tag MEAN was rejected too: less churn, same defect.

    ROUTABILITY, NOT JUST DETERMINISM. A `shopify_gid` means the router can reach this brand at
    tier 1; without one it is skipped silently (which is the whole finding `brand_gid_resolve`
    exists for). So when taste cannot separate two brands, prefer the one the system can actually
    serve. Plain slug was ruled first and measured worse than the thing it replaced: with most of
    the pool tied it made the ALPHABET the selector, and Marcus's knitwear steer came back as five
    brands beginning with A.

    Slug remains as the residual, so the result is deterministic rather than dependent on graph
    insertion order — which was never guaranteed anywhere, only stable in practice."""
    _fit, _distinct, rec = scored_row
    routable = 1 if str(rec.get("shopify_gid") or "").strip() else 0
    return (-routable, str(rec.get("brand") or ""))


def _rank_key(scored_row: tuple[float, float, dict[str, Any]], *, lane_purity: bool) -> tuple[float, float, int, str]:
    """The whole brand ordering, in one place (board 82). Ascending.

    THREE BEHAVIOURS, and they fall out of one rule rather than being special-cased:

      fit > 0   taste has spoken about this brand -> rank on fit, then a TAG-INDEPENDENT tie.
                This is the invariant the change exists for: re-tagging a brand cannot reorder the
                brands a user's lane actually matches, because nothing after `fit` reads a tag.
                (`purity` is the exception and only in the A/B arm, where measuring tag shape IS
                the experiment.)
      fit == 0  the lane says NOTHING about this brand -> `distinct` still orders it. Marcus's
                zero-lane ruling applies per-brand for the same reason it applies per-user: with no
                taste signal, most-described is defensible and alphabetical is not. Ordering these
                by the alphabet measured as a real regression — mainline `carhartt` (workwear-only)
                climbed into a STREETWEAR pool, which is precisely what the carhartt/carhartt_wip
                split exists to prevent.
      fit < 0   a rejection DEMOTE (`fit -= penalty`, allowed to go negative so a dialled-down
                brand sinks below an untouched one). `fit` is the primary key always, so these land
                last and the `max_brands` cut removes them — the only shape a demote can take here.

    The tuple is type-consistent across all three so the sort is total: (float, float, int, str)."""
    fit, distinct, _rec = scored_row
    if fit > 0:
        secondary = -_purity(fit, distinct) if lane_purity else 0.0
    else:
        secondary = -distinct
    return (-fit, secondary, *_tie_key(scored_row))


def _purity(fit: float, distinct: float) -> float:
    """Share of a brand's total distinctiveness that sits ON the user's lane (CD Pass D, D2).

    `distinct` (the sum of a brand's tag IDFs) was the tie-break, documented as favoring "a
    more opinionated brand over a generic one". It does the opposite: it sums over ALL tags,
    so it measures BREADTH. A five-tag brand beats a pure two-tag one at equal taste fit —
    which is how `sporty_and_rich` (athletic/casual-default/minimalist/prep/streetwear) came
    out the #1 steered tee brand for BOTH a streetwear persona and an old-money one. And
    because `athletic` carries the highest IDF in the graph, the biggest breadth bonus
    available was paid for the most off-register tag.

    Purity inverts that: breadth becomes a cost. It only ever RANKS — a brand still has to
    earn its way in on category fit and the budget ceiling first."""
    return (fit / distinct) if distinct else 0.0


def select_brands(
    spec: Any,
    graph: Any,
    *,
    max_brands: int = 6,
    min_brands: int = 3,
    learned_spend: float | None = None,
    substitute: bool = False,
    lane_purity: bool = False,
    gender: str | None = None,
) -> tuple[list[str], dict[str, Any]]:
    """Pick category-appropriate graph brands for a vouched spec, IDF-ranked by
    taste fit and filtered to the budget ceiling. Returns (brand_slugs, debug).
    Empty list => no graph coverage for this category (caller should requery).

    When `substitute` is set (board #114), an ON-TASTE brand knocked out by the ceiling
    routes DOWN to its value counterpart (inverse aspiration_alternatives) instead of
    just dropping — 'cut-or-substitute'. Ceiling-only, no floor (Marcus #109): we never
    push UP. Ranking stays taste-only; the substitute enters the pool on its OWN fit.

    When `lane_purity` is set (CD Pass D, D2), two precision moves apply. Note the returned list
    is an OR-filter passed whole to the search (`"a" OR "b" OR ...`), so ORDER inside it has no
    search effect — only MEMBERSHIP does. Both therefore work by changing who survives the
    `max_brands` cut, which is the only lever that reaches SerpAPI:
      - zero-fit FLOOR: a brand with no taste overlap at all is cut whenever some brand has
        overlap, down to `min_brands`. The docstring below always claimed this ("if taste gave
        no signal AT ALL"), but it was applied per-brand, so zero-fit brands still filled slots
        next to on-lane ones — three of the six brands steering a streetwear knitwear query had
        zero streetwear overlap.
      - purity RANK: see `_purity`. Fit stays primary, purity breaks its ties, `distinct` is
        the last resort.

    `gender` (board 26 piece 2, Marcus's Option A ruling) is the RESOLVED per-query gender, passed
    in rather than read off the spec. The distinction is the whole point of the ruling: the account
    gender and the query gender differ on exactly one case — a woman asking for a "men's crewneck" —
    and `resolve_query_gender` owns that decision one layer up. Reading `user_context` here would
    make this a SECOND reader of one question, which is the mechanism behind three of this round's
    bugs. Falls back to the account gender when not supplied, so every direct caller and test double
    is unchanged.

    A brand whose `genders` does not include it is dropped. All 138 existing rows default to
    ["men"] at load, so a men's spec keeps every candidate it has today, and a spec with no gender
    at all (a frozen arm, any non-Mart caller) skips the filter entirely."""
    graph_cat = _CATEGORY_TO_GRAPH.get(spec.category)
    # Option A's fallback. `_gender`'s contract, not a looser one: anything that is not men/women
    # (absent, "both", a typo) means "do not filter", never "filter by something unrecognised".
    _acct = (spec.user_context or {}).get("gender")
    want_gender = gender if gender in ("men", "women") else (_acct if _acct in ("men", "women") else None)
    # Pass the graph so the ceiling can fall back to spend inferred from owned brands.
    ceiling, ceiling_source = resolve_budget_ceiling_with_source(spec, learned_spend, graph=graph)
    taste = _parse_taste((spec.user_context or {}).get("taste_identity", ""))
    idf = _idf_weights(graph)

    # Rejection gating (board #31 item 3a, REVISED R3 Pass G). A user who dialled a lane DOWN sees
    # much less of it, not none of it: an away tag now DEMOTES via a fit penalty and only the
    # `eliminate` band (score at or below the drop threshold) still removes a brand. See
    # `_away_verdict` for why, and for why a demote at this layer can only mean "sink it and let
    # `max_brands` decide". The LEXICON half is untouched — naming a brand is unambiguous, so a
    # lexicon hit still drops. engine._apply_taste_sourcing's downstream demote stays as the
    # backstop it always was. Threaded onto spec.user_context by the feed (need_generator) and looks
    # (looks_resolver) paths; the shop path sets mart_signals after the engine call, so this
    # no-ops there by design (shop-path gating is a separate task, board #36 Q3).
    #
    # SIDE EFFECT, ACCEPTED (CD board id 17 B6a): a tag rejection can no longer EMPTY a thin lane,
    # so the open-web requery no longer fires for one. That requery was unconstrained and could
    # return the rejected brand straight back — `rejection_lexicon.brand_display_names` documents
    # that hole — so losing it on this path is a gain, not a regression.
    _signals = (spec.user_context or {}).get("mart_signals") or {}
    _away_terms = _signals.get("away") or []
    # R3 Pass B (Step 14a/14b). `drop_exact` carries the profile's DECLARED rejections and `drop`
    # the typed-at-a-card negatives. NEITHER prunes the pool on its taste tags — only `away` does.
    #
    # A declared rejection first DID prune on its tags, and the measurement killed it (CD board #7,
    # option 2): `trendy` resolves to `fashion-forward`, which is a DESIGN-LED tag rather than a
    # trend-chasing one, so pruning it on Richard traded Todd Snyder / Our Legacy / A.P.C. / Acne
    # Studios for Abercrombie / Wrangler / Nike — the exact wk7 direction this pass exists to stop.
    # The tag vocabulary cannot express "trendy", so a POSTURE rejection is a DEMOTE downstream
    # (engine._apply_taste_sourcing) and only a NAMED brand is a drop.
    #
    # All three lists still resolve through the LEXICON for the slug exclusion below: naming a
    # brand is unambiguous, so a lexicon hit prunes here regardless of which list it came from.
    # `away` keeps its board #31 item 3a tag-based pool exclusion in full — R2-shipped, untouched.
    _declared_terms = _signals.get("drop_exact") or []
    _reject_terms = [*_away_terms, *_declared_terms, *(_signals.get("drop") or [])]
    away_tags = _parse_taste(" ".join(str(a) for a in _away_terms)) if _away_terms else set()
    # R4 Pass B (B3) — THE POSITIVE LANE, read at the pool for the first time. `toward` has ridden
    # this same dict since CD #207 P0-C and was consumed only by the generation prompt and the
    # post-fetch rerank; `need_generator` has been logging "it steers GENERATION only; search, lane
    # gate and rerank cannot see it" for a whole round. Joined-parse for symmetry with `away_tags`
    # directly above (and for the same alias-across-a-term-boundary reason the per-term loop below
    # is kept separate from it).
    _toward_terms = _signals.get("toward") or []
    toward_tags = _parse_taste(" ".join(str(t) for t in _toward_terms)) if _toward_terms else set()
    # R3 Pass G — the gate reads the SCORE LEDGER for the first time. Until now it read only
    # `mart_signals`, which is why the prune was byte-identical at every magnitude and the band
    # structure could not reach retrieval. Absent (a plain profile, a frozen arm, any non-Mart
    # caller) -> empty dict -> `_away_verdict` falls back to the default penalty and nothing else
    # changes. `SCORE_DROP_AT` / `W_DIRECTION` are imported lazily, the idiom this module already
    # uses for `canonical_categories`, so brand_gate keeps its small import graph and the two
    # constants stay single-sourced rather than becoming a third literal copy.
    from services.mart.harness.mart import BRAND_GATE_AT, SCORE_DROP_AT, W_DIRECTION

    _tag_scores = {
        str(k).strip().lower(): float(v)
        for k, v in ((spec.user_context or {}).get("mart_scores") or {}).get("tag", {}).items()
    }
    # R4 Pass D (D1) — the CATEGORY affinity channel. Absent on every pre-Pass-D ledger, every
    # frozen arm and every non-Mart caller (`mart_scores` emits `cat` present-only), so this is {}
    # and `_category_verdict` is never consulted — the gate's output stays byte-identical until a
    # user has actually liked something.
    _cat_scores = {
        str(k).strip().lower(): float(v)
        for k, v in ((spec.user_context or {}).get("mart_scores") or {}).get("cat", {}).items()
    }
    # R5 PASS E (symptom 2) — THE BRAND CHANNEL, which this function has never read. Same
    # present-only shape as the two above: a profile that has never reacted to a brand yields {},
    # `_brand_verdict` returns "keep" for every candidate, and the gate's output is byte-identical.
    _brand_scores = {
        str(k).strip().lower(): float(v)
        for k, v in ((spec.user_context or {}).get("mart_scores") or {}).get("brand", {}).items()
    }
    # R5 PASS F (symptom 1) — the adjacency allowlist, resolved to SLUGS for comparison against the
    # graph's own keys. `resolve_adjacency` hands back display names because its other consumer is a
    # prompt; the gate keys on slugs, so the conversion happens here at the LOOKUP rather than at
    # storage — the Pass B do-not-regress rule, applied one more time.
    from services.fashion.brand_graph import brand_slug  # lazy, same idiom as SCORE_DROP_AT above

    _adjacency: set[str] = set()
    for _b in (spec.user_context or {}).get("adjacency_brands") or []:
        _s = brand_slug(str(_b)) or str(_b).strip().lower()
        if _s:
            _adjacency.add(_s)
    # Lexicon-resolved brand SLUGS — the concrete brands an abstract term ("fast fashion") actually
    # means. This is the pre-query half of the fix: a rejected brand never enters the OR-filter, so
    # it is never searched for. The post-fetch half (engine._apply_taste_sourcing) catches merchants
    # and covers locally-injected rows. Empty lexicon -> empty set -> today's behavior.
    _rejected_slugs = rejected_brand_slugs(_reject_terms) if _reject_terms else set()
    # PER-TERM resolution trace (R3 Pass B, I1). The joined parse above is left EXACTLY as it was —
    # this pass is diagnostics, it must not move selection — but it cannot say WHICH term produced
    # the exclusion set, and a term resolving to NOTHING looked identical to one that worked. Every
    # abstract rejection is that case: `_parse_taste("fast fashion")` and `_parse_taste("trendy")`
    # both return the empty set, so the gate has nothing to prune and the term silently no-ops.
    # Resolving each term on its own makes that visible. (Per-term is also slightly stricter than
    # the joined parse: joining can match an alias ACROSS a term boundary — "old" + "money" reading
    # as "old money" — which is why the union above stays the operative one.)
    _term_tags: dict[str, set[str]] = {}
    _term_slugs: dict[str, list[str]] = {}
    for _a in _reject_terms:
        _t = str(_a).strip()
        if _t and _t not in _term_tags:
            _term_tags[_t] = _parse_taste(_t)
            _term_slugs[_t] = sorted(rejected_brand_slugs([_t]))
    # R4 Pass B (B3) — the same per-term resolution on the positive side, and for the same reason:
    # the joined parse above cannot say WHICH term produced a promotion, and a term resolving to
    # nothing looks identical to one that worked.
    _toward_term_tags: dict[str, set[str]] = {}
    for _t_raw in _toward_terms:
        _t = str(_t_raw).strip()
        if _t and _t not in _toward_term_tags:
            _toward_term_tags[_t] = _parse_taste(_t)

    debug: dict[str, Any] = {
        "category": spec.category,
        "graph_category": graph_cat,
        "budget_ceiling": ceiling,
        "ceiling_source": ceiling_source,
        "taste_tags": sorted(taste),
        "n_category_candidates": 0,
        "selected": [],
        # Category-fit brands knocked out by the ceiling — the line that makes a too-low
        # cold-start band obvious (e.g. taylor_stitch $50 > $45 tee ceiling). Diagnostics.
        "eliminated_by_ceiling": [],
        # Over-budget on-taste brand -> value counterpart routed in (board #114).
        "substitutions": [],
        # CD Pass D (D2), [] unless lane_purity is on.
        "lane_purity": lane_purity,
        "eliminated_by_zero_fit": [],  # no taste overlap, while on-lane brands existed
        # Board 26 piece 2, and NOT optional. Every other cut in the candidate loop records here;
        # a gender filter that empties a lane silently would leave the next reader unable to tell
        # "no women's rows in the graph" from "no category fit" — and this round produced two
        # traces that existed only because a filter cut without saying so. `gender_filter` names
        # what was asked for, because [] under an absent filter and [] under a filter that cut
        # nothing are different facts.
        "gender_filter": want_gender,  # what the pool was filtered to; None = not filtered at all
        "eliminated_by_gender": [],  # {brand, genders} — sells to the other side only
        # R3 Pass G — these two used to be ONE key, and splitting them is what keeps the instrument
        # honest. `eliminated_by_rejection` now means REMOVED, and after the ruling only two things
        # remove: a lexicon hit (a named brand) or the `eliminate` band crossing the drop threshold.
        # `demoted_by_rejection` is the new, and now far more common, outcome. Merged they would say
        # "the rejection acted" while hiding WHICH action — the same class as the counters P-D2
        # rendered and the `lane_zeroed` name P-D1 killed.
        "eliminated_by_rejection": [],  # lexicon-named, or an `eliminate`-band tag score
        "demoted_by_rejection": [],  # {brand, penalty} — sunk in the ranking, still in the pool
        # R5 Pass E (symptom 2) — the BRAND ledger's own two outcomes, kept separate from the two
        # above rather than merged into them. A lane demote and a brand demote are different facts
        # about different objects: one says "less of this direction", the other says "not this
        # house". Merging them would make the accumulation curve unreadable off the report, which
        # is the measurement the fresh 36d validation depends on.
        "eliminated_by_brand_score": [],  # {brand, score} — accumulation reached BRAND_GATE_AT
        # The THIRD STATE (board id 74): a negative brand score the gate deliberately ignored. Not
        # "demoted" — the gate does nothing to it at all — and naming it so would be a lie the
        # report would then repeat. The ranking effect is real and happens post-fetch.
        "below_brand_gate": [],  # {brand, score} — seen, under the threshold, untouched here
        # R4 Pass B (B3) — the POSITIVE mirror of `demoted_by_rejection`. Without it a toward term
        # that steered nothing would be indistinguishable from one that was never read, which is
        # Problem 7's failure shape reproduced on the lane this pass exists to open.
        "promoted_by_direction": [],  # {brand, bonus} — lifted by an active toward lane
        # R4 Pass D (D1) — same reason, one axis over: a category affinity that lifted nothing has
        # to be distinguishable from one that was never read.
        "promoted_by_category": [],  # {brand, bonus, on} — lifted by the category affinity ledger
        # R5 PASS F (symptom 1). Carries `fit_without` as well as the bonus, because the acceptance
        # criterion agreed at board id 50 is an ATTRIBUTION test, not an outcome one: a served brand
        # must appear here AND its fit without the bonus must have placed it outside `max_brands`.
        # Recording only the bonus would leave the counterfactual unreadable, and the criterion
        # would degrade back to "a lateral brand appeared", which id 41 proved satisfiable by luck.
        "promoted_by_adjacency": [],  # {brand, bonus, fit_without}
        # And the positive mirror of `rejection_resolution`. `need_generator._record_taste_resolution`
        # already WARNs on an unresolved toward term, but that log lives one layer up and never
        # reaches the artifact the acceptance run reads. `resolved: false` here is "the user stated
        # a direction and the gate could not act on it" — the exact class `tailored`/`refined` were.
        "direction_resolution": {
            term: {"tags": sorted(tags), "brands_promoted": [], "resolved": bool(tags)}
            for term, tags in _toward_term_tags.items()
        },
        # R3 Pass B (I1) — the ACCEPTANCE INSTRUMENT for Problem 7, and the reason it ships before
        # the fix. `eliminated_by_rejection` above says what was cut; it cannot say that a rejection
        # cut nothing BECAUSE IT RESOLVED TO NOTHING. `resolved: false` is that failure, named.
        "rejection_resolution": {
            term: {
                "tags": sorted(tags),
                "lexicon_brands": _term_slugs[term],
                "brands_excluded": [],
                # R3 Pass G: a term that DEMOTES is still a term that acted. Without this row an
                # away term would read `brands_excluded: []` and be indistinguishable from one that
                # resolved to nothing — reproducing Problem 7's failure through the new mechanism.
                "brands_demoted": [],
                "resolved": bool(tags or _term_slugs[term]),
            }
            for term, tags in _term_tags.items()
        },
    }
    # Only an `away` term can prune ON ITS TAGS — a declared posture rejection demotes downstream
    # instead (CD board #7). Without this the attribution below lies in a specific way: `shein` is
    # cut by the LEXICON via "fast fashion", but its taste_directions also overlap "trendy"'s tag,
    # so the trace credited "trendy" with an exclusion it no longer performs.
    _away_set = {str(a).strip() for a in _away_terms if str(a).strip()}
    for _term, _res in debug["rejection_resolution"].items():
        if not _res["resolved"]:
            # WARN, never raise: a feed that 500s on an unenforceable rejection is worse than one
            # that ships it. The loud failure lives in the trace, which the acceptance run reads.
            logger.warning(
                "brand_gate: rejection %r resolved to no taste tags and no lexicon brands — not enforced", _term
            )
    if graph_cat is None:
        debug["reason"] = f"no graph-category mapping for {spec.category!r}"
        return [], debug

    from services.fashion.brand_graph_schema import canonical_categories

    scored: list[tuple[float, float, dict[str, Any]]] = []
    for rec in getattr(graph, "brands", {}).values():
        # Resolve the brand's free-text shelves to canonical categories so
        # 'cashmere_sweaters'/'cable_knit_sweaters' all count as 'knitwear'.
        best = canonical_categories(rec.get("best_categories"))
        if graph_cat not in best:  # positive category fit is required
            continue
        if graph_cat in canonical_categories(rec.get("skip_categories")):
            continue
        # Board 26 piece 2. AFTER the category checks and BEFORE the taste/score verdicts, so a
        # brand cut for gender is never also reported as a taste or rejection casualty — one cut,
        # one reason. `_enrich` guarantees the key exists and is normalised, so a missing or
        # misspelled value cannot reach here as an empty list and silently drop the row.
        if want_gender and want_gender not in (rec.get("genders") or ["men"]):
            debug["eliminated_by_gender"].append({"brand": rec.get("brand"), "genders": rec.get("genders")})
            continue
        # NOTE (CD Pass D): `avoid_for` is deliberately NOT read here, though it looked like
        # free precision. It is a MIXED vocabulary — the intake prompt asks for "use-cases or
        # category slugs" — so it holds taste words next to garment slugs, and the shelf
        # normalizer resolves several of the taste words to real categories:
        # canonical_category("workwear") == "trousers". Every brand that says "don't pick me
        # for workwear" would therefore be cut from TROUSERS — including bonobos and
        # abercrombie, the two best-fitting trouser brands for an old-money lane. Usable only
        # once the field is split into taste-avoid vs category-avoid, or validated against
        # canonical categories at intake. See the board post for Pass D.
        dirs = _lower_set(rec.get("taste_directions"))
        _slug = rec.get("brand")
        _verdict, _penalty = _away_verdict(
            dirs, away_tags, _tag_scores, drop_at=SCORE_DROP_AT, default_penalty=W_DIRECTION
        )
        # R5 Pass E (symptom 2) — the brand ledger's verdict, computed beside the lane's. Gated at
        # BRAND_GATE_AT, which is a DIFFERENT constant from the lane's `drop_at` even though the two
        # hold the same value today — see its comment for why that identity is a decision.
        _bverdict, _bpenalty = _brand_verdict(str(_slug or ""), _brand_scores, drop_at=BRAND_GATE_AT)
        if _bverdict == "drop":
            debug["eliminated_by_brand_score"].append({"brand": _slug, "score": round(-_bpenalty, 3)})
            continue
        if _slug in _rejected_slugs or _verdict == "drop":
            # REMOVED from the pool. After R3 Pass G only two things reach here: the lexicon named
            # this brand outright, or an away tag's score crossed the drop threshold — the
            # `eliminate` band, which is the one strength the ruling says still deletes.
            debug["eliminated_by_rejection"].append(_slug)
            # Attribute the cut to the term(s) that earned it, so the trace shows a rejection
            # DOING something rather than merely having been present (R3 Pass B, I1).
            for _term, _res in debug["rejection_resolution"].items():
                by_tag = _term in _away_set and bool(dirs & _term_tags[_term])
                if by_tag or _slug in _term_slugs[_term]:
                    _res["brands_excluded"].append(_slug)
            continue
        # IDF-weighted taste overlap — a distinctive match outweighs casual-default.
        fit = sum(idf.get(t, 0.0) for t in (dirs & taste))
        if _verdict == "demote":
            # The dial-down. Subtracted from `fit` rather than applied as a separate sort axis, so
            # it competes on the SAME scale as taste: a brand deep in the user's lane survives a
            # soft dial-down, and a marginal one does not. Fit is allowed to go negative — that is
            # what sinks a demoted brand below the zero-fit backfill instead of tying with it.
            fit -= _penalty
            debug["demoted_by_rejection"].append({"brand": _slug, "penalty": round(_penalty, 3)})
            for _term, _res in debug["rejection_resolution"].items():
                if _term in _away_set and (dirs & _term_tags[_term]):
                    _res["brands_demoted"].append(_slug)
        # R5 Pass E (board id 74) — A BRAND BELOW THE GATE THRESHOLD IS RECORDED AND NOT TOUCHED.
        # This is the THIRD STATE and the one Marcus's 1-2 band is made of: the user has reacted to
        # this brand, the gate can see it, and the gate deliberately does nothing. It reaches `fit`
        # nowhere; the ranking effect happens post-fetch at `_candidate_score`.
        #
        # Recorded because an unrecorded third state is indistinguishable from the channel not
        # running, which is the single easiest misreading on this report — it is what cost the first
        # curve attempt.
        # ONE key expression, read once. The test and the lookup used to derive it differently
        # (`str(_slug or "")` vs `str(_slug)`), which is a latent KeyError on a None slug — harmless
        # today only because the guard's `.get` returns 0.0 for the empty key and short-circuits.
        # A hot loop is the wrong place to leave that standing.
        _bkey = str(_slug or "").strip().lower()
        if _bverdict == "keep" and _brand_scores.get(_bkey, 0.0) < 0:
            debug["below_brand_gate"].append({"brand": _slug, "score": round(_brand_scores[_bkey], 3)})
        # THE SUPPRESSION PREDICATE. CD ruling 2d asked whether a brand demote needs to join it; with
        # the threshold at BRAND_GATE_AT there is no brand demote left to join — a brand is either
        # dropped outright or untouched — so it stays the lane's verdict alone and no second
        # predicate is needed. Kept as a named local because that reasoning is worth reading once
        # rather than re-deriving at each of the three bonus sites below.
        _demoted = _verdict == "demote"
        # R4 Pass B (B3) — the positive lane lifts fit, on the SAME scale the away penalty subtracts
        # from, so the two compete rather than one silently dominating.
        #
        # SUPPRESSED ON A DEMOTED BRAND, and that is the load-bearing half. Brands carry 2.42 taste
        # directions on average, so one brand routinely sits on both lanes at once: Taylor Stitch is
        # ['classic','creative','outdoor','prep','workwear'], which means Marcus's "less rugged
        # workwear" demotes it and a "more tailored" (-> classic) would lift the same brand back. A
        # positive on a DIFFERENT tag the brand happens to also carry is not consent to keep serving
        # the lane the user just dialled down, so the away verdict wins outright.
        #
        # HONEST NOTE ON ITS CURRENT REACH: measured across Marcus's wk8 shirts / trousers /
        # outerwear, no demoted brand reaches the top `max_brands` under either policy, so
        # suppressing changes no shipped output today. It is a safety property against the
        # cancellation class, not a behavioural win, and it should not be credited as one.
        if (
            not _demoted
            and toward_tags
            and (_bonus := _toward_verdict(dirs, toward_tags, _tag_scores, idf, default_score=W_DIRECTION))
        ):
            fit += _bonus
            debug["promoted_by_direction"].append({"brand": _slug, "bonus": round(_bonus, 3)})
            for _term, _res in debug["direction_resolution"].items():
                if dirs & _toward_term_tags[_term]:
                    _res["brands_promoted"].append(_slug)
        # R4 Pass D (D1) — the category affinity, applied on the SAME `fit` scale as the two lane
        # verdicts above so all three compete rather than one riding a private axis.
        #
        # SUPPRESSED ON A DEMOTED BRAND, for the reason spelled out at `_toward_verdict`'s call
        # above: liking a house's knitwear is not consent to keep serving a lane the user has just
        # dialled down. It is a SEPARATE `if` rather than another `elif`, because a category
        # affinity and a toward lane are independent evidence and a brand may legitimately earn
        # both — chaining them would make the weaker signal silently cancel the stronger one.
        # R5 PASS F (symptom 1). SEPARATE `if` rather than another `elif`, for the reason the
        # category block states: an adjacency answer and a toward lane are independent evidence and
        # a brand may legitimately earn both — chaining them would let the weaker silently cancel
        # the stronger. SUPPRESSED ON A DEMOTED BRAND for the reason the other two are: asking who
        # else is like Filson is not consent to re-admit a brand the user has dialled down.
        if not _demoted and _adjacency:
            _abonus = _adjacency_verdict(str(_slug or ""), _adjacency, default_score=W_DIRECTION)
            if _abonus:
                debug["promoted_by_adjacency"].append(
                    {"brand": _slug, "bonus": round(_abonus, 3), "fit_without": round(fit, 3)}
                )
                fit += _abonus
        if not _demoted and _cat_scores:
            _cbonus, _con = _category_verdict(best, _cat_scores, graph_cat, default_score=W_DIRECTION)
            if _cbonus:
                fit += _cbonus
                debug["promoted_by_category"].append({"brand": _slug, "bonus": round(_cbonus, 3), "on": _con})
        price_min = rec.get("price_min")
        if ceiling is not None and isinstance(price_min, (int, float)) and price_min > ceiling:
            # Record the taste fit too, so the diagnostic can rank casualties by how
            # much we WANTED them (an on-taste brand lost to the ceiling is the signal).
            debug["eliminated_by_ceiling"].append(
                {"brand": rec.get("brand"), "price_min": price_min, "fit": round(fit, 3)}
            )
            continue  # entry price already over the ceiling -> unreachable
        # Tie-break by the brand's own distinctiveness (sum of its tag IDFs), so a
        # more opinionated brand wins over a generic one at equal taste fit.
        distinct = sum(idf.get(t, 0.0) for t in dirs)
        scored.append((fit, distinct, rec))

    # Rank the ceiling casualties by taste fit so the diagnostic shows the brands we
    # most WANTED first (e.g. flint_and_tinder before a random over-budget label).
    debug["eliminated_by_ceiling"].sort(key=lambda e: e.get("fit", 0.0), reverse=True)

    # Cut-or-substitute (board #114): an ON-TASTE brand dropped by the ceiling routes
    # DOWN to its value counterpart (inverse aspiration_alternatives). The pool already
    # holds every in-budget category brand (taste only RANKS), so the affordable cousin
    # is usually present but ranks low on its own thin taste tags. The fix is about RANK:
    # the cousin INHERITS the over-budget brand's taste fit — it stands IN for the brand
    # the user aspires to, taking its slot ("the $40 version of the $400 look"). The
    # borrowed score is still taste-DERIVED (the casualty's own fit), so ranking stays a
    # taste signal, never a budget bonus. Ceiling-only: we never push UP to a floor.
    if substitute and debug["eliminated_by_ceiling"]:
        inv = _aspiration_inverse(graph)
        by_slug = {rec.get("brand"): rec for rec in getattr(graph, "brands", {}).values()}
        pool_idx = {rec.get("brand"): i for i, (_f, _d, rec) in enumerate(scored)}
        for casualty in debug["eliminated_by_ceiling"]:
            fit_over = casualty.get("fit") or 0.0
            if fit_over <= 0:  # only substitute brands we actually WANTED (on-taste)
                continue
            over = casualty["brand"]
            for val_slug in sorted(inv.get(over, ())):
                rec = by_slug.get(val_slug)
                if not rec or graph_cat not in canonical_categories(rec.get("best_categories")):
                    continue
                if graph_cat in canonical_categories(rec.get("skip_categories")):
                    continue
                pm = rec.get("price_min")
                if ceiling is not None and isinstance(pm, (int, float)) and pm > ceiling:
                    continue  # the value cousin is itself over budget -> not a substitute
                dirs = _lower_set(rec.get("taste_directions"))
                if (away_tags and (dirs & away_tags)) or val_slug in _rejected_slugs:
                    continue  # never substitute in a rejected brand (board #31 item 3a)
                own_distinct = sum(idf.get(t, 0.0) for t in dirs)
                if val_slug in pool_idx:  # already a candidate -> PROMOTE to the casualty's fit
                    i = pool_idx[val_slug]
                    cur_fit, cur_distinct, cur_rec = scored[i]
                    if fit_over > cur_fit:
                        scored[i] = (fit_over, cur_distinct, cur_rec)
                        debug["substitutions"].append({"over_ceiling": over, "substitute": val_slug})
                else:  # not in the pool (edge case) -> add it standing in for the casualty
                    scored.append((fit_over, own_distinct, rec))
                    pool_idx[val_slug] = len(scored) - 1
                    debug["substitutions"].append({"over_ceiling": over, "substitute": val_slug})

    debug["n_category_candidates"] = len(scored)
    if not scored:
        debug["reason"] = f"no graph brand lists {graph_cat!r} in best_categories"
        return [], debug

    # Zero-fit floor (CD Pass D, D2). Runs AFTER substitution, which can lift a value cousin's
    # fit above zero by having it stand in for an over-budget on-taste brand — floor it first
    # and we'd cut the very brand substitution just promoted.
    #
    # BACKFILLED to `min_brands`, like every other floor in this pipeline (the engine's
    # constraint / legitimacy / knowledge filters all keep min_results=3). Without it the floor
    # starves thin lanes: the graph carries exactly ONE streetwear knitwear brand, so a strict
    # cut left a single-brand OR-filter, which retrieves almost nothing and then burns a second
    # SerpAPI call on the open-web requery. A precision guard must never empty the slot it is
    # trying to improve. Backfill is ranked by the brand's own distinctiveness, and lands below
    # every on-lane brand anyway (fit is the primary sort key, and theirs is 0).
    # THE FIT FLOOR (board 102, Marcus's option (c)) — UNCONDITIONAL, where this block used to run
    # only under `lane_purity`, which ship has never enabled.
    #
    # THE RULE IT ENFORCES: a wrong-but-vouched item is worse than a right-but-unknown one. That is
    # Marcus's, and it does not stop being true because the user is a man. Until now `fit` was a
    # RANKING quantity only — nothing stopped a brand with no taste relationship to the user from
    # being seated, and the only limiter was six other brands ranking above it. Measured across 53
    # lane x category cells: 20 seated a pool where NOTHING matched, and 15 more seated 46 fit-0
    # brands beside one or two that did. Cotopaxi served a fleece scarf and a tech bucket hat to a
    # prairie-dress persona at fit 0.000, ranked third on tag mass.
    #
    # WHY IT COULD NOT BE SEEN UNTIL THE WOMEN'S SWEEP: the tie-break is lane-INDEPENDENT by
    # construction (that is what makes it safe against re-tagging), so every lane the graph cannot
    # serve falls through to the SAME ordering. Thin lanes do not degrade into slightly-worse feeds;
    # they collapse into one identical feed. Three different women received the same trousers, boot
    # and blazer. Men's lanes have depth, so the same defect there looks like a plausible knit.
    #
    # NO MATCH AT ALL -> NO STEER. `select_brands`' own docstring already says an empty list means
    # "no graph coverage for this category (caller should requery)", and `plan_brand_gate_query`
    # already turns that into the open-web requery. The floor reuses that path rather than adding
    # one. `debug["reason"]` distinguishes it from a category with no graph MAPPING — two different
    # states that both return [], and an instrument that cannot tell them apart is the third one.
    #
    # BACKFILLED to `min_brands`, like every other floor in this pipeline (the engine's constraint /
    # legitimacy / knowledge filters all keep min_results=3). Marcus chose this over strict positives
    # because a one-brand OR-filter retrieves almost nothing and then burns the requery anyway — a
    # precision guard must never empty the slot it is trying to improve.
    # WHAT COUNTS AS "THE LANE SPOKE ABOUT THIS BRAND" IS `fit != 0`, NOT `fit > 0`, and the
    # difference is two ratified rulings the first cut of this floor would have broken:
    #
    #   R3 PASS G / board id 10 — "less is not none". A dial-down DEMOTES rather than removes, and
    #   a tag rejection must never empty a lane. A demoted brand carries NEGATIVE fit: the lane
    #   matched it and then the user turned it down. That is a taste basis, not the absence of one.
    #   Emptying there would restore exactly the hard-drop behaviour Marcus removed — and the
    #   open-web requery it triggers is unconstrained, so it can return the very brand that was
    #   rejected (`rejection_lexicon.brand_display_names` documents that hole).
    #
    #   BOARD 82 — the zero-lane case keeps `distinct`. A user whose taste string resolves to NOTHING
    #   is not a user the graph failed to serve; there is nothing to serve against. Marcus ruled that
    #   most-described beats alphabetical there, and this floor must not quietly reverse it. So the
    #   floor only fires when the lane HAS tokens and none of them reached a brand — "we know what
    #   she asked for and the graph cannot answer it", which is precisely the romantic case.
    positives = [t for t in scored if t[0] > 0]
    demoted = [t for t in scored if t[0] < 0]
    padding = sorted((t for t in scored if t[0] == 0), key=_tie_key)
    if taste and scored and not positives and not demoted:
        debug["reason"] = "fit floor: no brand matched this lane"
        debug["fit_floor"] = {"applied": True, "on_lane": 0, "padded": 0, "pool": len(scored)}
        debug["selected"] = []
        debug["ranked"] = []
        return [], debug
    if positives or demoted:
        # SEATING ORDER IS THE RULING, not just the emptiness test. Positives first; then brands the
        # lane is SILENT about, up to `min_brands`; then demoted brands ONLY if the shelf is still
        # short. A dial-down must never be promoted over a neutral brand — that is what demoting
        # means — but on a shelf too thin to fill any other way it still ships, which is R3 Pass G's
        # "less is not none" and the reason `sweatpants` (a one-brand shelf) does not come back empty.
        seats = list(positives)
        if len(seats) < min_brands:
            seats += padding[: min_brands - len(seats)]
        if len(seats) < min_brands:
            seats += demoted[: min_brands - len(seats)]
        cut = [rec.get("brand") for _f, _d, rec in scored if (_f, _d, rec) not in seats]
        debug["eliminated_by_zero_fit"] = [b for b in cut if b]
        seated_before = min(max_brands, len(scored))
        seated_after = min(max_brands, len(seats))
        debug["fit_floor"] = {
            "applied": seated_after < seated_before,
            "on_lane": len(positives),
            "padded": max(0, len(seats) - len(positives)),
            "dropped": max(0, seated_before - seated_after),
        }
        scored = seats

    # THE TIE IS THE RANKING, so what breaks it had to stop being tag mass (board 82, Marcus).
    #
    # MEASURED: 83-100% of a pool sits on a TIED fit — a single-tag persona like "streetwear" scores
    # every streetwear brand at exactly idf('streetwear'), and even multi-tag lanes tie across most
    # of the shelf. The comment below this block has said so since Pass D. `distinct` (the SUM of a
    # brand's tag IDFs) was therefore the de-facto ranker in ship, and it ranks by BREADTH — how many
    # words the graph happens to say about a brand.
    #
    # That became untenable when the vocabulary went 10 -> 21, because re-tagging pays the breadth
    # bonus to exactly the brands we describe most carefully. Simulated over the 67-brand re-tag:
    # 34 of 35 persona x category selections moved, INCLUDING for personas whose lane contained no
    # new token at all — Dev (lane `streetwear`) moved 7 of 7 with none of his tags and none of his
    # matching brands changed. Editorial effort was silently re-ranking the whole graph.
    #
    # `_tie_key` is INDEPENDENT OF TASTE TAGS, which is the property that fixes it: re-tagging now
    # cannot move a persona whose lane does not contain the new token. Measured after: 0 of 21 on
    # the no-overlap personas.
    #
    # WHY NOT PLAIN SLUG, which was the first ruling: measured, it makes the ALPHABET the selector.
    # Marcus's knitwear steer became abercrombie, acne_studios, aime_leon_dore, alex_mill, ami_paris
    # — five of six chosen for their first letter. Membership is the only lever that reaches the
    # search (see this function's own docstring), so that is not a reordering, it is the steer going
    # alphabetical. Routability carries a real preference — serve the brands the router can actually
    # reach at tier 1 — and slug is the residual that makes it deterministic rather than dict-ordered.
    scored.sort(key=lambda x: _rank_key(x, lane_purity=lane_purity))
    # If taste gave no signal at all (fit==0 everywhere), the ranking is still
    # category-correct — keep the most distinctive brands rather than nothing.
    selected = [str(rec.get("brand", "")) for _fit, _d, rec in scored if rec.get("brand")][:max_brands]
    debug["selected"] = selected
    debug["ranked"] = [
        {"brand": rec.get("brand"), "fit": round(fit, 3), "distinct": round(d, 3), "purity": round(_purity(fit, d), 3)}
        for fit, d, rec in scored[:max_brands]
    ]
    return selected, debug


def _tighten_query(spec: Any) -> str:
    """Open-web requery string: keep the user's words, append the category noun if
    it's missing so the retrieval anchors on the garment (tighten, not broaden)."""
    query = spec.query
    noun = _CATEGORY_NOUN.get(spec.category)
    if noun and noun.lower() not in query.lower():
        return f"{query} {noun}"
    return query


def _safe_graph() -> Any:
    try:
        from services.fashion.brand_graph import get_brand_graph

        return get_brand_graph()
    except Exception as e:  # graph optional; gate degrades to bypass
        logger.warning(f"brand_gate: brand graph unavailable: {e}")
        return None


def plan_brand_gate_query(
    spec: Any,
    *,
    graph: Any = None,
    learned_spend: float | None = None,
    substitute: bool = False,
    lane_purity: bool = False,
    gender: str | None = None,
) -> tuple[str, list[str] | None, dict[str, Any]]:
    """Decide the single search call for the brand_gate engine. Behavior depends on
    the category's gate_mode (steer/floor/none — see brand_graph_schema).

    Returns (query, brands, debug):
      - open intent OR gate_mode=none -> (spec.query, None)     [bypass: identical to raw]
      - gate_mode=floor               -> (spec.query, None)     [no bias; debug.apply_floor]
      - steer + brands found          -> (spec.query, [slugs])  [one brand-biased call]
      - steer + no coverage           -> (tightened query, None)[open-web requery]

    `apply_floor` in debug tells the engine to run the budget/color floor for this
    spec even when the config's constraint_filter is off (that's what `floor` means).
    """
    if spec.intent != "vouched":
        return spec.query, None, {"bypassed": True, "reason": "open intent — gate off", "gate_mode": "n/a"}

    from services.fashion.brand_graph_schema import gate_mode_for

    graph_cat = _CATEGORY_TO_GRAPH.get(spec.category)
    mode = gate_mode_for(graph_cat)
    base = {"category": spec.category, "graph_category": graph_cat, "gate_mode": mode}

    if mode == "none":
        return spec.query, None, {**base, "bypassed": True, "reason": "gate_mode=none"}

    if mode == "floor":
        # No allowlist bias — keep open-web breadth — but flag the budget/color floor.
        return spec.query, None, {**base, "bypassed": False, "requery": False, "apply_floor": True}

    # mode == "steer": select the curated allowlist and bias the single call.
    graph = graph if graph is not None else _safe_graph()
    if graph is None:
        return spec.query, None, {**base, "bypassed": True, "reason": "brand graph unavailable"}

    selected, debug = select_brands(
        spec, graph, learned_spend=learned_spend, substitute=substitute, lane_purity=lane_purity, gender=gender
    )
    debug["gate_mode"] = mode
    if selected:
        debug.update({"bypassed": False, "requery": False})
        return spec.query, selected, debug

    # Category-fit-or-requery: never inject off-category graph brands.
    debug.update({"bypassed": False, "requery": True})
    return _tighten_query(spec), None, debug
