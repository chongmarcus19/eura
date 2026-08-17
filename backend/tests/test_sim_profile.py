"""update_profile_from_images: taste flatten, owns compose (name/fallback/drop), projection modes."""

from __future__ import annotations

import pytest
from sim_fakes import FakeCloset, FakeReader, photo_bytes

from services.closet.profile import (
    STYLE_PREFERENCES_CAP,
    collect_color_preferences,
    collect_style_preferences,
    compose_owns,
    flatten_taste_identity,
    update_profile_from_images,
)
from services.sim.harness.sourcer import SourcedImage


def test_flatten_taste_identity_variants():
    assert flatten_taste_identity({"synthesized_anchor": "rugged-casual"}) == "rugged-casual"
    assert flatten_taste_identity({"user_phrasing": "clean"}) == "clean"
    assert flatten_taste_identity("already a string") == "already a string"
    assert flatten_taste_identity(None) == ""  # blank base -> byte-identical taste-less prompt
    assert flatten_taste_identity({}) == ""


def test_compose_owns_name_fallback_and_drop():
    owns, prov = compose_owns(
        [
            {"name": "light-wash denim jacket"},  # from_name
            {"color": "white", "subcategory": "sneakers"},  # fallback color+subcategory
            {"category": "top"},  # fallback category only
            {},  # nothing to say -> dropped, counted
        ]
    )
    assert owns == ["light-wash denim jacket", "white sneakers", "top"]
    assert prov == {"from_name": 1, "from_fallback": 2, "dropped": 1}


def test_projection_only_reads_db_when_images_empty():
    closet = FakeCloset()
    reader = FakeReader(closet)
    uid = "u1"
    closet.insert_fn(_seen(uid, name="denim jacket"))
    reader.seed(uid, taste_identity={"synthesized_anchor": "rugged"}, preferences=["earthy"], rejections=["flashy"])

    profile = update_profile_from_images(uid, [], reader=reader)
    assert profile["taste_identity"] == "rugged"
    assert profile["preferences"] == ["earthy"] and profile["rejections"] == ["flashy"]
    assert profile["owns"] == ["denim jacket"]
    assert profile["_projection"]["ingested"] == 0  # pure projection, no CV


@pytest.mark.parametrize(
    ("onboarding_gender", "mart_gender"),
    [
        ("menswear", "men"),
        ("womenswear", "women"),
        ("men", "men"),
        ("women", "women"),
        ("both-fluid", "men"),
        (None, "men"),
    ],
)
def test_projection_normalizes_onboarding_gender_for_mart(onboarding_gender, mart_gender):
    closet = FakeCloset()
    reader = FakeReader(closet)
    reader.seed("ugender", gender=onboarding_gender)

    profile = update_profile_from_images("ugender", [], reader=reader)

    assert profile["gender"] == mart_gender


def test_color_palette_flows_into_profile():
    closet = FakeCloset()
    reader = FakeReader(closet)
    uid = "ucp"
    palette = {"season": "autumn", "undertone": "warm", "best_colors": ["olive", "rust"]}
    reader.seed(uid, color_palette=palette)
    profile = update_profile_from_images(uid, [], reader=reader)
    assert profile["color_palette"] == palette


def test_color_palette_none_when_reader_lacks_method():
    # Backward-compat: a ProfileReader predating read_color_palette must still work — the
    # getattr guard yields color_palette=None (byte-identical palette-less prompt).
    class LegacyReader:
        def read_identity(self, u):
            return {"gender": "men", "taste_identity": "clean"}

        def read_preferences(self, u):
            return []

        def read_rejections(self, u):
            return []

        def read_owns(self, u):
            return []

    profile = update_profile_from_images("u", [], reader=LegacyReader())
    assert profile["color_palette"] is None


def test_blank_projection_yields_empty_taste_and_seen_owns():
    closet = FakeCloset()
    reader = FakeReader(closet)
    uid = "u2"
    reader.seed(uid, taste_identity=None)  # blank base
    closet.insert_fn(_seen(uid, name="white tee"))
    profile = update_profile_from_images(uid, [], reader=reader)
    assert profile["taste_identity"] == ""  # nothing to anchor on
    assert profile["owns"] == ["white tee"]  # she knows only what she saw


