"""
Item Compatibility Graph — Core Computation Engine.

Pre-computes and stores pairwise compatibility scores between clothing items
in a user's closet. All features that need "what goes with what" query this
shared table instead of recomputing from scratch.

Public API:
    compute_edge(item_a, item_b, style_dna) -> Dict[str, float]
    compute_edges_for_item(new_item, existing_items, style_dna) -> List[Dict]
    compute_composite(edge) -> float
    store_edges(edges, db) -> None
    recompute_style_fit(user_id, style_dna_embedding, db) -> int
    update_co_occurrence(outfit_id, action, db) -> int
    get_top_partners(item_id, user_id, layer, k, db) -> List[Dict]
    get_compatible_items(item_ids, user_id, target_layer, k, db) -> List[Dict]
    get_orphan_items(user_id, threshold, db) -> List[str]
    get_connectivity_stats(user_id, db) -> Dict
    get_anchor_connectivity(candidate_ids, user_id, db) -> Dict[str, float]
    get_edge_explanation(item_a_id, item_b_id, user_id, db) -> Dict
    set_user_override(item_a_id, item_b_id, user_id, composite, db) -> None
"""

import logging

import numpy as np
from psycopg2.extras import execute_batch, execute_values

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Composite weights — single source of truth.
# When a cold-start dimension is 0.0 its weight is redistributed across
# the remaining active dimensions by compute_composite().
# ---------------------------------------------------------------------------
COMPOSITE_WEIGHTS: dict[str, float] = {
    "tone_compat": 0.15,
    "formality_compat": 0.15,
    "pattern_compat": 0.12,
    "boldness_compat": 0.08,
    "visual_similarity": 0.12,
    "style_fit": 0.13,
    "occasion_overlap": 0.15,
    "co_occurrence": 0.10,
}

# Dimensions that start at 0.0 when data is unavailable.
# Excluded from the composite (and their weight redistributed) until non-zero.
COLD_START_DIMENSIONS: set[str] = {"co_occurrence", "occasion_overlap"}

# Co-occurrence signal increments per user action.
# Positive signals use diminishing returns (scaled by remaining headroom);
# negative signals apply at full strength.
# Eval plan: after 4-6 weeks of TestFlight data, compare average outfit
# scores for users with >20 co-occurrence updates vs. those without.
# If the delta is <0.5 points, increase save/like magnitudes; if saturation
# (co_occurrence >= 0.95) exceeds 15% of edges, decrease them.
CO_OCCURRENCE_INCREMENTS: dict[str, float] = {
    "save": 0.10,  # real-world wear — strongest positive signal
    "like": 0.05,  # aspirational / favorited
    "reject": -0.03,  # mild negative (delete or low rating)
}

# Minimum number of cross-layer edges a user's graph must have before
# graph-based boosts are applied in outfit generation.  Below this
# threshold the graph is too sparse to carry meaningful signal and
# the boost would add near-constant noise to every candidate.
MIN_GRAPH_EDGES_FOR_BOOST: int = 8


# ---------------------------------------------------------------------------
# Composite scoring
# ---------------------------------------------------------------------------


def compute_composite(edge: dict[str, float]) -> float:
    """
    Weighted composite of all active dimensions.

    Cold-start dimensions (co_occurrence, occasion_overlap) are excluded
    when 0.0 and their weight redistributed proportionally. This ensures
    new users always get a 0.0–1.0 composite, not an artificial cap of 0.90.
    """
    excluded = {k for k in COLD_START_DIMENSIONS if edge.get(k, 0.0) == 0.0}
    active = {k: v for k, v in COMPOSITE_WEIGHTS.items() if k not in excluded}
    total = sum(active.values())
    if total == 0:
        return 0.0
    return sum(edge.get(k, 0.0) * (w / total) for k, w in active.items())


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _cosine(a: list[float], b: list[float]) -> float:
    """L2-normalised dot product. Returns 0.5 on zero-vector input."""
    va = np.array(a, dtype=np.float32)
    vb = np.array(b, dtype=np.float32)
    na, nb = np.linalg.norm(va), np.linalg.norm(vb)
    if na == 0 or nb == 0:
        return 0.5
    return float(np.clip(np.dot(va / na, vb / nb), 0.0, 1.0))


