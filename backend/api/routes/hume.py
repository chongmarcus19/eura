"""
Hume EVI Routes — CLM endpoint + WebSocket sidecar

Mounted on the main backend so everything is reachable at api.eura.style:
  POST /chat/completions     — Hume calls this with user transcriptions (CLM protocol)
  WS   /ws/{session_id}      — iOS app connects for outfit cards, auto-capture, etc.
  GET  /sessions              — Debug: list active sidecar sessions
  POST /test/push-outfit/{id} — Debug: push a fake outfit to a connected session

The CLM endpoint currently runs as an echo-bot. When coaching logic is ready,
swap generate_echo_response for the real implementation.
"""

import asyncio
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Optional

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.responses import StreamingResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Hume EVI"])

CLM_API_KEY = os.getenv("CLM_API_KEY", "")

# CLM_MODE controls which generator serves /chat/completions.
#   "live" (default)  → full Eura coaching loop via MiraController.
#   "echo"            → echo-bot. Zero LLM calls. For frontend/UI dev.
# Toggle via env var on Railway or in backend/.env.
CLM_MODE = os.getenv("CLM_MODE", "live").lower()


def verify_clm_auth(request: Request) -> None:
    """Verify Bearer token from Hume matches our CLM_API_KEY."""
    if not CLM_API_KEY:
        return  # No auth configured — skip (dev only)
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    token = auth_header.removeprefix("Bearer ").strip()
    if token != CLM_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid CLM token")


# ---------------------------------------------------------------------------
# Session management — shared between CLM endpoint and sidecar
# ---------------------------------------------------------------------------


@dataclass
class Session:
    """Represents a connected client session (voice + data)."""

    session_id: str
    websocket: Optional[WebSocket] = None
    connected_at: float = field(default_factory=time.time)
    user_id: Optional[str] = None

    @property
    def is_connected(self) -> bool:
        return self.websocket is not None

    async def send(self, message: dict) -> bool:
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
        if not self.websocket:
            return False
        try:
            await self.websocket.send_bytes(data)
            return True
        except Exception:
            return False


class SessionManager:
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


sessions = SessionManager()


# ---------------------------------------------------------------------------
# Message types
# ---------------------------------------------------------------------------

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

INBOUND_TYPES = {"mic_muted", "auto_mode", "visualize_outfit"}

BINARY_CAMERA_FRAME = 0x01
BINARY_ADD_TO_CLOSET = 0x02
BINARY_ADD_TO_CONTEXT = 0x03


# ---------------------------------------------------------------------------
# Inbound message handlers (frontend → backend)
# ---------------------------------------------------------------------------


async def handle_inbound(session: Session, message: dict) -> None:
    msg_type = message.get("type")

    if msg_type == "mic_muted":
        logger.info(f"[{session.session_id}] Mic {'muted' if message.get('muted') else 'unmuted'}")

    elif msg_type == "auto_mode":
        logger.info(f"[{session.session_id}] Auto-capture {'enabled' if message.get('enabled') else 'disabled'}")

    elif msg_type == "visualize_outfit":
        logger.info(f"[{session.session_id}] Visualize request: {len(message.get('item_ids', []))} items")

    else:
        logger.warning(f"[{session.session_id}] Unknown message type: {msg_type}")


async def handle_binary(session: Session, data: bytes) -> None:
    if len(data) < 2:
        return

    msg_type = data[0]
    payload = data[1:]

    if msg_type == BINARY_CAMERA_FRAME:
        logger.info(f"[{session.session_id}] Camera frame: {len(payload)} bytes")
        # Fire-and-forget seen-item ingest — no-op unless CLOSET_INGEST_ENABLED (ship-safe).
        # Lazy import matches the MiraController pattern above (keep hume's import chain light).
        from controller.closet_ingest import spawn_closet_ingest

        spawn_closet_ingest(session, payload)
    elif msg_type == BINARY_ADD_TO_CLOSET:
        logger.info(f"[{session.session_id}] Add to closet: {len(payload)} bytes")
        from controller.closet_ingest import spawn_closet_ingest

        spawn_closet_ingest(session, payload)
    elif msg_type == BINARY_ADD_TO_CONTEXT:
        logger.info(f"[{session.session_id}] Add to context: {len(payload)} bytes")
    else:
        logger.warning(f"[{session.session_id}] Unknown binary type: {msg_type:#x}")


# ---------------------------------------------------------------------------
# Outbound helpers — called when coaching logic returns data
# ---------------------------------------------------------------------------


