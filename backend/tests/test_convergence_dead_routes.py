"""Regression guards for the convergence cleanup Phase 1 deletions (board #313/#314/#315).

Pure-subtraction PR. These tests pin the deletions so the dead surface can't
silently come back, and — critically — a negative control per router so the
guard can't pass by an *emptied* router (a deletion PR's suite must get loud,
not quiet, when it goes wrong). Mirrors the pattern in test_closet_routes.py
(Cleanup #2).

No DB / network: we introspect each router's own route table, and assert the
whole-file deletions are no longer importable.
"""

import importlib
import sys
from pathlib import Path

import pytest
from fastapi.routing import APIRoute

sys.path.insert(0, str(Path(__file__).parent.parent))


def _mounted(router) -> set[tuple[str, str]]:
    """{(METHOD, path)} for a router's real HTTP routes."""
    return {(m, rt.path) for rt in router.routes if isinstance(rt, APIRoute) for m in rt.methods}


# ---------------------------------------------------------------------------
# Whole-file deletions (PR A inspo/memories, PR C wardrobe_integration)
# ---------------------------------------------------------------------------


class TestDeletedModules:
    @pytest.mark.parametrize(
        "module",
        [
            "api.routes.inspo",
            "api.routes.memories",
            "api.routes.outfits",
            "api.routes.daily_snaps",
            "methods.wardrobe_integration",
            "services.product_library.inspo",
        ],
    )
    def test_module_is_gone(self, module):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(module)

    @pytest.mark.parametrize("name", ["inspo_router", "memories_router", "outfits_router", "daily_snaps_router"])
    def test_router_unregistered(self, name):
        import api.routes as routes

        assert not hasattr(routes, name), f"{name} still exported from api.routes"
        assert name not in routes.__all__, f"{name} still in api.routes.__all__"

    def test_product_library_no_longer_reexports_inspo(self):
        import services.product_library as pl

        for fn in ("create_inspo_outfit", "get_user_inspo_outfits", "record_item_tap", "record_outfit_swipe"):
            assert not hasattr(pl, fn), f"product_library still re-exports {fn}"


# ---------------------------------------------------------------------------
# Surgical route deletions — each router: deleted paths absent, kept paths present
# ---------------------------------------------------------------------------

# (method, path) tuples. GONE must be absent; KEPT is the negative control.
_TRACKING_GONE = [
    ("POST", "/tracking/mart/events"),
    ("GET", "/tracking/mart/analytics"),
    ("GET", "/tracking/outfits/analytics"),
    ("POST", "/tracking/style-dna/snapshots"),
    ("GET", "/tracking/style-dna/history"),
    ("GET", "/tracking/style-dna/diff"),
    ("POST", "/tracking/style-dna/check-snapshot"),
    ("POST", "/tracking/gaps/resolutions"),
    ("GET", "/tracking/gaps/analytics"),
]
_TRACKING_KEPT = [
    ("POST", "/tracking/mart/events/batch"),
    ("POST", "/tracking/outfits/generations"),
    ("PATCH", "/tracking/outfits/generations/{generation_id}"),
    ("POST", "/tracking/outfits/{outfit_id}/wear"),
]

_PROFILE_GONE = [
    ("GET", "/profile/style-dials"),
    ("PUT", "/profile/style-dials"),
    ("GET", "/profile/colors-i-like"),
    ("PUT", "/profile/colors-i-like"),
    ("POST", "/profile/color-palette/analyze"),
    ("GET", "/profile/complete"),
]
_PROFILE_KEPT = [
    ("GET", "/profile/color-palette"),
    ("PUT", "/profile/color-palette"),
]

_PHOTO_GONE = [
    ("POST", "/api/v1/photo-grading/grade-upload"),
    ("GET", "/api/v1/photo-grading/config"),
]
_PHOTO_KEPT = [("POST", "/api/v1/photo-grading/grade")]

_MART_GONE = [("POST", "/mart/events")]
_MART_KEPT = [("GET", "/mart/feed")]

# bridge.py was reduced to its non-generation surface (taste-first cut): the
# outfit-generation routes are gone; mock-closet image serving + Eura TTS stay.
_BRIDGE_GONE = [
    ("POST", "/bridge/generate-outfit"),
    ("POST", "/bridge/swap-item"),
    ("POST", "/bridge/visualize"),
]
_BRIDGE_KEPT = [
    ("GET", "/bridge/items/{item_id}/image"),
    ("POST", "/bridge/tts"),
]

_CONV_GONE = [
    ("POST", "/conversation/{conversation_id}/voice"),
    ("POST", "/conversation/style-advice"),
]
_CONV_KEPT = [("POST", "/conversation/{conversation_id}/message")]

_HUME_GONE = [
    ("GET", "/sessions"),
    ("POST", "/test/push-outfit/{session_id}"),
]
_HUME_KEPT = [("POST", "/chat/completions")]


def _router(modpath):
    return importlib.import_module(modpath).router


@pytest.mark.parametrize(
    "modpath,gone,kept",
    [
        ("api.routes.tracking", _TRACKING_GONE, _TRACKING_KEPT),
        ("api.routes.profile", _PROFILE_GONE, _PROFILE_KEPT),
        ("api.routes.photo_grading", _PHOTO_GONE, _PHOTO_KEPT),
        ("api.routes.mart", _MART_GONE, _MART_KEPT),
        ("api.routes.bridge", _BRIDGE_GONE, _BRIDGE_KEPT),
        ("api.routes.conversation", _CONV_GONE, _CONV_KEPT),
        ("api.routes.hume", _HUME_GONE, _HUME_KEPT),
    ],
)
class TestSurgicalRouteDeletions:
    def test_deleted_routes_absent(self, modpath, gone, kept):
        mounted = _mounted(_router(modpath))
        for method, path in gone:
            assert (method, path) not in mounted, f"deleted route still mounted: {method} {path}"

    def test_retained_routes_present(self, modpath, gone, kept):
        # Negative control: the sweep was surgical, not an emptied router.
        mounted = _mounted(_router(modpath))
        for method, path in kept:
            assert (method, path) in mounted, f"retained route was lost: {method} {path}"


# ---------------------------------------------------------------------------
# PR C — dead handler gone; the live compatibility engine survives it
# ---------------------------------------------------------------------------


class TestWardrobeAnalyticsRemoval:
    def test_handler_method_gone(self):
        from controller.handlers.chat_handlers import ChatHandlersMixin

        assert not hasattr(ChatHandlersMixin, "_handle_wardrobe_analytics")

    def test_compatibility_engine_survives(self):
        # The method was deleted; the engine function it called stays live.
        from services.compatibility import get_most_versatile_items

        assert callable(get_most_versatile_items)
