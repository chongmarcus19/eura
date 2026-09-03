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
    "/color-analysis/analyze",
    "/api/v1/photo-grading/grade",
    "/pinterest/onboard",
    "/style/signals",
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


def _is_local_host(host: str) -> bool:
    """A developer's own machine, where plaintext costs nothing."""
    from urllib.parse import urlparse

    hostname = (urlparse(host).hostname or "").lower()
    return hostname in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


def is_proxy_enabled() -> bool:
    """Whether to mount the proxy at all — and it REFUSES to mount over plaintext.

    This middleware forwards every inbound header, `Authorization` included, plus the raw
    request body. Two of the four proxied routes carry a photograph of the user's face
    (`/color-analysis/analyze`, `/api/v1/photo-grading/grade`). The documented example value
    for EC2_ML_HOST is `http://203.0.113.10:8000` — a plaintext hop across the public
    internet carrying a live bearer token and a selfie, where anyone on path reads both and
    replays the token against api.eura.style for the rest of its 30-minute life.

    As of the 2026-09-02 audit EC2_ML_HOST is UNSET in Railway and this whole path is dead
    (detectron2 is commented out of requirements.txt too, so PersonSegmentor cannot load
    even where it lands). The guard is here so that turning it back on cannot silently
    reintroduce the exposure — a misconfiguration reads as a refusal at boot rather than as
    working software. Audit finding F3, docs/security/AUDIT_auth_and_tenancy.md.
    """
    if not EC2_ML_HOST:
        return False
    if EC2_ML_HOST.startswith("https://") or _is_local_host(EC2_ML_HOST):
        return True
    logger.error(
        "EC2_ML_HOST is set to a non-HTTPS host (%s) — refusing to enable the ML proxy. "
        "It forwards Authorization headers and user selfies; use https:// or unset it.",
        EC2_ML_HOST.split("://")[0] + "://…",
    )
    return False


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