async def push_outfit(session: Session, outfit_data: dict) -> None:
    items = outfit_data.get("items", [])
    score = outfit_data.get("score", 0)
    reasoning = outfit_data.get("reasoning", "")
    outfit_index = outfit_data.get("outfit_index", 0)
    total_outfits = outfit_data.get("total_outfits", 1)
    label = outfit_data.get("label", "")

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
            "image": item.get("image", ""),
            "score": score,
            "reasoning": reasoning,
            "outfit_index": outfit_index,
        }
        await session.send(item_msg)
        await asyncio.sleep(0.01)


# ---------------------------------------------------------------------------
# CLM endpoint — Hume sends user transcriptions here
# ---------------------------------------------------------------------------


def make_chunk(content: str, finish_reason: str | None = None) -> str:
    chunk = {
        "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": "eura-clm",
        "choices": [
            {
                "index": 0,
                "delta": {"content": content} if content else {},
                "finish_reason": finish_reason,
            }
        ],
    }
    return f"data: {json.dumps(chunk)}\n\n"


async def generate_echo_response(messages: list[dict], custom_session_id: str | None):
    """Echo-bot: proves the CLM pipeline works before coaching is plugged in."""
    user_text = ""
    for msg in reversed(messages):
        if msg.get("role") == "user":
            user_text = msg.get("content", "")
            break

    response = f"I heard you say: {user_text}. This is Eura's echo mode — the CLM pipeline is working!"

    words = response.split(" ")
    for i, word in enumerate(words):
        chunk_text = word if i == 0 else f" {word}"
        yield make_chunk(chunk_text)
        await asyncio.sleep(0.03)

    yield make_chunk("", finish_reason="stop")
    yield "data: [DONE]\n\n"


# ---------------------------------------------------------------------------
# Live coaching generator — routes through MiraController
# ---------------------------------------------------------------------------

# MiraController is imported lazily on first request because the import chain
# (FashionCLIP model download, coaching modules) is too heavy for Railway's
# container startup timeout. A background warm-up task runs after server start
# to pre-load it so the first user request doesn't pay the cold-start cost.
_MiraController = None  # populated by lazy import or background warm-up
_controllers: dict = {}

# 2026-05-26: strong refs to in-flight session-end tasks. asyncio only holds a
# weak ref to a bare create_task() result, so without this the GC can cancel
# distillation mid-flight. Tasks self-remove via add_done_callback.
_session_end_tasks: set = set()

# Bounded so a hung/slow distillation LLM call can't leak the per-user controller.
_SESSION_END_TIMEOUT_SEC = 30.0


async def _finalize_session_end(user_id: str, sidecar_session_id: str) -> None:
    """Background session-end: distill the session + evict the per-user controller.

    Runs AFTER transport cleanup (the WS finally removes the session first), so a
    slow/hung distillation never blocks disconnect or controller reuse. Guards:

      - Skips entirely if the user still has a live sidecar — controllers are
        cached per user_id, so a reconnect overlap or a second device shares one
        controller; popping it would wipe that still-active session's in-session
        state. The LAST connection to drop is the one that distills. (This is the
        correct guard; an `== sidecar_session_id` check would never fire because
        the controller's session_id is a server-minted UUID, not Hume's chatId.)
      - `on_session_end_async()` is bounded by a timeout so a hung LLM call can't
        pin this task / leak the controller.

    Evicts in a finally so the controller is always freed once we commit to ending.
    Never raises — it's a detached background task.
    """
    # The disconnecting session was already removed from the manager before this
    # task was scheduled, so any remaining connected session is a *different* one.
    if any(s.is_connected and s.user_id == user_id for s in sessions._sessions.values()):
        logger.info(f"[PIPELINE] stage=session_end | user={user_id} | skipped=another_live_session")
        return

    controller = _controllers.get(user_id)
    if controller is None:
        logger.warning(f"[PIPELINE] stage=session_end | user={user_id} | no controller found, skipping distillation")
        return

    try:
        await asyncio.wait_for(controller.on_session_end_async(), timeout=_SESSION_END_TIMEOUT_SEC)
        # session= is the controller's own session_id (what distillation writes +
        # every other [PIPELINE] line uses) so this correlates; sidecar= is the
        # Hume chatId this WebSocket connected with.
        logger.info(
            f"[PIPELINE] stage=session_end | user={user_id} | session={controller.state.session_id} | "
            f"sidecar={sidecar_session_id} | distillation_triggered=True"
        )
    except Exception as e:
        logger.warning(
            f"[PIPELINE] stage=session_end | user={user_id} | distillation failed (non-fatal): {type(e).__name__}: {e}"
        )
    finally:
        _controllers.pop(user_id, None)


