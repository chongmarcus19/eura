"""update_profile_from_images: taste flatten, owns compose (name/fallback/drop), projection modes."""

from __future__ import annotations

import pytest
from sim_fakes import FakeCloset, FakeReader, photo_bytes

from services.closet.profile import compose_owns, flatten_taste_identity, update_profile_from_images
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


def _seen(uid, **kw):
    from services.closet.seen_item import SeenItem

    return SeenItem(user_id=uid, source="seen", confidence=0.85, category="top", **kw)