def test_ingest_half_writes_rows_then_projects():
    closet = FakeCloset()
    reader = FakeReader(closet)
    uid = "u3"
    reader.seed(uid, taste_identity={"synthesized_anchor": "workwear"})
    frame = SourcedImage(
        sha="s",
        image_bytes=photo_bytes(
            [
                {
                    "category": "boots",
                    "subcategory": "boots",
                    "color": "brown",
                    "description": "brown boots",
                    "embedding": [1.0, 0.0],
                }
            ]
        ),
        expected_garments=["brown boots"],
        route_hint="worn",
    ).image_bytes
    profile = update_profile_from_images(uid, [frame], reader=reader, ingest_deps=closet.capture_deps())
    assert profile["_projection"]["ingested"] == 1
    assert "brown boots" in profile["owns"]
    assert closet.rows[uid][0]["category"] == "shoes"


def test_ingest_requires_deps_when_images_present():
    reader = FakeReader(FakeCloset())
    with pytest.raises(ValueError, match="ingest_deps required"):
        update_profile_from_images("u", [b"x"], reader=reader)


# --------------------------------------------------------------------------- #
# finding #5: user_style_dna affinities (what the user LOVES)                  #
# --------------------------------------------------------------------------- #
def test_collect_style_preferences_shapes():
    # dict shape (the schema default, migration 009): only the TERM-like sub-lanes are read.
    raw = {
        "fit_preference": "relaxed",
        "silhouette_preferences": ["high-waisted", "structured"],
        "material_preferences": [None, "", 7, "linen"],  # None/blank/non-str dropped
        # excluded lanes ↓
        "formality_range": {"low": "casual", "high": "smart_casual"},
        "style_trajectory": "started new job, wants more polished looks",
    }
    terms = collect_style_preferences(raw)
    assert "relaxed" in terms and "high-waisted" in terms and "linen" in terms
    assert None not in terms and "" not in terms and 7 not in terms
    # `formality_range` is a RANGE on a different axis — its endpoints are not style preferences.
    assert "casual" not in terms and "smart_casual" not in terms
    # `style_trajectory` is PROSE — a sentence must never be injected as a preference term.
    assert not any("started new job" in t for t in terms)
    # an unknown sub-lane added to the JSONB later must not silently leak in (allowlist, not denylist)
    assert collect_style_preferences({"some_future_key": ["leak"]}) == []
    # list shape and None both work without raising.
    assert collect_style_preferences(["clean", "minimal"]) == ["clean", "minimal"]
    assert collect_style_preferences(None) == []


def test_collect_color_preferences_excludes_avoids():
    raw = {
        "gravitates_toward": ["olive", "navy"],
        "avoids": ["neon", "pastels"],  # NEGATIVE — must NOT land in best_colors
        "favorite_combos": [["navy", "cream"], ["black", "olive"]],
    }
    colors = collect_color_preferences(raw)
    assert "olive" in colors and "navy" in colors and "cream" in colors and "black" in colors
    assert "neon" not in colors and "pastels" not in colors
    # allowlist: a future negative sub-lane can't leak into best_colors either
    assert collect_color_preferences({"seasonal_avoids": ["neon"]}) == []
    # case-insensitive dedup, first-seen order preserved (navy/olive appear once).
    assert colors == _dedup_preserve(colors)
    # list shape and None both work.
    assert collect_color_preferences(["rust", "rust", "RUST"]) == ["rust"]
    assert collect_color_preferences(None) == []


def _dedup_preserve(xs):
    seen, out = set(), []
    for x in xs:
        k = x.lower()
        if k not in seen:
            seen.add(k)
            out.append(x)
    return out


