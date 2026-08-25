"""update_profile_from_images — the feed's input primitive (plan §2.4 Stage 5, CD #289).

An active, product-shaped operation that REPLACES the passive `profile_from_db` split:

  (1) INGEST half — each image runs the real seen-capture path (extract -> embed -> dedup ->
      add_seen_item), writing durable `source='seen'` rows to `closet_items` that coaching ALSO
      reads. `images=[]` is the degenerate PURE-PROJECTION case (the old `profile_from_db`): the
      episode captures ONCE pre-coaching, then re-projects at feed time with `images=[]` so it
      reflects live DB state without re-running CV.
  (2) PROJECTION half — read the LIVE DB and return the need-generator-shaped profile: `gender` +
      `taste_identity` (flattened JSONB dict -> the string need-gen consumes) + `preferences` +
      `rejections` + `owns` (= ACTIVE closet rows, both captured seen rows and any seeded heard).

Product-clean + injectable (segmenter / embed / insert seams via `ingest_deps`; DB reads via a
`ProfileReader`), same discipline as `extract_seen_items`. Works on a BLANK base (taste "" + owns
= seen rows only) OR an ONBOARDED base (taste enriched with seen wardrobe) — the blank-vs-onboarded
axis. Two designed-in fixes (CD #289): a `{color} {subcategory}` fallback when a captured row's
`name` is NULL (parked bug ii — never silently dropped, so gap-suppression still fires), and the
owns line is the ONLY thing the projection composes (structured closet-awareness matching lives in
the grader, never on name tokens).

GRADUATION GATE (CD #289, product-path only, NOT a harness blocker): before this graduates to a
product primitive the owned-write must be INTENT-GATED — fire only on rating/coaching intents,
SUPPRESS on shop_for_item / buy-decision / find-similar-from-photo, else a store item being decided
on persists as owned. Moot for the harness (sourced photos are owned by construction).
"""

from __future__ import annotations

from typing import Any, Protocol

from services.closet.extract import extract_seen_items
from services.closet.persist import persist_seen_item
from services.mart.garment_vocab import normalize_gender

# Sub-budget for `user_style_dna.style_preferences` terms folded into the preference lane
# (finding #5). Standalone bound: it caps how many style_dna STYLE terms append to `preferences`
# so a pathological style_preferences blob can't flood the need-gen prompt or crowd out any
# conversation-sourced preferences the reader supplies. (It was previously derived from a
# `conversational_entries` read cap; that read is gone — `read_preferences` no longer touches
# that table, see `DbProfileReader.read_preferences` — so this is now a plain constant.)
STYLE_PREFERENCES_CAP = 20

# Recency window for the conversation-derived signal pipe (Wave 3 item ③): `read_preferences` and
# `read_rejections` read the most-recent N `distilled_sessions` rows' `preference_facts` +
# `taste_signals`. A WINDOW, not a ranking — pipe only, no weighting/decay (#327 owns any scoring).
DISTILLED_SESSION_WINDOW = 10


