from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from api.routes.hume import Session, push_look_board
from controller.handlers.outfit_creation_handlers import OutfitCreationHandlersMixin
from controller.mira_controller import MiraController
from controller.session_state import SessionState
from services.look_board import owned_slots_from_items, promote


def _cards():
    return [
        {"item_name": "navy unstructured blazer", "image_url": "https://img/blazer.jpg"},
        {"item_name": "white oxford shirt", "image_url": "https://img/shirt.jpg"},
        {"item_name": "charcoal trousers", "image_url": "https://img/trousers.jpg"},
        {"item_name": "black leather loafers", "image_url": "https://img/loafers.jpg"},
    ]


def _marker(**overrides):
    return {
        "turn_id": "t1",
        "title": "Dinner",
        "presentation_scope": "men",
        "presentation_source": "launch_default",
        **overrides,
    }


def test_three_distinct_slots_promote_to_one_board():
    board = promote(_cards(), "", _marker())
    assert board is not None
    assert [slot["slot"] for slot in board["slots"]] == ["outerwear", "top", "bottom", "feet"]


def test_three_cards_across_two_slots_do_not_promote():
    cards = [
        {"item_name": "white tee", "image_url": "1"},
        {"item_name": "blue oxford shirt", "image_url": "2"},
        {"item_name": "black jeans", "image_url": "3"},
    ]
    assert promote(cards, "", _marker()) is None


def test_accessory_never_turns_a_two_piece_formula_into_a_board():
    cards = [
        {"item_name": "white tee", "image_url": "1"},
        {"item_name": "black jeans", "image_url": "2"},
        {"item_name": "silver watch", "image_url": "3"},
    ]
    assert promote(cards, "", _marker()) is None


def test_board_does_not_omit_explicitly_recommended_outerwear():
    core_cards = [
        {"item_name": "white oxford shirt", "image_url": "1"},
        {"item_name": "navy trousers", "image_url": "2"},
        {"item_name": "brown loafers", "image_url": "3"},
    ]
    response = "Wear a camel blazer over a white oxford, navy trousers, and brown loafers."
    assert promote(core_cards, response, _marker()) is None
    board = promote([{"item_name": "camel blazer", "image_url": "0"}, *core_cards], response, _marker())
    assert board is not None
    assert board["slots"][0]["slot"] == "outerwear"


def test_missing_presentation_scope_does_not_promote():
    assert promote(_cards(), "", {"turn_id": "t1", "title": "Dinner"}) is None


def test_owned_text_slot_contributes_without_stock_substitution():
    owned = [
        {
            "name": "white oxford shirt",
            "category": "shirt",
            "source": "seen",
            "confidence": 0.92,
            "lifecycle_state": "ACTIVE",
            "image_url": "",
            "display_image_url": "",
        }
    ]
    slots = owned_slots_from_items("Wear your white oxford shirt with charcoal trousers and loafers.", owned)
    board = promote(_cards()[2:], "", _marker(), slots)
    assert board is not None
    top = next(slot for slot in board["slots"] if slot["slot"] == "top")
    assert top["source"] == "owned"
    assert top["image_url"] == ""


class _Socket:
    def __init__(self):
        self.sent = []

    async def send_json(self, message):
        self.sent.append(message)


@pytest.mark.asyncio
async def test_push_look_board_is_atomic_and_whitelisted():
    socket = _Socket()
    session = Session(session_id="s", websocket=socket, user_id="u")
    board = promote(_cards(), "", _marker())
    board["price"] = "$500"
    board["slots"][0]["brand"] = "Hidden"
    assert await push_look_board(session, board)
    assert len(socket.sent) == 1
    assert socket.sent[0]["type"] == "look_board"
    assert "price" not in socket.sent[0]
    assert "brand" not in socket.sent[0]["slots"][0]


class _Persona:
    def __init__(self):
        self.calls = 0
        self.last_prompt = ""

    async def analyze_with_text_async(self, **kwargs):
        self.calls += 1
        self.last_prompt = kwargs.get("prompt", "")
        return {
            "response": (
                "Wear a navy unstructured blazer, a white oxford shirt, straight charcoal trousers, "
                "and black leather loafers. The crisp top and grounded palette keep the proportions sharp."
            )
        }