def _parse_emb(raw) -> list[float] | None:
    """
    Normalise an embedding from whatever form the DB returns.
    Handles: list/tuple of floats, JSON string '[0.1, ...]',
    numpy arrays, and psycopg2 array strings.
    Returns None if the value is falsy or cannot be parsed.
    """
    if raw is None:
        return None
    if isinstance(raw, (list, tuple)) and raw:
        try:
            return [float(x) for x in raw]
        except (TypeError, ValueError):
            return None
    if isinstance(raw, np.ndarray):
        return raw.tolist()
    if isinstance(raw, str):
        try:
            import json

            parsed = json.loads(raw)
            return [float(x) for x in parsed]
        except Exception:
            pass
        # psycopg2 vector string: '{0.1,0.2,...}'
        try:
            stripped = raw.strip().lstrip("{[").rstrip("}]")
            return [float(x) for x in stripped.split(",") if x.strip()]
        except Exception:
            return None
    return None


def _parse_occasions(item: dict) -> set[str]:
    """Parse occasion tags from semantic_data, tolerating list or string."""
    sd = item.get("semantic_data") or {}
    raw = sd.get("occasions") or sd.get("occasion")
    if isinstance(raw, list):
        return {o.strip().lower() for o in raw if o}
    if isinstance(raw, str) and raw:
        return {o.strip().lower() for o in raw.split(",") if o.strip()}
    return set()


# ---------------------------------------------------------------------------
# Edge computation
# ---------------------------------------------------------------------------


