"""
Test the WebSocket sidecar — proves data channel replacement works.

Connects to the sidecar WebSocket, then triggers a test outfit push
via the debug endpoint. Verifies the full flow:

  CLM handler (or debug endpoint) → SessionManager → WebSocket → this client

Run:
  1. Start server: python3 clm_server.py
  2. In another terminal: python3 test_sidecar.py

Expected output:
  - "Connected" and "agent_ready" received
  - Test outfit pushed: outfit_header + 3x outfit_item
  - Sends a mic_muted message to verify frontend→backend path
"""

import asyncio
import json
import sys

import websockets
import httpx


SERVER = "localhost"
PORT = 8100
SESSION_ID = "test-session-001"


async def main():
    ws_url = f"ws://{SERVER}:{PORT}/ws/{SESSION_ID}"
    push_url = f"http://{SERVER}:{PORT}/test/push-outfit/{SESSION_ID}"

    print(f"Connecting to {ws_url}...")

    try:
        async with websockets.connect(ws_url) as ws:
            # 1. Should receive agent_ready immediately
            raw = await asyncio.wait_for(ws.recv(), timeout=5)
            msg = json.loads(raw)
            assert msg["type"] == "agent_ready", f"Expected agent_ready, got {msg['type']}"
            print(f"  [recv] {msg['type']}")

            # 2. Send a frontend→backend message (mic_muted)
            await ws.send(json.dumps({"type": "mic_muted", "muted": True}))
            print(f"  [send] mic_muted (muted=True)")

            # 3. Send auto_mode toggle
            await ws.send(json.dumps({"type": "auto_mode", "enabled": True}))
            print(f"  [send] auto_mode (enabled=True)")

            # 4. Trigger test outfit push via debug endpoint
            print(f"\nPushing test outfit via {push_url}...")
            async with httpx.AsyncClient() as client:
                resp = await client.post(push_url)
                result = resp.json()
                print(f"  Push response: {result}")

            # 5. Receive outfit_header + outfit_items
            received = []
            try:
                while True:
                    raw = await asyncio.wait_for(ws.recv(), timeout=3)
                    msg = json.loads(raw)
                    received.append(msg)
                    msg_type = msg["type"]

                    if msg_type == "outfit_header":
                        print(f"  [recv] outfit_header — {msg['total_items']} items, score={msg['score']}")
                    elif msg_type == "outfit_item":
                        print(f"  [recv] outfit_item [{msg['index']+1}/{msg['total']}] — {msg['display_name']} ({msg['category']}, {msg['color']})")
                    else:
                        print(f"  [recv] {msg_type}")
            except asyncio.TimeoutError:
                pass  # No more messages — expected

            # 6. Verify we got everything
            header_count = sum(1 for m in received if m["type"] == "outfit_header")
            item_count = sum(1 for m in received if m["type"] == "outfit_item")

            print(f"\n--- Results ---")
            print(f"  outfit_header messages: {header_count}")
            print(f"  outfit_item messages:   {item_count}")

            if header_count == 1 and item_count == 3:
                print(f"\n  SIDECAR VERIFIED — data channel replacement works!")
            else:
                print(f"\n  UNEXPECTED — expected 1 header + 3 items")
                sys.exit(1)

    except ConnectionRefusedError:
        print(f"ERROR: Cannot connect to {ws_url}")
        print(f"  Is the server running? python3 clm_server.py")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