# --------------------------------------------------------------------------- #
# Pure projection helpers (unit-tested directly)                              #
# --------------------------------------------------------------------------- #
def flatten_taste_identity(taste: Any) -> str:
    """`users.taste_identity` is JSONB (a dict) but need_generator consumes a plain STRING
    (`personas.profile()` shape). Flatten to the anchor phrase; "" when absent/blank (the blank
    base) so `build_generation_prompt` renders byte-identically to a taste-less persona."""
    if isinstance(taste, str):
        return taste.strip()
    if isinstance(taste, dict):
        for key in ("synthesized_anchor", "user_phrasing", "practical", "aspirational"):
            val = taste.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def extract_taste_tags(taste: Any) -> dict[str, Any]:
    """The OTHER half of `users.taste_identity` — the resolved brand-graph tags and their confidence.

    R4 Pass B (B1). `flatten_taste_identity` above collapses the JSONB to its anchor STRING, and
    `resolved_taste_tags` / `tag_confidence` live in that same blob, written by
    `controller/taste_context.py` and merged confidence-monotonically by `upsert_taste_identity`.
    Nothing copied them out, so `profile["resolved_taste_tags"]` was absent for every real user and
    three shipped consumers had never executed in production:

      - `mart_factory._select` tier 1 (which looks are even resolved)
      - `feed_blend.assemble_blend(cold_tags=...)` — the ENTIRE cold-start look term, i.e. the one
        channel designed for a user with no ledger, multiplying an empty set since it shipped
      - the Shopify local-index lane gate tier 1 (`services/shopify/query.py`), which has always
        fallen through to tier 2 `_parse_taste`

    Corroborated on the artifacts before the fix: every surviving arc report renders
    `local {... tier {parse_taste 7}}` — all seven needs on tier 2, every drop, every persona.

    RETURNS A PATCH, NOT A VALUE, and is applied with `**` so a user carrying no tags produces a
    profile dict with the same KEYS as before. That contract is load-bearing rather than tidy: the
    harness hashes the profile dict for its session key (`personas.profile()` documents the same
    constraint), and `need_generator._coerce_need` only stamps `user_context` when the keys are
    present, so an unconditional `None` would move every existing measurement.

    Tags are returned verbatim — validation (vocabulary check, casing, cap) already lives in
    `taste_context._clean_taste_tags` on the WRITE side, and duplicating it here would give two
    answers to one question."""
    if not isinstance(taste, dict):
        return {}
    tags = [t.strip() for t in (taste.get("resolved_taste_tags") or []) if isinstance(t, str) and t.strip()]
    if not tags:
        # An explicit `[]` means "the extraction ran and resolved nothing", which is different from
        # "no extraction yet" — but both leave every consumer with nothing to read, so neither earns
        # a key. Confidence without tags is meaningless, so it does not travel alone.
        return {}
    conf = taste.get("tag_confidence")
    return {"resolved_taste_tags": tags, "tag_confidence": float(conf) if isinstance(conf, (int, float)) else 0.0}


def _dedup_ci(terms: Any) -> list[str]:
    """Case-insensitive dedup preserving first-seen order; drops blanks and non-str members.
    First-seen wins, so the original casing of the earliest occurrence is kept."""
    seen: set[str] = set()
    out: list[str] = []
    for t in terms or []:
        if not isinstance(t, str):
            continue
        s = t.strip()
        if not s:
            continue
        key = s.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return out


def _as_json_list(value: Any) -> list:
    """JSONB columns normally arrive already parsed (psycopg2's default typecaster). Be defensive:
    return a list unchanged, parse a JSON-string into a list, treat anything else as empty. Never
    raises."""
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        import json

        try:
            parsed = json.loads(value)
        except (ValueError, TypeError):
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def _iter_str_leaves(value: Any) -> list[str]:
    """Flatten a JSONB blob (list | dict | str | scalar | None) into its non-blank string leaves,
    recursing into nested lists/dicts. `user_style_dna.style_preferences` / `color_preferences`
    are DICTs in the schema (migration 009), but the reader is defensive: a list, a bare scalar,
    or None must not raise. Sub-lane selection happens in `_select_lanes` BEFORE this runs.
    Non-str scalars (int/float/bool) and None are skipped."""
    out: list[str] = []

    def walk(v: Any) -> None:
        if isinstance(v, str):
            s = v.strip()
            if s:
                out.append(s)
        elif isinstance(v, dict):
            for sub in v.values():
                walk(sub)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)
        # int / float / bool / None -> not a term, skip

    walk(value)
    return out


# Sub-lanes of `user_style_dna.style_preferences` that hold TERM-like values (migration 009).
# An ALLOWLIST, not a denylist: a new key added to the JSONB must not silently leak into the
# need-gen prompt. Deliberately excluded:
#   - `style_trajectory` — a prose narrative ("started new job, wants more polished looks");
#     injecting a sentence as a preference term is noise, not taste.
#   - `formality_range`  — a RANGE ({"low": "casual", "high": "smart_casual"}), a different axis.
#     Flattening it would assert "casual" and "smart_casual" as style preferences.
#   - `style_notes` / `overall_style` / `style_keywords` — PROSE or taste ANCHORS, not term lists.
# `aesthetic_references` (cultural/era anchors: "90s hip-hop", "Japanese workwear") IS a term lane:
# Pinterest onboarding is the only writer today (PR B) and coaching had nowhere else to route them.
STYLE_TERM_LANES = (
    "fit_preference",
    "silhouette_preferences",
    "pattern_preferences",
    "material_preferences",
    "aesthetic_references",
)

# POSITIVE color sub-lanes only. `avoids` is a NEGATIVE signal — routing it into `best_colors`
# would tell need-gen the user's best colors are the ones they explicitly reject.
COLOR_TERM_LANES = ("gravitates_toward", "favorite_combos")


