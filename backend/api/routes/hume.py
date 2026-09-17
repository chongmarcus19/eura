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
import re
import secrets
import time
import uuid
from dataclasses import dataclass, field
from typing import Optional

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.responses import StreamingResponse

# Shared session-init ambient context (weather + calendar_season) — the voice door
# here and the text door (conversation.py) resolve it through this one module so both
# behave identically. Board #319 item 6 + both-paths follow-up.
from controller.ambient_context import AMBIENT_BUDGET_SEC, parse_location, refresh_ambient_if_stale

# The camera flag/trail writes and the "did her invoke reach a phone?" resolution. Shared with the
# MCP sim so the two cannot drift — they used to be inline here, where no simulator could reach
# them. See controller/camera_transport.py.
from controller.camera_transport import apply_camera_feedback, settle_camera_invoke  # isort: skip

# Per-turn record (board #127). This file is the emission point because it is the
# only place that sees a whole turn: it owns the latency clock, it holds the
# controller, and it knows when [DONE] is on the wire — which is the only moment a
# record can be written without costing the user a millisecond.
from services.observability import turn_record
from services.observability.turn_record_store import persist_in_background

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Hume EVI"])

CLM_API_KEY = os.getenv("CLM_API_KEY", "")

# CLM_MODE controls which generator serves /chat/completions.
#   "live" (default)  → full Eura coaching loop via MiraController.
#   "echo"            → echo-bot. Zero LLM calls. For frontend/UI dev.
# Toggle via env var on Railway or in backend/.env.
CLM_MODE = os.getenv("CLM_MODE", "live").lower()


def _is_production() -> bool:
    """Read at call time, not import time — tests and Railway set this differently,
    and an import-time snapshot would freeze whichever won the race."""
    return os.getenv("ENVIRONMENT", "").lower() == "production"


def verify_clm_auth(request: Request, body: dict | None = None) -> None:
    """Verify the caller presented our CLM_API_KEY, from the Bearer header or the body `model`.

    Fails CLOSED in production. The old behaviour was to skip the check entirely
    when CLM_API_KEY was unset, which is fine on a laptop and is a wide-open
    endpoint on Railway: a missing or misspelled env var turned Eura's coaching
    pipeline into something anyone who found the URL could drive, on our token
    budget. A missing key in production is a deployment fault, so it reads as one
    instead of quietly serving.

    HOW HUME ACTUALLY AUTHENTICATES — measured on prod, after three wrong guesses:

    Hume calls us with the OpenAI Python SDK (the `x-stainless-*` headers give it
    away), so it ALWAYS sends `Authorization: Bearer <Hume's own key>` — a key we
    do not know and cannot match. Separately, its config's Identifier field is
    forwarded as the payload's `model`, and THAT is where our key arrives. Both are
    present on every turn:

        [CLM-AUTH] matched=none offered=[bearer, body.model] auth_header=yes

    Hence ANY channel may carry it, not first-match-wins: an if/elif chain read the
    header, failed against Hume's key, and never looked at `model`. That single
    ordering bug is what kept Eura mute, not a missing channel.

    Deployment: Railway CLM_API_KEY and Hume's **Identifier** field hold the same
    value; the Model URL is plain `https://api.eura.style/chat/completions`.

    Two channels were tried and are deliberately NOT here. A `?clm_key=` query param
    is refused by Hume at save time AND is attacker-reachable (the app appends params
    to Hume's socket URL and Hume forwards them, which is how `token` and `lat`/`lon`
    arrive). A `/clm/<key>/` path prefix is accepted and displayed by Hume, then
    dropped — it calls the origin. Neither is reinstated: an auth channel nothing
    uses is surface, not flexibility.

    The key still travels in a request body and so is captured by logs in a way it
    would not be in a header we controlled. It is a rotatable shared service
    credential, not a user secret.
    """
    if not CLM_API_KEY:
        if _is_production():
            logger.error("CLM_API_KEY is not set in production — refusing CLM traffic")
            raise HTTPException(status_code=503, detail="CLM auth is not configured")
        return  # No auth configured — dev only

    # ANY channel may carry it — NOT first-match-wins. Hume calls us with the OpenAI
    # Python SDK (the x-stainless-* headers give it away), which ALWAYS attaches
    # `Authorization: Bearer <Hume's own key>`. An if/elif chain therefore read that
    # header, failed the match, and never looked at `model` — where our key actually
    # was. The credential was arriving the whole time; the ordering bug masked it.
    auth_header = request.headers.get("Authorization", "")
    body_model = ""
    if isinstance(body, dict):
        raw_model = body.get("model")
        body_model = raw_model.strip() if isinstance(raw_model, str) else ""

    candidates: list[tuple[str, str]] = []
    if auth_header.startswith("Bearer "):
        candidates.append(("header", auth_header.removeprefix("Bearer ").strip()))
    if body_model:
        candidates.append(("body.model", body_model))

    # Every candidate is compared, and compared the same way — compare_digest, not
    # `!=`, because an early-exit compare against a shared secret leaks its prefix a
    # byte at a time to anyone who can time us. Accepting any-of-N widens which
    # channel may carry the key; it does not widen which key is accepted.
    matched_channel = None
    for name, value in candidates:
        if value and secrets.compare_digest(value, CLM_API_KEY):
            matched_channel = name
            break

    logger.info(
        f"[CLM-AUTH] path={request.url.path} matched={matched_channel or 'none'} "
        f"offered={[n for n, _ in candidates]} "
        f"auth_header={'yes' if auth_header else 'no'} "
        f"query_keys={sorted(request.query_params.keys())} "
        f"header_names={sorted(request.headers.keys())}"
    )

    if not candidates:
        raise HTTPException(status_code=401, detail="Missing CLM credential")
    if not matched_channel:
        raise HTTPException(status_code=401, detail="Invalid CLM token")
    return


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
    # HOW `user_id` was established — one of the sources in `_resolve_turn_user_id_with_source`
    # (`ticket` | `token` | `session`), or None while unstamped. All surviving sources are
    # authoritative (the borrow and dev fallback were deleted in the F2 fix).
    id_source: Optional[str] = None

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

    def live_for_user(self, user_id: str) -> Optional[Session]:
        """The session that actually holds the phone's WebSocket.

        There are TWO Session objects per user and only one of them can talk to the phone:

          - the SIDECAR's, keyed by Hume's chatId — this is the one the phone connected to, and the
            only one with `websocket` set;
          - the CLM's, keyed by the controller's server-minted UUID — created by get_or_create on
            the coaching path, and it has NO socket.

        So anything the coaching path wants to PUSH to the phone (e.g. camera_invoke) must be routed
        through here. Sending on the CLM's own `session` silently drops the message — Session.send
        logs "No WebSocket connected" and returns False, and the feature just quietly doesn't work.
        """
        if not user_id:
            return None
        for s in self._sessions.values():
            if s.is_connected and s.user_id == user_id:
                return s
        return None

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
    "shop_products",
    "auto_snap_request",
    "auto_snap_confirmed",
    "auto_snap_rejected",
    "auto_capture_stable",
    "auto_capture_summary",
}

INBOUND_TYPES = {"mic_muted", "auto_mode"}

BINARY_CAMERA_FRAME = 0x01
BINARY_ADD_TO_CLOSET = 0x02
BINARY_ADD_TO_CONTEXT = 0x03

# ---------------------------------------------------------------------------
# Frame bounds — cost/abuse surface audit finding #1 (board #219).
#
# handle_binary had NO limiter: a connected client could flood frames as fast
# as the socket allowed, each one spawning fire-and-forget CV + reasoner work
# that survives disconnect. These env-var ceilings cap the damage.
# ---------------------------------------------------------------------------

# Reject any binary message above this size before decoding. A 1080p JPEG is
# ~300–500 KB; 5 MB is generous for any legitimate camera frame.
_MAX_FRAME_BYTES = int(os.getenv("EURA_MAX_FRAME_BYTES", str(5 * 1024 * 1024)))

# Per-session frame budget: after this many frames in one sidecar connection,
# further frames are dropped. The capture window is 2–3 s per invocation;
# 30 frames per session is well beyond any real usage pattern.
_SESSION_FRAME_BUDGET = int(os.getenv("EURA_SESSION_FRAME_BUDGET", "30"))

# Per-user in-flight semaphore: only 1 frame may be processing at a time per
# user. A frame that arrives while one is already running is stale (the user
# moved, the camera closed) — dropping it is correct behaviour, not degradation.
_user_frame_locks: dict[str, asyncio.Semaphore] = {}
_session_frame_counts: dict[str, int] = {}


# ---------------------------------------------------------------------------
# Inbound message handlers (frontend → backend)
# ---------------------------------------------------------------------------


async def handle_inbound(session: Session, message: dict) -> None:
    msg_type = message.get("type")

    if msg_type == "mic_muted":
        logger.info(f"[{session.session_id}] Mic {'muted' if message.get('muted') else 'unmuted'}")

    elif msg_type == "auto_mode":
        logger.info(f"[{session.session_id}] Auto-capture {'enabled' if message.get('enabled') else 'disabled'}")

    elif msg_type == "camera_feedback":
        # The flag+trail writes live in controller/camera_transport so the sim writes them too —
        # they used to be inline here, i.e. below the layer the sim enters at, so every simulator
        # had to re-implement them and they drifted. See that module's docstring.
        controller = (await _acquire_live_controller(session.user_id))[0] if session.user_id else None
        if controller is None:
            return
        apply_camera_feedback(
            controller,
            available=bool(message["available"]) if "available" in message else None,
            open=bool(message["open"]) if "open" in message else None,
            declined=bool(message.get("declined")),
            log_tag=session.session_id,
        )

    elif msg_type == "photo_context_settled":
        # A voice-library photo uses the same 0x03 frame path as a camera photo, including the
        # brief Camera Mode needed to start speculative vision before the spoken turn. There is no
        # physical camera sheet to report `open:false`, though, and fabricating that event corrupts
        # the camera trail. Settle only the processing mode; the photo remains the current frame.
        controller = (await _acquire_live_controller(session.user_id))[0] if session.user_id else None
        if controller is not None:
            try:
                controller.set_camera(False)
            except Exception:
                logger.debug(f"[{session.session_id}] Could not settle library photo context", exc_info=True)

    else:
        logger.warning(f"[{session.session_id}] Unknown message type: {msg_type}")


async def handle_binary(session: Session, data: bytes) -> None:
    if len(data) < 2:
        return

    # --- Frame size cap: reject before any decode ---
    if len(data) > _MAX_FRAME_BYTES:
        logger.warning(
            f"[{session.session_id}] Binary frame rejected: {len(data)} bytes exceeds {_MAX_FRAME_BYTES} byte ceiling"
        )
        return

    msg_type = data[0]
    payload = data[1:]

    if msg_type not in (BINARY_CAMERA_FRAME, BINARY_ADD_TO_CLOSET, BINARY_ADD_TO_CONTEXT):
        logger.warning(f"[{session.session_id}] Unknown binary type: {msg_type:#x}")
        return

    # --- Per-session frame budget ---
    sid = session.session_id
    count = _session_frame_counts.get(sid, 0) + 1
    if count > _SESSION_FRAME_BUDGET:
        logger.warning(f"[{sid}] Frame dropped: session budget exhausted ({_SESSION_FRAME_BUDGET} frames)")
        return
    _session_frame_counts[sid] = count

    # --- Per-user in-flight semaphore (capacity 1, drop on contention) ---
    user_id = session.user_id
    if user_id:
        sem = _user_frame_locks.get(user_id)
        if sem is None:
            sem = asyncio.Semaphore(1)
            _user_frame_locks[user_id] = sem
        if sem.locked():
            logger.info(f"[{sid}] Frame dropped: another frame in flight for user {user_id}")
            return
    else:
        sem = None

    if sem:
        await sem.acquire()
    try:
        await _process_binary_frame(session, msg_type, payload)
    finally:
        if sem:
            sem.release()


