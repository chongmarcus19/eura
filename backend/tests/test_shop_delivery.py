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
async def test_cards_are_revealed_already_resolved_when_the_resolve_beat_them(monkeypatch):
    """THE COMMON CASE, and the point of the whole redesign. Resolution starts in the
    done-callback and runs concurrently; by the time the reveal happens it is finished, so the
    cards go out pointing at the retailer in ONE frame. No update, no second strip, no wait."""
    import asyncio

    done_resolve = asyncio.get_running_loop().create_future()
    done_resolve.set_result(None)

    pending = _pending([{"title": "x", "product_url": "https://real-retailer.com/p/1"}])
    pending["resolve_task"] = asyncio.ensure_future(done_resolve)

    phone = _Phone()
    await deliver_shop_result(phone, pending)

    assert phone.types() == ["shop_products", "shop_done"], "one push, already correct"
    assert phone.frames[0]["products"][0]["product_url"] == "https://real-retailer.com/p/1"


@pytest.mark.asyncio
async def test_a_slow_resolve_reveals_now_and_patches_after(monkeypatch):
    """THE DEADLINE PATH. A resolver that misses its window must not hold the cards. They go out
    with the Google link and the resolved URLs follow on a DISTINCT frame type, which is what
    tells the phone to amend the strip rather than append a second one."""
    import asyncio

    monkeypatch.setattr(cfg, "EURA_SHOP_RESOLVE_DEADLINE_SEC", 0.05)
    products = [{"title": "x", "product_url": "https://google/redirect"}]

    async def _slow():
        await asyncio.sleep(0.2)
        products[0]["product_url"] = "https://real-retailer.com/p/1"

    pending = _pending(products)
    pending["resolve_task"] = asyncio.create_task(_slow())

    phone = _Phone()
    await deliver_shop_result(phone, pending)

    assert phone.types() == ["shop_products", "shop_products_update", "shop_done"]
    assert phone.frames[0]["products"][0]["product_url"] == "https://real-retailer.com/p/1", (
        "same list object, patched in place — the update frame carries the resolved URL"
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


def test_the_whole_shop_retrieval_leg_fits_under_the_cancel_ceiling():
    """The SerpAPI arithmetic above leaves out what runs BEFORE and AROUND the read on the hybrid
    engine prod runs: the Catalog call (its client default is 30s — longer than the ceiling alone)
    and the connect budget `search_service` now splits from the read. Worst case, every attempt:
    Catalog timeout + (connect + read) per SerpAPI attempt + backoff."""
    from services.mart import search_service

    attempts = cfg.EURA_SHOP_SERPAPI_MAX_RETRIES + 1
    backoff = sum(0.6 * (i + 1) for i in range(cfg.EURA_SHOP_SERPAPI_MAX_RETRIES))
    connect = min(cfg.EURA_SHOP_SERPAPI_TIMEOUT, search_service._CONNECT_TIMEOUT_S)
    worst_case = cfg.EURA_SHOP_CATALOG_TIMEOUT + (connect + cfg.EURA_SHOP_SERPAPI_TIMEOUT) * attempts + backoff

    assert worst_case < cfg.EURA_SHOP_SEARCH_TIMEOUT, (
        f"catalog + serpapi worst case {worst_case:.2f}s exceeds the {cfg.EURA_SHOP_SEARCH_TIMEOUT}s ceiling"
    )


def test_only_the_budgeted_shop_path_shortens_the_catalog_timeout():
    """The shop path passes a timeout and gets the short Catalog leash; the feed passes none and keeps
    the client default, because a feed build is off the request path and a slow Catalog there is fine."""
    from services.mart.retrieval.catalog_retriever import CatalogRetriever

    assert CatalogRetriever(timeout=cfg.EURA_SHOP_SERPAPI_TIMEOUT).client._timeout == cfg.EURA_SHOP_CATALOG_TIMEOUT
    assert CatalogRetriever().client._timeout == 30.0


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


def test_deferral_no_longer_depends_on_the_delivery_flag(monkeypatch):
    """The done-callback now starts the resolve unconditionally (concurrently with the coaching
    LLM), and the reveal awaits it under a deadline. An earlier version coupled deferral to
    EURA_SHOP_PUSH_ON_COMPLETE because the pusher was the only thing that resolved; that is no
    longer where resolution lives, so the coupling would now force needless inline work."""
    from services.mart.recommend import _should_defer_links

    monkeypatch.setattr(cfg, "EURA_SHOP_DEFER_LINKS", True)
    for push in (True, False):
        monkeypatch.setattr(cfg, "EURA_SHOP_PUSH_ON_COMPLETE", push)
        assert _should_defer_links(), "the resolve runs from the done-callback either way"

    monkeypatch.setattr(cfg, "EURA_SHOP_DEFER_LINKS", False)
    assert not _should_defer_links()


class _FakeTask:
    def __init__(self, done=True, cancelled=False):
        self._done, self._cancelled = done, cancelled

    def done(self):
        return self._done

    def cancelled(self):
        return self._cancelled

    def __await__(self):
        async def _n():
            return None

        return _n().__await__()


@pytest.mark.asyncio
async def test_resolution_already_finished_is_not_waited_on():
    """The common case: the coaching LLM's ~4.5s covers the ~1.2s resolve, so by reveal time the
    task is done and the await costs nothing."""
    from controller.eura_controller import EuraController

    assert await EuraController.await_shop_resolution({"resolve_task": _FakeTask(done=True)}, 3.0) is True


@pytest.mark.asyncio
async def test_a_slow_resolver_never_holds_the_turn():
    """THE DEADLINE. A resolve that outlives its window must not hold her response — the caller
    reveals with Google links and patches after. Cards late is the bug we fixed; cards ugly for a
    moment is not."""
    import asyncio

    from controller.eura_controller import EuraController

    slow = asyncio.create_task(asyncio.sleep(5))
    try:
        assert await EuraController.await_shop_resolution({"resolve_task": slow}, 0.05) is False
        assert not slow.cancelled(), "non-cancelling: the patch still needs it to finish"
    finally:
        slow.cancel()


@pytest.mark.asyncio
async def test_no_resolve_task_is_not_an_error():
    """Catalog rows carry no immersive token, so nothing was scheduled — reveal immediately."""
    from controller.eura_controller import EuraController

    assert await EuraController.await_shop_resolution({}, 3.0) is False
    assert await EuraController.await_shop_resolution(None, 3.0) is False


# --------------------------------------------------------------------------------------
# She says what she found, not that a UI event happened
# --------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_delivery_beat_is_her_narration_not_a_ui_announcement():
    """ "Alright — few up on screen" announces a UI event. A stylist names the pieces and says
    which one she would pick — which is exactly what she does when the search is fast enough to
    narrate inline. This makes the bridge path sound the same."""
    phone = _Phone()
    her_words = "Two that stand out — the Textured Stretch Chino at $60, or the Straight-Fit in navy at $80."

    await deliver_shop_result(phone, _pending([{"title": "Chino", "brand": "Zara"}]), beat=her_words)

    done = [f for f in phone.frames if f["type"] == "shop_done"][0]
    assert done["beat"] == her_words
    assert "up on screen" not in done["beat"], "the placeholder must not survive when she has words"


@pytest.mark.asyncio
async def test_a_failed_narration_still_says_something():
    """The canned line is the FALLBACK, not the default. Narration that throws returns "" and the
    cards must still land with an announcement — a plain sentence beats silence."""
    phone = _Phone()

    await deliver_shop_result(phone, _pending([{"title": "Chino"}, {"title": "Trouser"}]), beat="")

    done = [f for f in phone.frames if f["type"] == "shop_done"][0]
    assert done["beat"] == "Alright — few up on screen."


@pytest.mark.asyncio
async def test_narrating_on_delivery_stops_the_next_turn_repeating_it(monkeypatch):
    """She spoke these products through sendAssistantInput when the cards landed. If the slot
    survives, `_narrate_pending_shop` says the same thing again on the user's next utterance."""
    from controller.eura_controller import EuraController

    c = EuraController.__new__(EuraController)
    c._pending_shop = {"query": "zara shirts", "products": [{"title": "x"}], "narrated": True, "fired_at": 0.0}

    assert await c._narrate_pending_shop("anything", "general_chat") is None
    assert c._pending_shop is None, "slot consumed — nothing left to re-narrate"


# --------------------------------------------------------------------------------------
# Hume rejects a long assistant_input (W0108)
# --------------------------------------------------------------------------------------


def test_speech_is_clipped_to_humes_ceiling_on_a_sentence_boundary():
    """PROD 2026-09-01, error W0108: "Long AssistantInput message detected (350 > 256 characters).
    Long assistant messages without associated assistant audio input can cause voice
    hallucinations." Her narration is written for the CLM path, where length is free; spoken
    through sendAssistantInput it has to fit."""
    from controller.shop_transport import ASSISTANT_INPUT_LIMIT, clip_for_speech

    real = (
        "Two that stand out — the Textured Stretch Chino at $60 if you want something with a "
        "little character, or the Straight-Fit with tabs in dark navy at $80 if you want something "
        "cleaner and more versatile. Both are worth testing as a proof-of-concept before "
        "committing to a better pair. Which direction — casual or something you could dress up?"
    )
    out = clip_for_speech(real)

    assert len(out) <= ASSISTANT_INPUT_LIMIT
    assert out.endswith("."), "whole sentences — a human is about to say this out loud"
    assert "$60" in out and "$80" in out, "both picks survive; the trailing question is what goes"


def test_short_copy_is_left_exactly_alone():
    from controller.shop_transport import clip_for_speech

    assert clip_for_speech("Alright — few up on screen.") == "Alright — few up on screen."


def test_one_enormous_sentence_still_produces_a_sendable_frame():
    """Should not happen, but a rejected frame is silence — cut at a word boundary rather than
    hand Hume something it will refuse."""
    from controller.shop_transport import ASSISTANT_INPUT_LIMIT, clip_for_speech

    out = clip_for_speech("word " * 200)
    assert 0 < len(out) <= ASSISTANT_INPUT_LIMIT
    assert not out.endswith("wor"), "cut on a word boundary, not mid-word"


@pytest.mark.asyncio
async def test_the_delivered_beat_never_exceeds_the_ceiling():
    """Clipped at the boundary, not at the producer, so every path that reaches
    sendAssistantInput is covered — narration, the canned fallback, and anything added later."""
    from controller.shop_transport import ASSISTANT_INPUT_LIMIT

    phone = _Phone()
    await deliver_shop_result(phone, _pending([{"title": "x"}]), beat="A sentence. " * 40)

    done = [f for f in phone.frames if f["type"] == "shop_done"][0]
    assert 0 < len(done["beat"]) <= ASSISTANT_INPUT_LIMIT