def _select_lanes(raw: Any, lanes: tuple[str, ...]) -> Any:
    """Keep only the allowlisted TOP-level sub-lanes of a JSONB dict. Non-dicts (a bare list, a
    scalar, None — legacy/defensive shapes) pass through untouched."""
    if isinstance(raw, dict):
        allowed = {k.lower() for k in lanes}
        return {k: v for k, v in raw.items() if str(k).strip().lower() in allowed}
    return raw


def collect_style_preferences(raw: Any) -> list[str]:
    """`user_style_dna.style_preferences` -> ordered, deduped STYLE terms for the preference lane
    (finding #5). Style and color are orthogonal axes (#173/#223): this is the STYLE lane only —
    color terms are routed separately by `collect_color_preferences`. Only the term-like sub-lanes
    in `STYLE_TERM_LANES` are read (prose + ranges excluded). Handles dict/list/None."""
    return _dedup_ci(_iter_str_leaves(_select_lanes(raw, STYLE_TERM_LANES)))


def collect_color_preferences(raw: Any) -> list[str]:
    """`user_style_dna.color_preferences` -> POSITIVE color terms for the COLOR channel
    (`color_palette.best_colors`), NEVER the style lane (#173/#223 orthogonal axes;
    need_generator._color_guidance consumes best_colors). Only `COLOR_TERM_LANES` are read, so the
    negative `avoids` lane is excluded by construction. Handles dict/list/None."""
    return _dedup_ci(_iter_str_leaves(_select_lanes(raw, COLOR_TERM_LANES)))


def compose_owns(rows: list[dict[str, Any]]) -> tuple[list[str], dict[str, int]]:
    """Compose the free-text `owns` lines need-gen suppresses gaps against, from closet rows.

    A row's `name` IS the CV description ("light-wash denim jacket with button front") — good as an
    owns line. But `name` can be NULL (orphaned crops, parked bug ii); rather than DROP a nameless
    row (which would disable gap-suppression exactly where the bug fires), compose a `{color}
    {subcategory}` / `{color} {category}` fallback. Returns (owns, provenance-counts)."""
    owns: list[str] = []
    prov = {"from_name": 0, "from_fallback": 0, "dropped": 0}
    for r in rows:
        name = (r.get("name") or "").strip()
        if name:
            owns.append(name)
            prov["from_name"] += 1
            continue
        color = (r.get("color") or "").strip()
        sub = (r.get("subcategory") or "").strip()
        cat = (r.get("category") or "").strip()
        fallback = " ".join(p for p in (color, sub or cat) if p).strip()
        if fallback:
            owns.append(fallback)
            prov["from_fallback"] += 1
        else:
            # No name, no color/subcategory/category at all — nothing to say. Count it, don't crash.
            prov["dropped"] += 1
    return owns, prov


def _ingest_one(frame: Any, user_id: str, deps: dict[str, Any], max_items: int) -> dict[str, Any]:
    """Capture one frame into closet_items — the extract -> dedup -> insert core (identical to
    `controller.closet_ingest.ingest_frame`, re-expressed here over the pure functions so this
    product primitive doesn't import the torch-heavy `controller` package)."""
    segmenter = deps["segmenter"]
    embed_fn = deps["embed_fn"]
    existing_fetch = deps["existing_fetch"]
    insert_fn = deps["insert_fn"]
    touch_fn = deps.get("touch_fn")
    vision_fn = deps.get("vision_fn")
    now = deps.get("now")

    items, meta = extract_seen_items(
        frame, segmenter=segmenter, embed_fn=embed_fn, vision_fn=vision_fn, user_id=user_id, max_items=max_items
    )
    existing = list(existing_fetch(user_id) or [])
    inserted = merged = 0
    for item in items:
        result = persist_seen_item(item, existing, insert_fn=insert_fn, touch_fn=touch_fn, now=now)
        if result.inserted:
            inserted += 1
            existing.append(item)
        elif result.action == "merged":
            merged += 1
    return {"user_id": user_id, "extracted": len(items), "inserted": inserted, "merged": merged, "meta": meta}