def compute_edge(
    item_a: dict,
    item_b: dict,
    style_dna: dict | None = None,
) -> dict[str, float]:
    """
    Compute all compatibility dimensions between two items.

    Args:
        item_a, item_b: Full item dicts (closet_items row with semantic_data).
        style_dna: Optional dict with 'embedding' key (List[float]).

    Returns:
        Edge dict with all 8 dimension scores + composite_score,
        plus metadata: item_a_id, item_b_id, user_id, layer_a, layer_b, same_layer.
    """
    from methods.generation import calculate_item_boldness, infer_formality_from_semantics
    from services.computer_vision import tones_compatible

    sem_a = item_a.get("semantic_data") or {}
    sem_b = item_b.get("semantic_data") or {}

    layer_a = item_a.get("layer_position") or ""
    layer_b = item_b.get("layer_position") or ""
    same_layer = bool(layer_a and layer_b and layer_a == layer_b)

    # ---- tone_compat -------------------------------------------------------
    tone_a = (sem_a.get("tone") or sem_a.get("color_tone") or item_a.get("color_tone") or "neutral").lower()
    tone_b = (sem_b.get("tone") or sem_b.get("color_tone") or item_b.get("color_tone") or "neutral").lower()
    tone_compat = 1.0 if tones_compatible(tone_a, tone_b) else 0.0

    # ---- formality_compat --------------------------------------------------
    f_a = infer_formality_from_semantics(sem_a)
    f_b = infer_formality_from_semantics(sem_b)
    formality_compat = float(1.0 - min(abs(f_a - f_b) / 10.0, 1.0))

    # ---- pattern_compat ----------------------------------------------------
    pattern_a = (sem_a.get("pattern") or "").lower()
    pattern_b = (sem_b.get("pattern") or "").lower()
    PATTERNED = {
        "stripes",
        "floral",
        "plaid",
        "checkered",
        "graphic",
        "print",
        "geometric",
        "abstract",
        "animal",
        "paisley",
    }
    a_patterned = any(p in pattern_a for p in PATTERNED)
    b_patterned = any(p in pattern_b for p in PATTERNED)
    if a_patterned and b_patterned:
        pattern_compat = 0.3  # both patterned — high clash risk
    elif a_patterned or b_patterned:
        pattern_compat = 0.7  # one patterned — mild risk
    else:
        pattern_compat = 1.0  # neither patterned — safe

    # ---- boldness_compat ---------------------------------------------------
    bold_a = calculate_item_boldness(item_a)
    bold_b = calculate_item_boldness(item_b)
    # Average per-dimension clash: same-dimension bold clash = 0, different = 1
    dims = ["color", "pattern", "silhouette", "material"]
    dim_scores = []
    for d in dims:
        va, vb = bold_a.get(d, 0.0), bold_b.get(d, 0.0)
        # Both bold in same dimension = clash (low score)
        if va >= 0.7 and vb >= 0.7:
            dim_scores.append(0.2)
        else:
            dim_scores.append(1.0)
    boldness_compat = float(sum(dim_scores) / len(dim_scores))

    # ---- visual_similarity -------------------------------------------------
    emb_a = _parse_emb(item_a.get("image_embedding"))
    emb_b = _parse_emb(item_b.get("image_embedding"))
    if emb_a and emb_b:
        raw_cosine = _cosine(emb_a, emb_b)
        # Same-layer pairs: invert — visually distinct items serve different
        # outfit roles and are more "compatible" than near-identical ones.
        visual_similarity = float(1.0 - raw_cosine if same_layer else raw_cosine)
    else:
        visual_similarity = 0.5  # neutral when embeddings missing

    # ---- style_fit ---------------------------------------------------------
    style_fit = 0.5  # neutral default
    if style_dna:
        dna_emb = _parse_emb(style_dna.get("embedding"))
        if dna_emb and emb_a and emb_b:
            align_a = _cosine(emb_a, dna_emb)
            align_b = _cosine(emb_b, dna_emb)
            style_fit = float(min(align_a, align_b))

    # ---- occasion_overlap --------------------------------------------------
    occ_a = _parse_occasions(item_a)
    occ_b = _parse_occasions(item_b)
    if occ_a and occ_b:
        union = occ_a | occ_b
        intersection = occ_a & occ_b
        occasion_overlap = float(len(intersection) / len(union))
    else:
        occasion_overlap = 0.0  # sentinel — excluded from composite

    # ---- co_occurrence starts at 0.0 --------------------------------------
    co_occurrence = 0.0

    edge: dict[str, float] = {
        "tone_compat": tone_compat,
        "formality_compat": formality_compat,
        "pattern_compat": pattern_compat,
        "boldness_compat": boldness_compat,
        "visual_similarity": visual_similarity,
        "style_fit": style_fit,
        "occasion_overlap": occasion_overlap,
        "co_occurrence": co_occurrence,
    }
    edge["composite_score"] = compute_composite(edge)

    # Canonical ordering: smaller UUID string first
    id_a = str(item_a["item_id"])
    id_b = str(item_b["item_id"])
    if id_a > id_b:
        id_a, id_b = id_b, id_a
        layer_a, layer_b = layer_b, layer_a

    edge.update(
        {
            "item_a_id": id_a,
            "item_b_id": id_b,
            "user_id": str(item_a.get("user_id", "")),
            "layer_a": layer_a or None,
            "layer_b": layer_b or None,
            "same_layer": same_layer,
        }
    )
    return edge


def compute_edges_for_item(
    new_item: dict,
    existing_items: list[dict],
    style_dna: dict | None = None,
) -> list[dict]:
    """Compute edges between new_item and every item in existing_items."""
    edges = []
    for other in existing_items:
        try:
            edges.append(compute_edge(new_item, other, style_dna))
        except Exception as e:
            logger.warning(
                f"Edge computation failed for pair "
                f"{str(new_item.get('item_id', ''))[:8]} ↔ "
                f"{str(other.get('item_id', ''))[:8]}: {e}"
            )
    return edges


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