async def _process_binary_frame(session: Session, msg_type: int, payload: bytes) -> None:
    """Inner handler — called under the per-user semaphore."""
    if msg_type == BINARY_CAMERA_FRAME:
        logger.info(f"[{session.session_id}] Camera frame: {len(payload)} bytes")
        from controller.closet_ingest import spawn_closet_ingest

        spawn_closet_ingest(session, payload)
    elif msg_type == BINARY_ADD_TO_CLOSET:
        logger.info(f"[{session.session_id}] Add to closet: {len(payload)} bytes")
        from controller.closet_ingest import spawn_closet_ingest

        spawn_closet_ingest(session, payload)
    elif msg_type == BINARY_ADD_TO_CONTEXT:
        logger.info(f"[{session.session_id}] Invocation frame (add to context): {len(payload)} bytes")
        from controller.closet_ingest import spawn_invocation_frame

        controller = (await _acquire_live_controller(session.user_id))[0] if session.user_id else None
        spawn_invocation_frame(session, controller, payload)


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


# The card payload — exactly the fields a product card renders, whitelisted rather than passed
# through. Board id 5 P3: the definition moved to services/mart/card_contract.py when the TEXT door
# started sending the same card. Two transports, one contract; the aliases below keep this file's
# call sites unchanged.
from services.look_board.contract import whitelist_look_board  # noqa: E402
from services.mart.card_contract import MAX_SHOP_CARDS as _MAX_SHOP_CARDS  # noqa: E402
from services.mart.card_contract import SHOP_CARD_FIELDS as _SHOP_CARD_FIELDS  # noqa: E402
from services.mart.reference_card import MAX_REFERENCE_CARDS as _MAX_REFERENCE_CARDS  # noqa: E402
from services.mart.reference_card import REFERENCE_CARD_FIELDS as _REFERENCE_CARD_FIELDS  # noqa: E402


async def push_shop_products(session: Optional[Session], products: list, label: str = "") -> bool:
    """Push a shop turn's picks to the phone as ONE message. Returns whether it left; never raises.

    `session` is Optional because the honest answer to "is there a phone attached?" is often no —
    `live_for_user` returns None whenever the sidecar isn't up. Taking None here rather than at
    every call site is what lets the "never raises" promise above actually hold.

    Deliberately NOT the header+items pair `push_outfit` uses. That split earns its keep for
    outfits because an outfit item carries a base64 JPEG — hence the chunking and the 10ms
    spacing between sends. A product carries a URL: the whole list is a couple of KB and it is
    complete the moment the search returns, so there is nothing to stream. More importantly a
    single atomic message cannot half-arrive, so the phone needs no expected-count assembly and
    has no partial state that could strand a spinner. See the PR for the full rationale.
    """
    if session is None or not isinstance(products, list):
        return False
    cards = [
        {k: p.get(k) or "" for k in _SHOP_CARD_FIELDS}
        for p in products[:_MAX_SHOP_CARDS]
        # Titleless/brandless rows would render as an empty card, which is worse than one fewer.
        if isinstance(p, dict) and (p.get("title") or p.get("brand"))
    ]
    if not cards:
        return False
    # WHAT THIS SEARCH WAS. The strip renders "5 I'd look at", which tells the user how many she
    # picked and nothing about what they are — and after two shop turns in a row, the history
    # control offers "2" and "3" with no way to tell which pile is which. The label is the
    # normalised search ("Uniqlo shirts"), so the strip can say what it is showing.
    # Additive: an older client ignores an unknown key.
    payload: dict = {"type": "shop_products", "products": cards}
    if label:
        payload["label"] = label
    return await session.send(payload)


class _SkipPendingPush(Exception):
    """Control-flow marker: the delivery flag is off, so there is nothing to terminate a beat."""


async def push_frame(session: Optional[Session], frame: dict) -> bool:
    """Send one raw frame to a live handset. Returns whether it left; never raises.

    The small-payload sibling of `push_shop_products` / `push_reference_cards`, for signals that
    carry no card list — `shop_pending` and its terminal partner. Same `Optional[Session]` posture
    and for the same reason: the honest answer to "is there a phone attached?" is often no.
    """
    if session is None or not isinstance(frame, dict):
        return False
    try:
        return await session.send(frame)
    except Exception:  # noqa: BLE001 — a signal must never cost the turn
        logger.debug("push_frame failed for %r", frame.get("type"), exc_info=True)
        return False


async def push_reference_cards(session: Optional[Session], cards: list | None) -> bool:
    """Push a coaching turn's reference cards. Returns whether they left; never raises.

    Same `Optional[Session]` posture as `push_shop_products` above and for the same reason —
    "is there a phone attached?" is usually no, and taking the None here is what lets the
    never-raises promise hold at every call site.

    A DIFFERENT MESSAGE TYPE, not a one-item `shop_products`. The phone renders this as the
    lighter treatment (image + name, no price, no CTA), and collapsing the two would make the
    card surface depend on list length to decide what something means. Field set is whitelisted
    from `REFERENCE_CARD_FIELDS`, so the engine's other business cannot leak onto the wire.
    """
    if session is None or not isinstance(cards, list):
        return False
    payload = [
        {k: c.get(k) or "" for k in _REFERENCE_CARD_FIELDS}
        for c in cards[:_MAX_REFERENCE_CARDS]
        # An imageless or nameless card is worse than none — the picture IS the card.
        if isinstance(c, dict) and (c.get("image_url") or "").strip() and (c.get("item_name") or "").strip()
    ]
    if not payload:
        return False
    # ONE message carrying the whole strip, like `shop_products` and for the same reason: the
    # list is complete the moment the lookups return, so there is nothing to stream and no
    # partial state that could leave the strip half-drawn. Order is meaningful — head-to-toe,
    # alternatives adjacent — so the phone renders it as received and does not re-sort.
    return await session.send({"type": "reference_card", "cards": payload})


async def push_look_board(session: Optional[Session], board: dict | None) -> bool:
    """Push one complete coordinated board atomically. Never raises."""
    if session is None:
        return False
    payload = whitelist_look_board(board)
    if payload is None:
        return False
    frame = {"type": "look_board", **payload}
    try:
        pushed = await session.send(frame)
        logger.info(
            "[PIPELINE] stage=look_board_push | slots=%d | bytes=%d | pushed=%s",
            len(payload["slots"]),
            len(json.dumps(frame, separators=(",", ":"))),
            pushed,
        )
        return pushed
    except Exception:
        logger.debug("look_board push failed", exc_info=True)
        return False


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


async def generate_unresolved_refusal():
    """Refuse a turn whose user we cannot name, WITHOUT killing the call.

    A 401 here is the semantically correct status and the operationally wrong one. Hume reads
    any non-2xx from a CLM as a credential failure and tears the whole chat down behind this
    banner, on the phone, in red:

        "The provided API key for language model https://api.eura.style is not valid."

    Measured in production 2026-09-17 17:43:26 — the FIRST CLM turn of a session arrives with
    `query_keys=[]` and no `custom_session_id` in the body, because the app can only name the
    session in a `session_settings` message and Hume dispatches that first turn before it has
    been applied. So the one turn that structurally cannot be resolved was killing every call.

    This yields a well-formed, EMPTY completion instead: no assistant text, no controller, no
    user data touched, no writes. Hume gets a turn that finished and said nothing, the call
    survives, and turn 2 onward — which does carry `custom_session_id` — runs normally.
    """
    yield make_chunk("", finish_reason="stop")
    yield "data: [DONE]\n\n"


async def generate_stream_probe_response(delay_seconds: float = 3.0):
    """Emit two sentences around a known pause for the real Hume TTS spike."""
    yield make_chunk("Navy arrives first.")
    await asyncio.sleep(max(0.25, min(delay_seconds, 10.0)))
    yield make_chunk(" Charcoal arrives second.")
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

# ---------------------------------------------------------------------------
# Revised-transcript detection and suppression
# ---------------------------------------------------------------------------
#
# Hume re-sends one spoken utterance as several CLM POSTs while ASR finalises, and today every
# one of them is answered. Prod 2026-08-31: "...so it's going to be like." was answered with a
# weather reading, then the finished sentence was answered again; a repunctuated question got
# "Already gave you the rundown last turn" — a scold for a transport artifact. See
# `utils/utterance` for the full evidence.
#
# KEYED BY user_id, NOT session_id, because `_controllers` is (see `_get_or_create_controller`) —
# the shared thing a later serialization step has to protect is the per-USER controller, and a
# per-session key would not cover the two POSTs that share one. Hume also mints a fresh chatId on
# every reconnect, so a session key would forget across exactly the reconnect this exists for.
#
_last_utterance: dict = {}

# How long a prior utterance stays eligible to be revised. Observed pairs land 3-7s apart; the
# message-count structural gate keeps the wider window from swallowing genuine new turns.
_REVISION_WINDOW_SEC = 20.0

# One lock per user, NOT per session — `_controllers` is keyed by user_id, so the controller two
# overlapping POSTs share is the per-user one. There was no lock anywhere before this: two turns
# for the same user interleaved at every `await` inside `process_user_request`, which is how a
# revision could reach the FSM while the utterance it revises was still being answered.
#
# WE SERIALIZE, WE DO NOT CANCEL. Cancelling a turn mid-flight is not clean: `asyncio.to_thread`
# is uncancellable (the worker thread finishes and its DB writes land regardless), a cancelled
# turn may already have transitioned the FSM, and a surviving `_pending_shop` task would narrate
# the superseded query a turn later — reproducing the exact bug this exists to kill. Waiting for
# the in-flight turn and THEN superseding costs latency on a rare path and has no torn state.
_user_locks: dict = {}

# A Hume "final" transcript can still be replaced by a longer transcript with the same message
# count. Keep a handle for every response that is ready to speak so the replacement request can
# silence it before its text reaches TTS. This is deliberately a short POST-generation window:
# the controller's normal 3-7s work already absorbs most revisions, while a fixed multi-second
# pre-response debounce would make every healthy turn feel broken.
_utterance_events: dict[tuple[str, str], asyncio.Event] = {}
# Subset of superseded utterances whose replacement was an explicit user cancellation. The old
# controller call is allowed to finish safely, but its unspoken history row must be removed too.
_cancelled_utterances: set[tuple[str, str]] = set()
_RESPONSE_SETTLE_SEC = 0.4

# THE LAST ANSWER WE ACTUALLY PUT ON THE WIRE, per user. Shape:
# {"user_text", "response_text", "finished_at": monotonic, "replays": int}.
#
# Exists for one question the exact-supersede branch could not previously answer: did Hume SPEAK
# the answer we just streamed, or throw it away? See `_replayable_response`.
_last_response: dict[str, dict] = {}

