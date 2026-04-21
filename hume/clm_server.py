"""
Milestone 2 — Custom Language Model (CLM) Server

A minimal FastAPI server that exposes a /chat/completions endpoint
compatible with Hume's CLM protocol. Hume EVI sends user transcriptions
here instead of using its default LLM — we control the brain.

This starts as an echo-bot. Once it works, swap in MiraController
(Milestone 3) by uncommenting the relevant section below.

Setup:
  1. pip install -r requirements.txt
  2. Start this server: python clm_server.py
  3. Expose it publicly: ngrok http 8100
  4. In Hume dashboard (https://platform.hume.ai/evi/configs):
     - Edit your EVI config
     - Set Custom Language Model URL to: https://<ngrok-id>.ngrok.io/chat/completions
     - Set the CLM API key to match CLM_API_KEY in your .env
  5. Run test_clm.py to verify the full loop

Protocol:
  Hume POSTs to /chat/completions with OpenAI-compatible messages.
  We respond with SSE stream in OpenAI chat completion chunk format.
  Hume converts our text response to speech via its TTS.
"""

import asyncio
import json
import logging
import os
import sys
import time
import uuid

logger = logging.getLogger(__name__)

from dotenv import load_dotenv
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import StreamingResponse

load_dotenv()

app = FastAPI(title="Eura CLM Server", description="Hume EVI Custom Language Model + WebSocket sidecar")

# Mount the WebSocket sidecar
from sidecar import router as sidecar_router, sessions
app.include_router(sidecar_router)

CLM_API_KEY = os.getenv("CLM_API_KEY", "")  # Set in .env or Railway env vars to enable auth

# CLM_MODE controls which generator serves /chat/completions.
#   "live" (default)  → full Eura coaching loop with cv_context + progress streaming.
#   "echo"            → echo-bot. Streams "I heard you say: ..." without any LLM calls.
#                       Use during frontend/UI dev to keep token cost at zero.
# Toggle via env var: `CLM_MODE=echo python3 clm_server.py`
CLM_MODE = os.getenv("CLM_MODE", "live").lower()


def verify_auth(request: Request) -> None:
    """Verify Bearer token from Hume matches our CLM_API_KEY."""
    if not CLM_API_KEY:
        return  # No auth configured — skip check (dev only)
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    token = auth_header.removeprefix("Bearer ").strip()
    if token != CLM_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid token")


def make_chunk(content: str, finish_reason: str | None = None) -> str:
    """Build an OpenAI-compatible SSE chunk."""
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


# ---------------------------------------------------------------------------
# Echo-bot response generator (Milestone 2)
# Replace this with MiraController integration for Milestone 3
# ---------------------------------------------------------------------------

async def generate_echo_response(messages: list[dict], custom_session_id: str | None):
    """
    Echo-bot: repeats back what the user said, wrapped in Eura's persona.
    This proves the CLM pipeline works end-to-end before plugging in real logic.
    """
    # Extract the last user message
    user_text = ""
    for msg in reversed(messages):
        if msg.get("role") == "user":
            user_text = msg.get("content", "")
            break

    response = f"I heard you say: {user_text}. This is Eura's echo mode — the CLM pipeline is working!"

    # Stream the response word by word (simulates real LLM streaming)
    words = response.split(" ")
    for i, word in enumerate(words):
        chunk_text = word if i == 0 else f" {word}"
        yield make_chunk(chunk_text)
        await asyncio.sleep(0.03)  # Small delay to simulate streaming

    # Send finish signal
    yield make_chunk("", finish_reason="stop")
    yield "data: [DONE]\n\n"


# ---------------------------------------------------------------------------
# Milestone 3 — MiraController integration (active)
# ---------------------------------------------------------------------------

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
from controller.mira_controller import MiraController  # noqa: E402
from controller.eura_persona import get_progress_message  # noqa: E402

# Progress streaming thresholds (seconds). Matches LiveKit's 3-tier masking
# profile from the old agent.py. Tier 1 grace: fast ops skip any filler.
_TIER1_GRACE_SEC = 0.4
_TIER2_MID_SEC = 4.0


