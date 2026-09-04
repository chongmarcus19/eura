"""Profile seeding / reset / inspection against the real Eura database.

Destination mapping is verified end-to-end (loader -> controller context ->
coaching prompt render) — see EURA_MCP_IMPLEMENTATION_PLAN.md §2 Gap D:

  spec field      -> storage                              -> renders as
  identity.*      -> users.known_facts (flat)             -> "Known facts"
  life_context[]  -> distilled_sessions.life_facts        -> "Life context mentioned"
  rejections[]    -> user_style_dna.dislikes_constraints  -> "Explicit dislikes/avoids" (non-negotiable)
  taste_identity  -> users.taste_identity (clean write)   -> TASTE IDENTITY block
  owns[]          -> closet_items source='heard'          -> "heard" wardrobe + taste-identity synthesis
  colors.analysis -> users.color_palette (clean write)    -> "Colors that flatter him (color analysis)"
  colors.gravitates_toward -> user_style_dna.color_preferences.gravitates_toward -> "Colors he gravitates toward (stated preference)"

NB: distilled_sessions.taste_signals is NOT read by the coaching prompt — never
route a rejection there. lifecycle_state has no DB column; it is stored as an
INERT sidecar (not read by coaching) pending Marcus's migration.

NB (Wave 3 item ②, 2026-07): `preferences[]` no longer has a seed destination. It
formerly wrote to `conversational_entries.text` for taste-identity synthesis, but that
table was dropped (migration 049) after PR #308 superseded it with `closet_items
source='heard'` and its last reader (taste-identity synthesis) was repointed there. A
general style-preference phrase ("I love earth tones") is NOT a garment mention, so it
does not belong in a heard closet_items row — folding it there would misclassify it as
wardrobe. The faithful production route for "user states a preference" is coaching
extraction -> `user_style_dna` (silhouette_preferences / color_preferences.gravitates_toward /
material_preferences); re-homing the whole shape is still deferred (PR B). The COLOR slice
of that re-homing has landed: `colors=` seeds both axes coaching renders —
`colors.analysis -> users.color_palette` (axis A, what flatters him) and
`colors.gravitates_toward -> user_style_dna.color_preferences.gravitates_toward` (axis B, what
he likes) — so a persona can carry divergent analysis/preference colors without the CV route.
A general non-color style-preference phrase ("I love earth tones") still rides `taste_identity`
+ `sessions_summary[].preference_facts` + `owns[]` (which reaches taste-identity synthesis via
the repointed heard reader).

SEEDING FIDELITY (Wave 3 item ①): a seeded persona is now built the same way a real user is,
so downstream work (feed wiring, refinements) is verifiable on it:
  - heard items (`owns[]`) carry a REAL FashionCLIP `text_embedding` (512-dim, the joint space
    prod camera crops embed into) and a tier-anchored `confidence` from `assign_confidence`,
    not a flat placeholder — see `_write_owned`.
  - a REAL `source='seen'` track can be built from a folder of persona garment photos via
    `seed_closet_from_photos`, which drives the exact production camera-ingest pipeline
    (`controller.closet_ingest.ingest_frame`) — genuine image embeddings + dedup.
Embeddings degrade to NULL (heard) / a skipped photo (seen) when CV weights / OpenAI are absent
on the seeding host, so seeding never hard-fails for lack of a model. `distilled_sessions.
session_embedding` (OpenAI text-embedding-3-small, 1536-dim) stays NULL here — that one is gated
on the prod OpenAI quota and is the only embedding this seeder does not populate.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from psycopg2.extras import Json

from services.closet.confidence import assign_confidence
from services.closet.text_embed import safe_text_embedding as _text_embed  # shared w/ prod heard writer
from services.clothing_taxonomy import classify_clothing_item, derive_layer_position
from services.memory.conversational_entry_service import _normalize_heard_name  # prod heard normalizer
from services.memory.session_memory import load_tier1_memory

from .diagnostics import jsonable

# Deterministic namespace so a slug always maps to the same DB row.
_NAMESPACE = uuid.UUID("6f1d2e7a-3b9c-5d4e-8a1f-0c2b3d4e5f60")

# Inert lifecycle_state sidecar (no DB column exists yet — plan §0).
_STATE_DIR = Path(__file__).parent / "_profile_state"

# Tables this MCP writes to / clears. Used by reset for a robust wipe that does
# not depend on FK cascade configuration. `closet_items` is included because the seeder
# now writes both heard (`_write_owned`) and seen (`seed_closet_from_photos`) rows there.
_SEEDED_TABLES = ("user_style_dna", "distilled_sessions", "closet_items")


def _vector_literal(vec: list[float] | None) -> str | None:
    """Format a vector as the pgvector text literal the `%s::vector` cast consumes
    ('[0.1,0.2,...]'); None -> NULL. The explicit-cast write mirrors the `::vector` read
    convention in closet_db and needs no psycopg2 vector adapter registered on the pool."""
    if not vec:
        return None
    return "[" + ",".join(repr(float(x)) for x in vec) + "]"


class ProfileError(ValueError):
    """Raised on misuse (e.g. a non-test slug). Surfaced to the MCP client."""


def require_test_slug(slug: str) -> str:
    """Guardrail: refuse to touch any user whose slug isn't `test_`-prefixed."""
    if not isinstance(slug, str) or not slug.startswith("test_"):
        raise ProfileError(
            f"Refusing to operate on '{slug}': MCP only touches users whose id "
            f"starts with 'test_' (protects real users)."
        )
    return slug