# How soon after our stream closes a duplicate request means "Hume discarded that answer".
#
# MEASURED, prod 2026-09-05. Two slow turns, 11.6s and 8.0s to first chunk, both answered and
# neither spoken: the duplicate arrived 110ms and 113ms after our stream closed, and the app
# logged `hume_assistant_end audioChunks=0` with no `assistant_message` at all on either. Hume
# asks again the instant it drops a response, and no TTS round-trip fits in a tenth of a second —
# so inside this window the honest reading is that nobody heard anything.
#
# Wide enough (1.5s) to cover a slower drop, far short of the several seconds an utterance takes
# to synthesise and play. A genuine repunctuated resend — the case the silence was written for —
# lands while she is still talking or after, which is outside this window and still silenced.
_REPLAY_WINDOW_SEC = 1.5

# Ceiling on replaying the same answer, so a pathological duplicate loop cannot become an echo.
_MAX_REPLAYS = 2


def _note_response_spoken(user_id: str, user_text: str, response_text: str, *, replays: int = 0) -> None:
    """Record that this answer left the building, and when. Never raises.

    `replays` is CARRIED, not reset, when a replay re-stamps the record. An exact revision is the
    same utterance repunctuated, so the record has to move to the new text or the next duplicate
    finds no match — and a fresh record would zero the counter, which is the only thing standing
    between a duplicate loop and an echo.
    """
    if not user_id or not (response_text or "").strip():
        return
    _last_response[user_id] = {
        "user_text": user_text,
        "response_text": response_text,
        "finished_at": time.monotonic(),
        "replays": replays,
    }


def _replayable_response(user_id: str, superseded_text: str) -> str:
    """The answer Hume almost certainly discarded, or "" when it was heard. Never raises.

    THE ASSUMPTION THE SILENCE RESTS ON. `[SUPERSEDE] action=silence kind=exact` returns an empty
    stream because "she has already said her answer out loud; saying it again is the bug". That is
    true of a repunctuated resend arriving mid-utterance. It is exactly inverted on a slow turn:
    there the duplicate exists BECAUSE Hume dropped the response when the user's final transcript
    landed, and answering it with silence is how a 8-second answer becomes no answer at all — the
    prod failure of 2026-09-05, where the reference cards reached the phone and the voice never
    did.

    Distinguishing the two costs one timestamp: a duplicate that arrives inside
    `_REPLAY_WINDOW_SEC` of our stream closing cannot have been spoken, because TTS has not had
    time to happen. Replaying is free — the text is already computed, no model is called — and it
    turns dead air into an answer that is late by about a second.
    """
    try:
        record = _last_response.get(user_id)
        if not isinstance(record, dict):
            return ""
        if record.get("user_text") != superseded_text:
            # A different utterance's answer. Never replay one question's words at another.
            return ""
        if int(record.get("replays") or 0) >= _MAX_REPLAYS:
            return ""
        if (time.monotonic() - float(record.get("finished_at") or 0.0)) > _REPLAY_WINDOW_SEC:
            return ""
        return str(record.get("response_text") or "")
    except Exception:  # noqa: BLE001 — a replay must never cost the turn
        logger.debug("[SUPERSEDE] replay check skipped", exc_info=True)
        return ""


# A deliberately narrow fast lane. These are complete control commands, not words we hunt for
# inside an ordinary request ("stop showing me skinny jeans" is styling feedback, not a cancel).
_EXPLICIT_CANCEL_RE = re.compile(
    r"^\s*(?:"
    r"stop(?:\s+(?:talking|speaking|that|it|now|please))?"
    r"|cancel(?:\s+(?:that|it|please))?"
    r"|never\s*mind"
    r"|forget\s+it"
    r"|(?:do\s+not|don't)\s+bother"
    r")[.!?]*\s*$",
    re.IGNORECASE,
)


def _is_explicit_cancel(text: str) -> bool:
    """Whether the whole utterance is a request to stop the current voice turn."""
    return bool(_EXPLICIT_CANCEL_RE.fullmatch(text or ""))


def _signal_inflight_cancel(user_id: str, id_source: str) -> str | None:
    """Silence this authoritative user's latest CLM answer without cancelling controller work.

    Returns the cancelled utterance text when a live response window existed. Unknown/borrowed
    identity is fail-closed: it may receive the polite acknowledgement, but it cannot discard work
    belonging to another person in a shared fallback bucket.
    """
    if id_source not in AUTHORITATIVE_ID_SOURCES:
        return None
    previous = _last_utterance.get(user_id)
    previous_text = previous.get("text") if isinstance(previous, dict) else None
    if not previous_text:
        return None
    key = (user_id, previous_text)
    event = _utterance_events.get(key)
    if event is None:
        return None
    _cancelled_utterances.add(key)
    event.set()
    return previous_text


def _lock_for(user_id: str):
    lock = _user_locks.get(user_id)
    if lock is None:
        lock = _user_locks[user_id] = asyncio.Lock()
    return lock


def _utterance_event(user_id: str, text: str) -> asyncio.Event:
    key = (user_id, text)
    event = _utterance_events.get(key)
    if event is None:
        event = _utterance_events[key] = asyncio.Event()
    return event


async def _was_superseded_before_speech(user_id: str, text: str) -> bool:
    """Give a just-finished answer one brief chance to be replaced before it reaches Hume TTS."""
    key = (user_id, text)
    event = _utterance_event(user_id, text)
    try:
        await asyncio.wait_for(event.wait(), timeout=_RESPONSE_SETTLE_SEC)
        return True
    except asyncio.TimeoutError:
        return False
    finally:
        _utterance_events.pop(key, None)


def _note_utterance(
    user_id: str,
    id_source: str,
    user_text: str,
    message_count: int,
    session_id: str | None,
) -> tuple[str, str]:
    """Record this turn's utterance and report whether it revises the previous one. Never raises.

    Returns ``(kind, superseded_text)`` — ``("", "")`` when this is a fresh turn, otherwise
    ``exact`` / ``prefix`` / ``similar`` alongside the utterance being revised. The caller needs
    that text to find the stale exchange in `conversation_history`; matching on it rather than
    popping blind is what keeps a concurrent turn's entry from being thrown away.

    TWO CONDITIONS, AND THE FIRST IS STRUCTURAL. A revision is only declared when Hume's `messages`
    array did NOT grow AND the text reads as the same utterance. The count is the strong half: a
    genuinely new turn always appends (that session ran 2 -> 5 -> 8 -> 21), while all four observed
    revision pairs held their count exactly (43/43, 117/117, 114/114, 8/8). The text leg alone
    over-fires on short openers — "Yes." prefixes "Yes, find me some options." — which is why it is
    never consulted on its own.

    A non-authoritative identity is refused outright. `test-user` is a bucket several unresolved
    people share; comparing one person's utterance against another's and calling it a revision is
    how a detector becomes a dropped-speech bug the moment it grows teeth.
    """
    try:
        from utils.utterance import classify_revision

        now = time.monotonic()
        previous = _last_utterance.get(user_id)
        _last_utterance[user_id] = {"text": user_text, "messages": message_count, "at": now}

        if id_source not in AUTHORITATIVE_ID_SOURCES:
            if previous is not None:
                logger.info(
                    f"[SUPERSEDE] skipped=unauthoritative_identity | id_source={id_source} | session={session_id}"
                )
            return "", ""
        if previous is None:
            return "", ""

        age = now - previous["at"]
        if age > _REVISION_WINDOW_SEC:
            return "", ""

        kind, similarity = classify_revision(previous["text"], user_text)
        if not kind:
            return "", ""

        same_count = previous["messages"] == message_count
        logger.info(
            f"[SUPERSEDE] candidate={same_count} kind={kind} sim={similarity:.2f} age_s={age:.1f} "
            f"| messages={previous['messages']}->{message_count} | session={session_id} "
            f"| prev={previous['text'][:60]!r} | curr={user_text[:60]!r}"
        )
        # An exact resend is the same request, so it must not cancel the answer already in
        # flight. Prefix/similar revisions replace the request and still silence stale speech.
        if same_count and kind != "exact":
            stale = _utterance_events.get((user_id, previous["text"]))
            if stale is not None:
                stale.set()
        return (kind, previous["text"]) if same_count else ("", "")
    except Exception:  # noqa: BLE001 — a detector must never cost the turn
        logger.debug("[SUPERSEDE] detector skipped", exc_info=True)
        return "", ""


# Bounded so a hung/slow distillation LLM call can't leak the per-user controller.
_SESSION_END_TIMEOUT_SEC = 30.0

# Board #113 BUG 2. A sidecar drop is not, by itself, the end of a conversation.
# Hume mints a fresh chatId on every reconnect, and the socket also flaps on
# backgrounding / a network blip — so the drop we see here is very often the SAME
# user, mid-sentence, about to reconnect. The live-session check below was the only
# thing standing between that blip and a full teardown, and it raced the reconnect
# handshake: the finalize task is scheduled the instant the old socket closes, and
# the new one has not connected yet, so the check sees nobody and we end a session
# the user is still in. That cancels whatever the controller has in flight — the
# async shop search dies with cancelled=True and the products she just promised
# ("let me pull a few options — one sec") never arrive — and evicts the controller,
# so the reconnected turn answers from a blank one.
#
# So wait out a reconnect window before committing. The check then runs against a
# settled world instead of racing. Cost is a delay on the genuine-hangup path, where
# nothing is waiting on it (distillation is already detached). 0 disables the wait.
_SESSION_END_GRACE_SEC = float(os.getenv("EURA_SESSION_END_GRACE_SEC", "10"))


