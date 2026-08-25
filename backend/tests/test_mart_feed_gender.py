"""The Mart feed served MENSWEAR to womenswear accounts (observed 2026-08-24, four accounts).

Three independent defects stacked into one symptom, and each is pinned here:

1. TWO LANES, TWO COLUMNS. The feed's profile projection read `users.gender_preference` and
   nothing else; the in-chat shop lane reads `known_facts.clothing_gender`. Same user, two
   answers — which is exactly what the report described ("in-chat commerce correctly returns
   womens"). The old expression's second half (`user.get("gender")`) was dead: no such column.

2. THE STABLE DROP OUTLIVED THE PICK. The drop is built once and served verbatim forever. The
   client fired the first build before Beat 3 collected the gender, so the drop was built on the
   men-first default and then frozen. Nothing invalidated it.

3. THE GUARD WAS ASYMMETRIC. `_WRONG_GENDER["women"]` required the possessive, so "Men Nuptse"
   and "Man's Coat" passed a filter that would have caught their women's mirror images.
"""

import pytest

from api.routes.mart import _drop_stale_gender
from services.closet.profile import _resolve_clothing_gender
from services.mart.harness.engine import _WRONG_GENDER

# --------------------------------------------------------------------------- #
# 1. One gender, read from the same two places the shop lane reads             #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "user, expected",
    [
        # The onboarding pick, stored verbatim, canonicalized here.
        ({"gender_preference": "womenswear"}, "women"),
        ({"gender_preference": "menswear"}, "men"),
        # THE FIX: the shop lane's column is now readable by the feed. 51 accounts carry this
        # with `gender_preference` NULL — before this they all projected to the men-first default.
        ({"known_facts": {"clothing_gender": "women"}}, "women"),
        ({"known_facts": {"clothing_gender": "male"}}, "men"),
        # "both-fluid" normalizes to "" ON PURPOSE (the fluid case keeps the launch default), so
        # it must not SHADOW a real gender the conversation lane recorded.
        ({"gender_preference": "both-fluid", "known_facts": {"clothing_gender": "women"}}, "women"),
        # Nothing known -> "" so the caller applies its own men-first default.
        ({}, ""),
        ({"gender_preference": "both-fluid"}, ""),
        ({"known_facts": None}, ""),
        ({"known_facts": "not-a-dict"}, ""),
    ],
)
def test_resolve_clothing_gender(user, expected):
    assert _resolve_clothing_gender(user) == expected


def test_db_reader_projects_the_conversation_lane_gender():
    """The READ PATH, not just the helper. `DbProfileReader.read_identity` is what the feed's
    profile projection calls; before the fix its only gender source was `gender_preference`
    (its `user.get("gender")` fallback names a column that does not exist), so an account whose
    gender lives in `known_facts.clothing_gender` projected to the men-first default."""
    from services.closet.profile import DbProfileReader

    class _Db:
        def get_user(self, user_id):
            return {"known_facts": {"clothing_gender": "women"}, "taste_identity": "minimal"}

    identity = DbProfileReader(db=_Db()).read_identity("u1")
    assert identity["gender"] == "women"
    assert identity["taste_identity"] == "minimal"


def test_feed_projection_agrees_with_the_shop_lane():
    """The regression in one line: both lanes, one user, one answer."""
    from services.mart.garment_vocab import normalize_gender

    user = {"gender_preference": None, "known_facts": {"clothing_gender": "women"}}
    shop_lane = normalize_gender((user["known_facts"] or {}).get("clothing_gender")) or "men"
    feed_lane = _resolve_clothing_gender(user) or "men"
    assert feed_lane == shop_lane == "women"


# --------------------------------------------------------------------------- #
# 2. A drop built for the wrong gender is discarded, the ledger is not         #
# --------------------------------------------------------------------------- #


class _FakeDb:
    def __init__(self, user):
        self._user = user

    def get_user(self, user_id):
        return self._user


def _state(built_for, **ledger):
    return {"feed": {"profile": {"gender": built_for}, "feed": [{"title": "x"}]}, **ledger}


@pytest.fixture
def patch_db(monkeypatch):
    def _patch(user):
        import api.routes.mart as mart_route

        monkeypatch.setattr(mart_route, "db", _FakeDb(user))

    return _patch


def test_stale_mens_drop_is_discarded_for_a_womens_account(patch_db):
    patch_db({"gender_preference": "womenswear"})
    out = _drop_stale_gender("u1", _state("men", saved=["a"], toward=["b"]))
    assert "feed" not in out, "the men's drop must not be served to a women's account"
    # The ledger is EARNED state and gender-neutral — the rebuild inherits it.
    assert out["saved"] == ["a"] and out["toward"] == ["b"]


def test_matching_gender_serves_the_stored_drop_untouched(patch_db):
    """The expensive half: a rebuild costs an LLM sweep + SerpAPI, so this must not over-fire."""
    patch_db({"gender_preference": "menswear"})
    state = _state("men", saved=["a"])
    assert _drop_stale_gender("u1", state) is state


def test_drop_with_no_recorded_gender_is_left_alone(patch_db):
    patch_db({"gender_preference": "womenswear"})
    state = {"feed": {"profile": {}, "feed": [{"title": "x"}]}}
    assert _drop_stale_gender("u1", state) is state


def test_unknown_gender_resolves_to_the_men_first_default(patch_db):
    """No pick anywhere -> "men", which is what a men-built drop was built under. No rebuild."""
    patch_db({})
    state = _state("men")
    assert _drop_stale_gender("u1", state) is state


