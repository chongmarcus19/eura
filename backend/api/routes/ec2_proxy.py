"""
EC2 ML Proxy Router

When running on Railway, proxies compute-heavy requests (ML inference, GPT-4V
pipelines) to the EC2 instance where models are loaded in memory.

Activated only when EC2_ML_HOST is set in environment variables.
"""

import os
import logging

import httpx
from fastapi import APIRouter, Request, Response

logger = logging.getLogger(__name__)

EC2_ML_HOST = os.getenv("EC2_ML_HOST", "")  # e.g. "http://203.0.113.10:8000"
EC2_PROXY_TIMEOUT = int(os.getenv("EC2_PROXY_TIMEOUT", "180"))  # 3 minutes default

router = APIRouter(tags=["EC2 Proxy"])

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
}

# Prefix-based routes (e.g. /conversation/{id}/message)
_PREFIX_ROUTES = (
    "/conversation/",
)


def is_proxied_route(path: str) -> bool:
    return path in _EXACT_ROUTES or path.startswith(_PREFIX_ROUTES)


def is_proxy_enabled() -> bool:
    return bool(EC2_ML_HOST)


@router.api_route("/{path:path}", methods=["POST"])
async def proxy_to_ec2(request: Request, path: str):
    """Forward heavy POST requests to EC2 ML worker."""
    full_path = f"/{path}"

    if not is_proxied_route(full_path):
        # Not a proxied route — let it fall through to local handlers
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Not found")

    target_url = f"{EC2_ML_HOST}{full_path}"
    if request.url.query:
        target_url += f"?{request.url.query}"

    # Forward headers, stripping hop-by-hop headers
    forward_headers = {}
    for key, value in request.headers.items():
        if key.lower() not in ("host", "content-length", "transfer-encoding"):
            forward_headers[key] = value

    body = await request.body()

    logger.info(f"Proxying {request.method} {full_path} -> {target_url}")

    # Health-check EC2 before long request
    try:
        async with httpx.AsyncClient(timeout=5) as probe:
            health = await probe.get(f"{EC2_ML_HOST}/health")
            health.raise_for_status()
    except Exception:
        logger.error(f"EC2 ML worker unreachable at {EC2_ML_HOST}")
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
        logger.error(f"Proxy timeout after {EC2_PROXY_TIMEOUT}s for {full_path}")
        return Response(
            content='{"success":false,"error":"ML processing timed out","code":"ML_TIMEOUT"}',
            status_code=504,
            media_type="application/json",
        )
    except httpx.ConnectError:
        logger.error(f"Cannot connect to EC2 at {EC2_ML_HOST}")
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