def _get_mira_controller_class():
    """Lazy import of MiraController. Cached after first call."""
    global _MiraController
    if _MiraController is None:
        from controller.mira_controller import MiraController

        _MiraController = MiraController
    return _MiraController


def _strip_hume_emotions(text: str) -> str:
    """Strip Hume's prosody/emotion annotations from user text.

    Hume appends emotion metadata like:
      "Can you see me? {somewhat interested, slightly confused}"
    This pollutes intent classification and coaching context. Strip it.
    The emotion data is potentially useful but should be a separate field,
    not mixed into the transcript.
    """
    import re

    return re.sub(r"\s*\{[^}]*\}\s*$", "", text).strip()


_HUME_GREETING_PATTERNS = (
    "speak your greeting",
    "greet the user",
    "introduce yourself",
    "say hello",
)


# Weather is per-session with refresh (CD #322 / #314): resolve once at session init,
# re-resolve if the session runs longer than this. calendar_season is a pure
# hemisphere+month function so a stale-refresh is cheap; the API cost is get_weather.
_AMBIENT_REFRESH_SEC = 30 * 60
_AMBIENT_RESOLVED_KEY = "_ambient_resolved_monotonic"


def _parse_location(query_params) -> str | None:
    """Build a "lat,lon" location string from the CLM request query params.

    Frontend (Wahab) appends lat / lon on the Hume EVI / CLM endpoint URL from
    useEuraLocation. Graceful: missing or non-float params -> None, which makes
    get_weather a no-op (calendar_season still fires from hemisphere + month).
    Tomorrow.io accepts a "lat,lon" location string, so no downstream signature change.
    """
    lat = query_params.get("lat")
    lon = query_params.get("lon")
    if lat is None or lon is None:
        return None
    try:
        return f"{float(lat)},{float(lon)}"
    except (TypeError, ValueError):
        return None


async def _load_session_ambient_context(controller, user_id: str, location: str | None) -> None:
    """Fire proactive ambient context and write it into state.context.

    Board #319 item 6 (audit Cluster A). load_proactive_context had no production
    caller, so the authored cold-weather / seasonal coaching rules never fired — the
    readers only ever saw the static context defaults ("weather":"mild",
    "calendar_season":"current"). This is the missing writer.

    Silent + non-fatal by design ("Eura was thinking about you" — she uses it, never
    recites it). A failure leaves the existing defaults in place. Stamps a monotonic
    timestamp so _refresh_ambient_if_stale can re-resolve on long sessions.

    - load_proactive_context returns raw tool dicts under "weather" / "current_season";
      the readers expect short STRINGS, so we flatten here (weather shape is CC's call
      per CD #322 — a short "52°F, light rain" is what the prompt rules want).
    - Canonical season key is "calendar_season" (CD #322). Only that key is written;
      the reader rename lands in a separate commit.
    - location is "lat,lon" from the CLM query params, or None until the frontend piece
      lands; with None, get_weather no-ops and only calendar_season fires.
    """
    try:
        from services.agent import load_proactive_context

        ambient = await load_proactive_context(user_id, location=location)

        season_block = ambient.get("current_season") or {}
        season = season_block.get("season") if isinstance(season_block, dict) else None
        if season:
            controller.state.context["calendar_season"] = season

        weather_block = ambient.get("weather") or {}
        if isinstance(weather_block, dict) and not weather_block.get("error"):
            desc = weather_block.get("description")
            temp = weather_block.get("temperature_f")
            if temp is not None and desc:
                controller.state.context["weather"] = f"{round(temp)}°F, {desc}"
            elif desc:
                controller.state.context["weather"] = desc
            elif temp is not None:
                controller.state.context["weather"] = f"{round(temp)}°F"

        controller.state.context[_AMBIENT_RESOLVED_KEY] = time.monotonic()
        logger.info(
            f"[{user_id}] proactive ambient context loaded: "
            f"calendar_season={controller.state.context.get('calendar_season')!r} "
            f"weather={controller.state.context.get('weather')!r}"
        )
    except Exception as e:
        logger.warning(f"[{user_id}] proactive ambient context load failed (non-fatal): {e}")


async def _refresh_ambient_if_stale(controller, user_id: str, location: str | None) -> None:
    """Resolve ambient context on first turn, and re-resolve after _AMBIENT_REFRESH_SEC.

    Called on every live turn. New controller -> no timestamp -> resolves. Reused
    controller within the window -> skips (cheap no-op). Reused past the window ->
    re-resolves (weather drifts over a long session). Never touches the live weather
    API inside build_generation_prompt — that must stay a pure cache key (CD #322).
    """
    last = controller.state.context.get(_AMBIENT_RESOLVED_KEY)
    if last is not None and (time.monotonic() - last) <= _AMBIENT_REFRESH_SEC:
        return
    await _load_session_ambient_context(controller, user_id, location)