def slug_to_uuid(slug: str) -> str:
    """Deterministic uuid5 from the readable slug. Same slug -> same DB row."""
    return str(uuid.uuid5(_NAMESPACE, slug))


def resolve_user_id(value: str) -> str:
    """Take EITHER a readable slug or a UUID and return the UUID. Idempotent for UUID input.

    THE TRAP THIS CLOSES (board #698): every seeding tool here speaks slugs — set_profile is called
    with `test_audit_jordan` and hands back `resolved_uuid` — but the read-only inspect tools queried
    `users` by UUID directly, so the natural next call died on a raw Postgres error:

        InvalidTextRepresentation: invalid input syntax for type uuid: "test_audit_jordan"

    which names neither the fix nor the fact that `resolved_uuid` exists. Anyone driving the harness
    by hand loses time to it, and the audit skill worked around it by carrying UUIDs in its manifest.

    Deliberately NOT guarded by require_test_slug: that guard protects WRITES. These callers only
    read, and they could already be handed a real user's UUID before this existed — refusing the slug
    form of the same thing would be a new restriction wearing a bug fix's clothes.
    """
    try:
        return str(uuid.UUID(str(value)))  # already a UUID (normalised: case, braces, no hyphens)
    except (ValueError, AttributeError, TypeError):
        return slug_to_uuid(value)


# --------------------------------------------------------------------------- #
# Inert lifecycle_state sidecar                                               #
# --------------------------------------------------------------------------- #
def _state_path(user_uuid: str) -> Path:
    return _STATE_DIR / f"{user_uuid}.json"


def _write_inert_state(user_uuid: str, lifecycle_state: str | None) -> None:
    if lifecycle_state is None:
        return
    _STATE_DIR.mkdir(exist_ok=True)
    _state_path(user_uuid).write_text(json.dumps({"lifecycle_state": lifecycle_state}), encoding="utf-8")


def _read_inert_state(user_uuid: str) -> str | None:
    path = _state_path(user_uuid)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("lifecycle_state")
    except (json.JSONDecodeError, OSError):
        return None


def _clear_inert_state(user_uuid: str) -> None:
    _state_path(user_uuid).unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# Scenario sidecar — per-session in_play item + occasion (TEST FIXTURE only).  #
# `occasion` IS applied at turn time: send_message sets controller.fsm.occasion #
# from here (the FSM only overwrites on a freshly-parsed occasion, so a seeded  #
# value persists across the turn). `in_play` has NO clean prompt seam in        #
# eura_mcp-only scope (injecting it would require editing the controller /      #
# coaching prompt, which Workstream A must not touch) — it is stored for        #
# reference/grading, and in practice the test transcript names it in-turn.      #
# --------------------------------------------------------------------------- #
def _scenario_path(user_uuid: str) -> Path:
    return _STATE_DIR / f"{user_uuid}.scenario.json"


def _write_scenario(user_uuid: str, in_play: str | None, occasion: str | None, weather: dict | None = None) -> None:
    if in_play is None and occasion is None and weather is None:
        return
    _STATE_DIR.mkdir(exist_ok=True)
    _scenario_path(user_uuid).write_text(
        json.dumps({"in_play": in_play, "occasion": occasion, "weather": weather}), encoding="utf-8"
    )


