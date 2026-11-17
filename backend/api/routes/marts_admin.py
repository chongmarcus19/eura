"""Founder review tool for web mart requests: GET /marts/admin (the page) + /marts/admin/api/*.

AUTH. One shared key, MARTS_ADMIN_KEY on Railway, sent as the X-Admin-Key header and
compared in constant time. Unset (or shorter than _MIN_KEY_LEN) = every API route is a
404, so a deploy without the key exposes nothing. The page shell itself is public and
holds no data; it asks for the key and keeps it in sessionStorage for the tab.

SAME ORIGIN ON PURPOSE. The page is served from this API, so its calls are same-origin:
no CORS change, and X-Admin-Key never has to be an allowed cross-origin header. Nothing
admin-related lives in the public eura.style repo.

THE PAGE RENDERS STRANGERS' TEXT (briefs, lines, answers). admin.js builds the DOM with
textContent only, and the page is served with a CSP that allows only 'self' scripts, so a
brief containing <script> can't run and read the key.

ROUTE ORDER. Register this router BEFORE marts_router: a future GET /marts/{id} would
otherwise capture /marts/admin.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import os
import uuid
from functools import partial
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from api.schemas import ApiResponse
from services.mart_intake import notify, review

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/marts/admin", tags=["Marts admin"], include_in_schema=False)

_MIN_KEY_LEN = 24
_PAGE_DIR = Path(__file__).resolve().parent.parent.parent / "services" / "mart_intake" / "admin_page"
_PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self' blob: https: http:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


def _configured_key() -> str | None:
    key = os.getenv("MARTS_ADMIN_KEY", "").strip()
    if not key:
        return None
    if len(key) < _MIN_KEY_LEN:
        logger.warning(f"[MART_REVIEW] MARTS_ADMIN_KEY is shorter than {_MIN_KEY_LEN} chars; review API disabled")
        return None
    return key


def require_admin(x_admin_key: str | None = Header(default=None)) -> None:
    key = _configured_key()
    if key is None:
        raise HTTPException(status_code=404, detail="Not Found")
    if not x_admin_key or not hmac.compare_digest(x_admin_key.encode(), key.encode()):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Wrong admin key.",
            headers={"X-Error-Code": "MARTS_ADMIN_UNAUTHORIZED"},
        )


def _public_base() -> str:
    return os.getenv("MARTS_PUBLIC_URL", "https://eura.style")


async def _run(fn, *args):
    """Run a review call off the event loop and map its errors to HTTP."""
    try:
        return await asyncio.to_thread(fn, *args)
    except review.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except review.ReviewError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    except review.Conflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except review.DeliveryFailed as e:
        raise HTTPException(status_code=502, detail=str(e), headers={"X-Error-Code": "MARTS_DELIVERY_FAILED"}) from None


# ---------------------------------------------------------------- page


@router.get("", response_class=FileResponse)
async def review_page():
    return FileResponse(_PAGE_DIR / "index.html", media_type="text/html", headers=_PAGE_HEADERS)


@router.get("/admin.js", response_class=FileResponse)
async def review_script():
    return FileResponse(_PAGE_DIR / "admin.js", media_type="text/javascript", headers=_PAGE_HEADERS)


@router.get("/admin.css", response_class=FileResponse)
async def review_styles():
    return FileResponse(_PAGE_DIR / "admin.css", media_type="text/css", headers=_PAGE_HEADERS)


# ---------------------------------------------------------------- api

api = APIRouter(prefix="/api", dependencies=[Depends(require_admin)])


@api.get("/queue", response_model=ApiResponse)
async def queue(status_: str = Query(",".join(review.OPEN_STATUSES), alias="status")):
    statuses = tuple(s.strip() for s in status_.split(",") if s.strip())
    data = await _run(review.list_queue, statuses)
    return {
        "success": True,
        "data": {"submissions": data, "reject_reasons": list(review.REJECT_REASONS)},
    }


@api.get("/references/{ref_id}/photo")
async def photo(ref_id: uuid.UUID):
    data, content_type = await _run(review.get_photo, str(ref_id))
    return Response(content=data, media_type=content_type, headers={"Cache-Control": "private, no-store"})


class ReferenceAssign(BaseModel):
    # Required but nullable: null = back to "match it for me". (Body(..., embed=True)
    # treats an explicit null as missing and 422s, which broke exactly that case.)
    mart_id: uuid.UUID | None


@api.patch("/references/{ref_id}", response_model=ApiResponse)
async def assign_reference(ref_id: uuid.UUID, body: ReferenceAssign):
    data = await _run(review.assign_reference, str(ref_id), str(body.mart_id) if body.mart_id else None)
    return {"success": True, "data": data}


@api.post("/marts/{mart_id}/items", response_model=ApiResponse, status_code=status.HTTP_201_CREATED)
async def add_item(mart_id: uuid.UUID, body: dict[str, Any] = Body(...)):
    data = await _run(review.add_item, str(mart_id), body)
    return {"success": True, "data": data}


@api.patch("/items/{item_id}", response_model=ApiResponse)
async def update_item(item_id: uuid.UUID, body: dict[str, Any] = Body(...)):
    data = await _run(review.update_item, str(item_id), body)
    return {"success": True, "data": data}


@api.patch("/marts/{mart_id}", response_model=ApiResponse)
async def update_mart(mart_id: uuid.UUID, body: dict[str, Any] = Body(...)):
    data = await _run(review.update_mart, str(mart_id), body)
    return {"success": True, "data": data}


@api.put("/marts/{mart_id}/order", response_model=ApiResponse)
async def reorder(mart_id: uuid.UUID, item_ids: list[uuid.UUID] = Body(..., embed=True)):
    data = await _run(review.reorder_items, str(mart_id), [str(i) for i in item_ids])
    return {"success": True, "data": data}


@api.post("/marts/{mart_id}/publish", response_model=ApiResponse)
async def publish(
    mart_id: uuid.UUID,
    send_email: bool = Body(True, embed=True),
    personal_message: str | None = Body(None, embed=True, max_length=2000),
):
    sender = None
    if send_email:
        sender = (
            partial(notify.send_delivery, personal_message=personal_message)
            if personal_message
            else notify.send_delivery
        )
    data = await _run(review.publish, str(mart_id), _public_base(), sender)
    logger.info(f"[MART_REVIEW] published mart={data['id']} approved={data['approved']} emailed={data['emailed']}")
    # The link (with its token) goes back to the founder so they can forward it by hand
    # if the email lands in spam. It is never logged.
    return {"success": True, "data": data}


@api.post("/email-preview", response_model=ApiResponse)
async def email_preview(personal_message: str | None = Body(None, embed=True, max_length=2000)):
    subject, _, text = notify.delivery_content("[Your customer's private Mart link]", personal_message)
    return {"success": True, "data": {"subject": subject, "text": text}}


@api.post("/marts/{mart_id}/refresh", response_model=ApiResponse)
async def refresh(mart_id: uuid.UUID):
    data = await _run(review.publish_refresh, str(mart_id), _public_base(), notify.send_refresh)
    return {"success": True, "data": data}


router.include_router(api)