async def generate_live_response(messages: list[dict], custom_session_id: str | None, location: str | None = None):
    """Route through MiraController — real Eura coaching.

    Hume's CLM protocol: the entire SSE stream becomes ONE TTS utterance.
    No progress/filler messages — they'd concatenate with the real response
    and the user would hear "Give me a sec. Hey what are we working on?"
    as one sentence. Just wait for the controller and stream the result.

    location is a "lat,lon" string parsed from the CLM query params (or None),
    used to resolve weather/season ambient context for the coaching rules.
    """
    MiraController = _get_mira_controller_class()

    user_text = ""
    for msg in reversed(messages):
        if msg.get("role") == "user":
            user_text = msg.get("content", "")
            break

    if not user_text:
        yield make_chunk("I didn't catch that, could you say it again?", finish_reason="stop")
        yield "data: [DONE]\n\n"
        return

    # Strip Hume emotion annotations before any processing
    user_text = _strip_hume_emotions(user_text)

    # Fast path: intercept Hume's greeting instruction. Hume sends
    # "Speak your greeting to the user" on chat start — skip the full
    # classification pipeline (~1.5s) and return a greeting directly.
    if any(p in user_text.lower() for p in _HUME_GREETING_PATTERNS):
        greeting = "Hey! What are we working on today?"
        for word in greeting.split(" "):
            yield make_chunk(f" {word}" if word != "Hey!" else word)
            await asyncio.sleep(0.02)
        yield make_chunk("", finish_reason="stop")
        yield "data: [DONE]\n\n"
        return

    # Resolve user_id first — prefer the sidecar session matching Hume's
    # custom_session_id; else borrow from any connected sidecar session.
    user_id: Optional[str] = None
    if custom_session_id:
        matching = sessions.get(custom_session_id)
        if matching and matching.user_id:
            user_id = matching.user_id
    if not user_id:
        for s in sessions._sessions.values():
            if s.is_connected and s.user_id:
                user_id = s.user_id
                break
    if not user_id:
        user_id = os.getenv("DEV_USER_ID") or "test-user"
        logger.warning(f"No authenticated user_id — using fallback '{user_id}'")

    # Resolve session_id. Reuse the cached controller's session_id when we
    # have one so memory writes (raw_session_logs, conversational_entries,
    # distilled_sessions) all key off a single UUID across Hume reconnects —
    # Hume mints a fresh chatId on each reconnect which otherwise fragments
    # the memory pipeline into single-turn sessions.
    cached = _controllers.get(user_id)
    if cached is not None:
        session_id = cached.state.session_id
    elif custom_session_id:
        session_id = custom_session_id
    else:
        session_id = str(uuid.uuid4())

    session = sessions.get_or_create(session_id)
    if not session.user_id:
        session.user_id = user_id

    # Cache controllers by USER_ID, not session_id. Hume creates a new
    # chatId on every reconnect, which would create a new controller and
    # lose all in-session state (FSM, conversation history, coaching context).
    controller_status = "reused" if cached is not None else "new"
    if cached is None:
        controller = MiraController(user_id=user_id, session_id=session_id, modality="voice")
        controller.init_fsm()
        _controllers[user_id] = controller
    controller = _controllers[user_id]

    # Proactive ambient context (board #319 item 6 / audit Cluster A). Resolves
    # weather + calendar_season into state.context so the coaching rules that READ
    # them (mira_controller.py outfit scoring + coaching prompt) stop seeing the
    # static "mild"/"current" defaults. Resolves on the first turn and re-resolves
    # after 30 min; a no-op within the window. Silent + non-fatal.
    await _refresh_ambient_if_stale(controller, user_id, location=location)

    # 2026-05-26: [PIPELINE] Stage 1 — session init. controller=new on first turn /
    # cold start; controller=reused on subsequent turns + Hume reconnects (cached
    # by user_id, so a fresh Hume chatId does not fragment the session).
    logger.info(
        f"[PIPELINE] stage=session_init | session={session_id} | user={user_id} | "
        f"controller={controller_status} | modality=voice"
    )
    cv_context = session.latest_cv_context if hasattr(session, "latest_cv_context") else None

    # Await the full response — no filler. Hume concatenates all SSE chunks
    # into one TTS utterance, so streaming filler + response produces garbled
    # speech ("Give me a sec Hey what are we working on").
    try:
        result = await asyncio.wait_for(
            controller.process_user_request(user_text, cv_context=cv_context),
            timeout=30.0,
        )
    except asyncio.TimeoutError:
        result = "Sorry, I'm taking too long. Can you try again?"
    except Exception as e:
        logger.error(f"[{session_id}] Controller error: {type(e).__name__}: {e}")
        result = "I had a hiccup. Can you say that again?"

    if isinstance(result, dict):
        response_text = result.get("response", "")
    else:
        response_text = result or ""

    words = response_text.split(" ")
    for i, word in enumerate(words):
        chunk_text = word if i == 0 else f" {word}"
        yield make_chunk(chunk_text)
        await asyncio.sleep(0.02)

    yield make_chunk("", finish_reason="stop")
    yield "data: [DONE]\n\n"


