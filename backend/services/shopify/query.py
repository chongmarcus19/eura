"""Query the local_products index for candidates matching a feed Need (ProductSpec),
returned in SerpAPI shape so they merge straight into the engine's raw candidate pool.

Runs INSIDE the FastAPI server on the feed path, so it uses the pooled ClosetDatabase
connection (not the standalone psycopg2 the sync job uses). Fail-safe: any error or an
empty/missing table returns [] — the local index is strictly additive, never a hard
dependency of the feed.

Matching (all AND-ed):
  * available = TRUE
  * canonical_category = canonical_garment(spec.query)   — the coarse garment family;
    if the need names no garment, we return [] (nothing to match on)
  * gender IN (effective_gender, 'unisex')               — when a gender is supplied;
    'unknown' joins that set unless EURA_GENDER_STRICT is on (see utils/config.py)
  * price_cents <= max_price*100                         — when a budget cap is supplied
  * colors && ARRAY[color]                               — ONLY when the need carries an
    EXPLICIT constraints['color'] (symmetric with SerpAPI's query text). The user's SOFT
    palette is never turned into a hard filter here (board #96).
"""

from __future__ import annotations

import logging
from typing import Any

from services.mart.garment_vocab import canonical_garment
from services.storage.closet_db import ClosetDatabase

from .normalize import _canon_color, _title_base, row_to_feed_dict

logger = logging.getLogger(__name__)

_DEFAULT_LIMIT = 20
# Broad cap fetched BEFORE colorway dedup, so the caller's `limit` counts DISTINCT products, not
# colorways. A null/broad-category need could match a large slice (Taylor Stitch alone has 569
# available rows); 200 still yields far more than the ~10-20 distinct products a need consumes and
# bounds the worst case. (CD board id 18)
_SQL_FETCH_CAP = 200