async def _finalize_session_end(user_id: str, sidecar_session_id: str) -> None:
    """Background session-end: distill the session + evict the per-user controller.

    Runs AFTER transport cleanup (the WS finally removes the session first), so a
    slow/hung distillation never blocks disconnect or controller reuse. Guards:

      - Waits _SESSION_END_GRACE_SEC first, so a reconnect blip is not read as a
        hangup (board #113 BUG 2 — see that constant).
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
    if _SESSION_END_GRACE_SEC > 0:
        await asyncio.sleep(_SESSION_END_GRACE_SEC)

    # The disconnecting session was already removed from the manager before this
    # task was scheduled, so any remaining connected session is a *different* one
    # — including one that connected during the grace window above.
    if any(s.is_connected and s.user_id == user_id for s in sessions._sessions.values()):
        logger.info(f"[PIPELINE] stage=session_end | user={user_id} | skipped=another_live_session")
        return

    # Drain fire-and-forget ingest tasks so lingering CV work does not survive
    # disconnect and bill us for frames nobody will see the result of.
    from controller.closet_ingest import drain_ingest_tasks

    await drain_ingest_tasks()
    _user_frame_locks.pop(user_id, None)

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
        # H4 (audit): remember the Hume chat_id so account deletion can reach it.
        # `sidecar_session_id` IS Hume's chatId (frontend appends it on the sidecar
        # URL after chat_metadata arrives). Record even when distillation failed —
        # the chat exists at the vendor regardless of whether our own session-end
        # finished successfully. Fully wrapped: chat-tracking must never take down
        # session-end cleanup, and the record helper is already logger-and-continue.
        try:
            from services.hume.chat_purge import record as _record_hume_chat_id
            from services.storage.closet_db import ClosetDatabase as _CD

            _record_hume_chat_id(_CD(), user_id, sidecar_session_id)
        except Exception:
            logger.debug("[H4] hume chat_id record skipped", exc_info=True)

        _controllers.pop(user_id, None)
        # Same lifetime as the controller they describe. Both are keyed by user_id and neither
        # had an eviction point, so on a long-running Railway process they would grow one entry
        # per user forever — a slow leak, and a stale last-utterance could in principle be
        # compared against a turn from a session hours later (the 20s window makes that
        # harmless in practice, but the dict growth is not).
        _last_utterance.pop(user_id, None)
        _last_response.pop(user_id, None)
        _user_locks.pop(user_id, None)
        for key in [key for key in _utterance_events if key[0] == user_id]:
            _utterance_events.pop(key, None)
        for key in [key for key in _cancelled_utterances if key[0] == user_id]:
            _cancelled_utterances.discard(key)


def _get_mira_controller_class():
    """Lazy import of MiraController. Cached after first call."""
    global _MiraController
    if _MiraController is None:
        from controller.mira_controller import MiraController

        _MiraController = MiraController
    return _MiraController


def _new_controller(user_id: str, session_id: str | None = None):
    """Construct the production voice controller without publishing it live."""
    MiraController = _get_mira_controller_class()
    controller = MiraController(
        user_id=user_id,
        session_id=session_id or str(uuid.uuid4()),
        modality="voice",
    )
    controller.init_fsm()

    async def _deliver_shop(frame: dict) -> bool:
        live = sessions.live_for_user(user_id)
        if live is None:
            return False
        return await live.send(frame)

    controller._shop_deliver = _deliver_shop

    # The thinking-ack sender. Same `live_for_user` posture and the same reason as _deliver_shop
    # above: the CLM's own Session carries no websocket, and sending on it drops the frame on the
    # floor — the camera_invoke bug. Goes through `push_frame` rather than `live.send` so a dead
    # socket is a False, never a raised exception inside the coaching path.
    async def _deliver_ack(frame_type: str, payload: dict) -> bool:
        return await push_frame(sessions.live_for_user(user_id), {"type": frame_type, **payload})

    controller._ack_deliver = _deliver_ack

    # The reference-card strip, for the turns that resolve it BEHIND the response instead of in
    # front of it (`MiraController._schedule_reference_cards`). Same `live_for_user` posture and
    # the same reason as the two senders above — the CLM's own Session carries no websocket — and
    # it goes through `push_reference_cards` so the deferred strip is whitelisted, capped and
    # shaped by exactly the code the inline push below uses. One wire format, one filter.
    async def _deliver_cards(cards: list) -> bool:
        return await push_reference_cards(sessions.live_for_user(user_id), cards)

    controller._card_deliver = _deliver_cards

    async def _deliver_look_board(board: dict) -> bool:
        return await push_look_board(sessions.live_for_user(user_id), board)

    controller._look_board_deliver = _deliver_look_board
    return controller


def _get_or_create_controller(user_id: str, session_id: str | None = None):
    """The per-user controller, created on first use.

    Cached by USER_ID, not session_id — Hume mints a fresh chatId on every reconnect, and keying on
    that would spawn a new controller each time and lose all in-session state.

    Both doors into a session call this: a spoken turn (the CLM path) and an EXPLICIT-INVOCATION
    camera frame (``handle_binary``/``0x03``). The camera door matters — a user can show Eura a
    photo before ever speaking, and a plain ``_controllers.get()`` would hand back None there and
    silently drop the frame, leaving her to answer about a photo she never received.

    ``session_id`` is only consulted when creating; a server-minted UUID is the norm (see
    `_finalize_session_end`), so callers with nothing meaningful to pass can omit it.
    """
    cached = _controllers.get(user_id)
    if cached is not None:
        return cached

    controller = _new_controller(user_id, session_id)
    _controllers[user_id] = controller
    return controller


async def _acquire_live_controller(
    user_id: str,
    session_id: str | None = None,
    *,
    id_source: str = "session",
) -> tuple[object, str, str, float]:
    """One atomic door for CLM and camera, with live-controller precedence."""
    started = time.monotonic()
    async with _lock_for(user_id):
        cached = _controllers.get(user_id)
        if cached is not None:
            from services.voice.preparation import registry

            await registry.invalidate(user_id, reason="live_controller_exists")
            return cached, "reused", "live_won", round((time.monotonic() - started) * 1000, 1)

        prepare_outcome = "identity_not_authoritative"
        entry = None
        if id_source in AUTHORITATIVE_ID_SOURCES:
            from services.voice.preparation import registry

            wait_seconds = max(0.0, float(os.getenv("EURA_VOICE_PREPARE_ADOPT_WAIT_SEC", "0.15")))
            entry, prepare_outcome = await registry.consume(user_id, wait_seconds=wait_seconds)
        if entry is not None:
            controller = entry.controller
            _controllers[user_id] = controller
            return controller, "prepared", prepare_outcome, round((time.monotonic() - started) * 1000, 1)

        controller = _new_controller(user_id, session_id)
        _controllers[user_id] = controller
        return controller, "new", prepare_outcome, round((time.monotonic() - started) * 1000, 1)


async def prepare_voice_controller(user_id: str, *, location: str | None = None) -> tuple[object, dict[str, str]]:
    """Build and fully warm a controller without publishing a live session."""
    if user_id in _controllers:
        raise RuntimeError("live controller already exists")
    controller = _new_controller(user_id)
    manifest = await controller.await_session_prewarm()
    if location:
        try:
            await asyncio.wait_for(
                refresh_ambient_if_stale(controller, user_id, location=location),
                timeout=AMBIENT_BUDGET_SEC,
            )
            manifest["ambient"] = "success"
        except TimeoutError:
            manifest["ambient"] = "timeout"
        except Exception:
            manifest["ambient"] = "error"
    else:
        manifest["ambient"] = "skipped"
    if user_id in _controllers:
        raise RuntimeError("live controller won during preparation")
    return controller, manifest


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


# Hume injects an INSTRUCTION to the assistant when a chat opens ("Speak your greeting to the
# user"). It's a machine phrase, and it arrives as the ENTIRE message — so it's matched as one,
# anchored at the front.
#
# It used to be an unanchored substring test, and one of the patterns was the bare phrase "say
# hello". So any real sentence containing it — "should I say hello to my ex in this?" — skipped the
# ENTIRE controller and got the canned greeting back. She didn't answer badly; she never ran. That
# is a substring taking a judgement away from the model and getting it wrong, which is the same
# shape as the garment-noun regex we deleted in #383.
#
# Bias is deliberately toward MISSING: a miss costs ~1.5s and she greets the user properly anyway,
# whereas a false hit throws their actual sentence on the floor.
_HUME_GREETING_PATTERNS = (
    "speak your greeting to the user",
    "speak your greeting",
    "greet the user",
    "introduce yourself",
    "say hello to the user",
)

# Private client turn used after the prerecorded onboarding beats hand off to
# the first live Hume session. Keeping the exact copy here makes Hume synthesize
# it through the same reliable native voice path as every later response, while
# bypassing the controller so it cannot reinterpret or rephrase Q1.
_FIRST_SESSION_OPENER_MARKER = "[[eura:first-session-opener]]"
_FIRST_SESSION_OPENER_TEXT = "Let's get to know your style a little better. What do you usually throw on most days?"


def _client_owns_opener(query_params) -> bool:
    """Is the phone already speaking an opener of its own on this connect?

    Affirmative-only on purpose. `first_session=0` is the phone saying NO, and
    truthiness on a query-param string reads every non-empty value as yes — which
    would silence a greeting the user was supposed to hear, on a path where the
    only symptom is a session that opens with nothing.
    """
    return (query_params.get("first_session") or "").strip().lower() in {"1", "true"}


def _is_hume_greeting_instruction(text: str) -> bool:
    """Is this Hume's own chat-start instruction, rather than something a human said?"""
    # Hume normally sends the instruction as the entire message. On a physical
    # device it can later prepend that same instruction to the user's actual
    # transcript (for example, ``Speak your greeting to the user. Hello.``).
    # A prefix match silently discarded those real turns. Ignore only harmless
    # terminal punctuation and require the whole normalized message to match.
    normalized = text.lower().strip().strip("\"'")
    normalized = re.sub(r"[\s.!?]+$", "", normalized)
    return normalized in _HUME_GREETING_PATTERNS


# The instruction glued to the front of real speech. Hume re-issues the SAME user
# message, growing, for as long as no assistant turn commits to the chat history —
# so once the greeting turn returns silence, every later utterance arrives as
# ``Speak your greeting to the user. Oh no hello Hello hello.`` A production trace
# (2026-08-27, session 453000ef) spent 32 seconds and four turns in that state: the
# controller was classifying and answering the INSTRUCTION rather than the user, and
# the glued text also defeats `classify_chat_type`'s no-LLM fast path, so each of
# those turns paid a full 3.6-5.2s pipeline. The user hears nothing, keeps talking,
# barges in, and the loop feeds itself.
#
# Requiring a sentence boundary after the pattern is what keeps this safe. Hume always
# emits one ("...to the user. Oh no."); a human saying "introduce yourself to my
# friends" has none and is left completely alone. Unlike the old prefix MATCH, a false
# hit here drops only the leading clause instead of the whole utterance.
_GREETING_PREFIX_RE = re.compile(
    r"^\s*[\"\']?\s*(?:" + "|".join(re.escape(p) for p in _HUME_GREETING_PATTERNS) + r")\s*[.!?,]+\s+",
    re.IGNORECASE,
)


def _strip_greeting_instruction(text: str) -> str:
    """Drop Hume's chat-start instruction when it is glued to real speech.

    Returns the remainder — ``""`` when the message was nothing but the
    instruction, which the caller reads as "suppress this turn".
    """
    prev = None
    out = text
    while prev != out:
        prev = out
        out = _GREETING_PREFIX_RE.sub("", out, count=1)
    return out.strip()


# The phone injects this synthetic user turn when a photo reaches the sidecar. Hume can later
# prepend that already-consumed turn to the person's real follow-up, exactly as it does with its
# greeting instruction. If it survives, the classifier sees "take a look" again and starts a
# second outfit analysis (and a second thinking ack) instead of hearing the follow-up.
_PHOTO_HANDOFF_PREFIX_RE = re.compile(
    r"^\s*here\s*(?:—|-)?\s*take\s+a\s+look\s+at\s+this\s*[.!?]+\s+(?=\S)",
    re.IGNORECASE,
)


def _strip_consumed_photo_handoff(text: str) -> str:
    """Remove a glued synthetic photo handoff, but preserve the standalone invocation turn."""
    return _PHOTO_HANDOFF_PREFIX_RE.sub("", text, count=1).strip()


def _log_turn_latency(
    *,
    session_id: str | None,
    path: str,
    t_start: float,
    t_controller: float | None,
    t_first_chunk: float | None,
    words: int,
    record: "turn_record.TurnRecord | None" = None,
) -> None:
    """One line per CLM turn, splitting the server-side cost into its parts.

    Read it against the phone's own [LATENCY] line (useHumeEVI): together they account for the
    whole silence the user sits in. The split that matters:

      controller_ms   — our thinking. Model, prompt size, tool calls, DB. Ours to fix.
      first_chunk_ms  — request in -> first token out. controller_ms plus setup.
      drip_ms         — first chunk -> [DONE]. The 20ms-per-word sleep in the stream loop below.
                        Hume concatenates the whole SSE stream into ONE utterance, so if that
                        holds, every millisecond here is latency bought for nothing. This number
                        exists to prove or kill that.
      total_ms        — everything Hume waited on us for.

    `record` (board #127): the per-turn record takes the SAME four numbers from
    the SAME computation, rather than measuring them again. Extending this
    function instead of adding a second timing site is deliberate — two clocks on
    one path is how a log and a table start disagreeing about the same turn.
    """
    now = time.monotonic()
    ms = lambda a, b: round((b - a) * 1000, 1) if a is not None and b is not None else None  # noqa: E731
    timings = {
        "controller_ms": ms(t_start, t_controller),
        "first_chunk_ms": ms(t_start, t_first_chunk),
        "drip_ms": ms(t_first_chunk, now),
        "total_ms": ms(t_start, now),
    }
    logger.info(
        f"[LATENCY] stage=clm_turn | path={path} | session={session_id} | words={words} | "
        f"controller_ms={timings['controller_ms']} | first_chunk_ms={timings['first_chunk_ms']} | "
        f"drip_ms={timings['drip_ms']} | total_ms={timings['total_ms']}"
    )
    if record is not None:
        record.note(path=path, words=words, timings=timings)


