"""
WebSocket Sidecar — Data channel replacement for LiveKit

Hume EVI handles voice (STT/TTS). This WebSocket handles everything else:
outfit cards, images, auto-capture signals, and frontend commands.

Runs alongside the CLM endpoint in the same FastAPI server.

Protocol:
  All messages are JSON with a "type" field for routing.
  Binary messages (camera frames, closet uploads) use a 1-byte type prefix.

Session model:
  Each WebSocket connection is tied to a session_id.
  The CLM endpoint and sidecar share session state via SessionManager.
  When MiraController returns outfit data, it gets pushed through
  the sidecar to the connected client.

Usage:
  from sidecar import router as sidecar_router, sessions
  app.include_router(sidecar_router)
"""

import asyncio
import base64
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

logger = logging.getLogger(__name__)

router = APIRouter()


# ---------------------------------------------------------------------------
# Session management — shared between CLM endpoint and sidecar
# ---------------------------------------------------------------------------

@dataclass
class Session:
    """Represents a connected client session (voice + data)."""
    session_id: str
    websocket: Optional[WebSocket] = None
    connected_at: float = field(default_factory=time.time)
    user_id: Optional[str] = None  # Resolved from auth token later
    # MiraController instance per session — created on first CLM request,
    # shared with sidecar so camera frames + session end can mutate its state.
    controller: Optional[object] = None  # type: Optional[MiraController]
    # Latest CV context produced from the most recent camera frame.
    # Updated asynchronously by BINARY_CAMERA_FRAME handler, read by CLM
    # when calling process_user_request(cv_context=...).
    latest_cv_context: Optional[dict] = None

    @property
    def is_connected(self) -> bool:
        return self.websocket is not None

    async def send(self, message: dict) -> bool:
        """Send a JSON message to the connected client. Returns False if not connected."""
        if not self.websocket:
            logger.warning(f"[{self.session_id}] No WebSocket connected, dropping: {message.get('type')}")
            return False
        try:
            await self.websocket.send_json(message)
            return True
        except Exception as e:
            logger.error(f"[{self.session_id}] Send failed: {e}")
            return False

    async def send_binary(self, data: bytes) -> bool:
        """Send raw bytes to the connected client."""
        if not self.websocket:
            return False
        try:
            await self.websocket.send_bytes(data)
            return True
        except Exception:
            return False


class SessionManager:
    """
    Manages active sessions. Both the CLM endpoint and sidecar WebSocket
    reference sessions by session_id.

    When Hume calls /chat/completions, the CLM handler looks up the session
    to push outfit data through the sidecar. When the iOS app connects via
    WebSocket, it joins a session.
    """

    def __init__(self):
        self._sessions: dict[str, Session] = {}

    def get_or_create(self, session_id: str) -> Session:
        if session_id not in self._sessions:
            self._sessions[session_id] = Session(session_id=session_id)
            logger.info(f"Session created: {session_id}")
        return self._sessions[session_id]

    def get(self, session_id: str) -> Optional[Session]:
        return self._sessions.get(session_id)

    def remove(self, session_id: str) -> None:
        if session_id in self._sessions:
            del self._sessions[session_id]
            logger.info(f"Session removed: {session_id}")

    @property
    def active_count(self) -> int:
        return sum(1 for s in self._sessions.values() if s.is_connected)

    def list_sessions(self) -> list[dict]:
        return [
            {
                "session_id": s.session_id,
                "connected": s.is_connected,
                "connected_at": s.connected_at,
                "user_id": s.user_id,
            }
            for s in self._sessions.values()
        ]


# Global session manager — imported by clm_server.py
sessions = SessionManager()


# ---------------------------------------------------------------------------
# Message types — mirrors what LiveKit data channel currently carries
# ---------------------------------------------------------------------------

# Backend → Frontend
OUTBOUND_TYPES = {
    "agent_ready",
    "outfit_header",
    "outfit_item",
    "visualization_result",
    "auto_snap_request",
    "auto_snap_confirmed",
    "auto_snap_rejected",
    "auto_capture_stable",
    "auto_capture_summary",
}

# Frontend → Backend
INBOUND_TYPES = {
    "mic_muted",
    "auto_mode",
    "visualize_outfit",
    "camera_state",
}

# Binary message type prefixes (frontend → backend)
BINARY_CAMERA_FRAME = 0x01
BINARY_ADD_TO_CLOSET = 0x02
BINARY_ADD_TO_CONTEXT = 0x03


# ---------------------------------------------------------------------------
# Inbound message handlers (frontend → backend)
# ---------------------------------------------------------------------------

