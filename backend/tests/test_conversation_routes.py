"""Integration tests for conversation routes — exercises real HTTP pipeline.

Scenarios:
- POST /conversation/start → create conversation with greeting
- GET /conversation/history → paginated list
- GET /conversation/{id} → full conversation, 404, 403
- POST /conversation/{id}/message → send message, get AI response
- DELETE /conversation/{id} → delete, 404, 403
- Rate limiting on messages
"""

import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.mart.card_contract import SHOP_CARD_FIELDS
from services.mart.reference_card import REFERENCE_CARD_FIELDS

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_USER_ID = str(uuid.uuid4())
_OTHER_USER_ID = str(uuid.uuid4())
_CONV_ID = str(uuid.uuid4())
_NOW = datetime.now(timezone.utc)

_FAKE_USER = {"user_id": _USER_ID, "email": "test@eura.style"}


def _make_conversation(conv_id=_CONV_ID, user_id=_USER_ID):
    return {
        "id": conv_id,
        "userId": user_id,
        "context": {},
        "messages": [],
        "created_at": _NOW.isoformat(),
        "updated_at": _NOW.isoformat(),
    }


def _make_message(role="assistant", content="Hello!"):
    return {
        "id": str(uuid.uuid4()),
        "role": role,
        "content": content,
        "timestamp": _NOW.isoformat(),
        "attachments": None,
        "suggestions": None,
    }


def _make_conv_model():
    m = MagicMock()
    m.create_conversation.return_value = _make_conversation()
    m.get_user_conversations.return_value = [_make_conversation()]
    m.get_conversation.return_value = _make_conversation()
    m.add_message.return_value = _make_message()
    m.delete_conversation.return_value = True
    m.get_messages.return_value = []
    return m


def _make_controller():
    """Build a mock MiraController whose process_user_request is async."""
    ctrl = MagicMock()
    ctrl.process_user_request = AsyncMock(
        return_value={
            "response": "Here's a great outfit idea!",
            "data": None,
        }
    )
    ctrl.state = MagicMock()
    ctrl.state.touch = MagicMock()
    # Real dict so the shared ambient-context resolve (refresh_ambient_if_stale, called
    # in start/send) reads/writes it like the live SessionState.context does.
    ctrl.state.context = {"occasion": "casual", "calendar_season": "current", "weather": "mild", "location": "home"}
    ctrl.set_frame = MagicMock()
    return ctrl


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def client():
    from api.auth import get_current_user
    from api.routes.conversation import router as conv_router

    app = FastAPI()
    app.include_router(conv_router)
    app.dependency_overrides[get_current_user] = lambda: _FAKE_USER

    mock_conv_model = _make_conv_model()
    mock_controller = _make_controller()

    with (
        patch("api.routes.conversation.conversation_model", mock_conv_model),
        patch("api.routes.conversation.get_or_create_controller", return_value=mock_controller),
        patch("api.routes.conversation.rate_limiter") as mock_rl,
        patch("api.routes.conversation._controllers", {}),
    ):
        mock_rl.is_rate_limited.return_value = (False, 99, 0)
        with TestClient(app) as c:
            yield c, mock_conv_model, mock_controller, mock_rl

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# POST /conversation/start
# ---------------------------------------------------------------------------


class TestStartConversation:
    def test_start_conversation_success(self, client):
        c, conv_model, ctrl, rl = client
        resp = c.post("/conversation/start")
        assert resp.status_code == 201
        body = resp.json()
        assert body["success"] is True
        assert "conversation" in body["data"]
        assert "greeting" in body["data"]

    def test_start_conversation_with_context(self, client):
        c, conv_model, ctrl, rl = client
        resp = c.post(
            "/conversation/start",
            json={
                "context": {"occasion": "job interview"},
            },
        )
        assert resp.status_code == 201
        body = resp.json()
        assert "interview" in body["data"]["greeting"].lower()

    def test_start_conversation_with_initial_message(self, client):
        c, conv_model, ctrl, rl = client
        resp = c.post(
            "/conversation/start",
            json={
                "initial_message": "What should I wear today?",
            },
        )
        assert resp.status_code == 201
        # Controller should have been called
        ctrl.process_user_request.assert_called_once()