def store_edges(edges: list[dict], db) -> None:
    """
    Upsert edges into item_compatibility.
    Skips edges where user_override = TRUE (protects explicit user preferences).
    """
    if not edges:
        return

    rows = [
        (
            e["item_a_id"],
            e["item_b_id"],
            e["user_id"],
            e["tone_compat"],
            e["formality_compat"],
            e["pattern_compat"],
            e["boldness_compat"],
            e["visual_similarity"],
            e["style_fit"],
            e["occasion_overlap"],
            e["co_occurrence"],
            e["composite_score"],
            e.get("layer_a"),
            e.get("layer_b"),
            e.get("same_layer", False),
        )
        for e in edges
    ]

    with db.get_connection() as conn:
        cursor = conn.cursor()
        execute_values(
            cursor,
            """
            INSERT INTO item_compatibility (
                item_a_id, item_b_id, user_id,
                tone_compat, formality_compat, pattern_compat,
                boldness_compat, visual_similarity, style_fit,
                occasion_overlap, co_occurrence, composite_score,
                layer_a, layer_b, same_layer
            ) VALUES %s
            ON CONFLICT (item_a_id, item_b_id)
            DO UPDATE SET
                tone_compat      = EXCLUDED.tone_compat,
                formality_compat = EXCLUDED.formality_compat,
                pattern_compat   = EXCLUDED.pattern_compat,
                boldness_compat  = EXCLUDED.boldness_compat,
                visual_similarity = EXCLUDED.visual_similarity,
                style_fit        = EXCLUDED.style_fit,
                occasion_overlap = EXCLUDED.occasion_overlap,
                composite_score  = EXCLUDED.composite_score,
                layer_a          = EXCLUDED.layer_a,
                layer_b          = EXCLUDED.layer_b,
                same_layer       = EXCLUDED.same_layer,
                updated_at       = NOW()
            WHERE item_compatibility.user_override = FALSE
        """,
            rows,
            template=(
                "(%s::uuid, %s::uuid, %s::uuid, "
                "%s::real, %s::real, %s::real, %s::real, %s::real, %s::real, "
                "%s::real, %s::real, %s::real, "
                "%s, %s, %s)"
            ),
        )
    logger.debug(f"Stored {len(edges)} compatibility edges")


# ---------------------------------------------------------------------------
# Style-fit recomputation (triggered on Pinterest sync / reference upload)
# ---------------------------------------------------------------------------