def test_style_preferences_land_in_preferences_after_conversational():
    closet = FakeCloset()
    reader = FakeReader(closet)
    uid = "usd"
    reader.seed(
        uid,
        preferences=["earthy", "muted tones"],  # conversational
        style_preferences={"fit_preference": "relaxed", "silhouette_preferences": ["structured"]},
    )
    profile = update_profile_from_images(uid, [], reader=reader)
    # conversational FIRST, style_dna terms appended after.
    assert profile["preferences"][:2] == ["earthy", "muted tones"]
    assert "relaxed" in profile["preferences"] and "structured" in profile["preferences"]


def test_color_preferences_land_in_preferred_colors_not_preferences():
    # Preference colors go to the COLOR channel (`preferred_colors`), DISTINCT from the analysis
    # channel (`color_palette.best_colors`) and NEVER the style lane (`preferences`). #173/#223.
    closet = FakeCloset()
    reader = FakeReader(closet)
    uid = "ucolor"
    reader.seed(uid, color_preferences={"gravitates_toward": ["olive", "rust"], "avoids": ["neon"]})
    profile = update_profile_from_images(uid, [], reader=reader)
    assert profile["preferred_colors"] == ["olive", "rust"]  # PREFERENCE axis
    # color goes to the COLOR channel, NEVER the style lane; avoids excluded everywhere here.
    assert "olive" not in profile["preferences"] and "rust" not in profile["preferences"]
    assert "neon" not in profile["preferred_colors"]
    # No users.color_palette seeded -> analysis axis stays absent, NOT synthesized from preference.
    assert profile["color_palette"] is None


def test_analysis_and_preference_axes_stay_separate_never_merged():
    # The two axes are kept DISTINCT (eura-board #42->#43): best_colors is the ANALYSIS axis
    # (what FLATTERS) and stays pure; preferred_colors is the PREFERENCE axis (what he LIKES).
    # They are NOT merged even when both are present — need_generator reads both as separate lines.
    closet = FakeCloset()
    reader = FakeReader(closet)
    uid = "umerge"
    reader.seed(
        uid,
        color_palette={"season": "autumn", "undertone": "warm", "best_colors": ["olive"]},
        color_preferences={"gravitates_toward": ["rust", "Olive"]},
    )
    profile = update_profile_from_images(uid, [], reader=reader)
    cp = profile["color_palette"]
    assert cp["season"] == "autumn" and cp["undertone"] == "warm"  # analysis metadata intact
    assert cp["best_colors"] == ["olive"]  # ANALYSIS axis PURE — no preference colors folded in
    assert profile["preferred_colors"] == ["rust", "Olive"]  # PREFERENCE axis, separate


def test_preference_colors_exposed_distinctly_from_analysis():
    # Divergent axes (a cool-season user who gravitates to warm colors): the preference colors
    # must NOT contaminate the analysis best_colors, and vice versa.
    closet = FakeCloset()
    reader = FakeReader(closet)
    uid = "usplit"
    reader.seed(
        uid,
        color_palette={"season": "winter", "undertone": "cool", "best_colors": ["navy", "charcoal"]},
        color_preferences={"gravitates_toward": ["rust", "camel"]},  # warm colors he LIKES
    )
    profile = update_profile_from_images(uid, [], reader=reader)
    assert profile["preferred_colors"] == ["rust", "camel"]  # PREFERENCE axis alone
    assert profile["color_palette"]["best_colors"] == ["navy", "charcoal"]  # ANALYSIS axis PURE
    assert profile["color_palette"]["season"] == "winter"


def test_preferred_colors_empty_when_no_preference_signal():
    closet = FakeCloset()
    reader = FakeReader(closet)
    uid = "unopref"
    reader.seed(uid, color_palette={"best_colors": ["navy"]})
    profile = update_profile_from_images(uid, [], reader=reader)
    assert profile["preferred_colors"] == []