def query_local_products(
    spec: Any,
    *,
    gender: str | None = None,
    max_price: float | None = None,
    limit: int = _DEFAULT_LIMIT,
    trace: dict[str, Any] | None = None,
    title_tokens: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Local candidates for `spec`, in SerpAPI dict shape. [] on no-match / any error.

    `trace` (R3 Pass D, P-D2) accumulates WHY this need injected what it did. Optional and
    additive — every existing caller is unchanged, and with it absent this function behaves
    byte-identically.

    It exists because `injected: 0` has three completely different causes that were one number:
    the need names no garment, the index holds nothing matching, or the LANE GATE dropped rows
    that existed. Pass D found the third one running on every Richard need for a full round, and
    nothing on the report could tell it from the second. `matched` is what the SQL found before
    the gate; `lane_gated` is what the gate took.

    WHAT `matched` IS, EXACTLY, because it is a depth reading and reads as a volume one (CD, id 8).
    It is POST budget-ceiling, gender, category and explicit-colour — every one of those is a SQL
    predicate above. It is PRE lane-gate, PRE colorway-dedup and PRE the caller's `limit`, so it
    is NOT a count of injectable products: colorway variants of one product each count, and only
    `_INJECT_CAP` distinct products per need can ever enter the pool regardless. Measured on
    Richard, 676 matched rows collapse to 389 distinct products, of which at most 4 per need are
    injected. It is also FLOORED by `_SQL_FETCH_CAP` — a need that saturates reports 200 and means
    "at least 200". So a large `matched` says the pool behind those few slots is DEEP (the injected
    ones were selected, not scraped together); it does not say that many products were lost.
    """
    category = canonical_garment(getattr(spec, "query", "") or "")
    if not category:
        # No garment family — a real cause of injected:0, and distinct from an empty index.
        _bump(trace, "no_garment_key", 1)
        return []  # no garment family to match — don't inject an untargeted dump

    where = ["available = TRUE", "canonical_category = %s"]
    params: list[Any] = [category]

    if gender in ("men", "women"):
        # 'unknown' is the row whose store marks gender on most of its catalogue and did not mark
        # this one (normalize._extract_gender). Whether that row is shown is a runtime decision,
        # not an ingest one -- see utils.config.EURA_GENDER_STRICT for why the seam is here.
        import utils.config as _cfg

        if getattr(_cfg, "EURA_GENDER_STRICT", False):
            where.append("gender IN (%s, 'unisex')")
        else:
            where.append("gender IN (%s, 'unisex', 'unknown')")
        params.append(gender)

    if max_price is not None:
        where.append("price_cents IS NOT NULL AND price_cents <= %s")
        params.append(round(float(max_price) * 100))

    color = _explicit_color(spec)
    if color:
        where.append("colors && %s")
        params.append([color])

    # `title_tokens` (reference cards): narrow to a SUBTYPE the coarse category cannot express.
    # Optional and additive — absent, this function is byte-identical for every existing caller.
    #
    # It exists because `canonical_category` is a FAMILY. "camp collar shirt" and "work shirt"
    # are both `shirt`, so the category predicate cannot tell them apart, and the row that came
    # back was whichever shirt sorted first under `ORDER BY shopify_id LIMIT 200` — an arbitrary
    # slice that provably never contained any of the 47 camp collar shirts the index holds. A
    # caller doing the narrowing in Python cannot fix that: the rows it would score were already
    # discarded by the SQL. So the filter has to be here, in the query.
    #
    # A regex scan with no supporting index, which is the right trade at this table size (~14k
    # rows, single-digit ms) and only on the paths that pass tokens. Callers are expected to retry
    # WITHOUT tokens when this returns nothing — an over-specific subtype should degrade to the
    # right family, not to silence.
    #
    # `~*` WITH A LEFT WORD BOUNDARY, NOT `ILIKE '%tok%'`. The old predicate matched anywhere
    # inside a word, and in prod that carded a WHITE OXFORD for the phrase "very oxford" because
    # the token `very` matched "E-very-day Oxford". A substring test cannot tell a word from the
    # middle of one.
    #
    # LEFT BOUNDARY ONLY (`\ytok`), and the asymmetry is load-bearing. `garment_vocab.subtype_token`
    # deliberately returns the SINGULAR — `cargo` for "cargos" — because catalogue titles say
    # "CARGO PANT". A trailing `\y` would stop that token matching "CARGOS" and would silently
    # break the subtype narrowing this filter exists for. Anchoring the left edge alone kills the
    # mid-word match and keeps the prefix match.
    for _tok in title_tokens or []:
        if isinstance(_tok, str) and _tok.strip():
            # ESCAPE THE REGEX METACHARACTERS — a different, larger class than LIKE's. Under `~*`
            # a bare `.` matches any character and `.*` matches everything, so a filter meant to
            # narrow silently becomes a no-op: the failure you never see, because it returns MORE
            # rows rather than fewer. (`%` and `_` are now ordinary literals and need no escape.)
            # Today's only caller derives tokens from a letters-only regex and cannot emit one,
            # but this is a shared function and the next caller should not have to know that.
            _esc = "".join(c if c.isalnum() else "\\" + c for c in _tok.strip())
            where.append("title ~* %s")
            params.append(rf"\y{_esc}")

    sql = (
        "SELECT shopify_id, brand, title, product_type, canonical_category, colors, "
        "gender, price_cents, currency, image_url, product_url, handle "
        "FROM local_products WHERE " + " AND ".join(where) + " ORDER BY shopify_id LIMIT %s"
    )
    params.append(_SQL_FETCH_CAP)

    try:
        db = ClosetDatabase()
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            rows = [dict(r) for r in cursor.fetchall()]
    except Exception as e:  # additive path — never break the feed on a local-index error
        logger.warning("query_local_products failed (returning []): %s", e)
        return []

    _bump(trace, "matched", len(rows))
    rows = _lane_gate(rows, spec, trace=trace)
    return [row_to_feed_dict(r) for r in _dedup_colorways(rows, limit)]


def batch_query_local_products(
    slots: list[dict[str, Any]], *, gender: str | None = None, per_slot_limit: int = 40
) -> dict[int, list[dict[str, Any]]]:
    """Fetch visual candidates for every outfit slot in one SQL execution.

    This is intentionally separate from ``query_local_products``. Feed callers need
    SerpAPI-shaped rows and its lane gate; an outfit board needs structured source
    metadata and must not make one serialized database round trip per garment.
    """
    normalized = [
        (int(s["index"]), str(s["canonical_category"]))
        for s in slots
        if s.get("canonical_category") and isinstance(s.get("index"), int)
    ]
    if not normalized:
        return {}

    values_sql = ", ".join(["(%s, %s)"] * len(normalized))
    params: list[Any] = [part for slot in normalized for part in slot]
    where = ["p.available = TRUE", "COALESCE(p.image_url, '') <> ''"]
    if gender in ("men", "women"):
        import utils.config as _cfg

        if getattr(_cfg, "EURA_GENDER_STRICT", False):
            where.append("p.gender IN (%s, 'unisex')")
        else:
            where.append("p.gender IN (%s, 'unisex', 'unknown')")
        params.append(gender)
    params.append(max(1, min(int(per_slot_limit), 80)))
    sql = f"""
        WITH requested(slot_index, canonical_category) AS (VALUES {values_sql}),
        ranked AS (
            SELECT
                requested.slot_index,
                p.shopify_id, p.store_url, p.brand, p.title, p.product_type,
                p.canonical_category, p.colors, p.gender, p.price_cents, p.currency,
                p.image_url, p.product_url, p.handle, p.tags,
                p.materials, p.silhouette_tags, p.formality_tags, p.aesthetic_tags,
                p.color_image_urls,
                p.image_quality, p.synced_at,
                ROW_NUMBER() OVER (
                    PARTITION BY requested.slot_index
                    ORDER BY p.image_quality DESC, p.synced_at DESC, p.shopify_id ASC
                ) AS row_number
            FROM requested
            JOIN local_products p ON p.canonical_category = requested.canonical_category
            WHERE {" AND ".join(where)}
        )
        SELECT * FROM ranked WHERE row_number <= %s
        ORDER BY slot_index ASC, row_number ASC
    """

    # Compatibility for a rolling deploy or an environment where the additive
    # metadata migration has not landed yet. The normal path remains one query.
    # The fallback is intentionally less capable (unknown metadata and no
    # variant-bound color image), but it can still return honest single-color,
    # title-supported candidates instead of turning the feature into a total miss.
    legacy_sql = f"""
        WITH requested(slot_index, canonical_category) AS (VALUES {values_sql}),
        ranked AS (
            SELECT
                requested.slot_index,
                p.shopify_id, p.store_url, p.brand, p.title, p.product_type,
                p.canonical_category, p.colors, p.gender, p.price_cents, p.currency,
                p.image_url, p.product_url, p.handle, p.tags,
                ARRAY[]::TEXT[] AS materials,
                ARRAY[]::TEXT[] AS silhouette_tags,
                ARRAY[]::TEXT[] AS formality_tags,
                ARRAY[]::TEXT[] AS aesthetic_tags,
                '{{}}'::JSONB AS color_image_urls,
                0::SMALLINT AS image_quality,
                p.synced_at,
                ROW_NUMBER() OVER (
                    PARTITION BY requested.slot_index
                    ORDER BY p.synced_at DESC, p.shopify_id ASC
                ) AS row_number
            FROM requested
            JOIN local_products p ON p.canonical_category = requested.canonical_category
            WHERE {" AND ".join(where)}
        )
        SELECT * FROM ranked WHERE row_number <= %s
        ORDER BY slot_index ASC, row_number ASC
    """
    try:
        db = ClosetDatabase()
        with db.get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(sql, tuple(params))
                rows = [dict(row) for row in cursor.fetchall()]
            except Exception as exc:
                if getattr(exc, "pgcode", None) != "42703":  # undefined_column
                    raise
                conn.rollback()
                logger.info("outfit metadata columns unavailable; using legacy local-products projection")
                cursor = conn.cursor()
                cursor.execute(legacy_sql, tuple(params))
                rows = [dict(row) for row in cursor.fetchall()]
    except Exception as exc:  # visual retrieval is additive and must fail closed
        logger.warning("batch_query_local_products failed (returning empty): %s", exc)
        return {}
    out: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        out.setdefault(int(row.pop("slot_index")), []).append(row)
    return out


def _bump(trace: dict[str, Any] | None, key: str, amount: int) -> None:
    """Accumulate a counter on the optional trace. Accumulates rather than assigns because the
    engine's requery fallbacks call the wrapped search_fn a SECOND time for the same need, and a
    per-need total that silently reflected only the last call would be a worse instrument than
    none. No-op when `trace` is None."""
    if trace is not None:
        trace[key] = trace.get(key, 0) + amount


TAG_CONFIDENCE_FLOOR = 0.5
"""Below this, `resolved_taste_tags` is treated as no resolution and the gate falls through.

PROVISIONAL, and instrumented rather than inherited (CD review M2). 0.5 is migration 032's
PROMPT-INCLUSION threshold, which is a different job from a retrieval gate — reused as a starting
value only. `tag_confidence` rides on the per-need trace so the number can be re-set from the
observed distribution instead of from precedent.
"""


def _brand_slug_of(name: str) -> str:
    """Local rows carry a canonical `full_name` (brand_config pins it), but the score ledger keys on
    graph SLUGS — so the two have to be brought into one vocabulary before they can be compared.
    Delegates to the one resolver rather than re-deriving, per R3 Pass E Ruling 1."""
    from services.fashion.brand_graph import brand_slug

    return brand_slug(name)


def _lane_gate(rows: list[dict[str, Any]], spec: Any, *, trace: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Keep only local rows whose brand's taste_directions overlap the user's taste lane.

    THREE TIERS, worst-last (R3 Pass D, P-D1 — ratified design, DESIGN_LOG entry 3):

      1. `tags`        pre-resolved `resolved_taste_tags` from the extraction, at or above
                       TAG_CONFIDENCE_FLOOR. Resolution happens where the evidence is (what the
                       user said, showed, saved and rejected), not here against a string.
      2. `parse_taste` the R2 substring matcher over the natural-language identity. SCAFFOLDING
                       WITH AN EXIT — see the removal condition below.
      3. `none`        no lane resolved -> NO LANE RESTRICTION (Constraint 3).

    TIER 3 IS THE FIX. It used to return `[]`, and that one line is what made the local index
    inert on every Richard need for a full round: his taste resolves to no graph tag, so the gate
    discarded 545 matching rows per drop and the feed could not tell that from an empty index.
    Failing OPEN is correct here and the asymmetry is deliberate — every brand in this index is
    founder-vouched by construction, so unfiltered local supply is still better than the
    mass-retail open web sitting beside it, and silence is the worst available outcome for the
    user the index exists to serve. It also covers the genuinely uncovered lane (techwear, Kai):
    no amount of resolution creates supply that isn't there, so restricting adds nothing.

    Off (flag) -> pass through unchanged, so the flag flip stays a pure add.

    TIER 2'S REMOVAL CONDITION, stated so it does not become permanent by default (CD review M1):
    it exists ONLY to hold byte-identical comparability with Phase 1, both Pass B validations and
    Pass C RUN 2, whose personas resolve through it. Delete it once every roster persona carries
    `resolved_taste_tags` and a re-baseline run has been taken. Keeping it is not free — it is the
    matcher that produced P-D1, and while it is here the roster keeps being validated through it.
    """
    import utils.config as config

    if not getattr(config, "SHOPIFY_LANE_GATE_ENABLED", False):
        _set_tier(trace, "off")
        return rows

    uc = getattr(spec, "user_context", None) or {}
    toward, tier = _resolve_lane(uc, trace=trace)
    _set_tier(trace, tier)

    if not toward:
        # Constraint 3 — degrade to gender + budget + category, which the SQL above already
        # applied. `lane_unresolved` still fires: it is the P-D1 signal and it is still worth
        # seeing, but it now marks a FALLBACK rather than a zeroing. Nothing is gated, so
        # `lane_gated` stays 0 and the two counters cannot be confused.
        if trace is not None and rows:
            trace["lane_unresolved"] = True
        return rows

    bmap = _brand_taste_map()
    # R3 Pass E (CD ruling R-A): a brand the user has POSITIVELY SCORED is admitted regardless of
    # tag match. This gate runs pre-injection on a different channel from the score ledger, so
    # without the check it can silently overrule an explicit signal — the user says "more Drake's",
    # Drake's resolves to classic/prep, their lane is workwear, and the row is discarded before any
    # rerank can see it. The positive-signal mirror of keeping the pre-query brand exclusion: a
    # filter that cannot enforce a preference must not be allowed to contradict one.
    #
    # Strictly widening, so a user with no scores gets a byte-identical result.
    liked = {
        b
        for b, s in ((getattr(spec, "user_context", None) or {}).get("mart_scores") or {}).get("brand", {}).items()
        if float(s or 0.0) > 0
    }

    def _keep(r: dict[str, Any]) -> bool:
        name = (r.get("brand") or "").strip().lower()
        if bmap.get(name, set()) & toward:
            return True
        return bool(liked) and _brand_slug_of(name) in liked

    # ANY-OF over the tag union (Constraint 1). A user is not one aesthetic, and the per-need
    # taste rerank still sorts within whatever this admits — so a wider gate buys wider supply at
    # the same relevance, not worse relevance.
    kept = [r for r in rows if _keep(r)]
    _bump(trace, "lane_gated", len(rows) - len(kept))
    return kept


def _resolve_lane(uc: dict[str, Any], *, trace: dict[str, Any] | None = None) -> tuple[set[str], str]:
    """Resolve the user's lane to graph tags, returning (tags, tier). See `_lane_gate`."""
    from services.fashion.brand_graph import taste_direction_vocabulary

    vocab = set(taste_direction_vocabulary())
    raw = uc.get("resolved_taste_tags")
    if isinstance(raw, (list, tuple, set)):
        # Re-validated HERE as well as at write time, because this dict reaches us from the
        # harness and the REST door too, not only from a row `_clean_taste_tags` wrote.
        tags = {t.strip().lower() for t in raw if isinstance(t, str)} & vocab
        conf = uc.get("tag_confidence")
        conf = float(conf) if isinstance(conf, (int, float)) else 1.0
        if trace is not None and tags:
            trace["tag_confidence"] = conf
            # WHICH tags, not just that there were some. `tier: tags` says the resolver ran; it
            # cannot say whether it ran CORRECTLY, and picking the right tags is the entire fix.
            # An instrument that cannot show the resolution cannot certify the resolver — the
            # same class as the counters P-D2 rendered and the `lane_zeroed` name P-D1 killed.
            trace["tags"] = sorted(tags)
        if tags and conf >= TAG_CONFIDENCE_FLOOR:
            return tags, "tags"

    from services.mart.harness.brand_gate import _parse_taste

    parsed = _parse_taste(uc.get("taste_identity") or "")
    return (parsed, "parse_taste") if parsed else (set(), "none")


# Tier precedence for the per-need read, worst-last: a need whose gate resolved on one search
# call and fell through on the requery is reported at its WEAKER tier, because the weaker one is
# the finding. `off` never competes — the flag is per-run, not per-call.
_TIER_RANK = {"off": 0, "tags": 1, "parse_taste": 2, "none": 3}


def _set_tier(trace: dict[str, Any] | None, tier: str) -> None:
    """Record which resolver opened the lane gate, keeping the weakest tier seen for this need."""
    if trace is None:
        return
    current = trace.get("tier")
    if current is None or _TIER_RANK.get(tier, 0) > _TIER_RANK.get(current, 0):
        trace["tier"] = tier


_BRAND_TASTE_MAP: dict[str, set[str]] | None = None


def _brand_taste_map() -> dict[str, set[str]]:
    """full_name.lower() -> {taste_directions}, built once from the brand graph. Local rows store
    the graph's canonical `full_name` as `brand`, so this matches on that; a brand with no graph
    entry (e.g. Alex Mill) maps to no tags and is gated out — correct, it carries no lane signal."""
    global _BRAND_TASTE_MAP
    if _BRAND_TASTE_MAP is not None:
        return _BRAND_TASTE_MAP
    m: dict[str, set[str]] = {}
    try:
        from services.fashion.brand_graph import get_brand_graph

        for rec in getattr(get_brand_graph(), "brands", {}).values():
            name = (rec.get("full_name") or "").strip().lower()
            if name:
                m[name] = {str(t).strip().lower() for t in (rec.get("taste_directions") or []) if isinstance(t, str)}
    except Exception as e:
        # R3 Pass D (P-D6). Return the empty map WITHOUT caching it. Caching here meant one
        # unlucky first call — a graph unreadable for a moment at process start — dropped 100% of
        # local rows for every persona for the LIFETIME of the process, and it was
        # indistinguishable from an honest lane miss. A transient failure must not become a
        # permanent one, and the retry costs a file read.
        logger.warning("_brand_taste_map: brand graph unavailable (%s); not caching, will retry", e)
        return m
    _BRAND_TASTE_MAP = m
    return _BRAND_TASTE_MAP


def _dedup_colorways(rows: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Collapse colorway variants of one product to a single representative, then take `limit`.
    Representative = CHEAPEST available (price_cents ASC, NULLs last), shopify_id breaking a price
    tie (CD override b). Keyed on (brand, colorway-stripped title-base) so runs are deterministic."""
    best: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        key = (r.get("brand") or "", _title_base(r.get("title") or ""))
        if key not in best or _price_key(r) < _price_key(best[key]):
            best[key] = r
    return sorted(best.values(), key=lambda r: r.get("shopify_id") or 0)[:limit]


def _price_key(r: dict[str, Any]) -> tuple[float, int]:
    """Sort key for 'cheapest available': price ascending with NULL prices last, id as tiebreak."""
    cents = r.get("price_cents")
    return (cents if cents is not None else float("inf"), r.get("shopify_id") or 0)


def _explicit_color(spec: Any) -> str:
    """The canonicalized explicit per-need color from constraints['color'], or '' if absent
    or not a recognized color word."""
    constraints = getattr(spec, "constraints", None) or {}
    return _canon_color(str(constraints.get("color") or ""))
