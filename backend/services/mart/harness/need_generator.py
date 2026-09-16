"""Need-generator — turn a user PROFILE into a set of feed Needs (step 3).

The mart-owned LLM step (board #62/#63): consumes the user model coaching produces
(gender, taste, declared preferences, rejections, owned items) and emits the Needs a
curated feed is built from. Each Need carries an ORIGIN (board 2026-06-17):

  gap         — a missing essential they should own.
  affinity    — "you'll like this," aligned to their aesthetic, fills no gap (the
                stylist's "this is so you" — the piece they didn't know they wanted).
  enhancement — levels up or completes what they ALREADY own.

Design principles:
- CONSERVATIVE on gaps (CD): never invent a gap from silence; lean on affinity/
  enhancement, which reason from what's KNOWN (taste + owns).
- AVOID rejections (CD #66): the user's dislikes are a hard filter on what to surface.
- BUDGET is NOT asked of the model (board #66) — the model guessed loosely. It's
  resolved DETERMINISTICALLY per-category by resolve_budget_ceiling: owned-brand
  inference -> authored cold-start band. Faithful to the infer-first design.

The completer is injectable (default routes through model_router's research model),
so tests run offline with a fake — same pattern as brand_graph_research.py.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
from collections.abc import Awaitable, Callable
from functools import lru_cache
from typing import Any

from services.fashion.brand_graph_research import parse_json_array
from services.mart.harness.brand_gate import has_price_band, resolve_budget_ceiling
from services.mart.harness.specs import ProductSpec

logger = logging.getLogger(__name__)

Completer = Callable[[str], Awaitable[str]]

_GEN_TASK = "need_generation"  # claude-sonnet-4-6 via model_router (board #138/#140 sweep)
_ORIGINS = ("gap", "affinity", "enhancement")

# Undertone -> a SOFT tone family the generator leans toward (board #96): warm skin reads
# best in earthy tones, cool in jewel tones, neutral in balanced. This is the "understand
# undertone logic, don't pass raw JSONB" step. Soft preference only — never a hard filter.
_UNDERTONE_TONES: dict[str, str] = {
    "warm": "warm, earthy tones — camel, olive, rust, tobacco, cream, terracotta",
    "cool": "cool, jewel tones — navy, charcoal, emerald, burgundy, slate, crisp white",
    "neutral": "balanced tones that flatter either way — soft white, grey, navy, sage, taupe",
}


def _color_guidance(palette: dict[str, Any] | None, preferred_colors: list[Any] | None = None) -> str:
    """A SOFT color line from TWO distinct axes, or "" when both absent (so a
    signal-less profile's prompt is byte-identical). Per board #96 this shapes the
    Need toward color, NOT a hard query constraint. Per eura-board #42->#43 the two
    axes are kept DISTINCT so the generator can weigh them separately:
      - ANALYSIS  (palette.undertone/best_colors): what FLATTERS him.
      - PREFERENCE (preferred_colors): what he LIKES / reaches for (Pinterest/quiz/
        conversation). Can legitimately diverge from analysis (a cool-season user
        who loves warm rust) — lean hardest where a color is BOTH, don't launder a
        preference as an analysis result."""
    palette = palette if isinstance(palette, dict) else {}
    undertone = str(palette.get("undertone", "")).strip().lower()
    best = [str(c).strip() for c in (palette.get("best_colors") or []) if str(c).strip()]
    pref = [str(c).strip() for c in (preferred_colors or []) if str(c).strip()]
    tones = _UNDERTONE_TONES.get(undertone, "")
    if not tones and not best and not pref:
        return ""
    bits = []
    if tones:
        bits.append(tones)
    if best:
        bits.append(f"his analyzed best colors are {', '.join(best[:8])}")
    if pref:
        bits.append(f"colors he gravitates toward are {', '.join(pref[:8])}")
    return (
        "- COLOR (soft preference — lean here where color is a real choice, e.g. knitwear/"
        "outerwear/shirts; never force it, skip for items where color is incidental): " + "; ".join(bits) + "\n"
    )


def _season_guidance(profile: dict[str, Any]) -> str:
    """A SOFT seasonal lean from the feed's `calendar_season` — the SAME hemisphere+month signal
    coaching's ambient context uses (`agent_tools.get_current_season`), resolved at feed-build time
    in `mart_factory.build_mart` and carried on the profile (never computed here, so this stays a
    pure cache key). "" when absent/unknown so a season-less profile's prompt is byte-identical.
    Lever/pipe only: a prompt hint, not a hard filter or a score."""
    season = profile.get("calendar_season")
    if not isinstance(season, str):
        return ""
    s = season.strip().lower()
    if not s or s == "unknown":
        return ""
    return (
        f"- SEASON (soft — it is currently {s.replace('_', ' ')}): lean toward seasonally-apt pieces "
        f"(fabric weight, layering, coverage) and do NOT surface clearly off-season items (no heavy "
        f"coats in summer, no shorts in deep winter); timeless staples stay fine year-round.\n"
    )


async def _default_completer(prompt: str) -> str:
    # Routes through task_completer so the need_generation task can point at either provider —
    # the OpenAI-only get_client path can't reach Anthropic. Provider-agnostic; the injectable
    # `completer` seam (used in tests) sits in front of this.
    #
    # 3000, NOT 2000, since the route moved to gpt-5.6-terra. On a reasoning model the ceiling is
    # `max_completion_tokens` and REASONING TOKENS COUNT AGAINST IT — a measured MEDIAN 21% of
    # completion on a comparable stage, 46% on the worst case (model_router.reasoning_tokens_from).
    # At 2000 that leaves the JSON ~1080 tokens on a bad draw. THIS FAILS SILENTLY AND THAT IS THE
    # POINT OF THE HEADROOM: `_parse_needs_payload` cannot parse truncated JSON, `generate_needs`
    # is documented to return [] rather than raise, and an empty need list reads downstream as a
    # thin feed, not as a broken call. A ceiling is not billed — only emitted tokens are — so the
    # extra 1000 costs nothing on any route and buys the reasoning budget its own room.
    from services.llm.task_completer import complete

    return await complete(_GEN_TASK, prompt, max_tokens=3000, temperature=0.5)


def _safe_graph() -> Any:
    try:
        from services.fashion.brand_graph import get_brand_graph

        return get_brand_graph()
    except Exception as e:  # offline / no data -> cold-start bands still apply
        logger.warning(f"need_generator: brand graph unavailable ({e}); budget falls to cold-start bands")
        return None


# --------------------------------------------------------------------------- #
# Cold-tier origin policy (CD Pass B, 2026-07-09)                              #
# --------------------------------------------------------------------------- #
# Below COLD_ITEM_THRESHOLD logged owned items the closet is too thin for a "gap"
# (absence) claim to be honest — not-mentioned != missing. So at cold tier we KEEP the
# category-diversity behavior gaps drive but relabel gap -> affinity (drop the absence
# assertion), and restrict enhancement to categories the user actually owns. The diversity
# spread and warm-tier behavior are untouched. Interim item-count proxy for closet
# coverage; a per-category coverage signal is the eventual refinement (CD: global for now).
COLD_ITEM_THRESHOLD = 8  # < this many logged owns -> cold (conservative end of CD's 8-10)

# Which owned garment words count as "owning" each feed category — the enhancement gate.
# Matched WORD-level (not substring) against the user's owns lines, so enhancement fires at
# cold tier ONLY for a category actually in the logged closet. Word-level matters: a substring
# check leaks the WRONG way ('bag' in "baggy", 'short' in "short-sleeve") — marking a category
# owned when it isn't, the opposite of the conservatism CD asked for. Terms are singular base
# forms; `_owned_words` folds plurals so 'boot' hits "boots".
_CATEGORY_TERMS: dict[str, tuple[str, ...]] = {
    "tees": ("tee", "t-shirt", "tshirt"),
    "knitwear": ("knit", "sweater", "cardigan", "jumper", "turtleneck"),
    "shirts": ("shirt", "oxford", "flannel", "overshirt", "henley", "polo"),
    "sweatshirts": ("sweatshirt", "hoodie", "crewneck"),
    "denim": ("denim", "jean"),
    "trousers": ("trouser", "slack"),
    "chinos": ("chino",),
    "sweatpants": ("sweatpant", "jogger", "trackpant"),
    "shorts": ("short", "jort"),
    "outerwear": ("outerwear", "jacket", "coat", "blazer", "parka", "trench", "overcoat"),
    "sneakers": ("sneaker", "trainer"),
    "boots": ("boot",),
    # R5 PASS C §23 — belts / scarves / hats are FIRST-CLASS categories now, on the same argument
    # (and by the same author's precedent) as watches and jewelry below.
    #
    # THE REASON IS RETRIEVAL, not taxonomy hygiene. `NEED_TAXONOMY` already carries belts (aa-2-6),
    # scarves (aa-2-26) and hats/caps (aa-2-17) — mapped, and never once used, because the need
    # generator only ever emitted the umbrella. `accessories` is deliberately UNMAPPED (it is a wide
    # category over a narrow query and failed 3 of 3 measured feed runs), so every accessory need
    # took `tier2_skipped_unmapped` and never reached tier 2 at all. Measured on Richard: that
    # counter fired 1-4 times on every one of six drops and was his ONLY tier-2 blocker.
    #
    # So this retires the blocker without touching `taxonomy.py`: the mappings were already there,
    # waiting for a generator that names the garment.
    "belts": ("belt",),
    "scarves": ("scarf",),
    "hats": ("hat", "cap", "beanie"),
    # Board 90 — the two garments the vocabulary could not name. LAST in the dict on purpose:
    # `_widen_categories` walks this mapping in order and takes the first FREE category, so
    # position is preference, and these must never be the widening's first reach for a men's drop.
    # See the gender guard there — order is the mitigation, the guard is the fix.
    "dresses": ("dress", "midi dress", "maxi dress", "slip dress"),
    "skirts": ("skirt", "midi skirt", "mini skirt"),
    # `accessories` REMAINS, and not vestigially: `_coerce_need` folds every off-pool category into
    # it, so it is the landing place for a category the model invents. It keeps the accessory nouns
    # that have no first-class home and no taxonomy node of their own.
    "accessories": (
        "bag",
        "sunglasses",
        "glove",
        "tie",
        "sock",
    ),
    # CD Pass C: watches / jewelry are FIRST-CLASS categories, not accessories — they get their
    # own budget band and cap slot. `watch`/`chain` moved OUT of the accessories tuple above, so
    # an owned watch no longer marks bags+belts as owned for the enhancement gate.
    # "watches" (plural) is NOT redundant: `_words` folds a trailing 's' ("boots"->"boot"), which
    # turns "watches" into "watche" and never matches "watch". Every other category's terms are
    # plain -s plurals, so this has never bitten.
    "watches": ("watch", "watches"),
    "jewelry": ("ring", "bracelet", "necklace", "chain", "pendant", "earring"),
}

# The default garment categories the generator may propose, shared by every gender. Rendered
# into the prompt by `_category_pool` (which adds the gender-conditional pieces) and enforced
# in `_coerce_need`, so an off-pool category can never reach a table that has no entry for it.
_BASE_CATEGORIES: tuple[str, ...] = (
    "outerwear",
    "knitwear",
    "shirts",
    "denim",
    "trousers",
    "chinos",
    "sneakers",
    "boots",
    "tees",
    "sweatshirts",
    # R5 Pass C §23: the three that replaced the `accessories` umbrella. `accessories` is NOT in the
    # offered pool any more — it stays reachable only as `_coerce_need`'s fallback, which is what
    # keeps an invented category from landing somewhere with no price band.
    "belts",
    "scarves",
    "hats",
    "shorts",
    "sweatpants",
)

# Men's fine jewelry is SIGNAL-GATED (CD Pass C): it enters the pool only when the user has it,
# reacted toward it, or said he likes it. Watches are unconditional for men; women get jewelry
# by default. Matched word-level, same basis as the enhancement gate.
_JEWELRY_SIGNAL_TERMS: tuple[str, ...] = (
    "ring",
    "bracelet",
    "necklace",
    "chain",
    "pendant",
    "earring",
    "jewelry",
    "signet",
)

_GENDER_POSSESSIVE: dict[str, str] = {"men": "Men's", "women": "Women's"}

# Categories whose absence from the pool is a POLICY decision — the gender split and the men's
# fine-jewelry signal gate. The model must not slip past that gate by naming one directly, so
# these coerce even though they carry a price band. Every OTHER off-pool category is only a
# hazard when it has no band (see `_coerce_need`).
_POLICY_GATED_CATEGORIES: frozenset[str] = frozenset({"watches", "jewelry"})

_OWNS_WORD_RE = re.compile(r"[a-z][a-z-]*")


def _logged_item_count(profile: dict[str, Any]) -> int:
    """How many owned items are logged. Prefers the authoritative ACTIVE-row count from the
    projection (`_projection.owns_rows`); falls back to the composed owns-line count for
    profiles built without it (persona / eval / offline)."""
    proj = profile.get("_projection")
    if isinstance(proj, dict) and isinstance(proj.get("owns_rows"), int):
        return proj["owns_rows"]
    return len(profile.get("owns", []) or [])


def _is_cold(profile: dict[str, Any]) -> bool:
    """Cold = the closet is too thin to assert absence. Drives the gap->affinity relabel and
    the enhancement gate; warm tier (>= threshold) keeps gaps honest and is left untouched."""
    return _logged_item_count(profile) < COLD_ITEM_THRESHOLD


def _words(texts: Any) -> set[str]:
    """Word set from free-text lines (internal hyphens kept, so 't-shirt' / 'short-sleeve' stay
    single tokens), plus a crude singular for each plural. Gates match category terms against
    WORDS, so 'bag' hits "bag"/"bags" but never "baggy", and 'short' never leaks from
    "short-sleeve" — the conservative direction the gates exist to enforce."""
    blob = " ".join(str(t) for t in (texts or [])).lower()
    words: set[str] = set()
    for w in _OWNS_WORD_RE.findall(blob):
        words.add(w)
        if len(w) > 3 and w.endswith("s"):
            words.add(w[:-1])  # crude plural -> singular ('boots' -> 'boot')
    return words


def _owned_words(profile: dict[str, Any]) -> set[str]:
    """Words from the OWNS lines only — the basis for Pass B's enhancement gate."""
    return _words(profile.get("owns"))


def _gender_of(profile: dict[str, Any]) -> str:
    """The engine's "men"/"women" convention, men-first when absent/unknown — so a profile
    carrying 'male' still selects the right pool and reaches the engine's gender filter."""
    from services.mart.garment_vocab import normalize_gender

    return normalize_gender(profile.get("gender")) or "men"


def _has_jewelry_signal(profile: dict[str, Any]) -> bool:
    """CD Pass C: does the user give ANY positive jewelry signal? OR across what he OWNS, what
    he's pulled TOWARD, and what he's STATED — one signal is enough. Gates men's fine jewelry
    into the category pool; never inferred from silence."""
    signals = profile.get("mart_signals") or {}
    seen = _words([*(profile.get("owns") or []), *(profile.get("preferences") or []), *(signals.get("toward") or [])])
    return any(t in seen for t in _JEWELRY_SIGNAL_TERMS)


def _category_pool(profile: dict[str, Any]) -> list[str]:
    """The categories the generator may propose, gender-aware (CD Pass C). Men get watches by
    default and fine jewelry only on signal; women get jewelry and the two garments only they
    wear. Pure given `profile`, so `build_generation_prompt` stays a valid cache key.

    BOARD 98 — THE SIXTH VOCABULARY. `dresses` and `skirts` landed in `_CATEGORY_TERMS`,
    `CANONICAL_CATEGORIES`, `_CATEGORY_TO_GRAPH` and `taxonomy.py` at bd513d80, and every one of
    those describes what the system UNDERSTANDS. This list is what the generator may ASK FOR, and
    it is a different list — so the category was legible everywhere downstream and unrequestable at
    the source. Measured: across four women's drops the generator never once emitted `dresses`, two
    of the personas had the word in their own taste string, and all four authored dress houses
    served nothing. Valid, present, never reached — the same shape as the GID-less rows.

    I enumerated five places this had to exist at board 91 and verified all five. There were six.
    The three other `_CATEGORY_TERMS` entries missing here (`accessories`, `watches`, `jewelry`) are
    deliberate — they arrive by other routes — which is exactly why the gap did not look like one.

    GENDER-AWARE IS ALSO THE HAZARD FIX. The widening guard added with the category (board 90) kept
    a men's drop from being widened into a dress; putting the pool restriction HERE stops a men's
    dress need from being generated in the first place. The guard stays as defence in depth, per
    Marcus — two barriers, and the outer one no longer has to be the only one."""
    pool = list(_BASE_CATEGORIES)
    if _gender_of(profile) == "women":
        pool.extend(("dresses", "skirts", "jewelry"))
        return pool
    pool.append("watches")
    if _has_jewelry_signal(profile):
        pool.append("jewelry")
    return pool


def _category_is_owned(category: str, owned_words: set[str]) -> bool:
    """True when the logged closet contains an item of `category`, so an enhancement for it is
    honest at cold tier. Word-level membership over a small per-category term set; an unmatched
    category simply demotes enhancement to affinity — the safe direction."""
    return any(t in owned_words for t in _CATEGORY_TERMS.get(category, (category,)))


def _apply_cold_origin_policy(needs: list[ProductSpec], profile: dict[str, Any]) -> None:
    """Mutate `needs` in place per the cold-tier origin policy (CD Pass B). Below the coverage
    threshold: relabel every `gap` -> `affinity` (keep the diversity item, drop the absence
    claim), and demote any `enhancement` whose category isn't in the logged closet -> `affinity`.
    No-op at warm tier. Category / query / budget are never touched, so the diversity spread and
    the feed's per-category cap are unaffected — only the origin label changes."""
    if not _is_cold(profile):
        return
    owned = _owned_words(profile)
    for nd in needs:
        # gap -> always demoted (drop the absence claim); enhancement -> demoted unless its
        # category is actually owned. Both collapse to affinity, the honest cold-tier label.
        if nd.origin == "gap" or (nd.origin == "enhancement" and not _category_is_owned(nd.category, owned)):
            nd.origin = "affinity"


def _owned_brands_from_owns(owns: list[str], graph: Any) -> list[str]:
    """Pull graph-known brand names out of free-text owns ('my APC denim' -> 'A.P.C.')
    so the per-category budget inference can fire. Brandless items ('white tee') match
    nothing -> the cold-start band applies, which is the realistic week-1 case."""
    if graph is None:
        return []
    brands = getattr(graph, "brands", {})
    found: list[str] = []
    for phrase in owns or []:
        pl = str(phrase).lower()
        for slug, rec in brands.items():
            names = [rec.get("full_name") or "", *(rec.get("aliases") or [])]
            if any(n and n.lower() in pl for n in names):
                found.append(rec.get("full_name") or slug)
                break
    return found


# L1/L2 narrowing (board #224, CD #223/#225). Once the user has SHAPED a direction, the feed
# should DEEPEN that lane instead of re-rolling a fresh diverse set each cycle (the thrash the
# #2 taste-alignment metric quantified: lane collapses + the away leaks back by wk4).
_NARROW_AT = 2  # >=2 style-resolving signals (toward+away) -> narrow; >=3 -> full
_FULL_AT = 3
_EXPLORATORY_MIX = "and you MUST include a MIX, not only gaps:"


# R3 Pass G (Option C, CD board id 5) — the four classes a `toward` term lands in.
#
# The test used to be binary: `_parse_taste(term)`, or dropped. That `dropped` branch swallowed three
# different situations, and the one that mattered was invisible. Measured over the Phase 1 corpus,
# 84.1% of toward-direction terms resolved to no graph tag — and on the recovered ledger the two that
# failed were the pivot itself. Marcus said "less rugged workwear, I want more tailored and refined
# pieces now"; `tailored` and `refined` both resolved to nothing, leaving ONE surviving signal, below
# `_NARROW_AT` — so the pivot emitted no FEED FOCUS line at all and the generator re-rolled a diverse
# spread. His away half resolved fine, which is why the failure read as "the feed ignored him" rather
# than as a vocabulary miss.
#
# THE FIX IS NOT "STOP FILTERING". A colour term and a brand term also fail `_parse_taste`, and both
# already have a channel of their own; counting them here would re-merge axes that are separated on
# purpose.
#
#   tag         'old-money'       -> COUNTS (unchanged). Resolves to graph taste directions.
#   color       'earth tones'     -> does not count. CD #223's orthogonal axis; `effective_profile`
#                                    routes it to `color_prefs`, which reaches `_color_guidance`.
#   brand       'Rogue Territory' -> does not count. `mart._score_targets` writes it as a brand score.
#                                    A brand is not a lane.
#   unresolved  'tailored'        -> COUNTS. THIS IS THE FIX — it resolves to nothing anywhere, so
#                                    until now it reached no channel at all and was dropped in silence.
#
# Precedence is tag -> color -> brand -> unresolved. Style-first mirrors `effective_profile`'s existing
# split (`not _parse_taste(term) and is_color_term(term)`); brand-before-unresolved mirrors
# `_score_targets`, which checks `brand_slug` first because the two vocabularies overlap.
STYLE_CLASSES: frozenset[str] = frozenset({"tag", "unresolved"})


# R5 PASS C §22b — WHERE AN UNRESOLVED TOWARD TERM GOES.
#
# Pass G's fix above was right to stop dropping unresolved terms in silence. What it did with them
# was to hand their RAW STRING to `lane_terms`, which put it in the FEED FOCUS line — a sentence
# that instructs the model to propose only things living INSIDE that lane. Measured, Richard, four
# unresolved terms, all four raw:
#
#   "he keeps pulling toward Japanese raw denim, men's running shoes, running shoes, scarves.
#    Tightly DEEPEN that lane — propose variations that live INSIDE [the same four]"
#
# The generator obeyed exactly: denim, denim, sneakers, sneakers, accessories, accessories,
# accessories. Seven slots on three garment families, the caps cut the duplicates, and the feed
# shipped 4 of 8 — with every need covered and 3-9 candidates each. Problem 7's headline case is a
# prompt-content bug. The same channel also put the token `Japanese` into all seven queries,
# including "Japanese raw denim belt vegetable tanned leather", which is P5-RETRIEVAL's damage.
#
# So a lane is for LANES. A term naming a garment belongs in that garment's slot, and a term naming
# a material belongs in the query of the slots that material plausibly applies to. A term naming
# neither reaches nothing at all — CD board id 5, Ruling 3 amendment 1: an unresolved term either
# routes to a named slot or contributes nothing, no third path. Pass B's four-bucket reply already
# tells the user we cannot steer on it; the FEED FOCUS line steering on it anyway is the same
# dishonesty one layer down.
#
# SYMMETRY IS THE ARGUMENT. The AWAY half has always done this: `_style_directions` filters away
# terms through `_parse_taste`, so an away term that resolves to no lane never reaches the "KEEP
# DIALING DOWN" line. The toward half was the only side that leaked.
ROUTE_SLOT = "slot"  # names a garment/category -> that category's slot
ROUTE_MODIFIER = "modifier"  # names a material/craft -> query text on a bounded set of slots
ROUTE_NONE = "none"  # names neither -> contributes nothing


# Material and craft words -> the need categories they plausibly apply to.
#
# BOUNDED ON PURPOSE, and the bound is the whole point: "linen" reaching shirts/knitwear/trousers is
# a steer; "linen" reaching all seven slots is the smear this replaces. Marcus's own example is the
# acceptance case — "what good brands are there for linen" should work without authoring a linen
# alias, and without putting linen in his boot query.
#
# Kept in code beside `_CATEGORY_TERMS` rather than in the curated data set, matching where
# `MATERIAL_MODIFIERS` and `NEED_TAXONOMY` already live: this is a retrieval routing table, not a
# taste judgement about a brand.
_MATERIAL_ROUTES: dict[str, tuple[str, ...]] = {
    "linen": ("shirts", "trousers", "knitwear"),
    "cotton": ("tees", "shirts", "sweatshirts"),
    "pique": ("tees", "shirts"),
    "terry": ("sweatshirts", "tees"),
    "chambray": ("shirts",),
    "flannel": ("shirts",),
    "seersucker": ("shirts", "trousers"),
    "twill": ("trousers", "chinos", "shirts"),
    "gabardine": ("trousers", "outerwear"),
    "corduroy": ("trousers", "shirts"),
    "wool": ("knitwear", "outerwear", "trousers"),
    "merino": ("knitwear",),
    "cashmere": ("knitwear",),
    "silk": ("shirts", "accessories"),
    "knit": ("knitwear",),
    "cable-knit": ("knitwear",),
    "ribbed": ("knitwear", "tees"),
    "brushed": ("knitwear", "shirts"),
    "quilted": ("outerwear",),
    "waxed": ("outerwear",),
    "canvas": ("outerwear",),
    "leather": ("outerwear", "boots", "accessories"),
    "suede": ("boots", "outerwear"),
    # Craft words. Not materials, and not in `MATERIAL_MODIFIERS` — but they are the exact class
    # P5-RETRIEVAL is about ("Japanese raw denim today, goodyear welted the day after"), and they
    # route by the same rule for the same reason.
    "selvedge": ("denim",),
    "selvage": ("denim",),
    "sanforized": ("denim",),
    "unsanforized": ("denim",),
    "goodyear": ("boots",),
    "welted": ("boots",),
    "blake": ("boots",),
    "cordovan": ("boots",),
}


@lru_cache(maxsize=1)
def _category_index() -> dict[str, str]:
    """Word -> need category, DERIVED from `_CATEGORY_TERMS` rather than authored.

    Derived is load-bearing, not tidiness: step 23 splits the umbrella `accessories` category into
    `belts` / `scarves` / `hats`, and a hardcoded map would keep routing "scarves" to a category
    that no longer exists. Deriving means the split self-heals and the two steps have no ordering
    dependency at all.

    Each category contributes its own name and every one of its `_CATEGORY_TERMS` words, both as
    written and singularised by `_words`' rule, so "boots" and "boot" both land on `boots`.
    """
    idx: dict[str, str] = {}
    for category, terms in _CATEGORY_TERMS.items():
        for word in (category, *terms):
            for form in {word, _singular(word), _plural(word)}:
                if form:
                    idx.setdefault(form, category)
    return idx


def _singular(word: str) -> str:
    """`_words`' own crude rule, so the index and the query agree on what a singular is."""
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def _plural(word: str) -> str:
    """The plural the USER is likely to type, indexed alongside the authored singular.

    Needed because `_words` singularises by stripping one trailing `s`, which turns "scarves" into
    "scarve" and never meets the authored "scarf". Measured: without this, a request for scarves
    routes nowhere — and scarves is one of the two asks that demonstrably WORKED on the observed
    run, so it would have been a regression introduced by the fix for a different one.

    Deliberately three rules and no more. This is a lookup key generator, not a pluraliser, and an
    over-clever one starts colliding words with no way to see it happen.
    """
    if word.endswith("f"):
        return f"{word[:-1]}ves"  # scarf -> scarves
    if word.endswith("y") and word[-2:-1] not in "aeiou":
        return f"{word[:-1]}ies"  # (none today; here so the rule is complete)
    return word if word.endswith("s") else f"{word}s"


def route_toward_term(term: str) -> dict[str, Any]:
    """An unresolved toward term -> where it is allowed to steer.

    Returns `{"kind": slot|modifier|none, "categories": [...]}`.

    Three resolvers, in precedence order, and the order matters: "Japanese raw denim" names BOTH a
    craft word and a category, and the category is the more specific answer — it puts the whole
    phrase in the denim slot's query rather than sprinkling `raw` across three others.

      1. a category word anywhere in the term            -> SLOT
      2. `canonical_garment` on the whole term           -> SLOT (catches "running shoes" -> shoe,
                                                            whose family word is in no category tuple)
      3. a material or craft word                        -> MODIFIER on a bounded category set
      4. neither                                         -> NONE
    """
    from services.mart.garment_vocab import canonical_garment

    words = _words([term])
    idx = _category_index()
    hits = [idx[w] for w in sorted(words) if w in idx]
    if hits:
        return {"kind": ROUTE_SLOT, "categories": list(dict.fromkeys(hits))}
    family = canonical_garment(term)
    if family and family in idx:
        return {"kind": ROUTE_SLOT, "categories": [idx[family]]}
    if family and (bridged := _FAMILY_TO_CATEGORY.get(family)):
        return {"kind": ROUTE_SLOT, "categories": [bridged]}
    cats: list[str] = []
    for w in sorted(words):
        for c in _MATERIAL_ROUTES.get(w, ()):
            if c not in cats:
                cats.append(c)
    if cats:
        return {"kind": ROUTE_MODIFIER, "categories": cats}
    return {"kind": ROUTE_NONE, "categories": []}


# The residue the derivation cannot reach: garment FAMILIES that no `_CATEGORY_TERMS` word produces.
# Measured against the full category vocabulary — `shoe` is the only one, because "running shoes"
# keys to the family `shoe` while the sneakers category is authored as sneaker/trainer. Deliberately
# NOT fixed by adding "shoe" to `_CATEGORY_TERMS`: that tuple drives the enhancement OWNERSHIP gate,
# which its own comment warns leaks the wrong way when widened.
_FAMILY_TO_CATEGORY: dict[str, str] = {"shoe": "sneakers"}


def classify_directions(mart_signals: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Every `toward` term -> how it resolved, and whether it counts as a style-lane signal.

    PURE — no logging, no I/O, deterministic. `build_generation_prompt` is documented AND tested as a
    cache key (`test_narrowing_prompt_is_pure`), and it calls this transitively, so the side effects
    that belong to this classification (the WARNING, the trace row) live in `generate_needs` instead,
    which runs it once per feed build.

    Deduped and stripped on the way in. Ledger-sourced terms already are, via `mart._clean_term`; a
    hand-authored harness profile is not, and a term differing only in whitespace must not count twice.
    """
    from services.fashion.brand_graph import brand_slug
    from services.fashion.color_vocab import is_color_term
    from services.mart.harness.brand_gate import _parse_taste

    out: dict[str, dict[str, Any]] = {}
    for raw in mart_signals.get("toward") or []:
        term = str(raw).strip()
        if not term or term in out:
            continue
        tags = sorted(_parse_taste(term))
        slug = ""
        if tags:
            cls = "tag"
        elif is_color_term(term):
            cls = "color"
        elif slug := brand_slug(term):
            cls = "brand"
        else:
            cls = "unresolved"
        # R5 Pass C §22b. An unresolved term counts ONLY if it routes somewhere. Left counting while
        # contributing nothing it would be pure harm: it still pushes the signal count past
        # `_NARROW_AT`, so the feed narrows on a term that supplies no direction to narrow toward.
        # Narrowing pressure with no steer is strictly worse than not counting it at all.
        route = route_toward_term(term) if cls == "unresolved" else {"kind": ROUTE_NONE, "categories": []}
        counted = cls == "tag" or (cls == "unresolved" and route["kind"] != ROUTE_NONE)
        out[term] = {
            "class": cls,
            "tags": tags,
            "brand_slug": slug,
            "counted": counted,
            "route": route["kind"],
            "route_categories": list(route["categories"]),
        }
    return out


def _style_directions(mart_signals: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Style-LANE toward / away terms — what `_focus_directive` counts and names.

    TOWARD (R3 Pass G): every term whose class is in `STYLE_CLASSES` — a graph tag, or a term that
    resolves to nothing at all. See `classify_directions` above for why colour and brand stay out.

    AWAY: unchanged, still `_parse_taste`-filtered. The asymmetry is deliberate and CD-scoped. Pass G
    measured the away half of the Phase 1 corpus resolving completely (3 of 3 on the recovered ledger,
    against 2 of 5 toward terms failing), so there is no measured failure on this side — and widening a
    mechanism that works, on no evidence, is how a fix becomes a regression.

    DIVERGENCE, DELIBERATE: `mart_sim._style_terms` keeps the old tag-only rule, because the lane
    GAUGES measure alignment to a graph lane and a lane with no tag cannot be scored against. So a
    Pass G-era drop reports `nonstyle_toward: ["tailored", "refined"]` for terms that DID steer it.
    That is by design, not a miss — see EURA_MART_R3_VALIDATION_PROTOCOL.md §2. Do not collapse the two.
    """
    from services.mart.harness.brand_gate import _parse_taste

    toward = [t for t, res in classify_directions(mart_signals).items() if res["counted"]]
    away = [t for t in (mart_signals.get("away") or []) if _parse_taste(str(t))]
    return toward, away


# R3 Pass G. The lane string now carries UNVALIDATED user language — that is Option C's accepted cost —
# so it is bounded HERE rather than trusted to have been bounded upstream. `mart._clean_term` does bound
# a term at `TERM_MAX_LEN` on its way into the ledger, but it only runs inside `Mart._bump`, and
# `build_generation_prompt` reads `profile["mart_signals"]`: a hand-authored profile dict (the harness,
# `scripts/mart_variance_probe.py`, a direct `build_blended_feed` call) never passes through it. That is
# the near-miss the design log already records — "two writers bypass `_clean_term` entirely". An
# unbounded list of unbounded strings interpolated into a prompt is a different failure from an
# unhelpful one, so both lists are bounded, not just the new one.
#
# `_LANE_MAX_CHARS` duplicates `mart.TERM_MAX_LEN` rather than importing it, so this module keeps its
# small import graph; the two are held together by a pin test instead. Same treatment, and the same
# reason, as `engine._SCORE_DROP_AT` vs `mart.SCORE_DROP_AT`.
_LANE_MAX_TERMS = 4
_LANE_MAX_CHARS = 80


def lane_terms(toward: list[str]) -> list[str]:
    """What the FEED FOCUS line NAMES the lane with: the RESOLVED TAGS a term maps to, falling back
    to the raw string only for a term that resolves to nothing.

    WHY (R4 Pass C, C2). `_focus_directive` used to name the lane with the user's own words for every
    counted term, resolved or not — R3 Pass G's Option C, whose own comment called it "UNVALIDATED
    user language ... Option C's accepted cost". That gave one term two channels: "more Japanese
    streetwear influence" resolved to {streetwear} for the gate AND put the token `Japanese` into the
    generation prompt six times, where the model wrote it into a query and retrieval title-matched
    it. Both channels ran, and only one was intended.

    MEASURED, not argued. Dev, same nudge, both arms:

        raw strings     7/7, including "Hakama Mens Modern Japanese Wide Leg Streetwear Trousers"
                        (techwear storm) and "Japanese Wide Leg Pants" (shadxw) — unknown-merchant
                        title-token matches, the Tokyocanvas class exactly
        resolved tags   5/7, without them

    The concern that killed the first version of this change was that the raw string might be
    load-bearing — that `streetwear` alone would not retrieve Okayama selvedge. It is not: BAPE came
    through on BOTH arms via the semantic path, and the round's best Japanese pulls (3sixteen,
    Anonymousism, Neighborhood, Good On) are all graph brands carrying streetwear tags, so the tag
    path reaches them. The raw string was adding junk, not reach. The 5/7 shortfall is pool depth
    (Problem 9), which tier 2 addresses — not something to fix by polluting the query.

    R5 PASS C §22b — THE RAW-STRING FALLBACK IS GONE. It used to read "an unresolved term still
    contributes its raw string, because there is nothing else it could contribute", and that was
    true when this was the only channel. It no longer is: `route_toward_term` gives a garment term a
    slot and a material term a bounded set of slots, so there IS somewhere else, and it is a place
    where the term is a request rather than a lane.

    Measured cost of the old fallback: Richard's four unresolved terms rendered as "he keeps pulling
    toward Japanese raw denim, men's running shoes, running shoes, scarves" over a sentence
    instructing the model to propose only things living inside them. Seven slots collapsed onto
    three garment families and the feed shipped 4 of 8 — with every need covered. This is the line
    that did it, and R4 Pass C's C2 change had already found the same defect one door over ("that
    gave one term two channels ... both channels ran, and only one was intended").

    A lane is now exactly what the name says: the resolved graph tags, and nothing else.

    Order-stable and deduped: the lane string truncates at `_LANE_MAX_TERMS`, so a term's position
    decides whether it survives at all.
    """
    from services.mart.harness.brand_gate import _parse_taste

    out: list[str] = []
    for term in toward:
        for t in sorted(_parse_taste(term)):
            if t not in out:
                out.append(t)
    return out


def requested_slots(toward: list[str]) -> dict[str, list[str]]:
    """Category -> the user's own words for what he asked for in that slot.

    The other half of §22b: what `lane_terms` stopped carrying does not vanish, it changes channel.
    A term that routes lands here, against the category it named, and `_focus_directive` renders it
    as a per-slot request instead of as a whole-feed lane.

    This is also the whole of P5-RETRIEVAL. The material term still reaches the search query — it
    always did — but it reaches ONE query instead of seven. "Japanese raw denim" lands on the denim
    slot; the belt query goes back to being about belts.
    """
    out: dict[str, list[str]] = {}
    for term in toward:
        route = route_toward_term(term)
        if route["kind"] == ROUTE_NONE:
            continue
        for category in route["categories"]:
            bucket = out.setdefault(category, [])
            if term not in bucket:
                bucket.append(term)
    return out


def _bounded(terms: list[str], *, cap: int | None = _LANE_MAX_TERMS) -> str:
    """Render a term list for the prompt: at most `cap` entries, each at most `_LANE_MAX_CHARS`.

    `cap=None` renders every entry. The toward caller bounds its INPUT to `_LANE_MAX_TERMS` signals
    and then passes `cap=None`, because one signal can resolve to TWO tags and truncating the output
    drops a lane the user actually asked for. The away list still takes the default.
    """
    out = terms if cap is None else terms[:cap]
    return ", ".join(t[:_LANE_MAX_CHARS] for t in out)


def _footwear_directive(profile: dict[str, Any]) -> str:
    """Gate 2c, third attempt — ASK FOR FOOTWEAR, because nothing else can produce it.

    Half the live drops shipped with nothing on the feet: 36 of 72, unchanged by the bottom cap
    and unchanged again by the blend-level swap I added after it. The swap was built at the
    wrong layer and its own telemetry said so — it took the "will not invent a shoe" branch on
    every drop, correctly, because arthur's candidate pool contained no footwear AT ALL. His
    categories were outerwear, denim, shirts, belts, watches, knitwear, tees.

    `boots` and `sneakers` have always been in `_category_pool`. The generator simply never
    chose them. So this is not a filtering problem or an assembly problem and could never have
    been fixed at either — it is a REQUEST problem, one layer earlier than I looked twice.

    UNCONDITIONAL, alongside the bottom cap (CD, board id 15): the cap is a ceiling on
    bottoms, this is a floor under footwear, and a drop needs both to read as an outfit.
    """
    return (
        "- FOOTWEAR: include exactly one footwear need (boots or sneakers) unless the user has "
        "explicitly said they do not want shoes. A drop with nothing on the feet is not an "
        "outfit, and half of them shipped that way.\n"
    )


def _lineage_directive(profile: dict[str, Any]) -> str:
    """Gate 3b — put the compiled LINEAGE and MATERIAL into the queries themselves.

    THE MEASURED REASON THIS EXISTS. The compiler produced arthur's contract correctly —
    lineage "British countryside", material tweed and waxed cotton — and his feed got LESS
    British: 5 of 12 drops carrying a lineage token at baseline, 3 of 12 with every flag on.
    The contract reached `mart_signals` and `mart_signals` never reached query construction, so
    the compiler steered nothing. A lineage in the contract without a lineage in the query is a
    no-op, and arthur is the cleanest proof of it in the roster.

    WHY HERE AND NOT IN `plan_brand_gate_query`. That function returns `spec.query` unchanged on
    every branch — its only lever is which brands go in the OR-filter, and a brand allowlist
    cannot express "British". The query text is written HERE, by the generator, so this is the
    only place a lineage can enter it.

    A DIRECTIVE, NOT A PREFIX. Stapling "British countryside" onto every query would produce
    "British countryside heavyweight cotton tee", which retrieves worse than either half. The
    generator is told to write queries a person from that lineage would search, which is what
    it is good at.
    """
    import utils.config as _lc

    if not getattr(_lc, "EURA_MART_INTENT_COMPILER", False):
        return ""
    contract = profile.get("intent_contract") or {}
    lineage = str(contract.get("lineage") or "").strip()
    material = [str(m) for m in (contract.get("material") or []) if m]
    if not lineage and not material:
        return ""
    bits = []
    if lineage:
        bits.append(
            f"- LINEAGE: this wardrobe is {lineage}. Write queries a {lineage} shopper would "
            f"actually type. The regional character is the POINT, not a flavour word — a query "
            f"that would return the same results for any other lineage has lost it."
        )
    if material:
        bits.append(
            f"- FABRICS they named: {', '.join(material)}. Use them in queries where the "
            f"category can carry them; never force one onto a category that cannot."
        )
    return "\n".join(bits) + "\n"


def _focus_directive(profile: dict[str, Any]) -> tuple[str, str]:
    """Returns (focus_line, mix_lead). Once >=2 style-lane signals are established, DEEPEN
    the lane + HOLD the away every cycle (CD #225: re-state the away so it can't get buried as
    the ledger grows). With no `mart_signals` / <2 signals -> ('', the original mix line) so a
    cold / persona / eval profile's prompt is BYTE-IDENTICAL — the frozen A/B baseline and every
    non-Mart caller are untouched.

    The COUNT is over the full lists; only the RENDER is bounded (see `_bounded`). A user with six
    signals is at full intensity whether or not all six fit in the sentence."""
    toward, away = _style_directions(profile.get("mart_signals") or {})
    if len(toward) + len(away) < _NARROW_AT:
        return "", _EXPLORATORY_MIX
    # The cap applies to the user's SIGNALS, not to the tags they expand into (R4 Pass C, C2).
    # `_LANE_MAX_TERMS` exists to bound prompt length, and it was written when a lane entry was a raw
    # user phrase of up to `_LANE_MAX_CHARS`. Resolved tags are single words from a ten-item
    # vocabulary, and one signal can expand to two of them — so capping the OUTPUT silently dropped a
    # lane the raw render would have kept. Measured: four toward terms resolve to five tags, and
    # `outdoor` fell off the end. Capping the input keeps the original intent (at most four of his
    # signals shape the lane) while never losing a tag one of those four produced.
    #
    # R5 Pass C §22b — A LANE AND A REQUEST ARE DIFFERENT SENTENCES, and conflating them is the
    # whole of Problem 7's headline case. `lane_terms` no longer falls back to raw strings, so a
    # toward list whose terms all route to slots (Richard's four did) yields NO lane — and the
    # honest render of that is not a lane sentence with a hole in it ("he keeps pulling toward .")
    # nor a hedge standing in for one. It is no lane sentence at all, and the requests instead.
    #
    # THE AWAY-ONLY FALLBACK IS UNTOUCHED, and the distinction is exact. Two away signals and no
    # toward has always rendered "he keeps pulling toward his established direction" — a real hedge
    # meaning "deepen whatever he is already on", and the only lane there could be when the user has
    # said nothing positive. §22b has no mandate over that case and must not silently delete it, so
    # the fallback is keyed on `toward` being EMPTY, not on the lane being empty. What changed is
    # only the NEW case: a non-empty toward whose terms all route elsewhere.
    lane = _bounded(lane_terms(toward[:_LANE_MAX_TERMS]), cap=None) or (
        "his established direction" if not toward else ""
    )
    requested = requested_slots(toward)
    intensity = "tightly" if len(toward) + len(away) >= _FULL_AT else "noticeably"
    focus = ""
    if lane:
        focus += (
            f"- FEED FOCUS (he has SHAPED this feed — lean IN, don't reset to a survey): he keeps "
            f"pulling toward {lane}. {intensity.capitalize()} DEEPEN that lane — propose variations "
            f"and completions that live INSIDE {lane}, not a fresh diverse spread.\n"
        )
    # The per-slot requests, which is where a routed term steers now. Named AGAINST THEIR CATEGORY,
    # so the model re-plans one query instead of re-planning the spread — which is exactly what the
    # lane string was measured doing once it started carrying garment nouns.
    if requested:
        # BOUNDED, on exactly the argument `lane_terms`' own bound was written on. This line is the
        # channel that now carries the user's raw words into the prompt, so the writer bypass moves
        # here with it: `mart._clean_term` bounds a term on its way into the LEDGER but only runs
        # inside `Mart._bump`, and a hand-authored profile dict (the harness, mart_variance_probe, a
        # direct `build_blended_feed`) reaches this untouched. An unbounded list of unbounded strings
        # interpolated into a prompt is a different failure from an unhelpful one.
        # ORDER-STABLE ON THE USER'S OWN ORDER, not alphabetical on the category. `requested_slots`
        # builds in `toward` order, so the cap drops the thing he mentioned LAST rather than the
        # category whose name happens to sort last — the same rule `lane_terms` states for itself
        # ("a term's position decides whether it survives at all"). Sorting here would have made
        # which request survives a fact about the alphabet.
        asks = "; ".join(f"{cat}: {_bounded(terms)}" for cat, terms in list(requested.items())[:_LANE_MAX_TERMS])
        focus += (
            f"- HE ASKED FOR THESE SPECIFICALLY — put them in the slot named, and phrase that "
            f"slot's `query` around his words. This changes WHAT you propose in those slots, not "
            f"which slots exist and not what the other slots are: {asks}.\n"
        )
    if away:
        focus += (
            f"- KEEP DIALING DOWN (he asked for LESS of these — steer away EVERY refresh, never let "
            f"them creep back as the feed evolves): {_bounded(away)}.\n"
        )
    # The mix line follows the same split: it can only point INSIDE a lane when there is one.
    if lane:
        mix = (
            f"and because he's shaped a clear direction, weight toward AFFINITY + ENHANCEMENT inside "
            f"{lane} ('more like this'); include a gap ONLY for an obvious missing essential:"
        )
    elif requested:
        mix = (
            "and because he's asked for specific things, weight toward AFFINITY + ENHANCEMENT in the "
            "slots he named and keep the rest of the spread as it was; include a gap ONLY for an "
            "obvious missing essential:"
        )
    else:
        mix = _EXPLORATORY_MIX
    return focus, mix


# R5 Pass F (F1). How many neighbour brands reach the prompt. Filson's widest edge set is 4 and the
# graph's largest is well under this, so the cap is a bound on pathological data rather than a
# curation choice — but it exists for the same reason `_LANE_MAX_TERMS` does: an unbounded list of
# names interpolated into a prompt is a different failure from an unhelpful one.
_ADJACENCY_MAX_BRANDS = 6


def _price_steps(profile: dict[str, Any], category: str) -> int:
    """Accumulated price direction for one category — positive meaning cheaper.

    PER-CATEGORY THEN GLOBAL, the same precedence `_user_ceiling` uses and for the same reason:
    "these boots are too pricey" is a later, more specific thought than "too expensive", and the
    ceiling architecture has resolved per-category since #66. They do not sum — a user who said
    both gets the specific one for that category, not the two added together, because adding them
    would make a general grumble compound silently inside every category he ever named."""
    steps = profile.get("price_steps") or {}
    if not isinstance(steps, dict):
        return 0
    for key in (str(category or "").strip().lower(), ""):
        v = steps.get(key)
        if v is None or isinstance(v, bool):
            continue
        try:
            return int(v)
        except (TypeError, ValueError):
            continue
    return 0


def _user_ceiling(profile: dict[str, Any], category: str) -> float | None:
    """The user's stated ceiling for one category — R5 Pass F (F2), Problem 21.

    PER-CATEGORY FIRST, THEN GLOBAL. The empty key is the global ceiling ("nothing over 100"); a
    named category overrides it for that category alone ("keep shoes under 200"), because the more
    specific statement is the later thought and per-category is what the ceiling architecture has
    resolved on since #66.

    Returns None when nothing was stated, which is what keeps every non-stating profile on exactly
    the graph-derived path it was on before.
    """
    ceilings = profile.get("budget_ceilings") or {}
    if not isinstance(ceilings, dict):
        return None
    for key in (str(category or "").strip().lower(), ""):
        v = ceilings.get(key)
        if v is None:
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f > 0:
            return f
    return None


def _adjacency_directive(profile: dict[str, Any]) -> str:
    """The BRAND ALLOWLIST line — R5 Pass F (F1), Problem 23.

    OBSERVED, Pass C probe on Cole: "who else makes stuff like Filson" resolved Filson to
    `brand:filson`, the resolved-brand reply bucket fired, and the next drop served a Filson Bear
    Trucker Cap. Both steps were correct for the term as classified. The defect was upstream — the
    intent is an adjacency question and no channel could carry one, so 861 authored adjacency edges
    were unreachable from typed feedback.

    A NAMED SET, NOT TASTE LANGUAGE. This line says "propose from these brands", which is what an
    adjacency ask actually means, and it is deliberately NOT merged into `Stated preferences` —
    there it would read one drop later as a set of standing affinities the user never expressed.

    ABSENT-KEY, so a profile carrying no adjacency ask produces a byte-identical prompt. That
    matters more here than usual: `build_generation_prompt` is documented AND tested as a cache key.
    """
    brands = [str(b).strip() for b in (profile.get("adjacency_brands") or []) if str(b).strip()]
    if not brands:
        return ""
    named = ", ".join(brands[:_ADJACENCY_MAX_BRANDS])
    return (
        f"- HE ASKED WHO ELSE IS LIKE A BRAND HE NAMED. Propose from these specific brands: {named}. "
        f"These answer a question he asked; they are NOT a stated preference and NOT his taste lane. "
        f"Do not propose the brand he asked about — he asked who ELSE makes things like it.\n"
    )


# How many events to name at once. Past this the drop stops being a drop and becomes an errand
# list, and the per-category cap means it could not serve them all anyway.
_OCCASION_MAX = 2


def _occasion_directive(profile: dict[str, Any]) -> str:
    """The EVENT line — board id 5/18, the last of the measured bucket-five classes.

    OBSERVED and quoted in `_feedback_reply`'s bucket-five comment: "I've got a wedding in
    September, show me things for that" produced an empty toward, no mechanism existed to carry it,
    the feed was unchanged in register, and the drop that followed contained a flannel plaid shirt,
    a wax bucket hat and two blank crewnecks. Nothing was wrong with any step; there was no step.

    ONE OR TWO SLOTS, NOT THE DROP. An occasion is a reason to propose something specific, not a
    reason to abandon the rest of a curated feed — the user still wants his drop, with a wedding
    answer in it. This says so explicitly, because a model handed an event will happily theme
    everything around it.

    NEVER A TASTE. The line names the event and asks for pieces for it; it does not say he LIKES
    the event's register. CLAUDE.md's conservative-extraction rule is the whole reason this channel
    exists separately from `toward` — a man buying one suit for one wedding has not become a suit
    person, and the ledger must not learn that he has.

    ABSENT-KEY, so a profile with no occasion produces a byte-identical prompt —
    `build_generation_prompt` is documented AND tested as a cache key.
    """
    live = [o for o in (profile.get("occasions") or []) if isinstance(o, dict) and str(o.get("occasion") or "").strip()]
    if not live:
        return ""
    named = "; ".join(
        f"{str(o['occasion']).strip()}"
        + (f" ({str(o.get('when')).strip()})" if str(o.get("when") or "").strip() else "")
        for o in live[:_OCCASION_MAX]
    )
    return (
        f"- HE HAS SOMETHING COMING UP: {named}. Use ONE or TWO of the slots below for pieces that "
        f"would genuinely work for that, and leave the rest as his ordinary drop — he still wants "
        f"the usual. Read the occasion for its FORMALITY and its SETTING (a wedding is not a job "
        f"interview; a trip needs things that pack and layer), and stay inside his taste while you "
        f"do it. This is an EVENT, not a preference: do not treat it as a lasting direction, and do "
        f"not theme the whole drop around it.\n"
    )


def _variety_directive(profile: dict[str, Any]) -> str:
    """The SHAKE-UP line — board id 23/26, the vague-negative lever.

    Set when the user said the last drop was wrong and named nothing: "not my style", "meh",
    "these just feel off". There is nothing in that to steer BY, so the only honest response is to
    stop repeating the same reading of them.

    NOT A TASTE SIGNAL, and it must never become one. It says the last attempt missed; it does not
    say what would land, because the user did not. Anything more would be reverse-engineering
    preferences out of a shrug — exactly what CD ruled out.

    WHY THIS EXISTS AT ALL, given `commit_drop` already regenerates without holding the shape: a
    free regen re-plans the same slots against the same taste line and reliably produces a
    near-identical register. The no-repeat window changes the PRODUCTS; nothing was changing the
    READING. This is the part that does.

    ABSENT-KEY, so a profile with no verdict produces a byte-identical prompt — this function's
    caller is documented AND tested as a cache key.
    """
    if not profile.get("drop_missed"):
        return ""
    return (
        "- THE LAST DROP MISSED. He told us so and did NOT say why, so do not guess at a reason "
        "and do not treat this as a taste direction. Vary the mix instead: reach for different "
        "categories than the obvious ones for his lane, and vary the register within his taste "
        "rather than proposing the same reading of it again. Stay inside what he likes; change "
        "what you reach for inside it.\n"
    )


def build_generation_prompt(
    profile: dict[str, Any],
    *,
    n: int = 7,
    knowledge_rules: bool = False,
    hold_categories: tuple[str, ...] = (),
) -> str:
    """Pure + deterministic given (profile, n, knowledge_rules, hold_categories) — so it doubles as a
    cache key. When knowledge_rules is on, the current fit guidance (board #88 (a)) is
    injected so the generator stops emitting dated cuts (e.g. 'slim-fit chinos') at the
    source, rather than relying on the search-side filter to clean up after it.

    `hold_categories` (R4 Pass B, Issue 2) PINS the drop's category slots to the previous drop's, so
    a typed signal re-plans the QUERY inside each slot instead of re-planning which slots exist.
    Empty tuple -> the prompt is byte-identical to before, which is what every non-feedback caller
    passes. A TUPLE rather than a list because this function is a cache key and a list is unhashable.

    WHY: measured on the hybrid validation, every taste signal produced 100% feed turnover (kept=0).
    A comment about SHIRTS wiped the Filson chelsea boot — a good pick, in a category the user said
    nothing about. The cause is that a regen re-runs generation from scratch, so the model proposes a
    fresh spread of categories every time and the whole feed is structurally new. Marcus's ruling:
    that is too aggressive. A single nudge should move what is IN the slots, not which slots there
    are; shape changes emerge across sessions, not within one comment."""
    gender = _gender_of(profile)
    pool = _category_pool(profile)
    taste = profile.get("taste_identity") or profile.get("taste") or ""
    owns = profile.get("owns", []) or []
    prefs = profile.get("preferences", []) or []
    rejections = profile.get("rejections", []) or []
    owns_str = "; ".join(owns) if owns else "nothing mentioned yet"
    prefs_str = "; ".join(prefs) if prefs else "none stated"
    avoid_str = "; ".join(rejections) if rejections else "none stated"
    color_line = _color_guidance(profile.get("color_palette"), profile.get("preferred_colors"))
    season_line = _season_guidance(profile)
    focus_line, mix_lead = _focus_directive(profile)  # L1/L2: '' + original mix when not narrowing
    lineage_line = _lineage_directive(profile)  # Gate 3b — '' when the compiler is off
    footwear_line = _footwear_directive(profile)  # Gate 2c — '' when composition is off
    adjacency_line = _adjacency_directive(profile)
    occasion_line = _occasion_directive(profile)
    variety_line = _variety_directive(profile)
    # CD Pass B: at cold tier the closet is too thin to assert absence, so frame the diverse
    # spread as affinity (never "you're missing X"). Keeps the LLM-written rationale coherent
    # with the deterministic gap->affinity relabel in generate_needs. '' when warm -> the
    # warm/persona/eval prompt is byte-identical.
    cold_line = (
        "- NEW ACCOUNT (few known owned items): still cover a DIVERSE spread of categories, but "
        "frame EVERY item as affinity ('this is so you') — do NOT state or imply he is MISSING or "
        "LACKS any category; use gap ONLY if he explicitly said he needs it.\n"
        if _is_cold(profile)
        else ""
    )
    fit_line = ""
    if knowledge_rules:
        from services.mart.harness.mart_rules import fit_guidance

        g = fit_guidance(gender)
        if g:
            fit_line = (
                f"- CURRENT FIT GUIDANCE ({gender}'s silhouette in 2026 — follow this over any "
                f"default cut you'd otherwise reach for; phrase the query in the right cut): {g}\n"
            )
    return (
        f"You are Eura, a sharp personal stylist building a CURATED SHOPPING FEED for a {gender}'s "
        f"account. You know this about him:\n"
        f"- Taste / aesthetic: {taste}\n"
        f"- Stated preferences: {prefs_str}\n"
        f"- AVOID (his dislikes — never surface these or anything close): {avoid_str}\n"
        f"- Already owns: {owns_str}\n"
        f"{adjacency_line}"
        f"{occasion_line}"
        f"{variety_line}"
        f"{footwear_line}"
        f"{lineage_line}"
        f"{focus_line}"
        f"{color_line}"
        f"{season_line}"
        f"{fit_line}\n"
        f"Propose {n} items for his feed. Each item has an ORIGIN — {mix_lead}\n"
        f"- gap: a missing ESSENTIAL he should own. Be CONSERVATIVE — only an obvious hole, never "
        f"invented from silence (not-mentioned != missing).\n"
        f"- affinity: 'this is so you' — aligned to his aesthetic, fills no gap, the piece he didn't "
        f"know he wanted. Reason from his TASTE.\n"
        f"- enhancement: levels up or completes something he ALREADY owns. Reason from his OWNS list.\n"
        f"{cold_line}\n"
        f"Rules: respect the AVOID list strictly. Each `query` is an EFFECTIVE search string (specific "
        f"garment + material/style, e.g. 'waxed cotton field jacket' not 'a jacket'). "
        f"{_GENDER_POSSESSIVE[gender]} items only. "
        f"Do NOT include price or budget — that's handled separately.\n\n"
        # ALWAYS SECOND PERSON. Board id 14. `rationale` is USER-FACING copy — `app_feed`
        # serializes it and the detail modal renders it — and it was flipping between addressing
        # him and describing him, sometimes inside one drop: "your black leather sneakers handle
        # the casual lane" next to "he already gravitates toward waxed cotton" and "belongs in his
        # rotation". The prompt invited it by describing the user in third person throughout and
        # then asking for a sentence "in your voice", so the model wrote ABOUT him about half the
        # time — to a reader who IS him.
        #
        # Constrains the OUTPUT only. The prompt's own address ("You are Eura", "you know this
        # about him") is left alone: "you" there means the model, and rewriting it would collide
        # with the role framing for no gain.
        f"VOICE — APPLIES TO EVERY `rationale` AND TO `drop_summary`:\n"
        f"- ALWAYS address him directly as 'you' / 'your'. NEVER write 'he', 'him', or 'his' — he "
        f'is the one reading this. "your APC denim", never "his APC denim".\n'
        f"- Talk like a friend who knows his taste, not like a stylist presenting a curation. No "
        f"performance, no 'curated', no 'aesthetic profile', no 'pieces that complement'.\n\n"
        # RATIONALE SCOPE — board 47, Wahab ruling (fix option c). Appended INSIDE the VOICE block
        # because it is a constraint on the same output, and placed before `drop_summary` so the
        # summary rules read as a separate instruction rather than as an exception to this one.
        #
        # The rationale is written BEFORE any product exists and is never re-read, and a generated
        # need carries no attribute constraints at all — so every attribute in this sentence is a
        # promise nothing downstream was asked to keep. MEASURED on a cole drop, both arms: a
        # "camp cap" answered with a trucker cap, a "cream wide-leg" answered in brown, an
        # "ecru" tee answered in navy, and three cards delivering a pattern into copy that implied
        # solid. The copy was not wrong about the category once.
        #
        # So the sentence keeps the half retrieval can honour — WHY THIS CATEGORY, in his taste —
        # and drops the half it cannot. The QUERY is deliberately untouched two rules above and
        # still asks for "waxed cotton field jacket": the bias stays, only the promise goes.
        + (
            (
                "WHAT A `rationale` MAY AND MAY NOT PROMISE:\n"
                "- Say why THIS KIND OF THING suits him, and why now. That is the whole job.\n"
                "- Do NOT name the colour, the fabric, the weight, the cut, the wash, the pattern, "
                "or the sub-style of the item you are proposing. You are choosing a category for "
                "him, not describing a product — the actual product is found afterwards and will "
                "not match your description.\n"
                "- You MAY describe things he ALREADY OWNS in as much detail as you like. The rule "
                "is only about the thing being offered.\n"
                'GOOD: "A tee that fits the workwear direction you\'ve been going."\n'
                "GOOD: \"You wear those boots constantly, so a second pair for the days they're "
                'drying out."\n'
                'GOOD: "Nothing in your rotation covers a cold morning right now."\n'
                'BAD:  "An ecru heavyweight cotton tee with chest pockets."  (four promises)\n'
                'BAD:  "A clean structured coat in camel."  (colour + cut)\n'
                'BAD:  "A thin tan leather belt."  (cut + colour)\n'
                'BAD:  "Ripstop utility trousers in a straight cut."  (fabric + sub-style + cut)\n\n'
            )
            if _rationale_is_category_level()
            else ""
        )
        + f"Also write ONE `drop_summary`: a single sentence, to him, about what you picked this "
        f"time and roughly why. Specific enough that he could push back on it (\"actually I don't "
        f'like earth tones", "my budget is lower") — so name the actual things and any budget you '
        f"stuck to.\n"
        f"WRITE LIKE A NORMAL PERSON TEXTING, NOT LIKE A BRAND. No stylised quips, no clipped "
        f'fragments for effect, no "X, not Y" constructions, no em-dash flourishes for their own '
        f"sake. If a phrase sounds like an ad line or a tagline, rewrite it plainer. Start with a "
        f"capital letter and write it as a proper sentence. No greeting.\n"
        f'GOOD: "Grabbed you some fall layers and a couple of boots, keeping it under $150."\n'
        f'GOOD: "Mostly workwear this time, plus a jacket for that trip you mentioned."\n'
        f'GOOD: "Stuck close to your usual this time, nothing too formal."\n'
        f'BAD:  "Curated a selection aligned with your aesthetic profile."\n'
        f'BAD:  "Nothing loud, nothing fast."  (a tagline, not a sentence)\n'
        f'BAD:  "Quiet pieces. Considered shapes."  (clipped fragments for effect)\n'
        f'BAD:  "waxed cotton field jacket, selvedge denim, shetland crew"  (a query dump)\n\n'
        f"Respond ONLY with a JSON object:\n"
        f'{{"drop_summary": "one casual line to him about this drop", "needs": [\n'
        f'  {{"category": "outerwear", "query": "waxed cotton field jacket", "intent": "vouched", '
        f'"origin": "gap", "rationale": "one sentence, to him, on why this and why now"}}\n'
        f"]}}\n"
        f"`needs` has exactly {n} objects. "
        f"category: one of {'/'.join(pool)} (denim jorts count as shorts). "
        f'intent: "vouched" (you recommend the kind of thing) or "open" '
        f"(a specific named product)."
        + (
            # R4 Pass B (Issue 2). Appended LAST so it is the final instruction the model reads,
            # and it names the categories explicitly rather than saying "keep the same ones" —
            # the model has no memory of the previous drop.
            f"\n\nHOLD THE SHAPE: return EXACTLY these {len(hold_categories)} categories, in this "
            f"order, one object each: {', '.join(hold_categories)}. He has just given a signal "
            f"about ONE thing; that is a reason to change WHAT you propose inside each of these "
            f"slots, not to change which slots exist. Re-plan every `query` against his updated "
            f"direction — including the slots his comment did not mention, which should shift only "
            f"as much as the direction genuinely implies."
            if hold_categories
            else ""
        )
    )


def _coerce_need(
    d: dict[str, Any],
    gender: str,
    taste: str,
    owned_brands: list[str],
    idx: int,
    mart_signals: dict[str, Any] | None = None,
    allowed: frozenset[str] | None = None,
    taste_tags: dict[str, Any] | None = None,
    mart_scores: dict[str, Any] | None = None,
    adjacency_brands: list[str] | None = None,
) -> ProductSpec | None:
    """Turn one model object into a ProductSpec Need (no budget yet — resolved later)."""
    query = (d.get("query") or "").strip()
    if not query:
        return None
    category = (d.get("category") or "").strip() or "uncategorized"
    if category == "jorts":  # CD #118: jorts are the same category as shorts
        category = "shorts"
    # CD Pass C: an off-pool category used to flow straight through — and since every downstream
    # table (price band, graph mapping, category noun) is keyed on these names, a miss meant NO
    # budget ceiling at all, not a safe default. Coerce to `accessories` (CD: dropping the need
    # would shrink the feed, the very thing P6 fixes) and say so loudly.
    #
    # Off-pool splits two ways, and conflating them is a bug: a POLICY-gated category must coerce
    # so the model can't name `jewelry` past the signal gate — but the legacy vibe-named cells
    # (suits/suiting/overshirt/shirt/old_money_knit/rugged_outerwear/streetwear_sneakers/
    # boots_dress_shoes) are BANDED and graph-mapped, merely not offered. Coercing those would
    # swap a suit's $600 ceiling for the $100 accessories band and gate it as an accessory.
    if (
        allowed is not None
        and category not in allowed
        and (category in _POLICY_GATED_CATEGORIES or not has_price_band(category))
    ):
        logger.warning("need_generator: off-pool category %r -> accessories (query=%r)", category, query)
        category = "accessories"
    intent = d.get("intent") if d.get("intent") in ("open", "vouched") else "vouched"
    origin = d.get("origin") if d.get("origin") in _ORIGINS else "affinity"
    user_context: dict[str, Any] = {"gender": gender, "taste_identity": taste, "owned_brands": owned_brands}
    # CD #207 P0-C: carry the mart's reshape signals onto the Need so the engine's
    # graph_prefer stage can demote `away` / drop rejected / boost `toward` in the RESULTS.
    if mart_signals:
        user_context["mart_signals"] = mart_signals
    # R3 Pass E: the CONTINUOUS score ledger, the post-fetch rerank's actual sort input.
    # Conditional for the same reason `taste_tags` is — a profile with no scores produces a
    # byte-identical `user_context`, so every prior harness measurement is unmoved.
    if mart_scores:
        user_context["mart_scores"] = mart_scores
    # R5 PASS F (symptom 1) — THE ALLOWLIST REACHES THE GATE. Until now `adjacency_brands` had two
    # readers and neither could bind retrieval: the generation prompt and the F5 report line. So the
    # model was told to propose from these brands while `select_brands` computed its OR-filter from
    # taste alone, and MEASURED across two personas and eight allowlist slots, the only neighbours
    # that arrived were ones the lane was already serving. Same door as `mart_scores` directly
    # above, and conditional for the same reason — no ask, byte-identical user_context.
    if adjacency_brands:
        user_context["adjacency_brands"] = list(adjacency_brands)
    # R3 Pass D (P-D1, CD review B2). The lane gate's tier-1 input. Without this the dict was
    # THREE FIXED KEYS and no caller could carry pre-resolved tags at all — so every persona
    # landed on tier 2 forever, including the new user-language one, and the forward pin would
    # have silently tested the Constraint 3 fallback (Kai's job) instead of resolution.
    # Conditional, so a profile carrying no tags produces a byte-identical `user_context` and
    # every prior harness measurement is unmoved.
    if taste_tags:
        user_context.update(taste_tags)
    return ProductSpec(
        spec_id=f"gen_{category}_{idx}",
        query=query,
        intent=intent,
        category=category,
        constraints={"currency": "USD"},
        user_context=user_context,
        origin=origin,
        rationale=(d.get("rationale") or "").strip(),
    )


def _rationale_is_category_level() -> bool:
    """Board 47. Read at CALL time, not import time, so a test or an env flip takes effect without
    re-importing this module — the same door `mart_mcp`'s preset uses to swap flags per arm."""
    import utils.config as cfg

    return bool(getattr(cfg, "EURA_MART_RATIONALE_CATEGORY_LEVEL", True))


def _record_taste_resolution(profile: dict[str, Any], trace: dict[str, Any] | None) -> None:
    """Make an unresolved POSITIVE visible — the instrument half of R3 Pass G (Option C).

    The negative side has had this since Pass B: `brand_gate`'s `rejection_resolution` names every
    rejection that resolved to nothing and logs a WARNING, and that trace is what the Problem 7
    acceptance run reads. The positive side had no equivalent at all, which is why five weeks of
    Marcus's "tailored" produced no log line anywhere and the failure had to be found by reading
    control flow rather than an artifact. This mirrors that shape on purpose.

    WARN, never raise, and warn whether or not a `trace` was supplied — the log is the half that
    reaches production, where nobody is holding a trace dict.

    PRESENT-ONLY, and skipped entirely when the profile carries no `toward` terms. This dict rides
    `blend` into `Mart.feed`, and `ledger["feed"] = self.feed` is what prod persists to
    `users.mart_state`, so a signal-less profile has to produce a byte-identical blob. Bounded (a
    handful of terms), exactly like the `rejection_resolution` it sits beside.
    """
    signals = profile.get("mart_signals") or {}
    if not (signals.get("toward") or []):
        return
    terms = classify_directions(signals)
    if not terms:
        return
    unresolved = [t for t, res in terms.items() if res["class"] == "unresolved"]
    for term in unresolved:
        # The positive mirror of brand_gate's "rejection resolved to nothing" warning. It is NOT a
        # failure any more — Pass G makes the term steer generation — but it still says the gate,
        # the lane gate, the rerank and the score ledger will all ignore it, which is the half of
        # Problem 3 that Option C deliberately does not close.
        logger.warning(
            "need_generator: toward term %r resolves to no taste tag, colour or brand — "
            "it steers GENERATION only; search, lane gate and rerank cannot see it",
            term,
        )
    if trace is None:
        return
    toward, away = _style_directions(signals)
    counted = len(toward) + len(away)
    trace["taste_resolution"] = {
        "terms": {
            t: {
                "class": res["class"],
                "tags": res["tags"],
                "brand_slug": res["brand_slug"],
                "counted": res["counted"],
                "in_lane": res["counted"] and t in toward[:_LANE_MAX_TERMS],
                # R5 Pass F (F0). A LOSSY COPY, NOT MISSING INSTRUMENTATION. `classify_directions`
                # has written `route` and `route_categories` on every term since Pass C §22b; this
                # dict copied five keys and dropped both, so a term that routed to a slot and a term
                # that reached nothing arrived at the renderer identically. OBSERVED, Pass C: the
                # line rendered `scarves` as UNRESOLVED while a scarf was served on three
                # consecutive drops. Nothing is recomputed here — the values are already on `res`,
                # and `classify_directions` stays pure.
                #
                # SIZE, MEASURED RATHER THAN ASSERTED — this dict rides into `users.mart_state`
                # (see the docstring above), so "a couple of short strings" is an estimate and not
                # a bound. Measured on the current vocabulary:
                #   modifier  -> HARD-CAPPED AT 3 categories. Max over all 31 `_MATERIAL_ROUTES`
                #                entries; linen, cotton, twill, wool and leather are the five that
                #                reach it.
                #   slot      -> bounded by how many distinct category words fit inside
                #                `mart.TERM_MAX_LEN` (80). Adversarial packing reaches 15 of the 18
                #                categories, rendering 112 chars; every real term measured is 1.
                # So ~35 bytes per term typical, ~200 worst case. What is NOT bounded here is the
                # NUMBER of toward terms — that is the ledger's business and predates this block.
                "route": res["route"],
                "route_categories": res["route_categories"],
            }
            for t, res in terms.items()
        },
        "n_toward": len(terms),
        "n_unresolved": len(unresolved),
        "counted_signals": counted,
        "narrowed": counted >= _NARROW_AT,
        "intensity": ("tightly" if counted >= _FULL_AT else "noticeably") if counted >= _NARROW_AT else None,
    }


def _record_adjacency_resolution(profile: dict[str, Any], trace: dict[str, Any] | None) -> None:
    """Make a brand ADJACENCY ask visible on the report — R5 Pass F (F5), board id 36.

    THE INSTRUMENT ARGUMENT, WON A THIRD TIME THIS ROUND. R5 Pass A made the register axis readable,
    F0 made a routed term readable, and the first live F1 probe then produced a result nobody could
    file: "who else makes stuff like Filson" served Taylor Stitch and Red Wing, both genuinely in
    Filson's lateral set — and both also squarely in the persona's existing rugged lane, which had
    already served a Taylor Stitch crew at baseline. The mechanism working and the lane pool
    producing them unaided render identically. CD named it as R4's Sunspel error arriving again:
    Sunspel served 8 of 10 drops FROM THE LANE POOL, not the toward channel, and was called a win
    before anyone read the ledger.

    So this records what a reader needs in order to attribute the drop: which seed, which edge, what
    the graph actually returned, and — once F4 lands — whether the neighbours were graph-authored or
    Catalog-derived.

    PRESENT-ONLY and skipped entirely when no ask exists, matching `_record_taste_resolution`. This
    rides `blend` into `Mart.feed`, which prod persists to `users.mart_state`, so a profile carrying
    no adjacency ask has to produce a byte-identical blob.

    `source` IS COPIED ONLY IF PRESENT rather than defaulted to "graph". F4 is not built, so no row
    carries one yet, and stamping "graph" on every row now would make a pre-F4 report claim a
    distinction it never measured. Same PRESENT vs ZERO rule as `register_demoted` and F0a's `route`.
    """
    asks = profile.get("adjacency_asks") or []
    if not asks:
        return
    if trace is None:
        return
    rows = []
    for a in asks:
        row: dict[str, Any] = {
            "brand": str(a.get("brand") or ""),
            "edge": str(a.get("edge") or ""),
            "neighbours": [str(n) for n in (a.get("neighbours") or [])],
        }
        if a.get("source"):
            row["source"] = str(a["source"])
        # R5 Pass F (F4, board id 66) — the failure reason and the Catalog timing, both PRESENT-ONLY
        # on the same rule as `source`. `reason` is what lets the report tell nine failure paths
        # apart instead of rendering one string for all of them; `latency_ms` is what answers board
        # id 34's inline-versus-deferred question off a real arc rather than a bespoke probe.
        if a.get("reason"):
            row["reason"] = str(a["reason"])
        if a.get("latency_ms") is not None:
            row["latency_ms"] = a["latency_ms"]
        rows.append(row)
    trace["adjacency_resolution"] = {
        "asks": rows,
        # The ALLOWLIST as the prompt actually received it — deduped and seed-excluded. Recorded
        # alongside the raw neighbour sets rather than derived from them at render time, because the
        # gap between the two IS a finding: a seed that survived exclusion, or a neighbour dropped by
        # dedup, is exactly what this line exists to make visible.
        "allowlist": [str(b) for b in (profile.get("adjacency_brands") or [])],
        "n_asks": len(rows),
        "n_resolved": sum(1 for r in rows if r["neighbours"]),
    }


def _parse_needs_payload(raw: str) -> tuple[str, list[dict[str, Any]]]:
    """Model text -> (drop_summary, need objects). Never raises.

    TOLERATES BOTH SHAPES, and that is the whole design. The prompt now asks for
    `{"drop_summary": ..., "needs": [...]}`, but a model that returns the older bare ARRAY must
    still produce a full drop — it just produces one without a summary. THE SUMMARY MUST NEVER BE
    ABLE TO COST THE DROP: the drop is the product and the summary is a sentence about it, so
    every failure here degrades to `("", needs)` rather than to `("", [])`.

    `parse_json_array` cannot be used for the object shape and must not be reached with it:
    handed `{"drop_summary": ..., "needs": [...]}` it falls through to `[data]` and returns the
    WRAPPER as a single need — a drop of one nonsense row that looks like a model failure. It is
    still the salvage path for anything neither shape parses, where its regex recovers an array
    out of surrounding prose.
    """
    text = raw.strip()
    if text.startswith("```"):  # fenced — strip the fence before the shape test
        text = re.sub(r"^```[a-z]*\n?|\n?```$", "", text).strip()
    # A SENTINEL, NOT None. `json.loads("null")` returns None, which would be indistinguishable
    # from "nothing parsed" — and the two want opposite handling: valid-but-useless returns empty,
    # unparseable goes to the regex salvage. Conflating them sent "null" into `parse_json_array`,
    # which iterates its parse result and raised TypeError.
    unparsed = object()
    data: Any = unparsed
    with contextlib.suppress(json.JSONDecodeError, TypeError):
        data = json.loads(text)
    if isinstance(data, dict) and isinstance(data.get("needs"), list):
        summary = str(data.get("drop_summary") or "").strip()
        return summary, [d for d in data["needs"] if isinstance(d, dict)]
    if isinstance(data, list):
        return "", [d for d in data if isinstance(d, dict)]
    if data is not unparsed:
        # WELL-FORMED JSON OF THE WRONG SHAPE — `{}`, `null`, `{"needs": "not a list"}`. There is
        # nothing here to salvage, and handing it on is worse than returning empty: `parse_json_array`
        # answers a dict with `[data]` (the wrapper as a single nonsense need) and raises TypeError
        # outright on `null`, because its own contract assumes text it had to dig an array out of.
        return "", []
    # Nothing parsed at all -> the regex salvage, which is what that helper is FOR: recovering an
    # array from a model that wrapped it in prose.
    return "", parse_json_array(raw)


# A drop summary is one sentence. A model that ignores that and returns a paragraph is not worth
# rendering at the top of the feed, and a truncated one reads worse than none — so an over-long
# summary is DROPPED rather than cut. Generous enough that every GOOD example in the prompt (the
# longest is 62 chars) clears it several times over.
_DROP_SUMMARY_MAX = 240


async def generate_needs(
    profile: dict[str, Any],
    *,
    completer: Completer | None = None,
    n: int = 7,
    graph: Any = None,
    knowledge_rules: bool = False,
    trace: dict[str, Any] | None = None,
    hold_categories: tuple[str, ...] = (),
) -> list[ProductSpec]:
    """Profile -> a mixed-origin set of feed Needs, each with a per-category budget
    ceiling resolved deterministically (owned-brand inference -> cold-start band).
    Returns [] on a bad/empty model response rather than raising. knowledge_rules makes
    generation rule-aware (board #88 (a)) — tie it to the engine's knowledge_rules
    config so the whole rules pipeline is one switch and the A/B stays clean.

    `trace` (R3 Pass G) accumulates how each `toward` term resolved — optional and additive, the
    same contract `query_local_products(trace=...)` uses, so with it absent this function behaves
    byte-identically. It lives HERE rather than in `build_generation_prompt` because that function
    is documented and tested as a cache key and must stay pure."""
    fn = completer or _default_completer
    _record_taste_resolution(profile, trace)
    _record_adjacency_resolution(profile, trace)  # R5 Pass F (F5), board id 36
    raw = await fn(
        build_generation_prompt(profile, n=n, knowledge_rules=knowledge_rules, hold_categories=hold_categories)
    )
    drop_summary, objs = _parse_needs_payload(raw)
    # PRESENT-ONLY on the trace, following `taste_resolution` / `adjacency_resolution`: a run that
    # produced no usable summary writes nothing, so the blend dict — which IS `Mart.feed`, and is
    # persisted whole into `users.mart_state` — stays byte-identical for every caller that never
    # gets one (persona runs, eval fixtures, an older model returning a bare array).
    # LENGTH FIRST, THEN THE TRACE. Written the other way round, a caller that passes no trace at
    # all (the harness fixtures, and every test that only wants the needs) took the warning branch
    # and logged a perfectly good 23-character summary as "dropped" for being too long. The two
    # conditions are unrelated and reading them as one made the log lie about which happened.
    if drop_summary and len(drop_summary) > _DROP_SUMMARY_MAX:
        logger.warning("mart: drop_summary was %d chars (max %d) — dropped", len(drop_summary), _DROP_SUMMARY_MAX)
    elif trace is not None and drop_summary:
        trace["drop_summary"] = drop_summary

    g = graph if graph is not None else _safe_graph()
    gender = _gender_of(profile)
    taste = profile.get("taste_identity") or profile.get("taste") or ""
    owned_brands = _owned_brands_from_owns(profile.get("owns", []), g)
    mart_signals = profile.get("mart_signals")  # CD #207 P0-C — set by Mart.effective_profile()
    mart_scores = profile.get("mart_scores")  # R3 Pass E — set by Mart.effective_profile()
    allowed = frozenset(_category_pool(profile))  # CD Pass C: the same pool the prompt offered
    # R3 Pass D (P-D1): pre-resolved taste tags, if the profile carries them. In prod they come
    # off users.taste_identity via the closet profile reader; in the harness a persona declares
    # them. Absent -> None -> the Need is byte-identical to before.
    taste_tags = {
        k: profile[k] for k in ("resolved_taste_tags", "tag_confidence") if profile.get(k) not in (None, "", [])
    } or None

    needs = [
        s
        for i, d in enumerate(objs)
        if (
            s := _coerce_need(
                d,
                gender,
                taste,
                owned_brands,
                i,
                mart_signals,
                allowed,
                taste_tags,
                mart_scores,
                adjacency_brands=profile.get("adjacency_brands") or [],  # R5 Pass F (symptom 1)
            )
        )
    ]
    _apply_cold_origin_policy(needs, profile)  # CD Pass B: cold-tier gap->affinity + enhancement gate
    for nd in needs:  # per-category budget, infer-first (CD #66) — NOT from the model
        cap = resolve_budget_ceiling(nd, graph=g)
        # R5 Pass F (F2) — THE USER'S OWN NUMBER, and it is the last word.
        #
        # OBSERVED, Pass C probe on Cole: "nothing over 100 dollars please" put the literal string
        # into the rejection ledger and no numeric enforcement followed. The ceiling machinery was
        # already here and already per-category; it had no way to hear a user.
        #
        # THE TIGHTER OF THE TWO WINS, which is not the same as "the user's wins". "Nothing over
        # 100" is a CEILING, not a target: it must pull a $600 boots band down to 100, and it must
        # NOT push a $70 tees band up to 100 — the user did not ask to be shown pricier tees.
        user_cap = _user_ceiling(profile, nd.category)
        if user_cap is not None:
            cap = min(cap, user_cap) if cap else user_cap
            # The report has to be able to say a HUMAN set this, distinctly from the graph-derived
            # bands. `resolve_budget_ceiling_with_source` labels the rung it used, and none of its
            # rungs mean "the user said so" — `explicit` means a per-query budget on the spec.
            nd.constraints["budget_ceiling_source"] = "user_stated"
        # Board id 11/16 — the UNNUMBERED nudge ("too expensive"), applied last.
        #
        # AFTER the min() above, not before, so "too expensive" always actually tightens. Applied
        # before it, a user who had already said "nothing over $80" would get no movement at all
        # whenever the graph band was the looser of the two — which is the exact person most likely
        # to say it again.
        #
        # RAISING NEVER CROSSES A STATED CEILING. "Show me nicer stuff" is a real request and may
        # lift a graph band, but a number the user gave is their word and stays the hard cap; only
        # another number may move it.
        steps = _price_steps(profile, nd.category)
        if cap and steps:
            from services.mart.harness.mart import _stepped_ceiling

            stepped = _stepped_ceiling(cap, steps)
            cap = min(stepped, user_cap) if (steps < 0 and user_cap is not None) else stepped
            # A STEP IS NOT A STATED NUMBER. "too expensive" moves the ceiling, but only a figure the
            # user actually said makes it a hard line — and `user_stated` is what switches off the
            # constraint backfill's aspirational stretch (engine._backfill_price_cap). Labelling a
            # step that way left needs EMPTY rather than one notch over: measured 2026-09-15, a user
            # whose global step tightened every category had 4 of 8 needs fetch 9-12 products and
            # drop every one. A stated cap still wins when both are present.
            if user_cap is None:
                nd.constraints.setdefault("budget_ceiling_source", "stepped")
        if cap:
            nd.constraints["budget_max"] = int(cap)
    if not needs:
        logger.warning("need_generator: model returned no usable needs")
    return needs