async def _attach_controller_to_session(session_id: str) -> MiraController:
    """Look up the sidecar Session and attach a MiraController if missing.
    Sharing the controller across CLM and sidecar lets camera frames and
    session-end events mutate the same instance the CLM calls.

    Waits briefly for the sidecar to resolve user_id from JWT before
    falling back to a dev placeholder. The sidecar WebSocket typically
    connects before the first CLM call, but under fast networks the
    CLM POST can arrive first.
    """
    session = sessions.get_or_create(session_id)
    if session.controller is None:
        # Give the sidecar up to 500ms to set user_id from JWT.
        # Normally the WebSocket connects before the first CLM call,
        # but under race conditions the CLM fires first.
        if not session.user_id:
            for _ in range(5):
                await asyncio.sleep(0.1)
                if session.user_id:
                    break

        if not session.user_id:
            session.user_id = os.getenv("DEV_USER_ID") or "test-user"
            logger.warning(
                f"[{session_id}] No authenticated user_id — using fallback '{session.user_id}'. "
                f"Set DEV_USER_ID env var or ensure the frontend sends a JWT token via the sidecar."
            )
        controller = MiraController(user_id=session.user_id, session_id=session_id, modality="voice")
        controller.init_fsm()
        session.controller = controller
    return session.controller


async def generate_mira_response(messages: list[dict], custom_session_id: str | None):
    """
    Route Hume's transcription through MiraController — the real Eura brain.

    Runs the controller in the background and races it against progress-message
    timers. If the controller responds before the tier-1 grace period,
    no filler is emitted. If it runs past tier-1, a short progress message
    is streamed. Past tier-2, an extended message is streamed.
    """
    user_text = ""
    for msg in reversed(messages):
        if msg.get("role") == "user":
            user_text = msg.get("content", "")
            break

    if not user_text:
        yield make_chunk("I didn't catch that, could you say it again?", finish_reason="stop")
        yield "data: [DONE]\n\n"
        return

    # Generate a real UUID when Hume doesn't send custom_session_id.
    # The literal "default" breaks downstream DB writes (raw_session_logs,
    # conversational_entries, distilled_sessions) that expect a UUID type.
    session_id = custom_session_id or str(uuid.uuid4())
    session = sessions.get_or_create(session_id)
    controller = await _attach_controller_to_session(session_id)
    cv_context = session.latest_cv_context

    # Start controller call in background so we can race it against timers.
    controller_task = asyncio.create_task(
        controller.process_user_request(user_text, cv_context=cv_context)
    )

    # Tier 1: grace window. Fast ops finish inside this window with no filler.
    try:
        result = await asyncio.wait_for(asyncio.shield(controller_task), timeout=_TIER1_GRACE_SEC)
    except asyncio.TimeoutError:
        # Controller is slow — emit first progress message.
        yield make_chunk(get_progress_message("default"))
        # Tier 2: wait for mid threshold or completion.
        try:
            result = await asyncio.wait_for(
                asyncio.shield(controller_task), timeout=_TIER2_MID_SEC - _TIER1_GRACE_SEC
            )
        except asyncio.TimeoutError:
            # Still slow — emit extended progress, then wait for completion.
            yield make_chunk(" " + get_progress_message("default", extended=True))
            result = await controller_task

    # Stream the actual response word by word for natural TTS cadence.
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


@app.post("/chat/completions")
async def chat_completions(request: Request):
    """
    Hume CLM endpoint — receives conversation, returns SSE stream.
    """
    verify_auth(request)

    body = await request.json()
    messages = body.get("messages", [])
    custom_session_id = request.query_params.get("custom_session_id")

    print(f"\n--- CLM Request ---")
    print(f"Session: {custom_session_id}")
    print(f"Messages: {len(messages)} total")
    if messages:
        last = messages[-1]
        print(f"Last message ({last.get('role')}): {last.get('content', '')[:100]}")
    print(f"-------------------\n")

    # Route based on CLM_MODE env var (default "live"). "echo" is for
    # frontend/UI dev to avoid burning tokens on every turn.
    if CLM_MODE == "echo":
        generator = generate_echo_response(messages, custom_session_id)
    else:
        generator = generate_mira_response(messages, custom_session_id)

    return StreamingResponse(generator, media_type="text/event-stream")


@app.get("/health")
async def health():
    return {"status": "ok", "mode": CLM_MODE}


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("CLM_PORT", "8100"))
    print(f"Starting Eura CLM server on port {port}")
    print(f"Mode: {CLM_MODE} (override with CLM_MODE=echo|live)")
    print(f"Auth: {'enabled' if CLM_API_KEY else 'disabled (set CLM_API_KEY in .env)'}")
    print(f"Endpoint: http://localhost:{port}/chat/completions")
    print(f"\nNext steps:")
    print(f"  1. Expose publicly: ngrok http {port}")
    print(f"  2. Set the ngrok URL as CLM endpoint in Hume dashboard")
    print(f"  3. Run test_clm.py to verify the full loop")
    uvicorn.run(app, host="0.0.0.0", port=port)