# --------------------------------------------------------------------------- #
# The DB read seam                                                            #
# --------------------------------------------------------------------------- #
class ProfileReader(Protocol):
    """The live-DB reads the projection needs — the SAME reads coaching uses. Injected so the
    primitive stays offline-testable (a fake in tests, `DbProfileReader` live)."""

    def read_identity(self, user_id: str) -> dict[str, Any]:
        """-> {gender, taste_identity (dict|str|None)}."""
        ...

    def read_preferences(self, user_id: str) -> list[str]: ...

    def read_rejections(self, user_id: str) -> list[str]: ...

    def read_owns(self, user_id: str) -> list[dict[str, Any]]:
        """ACTIVE closet_items rows (seen + heard), each a dict with name/category/subcategory/color."""
        ...

    def read_color_palette(self, user_id: str) -> dict[str, Any] | None:
        """`users.color_palette` (season/undertone/best_colors), or None. OPTIONAL — the caller
        guards with getattr so older readers (sandbox/sim fakes) without it still work."""
        ...

    def read_style_dna(self, user_id: str) -> dict[str, Any]:
        """`user_style_dna` affinities the user LOVES (finding #5), RAW JSONB for the pure
        projection helpers to parse: {"style": style_preferences, "colors": color_preferences}.
        `style` -> preference lane; `colors` -> color_palette.best_colors (orthogonal axes).
        OPTIONAL — getattr-guarded, so readers predating it degrade to a byte-identical prompt."""
        ...


def update_profile_from_images(
    user_id: str,
    images: list[Any],
    *,
    reader: ProfileReader | None = None,
    ingest_deps: dict[str, Any] | None = None,
    max_items: int = 5,
) -> dict[str, Any]:
    """Ingest `images` (if any) into `closet_items`, then return the projected profile.

    Args:
        images: raw frames to capture. Empty -> pure projection (no CV), the feed-time convention.
        reader: the DB read seam (defaults to `DbProfileReader`, live). Inject a fake offline.
        ingest_deps: capture seams (segmenter/embed_fn/existing_fetch/insert_fn/touch_fn/vision_fn) —
            required only when `images` is non-empty.

    Returns the need-generator-shaped profile plus a `_projection` provenance block (owns fallback
    counts + ingest summaries) the harness reads for capture flags; need-gen ignores it.
    """
    reader = reader or DbProfileReader()

    ingest_summaries: list[dict[str, Any]] = []
    if images:
        if not ingest_deps:
            raise ValueError("update_profile_from_images: ingest_deps required to capture images")
        for frame in images:
            ingest_summaries.append(_ingest_one(frame, user_id, ingest_deps, max_items))

    identity = reader.read_identity(user_id) or {}
    owns_rows = reader.read_owns(user_id) or []
    owns, owns_prov = compose_owns(owns_rows)

    # color_palette is a SOFT lean (need_generator._color_guidance); read it when the reader
    # supports it. getattr-guarded so pre-existing readers (sandbox/sim fakes) don't break —
    # None degrades to a byte-identical palette-less prompt. (season/weather deferred per §3.5.)
    read_cp = getattr(reader, "read_color_palette", None)
    color_palette = read_cp(user_id) if callable(read_cp) else None

    # user_style_dna affinities (finding #5): what the user LOVES, the mirror of read_rejections'
    # dislikes. getattr-guarded like read_color_palette so readers predating it degrade to a
    # byte-identical prompt. RAW JSONB is returned; parsing lives in the pure helpers above.
    # STYLE terms append to the preference lane; COLOR terms merge into best_colors — deliberately
    # orthogonal axes (#173/#223), so color never dilutes the style lane.
    read_dna = getattr(reader, "read_style_dna", None)
    dna = (read_dna(user_id) if callable(read_dna) else None) or {}
    # Conversation-sourced preferences first, style_dna STYLE terms after, bounded by
    # STYLE_PREFERENCES_CAP so a large style_preferences blob can't flood the prompt. As of Wave 3
    # item ③ the live reader (`DbProfileReader`) DOES supply conversation preferences — from
    # `distilled_sessions.preference_facts` + positive `taste_signals` (pipe only, no weighting).
    preferences = list(reader.read_preferences(user_id) or [])
    preferences += collect_style_preferences(dna.get("style"))[:STYLE_PREFERENCES_CAP]

    # The two color axes are kept DISTINCT (eura-board #42->#43): `color_palette.best_colors`
    # is the ANALYSIS axis (what FLATTERS him — undertone/season) and stays pure; `preferred_colors`
    # (below) is the PREFERENCE axis (what he LIKES). They can legitimately diverge, so they are
    # NOT merged — `need_generator._color_guidance` reads both and renders them as separate lines.
    color_terms = collect_color_preferences(dna.get("colors"))

    profile: dict[str, Any] = {
        # The live identity reader returns the onboarding presentation value
        # ("menswear"/"womenswear"), while the Mart engine speaks only its canonical
        # "men"/"women" vocabulary. Normalize at this projection boundary so raw DB
        # values cannot reach look resolution and crash its gender filter. Unknown or
        # fluid values retain the existing men-first fallback.
        "gender": normalize_gender(identity.get("gender")) or "men",
        "taste_identity": flatten_taste_identity(identity.get("taste_identity")),
        # R4 Pass B (B1) — the resolved graph tags that ride the same JSONB as the anchor string.
        # Present-only (see `extract_taste_tags`): a user without them keeps the shipped key set.
        **extract_taste_tags(identity.get("taste_identity")),
        "preferences": preferences,
        "rejections": list(reader.read_rejections(user_id) or []),
        "owns": owns,
        "color_palette": color_palette,
        # The PREFERENCE color axis kept DISTINCT from the ANALYSIS axis in
        # `color_palette.best_colors` (eura-board #42->#43): what he LIKES
        # (gravitates_toward + favorite_combos), separate from what FLATTERS him.
        # Ready for `need_generator._color_guidance` to render as its own "leans
        # toward" line; ignored by need-gen today (engine change is Marcus's lane).
        "preferred_colors": color_terms,
        "_projection": {
            "owns_provenance": owns_prov,
            "owns_rows": len(owns_rows),
            "ingested": len(ingest_summaries),
            "ingest_summaries": ingest_summaries,
        },
    }
    return profile


