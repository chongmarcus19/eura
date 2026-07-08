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

# Cap on conversational_entries pulled into `preferences`: the reader used to return EVERY
# row, which floods the need-gen prompt for chatty users (plan §4.1b). Take the most RECENT
# N wardrobe mentions — recency is the better signal for what the user cares about now.
READ_PREFERENCES_CAP = 40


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

    profile: dict[str, Any] = {
        "gender": identity.get("gender") or "men",
        "taste_identity": flatten_taste_identity(identity.get("taste_identity")),
        "preferences": list(reader.read_preferences(user_id) or []),
        "rejections": list(reader.read_rejections(user_id) or []),
        "owns": owns,
        "color_palette": color_palette,
        "_projection": {
            "owns_provenance": owns_prov,
            "owns_rows": len(owns_rows),
            "ingested": len(ingest_summaries),
            "ingest_summaries": ingest_summaries,
        },
    }
    return profile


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
            "gender": user.get("gender_preference") or user.get("gender"),
            "taste_identity": user.get("taste_identity"),
        }

    def read_preferences(self, user_id: str) -> list[str]:
        db = self._database()
        with db.get_connection() as conn:
            cursor = conn.cursor()
            # Most-recent N only (plan §4.1b) — the unbounded read floods the prompt for
            # chatty users. created_at DESC so the cap keeps the freshest wardrobe mentions.
            cursor.execute(
                "SELECT text FROM conversational_entries WHERE user_id = %s ORDER BY created_at DESC LIMIT %s",
                (user_id, READ_PREFERENCES_CAP),
            )
            return [row["text"] for row in cursor.fetchall() if row.get("text")]

    def read_color_palette(self, user_id: str) -> dict[str, Any] | None:
        db = self._database()
        user = db.get_user(user_id) or {}
        palette = user.get("color_palette")
        return palette if isinstance(palette, dict) else None

    def read_rejections(self, user_id: str) -> list[str]:
        db = self._database()
        style = db.get_user_style_preferences(user_id) or {}
        dislikes = style.get("dislikes_constraints") or {}
        if isinstance(dislikes, dict):
            return [*(dislikes.get("items") or []), *(dislikes.get("attributes") or [])]
        return []

    def read_owns(self, user_id: str) -> list[dict[str, Any]]:
        db = self._database()
        return db.get_user_items(user_id, lifecycle_states=["ACTIVE"]) or []