def read_scenario(user_uuid: str) -> dict:
    """Public: send_message reads this to apply `occasion` to the live FSM and `weather`
    (TEST-only mock) to state.context."""
    path = _scenario_path(user_uuid)
    if not path.exists():
        return {"in_play": None, "occasion": None, "weather": None}
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return {"in_play": d.get("in_play"), "occasion": d.get("occasion"), "weather": d.get("weather")}
    except (json.JSONDecodeError, OSError):
        return {"in_play": None, "occasion": None, "weather": None}


def _clear_scenario(user_uuid: str) -> None:
    _scenario_path(user_uuid).unlink(missing_ok=True)


def format_weather(weather) -> str:
    """Render a seeded weather MOCK into the readable string the coaching prompt's
    SESSION CONTEXT already prints (Weather: ...). {"temp_f": 80, "condition": "clear"}
    -> "80°F, clear". A plain string passes through; an empty/partial dict degrades
    gracefully. TEST-only — there is no product weather feed."""
    if isinstance(weather, str):
        return weather
    if not isinstance(weather, dict):
        return "unknown"
    temp = weather.get("temp_f")
    parts = [f"{temp}°F" if temp is not None else None, weather.get("condition")]
    return ", ".join(p for p in parts if p) or "unknown"


# --------------------------------------------------------------------------- #
# Low-level writes (raw SQL; %s params; scoped by user_id — repo conventions) #
# --------------------------------------------------------------------------- #
def _looks_like_prod_database_url() -> bool:
    """The DATABASE_URL points at a remote host that isn't localhost.

    Every MCP server in .mcp.json inherits backend/.env, which has DATABASE_URL
    set to prod — so every sim / send_message / set_profile has been writing
    `@test.local` rows into the production users table (2018 total rows on
    2026-09-03 audit, of which 1892 were `@test.local`; ~200/day bleed). This
    detector returns True for any DATABASE_URL whose host is not local,
    which is the only signal that reliably distinguishes prod from a founder
    postgres running on their laptop.
    """
    import os
    from urllib.parse import urlparse

    url = os.getenv("DATABASE_URL", "")
    if not url:
        return False
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return host not in ("", "localhost", "127.0.0.1", "::1", "host.docker.internal")


def _upsert_user_row(cursor, user_uuid: str, slug: str) -> None:
    """Create the bare users row with an explicit UUID, name/email = slug.

    REFUSES BY DEFAULT WHEN DATABASE_URL POINTS AT A REMOTE HOST (post-launch
    guard for the `@test.local` bleed described above). Escape hatch:
    ``EURA_MCP_ALLOW_PROD_WRITES=1`` — set that when you deliberately need to
    seed against a non-local DB and know what you're doing. The MCP tools
    that call this are explicitly test-only (`require_test_slug` upstream),
    so the escape is rarely appropriate; the point of this refusal is that
    the previous default silently landed test rows in prod on every run.
    """
    import os

    if _looks_like_prod_database_url() and os.getenv("EURA_MCP_ALLOW_PROD_WRITES", "").strip() != "1":
        from urllib.parse import urlparse

        host = urlparse(os.getenv("DATABASE_URL", "") or "").hostname or "?"
        raise ProfileError(
            f"Refusing to seed test user {slug!r} into a non-local database "
            f"(host={host!r}). This MCP tool used to silently write `@test.local` rows into "
            f"production — see scripts/cleanup_test_users.py. Point DATABASE_URL at a local "
            f"Postgres, or set EURA_MCP_ALLOW_PROD_WRITES=1 in this MCP server's env if you "
            f"really mean it."
        )

    cursor.execute(
        """
        INSERT INTO users (user_id, name, email)
        VALUES (%s, %s, %s)
        ON CONFLICT (user_id) DO UPDATE SET name = EXCLUDED.name
        """,
        (user_uuid, slug, f"{slug}@test.local"),
    )


def _write_taste_identity(cursor, user_uuid: str, taste_identity: dict | None) -> None:
    """Direct clean overwrite (bypasses upsert_taste_identity's confidence merge)
    so seeding is deterministic. Test-only — see plan §3 caveat."""
    if taste_identity is None:
        return
    cursor.execute(
        "UPDATE users SET taste_identity = %s WHERE user_id = %s",
        (Json(taste_identity), user_uuid),
    )