def _resolve_turn_user_id(token: str | None, custom_session_id: str | None, voice_ticket: str | None = None) -> str:
    """The user this CLM turn belongs to. See `_resolve_turn_user_id_with_source` for the order."""
    return _resolve_turn_user_id_with_source(token, custom_session_id, voice_ticket=voice_ticket)[0]


# Every surviving resolution source is authoritative — the borrow and dev fallback have been
# deleted (F2). The cascade now raises 401 rather than guessing.
AUTHORITATIVE_ID_SOURCES = frozenset({"ticket", "token", "session"})


def _resolve_turn_user_id_with_source(
    token: str | None,
    custom_session_id: str | None,
    voice_ticket: str | None = None,
) -> tuple[str, str]:
    """Which user does this CLM turn belong to, and how sure are we? (audit F2)

    Returns ``(user_id, source)`` where source is ``ticket`` | ``token`` | ``session``.
    Every source is authoritative — guessing paths (borrow, dev fallback) have been
    deleted as of the F2 fix.

    The answer is load-bearing far beyond the reply: heard-item extraction and
    session distillation run on every turn and WRITE under this user_id, so a
    wrong resolution is silent cross-user data corruption, not just a wrong
    answer. Resolution order:

      1. Voice ticket — a short-lived opaque token minted by /voice/hume-token,
         resolved against the voice_tickets DB table. Purpose-built for this
         path: no JWT in Hume's logs, no borrow guessing.
      2. JWT on the CLM query params — authoritative. Same validation as the
         sidecar door (decode_token: signature + expiry), same claim order
         (sub, then user_id).
      3. The sidecar session matching Hume's custom_session_id.
      4. Unresolved — refuse the turn rather than guess.
    """
    from services.voice.voice_ticket import resolve_voice_ticket

    if voice_ticket:
        ticket_user = resolve_voice_ticket(voice_ticket)
        if ticket_user:
            return ticket_user, "ticket"
        logger.warning("[SEC1] voice_ticket present but invalid/expired — falling through")

    if token:
        try:
            from api.auth import decode_token

            payload = decode_token(token)
            token_user = payload.get("sub") or payload.get("user_id")
            if token_user:
                return token_user, "token"
            logger.warning("[SEC1] CLM token valid but carries no user claim — falling through to session match")
        except Exception as e:
            logger.warning(f"[SEC1] CLM token rejected ({type(e).__name__}) — falling through to session match")

    if custom_session_id:
        matching = sessions.get(custom_session_id)
        if matching and matching.user_id:
            return matching.user_id, "session"

    logger.error(
        "[SEC1] CLM turn completely unresolved (session=%s) — no ticket, no token, no session match. "
        "Refusing the turn.",
        custom_session_id,
    )
    raise HTTPException(
        status_code=401,
        detail="Voice identity could not be resolved",
        headers={"X-Error-Code": "VOICE_IDENTITY_UNRESOLVED"},
    )


