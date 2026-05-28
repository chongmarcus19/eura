"""
EC2 ML Proxy Middleware

When running on Railway, intercepts compute-heavy requests (ML inference, GPT-4V
pipelines) and proxies them to the EC2 instance where models are loaded in memory.

Implemented as ASGI middleware so it runs BEFORE FastAPI's router layer,
ensuring proxied routes are intercepted regardless of specific route handlers.

Activated only when EC2_ML_HOST is set in environment variables.
"""

import logging
import os

import httpx
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

logger = logging.getLogger(__name__)

EC2_ML_HOST = os.getenv("EC2_ML_HOST", "")  # e.g. "http://203.0.113.10:8000"
EC2_PROXY_TIMEOUT = int(os.getenv("EC2_PROXY_TIMEOUT", "180"))  # 3 minutes default

# Exact paths to proxy
_EXACT_ROUTES = {
    "/closet/items/analyze",
    "/closet/items/analyze-multiple",
    "/closet/analyze-image",
    "/outfits/generate",
    "/outfits/visualize",
    "/outfits/visualize-items",
    "/color-analysis/analyze",
    "/api/v1/photo-grading/grade",
    "/pinterest/onboard",
    "/style/signals",
    "/bridge/generate-outfit",
    "/bridge/swap-item",
}


def is_proxied_route(path: str) -> bool:
    # 2026-05-28: conversation messages are NO LONGER proxied to EC2. Text + voice
    # coaching now run on Railway via LLM APIs — OpenAI intent classification +
    # Anthropic Haiku coaching + the in-memory knowledge corpus + Postgres memory —
    # none of which need EC2's GPU models. Proxying /conversation/{id}/message sent
    # it to the (now-unreachable) EC2 worker → 503 and bypassed the real coaching
    # pipeline entirely. Only the heavy CV/generation routes above still proxy when
    # EC2_ML_HOST is set (those are Phase-0 dormant). To disable the proxy entirely,
    # unset EC2_ML_HOST.
    return path in _EXACT_ROUTES


def is_proxy_enabled() -> bool:
    return bool(EC2_ML_HOST)


class EC2ProxyMiddleware(BaseHTTPMiddleware):
    """Intercepts heavy POST requests and forwards them to EC2."""

    async def dispatch(self, request: Request, call_next):
        path = request.url.path

        # Only proxy POST requests to known heavy routes
        if request.method != "POST" or not is_proxied_route(path):
            return await call_next(request)

        target_url = f"{EC2_ML_HOST}{path}"
        if request.url.query:
            target_url += f"?{request.url.query}"

        # Forward headers, stripping hop-by-hop headers
        forward_headers = {}
        for key, value in request.headers.items():
            if key.lower() not in ("host", "content-length", "transfer-encoding"):
                forward_headers[key] = value

        body = await request.body()

        logger.info(f"[EC2 Proxy] {request.method} {path} -> {target_url}")

        # Health-check EC2 before long request
        try:
            async with httpx.AsyncClient(timeout=5) as probe:
                health = await probe.get(f"{EC2_ML_HOST}/health")
                health.raise_for_status()
        except Exception:
            logger.error(f"[EC2 Proxy] ML worker unreachable at {EC2_ML_HOST}")
            return Response(
                content='{"success":false,"error":"ML processing service unavailable","code":"ML_SERVICE_DOWN"}',
                status_code=503,
                media_type="application/json",
            )

        try:
            async with httpx.AsyncClient(timeout=EC2_PROXY_TIMEOUT) as client:
                resp = await client.request(
                    method=request.method,
                    url=target_url,
                    headers=forward_headers,
                    content=body,
                )
        except httpx.TimeoutException:
            logger.error(f"[EC2 Proxy] Timeout after {EC2_PROXY_TIMEOUT}s for {path}")
            return Response(
                content='{"success":false,"error":"ML processing timed out","code":"ML_TIMEOUT"}',
                status_code=504,
                media_type="application/json",
            )
        except httpx.ConnectError:
            logger.error(f"[EC2 Proxy] Cannot connect to EC2 at {EC2_ML_HOST}")
            return Response(
                content='{"success":false,"error":"ML processing service unavailable","code":"ML_SERVICE_DOWN"}',
                status_code=503,
                media_type="application/json",
            )

        # Forward response headers, stripping hop-by-hop
        response_headers = {}
        for key, value in resp.headers.items():
            if key.lower() not in ("content-encoding", "content-length", "transfer-encoding"):
                response_headers[key] = value

        return Response(
            content=resp.content,
            status_code=resp.status_code,
            headers=response_headers,
            media_type=resp.headers.get("content-type"),
        )