def _write_known_facts(cursor, user_uuid: str, identity: dict | None) -> None:
    """spec known_facts.identity -> flat users.known_facts."""
    if not identity:
        return
    cursor.execute(
        "UPDATE users SET known_facts = %s WHERE user_id = %s",
        (Json(identity), user_uuid),
    )


def _seed_brand(text: str) -> str | None:
    """The canonical brand in a declared item, or None. Never raises.

    Thin delegation to the heard writer's `_detect_brand` rather than a second
    matcher — same rule as `folding_keys` and `divested_here`, and for the same
    reason: this round has found three defects caused by one question being answered
    in two places.
    """
    try:
        from services.memory.conversational_entry_service import _detect_brand

        return _detect_brand(text)
    except Exception:
        return None


def _write_owned(cursor, user_uuid: str, owns: list[str] | None) -> None:
    """spec owns[] -> closet_items `source='heard'` rows (one each). Owned items are the
    "heard" wardrobe track now (single wardrobe table), so declared items render in the
    heard/mentioned bucket with confidence — not hedged-unknown — which is what makes the
    build-loop substitute path reproducible ("owns a tee, does NOT own a henley").

    Wave 3 item ① fidelity: each row now carries a REAL FashionCLIP `text_embedding` (512-dim,
    same joint space as prod camera crops — so the seeded closet is vector-searchable exactly
    like a real user's) and a tier-anchored `confidence` from `assign_confidence(source='heard')`
    rather than a hardcoded 0.6. Seeded at the heard anchor with a fresh last_referenced_at so
    they read as recent (surfaced, hedged). The embedding is NULL when CV weights are absent.

    Convergence cleanup (re-audit rows #28/#32): the write is now shaped like prod's heard
    writer (services/memory/conversational_entry_service). It stamps the same `layer_position`
    (via `derive_layer_position`, so a seeded "navy blazer" occupies the layer slot a real one
    would — closet coaching keys off it), and dedups on the same normalized name: a repeat
    mention refreshes recency (bump `last_referenced_at`) instead of inflating the wardrobe with
    a duplicate row, both within one seed and across re-seeds without a reset."""
    if not any(owns or []):  # None / [] / all-empty → nothing to write, skip the preload SELECT
        return
    heard_confidence = assign_confidence(source="heard")
    # Cross-session dedup, mirroring prod's _touch_existing_heard: pre-load the normalized names
    # of the persona's existing ACTIVE heard rows, then touch-or-insert per declared item.
    cursor.execute(
        """
        SELECT semantic_data->>'normalized_text' AS n
        FROM closet_items
        WHERE user_id = %s AND source = 'heard' AND lifecycle_state = 'ACTIVE'
        """,
        (user_uuid,),
    )
    existing = {row["n"] for row in cursor.fetchall() if row.get("n")}
    for text in owns or []:
        if not text:
            continue
        normalized = _normalize_heard_name(str(text))
        if normalized in existing:
            # Repeat mention → refresh recency instead of duplicating (decay resets).
            cursor.execute(
                """
                UPDATE closet_items SET last_referenced_at = NOW()
                WHERE user_id = %s AND source = 'heard' AND lifecycle_state = 'ACTIVE'
                  AND semantic_data->>'normalized_text' = %s
                """,
                (user_uuid, normalized),
            )
            continue
        existing.add(normalized)
        # closet_items.category is NOT NULL — classify the declared item up to its canonical
        # category/subcategory (never None) rather than omitting it (which would crash the seed txn),
        # then derive the layer slot the same way prod's heard + seen writers do.
        category, subcategory = classify_clothing_item(str(text))
        layer_position = derive_layer_position(category, subcategory)
        cursor.execute(
            """
            INSERT INTO closet_items
                (user_id, name, category, subcategory, layer_position, source, confidence,
                 lifecycle_state, last_referenced_at, semantic_data, brand, text_embedding)
            VALUES (%s, %s, %s, %s, %s, 'heard', %s, 'ACTIVE', NOW(), %s, %s, %s::vector)
            """,
            (
                user_uuid,
                str(text),
                category,
                subcategory,
                layer_position,
                heard_confidence,
                Json({"heard": True, "item_type": "seeded_owned", "normalized_text": normalized}),
                # BRAND LANDS IN ITS OWN COLUMN (CD final probe, P1). A seeded
                # "Taylor Stitch chore coat" stored its name and dropped the brand,
                # so state held "chore coat" and an A.P.C. pair and a Levi's pair
                # both keyed ::jeans — indistinguishable to coaching, and the
                # ambiguity guard then correctly refuses to archive either when he
                # divests one. Brand is the distinguishing feature for that user and
                # it was being discarded at the door.
                #
                # Reuses the heard writer's own detector, which is grounded in the
                # curated brand graph, so a "brand" that is not a brand we know
                # cannot get onto the row.
                _seed_brand(str(text)),
                _vector_literal(_text_embed(text)),
            ),
        )