async def generate_live_response(
    messages: list[dict],
    custom_session_id: str | None,
    location: str | None = None,
    token: str | None = None,
    voice_ticket: str | None = None,
    client_owns_opener: bool = False,
    clm_session_id_source: str = "unknown",
):
    """Route through MiraController — real Eura coaching.

    Hume's CLM protocol: the entire SSE stream becomes ONE TTS utterance.
    No progress/filler messages — they'd concatenate with the real response
    and the user would hear "Give me a sec. Hey what are we working on?"
    as one sentence. Just wait for the controller and stream the result.

    location is a "lat,lon" string parsed from the CLM query params (or None),
    used to resolve weather/season ambient context for the coaching rules.
    token is the user's JWT from the CLM query params (or None — the shipping
    app doesn't send one yet); see _resolve_turn_user_id.

    client_owns_opener says the phone is already speaking an opener of its own
    (the onboarding beats' session_opener.mp3) and we must not talk over it. It is
    a client-asserted HINT, not a fact — it decides only whether we voice the
    greeting turn, never anything that gates data.
    """
    # Latency clock. Starts the moment Hume hands us the turn and is read at three points below:
    # the controller returning, the first chunk hitting the wire, and [DONE]. The span up to the
    # first chunk is ours to optimise; the span after it is the deliberate word drip (see the log).
    _t_start = time.monotonic()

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

    # The iOS bundled player is reliable for the short onboarding beats but
    # repeatedly stalls on the final opener on physical devices. Deliver that
    # one line through Hume's live TTS path after the beat overlay releases the
    # speaker. This marker is exact-match and never reaches the controller.
    if user_text.strip().lower() == _FIRST_SESSION_OPENER_MARKER:
        _t_first_chunk = time.monotonic()
        yield make_chunk(_FIRST_SESSION_OPENER_TEXT, finish_reason="stop")
        yield "data: [DONE]\n\n"
        _log_turn_latency(
            session_id=custom_session_id,
            path="first_session_opener",
            t_start=_t_start,
            t_controller=None,
            t_first_chunk=_t_first_chunk,
            words=len(_FIRST_SESSION_OPENER_TEXT.split()),
        )
        return

    # Fast path: intercept Hume's greeting instruction. Hume sends
    # "Speak your greeting to the user" on chat start — skip the full
    # classification pipeline (~1.5s) and say nothing.
    #
    # ALWAYS suppressed now, not just when client_owns_opener (board
    # first-session-coaching #3/#8, CD: "remove the greeting bubble entirely
    # from BOTH voice and text interactions — it adds nothing"). Previously a
    # non-onboarding connect got a manufactured "Hey! What are we working on
    # today?" here; that line is gone. An empty stream is protocol-shaped:
    # make_chunk("") emits `delta: {}`, which is already how every response on
    # this path terminates, so the mic just opens ready and she waits for the
    # user to actually say something.
    #
    # client_owns_opener is kept as a parameter (still computed and passed by
    # the caller) purely so a session mid-onboarding, where the phone is about
    # to play its own session_opener.mp3, is distinguishable from a plain
    # return-to-Live in the latency log below — the suppression itself no
    # longer branches on it.
    if _is_hume_greeting_instruction(user_text):
        _t_first_chunk = time.monotonic()
        yield make_chunk("", finish_reason="stop")
        yield "data: [DONE]\n\n"
        _log_turn_latency(
            session_id=custom_session_id,
            path="greeting_suppressed" if client_owns_opener else "greeting_suppressed_no_hint",
            t_start=_t_start,
            t_controller=None,
            t_first_chunk=_t_first_chunk,
            words=0,
        )
        return

    # ...and the same instruction when it arrives welded to real speech. Suppressing the
    # greeting turn means no assistant message enters Hume's history, so Hume keeps the
    # user message OPEN and grows it: every following utterance reaches us still carrying
    # the instruction. Answering that text answers Hume, not the user. Strip it and let
    # only what the person actually said reach the controller. See _strip_greeting_instruction.
    _deglued = _strip_greeting_instruction(user_text)
    if _deglued != user_text:
        logger.info(
            f"[GREETING_PREFIX] stripped Hume chat-start instruction | session={custom_session_id} | "
            f"kept={_deglued[:60]!r}"
        )
        user_text = _deglued

    _without_photo_handoff = _strip_consumed_photo_handoff(user_text)
    if _without_photo_handoff != user_text:
        logger.info(
            f"[PHOTO_HANDOFF_PREFIX] stripped consumed invocation | session={custom_session_id} | "
            f"kept={_without_photo_handoff[:60]!r}"
        )
        user_text = _without_photo_handoff

    user_id, _id_source = _resolve_turn_user_id_with_source(token, custom_session_id, voice_ticket=voice_ticket)

    # STOP/CANCEL IS TRANSPORT CONTROL, NOT A COACHING QUESTION. Do this before the controller
    # acquisition and its per-user lock: the safe compromise is to let stateful work finish in the
    # background, mark its answer unspoken, and acknowledge immediately. We intentionally do not
    # cancel `process_user_request` — worker threads and partial FSM/history writes are not
    # transaction-safe. Arbitrary task replacement remains serialized; this lane is only for a
    # small set of unmistakable cancellation commands.
    if _is_explicit_cancel(user_text):
        cancelled_text = _signal_inflight_cancel(user_id, _id_source)
        logger.info(
            "[VOICE_CANCEL] action=acknowledge signalled=%s id_source=%s session=%s",
            bool(cancelled_text),
            _id_source,
            custom_session_id,
        )
        _t_first_chunk = time.monotonic()
        response_text = "Okay."
        yield make_chunk(response_text)
        yield make_chunk("", finish_reason="stop")
        yield "data: [DONE]\n\n"
        _log_turn_latency(
            session_id=custom_session_id,
            path="explicit_cancel",
            t_start=_t_start,
            t_controller=None,
            t_first_chunk=_t_first_chunk,
            words=1,
        )
        return

    # REVISED-TRANSCRIPT DETECTION.
    #
    # Placed AFTER the greeting strip so the text compared is what the person said, and after
    # identity resolution so the key is the same user_id `_controllers` uses. The detector runs
    # unconditionally and logs; only the ACTION below is flag-gated. See `_last_utterance`.
    _revision, _superseded_text = _note_utterance(user_id, _id_source, user_text, len(messages), custom_session_id)
    if _id_source in AUTHORITATIVE_ID_SOURCES:
        _utterance_event(user_id, user_text)

    # The voice path was the ONLY route family with no limiter — auth, bridge_tts,
    # color_analysis, conversation and onboarding all have one. Every turn here is a
    # full pipeline run (a measured 3-photo batch was 210k tokens, one verdict call
    # 13k), the caller is Hume rather than the phone, so an IP-based limit would
    # lump every user into one bucket, and nothing else stands between a client
    # stuck in a retry loop and the token bill.
    #
    # 30/min is deliberately far above conversation: a person speaks maybe 10-20
    # turns a minute, so this catches runaway loops without ever touching a real
    # conversation. It is a fuse, not a quota.
    #
    # IN-MEMORY ON PURPOSE. `is_rate_limited` tries PostgreSQL first and only falls
    # back to memory on failure — a blocking DB round-trip, inside an async
    # generator, on the path with a first-token budget. It stalls the event loop for
    # every concurrent turn, not just this one, and tests/test_turn_record.py caught
    # exactly that (a turn went from <0.3s to 1.05s). A fuse does not need to be
    # shared across workers: a retry loop hammers ONE process and is stopped there.
    # Called rather than adding a memory_only flag to api/auth.py, which is a
    # do-not-modify-without-asking file.
    from api.auth import rate_limiter  # lazy, like every other api.auth use here

    is_limited, _, _ = rate_limiter._mem_check(f"clm_turn:{user_id}", limit=30, window_seconds=60)
    if is_limited:
        logger.warning(f"[RATE] CLM turn limit hit for user={user_id} — refusing this turn")
        yield make_chunk("Give me a moment to catch up.", finish_reason="stop")
        yield "data: [DONE]\n\n"
        return

    # Resolve session_id. Reuse the cached controller's session_id when we
    # have one so memory writes (raw_session_logs, closet_items heard rows,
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
        # Record HOW we got it. A `borrow` or `fallback` stamp is a guess, and the sidecar door
        # needs to know that to let the real phone reclaim its own session (see websocket_endpoint).
        session.id_source = _id_source

    # Per-turn record opens HERE — the first line at which both ids are known, and
    # still ahead of the controller, so every producer downstream (intent
    # classifier, knowledge selector, persona client) finds an open turn to write
    # into. Held in a LOCAL: producers reach it through a ContextVar, but this
    # generator reads it back from `_record` at the bottom, because an async
    # generator's later asend() calls are not guaranteed to run in the context the
    # first one set. Nothing between here and [DONE] awaits on it.
    _record = turn_record.begin_turn(session_id=session_id, user_id=user_id, path="live")
    turn_record.note(user_text=user_text)

    # THE TWO IDS THE PHONE HOLDS, WRITTEN DOWN. Neither is a key to anything we store:
    # `session_id` above is the CONTROLLER's UUID (see the resolve block — the cached
    # controller wins so reconnects do not fragment memory), while the phone only ever
    # knows Hume's chatId, and the logical turn id it receives on a `thinking_ack` frame
    # (controller/ack_transport.py) is `chatId:messageCount`. So a report from a device —
    # "that turn was wrong" — could name a turn we had no way to look up. Recording both
    # here closes that, in `payload` rather than a column because nothing filters or joins
    # on them (turn_record's promotion rule, migration 053).
    #
    # Computed ONCE and reused for the ContextVar below rather than formatted twice: two
    # copies of this string is exactly how the stored id and the delivered id drift apart,
    # and a join key that is subtly wrong is worse than no join key.
    _logical_turn_id = f"{custom_session_id or session_id}:{len(messages)}"
    turn_record.note(hume_chat_id=custom_session_id, logical_turn_id=_logical_turn_id)

    # Cache controllers by USER_ID, not session_id. Hume creates a new
    # chatId on every reconnect, which would create a new controller and
    # lose all in-session state (FSM, conversation history, coaching context).
    controller, controller_status, prepare_outcome, controller_create_ms = await _acquire_live_controller(
        user_id,
        session_id,
        id_source=_id_source,
    )
    turn_record.note(
        id_source=_id_source,
        clm_session_id_source=clm_session_id_source,
        controller=controller_status,
        controller_create_ms=controller_create_ms,
        prepare_outcome=prepare_outcome,
    )

    # SUPERSEDE A REVISED TRANSCRIPT. Two shapes, because they are two different mistakes.
    #
    # EXACT — Hume re-sent the same sentence, repunctuated. She has already said her answer out
    # loud; saying it again is the bug. Return an empty stream, which is protocol-shaped here (the
    # greeting suppression above returns exactly this) and reaches the user as silence, not as a
    # second utterance. This is also what killed "Already gave you the rundown last turn": the
    # model was reacting to a duplicate it had no way to know was a transport artifact.
    #
    # PREFIX / SIMILAR — the user FINISHED a sentence she already answered half of. The answer she
    # gave is now wrong ("...so it's going to be like." -> a weather reading), and leaving it in
    # history is what let the next answer inherit its 95-degree assumption. Drop that exchange and
    # answer the completed thought. Guarded on the recorded `user` text matching, the same guard
    # `resolve_pending_shop_for_harness` uses before rewriting a history entry.
    # Read at CALL time, not import time, so the flag can be flipped in a test or a shell without
    # a reimport — the same discipline `_shop_enabled()` uses in the coaching prompt.
    import utils.config as _cfg

    if _revision:
        _history = getattr(controller.state, "conversation_history", None) or []
        if _revision == "exact":
            # DID HUME SPEAK THE LAST ANSWER, OR DROP IT? Silence is right for the first and
            # catastrophic for the second — it is how a slow turn becomes no turn. The timestamp
            # answers it; `_replayable_response` carries the measurement.
            _replay = _replayable_response(user_id, _superseded_text)
            if _replay:
                _replays_so_far = int((_last_response.get(user_id) or {}).get("replays") or 0)
                logger.info(
                    f"[SUPERSEDE] action=replay kind=exact | session={session_id} | "
                    f"words={len(_replay.split())} | reason=previous_answer_never_spoken"
                )
                _utterance_events.pop((user_id, user_text), None)
                _replay_words = _replay.split(" ")
                _t_first_chunk = None
                for i, word in enumerate(_replay_words):
                    if _t_first_chunk is None:
                        _t_first_chunk = time.monotonic()
                    yield make_chunk(word if i == 0 else f" {word}")
                yield make_chunk("", finish_reason="stop")
                yield "data: [DONE]\n\n"
                # Re-stamp: if THIS one is dropped too, the next duplicate is inside the window
                # again and `_MAX_REPLAYS` is what stops the loop.
                _note_response_spoken(user_id, user_text, _replay, replays=_replays_so_far + 1)
                _log_turn_latency(
                    session_id=session_id,
                    path="superseded_exact_replay",
                    t_start=_t_start,
                    t_controller=None,
                    t_first_chunk=_t_first_chunk,
                    words=len(_replay_words),
                )
                turn_record.note(superseded="exact_replay", response_text=_replay)
                persist_in_background(_record)
                return
            logger.info(f"[SUPERSEDE] action=silence kind=exact | session={session_id}")
            _utterance_events.pop((user_id, user_text), None)
            _t_first_chunk = time.monotonic()
            yield make_chunk("", finish_reason="stop")
            yield "data: [DONE]\n\n"
            _log_turn_latency(
                session_id=session_id,
                path="superseded_exact",
                t_start=_t_start,
                t_controller=None,
                t_first_chunk=_t_first_chunk,
                words=0,
            )
            # THE TURN RECORD IS ALREADY OPEN. `begin_turn` ran above, and every other exit from
            # this generator reaches `persist_in_background(_record)` at the bottom — returning
            # without it would drop the record on the floor for exactly the turn class this
            # feature exists to measure. Noted as its own path so a superseded turn is
            # distinguishable in the table from a turn that simply said nothing.
            turn_record.note(superseded="exact")
            persist_in_background(_record)
            return
        if _history and _history[-1].get("user") == _superseded_text:
            _history.pop()
            logger.info(f"[SUPERSEDE] action=dropped_stale_exchange kind={_revision} | session={session_id}")
        else:
            logger.info(f"[SUPERSEDE] action=none kind={_revision} reason=history_moved_on | session={session_id}")

    # Proactive ambient context (board #319 item 6 / audit Cluster A). Resolves
    # weather + calendar_season into state.context so the coaching rules that READ
    # them (mira_controller.py outfit scoring + coaching prompt) stop seeing the
    # static "mild"/"current" defaults. Resolves on the first turn and re-resolves
    # after 30 min; a no-op within the window. Silent + non-fatal.
    #
    # Budgeted, because it sits AHEAD of the controller on the response path and wraps a live
    # weather call whose own httpx timeout is 10s — on a slow upstream that is ten seconds of
    # silence on the first turn of a session, before Eura has begun to think. The module's
    # contract makes the budget safe: it "never raises — ambient context is a silent enhancement,
    # not a gate", so a timeout lands in exactly the state a failure already lands in (defaults
    # stay, the turn proceeds). Refreshed every 30 min anyway, so a skipped resolve self-heals.
    _ambient_started = time.monotonic()
    _ambient_outcome = "fresh_or_cached"
    try:
        await asyncio.wait_for(
            refresh_ambient_if_stale(controller, user_id, location=location),
            timeout=AMBIENT_BUDGET_SEC,
        )
    except TimeoutError:  # asyncio.TimeoutError is an alias of the builtin on 3.11+
        _ambient_outcome = "timeout"
        logger.warning(f"[{session_id}] Ambient context exceeded {AMBIENT_BUDGET_SEC}s — proceeding without it")
    except Exception:
        _ambient_outcome = "error"
        logger.warning(f"[{session_id}] Ambient context failed — proceeding without it", exc_info=True)
    turn_record.note(
        ambient_ms=round((time.monotonic() - _ambient_started) * 1000, 1),
        ambient_outcome=_ambient_outcome,
    )

    # 2026-05-26: [PIPELINE] Stage 1 — session init. controller=new on first turn /
    # cold start; controller=reused on subsequent turns + Hume reconnects (cached
    # by user_id, so a fresh Hume chatId does not fragment the session).
    logger.info(
        f"[PIPELINE] stage=session_init | session={session_id} | user={user_id} | "
        f"controller={controller_status} | modality=voice"
    )
    # controller=new on a turn that isn't turn 1 means the process lost the cached
    # controller (restart, eviction) and the session's in-memory state went with it
    # — worth having on the turn, not only in a log line.
    turn_record.note(controller=controller_status)
    # What the camera last saw on the body, stashed on the shared controller by an invocation
    # frame's ingest read (controller/closet_ingest). The controller is cached by user_id, so it
    # survives Hume reconnects — unlike the transient WS Session. get_fresh_cv_context ages it out
    # after CV_CONTEXT_MAX_AGE_SECONDS so a look seen early isn't styled against a whole session
    # later; None (Voice Mode / stale / no camera read) -> the coaching prompt renders "nothing".
    cv_context = controller.state.get_fresh_cv_context()

    # Await the full response — no filler. Hume concatenates all SSE chunks
    # into one TTS utterance, so streaming filler + response produces garbled
    # speech ("Give me a sec Hey what are we working on").
    try:
        # return_full_result=True keeps the handler's `data` alongside her words. Without it the
        # controller returns a bare string and a shop turn's products are discarded one layer
        # BELOW this file — the expensive half (a live SerpAPI + LLM search, real spend on every
        # shop turn) was being thrown away before hume.py ever saw it. Every return site of
        # process_user_request yields {"response": ..., "data": ...} under this flag, and the
        # isinstance check below already handled both shapes.
        # SERIALIZED PER USER, under the same flag as supersession above.
        #
        # There was no lock anywhere on this path: `_controllers` hands two concurrent POSTs the
        # same `MiraController`, and they interleave at every `await` inside — FSM transitions,
        # history appends, `_pending_shop`. A revised transcript arriving while the utterance it
        # revises is still being answered is exactly that race, so the fix has to hold both ends.
        #
        # NO YIELD INSIDE THE LOCK. An async generator that yields while holding a lock leaks it
        # when the consumer walks away; everything between acquire and release here is awaits, and
        # `wait_for` bounds the hold at 30s regardless.
        from controller.ack_transport import voice_logical_turn_id

        _logical_turn_token = voice_logical_turn_id.set(_logical_turn_id)
        try:
            async with _lock_for(user_id):
                # A revision can arrive while the stale request is still inside the controller.
                # The early cleanup above cannot pop history that has not been appended yet, so
                # retry after acquiring the same lock. At this point the prior request has fully
                # settled and its exchange, if any, is visible.
                if _revision in ("prefix", "similar"):
                    _history = getattr(controller.state, "conversation_history", None) or []
                    if _history and _history[-1].get("user") == _superseded_text:
                        _history.pop()
                        logger.info(
                            f"[SUPERSEDE] action=dropped_stale_exchange_after_wait "
                            f"kind={_revision} | session={session_id}"
                        )
                result = await asyncio.wait_for(
                    controller.process_user_request(user_text, return_full_result=True, cv_context=cv_context),
                    timeout=30.0,
                )
        finally:
            voice_logical_turn_id.reset(_logical_turn_token)
    except asyncio.TimeoutError:
        result = "Sorry, I'm taking too long. Can you try again?"
        # A turn the user experienced as a 30s wait and a non-answer is the single
        # most valuable turn in the table. Record WHY the text is canned, or a
        # reader sees only Eura saying something odd for no reason.
        turn_record.note(controller_error="timeout")
    except Exception as e:
        logger.error(f"[{session_id}] Controller error: {type(e).__name__}: {e}")
        result = "I had a hiccup. Can you say that again?"
        turn_record.note(controller_error=f"{type(e).__name__}: {e}"[:500])
    # Read on every branch, including the two failure ones — a turn that timed out is exactly the
    # turn whose latency you want in the log, not the one that goes unrecorded.
    _t_controller = time.monotonic()

    if isinstance(result, dict):
        response_text = result.get("response", "")
        result_data = result.get("data")
    else:
        response_text = result or ""
        result_data = None

    # The controller has finished, but Hume may still replace this "final" transcript. If that
    # happened while we were working (or happens in the next 400ms), do not hand stale words to
    # TTS. The replacement request owns the response and removes this exchange from history above.
    if _id_source in AUTHORITATIVE_ID_SOURCES and await _was_superseded_before_speech(user_id, user_text):
        cancel_key = (user_id, user_text)
        explicitly_cancelled = cancel_key in _cancelled_utterances
        _cancelled_utterances.discard(cancel_key)
        if explicitly_cancelled:
            history = getattr(controller.state, "conversation_history", None) or []
            if history and history[-1].get("user") == user_text:
                history.pop()
        logger.info(f"[SUPERSEDE] action=silence_inflight | session={session_id}")
        turn_record.note(
            superseded="explicit_cancel" if explicitly_cancelled else "inflight",
            response_text=response_text,
        )
        _t_first_chunk = time.monotonic()
        yield make_chunk("", finish_reason="stop")
        yield "data: [DONE]\n\n"
        _log_turn_latency(
            session_id=session_id,
            path="superseded_inflight",
            t_start=_t_start,
            t_controller=_t_controller,
            t_first_chunk=_t_first_chunk,
            words=0,
            record=_record,
        )
        persist_in_background(_record)
        return

    # What she actually said, plus the metrics the controller kept for itself.
    # `_pipeline_metrics` is a dict the controller resets at the top of every turn
    # and its callees write into (knowledge counts, enrichment flags); reading it
    # here is what lets this record carry the controller's view WITHOUT editing
    # mira_controller.py, which is on the do-not-modify list and owned by another
    # session right now. getattr-with-default so a controller that never got there
    # (timeout, error) reads as absent rather than raising.
    _metrics = getattr(controller, "_pipeline_metrics", None)
    turn_record.note(
        response_text=response_text,
        camera_invoked=bool(getattr(getattr(controller, "state", None), "camera_invoked", False)),
        fsm_state=getattr(getattr(getattr(controller, "fsm", None), "state", None), "value", None),
        pipeline_metrics=dict(_metrics) if isinstance(_metrics, dict) else None,
    )

    # Eura asked to LOOK. The controller already stripped her marker out of the text (so it can
    # never reach TTS) and left the decision on state. Push it to the phone BEFORE streaming her
    # words: TTS lags the wire, so the camera rises just as she starts saying "let me see" rather
    # than a beat after she's finished. She opens the camera — never the shutter.
    #
    # Route via live_for_user, NOT this function's `session`. That one is keyed by the controller's
    # UUID and has no websocket — sending on it drops the message on the floor, which is exactly
    # what shipped: she said "let me see" and the camera never opened.
    async def _deliver_to_phone() -> bool:
        live = sessions.live_for_user(user_id)
        if live is None:
            return False
        # Session.send returns False when the socket is gone or the write throws. Honour it —
        # returning a bare True would record "invoke_pushed" for a message that never left, which
        # is the #385 shape wearing a green badge.
        return await live.send({"type": "camera_invoke"})

    await settle_camera_invoke(controller, _deliver_to_phone, log_tag=session_id)

    # A shop turn's picks — the products she is about to name out loud. Pushed BEFORE the words
    # stream for the same reason the camera invoke above is: TTS lags the wire, so the cards are on
    # screen as she starts naming them rather than a beat after she's finished.
    #
    # Fire-and-forget in the sense CLAUDE.md means it — a card must never cost her the turn. One
    # buffered websocket write (~sub-ms; the camera invoke on the line above is the same shape and
    # the same cost), wrapped so nothing on the card path can reach the stream below.
    #
    # Routed via live_for_user, NOT this function's `session`: that one is keyed by the controller's
    # UUID and holds no websocket. Sending on it drops the message on the floor — the exact bug that
    # shipped for camera_invoke.
    #
    # `data` is None on every non-shop turn, and on a shop turn with EURA_SHOP_ENABLED off (the
    # handler deflects with data=None, no search). So the phone is sent nothing at all rather than an
    # empty list — off degrades to "no cards", never to an empty container.
    # THE SEARCH IS STILL RUNNING AND SHE HAS STOPPED TALKING. `_handle_shop_for_item` returns
    # `shop_pending` when its bounded peek times out and it falls back to the canned bridge line —
    # after which, until this frame existed, the phone had no idea anything was still happening. A
    # cold SerpAPI query is 7-9s, so that silence reads as a freeze.
    #
    # The BEAT COPY travels with the signal so the phone speaks Eura's authored words (the shop
    # bank in eura_persona) rather than inventing its own. Speaking it is the phone's job — Hume
    # concatenates a whole CLM stream into one utterance, so a second spoken beat cannot come from
    # here. See useEuraSidecar's shop_pending case.
    #
    # GATED ON THE SAME FLAG AS THE DELIVERY, and that coupling is load-bearing rather than tidy:
    # the phone starts a spoken beat on this frame and stops it on `shop_done`, which only
    # `deliver_shop_result` sends. Announcing "pending" while the thing that terminates it is
    # switched off is the stuck-flag failure the terminal frame exists to prevent — she would beat
    # once and the flag would latch for the rest of the session.
    if isinstance(result_data, dict) and result_data.get("shop_pending"):
        try:
            import utils.config as _cfg

            if not getattr(_cfg, "EURA_SHOP_PUSH_ON_COMPLETE", False):
                raise _SkipPendingPush
            from controller.eura_persona import get_progress_message

            await push_frame(
                sessions.live_for_user(user_id),
                {
                    "type": "shop_pending",
                    "query": result_data.get("query") or "",
                    "beat": get_progress_message("shop"),
                },
            )
        except _SkipPendingPush:
            pass
        except Exception:  # noqa: BLE001 — a progress beat must never cost the turn
            logger.debug(f"[{session_id}] shop_pending push failed", exc_info=True)

    products = result_data.get("products") if isinstance(result_data, dict) else None
    if products:
        try:
            _t0 = time.monotonic()
            _label = result_data.get("query") if isinstance(result_data, dict) else ""
            pushed = await push_shop_products(sessions.live_for_user(user_id), products, label=_label or "")
            logger.info(
                f"[PIPELINE] stage=shop_cards | session={session_id} | products={len(products)} | "
                f"pushed={pushed} | push_ms={round((time.monotonic() - _t0) * 1000, 2)}"
            )
        except Exception as e:
            logger.warning(f"[{session_id}] Shop card push failed (non-fatal): {type(e).__name__}: {e}")

    # The visual reference card — the piece she is about to NAME (not shop). Pushed on the same
    # terms as the picks above: before the words stream, routed via live_for_user, and wrapped so
    # nothing here can reach the stream below.
    #
    # `elif` on products, not a second independent branch: a shop turn already owns the card
    # surface, and stacking a reference card under a strip of picks is two answers to one
    # question. The handler-side gate declines these turns too (shop_pending_offered); this is
    # the door-side half of the same rule, kept here so it holds even if a future handler forgets.
    elif isinstance(result_data, dict) and result_data.get("reference_cards"):
        try:
            _t0 = time.monotonic()
            _cards = result_data["reference_cards"]
            pushed = await push_reference_cards(sessions.live_for_user(user_id), _cards)
            logger.info(
                f"[PIPELINE] stage=reference_cards | session={session_id} | "
                f"cards={len(_cards) if isinstance(_cards, list) else 0} | "
                f"pushed={pushed} | push_ms={round((time.monotonic() - _t0) * 1000, 2)}"
            )
        except Exception as e:
            logger.warning(f"[{session_id}] Reference card push failed (non-fatal): {type(e).__name__}: {e}")

    # One SSE frame per word, and NO sleep between them. There used to be an asyncio.sleep(0.02)
    # here. It arrived by copy-paste from the dev echo bot in 52970f8, where its comment read
    # "Small delay to simulate streaming" — the echo bot had no LLM, so the delay existed purely to
    # LOOK like a token stream. The comment was dropped when the loop was copied into this path
    # (02ae5c2) and the sleep stayed. Nothing here streams as it is produced: response_text is
    # already complete by this line, and Hume concatenates the whole stream into one utterance
    # before synthesising, so spacing the words out delayed [DONE] and nothing else. Measured at
    # 872ms on a 40-word answer from an instant controller — see tests/test_clm_turn_latency.py,
    # which now guards against it coming back.
    words = response_text.split(" ")
    _t_first_chunk = None
    for i, word in enumerate(words):
        chunk_text = word if i == 0 else f" {word}"
        if _t_first_chunk is None:
            _t_first_chunk = time.monotonic()
        yield make_chunk(chunk_text)

    yield make_chunk("", finish_reason="stop")
    yield "data: [DONE]\n\n"

    # WHEN THE ANSWER LEFT, so the next request can tell "she already said this" from "Hume threw
    # it away". Stamped here rather than at the first chunk because what matters is when Hume had
    # the whole utterance to synthesise. See `_replayable_response`.
    _note_response_spoken(user_id, user_text, response_text)

    # After the last yield deliberately: FastAPI drains the generator, so this runs once the whole
    # stream is on the wire and the number is real. A client that hangs up early closes the
    # generator instead and this turn goes unlogged — the right trade, since that turn has no
    # meaningful end time anyway.
    _log_turn_latency(
        session_id=session_id,
        path="live",
        t_start=_t_start,
        t_controller=_t_controller,
        t_first_chunk=_t_first_chunk,
        words=len(words),
        record=_record,
    )

    # The single write, dispatched after [DONE] and never awaited. The blocking
    # psycopg2 call inside runs in a worker thread, so this costs the turn one
    # create_task and nothing else — measured in tests/test_turn_record.py, which
    # fails if the response path ever grows an await on it. PR #433 took ~870ms of
    # accidental latency out of this exact path; this does not hand any of it back.
    persist_in_background(_record)


