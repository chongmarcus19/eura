"""The card strip resolves BEHIND the voice answer, never in front of it.

THE PROD FAILURE, 2026-09-05 (Railway, user 26f45699, "make me an old money outfit"). Three
attempts at one request:

    07:44:42  voice   handler blew its 10s timeout      -> canned line, never spoken
    07:45:33  text    handler 7.77s                     -> answer + 4 cards
    07:45:52  voice   handler 6.35s, first chunk 8.04s  -> cards on screen, audio chunks: 0

The 6.35s handler was 4.27s of coaching model and 2.03s of card lookups, and every one of those
2.03s sat in front of the first word Hume was given to speak. Hume drops a response it is still
waiting on when the user's final transcript lands, so the lookups were the difference between an
answer and dead air — on a turn whose cards arrived perfectly well.

The waiting was never necessary. The strip does not travel with her words; it is its own
`reference_card` frame on the sidecar socket, and the phone renders whatever arrives whenever it
arrives. So on voice the resolve moves behind the response.

Run:  cd backend && pytest tests/test_reference_card_deferral.py -q
"""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import utils.config as cfg
from controller.handlers.chat_handlers import ChatHandlersMixin
from controller.mira_controller import MiraController
from services.mart import reference_card as rc

ROW = {
    "title": "Camp Collar Shirt in Sea Salt",
    "brand": "Taylor Stitch",
    "image_url": "https://cdn.example.com/camp-collar.jpg",
    "product_url": "https://www.taylorstitch.com/products/camp-collar",
}


@pytest.fixture
def on(monkeypatch):
    """Flag on, index answering with one usable row per lookup."""
    monkeypatch.setattr(cfg, "EURA_VISUAL_CARDS_ENABLED", True, raising=False)
    monkeypatch.setattr(rc, "_spec_for", lambda phrase: object())
    monkeypatch.setattr("services.shopify.query.query_local_products", lambda spec, **kw: [ROW])


class _Probe(ChatHandlersMixin):
    """A handler with only what the card seam reads, plus the two fields deferral turns on."""

    def __init__(self, *, modality="text", deliver=None):
        self.modality = modality
        self._card_deliver = deliver
        self._deferred_card_input = None
        self.state = types.SimpleNamespace(shop_pending_offered=False, shop_pending_item=None, conversation_history=[])
        self._tier1_memory = {"known_facts": {"clothing_gender": "men"}}


class _Deliverer:
    """Stands in for the sidecar push injected by api/routes/hume._new_controller."""

    def __init__(self, ok=True):
        self.strips: list[list] = []
        self._ok = ok

    async def __call__(self, cards):
        self.strips.append(cards)
        return self._ok


# ---------------------------------------------------------------------------
# 1. The gate: who defers and who does not.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_text_still_resolves_inline(on):
    """The HTTP door carries the strip home in `data`. There is no second channel to defer to."""
    probe = _Probe(modality="text", deliver=_Deliverer())
    cards = await probe._maybe_reference_cards("A fitted tee and dark jeans.", "drinks tonight")
    assert len(cards) == 2
    assert probe._deferred_card_input is None


@pytest.mark.asyncio
async def test_voice_with_a_phone_defers_and_costs_the_answer_nothing(on):
    """The response path gets [] immediately; the marker carries the turn to the scheduler."""
    probe = _Probe(modality="voice", deliver=_Deliverer())
    cards = await probe._maybe_reference_cards("A fitted tee and dark jeans.", "drinks tonight")
    assert cards == []
    assert probe._deferred_card_input == {"user_input": "drinks tonight", "cards_win": False}


@pytest.mark.asyncio
async def test_voice_without_a_phone_still_resolves_inline(on):
    """The harness, the sims and evals/ all build a modality='voice' controller with no handset.

    Deferring there would push the strip at nobody and blank `data["reference_cards"]`, which is
    the only place their card assertions can read it from. No phone is not an error; it is the
    other door — the same posture shop_transport takes on a None sender.
    """
    probe = _Probe(modality="voice", deliver=None)
    cards = await probe._maybe_reference_cards("A fitted tee and dark jeans.", "drinks tonight")
    assert len(cards) == 2
    assert probe._deferred_card_input is None