@router.post("/chat/completions")
async def chat_completions(request: Request):
    """Hume CLM endpoint — receives conversation, returns SSE stream.

    Routes through MiraController (live coaching) or echo-bot based on
    the CLM_MODE env var. Default is "live".
    """
    verify_clm_auth(request)
    body = await request.json()
    if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
        raise HTTPException(status_code=400, detail="Invalid CLM payload: expected {messages: [...]}")
    messages = body.get("messages", [])
    custom_session_id = request.query_params.get("custom_session_id")
    # Frontend (useEuraLocation) appends lat / lon on the CLM URL. Parsed once here,
    # threaded into the ambient-context resolve. Absent/malformed -> None (weather no-op).
    location = _parse_location(request.query_params)

    # 2026-05-26: Log the RAW pre-fallback query param, clearly labeled. The
    # resolved session_id is logged separately in generate_live_response.
    # Logging custom_session_id as "session:" here previously made it look like
    # the propagated session was None when it was just the unset query param.
    logger.info(
        f"CLM request [{CLM_MODE}] — raw custom_session_id={custom_session_id} "
        f"(pre-fallback), messages: {len(messages)}"
    )
    if messages:
        last = messages[-1]
        logger.info(f"  Last ({last.get('role')}): {last.get('content', '')[:100]}")

    if CLM_MODE == "echo":
        generator = generate_echo_response(messages, custom_session_id)
    else:
        generator = generate_live_response(messages, custom_session_id, location=location)
    return StreamingResponse(generator, media_type="text/event-stream")


# ---------------------------------------------------------------------------
# WebSocket sidecar endpoint
# ---------------------------------------------------------------------------


@router.websocket("/ws/{session_id}")
async def websocket_endpoint(websocket: WebSocket, session_id: str):
    await websocket.accept()
    session = sessions.get_or_create(session_id)
    session.websocket = websocket

    # Resolve user_id from JWT token query param (same pattern as hume/sidecar.py)
    token = websocket.query_params.get("token")
    if token and not session.user_id:
        try:
            from api.auth import decode_token

            payload = decode_token(token)
            session.user_id = payload.get("sub") or payload.get("user_id")
            logger.info(f"[{session_id}] Authenticated user: {session.user_id}")
        except Exception as e:
            logger.warning(f"[{session_id}] Token decode failed: {type(e).__name__}: {e}")

    logger.info(f"[{session_id}] Sidecar WebSocket connected (user={session.user_id})")
    await session.send({"type": "agent_ready"})

    try:
        while True:
            message = await websocket.receive()

            if "text" in message:
                try:
                    data = json.loads(message["text"])
                    await handle_inbound(session, data)
                except json.JSONDecodeError:
                    logger.warning(f"[{session_id}] Invalid JSON received")

            elif "bytes" in message:
                await handle_binary(session, message["bytes"])

    except (WebSocketDisconnect, RuntimeError):
        logger.info(f"[{session_id}] Sidecar WebSocket disconnected")
    except Exception as e:
        logger.error(f"[{session_id}] Sidecar WebSocket error: {e}")
    finally:
        # 2026-05-26: Transport cleanup runs FIRST and unconditionally — a
        # disconnect must never block on session-end work (distillation makes
        # LLM + embedding + DB calls). The live CLM path caches controllers in
        # _controllers[user_id] and never attached them to the Session, so
        # historically nothing fired on_session_end() here and cross-session
        # memory silently never accumulated. We now hand session-end off to a
        # bounded background task (_finalize_session_end) AFTER cleanup, so
        # distillation + controller eviction happen without holding this
        # coroutine or delaying reconnect.
        end_user_id = session.user_id
        session.websocket = None
        sessions.remove(session_id)
        if end_user_id:
            _task = asyncio.create_task(_finalize_session_end(end_user_id, session_id))
            _session_end_tasks.add(_task)
            _task.add_done_callback(_session_end_tasks.discard)