def recompute_style_fit(
    user_id: str,
    style_dna_embedding: list[float],
    db,
) -> int:
    """
    Recompute style_fit + composite for all non-overridden edges of a user.
    Uses a single batch UPDATE — 1 read + 1 write round-trip regardless of
    closet size.

    Returns number of edges updated.
    """
    items = db.get_user_items(user_id, lifecycle_states=["ACTIVE"], include_embeddings=True)

    style_vec = np.array(style_dna_embedding, dtype=np.float32)
    style_norm = np.linalg.norm(style_vec)
    if style_norm > 0:
        style_vec = style_vec / style_norm

    item_alignments: dict[str, float] = {}
    for item in items:
        emb = _parse_emb(item.get("image_embedding"))
        if emb:
            emb_vec = np.array(emb, dtype=np.float32)
            emb_norm = np.linalg.norm(emb_vec)
            cosine_sim = float(np.dot(emb_vec / emb_norm, style_vec)) if emb_norm > 0 else 0.5
            item_alignments[str(item["item_id"])] = float(np.clip(cosine_sim, 0.0, 1.0))
        else:
            item_alignments[str(item["item_id"])] = 0.5

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT item_a_id, item_b_id,
                   tone_compat, formality_compat, pattern_compat,
                   boldness_compat, visual_similarity,
                   occasion_overlap, co_occurrence
            FROM item_compatibility
            WHERE user_id = %s AND user_override = FALSE
        """,
            (user_id,),
        )
        rows = cursor.fetchall()

        if not rows:
            return 0

        updates = []
        for row in rows:
            a_id, b_id = str(row["item_a_id"]), str(row["item_b_id"])
            new_fit = float(np.clip(min(item_alignments.get(a_id, 0.5), item_alignments.get(b_id, 0.5)), 0.0, 1.0))
            edge = dict(row)
            edge["style_fit"] = new_fit
            new_composite = compute_composite(edge)
            updates.append((new_fit, new_composite, a_id, b_id))

        execute_values(
            cursor,
            """
            UPDATE item_compatibility AS ic
            SET style_fit       = v.new_fit,
                composite_score = v.new_composite,
                updated_at      = NOW()
            FROM (VALUES %s) AS v(new_fit, new_composite, a_id, b_id)
            WHERE ic.item_a_id = v.a_id::uuid
              AND ic.item_b_id = v.b_id::uuid
        """,
            updates,
            template="(%s::real, %s::real, %s, %s)",
        )

    logger.info(f"Recomputed style_fit for {len(updates)} edges (user {user_id[:8]})")
    return len(updates)


# ---------------------------------------------------------------------------
# Co-occurrence feedback (triggered on outfit save / like / reject)
# ---------------------------------------------------------------------------


def update_co_occurrence(outfit_id: str, action: str, db, user_id: str | None = None) -> int:
    """
    Update co_occurrence edge weights for all item pairs in an outfit.

    Args:
        outfit_id: The outfit being acted on.
        action:    'save' | 'like' | 'reject'
        db:        ClosetDatabase instance.
        user_id:   Owner of the outfit (filters edges to the right user).

    Returns:
        Number of edges updated.
    """
    items = db.get_outfit_items_with_roles(outfit_id)
    item_ids = [str(i["item_id"]) for i in items]
    if len(item_ids) < 2:
        return 0

    # Resolve user_id from outfit if not supplied
    if user_id is None:
        try:
            with db.get_connection() as _conn:
                _cur = _conn.cursor()
                _cur.execute("SELECT user_id FROM outfits WHERE outfit_id = %s", (outfit_id,))
                _row = _cur.fetchone()
                if _row:
                    user_id = str(_row["user_id"])
        except Exception:
            pass

    pairs = []
    for i in range(len(item_ids)):
        for j in range(i + 1, len(item_ids)):
            a, b = sorted([item_ids[i], item_ids[j]])
            pairs.append((a, b))

    delta = CO_OCCURRENCE_INCREMENTS.get(action, 0.0)
    if delta == 0.0:
        return 0

    # Build explicit OR conditions for each pair — safe and unambiguous
    conditions = " OR ".join("(item_a_id = %s::uuid AND item_b_id = %s::uuid)" for _ in pairs)
    flat_pair_params = [val for a, b in pairs for val in (a, b)]

    user_filter = ""
    user_params: list = []
    if user_id:
        user_filter = "AND user_id = %s::uuid"
        user_params = [user_id]

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"""
            SELECT item_a_id, item_b_id,
                   tone_compat, formality_compat, pattern_compat,
                   boldness_compat, visual_similarity, style_fit,
                   occasion_overlap, co_occurrence
            FROM item_compatibility
            WHERE ({conditions})
              {user_filter}
              AND user_override = FALSE
        """,
            flat_pair_params + user_params,
        )
        rows = cursor.fetchall()

        if not rows:
            return 0

        updates = []
        for row in rows:
            edge = dict(row)
            current_co = float(edge["co_occurrence"])
            if delta > 0:
                # Diminishing returns: scale positive increments by remaining headroom.
                # Prevents rapid triple-stacking (save+like+5★) from saturating a pair
                # in one session, and ensures pairs asymptotically approach 1.0 rather
                # than hitting the ceiling after a handful of interactions.
                #   co=0.0 → full delta  (0.10 × 1.0 = 0.10)
                #   co=0.5 → half delta  (0.10 × 0.5 = 0.05)
                #   co=0.9 → 10% delta   (0.10 × 0.1 = 0.01)
                effective_delta = delta * (1.0 - current_co)
            else:
                # Negative signals (reject) always apply at full strength — you want
                # a dislike to register even on a highly-worn pair.
                effective_delta = delta
            new_co = float(np.clip(current_co + effective_delta, 0.0, 1.0))
            edge["co_occurrence"] = new_co
            new_composite = compute_composite(edge)
            updates.append((new_co, new_composite, str(row["item_a_id"]), str(row["item_b_id"])))

        execute_batch(
            cursor,
            """
            UPDATE item_compatibility
            SET co_occurrence  = %s,
                composite_score = %s,
                updated_at      = NOW()
            WHERE item_a_id = %s::uuid AND item_b_id = %s::uuid
        """,
            updates,
        )

    logger.debug(
        f"Updated co_occurrence for {len(updates)} edges (outfit {outfit_id[:8]}, user={str(user_id)[:8] if user_id else 'unknown'}, action={action})"
    )
    return len(updates)


# ---------------------------------------------------------------------------
# Read path — graph queries
# ---------------------------------------------------------------------------


def get_top_partners(
    item_id: str,
    user_id: str,
    db,
    layer: str | None = None,
    k: int = 10,
) -> list[dict]:
    """
    Get the top-k most compatible items for item_id, optionally filtered
    by target layer slot. Used by suggest_complementary_items().
    """
    with db.get_connection() as conn:
        cursor = conn.cursor()

        if layer:
            cursor.execute(
                """
                SELECT
                    CASE WHEN ic.item_a_id = %s::uuid THEN ic.item_b_id ELSE ic.item_a_id END AS partner_id,
                    CASE WHEN ic.item_a_id = %s::uuid THEN ic.layer_b   ELSE ic.layer_a   END AS partner_layer,
                    ic.composite_score
                FROM item_compatibility ic
                JOIN closet_items ci
                  ON ci.item_id = CASE WHEN ic.item_a_id = %s::uuid THEN ic.item_b_id ELSE ic.item_a_id END
                WHERE (ic.item_a_id = %s::uuid OR ic.item_b_id = %s::uuid)
                  AND ic.user_id = %s::uuid
                  AND ci.lifecycle_state = 'ACTIVE'
                  AND (
                    (ic.item_a_id = %s::uuid AND ic.layer_b = %s)
                    OR (ic.item_b_id = %s::uuid AND ic.layer_a = %s)
                  )
                ORDER BY ic.composite_score DESC
                LIMIT %s
            """,
                (item_id, item_id, item_id, item_id, item_id, user_id, item_id, layer, item_id, layer, k),
            )
        else:
            cursor.execute(
                """
                SELECT
                    CASE WHEN ic.item_a_id = %s::uuid THEN ic.item_b_id ELSE ic.item_a_id END AS partner_id,
                    CASE WHEN ic.item_a_id = %s::uuid THEN ic.layer_b   ELSE ic.layer_a   END AS partner_layer,
                    ic.composite_score
                FROM item_compatibility ic
                JOIN closet_items ci
                  ON ci.item_id = CASE WHEN ic.item_a_id = %s::uuid THEN ic.item_b_id ELSE ic.item_a_id END
                WHERE (ic.item_a_id = %s::uuid OR ic.item_b_id = %s::uuid)
                  AND ic.user_id = %s::uuid
                  AND ci.lifecycle_state = 'ACTIVE'
                ORDER BY ic.composite_score DESC
                LIMIT %s
            """,
                (item_id, item_id, item_id, item_id, item_id, user_id, k),
            )

        rows = cursor.fetchall()

    if not rows:
        return []

    # Batch-fetch all partner items in one query — avoids N individual get_item() calls.
    partner_ids = [str(r["partner_id"]) for r in rows]
    items_map = db.get_items_batch(partner_ids)
    results = []
    for row in rows:
        item = items_map.get(str(row["partner_id"]))
        if item:
            item["_compatibility_score"] = float(row["composite_score"])
            item["_partner_layer"] = row.get("partner_layer")
            results.append(item)
    return results


def get_compatible_items(
    item_ids: list[str],
    user_id: str,
    target_layer: str,
    db,
    k: int = 5,
) -> list[dict]:
    """
    Get top-k items in target_layer that are compatible with ALL items in item_ids.
    Returns items ranked by average composite_score across all pairs.
    Used by generation pre-filter.
    """
    if not item_ids:
        return []

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                sub.candidate_id,
                sub.avg_score,
                sub.pair_count
            FROM (
                SELECT
                    CASE WHEN ic.item_a_id = ANY(%s::uuid[]) THEN ic.item_b_id ELSE ic.item_a_id END AS candidate_id,
                    AVG(ic.composite_score) AS avg_score,
                    COUNT(*) AS pair_count
                FROM item_compatibility ic
                WHERE (ic.item_a_id = ANY(%s::uuid[]) OR ic.item_b_id = ANY(%s::uuid[]))
                  AND ic.user_id = %s::uuid
                  AND (
                    (ic.item_a_id = ANY(%s::uuid[]) AND ic.layer_b = %s)
                    OR (ic.item_b_id = ANY(%s::uuid[]) AND ic.layer_a = %s)
                  )
                GROUP BY candidate_id
            ) sub
            JOIN closet_items ci ON ci.item_id = sub.candidate_id
            WHERE ci.lifecycle_state = 'ACTIVE'
            ORDER BY sub.avg_score DESC
            LIMIT %s
        """,
            (item_ids, item_ids, item_ids, user_id, item_ids, target_layer, item_ids, target_layer, k),
        )
        rows = cursor.fetchall()

    if not rows:
        return []

    # Batch-fetch all candidate items in one query — avoids N individual get_item() calls.
    candidate_ids = [str(r["candidate_id"]) for r in rows]
    items_map = db.get_items_batch(candidate_ids)
    results = []
    for row in rows:
        item = items_map.get(str(row["candidate_id"]))
        if item:
            item["_graph_boost"] = float(row["avg_score"])
            results.append(item)
    return results