# ---------------------------------------------------------------------------
# GET /conversation/history
# ---------------------------------------------------------------------------


class TestConversationHistory:
    def test_get_history_success(self, client):
        c, conv_model, ctrl, rl = client
        resp = c.get("/conversation/history")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert isinstance(body["data"], list)

    def test_get_history_pagination_params(self, client):
        c, conv_model, ctrl, rl = client
        c.get("/conversation/history", params={"page": 2, "limit": 5})
        conv_model.get_user_conversations.assert_called_once_with(user_id=_USER_ID, page=2, limit=5)


# ---------------------------------------------------------------------------
# GET /conversation/{id}
# ---------------------------------------------------------------------------


class TestGetConversation:
    def test_get_conversation_success(self, client):
        c, conv_model, ctrl, rl = client
        resp = c.get(f"/conversation/{_CONV_ID}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True

    def test_get_conversation_not_found(self, client):
        c, conv_model, ctrl, rl = client
        conv_model.get_conversation.return_value = None
        resp = c.get(f"/conversation/{uuid.uuid4()}")
        assert resp.status_code == 404

    def test_get_conversation_wrong_user_403(self, client):
        c, conv_model, ctrl, rl = client
        conv_model.get_conversation.return_value = _make_conversation(user_id=_OTHER_USER_ID)
        resp = c.get(f"/conversation/{_CONV_ID}")
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# POST /conversation/{id}/message
# ---------------------------------------------------------------------------


class TestSendMessage:
    def test_send_message_success(self, client):
        c, conv_model, ctrl, rl = client
        resp = c.post(
            f"/conversation/{_CONV_ID}/message",
            json={
                "content": "What should I wear to brunch?",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert "userMessage" in body["data"]
        assert "assistantMessage" in body["data"]

    def test_send_message_attaches_shop_products(self, client):
        """Board id 5 P3. A shop turn's picks reached this route as response_data and were
        logged, then dropped — the text door had no products branch at all, so a user who typed
        "find me a navy blazer" paid for a live search and saw no cards. Same whitelist the
        sidecar sends, so one card component renders both doors."""
        import json as _json

        c, conv_model, ctrl, rl = client
        ctrl.process_user_request = AsyncMock(
            return_value={
                "response": "The Filson is the one.",
                "data": {
                    "query": "field jacket",
                    "budget_max": 300.0,
                    "products": [
                        {
                            "title": "Rugged Field Jacket",
                            "brand": "Filson",
                            "price": "$250",
                            "source": "filson.com",
                            "source_type": "",
                            "image_url": "https://img/1.jpg",
                            "product_url": "https://filson.com/1",
                            # Engine business the phone was never promised — must not ride along.
                            "immersive_token": "tok",
                            "category": "outerwear",
                        },
                        # Titleless AND brandless — an empty card is worse than one fewer.
                        {"title": "", "brand": "", "price": "$10"},
                    ],
                },
            }
        )
        resp = c.post(f"/conversation/{_CONV_ID}/message", json={"content": "find me a field jacket"})
        assert resp.status_code == 200

        attachments = conv_model.add_message.call_args.kwargs["attachments"]
        assert [a["type"] for a in attachments] == ["products"]
        payload = _json.loads(attachments[0]["data"])
        assert payload["query"] == "field jacket"
        assert len(payload["products"]) == 1  # the empty row is dropped
        assert set(payload["products"][0]) == set(SHOP_CARD_FIELDS)  # whitelist, not passthrough

    def test_send_message_malformed_products_does_not_cost_the_turn(self, client):
        """A card must never cost the answer. `data["products"]` is a list everywhere the shop
        handler builds it, but this route's except-all turns any surprise here into a 502 — so a
        non-list would trade the user's whole coaching reply for a card that was never going to
        render. Voice takes the same guard in push_shop_products."""
        c, conv_model, ctrl, rl = client
        ctrl.process_user_request = AsyncMock(
            return_value={"response": "Try a navy blazer.", "data": {"products": {"oops": "a dict"}}}
        )
        resp = c.post(f"/conversation/{_CONV_ID}/message", json={"content": "find me a blazer"})
        assert resp.status_code == 200
        assert conv_model.add_message.call_args.kwargs["attachments"] is None

    def test_send_message_without_products_attaches_nothing(self, client):
        # A coaching turn must stay exactly as it was — no empty container, no attachment key.
        c, conv_model, ctrl, rl = client
        resp = c.post(f"/conversation/{_CONV_ID}/message", json={"content": "what goes with navy"})
        assert resp.status_code == 200
        assert conv_model.add_message.call_args.kwargs["attachments"] is None

    def test_send_message_attaches_reference_cards(self, client):
        """The lighter card: the piece she NAMED mid-coaching. Its own attachment type, so the
        phone can render the lighter treatment rather than reading list length to guess."""
        import json as _json

        c, conv_model, ctrl, rl = client
        ctrl.process_user_request = AsyncMock(
            return_value={
                "response": "A camp collar shirt would work here.",
                "data": {
                    "question": "what should i wear",
                    "reference_cards": [
                        {
                            "item_name": "Camp Collar Shirt in Sea Salt",
                            "image_url": "https://cdn/x.jpg",
                            "product_url": "https://taylorstitch.com/x",
                            "brand": "Taylor Stitch",
                            # Not promised to the phone — must not ride along.
                            "price": "$128",
                        },
                        {
                            "item_name": "Easy Chino",
                            "image_url": "https://cdn/y.jpg",
                            "product_url": "https://stanray.com/y",
                            "brand": "Stan Ray",
                        },
                    ],
                },
            }
        )
        resp = c.post(f"/conversation/{_CONV_ID}/message", json={"content": "drinks tonight"})
        assert resp.status_code == 200
        attachments = conv_model.add_message.call_args.kwargs["attachments"]
        assert [a["type"] for a in attachments] == ["reference_card"]
        payload = _json.loads(attachments[0]["data"])
        # A LIST, in the order the backend chose — head-to-toe, alternatives adjacent.
        assert [c["item_name"] for c in payload["cards"]] == ["Camp Collar Shirt in Sea Salt", "Easy Chino"]
        assert set(payload["cards"][0]) == set(REFERENCE_CARD_FIELDS)
        assert "price" not in payload["cards"][0]

    def test_a_shop_turn_attaches_picks_and_not_a_reference_card(self, client):
        """One slot, one answer — the shop turn owns it. Mirrors the voice door."""
        c, conv_model, ctrl, rl = client
        ctrl.process_user_request = AsyncMock(
            return_value={
                "response": "Two I'd look at.",
                "data": {
                    "query": "field jacket",
                    "products": [{"title": "Rugged Field Jacket", "brand": "Filson"}],
                    "reference_cards": [{"item_name": "Shirt", "image_url": "https://cdn/x.jpg"}],
                },
            }
        )
        resp = c.post(f"/conversation/{_CONV_ID}/message", json={"content": "find me a jacket"})
        assert resp.status_code == 200
        attachments = conv_model.add_message.call_args.kwargs["attachments"]
        assert [a["type"] for a in attachments] == ["products"]

    @pytest.mark.parametrize(
        "card",
        [
            {"oops": "a dict"},
            "a shirt",
            [],
            [{"item_name": "Shirt"}],
            [{"image_url": "https://cdn/x.jpg"}],
            ["a shirt"],
        ],
        ids=["dict-not-list", "string", "empty-list", "no-image", "no-name", "list-of-strings"],
    )
    def test_an_unrenderable_reference_card_never_costs_the_turn(self, client, card):
        """Same rule 7d026adc established for products: this route's except-all would trade the
        user's whole coaching answer for a card that was never going to render."""
        c, conv_model, ctrl, rl = client
        ctrl.process_user_request = AsyncMock(
            return_value={"response": "Try a knit.", "data": {"reference_cards": card}}
        )
        resp = c.post(f"/conversation/{_CONV_ID}/message", json={"content": "what goes with navy"})
        assert resp.status_code == 200
        assert resp.json()["success"] is True
        assert conv_model.add_message.call_args.kwargs["attachments"] is None

    def test_send_message_conversation_not_found(self, client):
        c, conv_model, ctrl, rl = client
        conv_model.get_conversation.return_value = None
        resp = c.post(
            f"/conversation/{uuid.uuid4()}/message",
            json={
                "content": "Hello",
            },
        )
        assert resp.status_code == 404

    def test_send_message_wrong_user_403(self, client):
        c, conv_model, ctrl, rl = client
        conv_model.get_conversation.return_value = _make_conversation(user_id=_OTHER_USER_ID)
        resp = c.post(
            f"/conversation/{_CONV_ID}/message",
            json={
                "content": "Hello",
            },
        )
        assert resp.status_code == 403

    def test_send_message_rate_limited(self, client):
        c, conv_model, ctrl, rl = client
        rl.is_rate_limited.return_value = (True, 0, 60)
        resp = c.post(
            f"/conversation/{_CONV_ID}/message",
            json={
                "content": "Spam",
            },
        )
        assert resp.status_code == 429

    def test_the_rate_limit_check_does_not_run_on_the_event_loop(self, client):
        """`is_rate_limited` tries PostgreSQL first: three queries behind a
        pg_advisory_xact_lock, synchronous. On the loop it stalls EVERY concurrent
        request, not just this one — tests/test_turn_record.py caught exactly that on
        the voice path (a turn went from <0.3s to 1.05s).

        Asserted as a THREAD identity, not a timing bound: a future edit that drops the
        `to_thread` would still pass a latency test against a fast local DB and only
        fail in production under load. The loop's thread is identified from inside the
        controller coroutine, which by definition runs on it."""
        import threading

        c, conv_model, ctrl, rl = client
        limiter_thread = []
        loop_thread = []

        def _on_limit_check(*a, **k):
            limiter_thread.append(threading.get_ident())
            return (False, 99, 0)

        async def _on_controller(*a, **k):
            loop_thread.append(threading.get_ident())
            return {"response": "sure", "data": None}

        rl.is_rate_limited.side_effect = _on_limit_check
        ctrl.process_user_request = _on_controller

        resp = c.post(f"/conversation/{_CONV_ID}/message", json={"content": "hello"})
        assert resp.status_code == 200
        assert limiter_thread and loop_thread, "limiter or controller never ran"
        assert limiter_thread[0] != loop_thread[0], "the rate limit check ran on the event loop"

    def test_send_message_ai_failure_502(self, client):
        c, conv_model, ctrl, rl = client
        ctrl.process_user_request = AsyncMock(side_effect=Exception("LLM timeout"))
        resp = c.post(
            f"/conversation/{_CONV_ID}/message",
            json={
                "content": "What should I wear?",
            },
        )
        assert resp.status_code == 502

    def test_send_message_empty_content_422(self, client):
        c, conv_model, ctrl, rl = client
        resp = c.post(f"/conversation/{_CONV_ID}/message", json={})
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# DELETE /conversation/{id}
# ---------------------------------------------------------------------------


class TestDeleteConversation:
    def test_delete_conversation_success(self, client):
        c, conv_model, ctrl, rl = client
        resp = c.delete(f"/conversation/{_CONV_ID}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        conv_model.delete_conversation.assert_called_once_with(_CONV_ID)

    def test_delete_conversation_not_found(self, client):
        c, conv_model, ctrl, rl = client
        conv_model.get_conversation.return_value = None
        resp = c.delete(f"/conversation/{uuid.uuid4()}")
        assert resp.status_code == 404

    def test_delete_conversation_wrong_user_403(self, client):
        c, conv_model, ctrl, rl = client
        conv_model.get_conversation.return_value = _make_conversation(user_id=_OTHER_USER_ID)
        resp = c.delete(f"/conversation/{_CONV_ID}")
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# Image attachments & backfill
# ---------------------------------------------------------------------------


class TestImageAttachments:
    def test_send_message_with_image_attachment(self, client):
        """Image attachment should be decoded and set as controller frame."""
        import base64

        c, conv_model, ctrl, rl = client
        fake_image = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 50).decode()
        resp = c.post(
            f"/conversation/{_CONV_ID}/message",
            json={
                "content": "Rate this outfit",
                "attachments": [{"type": "image", "data": fake_image}],
            },
        )
        assert resp.status_code == 200
        ctrl.set_frame.assert_called_once()
        # Controller should receive content with image context hint
        call_args = ctrl.process_user_request.call_args
        assert "[User attached a photo]" in call_args.args[0]

    def test_send_message_invalid_base64_attachment_400(self, client):
        """Invalid base64 image data → 400."""
        c, conv_model, ctrl, rl = client
        ctrl.set_frame.side_effect = Exception("decode failed")
        resp = c.post(
            f"/conversation/{_CONV_ID}/message",
            json={
                "content": "Rate this",
                "attachments": [{"type": "image", "data": "not-valid-base64!!!"}],
            },
        )
        assert resp.status_code == 400

    def test_send_message_with_outfit_response(self, client):
        """When controller returns outfit data, response should include outfit attachment."""
        c, conv_model, ctrl, rl = client
        ctrl.process_user_request = AsyncMock(
            return_value={
                "response": "Here's an outfit for you.",
                "data": {
                    "items": [
                        {
                            "item_id": str(uuid.uuid4()),
                            "category": "top",
                            "color": "navy",
                            "image_base64": "abc123",
                            "semantic_data": {"display_name": "Navy Shirt"},
                        },
                        {
                            "item_id": str(uuid.uuid4()),
                            "category": "pants",
                            "color": "black",
                            "image_base64": "def456",
                            "semantic_data": {"display_name": "Black Pants"},
                        },
                    ],
                    "score": 8.5,
                    "reasoning": "Great combo",
                },
            }
        )
        resp = c.post(
            f"/conversation/{_CONV_ID}/message",
            json={
                "content": "Make me an outfit",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assistant_msg = body["data"]["assistantMessage"]
        # The add_message mock returns our default, but the important thing
        # is the route didn't crash while processing outfit data
        assert body["success"] is True


class TestBackfillOutfitImages:
    """Test _backfill_outfit_images function directly."""

    def test_backfill_fetches_with_include_images(self):
        """Backfill should call get_items_batch with include_images=True and user_id."""
        from api.routes.conversation import _backfill_outfit_images

        item_id = str(uuid.uuid4())
        data = {
            "items": [
                {"item_id": item_id, "category": "top", "color": "navy"},
            ],
        }

        mock_db = MagicMock()
        mock_db.get_items_batch.return_value = {
            item_id: {
                "item_id": item_id,
                "display_image_data": b"\xff\xd8\xff\xe0" + b"\x00" * 10,
                "image_data": None,
            },
        }

        with patch("api.routes.conversation.ClosetDatabase", return_value=mock_db):
            _backfill_outfit_images(data, user_id=_USER_ID)

        # Should have called with include_images=True and user_id
        mock_db.get_items_batch.assert_called_once()
        call_kwargs = mock_db.get_items_batch.call_args
        assert call_kwargs.kwargs.get("include_images") is True
        assert call_kwargs.kwargs.get("user_id") == _USER_ID

        # Item should now have image_base64
        assert "image_base64" in data["items"][0]

    def test_backfill_skips_items_with_existing_images(self):
        """Items that already have images should not trigger DB fetch."""
        from api.routes.conversation import _backfill_outfit_images

        data = {
            "items": [
                {"item_id": str(uuid.uuid4()), "image_base64": "already_has_image"},
            ],
        }

        mock_db = MagicMock()
        with patch("api.routes.conversation.ClosetDatabase", return_value=mock_db):
            _backfill_outfit_images(data, user_id=_USER_ID)

        # Should NOT call get_items_batch since all items have images
        mock_db.get_items_batch.assert_not_called()

    def test_backfill_handles_missing_db_items(self):
        """Items not found in DB should be logged but not crash."""
        from api.routes.conversation import _backfill_outfit_images

        data = {
            "items": [
                {"item_id": str(uuid.uuid4()), "category": "top"},
            ],
        }

        mock_db = MagicMock()
        mock_db.get_items_batch.return_value = {}  # Item not found

        with patch("api.routes.conversation.ClosetDatabase", return_value=mock_db):
            _backfill_outfit_images(data, user_id=_USER_ID)

        # Should not crash, item should not have image_base64
        assert "image_base64" not in data["items"][0]