def _write_rejections(cursor, user_uuid: str, rejections: list[str] | None) -> None:
    """spec known_facts.rejections[] -> user_style_dna.dislikes_constraints.

    Stored under `attributes` (the prompt renders both items and attributes in
    the non-negotiable avoids block). Upserts the column directly — note
    update_style_preferences() only touches style_preferences, not this column.
    """
    if not rejections:
        return
    dislikes = {"items": [], "attributes": [str(r) for r in rejections if r]}
    cursor.execute(
        """
        INSERT INTO user_style_dna (user_id, dislikes_constraints, source)
        VALUES (%s, %s, 'manual')
        ON CONFLICT (user_id) DO UPDATE SET
            dislikes_constraints = EXCLUDED.dislikes_constraints,
            updated_at = CURRENT_TIMESTAMP
        """,
        (user_uuid, Json(dislikes)),
    )


def _write_color_analysis(cursor, user_uuid: str, analysis: dict | None) -> None:
    """spec colors.analysis -> users.color_palette (clean write) -> coaching's
    "Colors that flatter him (color analysis)" line.

    This is axis A: the selfie color-analysis result (season / undertone /
    best_colors). Coaching reads `season`|`season_type`, `undertone`, and
    `best_colors` (eura_coaching_system.py color block), so those are the only
    keys that render — extra keys are stored but inert. Prod writes this via the
    color_analysis vision route (api/routes/color_analysis.py); the seeder writes
    the same column directly so a persona can carry an analysis result without CV.
    """
    if not analysis:
        return
    cursor.execute(
        "UPDATE users SET color_palette = %s WHERE user_id = %s",
        (Json(analysis), user_uuid),
    )


def _write_color_preferences(cursor, user_uuid: str, gravitates_toward: list[str] | None) -> None:
    """spec colors.gravitates_toward -> user_style_dna.color_preferences.gravitates_toward
    -> coaching's "Colors he gravitates toward (stated preference)" line.

    This is axis B: colors the user LIKES (distinct from what flatters them —
    the two legitimately diverge, which is why coaching renders both, labeled).
    Prod fills this via coaching extraction into user_style_dna; the seeder
    writes the same column directly. Column-scoped upsert, so it composes with
    `_write_rejections` (which upserts dislikes_constraints on the same row)
    regardless of write order.
    """
    if not gravitates_toward:
        return
    # A bare string is a plausible author slip ("rust" instead of ["rust"]); iterating it
    # would silently persist ['r','u','s','t'], so coerce to a one-element list first.
    if isinstance(gravitates_toward, str):
        gravitates_toward = [gravitates_toward]
    prefs = {"gravitates_toward": [str(c) for c in gravitates_toward if c]}
    cursor.execute(
        """
        INSERT INTO user_style_dna (user_id, color_preferences, source)
        VALUES (%s, %s, 'manual')
        ON CONFLICT (user_id) DO UPDATE SET
            color_preferences = EXCLUDED.color_preferences,
            updated_at = CURRENT_TIMESTAMP
        """,
        (user_uuid, Json(prefs)),
    )


def _insert_distilled_session(
    cursor,
    user_uuid: str,
    *,
    occasion: str | None,
    items_worn: list | None,
    outcome: str | None,
    taste_signals: list | None,
    preference_facts: list | None,
    life_facts: list | None,
    what_worked: list | None,
    age_seconds: int,
) -> None:
    """Insert one distilled_sessions row. session_embedding is left NULL (Tier-2
    episodic recall not exercised). distilled_at is offset so multiple rows order
    correctly within the recent-3 window (smaller age_seconds = more recent)."""
    cursor.execute(
        """
        INSERT INTO distilled_sessions (
            session_id, user_id, occasion, items_worn, outcome, taste_signals,
            preference_facts, life_facts, what_worked, distilled_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s,
                NOW() - (%s * interval '1 second'))
        """,
        (
            str(uuid.uuid4()),
            user_uuid,
            occasion,
            Json(items_worn or []),
            outcome,
            Json(taste_signals or []),
            Json(preference_facts or []),
            Json(life_facts or []),
            Json(what_worked or []),
            age_seconds,
        ),
    )