def get_anchor_connectivity(
    candidate_ids: list[str],
    user_id: str,
    db,
) -> dict[str, float]:
    """
    For each candidate item, return its average cross-layer composite_score.
    Items with higher connectivity make better anchors (more compatible partners
    available across other layer slots).
    """
    if not candidate_ids:
        return {}

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                CASE WHEN item_a_id = ANY(%s::uuid[]) THEN item_a_id ELSE item_b_id END AS anchor_id,
                AVG(composite_score) AS avg_score
            FROM item_compatibility
            WHERE (item_a_id = ANY(%s::uuid[]) OR item_b_id = ANY(%s::uuid[]))
              AND user_id = %s::uuid
              AND same_layer = FALSE
            GROUP BY anchor_id
        """,
            (candidate_ids, candidate_ids, candidate_ids, user_id),
        )
        rows = cursor.fetchall()

    return {str(row["anchor_id"]): float(row["avg_score"]) for row in rows}


def get_orphan_items(
    user_id: str,
    db,
    threshold: float = 0.3,
) -> list[str]:
    """
    Return item_ids where the average composite_score across all edges is
    below threshold — items with no strong compatible partners.
    """
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT item_id, AVG(avg_score) AS avg_score
            FROM (
                SELECT item_a_id AS item_id, AVG(composite_score) AS avg_score
                FROM item_compatibility
                WHERE user_id = %s::uuid
                GROUP BY item_a_id
                UNION ALL
                SELECT item_b_id AS item_id, AVG(composite_score) AS avg_score
                FROM item_compatibility
                WHERE user_id = %s::uuid
                GROUP BY item_b_id
            ) sub
            GROUP BY item_id
            HAVING AVG(avg_score) < %s
        """,
            (user_id, user_id, threshold),
        )
        rows = cursor.fetchall()
    return [str(row["item_id"]) for row in rows]