class _Handler(OutfitCreationHandlersMixin):
    def __init__(self, occasion=None):
        self.state = SessionState(user_id="u")
        self.fsm = SimpleNamespace(occasion=occasion)
        self.modality = "voice"
        self._tier1_memory = {"known_facts": {"clothing_gender": "men"}}
        self._deferred_card_input = None
        self._persona = _Persona()

    @property
    def persona_llm(self):
        return self._persona

    def _get_taste_context_block(self):
        return "Taste: tailored minimal"

    async def _build_coaching_context(self, user_input):
        return {"user_message": user_input, "taste_identity": {"label": "tailored minimal"}}

    async def _maybe_reference_cards(self, response, user_input, *, visual_mode="reference"):
        assert visual_mode == "outfit"
        self._deferred_card_input = {"user_input": user_input, "cards_win": False}
        return []

    @staticmethod
    def _reference_card_outcomes():
        return []


@pytest.mark.asyncio
async def test_create_outfit_uses_one_model_call_and_marks_board():
    handler = _Handler(occasion="dinner")
    result = await handler._handle_create_outfit({}, "make me a dinner outfit", {})
    assert handler._persona.calls == 1
    assert result["data"]["created_look"]["occasion"] == "dinner"
    assert handler._deferred_card_input["surface"] == "look_board"
    assert "never write choices like 'olive or black'" in handler._persona.last_prompt


@pytest.mark.asyncio
async def test_broad_request_asks_only_one_question_then_carries_the_answer():
    handler = _Handler()
    first = await handler._handle_create_outfit({}, "make me an outfit", {})
    assert first["response"] == "What are you dressing for?"
    assert handler._persona.calls == 0
    second = await handler._handle_create_outfit({"clarification": "dinner"}, "dinner", {})
    assert handler._persona.calls == 1
    assert "dinner" in second["data"]["created_look"]["request_text"]


@pytest.mark.asyncio
async def test_underspecified_date_asks_about_setting_before_creating():
    handler = _Handler(occasion="first date")
    first = await handler._handle_create_outfit({}, "build me a smart relaxed outfit for a first date", {})
    assert "spot" in first["response"].lower()
    assert handler._persona.calls == 0
    second = await handler._handle_create_outfit({"clarification": "upscale dinner"}, "upscale dinner", {})
    assert handler._persona.calls == 1
    assert "upscale dinner" in second["data"]["created_look"]["request_text"]


@pytest.mark.asyncio
async def test_date_with_setting_creates_immediately():
    handler = _Handler(occasion="first date")
    result = await handler._handle_create_outfit({}, "build me an outfit for a first date at a coffee shop", {})
    assert handler._persona.calls == 1
    assert "created_look" in result["data"]


@pytest.mark.asyncio
async def test_deferred_scheduler_resolves_once_and_sends_only_the_board(monkeypatch):
    class Probe:
        _schedule_reference_cards = MiraController._schedule_reference_cards

        def __init__(self):
            self.user_id = "u"
            self._deferred_card_input = {
                "user_input": "dinner",
                "cards_win": False,
                "surface": "look_board",
                "turn_id": "t1",
                "title": "Dinner",
                "presentation_scope": "men",
                "presentation_source": "launch_default",
            }
            self._pending_bg_tasks = []
            self.calls = 0
            self.boards = []
            self.strips = []
            self.state = SimpleNamespace(
                session_id="s",
                active_created_look={"turn_id": "t1"},
                created_look_history=[],
            )

        async def _maybe_reference_cards(self, *args, **kwargs):
            self.calls += 1
            return _cards()

        async def _card_deliver(self, cards):
            self.strips.append(cards)
            return True

        async def _look_board_deliver(self, board):
            self.boards.append(board)
            return True

        def _record_created_look(self, look):
            self.state.active_created_look = look

    monkeypatch.setattr("methods.retrieval.get_closet_items", lambda user_id: [])
    probe = Probe()
    probe._schedule_reference_cards("A blazer, oxford shirt, trousers, and loafers.", [])
    await asyncio.gather(*probe._pending_bg_tasks)
    assert probe.calls == 1
    assert len(probe.boards) == 1
    assert probe.strips == []


def test_board_requires_top_bottom_and_feet_when_there_is_no_full_body_piece():
    from services.look_board.promote import promote

    marker = {
        "turn_id": "t-required",
        "title": "Required slots",
        "presentation_source": "launch_default",
    }
    incomplete = [
        {"item_name": "tan bomber jacket", "image_url": "https://img/jacket.jpg"},
        {"item_name": "grey graphic tee", "image_url": "https://img/tee.jpg"},
        {"item_name": "white sneakers", "image_url": "https://img/shoes.jpg"},
    ]
    assert promote(incomplete, "", marker) is None