def test_absent_or_feedless_state_passes_through(patch_db):
    patch_db({"gender_preference": "womenswear"})
    assert _drop_stale_gender("u1", None) is None
    assert _drop_stale_gender("u1", {}) == {}


def test_check_fails_open(monkeypatch):
    """A feed that is stale is a smaller failure than a feed that will not load."""
    import api.routes.mart as mart_route

    class _Boom:
        def get_user(self, user_id):
            raise RuntimeError("db down")

    monkeypatch.setattr(mart_route, "db", _Boom())
    state = _state("men")
    assert _drop_stale_gender("u1", state) is state


# --------------------------------------------------------------------------- #
# 3. The wrong-gender title guard is symmetric                                 #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "title",
    [
        "Clarks Wallabee Boot 26183075 Mens Brown Suede",  # shipped into a real feed
        "BAPE X CLOT SUPERSTAR BY EDISON CHEN MENS",  # shipped into a real feed
        "Timex Men's Easy Reader Watch",
        "The North Face Men Nuptse Jacket",  # bare plural — leaked before the fix
        "Man's Wool Overcoat",  # bare singular — leaked before the fix
        "Boys Puffer Jacket",
    ],
)
def test_womens_feed_drops_menswear_titles(title):
    assert _WRONG_GENDER["women"].search(title)


@pytest.mark.parametrize(
    "title",
    [
        "Nike Air Max Womens",
        "Filson Women Wool Blazer",  # the observed leak into a men's feed
        "Woman Within Plus Tunic",
        "Ladies Silk Scarf",
        "Girls Denim Jacket",
    ],
)
def test_mens_feed_drops_womenswear_titles(title):
    assert _WRONG_GENDER["men"].search(title)


@pytest.mark.parametrize(
    "title",
    [
        "Levi's 501 Original Fit Jeans",
        "Buck Mason White Slub Classic Tee",  # 'Mason' must not read as 'man'
        "Mansur Gavriel Bucket Bag",  # 'Mansur' must not read as 'man'
        "Menswear-Inspired Wool Blazer",  # 'Menswear' is one token, not 'men'
        "The Sunset Crew in Black Indigo Terry",
    ],
)
def test_neither_pattern_touches_an_ungendered_title(title):
    assert not _WRONG_GENDER["men"].search(title)
    assert not _WRONG_GENDER["women"].search(title)


# --------------------------------------------------------------------------- #
# 4. The route, end to end: a womenswear account is not served the men's drop  #
# --------------------------------------------------------------------------- #


class _RouteDb:
    """The three reads `get_feed` makes, plus the `get_user` the staleness check needs."""

    def __init__(self, state, user):
        self.state = state
        self.user = user
        self.saved: list[dict] = []

    def get_mart_state(self, user_id):
        return self.state

    def save_mart_state(self, user_id, state):
        self.state = state
        self.saved.append(state)
        return True

    def count_active_items(self, user_id):
        return 0

    def get_user(self, user_id):
        return self.user


@pytest.fixture
def route(monkeypatch):
    import services.mart.mart_factory as factory
    from api.routes import mart as mart_module

    def _setup(state, user, builder=None):
        rdb = _RouteDb(state, user)
        monkeypatch.setattr(mart_module, "db", rdb)
        mart_module._BUILDS_IN_FLIGHT.clear()
        mart_module._BUILD_FAILURES.clear()
        builds: list[dict | None] = []

        def _fake_build(user_id, *, db=None, state=None):
            builds.append(state)
            if builder is not None:
                return builder(state)
            raise RuntimeError("stop here — we only assert THAT a rebuild was attempted")

        monkeypatch.setattr(factory, "build_mart_for_user", _fake_build)
        return mart_module, rdb, builds

    return _setup


def _mens_drop(**ledger):
    return {
        "feed": {"profile": {"gender": "men"}, "feed": [{"title": "Clarks Wallabee Mens Brown"}]},
        "saved": ["keep-me"],
        **ledger,
    }


def test_route_does_not_serve_a_mens_drop_to_a_womenswear_account(route):
    """The reported bug, at the door. Before the fix this returned the men's drop verbatim."""
    import asyncio

    mart_module, _rdb, builds = route(_mens_drop(), {"gender_preference": "womenswear"})

    async def go():
        resp = await mart_module.get_feed(current_user={"user_id": "u-women"})
        data = resp["data"]
        assert data["building"] is True, "the stale men's drop must be rebuilt, not served"
        assert data["items"] == [] and data["looks"] == []
        await mart_module._BUILDS_IN_FLIGHT.get("u-women")
        # The rebuild inherits the ledger but NOT the feed.
        assert len(builds) == 1
        assert builds[0]["saved"] == ["keep-me"] and "feed" not in builds[0]

    asyncio.run(go())


def test_route_serves_a_matching_drop_without_rebuilding(route):
    """The cost guard: an in-gender drop is still served verbatim, no build kicked off."""
    import asyncio

    class _Mart:
        feed = {"feed": [], "looks": [], "items": []}

        async def ensure_feed(self):
            return self.feed

        def reactions(self):
            return {}

    def _serve(state):
        assert state and state.get("feed"), "the stored drop must reach the Mart intact"
        return _Mart()

    mart_module, _rdb, builds = route(_mens_drop(), {"gender_preference": "menswear"}, builder=_serve)

    async def go():
        resp = await mart_module.get_feed(current_user={"user_id": "u-men"})
        assert not resp["data"].get("building")
        assert not mart_module._BUILDS_IN_FLIGHT, "no background build for an in-gender drop"
        assert len(builds) == 1 and builds[0].get("feed"), "served from the stored drop, not rebuilt"

    asyncio.run(go())
