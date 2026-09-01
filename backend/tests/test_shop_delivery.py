"""A finished search reaches the phone without waiting for the user to speak again.

Prod, 2026-08-31:

    21:39:20.815  user: "Can you find me some h and m shirts?"
    21:39:29.724  eura: "Let me pull a few options. One sec."
    21:39:32.316  shop_async_search_ms=10601 (5 results)     <- RESULTS READY
                        ... 33 seconds of blank screen ...
    21:40:05.461  user: "Hello."                             <- he gave up and spoke
    21:40:10.784  eura: "Found a few. The Oxford shirt..."    + cards

The done-callback stashed the products and notified nobody; `_narrate_pending_shop` has exactly one
production caller, inside `process_user_request`. The cards were hostage to the next utterance.

What is pinned here, in order of how badly it bit:
  1. the callback delivers rather than only stashing
  2. it delivers EXACTLY ONCE — the narration turn must not re-push the same cards
  3. every exit sends a terminal frame, including empty and failed, or the phone's spoken
     progress beat has nothing to stop it
  4. no phone attached is not an error

Run:  cd backend && pytest tests/test_shop_delivery.py -q
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import utils.config as cfg
from controller.shop_transport import deliver_shop_result


def _pending(products=None, error=False, query="h and m shirts"):
    return {"query": query, "products": products, "error": error, "report": {}}


class _Phone:
    """A handset that records every frame it was sent."""

    def __init__(self, accepts: bool = True):
        self.frames: list = []
        self.accepts = accepts

    async def __call__(self, frame: dict) -> bool:
        self.frames.append(frame)
        return self.accepts

    def types(self):
        return [f["type"] for f in self.frames]


@pytest.fixture(autouse=True)
def _links_off(monkeypatch):
    """Deferred link resolution is its own flag and its own test — off by default here."""
    monkeypatch.setattr(cfg, "EURA_SHOP_DEFER_LINKS", False)


# ---------------------------------------------------------------------------
# The delivery itself
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_products_reach_the_phone():
    phone = _Phone()
    pending = _pending([{"title": "H&M Oxford Shirt", "brand": "H&M"}])

    assert await deliver_shop_result(phone, pending) is True
    assert phone.types() == ["shop_products", "shop_done"]
    assert phone.frames[0]["label"] == "h and m shirts", "the strip needs to say what it is"


@pytest.mark.asyncio
async def test_the_slot_is_marked_so_narration_does_not_re_push():
    """THE DUPLICATE. `_narrate_shop_products` returns its products in `data`, and
    `generate_live_response` pushes whatever is in `data["products"]` — so without this mark the
    narration turn puts the same five cards on screen a second time."""
    phone = _Phone()
    pending = _pending([{"title": "H&M Oxford Shirt"}])

    await deliver_shop_result(phone, pending)
    assert pending["cards_delivered"] is True


@pytest.mark.asyncio
async def test_an_undelivered_push_is_not_marked():
    """Nobody took it, so the narration turn SHOULD still push. A duplicate the user never saw
    beats a strip that never arrives."""
    phone = _Phone(accepts=False)
    pending = _pending([{"title": "H&M Oxford Shirt"}])

    assert await deliver_shop_result(phone, pending) is False
    assert "cards_delivered" not in pending


# ---------------------------------------------------------------------------
# Every exit is terminal
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_empty_search_still_sends_the_terminal_frame():
    """The phone starts a spoken progress beat when a search goes pending. A search that returns
    nothing and says nothing leaves that beat firing into an empty session."""
    phone = _Phone()
    await deliver_shop_result(phone, _pending([]))

    assert phone.types() == ["shop_done"], "no cards, but the beat must still be stopped"
    assert phone.frames[0]["count"] == 0
    assert phone.frames[0]["delivered"] is False


@pytest.mark.asyncio
async def test_a_failed_search_says_so():
    phone = _Phone()
    await deliver_shop_result(phone, _pending([], error=True))

    assert phone.types() == ["shop_done"]
    assert phone.frames[0]["failed"] is True


@pytest.mark.asyncio
async def test_a_throwing_transport_still_sends_the_terminal_frame():
    """The card push failing is the exact moment the beat most needs stopping."""
    sent: list = []

    async def _flaky(frame):
        if frame["type"] == "shop_products":
            raise RuntimeError("socket died mid-write")
        sent.append(frame["type"])
        return True

    await deliver_shop_result(_flaky, _pending([{"title": "x"}]))
    assert sent == ["shop_done"]


@pytest.mark.asyncio
async def test_delivery_never_raises():
    """It runs inside a done-callback's background task. A raise here loses the results."""

    async def _explode(_frame):
        raise RuntimeError("everything is on fire")

    assert await deliver_shop_result(_explode, _pending([{"title": "x"}])) is False