@router.post("/chat/completions")
async def chat_completions(request: Request):
    """Hume CLM endpoint — receives conversation, returns SSE stream.

    Routes through MiraController (live coaching) or echo-bot based on
    the CLM_MODE env var. Default is "live".
    """
    # Parsed BEFORE auth because one candidate credential (Hume's Identifier, which
    # arrives as `model`) lives in the body. Malformed JSON from an unauthenticated
    # caller is answered 401, not 400 — an unauthenticated caller learns nothing.
    try:
        body = await request.json()
    except Exception:
        body = None
    verify_clm_auth(request, body=body if isinstance(body, dict) else None)
    if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
        raise HTTPException(status_code=400, detail="Invalid CLM payload: expected {messages: [...]}")
    messages = body.get("messages", [])

    # custom_session_id arrives in the BODY, not the query string. Hume owns this field —
    # the app sends it up on chat_metadata (#625) and Hume forwards it into the CLM payload.
    # Reading only the query param meant it was ALWAYS None on a real Hume turn: the measured
    # request carried `query_keys=[]`, so _resolve_turn_user_id never got the one key the
    # sidecar registers under, fell through to the guarded borrow, and every voice turn ran as
    # the shared `test-user` fallback — no closet, no taste identity, memory writes merged.
    # That is precisely the failure #625 set out to prevent, and it was inert in prod because
    # the id was being read from the wrong place.
    #
    # Query param still wins when present: it is how the sandbox and local repro drive this
    # endpoint, and a caller that states the session explicitly should not be second-guessed.
    body_session_id = body.get("custom_session_id")
    body_session_id = body_session_id.strip() if isinstance(body_session_id, str) else None
    query_session_id = request.query_params.get("custom_session_id")
    custom_session_id = query_session_id or body_session_id or None
    session_id_source = "query" if query_session_id else ("body" if body_session_id else "absent")

    # Frontend (useEuraLocation) appends lat / lon on the CLM URL. Parsed once here,
    # threaded into the ambient-context resolve. Absent/malformed -> None (weather no-op).
    # NB unverified whether Hume forwards these at all — the one measured turn had no query
    # params, but the app had no location fix to send either, so that is not evidence. If
    # weather is dead on voice, this is the first place to look.
    location = parse_location(request.query_params)
    # The user's own JWT, appended to the CLM URL by the phone the same way lat/lon
    # are (#354). Authoritative identity for the turn (SEC-1); absent on the shipping
    # app today, so every downstream consumer must tolerate None. Never logged.
    token = request.query_params.get("token")
    voice_ticket = request.query_params.get("voice_ticket")
    # The onboarding beats own the audio channel until their overlay unmounts, and the
    # last thing they play is session_opener.mp3 — a real opener, in Eura's voice, with
    # words of its own. Hume still fires its greeting instruction on that connect
    # (the beats pre-connect at Beat 5), so without this the user gets two openers.
    # useHumeEVI appends first_session=1 on exactly that connect, off BEATS_PENDING.
    #
    # A HINT, NOT A FACT: client-asserted, and a reinstall resets the flag. It decides
    # nothing but whether we speak this one turn. The backend stays the authority on
    # whether it is genuinely someone's first session (see is_first_session on the
    # coaching context, which counts distilled sessions).
    client_owns_opener = _client_owns_opener(request.query_params)

    # 2026-05-26: Log the RAW pre-fallback query param, clearly labeled. The
    # resolved session_id is logged separately in generate_live_response.
    # Logging custom_session_id as "session:" here previously made it look like
    # the propagated session was None when it was just the unset query param.
    logger.info(
        f"CLM request [{CLM_MODE}] — raw custom_session_id={custom_session_id} "
        f"(pre-fallback, source={session_id_source}), messages: {len(messages)}"
    )
    if messages:
        # H3 (audit): DO NOT log utterance content. Every voice turn wrote the
        # first 100 chars of the user's message here, at INFO level, to a
        # RotatingFileHandler (5 x 50MB, api/main.py:42-45) and to Railway's log
        # store — persisting rolling conversation excerpts to a place account
        # deletion never touches. Log the SHAPE of the turn instead: role, char
        # length, and a short hex hash so repeated identical turns still correlate
        # against each other in the log stream without preserving what was said.
        import hashlib as _hashlib

        last = messages[-1]
        _last_content = str(last.get("content") or "")
        _content_fp = _hashlib.sha256(_last_content.encode("utf-8")).hexdigest()[:12] if _last_content else "empty"
        logger.info(f"  Last ({last.get('role')}): chars={len(_last_content)} fp={_content_fp}")

    # SEC1 PRE-FLIGHT — resolve identity BEFORE the stream opens, so a refusal is a refusal.
    #
    # THE BUG THIS CLOSES. `_resolve_turn_user_id_with_source` raises HTTPException(401,
    # VOICE_IDENTITY_UNRESOLVED) — correctly — but it runs INSIDE `generate_live_response`,
    # which is an async generator consumed by StreamingResponse. By the time it raises, the
    # response has already begun, so Starlette cannot set a status:
    #
    #     [SEC1] CLM turn completely unresolved — Refusing the turn.
    #     RuntimeError: Caught handled exception, but response already started.
    #
    # What Hume actually receives is **HTTP 200 with an empty body**. The turn looks
    # successful and Eura is silent. Nothing reaches the app, nothing reaches the user, and
    # the only trace is a server-side traceback — which is the same shape as every other
    # failure this round: fluent-looking, wrong underneath. Measured locally against the real
    # endpoint: three unresolved turns, three 200s, zero SSE chunks.
    #
    # Resolving here costs a JWT decode and at most one indexed SELECT, and it is SAFE TO RUN
    # TWICE: `resolve_voice_ticket` is a pure read (no consume, no used_at), `decode_token` is
    # stateless, and the session lookup is a dict hit. So the generator keeps resolving for
    # itself and this adds a guard rather than a second source of truth — which is the version
    # that cannot drift, since a refactor that changes resolution changes both.
    #
    # Echo and stream-probe modes skip it deliberately: neither touches user data, and the
    # probe exists to test the transport with no dependencies at all.
    stream_probe = (
        os.getenv("EURA_HUME_STREAM_PROBE", "").strip().lower() in {"1", "true"}
        and request.query_params.get("stream_probe") == "1"
    )
    #
    # AND IT MUST NOT RAISE THROUGH. See `generate_unresolved_refusal` — a 401 reaches the phone
    # as "The provided API key for language model https://api.eura.style is not valid" and ends
    # the call. The refusal is still a refusal (no controller, no user data, no writes); it is
    # delivered as an empty turn so a session whose LATER turns are perfectly resolvable is not
    # destroyed by its first one.
    unresolved = False
    if not stream_probe and CLM_MODE != "echo":
        try:
            _resolve_turn_user_id_with_source(token, custom_session_id, voice_ticket=voice_ticket)
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
            unresolved = True
    if unresolved:
        generator = generate_unresolved_refusal()
    elif stream_probe:
        delay = float(request.query_params.get("stream_probe_delay") or "3")
        logger.warning("[STREAM_PROBE] enabled delay_s=%.2f", delay)
        generator = generate_stream_probe_response(delay)
    elif CLM_MODE == "echo":
        generator = generate_echo_response(messages, custom_session_id)
    else:
        generator = generate_live_response(
            messages,
            custom_session_id,
            location=location,
            token=token,
            voice_ticket=voice_ticket,
            client_owns_opener=client_owns_opener,
            clm_session_id_source=session_id_source,
        )
    return StreamingResponse(generator, media_type="text/event-stream")