# --------------------------------------------------------------------------- #
# Public operations                                                           #
# --------------------------------------------------------------------------- #
def reset_profile(db, pool, slug: str) -> dict:
    """Wipe a test user to empty state. Invalidates the controller pool FIRST."""
    require_test_slug(slug)
    user_uuid = slug_to_uuid(slug)
    evicted = pool.invalidate(user_uuid)

    with db.get_connection() as conn:
        cursor = conn.cursor()
        for table in _SEEDED_TABLES:
            cursor.execute(f"DELETE FROM {table} WHERE user_id = %s", (user_uuid,))
        cursor.execute("DELETE FROM users WHERE user_id = %s", (user_uuid,))
    _clear_inert_state(user_uuid)
    _clear_scenario(user_uuid)

    return {"user_id": slug, "resolved_uuid": user_uuid, "controllers_evicted": evicted, "status": "reset"}


def seed_profile(
    db,
    pool,
    slug: str,
    taste_identity: dict | None,
    known_facts: dict | None,
    sessions_summary: list[dict] | None = None,
    lifecycle_state: str | None = None,
    owns: list[str] | None = None,
    in_play: str | None = None,
    occasion: str | None = None,
    colors: dict | None = None,
) -> dict:
    """Seed a synthetic user, then return the seeded state for confirmation.

    `known_facts` is the spec's NESTED shape:
        {identity:{}, preferences:[], life_context:[], rejections:[]}
    routed per the verified Gap D destination table. NB: `preferences` is now INERT —
    its former store (conversational_entries) was dropped in migration 049; see the module
    docstring for why folding it into the heard track would misclassify it as wardrobe.

    `colors` seeds the two DISTINCT color axes coaching renders separately (never
    collapse one into the other):
        {"analysis": {"season": ..., "undertone": ..., "best_colors": [...]},
         "gravitates_toward": [...]}
      analysis          -> users.color_palette                            (axis A: what flatters him)
      gravitates_toward -> user_style_dna.color_preferences.gravitates_toward (axis B: what he likes)

    Build-loop fixture fields (all optional, TEST-only — see build-loop spec A.0):
      owns:     declared wardrobe -> closet_items source='heard' (renders in the heard bucket),
                so the propose->gap->substitute path is reproducible.
      in_play:  the item being built around this session (stored; carried in-turn).
      occasion: where they're going -> applied to the live FSM at send_message time.
    """
    require_test_slug(slug)
    user_uuid = slug_to_uuid(slug)
    pool.invalidate(user_uuid)  # next send_message reloads fresh from DB

    kf = known_facts or {}
    identity = kf.get("identity")
    # NB: kf["preferences"] no longer has a seed destination — the conversational_entries
    # table it wrote to was dropped (migration 049); see module docstring. A persona's stated
    # taste rides taste_identity + sessions_summary[].preference_facts + owns[] instead.
    life_context = kf.get("life_context")
    rejections = kf.get("rejections")

    with db.get_connection() as conn:
        cursor = conn.cursor()
        _upsert_user_row(cursor, user_uuid, slug)
        _write_taste_identity(cursor, user_uuid, taste_identity)
        _write_known_facts(cursor, user_uuid, identity)
        _write_owned(cursor, user_uuid, owns)
        _write_rejections(cursor, user_uuid, rejections)

        _colors = colors or {}
        _write_color_analysis(cursor, user_uuid, _colors.get("analysis"))
        _write_color_preferences(cursor, user_uuid, _colors.get("gravitates_toward"))

        # life_context rides a synthetic, most-recent distilled session so it
        # renders as "Life context mentioned". age=0 keeps it newest.
        if life_context:
            _insert_distilled_session(
                cursor,
                user_uuid,
                occasion="(seeded background)",
                items_worn=[],
                outcome=None,
                taste_signals=[],
                preference_facts=[],
                life_facts=list(life_context),
                what_worked=[],
                age_seconds=0,
            )

        # Explicit session summaries (older than the background row).
        summaries = sessions_summary or []
        n = len(summaries)
        for idx, s in enumerate(summaries):
            # newest summary gets the smallest positive offset (1s); background row at 0 stays newest
            age = n - idx
            _insert_distilled_session(
                cursor,
                user_uuid,
                occasion=s.get("occasion"),
                items_worn=s.get("items_discussed") or s.get("items_worn") or [],
                outcome=s.get("outcome"),
                taste_signals=s.get("taste_signals") or [],
                preference_facts=s.get("preference_facts") or [],
                life_facts=s.get("life_facts") or [],
                what_worked=s.get("what_worked") or [],
                age_seconds=age,
            )

    _write_inert_state(user_uuid, lifecycle_state)
    _write_scenario(user_uuid, in_play, occasion)

    seeded = inspect_profile(db, pool, slug)
    seeded["status"] = "seeded"
    return seeded