async def handle_inbound(session: Session, message: dict) -> None:
    """Route incoming JSON messages from the frontend."""
    msg_type = message.get("type")

    if msg_type == "mic_muted":
        muted = message.get("muted", False)
        logger.info(f"[{session.session_id}] Mic {'muted' if muted else 'unmuted'}")
        # TODO: Forward to voice handler when MiraController is wired up

    elif msg_type == "auto_mode":
        enabled = message.get("enabled", False)
        logger.info(f"[{session.session_id}] Auto-capture {'enabled' if enabled else 'disabled'}")
        # TODO: Start/stop auto-capture pipeline

    elif msg_type == "visualize_outfit":
        item_ids = message.get("item_ids", [])
        gender = message.get("mannequin_gender", "female")
        logger.info(f"[{session.session_id}] Visualize request: {len(item_ids)} items, {gender}")
        # TODO: Trigger visualization pipeline, send visualization_result back

    elif msg_type == "camera_state":
        active = bool(message.get("active", False))
        logger.info(f"[{session.session_id}] Camera {'on' if active else 'off'}")
        # Propagate to MiraController so coaching prompt gets the right Voice/Camera Mode.
        # set_camera() auto-inits FSM if needed — safe to call pre-controller-attach.
        if session.controller is not None:
            session.controller.set_camera(active)
        # Clear stale CV context when camera turns off.
        if not active:
            session.latest_cv_context = None

    else:
        logger.warning(f"[{session.session_id}] Unknown message type: {msg_type}")


async def _update_cv_context(session: Session, frame_bytes: bytes) -> None:
    """Fire-and-forget helper: run CV pipeline and cache result on session."""
    try:
        from services.computer_vision.cv_gate import run_cv_pipeline

        # A frame arriving implies camera is on. Flag the controller so the
        # coaching prompt switches from Voice Mode to Camera Mode.
        if session.controller is not None and not session.controller.camera_active:
            session.controller.set_camera(True)

        session.latest_cv_context = await run_cv_pipeline(frame_bytes, session.user_id)
        logger.debug(
            f"[{session.session_id}] CV context updated: "
            f"source={session.latest_cv_context.get('source')}, "
            f"items={len(session.latest_cv_context.get('items', []))}"
        )
    except Exception as e:
        logger.warning(f"[{session.session_id}] CV pipeline failed (non-fatal): {e}")


async def handle_binary(session: Session, data: bytes) -> None:
    """Route incoming binary messages (camera frames, closet uploads)."""
    if len(data) < 2:
        logger.warning(f"[{session.session_id}] Binary message too short")
        return

    msg_type = data[0]
    payload = data[1:]

    if msg_type == BINARY_CAMERA_FRAME:
        logger.info(f"[{session.session_id}] Camera frame received: {len(payload)} bytes")
        # Run CV pipeline asynchronously and cache result on session.
        # CLM will pick up the freshest cv_context on next user turn.
        if session.user_id:
            try:
                from services.computer_vision.cv_gate import run_cv_pipeline

                asyncio.create_task(_update_cv_context(session, bytes(payload)))
            except ImportError:
                logger.debug(f"[{session.session_id}] cv_gate not available")

    elif msg_type == BINARY_ADD_TO_CLOSET:
        logger.info(f"[{session.session_id}] Add to closet: {len(payload)} bytes")
        # TODO: Forward to closet upload endpoint

    elif msg_type == BINARY_ADD_TO_CONTEXT:
        logger.info(f"[{session.session_id}] Add to context: {len(payload)} bytes")
        # TODO: Forward to context/reference image handler

    else:
        logger.warning(f"[{session.session_id}] Unknown binary type: {msg_type:#x}")


# ---------------------------------------------------------------------------
# Outbound helpers — called by CLM handler when MiraController returns data
# ---------------------------------------------------------------------------

async def push_outfit(session: Session, outfit_data: dict) -> None:
    """
    Push a complete outfit (header + items) through the sidecar.
    Called after MiraController.process_user_request() returns outfit data.

    outfit_data shape (from MiraController):
    {
        "items": [
            {"category": "top", "color": "navy", "display_name": "...", "image": "base64...", ...},
            ...
        ],
        "score": 85.0,
        "reasoning": "..."
    }
    """
    items = outfit_data.get("items", [])
    score = outfit_data.get("score", 0)
    reasoning = outfit_data.get("reasoning", "")
    outfit_index = outfit_data.get("outfit_index", 0)
    total_outfits = outfit_data.get("total_outfits", 1)
    label = outfit_data.get("label", "")

    # Send header
    header = {
        "type": "outfit_header",
        "total_items": len(items),
        "score": score,
        "outfit_index": outfit_index,
        "total_outfits": total_outfits,
    }
    if label:
        header["label"] = label
    if reasoning:
        header["reasoning"] = reasoning

    await session.send(header)

    # Send items with small delay between (matches LiveKit behavior)
    for i, item in enumerate(items):
        item_msg = {
            "type": "outfit_item",
            "index": i,
            "total": len(items),
            "item_id": item.get("item_id", ""),
            "category": item.get("category", ""),
            "color": item.get("color", ""),
            "display_name": item.get("display_name", ""),
            "description": item.get("description", item.get("display_name", "")),
            "image": item.get("image", ""),  # base64 JPEG
            "score": score,
            "reasoning": reasoning,
            "outfit_index": outfit_index,
        }
        await session.send(item_msg)
        await asyncio.sleep(0.01)  # 10ms between items