@pytest.mark.asyncio
async def test_no_phone_is_not_an_error():
    """The text door, the harness and the sim have no handset. Narration still works as before."""
    pending = _pending([{"title": "x"}])
    assert await deliver_shop_result(None, pending) is False
    assert "cards_delivered" not in pending


# ---------------------------------------------------------------------------
# Deferred link resolution
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_deferred_links_resolve_after_the_cards_are_up(monkeypatch):
    """~2.3s of a 10.6s search, and all it changes is where a tap goes. Cards first, links after."""
    monkeypatch.setattr(cfg, "EURA_SHOP_DEFER_LINKS", True)
    resolved: list = []

    async def _resolve(cards, link_resolver=None):
        resolved.append(len(cards))
        for c in cards:
            c["product_url"] = "https://real-retailer.com/p/1"

    monkeypatch.setattr("services.mart.recommend.resolve_cards_in_place", _resolve)
    phone = _Phone()
    await deliver_shop_result(phone, _pending([{"title": "x", "product_url": "https://google/redirect"}]))

    assert phone.types() == ["shop_products", "shop_products_update", "shop_done"]
    assert resolved == [1]
    assert phone.frames[0]["products"][0]["product_url"] == "https://real-retailer.com/p/1", (
        "the same list object is updated in place, so the update frame carries the resolved URLs"
    )


@pytest.mark.asyncio
async def test_a_failed_link_resolve_does_not_lose_the_cards(monkeypatch):
    monkeypatch.setattr(cfg, "EURA_SHOP_DEFER_LINKS", True)

    async def _explode(cards, link_resolver=None):
        raise RuntimeError("serpapi down")

    monkeypatch.setattr("services.mart.recommend.resolve_cards_in_place", _explode)
    phone = _Phone()
    assert await deliver_shop_result(phone, _pending([{"title": "x"}])) is True
    assert "shop_products" in phone.types() and "shop_done" in phone.types()


# ---------------------------------------------------------------------------
# The retry arithmetic (G4)
# ---------------------------------------------------------------------------


def test_the_serpapi_budget_fits_under_the_cancel_ceiling():
    """RECOMPUTED, NOT ASSERTED. These two values used to never reach the request at all — the
    factory forwarded them on the serpapi branch and dropped them on the hybrid branch prod runs.
    Forwarding them at the old 12s/2 would still have been a half-fix: 3 attempts x 12s + 1.8s
    backoff is 37.8s against a 25s ceiling that CANCELS the task and loses the results.

    `search_service` backs off 0.6 * (attempt + 1) between attempts.
    """
    attempts = cfg.EURA_SHOP_SERPAPI_MAX_RETRIES + 1
    backoff = sum(0.6 * (i + 1) for i in range(cfg.EURA_SHOP_SERPAPI_MAX_RETRIES))
    worst_case = cfg.EURA_SHOP_SERPAPI_TIMEOUT * attempts + backoff

    assert worst_case < cfg.EURA_SHOP_SEARCH_TIMEOUT, (
        f"worst case {worst_case:.1f}s exceeds the {cfg.EURA_SHOP_SEARCH_TIMEOUT}s cancel ceiling — "
        f"a slow query is killed mid-retry and the turn's results are lost silently"
    )


def test_the_timeout_still_clears_a_cold_query():
    """utils/config.py measures cold SerpAPI at >10s. A timeout under that guarantees the first
    attempt dies on every cold query, which is the failure the 5s cap originally caused."""
    assert cfg.EURA_SHOP_SERPAPI_TIMEOUT > 10