def seed_scenario(
    db,
    pool,
    slug: str,
    in_play: str | None = None,
    occasion: str | None = None,
    weather: dict | None = None,
) -> dict:
    """Set/replace just the per-session scenario (in_play + occasion + weather) for an
    already seeded user, without re-seeding the profile. occasion is applied to the live
    FSM on the next send_message; weather (TEST-only mock — {"temp_f": int, "condition":
    str}) is formatted into state.context["weather"]; in_play is stored for reference.
    No DB write."""
    require_test_slug(slug)
    user_uuid = slug_to_uuid(slug)
    _write_scenario(user_uuid, in_play, occasion, weather)
    return {
        "user_id": slug,
        "resolved_uuid": user_uuid,
        "scenario": read_scenario(user_uuid),
        "status": "scenario_set",
    }


def seed_closet_from_photos(
    db, pool, slug: str, folder: str, max_items: int = 5, *, _build_deps=None, _ingest_frame=None
) -> dict:
    """Build a REAL `source='seen'` closet track for a test persona from a folder of garment
    photos — the seen-track counterpart to seed_profile's heard track (Wave 3 item ①).

    Each image is run through the EXACT production camera-ingest pipeline
    (`controller.closet_ingest._build_ingest_deps` -> `ingest_frame` -> `extract_seen_items` ->
    `persist_seen_item` -> `closet_db.add_seen_item`): real FASHN/SegFormer segmentation, real
    FashionCLIP IMAGE embeddings, and real dedup-on-add — byte-identical to a live camera invoke.
    The deps are built ONCE and reused across photos so in-run dedup sees prior sightings.

    Needs, on the seeding host: FashionCLIP + segmentation weights and an OpenAI key for the
    GPT-4V classify step. Per-image failures (missing weights, OpenAI 429, unreadable file) are
    caught and reported per photo, never raised — a partial/degraded run still returns a summary.
    The users row is created if absent, so this runs standalone (photos-only) or after seed_profile.

    `_build_deps` / `_ingest_frame` are TEST seams (same injection idiom as extract_seen_items):
    default None -> the real `controller.closet_ingest` functions, imported lazily so the CV stack
    is only pulled in when a photo is actually ingested. Tests inject fakes to exercise the
    aggregation / per-photo isolation without the heavy pipeline."""
    require_test_slug(slug)
    user_uuid = slug_to_uuid(slug)

    exts = {".jpg", ".jpeg", ".png", ".webp"}
    dir_path = Path(folder)
    if not dir_path.is_dir():
        raise ProfileError(f"photos folder not found or not a directory: {folder!r}")
    images = sorted(p for p in dir_path.iterdir() if p.is_file() and p.suffix.lower() in exts)

    # Ensure the users row exists (photos-only path — no prior seed_profile required).
    with db.get_connection() as conn:
        _upsert_user_row(conn.cursor(), user_uuid, slug)

    per_photo: list[dict] = []
    total_inserted = total_merged = 0
    if images:
        # Resolve the ingest seams. Imported HERE (not at module top, and only when there's a
        # photo to ingest) so the eura_mcp import graph — and the guard/empty-folder paths — stay
        # free of the heavy CV stack (which spawns a background prewarm thread on import).
        build_deps = _build_deps
        ingest_frame = _ingest_frame
        if build_deps is None or ingest_frame is None:
            from controller.closet_ingest import _build_ingest_deps as _bd
            from controller.closet_ingest import ingest_frame as _if

            build_deps = build_deps or _bd
            ingest_frame = ingest_frame or _if

        deps = build_deps(user_uuid)  # built once, reused so in-run dedup sees prior sightings
        for img in images:
            try:
                summary = ingest_frame(img.read_bytes(), user_id=user_uuid, max_items=max_items, **deps)
                total_inserted += summary.get("inserted", 0)
                total_merged += summary.get("merged", 0)
                per_photo.append(
                    {
                        "photo": img.name,
                        "extracted": summary.get("extracted"),
                        "inserted": summary.get("inserted"),
                        "merged": summary.get("merged"),
                    }
                )
            except Exception as e:  # per-photo isolation — a bad frame must not abort the whole run
                per_photo.append({"photo": img.name, "error": f"{type(e).__name__}: {e}"})

    pool.invalidate(user_uuid)  # next send_message reloads the enriched closet from DB
    return {
        "user_id": slug,
        "resolved_uuid": user_uuid,
        "photos_found": len(images),
        "inserted": total_inserted,
        "merged": total_merged,
        "per_photo": per_photo,
        "status": "closet_seeded_from_photos",
    }


