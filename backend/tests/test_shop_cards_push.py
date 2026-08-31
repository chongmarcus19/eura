"""A shop turn's products reach the phone.

The expensive half of conversational commerce was already built and already paid for — a shop turn
runs a live SerpAPI + LLM search and returns full product dicts in `data.products`. Nothing carried
them to the phone: the CLM path asked the controller for a bare string, so `data` was discarded one
layer BELOW api/routes/hume.py, and no sidecar message type existed to carry it if it hadn't been.

These tests pin the wire between the two, and the three properties that make it safe to ship:

  1. WIRING — a turn whose result carries products sends a `shop_products` message on the live
     session. Delete the push at the call site and this fails; that is the point of it.
  2. The push happens BEFORE her words start streaming. TTS lags the wire, so the cards must be on
     screen as she starts naming them — the same reason the camera invoke goes first.
  3. It degrades to NO MESSAGE, never an empty one — a coaching turn, an empty search, and
     EURA_SHOP_ENABLED being off all leave the phone with nothing to render.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.routes import hume
from api.routes.hume import Session, push_shop_products


# ---------------------------------------------------------------------------
# Fakes — enough of a phone, a session and a controller to drive the real generator.
# ---------------------------------------------------------------------------


class FakeWebSocket:
    """Records what the phone would have received, in order."""

    def __init__(self):
        self.sent: list[dict] = []

    async def send_json(self, message: dict) -> None:
        self.sent.append(message)


class FakeController:
    """The surface `generate_live_response` touches on a controller."""

    def __init__(self, result):
        self._result = result
        self.state = SimpleNamespace(
            session_id="sess-shop-cards",
            get_fresh_cv_context=lambda: None,
        )
        self.calls: list[dict] = []

    async def process_user_request(self, user_input, **kwargs):
        self.calls.append({"user_input": user_input, **kwargs})
        return self._result


@pytest.fixture
def wired(monkeypatch):
    """A connected user whose next turn returns whatever the test hands it.

    Yields (set_result, websocket, controller). Everything the coaching path does BESIDE the
    product push — ambient context, the camera invoke — is stubbed out: this file is about the one
    wire, and those two both reach the network/DB.
    """
    user_id = "test-shop-cards-user"
    ws = FakeWebSocket()
    session = Session(session_id="sidecar-1", websocket=ws, user_id=user_id)

    holder: dict = {}

    def set_result(result):
        controller = FakeController(result)
        holder["controller"] = controller
        hume._controllers[user_id] = controller
        return controller

    monkeypatch.setitem(hume.sessions._sessions, "sidecar-1", session)

    async def _no_ambient(*args, **kwargs):
        return None

    async def _no_camera(*args, **kwargs):
        return None

    monkeypatch.setattr(hume, "refresh_ambient_if_stale", _no_ambient)
    monkeypatch.setattr(hume, "settle_camera_invoke", _no_camera)

    yield set_result, ws, holder

    hume._controllers.pop(user_id, None)


async def _drain(gen) -> list[str]:
    return [chunk async for chunk in gen]


def _spoken(chunks: list[str]) -> str:
    """Reassemble what Hume would speak. The CLM streams one SSE frame per word, so the sentence
    only exists once the deltas are stitched back together."""
    text = ""
    for chunk in chunks:
        payload = chunk.removeprefix("data: ").strip()
        if payload == "[DONE]":
            continue
        text += json.loads(payload)["choices"][0]["delta"].get("content", "")
    return text


# ---------------------------------------------------------------------------
# 1. The wiring itself. Remove the push at the hume.py call site and this test fails.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_shop_turn_pushes_products_to_the_phone(wired):
    set_result, ws, _ = wired
    set_result(
        {
            "response": "The Taylor Stitch one is the pick here.",
            "data": {
                "products": [
                    {
                        "title": "Long Haul Jacket",
                        "brand": "Taylor Stitch",
                        "price": "$298",
                        "source": "taylorstitch.com",
                        "source_type": "",
                        "image_url": "https://img.example/1.jpg",
                        "product_url": "https://taylorstitch.com/long-haul",
                    }
                ],
                "query": "field jacket",
            },
        }
    )

    await _drain(hume.generate_live_response([{"role": "user", "content": "find me a field jacket"}], "sidecar-1"))

    pushes = [m for m in ws.sent if m.get("type") == "shop_products"]
    assert len(pushes) == 1, f"expected one shop_products push, phone received: {ws.sent}"
    assert pushes[0]["products"][0]["brand"] == "Taylor Stitch"
    assert pushes[0]["products"][0]["product_url"] == "https://taylorstitch.com/long-haul"


@pytest.mark.asyncio
async def test_controller_is_asked_for_the_full_result(wired):
    """The regression that started this: without return_full_result the controller hands back a
    bare string and the search we paid for is thrown away before this file ever sees it."""
    set_result, _, holder = wired
    set_result({"response": "sure", "data": None})

    await _drain(hume.generate_live_response([{"role": "user", "content": "hey"}], "sidecar-1"))

    assert holder["controller"].calls[0]["return_full_result"] is True


# ---------------------------------------------------------------------------
# 2. Before the words. Never after, never blocking them.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cards_are_pushed_before_the_first_word_streams(wired):
    set_result, ws, _ = wired
    set_result(
        {
            "response": "Start with the Wythe overshirt.",
            "data": {"products": [{"title": "Overshirt", "brand": "Wythe", "price": "$188"}]},
        }
    )

    gen = hume.generate_live_response([{"role": "user", "content": "find me an overshirt"}], "sidecar-1")
    # Pull exactly ONE chunk — the generator has now run only as far as the first word it speaks.
    first_chunk = await gen.__anext__()
    assert "Start" in first_chunk

    assert [m["type"] for m in ws.sent] == ["shop_products"], (
        "the cards must already be on the wire when her first word is — TTS lags the socket, so a "
        "push after the stream lands the cards after she has stopped talking"
    )
    await _drain(gen)


@pytest.mark.asyncio
async def test_a_failing_push_never_costs_her_the_turn(wired):
    """Fire-and-forget in the sense CLAUDE.md means it: a card must not be able to take the voice
    path down with it."""
    set_result, ws, _ = wired
    set_result(
        {
            "response": "Try the Wythe one.",
            "data": {"products": [{"title": "Overshirt", "brand": "Wythe"}]},
        }
    )

    async def _explode(message):
        raise RuntimeError("socket died mid-push")

    ws.send_json = _explode

    chunks = await _drain(hume.generate_live_response([{"role": "user", "content": "find an overshirt"}], "sidecar-1"))

    assert _spoken(chunks) == "Try the Wythe one."
    assert chunks[-1] == "data: [DONE]\n\n"


# ---------------------------------------------------------------------------
# 3. No products -> no message at all. Not an empty one.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "data,case",
    [
        (None, "a plain coaching turn"),
        ({"products": []}, "a search that came back empty"),
    ],
)
@pytest.mark.asyncio
async def test_no_products_means_no_message(wired, data, case):
    """EURA_SHOP_ENABLED defaults OFF, and with it off the handler deflects with data=None — the
    first case here. The phone must receive NOTHING, so it renders no container rather than an
    empty strip or a spinner with nothing coming."""
    set_result, ws, _ = wired
    set_result({"response": "Tell me more about the fit you want.", "data": data})

    await _drain(hume.generate_live_response([{"role": "user", "content": "i need a jacket"}], "sidecar-1"))

    assert ws.sent == [], f"{case} put something on the wire: {ws.sent}"


@pytest.mark.asyncio
async def test_a_pending_search_signals_without_sending_cards(wired, monkeypatch):
    """THE BRIDGE TURN NOW SPEAKS TWICE, so it has to say so on the wire.

    This case used to be part of the parametrize above, asserting the pending turn put NOTHING on
    the wire — correct when the phone had nothing to do with the information. It does now: a cold
    SerpAPI query is 7-9s, and after the bridge line ("Let me pull a few options. One sec.") she
    was silent until the results arrived, which reads as a freeze. The phone speaks one progress
    beat, and it needs to be told the search is still running to start it.

    Still NO cards, which is the part the original test was protecting.
    """
    import utils.config as cfg

    # Gated on the DELIVERY flag, deliberately: only `deliver_shop_result` sends the `shop_done`
    # that stops the beat, so announcing "pending" with delivery off latches the flag forever.
    monkeypatch.setattr(cfg, "EURA_SHOP_PUSH_ON_COMPLETE", True)
    set_result, ws, _ = wired
    set_result({"response": "Let me pull a few options. One sec.", "data": {"shop_pending": True, "query": "boots"}})

    await _drain(hume.generate_live_response([{"role": "user", "content": "i need boots"}], "sidecar-1"))

    assert [m["type"] for m in ws.sent] == ["shop_pending"], f"{ws.sent}"
    assert ws.sent[0]["query"] == "boots"
    assert ws.sent[0]["beat"], "the phone speaks HER authored copy, not a string it invented"


@pytest.mark.asyncio
async def test_no_pending_signal_when_delivery_is_off(wired, monkeypatch):
    """THE STUCK FLAG. The phone starts a spoken beat on `shop_pending` and stops it on
    `shop_done` — and only `deliver_shop_result` sends that, behind EURA_SHOP_PUSH_ON_COMPLETE.
    Signalling pending while its terminator is switched off is the exact failure the terminal
    frame was built to prevent, so the two are gated together."""
    import utils.config as cfg

    monkeypatch.setattr(cfg, "EURA_SHOP_PUSH_ON_COMPLETE", False)
    set_result, ws, _ = wired
    set_result({"response": "One sec.", "data": {"shop_pending": True, "query": "boots"}})

    await _drain(hume.generate_live_response([{"role": "user", "content": "i need boots"}], "sidecar-1"))
    assert ws.sent == [], f"a beat with nothing to stop it: {ws.sent}"


@pytest.mark.asyncio
async def test_a_bare_string_result_is_still_survivable(wired):
    """Belt and braces on the isinstance branch — if the controller ever hands back a string again,
    she still speaks and nothing tries to read `data` off it."""
    set_result, ws, _ = wired
    set_result("Just a string, no data.")

    chunks = await _drain(hume.generate_live_response([{"role": "user", "content": "hey"}], "sidecar-1"))

    assert _spoken(chunks) == "Just a string, no data."
    assert ws.sent == []


# ---------------------------------------------------------------------------
# The payload itself.
# ---------------------------------------------------------------------------


def _session_with_recorder():
    ws = FakeWebSocket()
    return Session(session_id="s", websocket=ws, user_id="u"), ws


@pytest.mark.asyncio
async def test_payload_is_whitelisted_not_passed_through():
    """The engine's dicts carry its own business. The phone should only ever see fields somebody
    promised it — a card that starts depending on `immersive_token` is a card that breaks when the
    engine renames it."""
    session, ws = _session_with_recorder()
    await push_shop_products(
        session,
        [
            {
                "title": "Chore Coat",
                "brand": "Corridor",
                "price": "$225",
                "source": "Grailed",
                "source_type": "resale",
                "image_url": "https://img/1.jpg",
                "product_url": "https://grailed.com/1",
                "immersive_token": "leak-me",
                "category": "outerwear",
            }
        ],
    )

    card = ws.sent[0]["products"][0]
    assert set(card) == {"title", "brand", "price", "source", "source_type", "image_url", "product_url"}
    assert card["source_type"] == "resale"


@pytest.mark.asyncio
async def test_missing_fields_become_empty_strings_not_nulls():
    """A resale listing with no brand is normal. The card renders around a blank, but only if it
    gets a string — `None` would print as "null" under a naive template."""
    session, ws = _session_with_recorder()
    await push_shop_products(session, [{"title": "Vintage Harrington", "brand": None, "price": None}])

    card = ws.sent[0]["products"][0]
    assert card["brand"] == "" and card["price"] == "" and card["image_url"] == ""


@pytest.mark.asyncio
async def test_the_wire_is_capped_at_the_engines_own_top_n():
    """She narrates 2-3 and the engine returns 5. A shop turn must never become a scroll."""
    session, ws = _session_with_recorder()
    await push_shop_products(session, [{"title": f"item {i}", "brand": "B"} for i in range(20)])

    assert len(ws.sent[0]["products"]) == hume._MAX_SHOP_CARDS


@pytest.mark.asyncio
async def test_nameless_rows_are_dropped_and_an_all_nameless_list_sends_nothing():
    """One fewer card beats one blank card."""
    session, ws = _session_with_recorder()
    await push_shop_products(session, [{"title": "Real one", "brand": "B"}, {"price": "$10"}, "not a dict"])
    assert len(ws.sent[0]["products"]) == 1

    session2, ws2 = _session_with_recorder()
    assert await push_shop_products(session2, [{"price": "$10"}]) is False
    assert ws2.sent == []


@pytest.mark.asyncio
async def test_empty_and_none_send_nothing():
    session, ws = _session_with_recorder()
    assert await push_shop_products(session, []) is False
    assert await push_shop_products(session, None) is False
    assert ws.sent == []


@pytest.mark.asyncio
async def test_no_phone_attached_is_a_normal_answer_not_a_crash():
    """`live_for_user` returns None whenever the sidecar isn't up — voice can be live with no data
    channel. That is the common case, not an error, so it must not raise into the voice path."""
    assert await push_shop_products(None, [{"title": "x", "brand": "y"}]) is False


@pytest.mark.asyncio
async def test_a_malformed_products_value_cannot_reach_the_socket():
    """`data.products` comes from a handler dict, not a schema. Anything that isn't a list is a
    bug upstream — refuse it here rather than letting a slice throw mid-turn."""
    session, ws = _session_with_recorder()
    assert await push_shop_products(session, {"title": "not a list"}) is False
    assert await push_shop_products(session, "nope") is False
    assert ws.sent == []


@pytest.mark.asyncio
async def test_a_socketless_session_reports_the_push_did_not_land():
    """`Session.send` returns False when there is no websocket. Honour it rather than logging a
    push that never left — a green log for a message on the floor is how camera_invoke shipped
    broken."""
    assert await push_shop_products(Session(session_id="s", user_id="u"), [{"title": "x", "brand": "y"}]) is False