def get_connectivity_stats(user_id: str, db) -> dict:
    """Aggregate graph statistics for a user."""
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                COUNT(*) AS total_edges,
                AVG(composite_score) AS avg_score,
                MIN(composite_score) AS min_score,
                MAX(composite_score) AS max_score,
                COUNT(CASE WHEN composite_score < 0.3 THEN 1 END) AS weak_edges
            FROM item_compatibility
            WHERE user_id = %s::uuid
        """,
            (user_id,),
        )
        row = cursor.fetchone()
    if not row:
        return {"total_edges": 0, "avg_score": 0.0, "weak_edges": 0}
    return dict(row)


def get_most_versatile_items(
    user_id: str,
    db,
    k: int = 5,
) -> list[dict]:
    """
    Return the top-k most versatile items — those with the highest degree
    (most edges) and highest average composite score in the compatibility graph.

    Items that pair well with many other items are the most versatile wardrobe pieces.
    """
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT item_id, COUNT(*) AS edge_count, AVG(composite_score) AS avg_score
            FROM (
                SELECT item_a_id AS item_id, composite_score
                FROM item_compatibility
                WHERE user_id = %s::uuid
                UNION ALL
                SELECT item_b_id AS item_id, composite_score
                FROM item_compatibility
                WHERE user_id = %s::uuid
            ) sub
            GROUP BY item_id
            ORDER BY edge_count DESC, avg_score DESC
            LIMIT %s
        """,
            (user_id, user_id, k),
        )
        rows = cursor.fetchall()

    if not rows:
        return []

    # Batch-fetch full item details
    item_ids = [str(row["item_id"]) for row in rows]
    items_map = db.get_items_batch(item_ids)

    results = []
    for row in rows:
        item = items_map.get(str(row["item_id"]))
        if item:
            item["_edge_count"] = int(row["edge_count"])
            item["_avg_compatibility"] = float(row["avg_score"])
            results.append(item)

    return results