async def inspect_profile_async(db, pool, slug: str) -> dict:
    """Async because load_tier1_memory is async."""
    require_test_slug(slug)
    user_uuid = slug_to_uuid(slug)
    tier1 = await load_tier1_memory(user_uuid, db)
    style = db.get_user_style_preferences(user_uuid) or {}
    user = db.get_user(user_uuid)  # one read, used for both `exists` and the analysis color axis

    live = pool.peek(user_uuid)
    fsm = None
    if live is not None and getattr(live, "fsm", None) is not None:
        fsm = jsonable(getattr(live.fsm, "state", None))

    return {
        "user_id": slug,
        "resolved_uuid": user_uuid,
        "exists": user is not None,
        "taste_identity": jsonable(tier1.get("taste_identity")),
        "known_facts": jsonable(tier1.get("known_facts")),
        "wardrobe_knowledge": jsonable(tier1.get("wardrobe_knowledge")),
        "recent_sessions": jsonable(tier1.get("recent_sessions")),
        "dislikes_constraints": jsonable(style.get("dislikes_constraints")),
        # A taste write can land in EITHER field: coaching reads dislikes_constraints
        # for avoids, but a silhouette-phrased preference (or a mis-routed dislike)
        # lands in style_preferences.silhouette_preferences. Surface both so the
        # harness can assert the write regardless of which field caught it.
        # style_dna_item_count distinguishes "no user_style_dna row" (None) from
        # "row exists but fields empty" — the ambiguity that blinded the L2b reverify.
        "silhouette_preferences": jsonable((style.get("style_preferences") or {}).get("silhouette_preferences")),
        "style_preferences": jsonable(style.get("style_preferences")),
        "style_dna_item_count": style.get("item_count"),
        # Two DISTINCT color axes coaching renders separately (never collapsed):
        # color_palette = analysis (what flatters), color_preferences = stated preference.
        "color_palette": jsonable((user or {}).get("color_palette")),
        "color_preferences": jsonable(style.get("color_preferences")),
        "fsm_state": fsm,
        "active_modalities": pool.active_modalities(user_uuid),
        "scenario": read_scenario(user_uuid),  # build-loop fixture: in_play + occasion
        "lifecycle_state (inert, not read by coaching)": _read_inert_state(user_uuid),
    }


def inspect_profile(db, pool, slug: str) -> dict:
    """Sync wrapper used by seed_profile's confirmation read. Avoids the async
    loader by reading the same columns directly."""
    require_test_slug(slug)
    user_uuid = slug_to_uuid(slug)
    user = db.get_user(user_uuid)
    style = db.get_user_style_preferences(user_uuid) or {}
    return {
        "user_id": slug,
        "resolved_uuid": user_uuid,
        "exists": user is not None,
        "taste_identity": jsonable((user or {}).get("taste_identity")),
        "known_facts": jsonable((user or {}).get("known_facts")),
        "dislikes_constraints": jsonable(style.get("dislikes_constraints")),
        # Mirror inspect_profile_async: a taste write can land in either field.
        "silhouette_preferences": jsonable((style.get("style_preferences") or {}).get("silhouette_preferences")),
        "style_preferences": jsonable(style.get("style_preferences")),
        "style_dna_item_count": style.get("item_count"),
        # Two DISTINCT color axes coaching renders separately (never collapsed):
        # color_palette = analysis (what flatters), color_preferences = stated preference.
        "color_palette": jsonable((user or {}).get("color_palette")),
        "color_preferences": jsonable(style.get("color_preferences")),
        "scenario": read_scenario(user_uuid),  # build-loop fixture: in_play + occasion
        "lifecycle_state (inert, not read by coaching)": _read_inert_state(user_uuid),
    }