async def push_auto_capture_signal(session: Session, signal: dict) -> None:
    """Push an auto-capture signal (request/confirmed/rejected/stable/summary)."""
    await session.send(signal)


# ---------------------------------------------------------------------------
# WebSocket endpoint
# ---------------------------------------------------------------------------

@router.websocket("/ws/{session_id}")
async def websocket_endpoint(websocket: WebSocket, session_id: str):
    """
    Main sidecar WebSocket endpoint.

    The iOS app connects here with a session_id that matches the Hume EVI
    session. This allows the CLM handler to push outfit data to the right client.

    URL: ws://host:port/ws/{session_id}?token={jwt}
    """
    await websocket.accept()
    session = sessions.get_or_create(session_id)
    session.websocket = websocket

    # Resolve user_id from JWT token (sent as query param by the frontend).
    # MiraController needs a real user_id to load the correct closet, memory,
    # and profile. Without this, everything runs under "test-user".
    token = websocket.query_params.get("token")
    if token and not session.user_id:
        try:
            from api.auth import decode_token

            payload = decode_token(token)
            # JWT stores user_id under "sub" claim (see api/auth.py:80).
            # decode_token returns the raw payload; get_current_user extracts
            # "sub" into "user_id" but we're calling decode_token directly.
            session.user_id = payload.get("sub") or payload.get("user_id")
            logger.info(f"[{session_id}] Authenticated user: {session.user_id}")
        except Exception as e:
            # decode_token raises HTTPException on invalid/expired tokens.
            # HTTPException is meaningless in WebSocket context — catch it
            # and degrade gracefully to anonymous rather than crashing.
            logger.warning(f"[{session_id}] Token decode failed (continuing as anonymous): {type(e).__name__}: {e}")

    logger.info(f"[{session_id}] WebSocket connected (user={session.user_id})")

    # Signal that sidecar is ready
    await session.send({"type": "agent_ready"})

    try:
        while True:
            # Handle both text (JSON) and binary messages
            message = await websocket.receive()

            if "text" in message:
                try:
                    data = json.loads(message["text"])
                    await handle_inbound(session, data)
                except json.JSONDecodeError:
                    logger.warning(f"[{session_id}] Invalid JSON received")

            elif "bytes" in message:
                await handle_binary(session, message["bytes"])

    except WebSocketDisconnect:
        logger.info(f"[{session_id}] WebSocket disconnected")
    except Exception as e:
        logger.error(f"[{session_id}] WebSocket error: {e}")
    finally:
        # Trigger session-end work on MiraController: distillation + FSM ENDED.
        # Safe no-op if controller was never attached.
        if session.controller is not None:
            try:
                session.controller.on_session_end()
            except Exception as e:
                logger.warning(f"[{session_id}] on_session_end failed (non-fatal): {e}")
        session.websocket = None
        sessions.remove(session_id)


# ---------------------------------------------------------------------------
# REST endpoints for debugging
# ---------------------------------------------------------------------------

@router.get("/sessions")
async def list_sessions():
    """List active sidecar sessions (debug endpoint)."""
    return {
        "active": sessions.active_count,
        "sessions": sessions.list_sessions(),
    }


@router.post("/test/push-outfit/{session_id}")
async def test_push_outfit(session_id: str):
    """
    Debug endpoint: push a fake outfit to a connected session.
    Proves the sidecar can deliver outfit data to the frontend.
    """
    session = sessions.get(session_id)
    if not session or not session.is_connected:
        return {"error": f"No connected session: {session_id}"}

    # Fake outfit data for testing
    fake_outfit = {
        "items": [
            {
                "item_id": "test-item-1",
                "category": "top",
                "color": "navy",
                "display_name": "Navy blazer",
                "description": "Classic navy blazer, perfect for meetings",
                "image": "",  # Empty for test — would be base64 JPEG in production
            },
            {
                "item_id": "test-item-2",
                "category": "pants",
                "color": "charcoal",
                "display_name": "Charcoal chinos",
                "description": "Slim-fit charcoal chinos",
                "image": "",
            },
            {
                "item_id": "test-item-3",
                "category": "shoes",
                "color": "brown",
                "display_name": "Brown loafers",
                "description": "Leather penny loafers in cognac brown",
                "image": "",
            },
        ],
        "score": 87.5,
        "reasoning": "Classic business casual combination with complementary tones",
        "outfit_index": 0,
        "total_outfits": 1,
    }

    await push_outfit(session, fake_outfit)
    return {"status": "pushed", "items": len(fake_outfit["items"])}