# ---------------------------------------------------------------------------
# Eura-facing features
# ---------------------------------------------------------------------------


def get_edge_explanation(
    item_a_id: str,
    item_b_id: str,
    user_id: str,
    db,
) -> dict:
    """
    Return human-readable reasons why two items are compatible,
    based on raw edge dimension scores.
    """
    a_id, b_id = sorted([item_a_id, item_b_id])
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT * FROM item_compatibility
            WHERE item_a_id = %s::uuid AND item_b_id = %s::uuid AND user_id = %s::uuid
        """,
            (a_id, b_id, user_id),
        )
        row = cursor.fetchone()

    if not row:
        return {"explanation": "No compatibility data yet."}

    edge = dict(row)

    DIMENSION_REASONS = {
        "tone_compat": "Their colors are tonally harmonious",
        "formality_compat": "Matched formality level — neither overdressed nor underdressed",
        "pattern_compat": "No pattern clash — clean visual balance",
        "boldness_compat": "Balanced visual intensity — one doesn't overpower the other",
        "visual_similarity": "Visually cohesive — they look like they belong together",
        "style_fit": "Both align with your personal style profile",
        "occasion_overlap": "Both work for the same kinds of occasions",
        "co_occurrence": "You've worn these together before and liked the result",
    }

    # Top contributing dimensions (score > 0.6)
    scored = [(k, edge.get(k, 0.0)) for k in DIMENSION_REASONS if edge.get(k, 0.0) > 0.6]
    scored.sort(key=lambda x: x[1], reverse=True)
    top = scored[:3]

    return {
        "composite_score": float(edge["composite_score"]),
        "top_dimensions": [(k, round(v, 3)) for k, v in top],
        "reasons": [DIMENSION_REASONS[k] for k, _ in top],
    }


def set_user_override(
    item_a_id: str,
    item_b_id: str,
    user_id: str,
    db,
    composite: float = 0.0,
) -> None:
    """
    Explicitly set an edge's composite_score and lock it from recomputation.

    composite=0.0  → "never pair these"
    composite=1.0  → "always consider these together"
    """
    a_id, b_id = sorted([item_a_id, item_b_id])
    with db.get_connection() as conn:
        cursor = conn.cursor()
        # UPSERT: if the edge doesn't exist yet (e.g. edge computation failed on
        # upload, or items were never worn together), create a minimal stub with
        # the override score rather than silently no-oping.
        cursor.execute(
            """
            INSERT INTO item_compatibility
                (item_a_id, item_b_id, user_id, composite_score, user_override, updated_at)
            VALUES (%s::uuid, %s::uuid, %s::uuid, %s, TRUE, NOW())
            ON CONFLICT (item_a_id, item_b_id) DO UPDATE
            SET composite_score = EXCLUDED.composite_score,
                user_override   = TRUE,
                updated_at      = NOW()
        """,
            (a_id, b_id, user_id, float(composite)),
        )


# ---------------------------------------------------------------------------
# Context-weighted boost (used by generation pre-filter)
# ---------------------------------------------------------------------------


def compute_context_boost(edges: dict[str, float], targets: dict) -> float:
    """
    Compute a graph boost score using raw edge dimensions weighted by
    generation context such that formal targets favour formality_compat
    more heavily and casual targets favour boldness / visual dimensions.

    edges:   raw edge dimension dict for a single candidate
    targets: generation target dict (may contain 'formality' key, 1-10)
    """
    if not edges:
        return 0.5  # neutral — no graph data

    weights = dict(COMPOSITE_WEIGHTS)
    formality_target = targets.get("formality", 5)
    if formality_target >= 7:
        weights["formality_compat"] += 0.10
        weights["tone_compat"] += 0.05
    elif formality_target <= 3:
        weights["boldness_compat"] += 0.05
        weights["visual_similarity"] += 0.05

    # Same cold-start exclusion as compute_composite
    excluded = {k for k in COLD_START_DIMENSIONS if edges.get(k, 0.0) == 0.0}
    active = {k: v for k, v in weights.items() if k not in excluded}
    total = sum(active.values())
    if total == 0:
        return 0.5
    return sum(edges.get(k, 0.5) * (w / total) for k, w in active.items())
