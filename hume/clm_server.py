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
import os
import sys
import time
import uuid

from dotenv import load_dotenv
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import StreamingResponse

load_dotenv()

app = FastAPI(title="Eura CLM Server", description="Hume EVI Custom Language Model + WebSocket sidecar")

# Mount the WebSocket sidecar
from sidecar import router as sidecar_router, sessions
app.include_router(sidecar_router)

CLM_API_KEY = ""  # Disabled for sandbox testing — Hume doesn't send auth in playground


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
# Milestone 3 — MiraController integration (uncomment when ready)
# ---------------------------------------------------------------------------
#
# import sys
# sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
# from controller.mira_controller import MiraController
#
# # Cache controllers per session to maintain conversation state
# _controllers: dict[str, MiraController] = {}
#
# async def generate_mira_response(messages: list[dict], custom_session_id: str | None):
#     """
#     Route Hume's transcription through MiraController — the real Eura brain.
#     """
#     user_text = ""
#     for msg in reversed(messages):
#         if msg.get("role") == "user":
#             user_text = msg.get("content", "")
#             break
#
#     if not user_text:
#         yield make_chunk("I didn't catch that, could you say it again?", finish_reason="stop")
#         yield "data: [DONE]\n\n"
#         return
#
#     # Get or create controller for this session
#     session_id = custom_session_id or "default"
#     if session_id not in _controllers:
#         # TODO: resolve user_id from session — hardcoded for testing
#         _controllers[session_id] = MiraController(user_id="test-user")
#
#     controller = _controllers[session_id]
#     result = await controller.process_user_request(user_text)
#
#     # Stream the response word by word
#     words = result.split(" ")
#     for i, word in enumerate(words):
#         chunk_text = word if i == 0 else f" {word}"
#         yield make_chunk(chunk_text)
#         await asyncio.sleep(0.02)
#
#     yield make_chunk("", finish_reason="stop")
#     yield "data: [DONE]\n\n"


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

    # Milestone 2: echo-bot
    generator = generate_echo_response(messages, custom_session_id)

    # Milestone 3: swap to MiraController (uncomment below, comment above)
    # generator = generate_mira_response(messages, custom_session_id)

    return StreamingResponse(generator, media_type="text/event-stream")


@app.get("/health")
async def health():
    return {"status": "ok", "mode": "echo-bot"}


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("CLM_PORT", "8100"))
    print(f"Starting Eura CLM server on port {port}")
    print(f"Auth: {'enabled' if CLM_API_KEY else 'disabled (set CLM_API_KEY in .env)'}")
    print(f"Endpoint: http://localhost:{port}/chat/completions")
    print(f"\nNext steps:")
    print(f"  1. Expose publicly: ngrok http {port}")
    print(f"  2. Set the ngrok URL as CLM endpoint in Hume dashboard")
    print(f"  3. Run test_clm.py to verify the full loop")
    uvicorn.run(app, host="0.0.0.0", port=port)