def test_preference_colors_do_not_synthesize_an_analysis_palette():
    # No users.color_palette seeded -> the analysis axis stays None; preference colors are carried
    # on preferred_colors ALONE, never laundered into a synthesized best_colors palette.
    closet = FakeCloset()
    reader = FakeReader(closet)
    uid = "unull"
    reader.seed(uid, color_preferences={"gravitates_toward": ["camel", "cream"]})
    profile = update_profile_from_images(uid, [], reader=reader)
    assert profile["color_palette"] is None
    assert profile["preferred_colors"] == ["camel", "cream"]


def test_style_dna_reader_without_method_still_builds():
    # A reader predating read_style_dna (only the pre-finding-#5 methods) must not crash.
    class LegacyReader:
        def read_identity(self, u):
            return {"gender": "men", "taste_identity": "clean"}

        def read_preferences(self, u):
            return ["earthy"]

        def read_rejections(self, u):
            return []

        def read_owns(self, u):
            return []

    profile = update_profile_from_images("u", [], reader=LegacyReader())
    assert profile["preferences"] == ["earthy"]  # byte-identical: no style_dna folded in
    assert profile["color_palette"] is None


def test_no_style_dna_is_byte_identical():
    # A seeded reader with NO style/color preferences must project exactly as before finding #5.
    closet = FakeCloset()
    reader = FakeReader(closet)
    uid = "uempty"
    reader.seed(uid, preferences=["earthy"], color_palette={"season": "winter", "best_colors": ["navy"]})
    profile = update_profile_from_images(uid, [], reader=reader)
    assert profile["preferences"] == ["earthy"]
    assert profile["color_palette"] == {"season": "winter", "best_colors": ["navy"]}


def test_style_preferences_cap_enforced():
    closet = FakeCloset()
    reader = FakeReader(closet)
    uid = "ucap"
    conversational = [f"conv{i}" for i in range(5)]
    huge = [f"style{i}" for i in range(STYLE_PREFERENCES_CAP + 25)]
    reader.seed(uid, preferences=conversational, style_preferences={"silhouette_preferences": huge})
    profile = update_profile_from_images(uid, [], reader=reader)
    # conversational preserved whole; style contribution capped at STYLE_PREFERENCES_CAP.
    assert profile["preferences"][:5] == conversational
    style_folded = profile["preferences"][5:]
    assert len(style_folded) == STYLE_PREFERENCES_CAP
    assert style_folded == huge[:STYLE_PREFERENCES_CAP]


def test_db_reader_preferences_never_queries_conversational_entries():
    """Regression guard (PR A): the mart feed's `preferences` lane must NOT be re-pointed at
    `conversational_entries`. That table was contracted (migration 027) for OWNED wardrobe items
    the user mentioned — an ownership store, superseded by `closet_items source='heard'` (PR #308),
    then DROPPED (migration 049) — NOT a preferences source.

    As of Wave 3 item ③ the lane IS wired: `read_preferences` now reads
    `distilled_sessions.preference_facts` + positive `taste_signals`, plus `user_style_dna` STYLE
    terms folded in by the caller. This guard asserts the DURABLE invariant (no SQL against the
    dropped table) — it must survive the wiring without being rewritten.

    Offline/fake-based (CI's Postgres runs no migrations). Fails if someone re-points the reader to
    the old `SELECT ... FROM conversational_entries` query."""
    from services.closet.profile import DbProfileReader

    executed: list[str] = []

    class _Cursor:
        def execute(self, sql, params=None):
            executed.append(sql)

        def fetchall(self):
            return []

    class _Conn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def cursor(self):
            return _Cursor()

    class _SpyDB:
        def get_connection(self):
            return _Conn()

    reader = DbProfileReader(db=_SpyDB())
    result = reader.read_preferences("test-user")
    assert isinstance(result, list)
    assert not any("conversational_entries" in sql for sql in executed), (
        "regression: DbProfileReader.read_preferences queried conversational_entries — the mart "
        "preferences lane must not read that ownership-contracted table (PR A). SQL seen: " + repr(executed)
    )


def _seen(uid, **kw):
    from services.closet.seen_item import SeenItem

    return SeenItem(user_id=uid, source="seen", confidence=0.85, category="top", **kw)