def test_the_hybrid_retriever_receives_the_timeout(monkeypatch):
    """The dropped-config bug itself: `factory.get_retriever` forwarded these only on the serpapi
    branch, so `EURA_SHOP_SERPAPI_TIMEOUT` was dead config on the engine prod actually runs."""
    from services.mart.retrieval import factory

    monkeypatch.setattr(cfg, "EURA_RETRIEVAL_ENGINE", "hybrid", raising=False)
    factory.reset_cache()
    r = factory.get_retriever(timeout=11.0, max_retries=1)

    assert r._timeout == 11.0
    assert r._max_retries == 1


def test_the_retriever_cache_does_not_leak_one_callers_settings(monkeypatch):
    """Caching on `engine` alone made the first caller's timeout everyone's — the feed and the
    voice path do not want the same ones."""
    from services.mart.retrieval import factory

    monkeypatch.setattr(cfg, "EURA_RETRIEVAL_ENGINE", "hybrid", raising=False)
    factory.reset_cache()

    assert factory.get_retriever(timeout=11.0, max_retries=1)._timeout == 11.0
    assert factory.get_retriever(timeout=30.0, max_retries=0)._timeout == 30.0


# --------------------------------------------------------------------------------------
# The peek window and the push flag are one decision, not two
# --------------------------------------------------------------------------------------


def _peek_default(*, push: str | None) -> float:
    """Re-evaluate config.py's peek default under a given EURA_SHOP_PUSH_ON_COMPLETE env."""
    import subprocess
    import sys

    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
    if push is not None:
        env["EURA_SHOP_PUSH_ON_COMPLETE"] = push
    out = subprocess.run(
        [sys.executable, "-c", "import utils.config as c; print(c.EURA_SHOP_INFLIGHT_AWAIT_SEC)"],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(Path(__file__).parent.parent),
    )
    assert out.returncode == 0, out.stderr
    return float(out.stdout.strip())


def test_peek_stays_wide_while_the_push_is_off():
    """THE HALF-ENABLED PAIR. Cutting the peek to 2s is only correct once the push is delivering
    cards on its own. Cut it with the push off and every query in the 2-8s band stops narrating
    inline, starts bridging, and — with nothing to deliver it — waits for the user's next
    utterance. That is the reported 33-second freeze, on MORE turns than before.

    Deriving one default from the other means a rollback of the push flag cannot leave the pair
    half-enabled, which is the entire job of a rollback flag."""
    assert _peek_default(push="off") == 8.0
    assert _peek_default(push="0") == 8.0


def test_peek_narrows_once_the_push_is_carrying_the_cards():
    """With delivery independent, the peek only has to catch WARM queries (sub-100ms per
    config.py's own measurement) — and a short hold is what lets the turn close so the phone
    returns to `listening` and the 6s progress beat has a window to fire into."""
    assert _peek_default(push="on") == 2.0
    assert _peek_default(push=None) == 2.0, "the shipped default has the push on"


def test_deferring_links_requires_the_push_that_resolves_them(monkeypatch):
    """THE OTHER HALF-ENABLED PAIR. `deliver_shop_result` is the only thing that resolves a
    deferred card. Roll EURA_SHOP_PUSH_ON_COMPLETE back on its own, leaving DEFER_LINKS on, and
    nobody resolves anything: the narration path pushes Google interstitial links forever and the
    `immersive_token` the deferral deliberately leaves on the card leaks with them.

    So `recommend_products` defers only when the resolver is actually going to run."""
    from services.mart.recommend import _should_defer_links

    monkeypatch.setattr(cfg, "EURA_SHOP_DEFER_LINKS", True)

    monkeypatch.setattr(cfg, "EURA_SHOP_PUSH_ON_COMPLETE", False)
    assert not _should_defer_links(), "nothing downstream would resolve them"

    monkeypatch.setattr(cfg, "EURA_SHOP_PUSH_ON_COMPLETE", True)
    assert _should_defer_links(), "the push resolves them; deferring is safe"


def test_links_resolve_inline_when_deferral_is_off(monkeypatch):
    from services.mart.recommend import _should_defer_links

    monkeypatch.setattr(cfg, "EURA_SHOP_PUSH_ON_COMPLETE", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_DEFER_LINKS", False)
    assert not _should_defer_links()