def _resolve_clothing_gender(user: dict[str, Any]) -> str:
    """The ONE shopping gender for this user, read from the SAME two places the chat/shop lane
    reads — returned already canonical ("men"/"women"), or "" so the caller's men-first default
    applies.

    THE BUG THIS FIXES (2026-08-24). The feed read `users.gender_preference` and nothing else,
    while the shop lane (`chat_handlers`) reads `known_facts.clothing_gender`. Two lanes, two
    columns, one user — so an in-chat "shop me a jacket" correctly returned womenswear while the
    Mart feed served a men's drop to the same account. The second half of the old expression
    (`user.get("gender")`) was dead: there is no `users.gender` column, so the fallback could
    only ever be None.

    `gender_preference` is the onboarding pick and wins when it names a gender. It does NOT win
    when it is "both-fluid": that normalizes to "" (deliberately, so the fluid case keeps the
    men-first launch default) and must not shadow a REAL gender the conversation lane recorded.
    """
    kf = user.get("known_facts")
    kf = kf if isinstance(kf, dict) else {}
    for value in (user.get("gender_preference"), kf.get("clothing_gender")):
        if canonical := normalize_gender(value):
            return canonical
    return ""


# --------------------------------------------------------------------------- #
# Default live reader (lazy — live smoke only)                                #
# --------------------------------------------------------------------------- #
class DbProfileReader:
    """Live `ProfileReader` over `ClosetDatabase` + the coaching reads. Lazy-built so importing
    this module stays DB-free; used by the live smoke, never by offline tests."""

    def __init__(self, db: Any = None):
        self._db = db

    def _database(self):
        if self._db is None:
            from services.storage.closet_db import ClosetDatabase

            self._db = ClosetDatabase()
        return self._db

    def read_identity(self, user_id: str) -> dict[str, Any]:
        db = self._database()
        user = db.get_user(user_id) or {}
        return {
            "gender": _resolve_clothing_gender(user),
            "taste_identity": user.get("taste_identity"),
        }

    def _read_recent_distilled_signals(self, user_id: str) -> tuple[list[str], list[str], list[str]]:
        """The conversation-derived signal store the feed used to ignore (Wave 3 item ③). Reads the
        most-recent `DISTILLED_SESSION_WINDOW` `distilled_sessions` rows and returns three flat,
        most-recent-first string lists:
          - preference_facts : durable stated preferences (bare strings; mixed polarity by nature)
          - positive signals : `taste_signals` with direction != 'negative' -> preferences lane
          - negative signals : `taste_signals` with direction == 'negative' -> rejections lane

        PIPE ONLY: routing is by `taste_signals`' EXPLICIT `direction` field — never scored, ranked,
        or decayed (that refinement is parked, #327). `preference_facts` are bare strings with no
        polarity metadata, so they pass through wholesale into the preferences lane; splitting a
        negated fact ("I hate skinny jeans") out is a #327 concern, not a pipe concern. Degrades to
        ([],[],[]) on any read/parse error so the feed never fails for a bad signal read."""
        facts: list[str] = []
        positive: list[str] = []
        negative: list[str] = []
        try:
            db = self._database()
            with db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT preference_facts, taste_signals
                    FROM distilled_sessions
                    WHERE user_id = %s
                    ORDER BY distilled_at DESC
                    LIMIT %s
                    """,
                    (user_id, DISTILLED_SESSION_WINDOW),
                )
                rows = cursor.fetchall() or []
        except Exception:
            return ([], [], [])
        for r in rows:
            for fact in _as_json_list(r.get("preference_facts")):
                if isinstance(fact, str) and fact.strip():
                    facts.append(fact.strip())
            for sig in _as_json_list(r.get("taste_signals")):
                if not isinstance(sig, dict):
                    continue
                text = (sig.get("signal") or "").strip()
                if not text:
                    continue
                if str(sig.get("direction") or "").strip().lower() == "negative":
                    negative.append(text)
                else:
                    positive.append(text)
        return (facts, positive, negative)

    def read_preferences(self, user_id: str) -> list[str]:
        # Wave 3 item ③: the conversation->preferences lane is now WIRED to `distilled_sessions` —
        # `preference_facts` + POSITIVE `taste_signals` feed the feed's positive `preferences` lane
        # (need_generator renders it as "Stated preferences"). NEGATIVE `taste_signals` route to
        # `read_rejections` instead, so a stated dislike never lands in the lean-into lane. This
        # NEVER touches `conversational_entries` (that ownership-contracted table was dropped in
        # PR A / migration 049 — it was superseded by `closet_items source='heard'`, PR #308).
        # Style-DNA STYLE terms are folded in separately by the caller
        # (`read_style_dna` + `collect_style_preferences`). PIPE ONLY — no weighting/decay (#327).
        facts, positive, _ = self._read_recent_distilled_signals(user_id)
        return _dedup_ci(facts + positive)

    def read_color_palette(self, user_id: str) -> dict[str, Any] | None:
        db = self._database()
        user = db.get_user(user_id) or {}
        palette = user.get("color_palette")
        return palette if isinstance(palette, dict) else None

    def read_rejections(self, user_id: str) -> list[str]:
        # Rejections come from TWO orthogonal axes (#173/#223): the STYLE/item
        # dislikes in `dislikes_constraints` AND the COLOR rejections in
        # `color_preferences.avoids`. `avoids` is a NEGATIVE color signal that
        # must NEVER reach `best_colors` (COLOR_TERM_LANES excludes it by
        # construction) — the feed's only correct home for it is the rejections
        # lane, which is why it is wired here rather than into color_palette.
        db = self._database()
        style = db.get_user_style_preferences(user_id) or {}
        dislikes = style.get("dislikes_constraints") or {}
        colors = style.get("color_preferences") or {}
        rejections: list[str] = []
        if isinstance(dislikes, dict):
            rejections += [*(dislikes.get("items") or []), *(dislikes.get("attributes") or [])]
        if isinstance(colors, dict):
            rejections += [*(colors.get("avoids") or [])]
        # Wave 3 item ③: NEGATIVE `taste_signals` (distilled_sessions) are dislikes too — route them
        # to the rejections lane so `taste_signals` has a consumer without a negative ever reaching
        # the positive preferences lane. Pipe only; degrades to [] on read error.
        _, _, negative = self._read_recent_distilled_signals(user_id)
        rejections += negative
        return rejections

    def read_style_dna(self, user_id: str) -> dict[str, Any]:
        # Same `user_style_dna` query read_rejections uses, but the POSITIVE lanes (finding #5):
        # style_preferences -> preference lane, color_preferences -> best_colors. Raw JSONB;
        # collect_style_preferences / collect_color_preferences parse it. read_rejections is left
        # untouched (additive), so this is a second cheap round-trip rather than a shared read.
        db = self._database()
        style = db.get_user_style_preferences(user_id) or {}
        return {"style": style.get("style_preferences"), "colors": style.get("color_preferences")}

    def read_owns(self, user_id: str) -> list[dict[str, Any]]:
        db = self._database()
        return db.get_user_items(user_id, lifecycle_states=["ACTIVE"]) or []
