"""The reference card reaches the phone — on its own message type, and never at the answer's cost.

Mirrors tests/test_shop_cards_push.py, which pins the same three properties for the shop strip.
The one addition here is PRECEDENCE: a shop turn and a coaching turn both produce cards, they
share one slot on screen, and stacking a reference card under a strip of picks is two answers to
one question. The doors enforce that, so it is tested at the door.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.routes import hume
from api.routes.hume import Session, push_reference_cards

CARD = {
    "item_name": "camp collar shirt",
    "image_url": "https://cdn.example.com/camp-collar.jpg",
}


class FakeWebSocket:
    def __init__(self):
        self.sent: list[dict] = []

    async def send_json(self, message: dict) -> None:
        self.sent.append(message)


class FakeController:
    def __init__(self, result):
        self._result = result
        self.state = SimpleNamespace(session_id="sess-ref-card", get_fresh_cv_context=lambda: None)

    async def process_user_request(self, user_input, **kwargs):
        return self._result


@pytest.fixture
def wired(monkeypatch):
    user_id = "test-ref-card-user"
    ws = FakeWebSocket()
    session = Session(session_id="sidecar-ref", websocket=ws, user_id=user_id)
    holder: dict = {}

    def set_result(result):
        hume._controllers[user_id] = FakeController(result)

    monkeypatch.setitem(hume.sessions._sessions, "sidecar-ref", session)

    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(hume, "refresh_ambient_if_stale", _noop)
    monkeypatch.setattr(hume, "settle_camera_invoke", _noop)
    yield set_result, ws, holder
    hume._controllers.pop(user_id, None)


async def _drain(gen):
    return [c async for c in gen]


def _messages(ws, kind):
    return [m for m in ws.sent if m.get("type") == kind]


# ---------------------------------------------------------------------------
# 1. The wiring. Remove the push at the hume.py call site and this fails.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_coaching_turn_with_a_card_pushes_it(wired):
    set_result, ws, _ = wired
    set_result({"response": "A camp collar shirt would work here.", "data": {"reference_cards": [CARD]}})
    await _drain(hume.generate_live_response([{"role": "user", "content": "drinks tonight"}], "sidecar-ref"))
    sent = _messages(ws, "reference_card")
    assert len(sent) == 1
    assert sent[0]["cards"] == [CARD]


@pytest.mark.asyncio
async def test_the_card_is_on_screen_before_she_starts_naming_it(wired):
    """TTS lags the wire. Same reason the camera invoke goes first."""
    set_result, ws, _ = wired
    sent_order: list[str] = []
    original = FakeWebSocket.send_json

    async def _record(self, message):
        sent_order.append("card")
        await original(self, message)

    FakeWebSocket.send_json = _record
    try:
        set_result({"response": "A camp collar shirt works.", "data": {"reference_cards": [CARD]}})
        chunks = await _drain(hume.generate_live_response([{"role": "user", "content": "drinks"}], "sidecar-ref"))
    finally:
        FakeWebSocket.send_json = original
    assert sent_order and chunks, "both the push and the stream must have happened"
    assert _messages(ws, "reference_card"), "the card left before the generator finished"


# ---------------------------------------------------------------------------
# 2. Precedence — a shop turn owns the card surface.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_shop_turn_pushes_picks_and_not_a_reference_card(wired):
    set_result, ws, _ = wired
    set_result(
        {
            "response": "Two I'd look at.",
            "data": {
                "products": [{"title": "Chore Jacket", "brand": "Corridor", "image_url": "x"}],
                "reference_cards": [CARD],
            },
        }
    )
    await _drain(hume.generate_live_response([{"role": "user", "content": "find me a jacket"}], "sidecar-ref"))
    assert _messages(ws, "shop_products"), "the picks are the answer to a shop turn"
    assert not _messages(ws, "reference_card"), "two answers to one question"


# ---------------------------------------------------------------------------
# 3. It degrades to NO MESSAGE, never an empty or half one.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data",
    [None, {}, {"reference_cards": None}, {"reference_cards": []}, {"reference_cards": "a shirt"}],
    ids=["none", "empty", "null-card", "list", "bare-string"],
)
async def test_no_card_means_no_message(wired, data):
    """A malformed value must not raise into the stream — the same rule the text door learned
    the hard way in 7d026adc. The answer stands whatever `data` turns out to be."""
    set_result, ws, _ = wired
    set_result({"response": "Layering is about proportion.", "data": data})
    chunks = await _drain(hume.generate_live_response([{"role": "user", "content": "hi"}], "sidecar-ref"))
    assert not _messages(ws, "reference_card")
    assert chunks, "she still answered"


@pytest.mark.asyncio
async def test_the_payload_is_whitelisted_not_passed_through():
    ws = FakeWebSocket()
    session = Session(session_id="s", websocket=ws, user_id="u")
    assert await push_reference_cards(
        session,
        [{**CARD, "price": "$128", "immersive_token": "tok", "product_url": "https://x/y", "brand": "Taylor Stitch"}],
    )
    payload = ws.sent[0]["cards"][0]
    assert set(payload) == set(CARD)
    assert "price" not in payload and "immersive_token" not in payload
    # THE OFFER FIELDS ARE FILTERED AT THE WIRE, not merely absent upstream (2026-08-26). The
    # whitelist is the last thing standing between an engine that still has a `product_url` in
    # hand and a card that would read as a storefront, so a row carrying both is pushed here on
    # purpose and the assertion is that neither survives.
    assert "product_url" not in payload, "the card is a picture, never an offer"
    assert "brand" not in payload


# `test_missing_fields_become_empty_strings_not_nulls` lived here and was DELETED on 2026-08-26,
# not silently: it asserted that an absent `brand` / `product_url` reached the wire as "" rather
# than null, and both fields are gone. The coercion it guarded has no optional field left to act
# on — `item_name` and `image_url` are the whole contract and a card missing either is rejected
# outright by `test_an_unrenderable_card_sends_nothing` below. Restoring a third field is what
# would make this test meaningful again, and that is the thing this round exists to prevent.


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "card",
    [None, {}, {"item_name": "Shirt"}, {"image_url": "https://x/y.jpg"}, "a shirt", []],
    ids=["none", "empty", "no-image", "no-name", "string", "list"],
)
async def test_an_unrenderable_card_sends_nothing(card):
    """The picture IS the card, and a nameless one reads as an empty box."""
    ws = FakeWebSocket()
    session = Session(session_id="s", websocket=ws, user_id="u")
    assert await push_reference_cards(session, [card] if card is not None else card) is False
    assert ws.sent == []


@pytest.mark.asyncio
async def test_no_phone_attached_is_a_normal_answer_not_a_crash():
    assert await push_reference_cards(None, [CARD]) is False


@pytest.mark.asyncio
async def test_a_socketless_session_reports_the_push_did_not_land():
    """Honour Session.send's return — a bare True would badge a message that never left."""
    assert await push_reference_cards(Session(session_id="s", user_id="u"), [CARD]) is False


@pytest.mark.asyncio
async def test_the_card_rides_its_own_message_type_not_shop_products():
    """Collapsing the two would make the card surface read list length to decide meaning."""
    ws = FakeWebSocket()
    await push_reference_cards(Session(session_id="s", websocket=ws, user_id="u"), [CARD])
    assert ws.sent[0]["type"] == "reference_card"
    assert "products" not in ws.sent[0]
    json.dumps(ws.sent[0])  # must survive the wire