# ---------------------------------------------------------------------------
# WebSocket sidecar endpoint
# ---------------------------------------------------------------------------


@router.websocket("/ws/{session_id}")
async def websocket_endpoint(websocket: WebSocket, session_id: str):
    """The phone's data channel for a live coaching session. Requires a valid JWT.

    AUTHENTICATION HAPPENS BEFORE `accept()`, and that ordering is the fix.

    This door used to accept first and authenticate never. The token was optional, a decode
    failure was swallowed with "keep whatever identity the session already has", and there was
    no branch that refused a socket carrying no token at all. Anyone who knew a session_id — it
    is Hume's chatId — could open `/ws/<id>` anonymously and:

      - inherit the victim's `user_id`, still sitting on the Session object;
      - REPLACE `session.websocket`, taking the victim's push channel, so every reference card,
        shop card and camera invoke Eura sent that phone arrived at the attacker instead;
      - drive `handle_inbound` / `handle_binary` as the victim, which writes attacker-supplied
        images into the victim's closet via `spawn_closet_ingest`;
      - force-end the victim's session on disconnect (`_finalize_session_end`).

    Reproduced end-to-end during the 2026-09-02 audit; see docs/security/AUDIT_auth_and_tenancy.md
    finding F1. Closing before `accept()` rejects the HTTP handshake outright, so an
    unauthenticated caller never holds a socket at any point.
    """
    # Resolve identity: voice_ticket (preferred) or JWT (fallback).
    # The voice ticket is purpose-built for this path (F2); the JWT is kept for
    # backwards compatibility during the rollout window.
    from services.voice.voice_ticket import resolve_voice_ticket

    ws_voice_ticket = websocket.query_params.get("voice_ticket")
    token = websocket.query_params.get("token")
    token_user = None
    id_source_label = "token"

    if ws_voice_ticket:
        ticket_user = resolve_voice_ticket(ws_voice_ticket)
        if ticket_user:
            token_user = ticket_user
            id_source_label = "ticket"

    if not token_user and token:
        try:
            from api.auth import decode_token

            payload = decode_token(token)
            token_user = payload.get("sub") or payload.get("user_id")
        except Exception as e:
            logger.warning(f"[{session_id}] Sidecar token rejected ({type(e).__name__})")

    if not token_user:
        logger.warning(f"[{session_id}] Sidecar refused: no valid credential")
        await websocket.close(code=1008)
        return

    # A proven identity may RECLAIM a session that a CLM turn stamped with a guess: an unresolved
    # turn races ahead of this handshake and pre-stamps the chatId via the borrow or the dev
    # fallback, and the real phone must still be able to connect to its own session. It may never
    # take over a session whose identity another user PROVED — that is the hijack.
    existing = sessions.get(session_id)
    if existing and existing.user_id and existing.user_id != token_user:
        if existing.id_source in AUTHORITATIVE_ID_SOURCES:
            logger.error(
                f"[SEC1] [{session_id}] sidecar refused: user {token_user} tried to join a session "
                f"owned by {existing.user_id} (source={existing.id_source})"
            )
            await websocket.close(code=1008)
            return
        logger.warning(
            f"[SEC1] [{session_id}] sidecar token reclaims pre-stamped user "
            f"{existing.user_id} (source={existing.id_source}) -> {token_user}"
        )

    await websocket.accept()
    session = sessions.get_or_create(session_id)
    session.websocket = websocket
    session.user_id = token_user
    session.id_source = id_source_label

    # RECONNECT COUNT. A new socket landing on a controller that ALREADY EXISTS is a
    # reconnect — Hume mints a fresh chatId every time, which is why `_controllers` is
    # keyed by user_id in the first place. The first connect of a session finds no
    # controller and correctly counts zero.
    #
    # NOT in `_get_or_create_controller`: both doors into a session (a spoken CLM turn
    # and a camera frame) call that on EVERY turn, so a cache hit there is the normal
    # case and the counter would have measured turns while being read as instability.
    #
    # Voice-only by construction — text reconnects over stateless HTTP and never reaches
    # this file — so every aggregate over the column must filter to modality='voice'.
    _reconnecting = _controllers.get(token_user)
    if _reconnecting is not None:
        try:
            _reconnecting.state.note_quality("reconnect_count")
        except Exception:  # pragma: no cover — telemetry never gates a connection
            pass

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
        _session_frame_counts.pop(session_id, None)
        if end_user_id:
            _task = asyncio.create_task(_finalize_session_end(end_user_id, session_id))
            _session_end_tasks.add(_task)
            _task.add_done_callback(_session_end_tasks.discard)