@pytest.mark.asyncio
async def test_the_lookups_never_touch_the_response_path_on_voice(on, monkeypatch):
    """The point of the whole change: not one product query before the words go out."""

    def _explode(*a, **kw):
        raise AssertionError("resolved a card on the voice response path")

    monkeypatch.setattr("services.shopify.query.query_local_products", _explode)
    probe = _Probe(modality="voice", deliver=_Deliverer())
    assert await probe._maybe_reference_cards("A fitted tee and dark jeans.", "drinks tonight") == []


@pytest.mark.asyncio
async def test_the_deferred_run_resolves_for_real(on):
    """`deferred=True` is the scheduler calling back in, and it must NOT defer again."""
    probe = _Probe(modality="voice", deliver=_Deliverer())
    cards = await probe._maybe_reference_cards("A fitted tee and dark jeans.", "drinks", deferred=True)
    assert len(cards) == 2


# ---------------------------------------------------------------------------
# 2. The scheduler.
# ---------------------------------------------------------------------------


def _controller(monkeypatch, *, deliver=None, deferred_input=None):
    """A MiraController with __init__ skipped — only the fields the scheduler reads."""
    ctrl = MiraController.__new__(MiraController)
    ctrl.modality = "voice"
    ctrl._card_deliver = deliver
    ctrl._deferred_card_input = (
        deferred_input if isinstance(deferred_input, dict) or deferred_input is None else {"user_input": deferred_input}
    )
    ctrl._pending_bg_tasks = []
    ctrl.state = types.SimpleNamespace(
        session_id="sess-defer",
        shop_pending_offered=False,
        shop_pending_item=None,
        conversation_history=[],
    )
    ctrl._tier1_memory = {"known_facts": {"clothing_gender": "men"}}
    return ctrl


async def _settle(ctrl):
    """Let the scheduled task run to completion."""
    for task in list(ctrl._pending_bg_tasks):
        await task


@pytest.mark.asyncio
async def test_the_scheduled_strip_reaches_the_phone(on, monkeypatch):
    deliver = _Deliverer()
    ctrl = _controller(monkeypatch, deliver=deliver, deferred_input="drinks tonight")

    ctrl._schedule_reference_cards("A fitted tee and dark jeans.", [{"data": {}}])
    assert deliver.strips == [], "resolution must not happen synchronously"
    await _settle(ctrl)

    assert len(deliver.strips) == 1
    assert len(deliver.strips[0]) == 2


@pytest.mark.asyncio
async def test_the_strip_is_chosen_against_the_words_that_shipped(on, monkeypatch):
    """Resolving after the rewrite chain is what makes the F5 reconcile pass unnecessary here.

    The garment lives only in the model's raw output; the final response never names it, so a
    card for it would illustrate a sentence the user does not hear.
    """
    deliver = _Deliverer()
    ctrl = _controller(monkeypatch, deliver=deliver, deferred_input="drinks tonight")

    ctrl._schedule_reference_cards("You're good as you are.", [{"data": {}}])
    await _settle(ctrl)

    assert deliver.strips == []


@pytest.mark.asyncio
async def test_the_marker_is_consumed_once(on, monkeypatch):
    """A stale marker would card a later turn against an earlier turn's question."""
    ctrl = _controller(monkeypatch, deliver=_Deliverer(), deferred_input="drinks tonight")
    ctrl._schedule_reference_cards("A fitted tee.", [{"data": {}}])
    assert ctrl._deferred_card_input is None
    await _settle(ctrl)

    ctrl._schedule_reference_cards("A fitted tee.", [{"data": {}}])
    assert ctrl._pending_bg_tasks == [] or all(t.done() for t in ctrl._pending_bg_tasks)


@pytest.mark.asyncio
async def test_no_marker_schedules_nothing(on, monkeypatch):
    ctrl = _controller(monkeypatch, deliver=_Deliverer(), deferred_input=None)
    ctrl._schedule_reference_cards("A fitted tee and dark jeans.", [{"data": {}}])
    assert ctrl._pending_bg_tasks == []


@pytest.mark.asyncio
async def test_a_shop_turn_keeps_the_card_surface(on, monkeypatch):
    """hume.py expresses this as an `elif` on products; the deferred push bypasses that elif."""
    deliver = _Deliverer()
    ctrl = _controller(monkeypatch, deliver=deliver, deferred_input="find me a shirt")

    ctrl._schedule_reference_cards("The Oxford at $24.99.", [{"data": {"products": [{"id": 1}]}}])
    await _settle(ctrl)

    assert deliver.strips == []


@pytest.mark.asyncio
async def test_the_cards_win_ruling_survives_the_deferral(on, monkeypatch):
    """`cards_outrank_shop_offer()` is scoped to the handler call and is gone by the time the
    task runs. Without carrying it, an armed shop offer blanks the strip on exactly the
    "what goes with this?" turn it was ruled to survive (Marcus, 2026-09-02)."""
    from services.mart.reference_card import cards_outrank_shop_offer

    probe = _Probe(modality="voice", deliver=_Deliverer())
    with cards_outrank_shop_offer():
        await probe._maybe_reference_cards("Olive wide-leg trousers.", "what goes with this?")
    assert probe._deferred_card_input["cards_win"] is True

    deliver = _Deliverer()
    ctrl = _controller(monkeypatch, deliver=deliver, deferred_input=probe._deferred_card_input)
    ctrl.state.shop_pending_offered = True  # the gate that would otherwise blank the strip
    ctrl._schedule_reference_cards("Olive wide-leg trousers.", [{"data": {}}])
    await _settle(ctrl)

    assert len(deliver.strips) == 1, "the ruling was lost on the way to the background task"


@pytest.mark.asyncio
async def test_without_the_ruling_an_armed_shop_offer_still_blanks_the_strip(on, monkeypatch):
    deliver = _Deliverer()
    ctrl = _controller(monkeypatch, deliver=deliver, deferred_input="drinks tonight")
    ctrl.state.shop_pending_offered = True
    ctrl._schedule_reference_cards("A fitted tee.", [{"data": {}}])
    await _settle(ctrl)

    assert deliver.strips == []


@pytest.mark.asyncio
async def test_a_failing_push_cannot_raise_into_the_turn(on, monkeypatch):
    async def _boom(cards):
        raise RuntimeError("socket died")

    ctrl = _controller(monkeypatch, deliver=_boom, deferred_input="drinks tonight")
    ctrl._schedule_reference_cards("A fitted tee and dark jeans.", [{"data": {}}])
    await _settle(ctrl)  # must not raise


@pytest.mark.asyncio
async def test_the_task_is_held_so_the_gc_cannot_cancel_it(on, monkeypatch):
    """asyncio keeps only a weak ref to a bare create_task; every other task on this class is
    parked in _pending_bg_tasks for exactly this reason."""
    ctrl = _controller(monkeypatch, deliver=_Deliverer(), deferred_input="drinks tonight")
    ctrl._schedule_reference_cards("A fitted tee.", [{"data": {}}])
    assert len(ctrl._pending_bg_tasks) == 1
    assert isinstance(ctrl._pending_bg_tasks[0], asyncio.Task)
    await _settle(ctrl)


# ---------------------------------------------------------------------------
# 3. The wiring. Deferral is switched on by the seam being injected, so if the door
#    forgets to inject it, every prod voice turn silently goes back to blocking.
# ---------------------------------------------------------------------------


def test_the_voice_door_injects_the_card_seam(monkeypatch):
    from api.routes import hume

    monkeypatch.setattr(MiraController, "init_fsm", lambda self: None, raising=False)
    controller = hume._new_controller("test-wiring-user", session_id="sess-wiring")

    assert controller.modality == "voice"
    assert callable(controller._card_deliver), "no seam means no deferral: prod voice blocks again"
    assert controller._deferred_card_input is None


@pytest.mark.asyncio
async def test_the_injected_seam_pushes_a_reference_card_frame(monkeypatch):
    """It must go through `push_reference_cards` — one wire format, one whitelist, one cap."""
    from api.routes import hume

    sent: list[dict] = []

    class _Live:
        async def send(self, frame):
            sent.append(frame)
            return True

    monkeypatch.setattr(hume.sessions, "live_for_user", lambda uid: _Live())
    monkeypatch.setattr(MiraController, "init_fsm", lambda self: None, raising=False)
    controller = hume._new_controller("test-wiring-user", session_id="sess-wiring")

    ok = await controller._card_deliver([{"item_name": "knit polo", "image_url": "https://a/1.jpg"}])

    assert ok is True
    assert sent and sent[0]["type"] == "reference_card"
    assert sent[0]["cards"][0]["item_name"] == "knit polo"
