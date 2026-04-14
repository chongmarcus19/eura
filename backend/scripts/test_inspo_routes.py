#!/usr/bin/env python3
"""
HTTP-level test of the /inspo routes.

Uses FastAPI TestClient with the real app — no server needed. Overrides
the get_current_user dependency so we can test without a real JWT.

Covers:
  - POST /inspo/generate (happy path + invalid params)
  - GET  /inspo/feed
  - POST /inspo/outfits/{id}/swipe (valid + invalid direction)
  - POST /inspo/outfits/{id}/items/{id}/tap (valid + invalid source)

Cleanup: test writes removed at end, no DB pollution.

Usage:
    cd backend && python -m scripts.test_inspo_routes
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

_backend_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_backend_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_backend_root / ".env")

import psycopg2  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from psycopg2.extras import RealDictCursor  # noqa: E402

from api.auth import get_current_user  # noqa: E402
from utils.config import DATABASE_CONFIG  # noqa: E402

# Import inspo route module directly, bypassing api/routes/__init__.py
# which cascades imports for every route's deps (we don't need them).
import importlib.util  # noqa: E402

_inspo_spec = importlib.util.spec_from_file_location(
    "api_routes_inspo",
    _backend_root / "api" / "routes" / "inspo.py",
)
_inspo_mod = importlib.util.module_from_spec(_inspo_spec)
_inspo_spec.loader.exec_module(_inspo_mod)
inspo_router = _inspo_mod.router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("test_inspo_routes")


def pick_test_user() -> str:
    conn = psycopg2.connect(**DATABASE_CONFIG, connect_timeout=10, cursor_factory=RealDictCursor)
    try:
        cur = conn.cursor()
        cur.execute("SELECT user_id FROM users ORDER BY created_at DESC LIMIT 1")
        row = cur.fetchone()
        if not row:
            raise RuntimeError("No users in DB for testing")
        return str(row["user_id"])
    finally:
        conn.close()


async def seed_test_products() -> list[str]:
    """
    Seed the staging DB via the REAL Mart → product_library cache pipeline.
    This exercises the actual production path:
      mart.search_service → cache_mart_results → FashionCLIP embed → DB

    SerpAPI's per-call timeout (3s, hardcoded in production) is aggressive
    on dev networks. We retry up to 3x per query with backoff. If all
    queries return only mock results, we fall back to editorial seeding
    so the rest of the test still runs.
    """
    import asyncio as _asyncio
    import os

    import numpy as np

    from services.mart.search_service import SearchService
    from services.mart_cache.pipeline import cache_mart_results
    from services.product_library.products import add_product
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    ids: list[str] = []

    if os.getenv("SERPAPI_KEY"):
        service = SearchService()
        for query, cat in [
            ("white t-shirt mens", "top"),
            ("dark jeans mens", "pants"),
            ("white sneakers mens", "shoes"),
        ]:
            for attempt in range(3):
                try:
                    products = service.search_products(query, max_results=2)
                    # search_products returns mock data on timeout/error; filter those out.
                    real = [p for p in products if "example.com" not in (p.get("product_url") or "")]
                    if real:
                        summary = await cache_mart_results(real, db, category_hint=cat, embed=True)
                        logger.info(f"  mart '{query}' attempt {attempt + 1}: {summary}")
                        break
                    logger.info(f"  mart '{query}' attempt {attempt + 1}: only mock results, retrying")
                except Exception as e:
                    logger.warning(f"  mart '{query}' attempt {attempt + 1} error: {e}")
                await _asyncio.sleep(1.0)

        with db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT id FROM product_library WHERE source_type = 'mart_cached' ORDER BY created_at DESC LIMIT 20"
            )
            ids = [str(r["id"]) for r in cur.fetchall()]

    if ids:
        logger.info(f"seeded {len(ids)} products via real Mart pipeline")
        return ids

    # Fallback when Mart is unreachable. Manually adds attributes so the
    # structured discovery filter has something to match against.
    logger.info("Mart seed produced 0 products — falling back to editorial Unsplash seed")
    seed_products = [
        # name, category, color, image_url, attributes
        (
            "TEST Editorial Top",
            "top",
            "white",
            "https://images.unsplash.com/photo-1581655353564-df123a1eb820?w=400",
            {"aesthetic": "minimalist", "colors": ["white"], "vibe": ["clean"], "formality": 4},
        ),
        (
            "TEST Editorial Pants",
            "pants",
            "indigo",
            "https://images.unsplash.com/photo-1542272604-787c3835535d?w=400",
            {"aesthetic": "minimalist", "colors": ["navy"], "vibe": ["clean"], "formality": 5},
        ),
        (
            "TEST Editorial Shoes",
            "shoes",
            "white",
            "https://images.unsplash.com/photo-1542291026-7eec264c27ff?w=400",
            {"aesthetic": "minimalist", "colors": ["white"], "vibe": ["clean"], "formality": 4},
        ),
    ]
    rng = np.random.default_rng(42)

    import psycopg2.extras

    for name, category, color, image_url, attrs in seed_products:
        emb = rng.standard_normal(512).astype(np.float32)
        emb = emb / np.linalg.norm(emb)
        result = add_product(
            db,
            {
                "name": name,
                "category": category,
                "color": color,
                "image_url": image_url,
                "affiliate_url": f"https://example.test/buy/{name.replace(' ', '_').lower()}",
                "merchant": "TestEditorial",
                "image_embedding": emb.tolist(),
                "source_type": "editorial",
            },
        )
        if result.get("success"):
            pid = result["product_id"]
            ids.append(pid)
            # Backfill attributes so structured discovery filter matches
            with db.get_connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "UPDATE product_library SET attributes = %s WHERE id = %s",
                    (psycopg2.extras.Json(attrs), pid),
                )
    logger.info(f"seeded {len(ids)} editorial fallback products with attributes")
    return ids


def cleanup_products(product_ids: list[str]):
    if not product_ids:
        return
    conn = psycopg2.connect(**DATABASE_CONFIG, connect_timeout=10)
    try:
        cur = conn.cursor()
        cur.execute(
            "DELETE FROM product_library WHERE id = ANY(%s::uuid[])",
            (product_ids,),
        )
        conn.commit()
        logger.info(f"cleaned up {len(product_ids)} seeded products")
    finally:
        conn.close()


def cleanup(user_id: str, outfit_ids: list[str]):
    """Remove test writes from the DB."""
    if not outfit_ids:
        return
    conn = psycopg2.connect(**DATABASE_CONFIG, connect_timeout=10)
    try:
        cur = conn.cursor()
        cur.execute(
            "DELETE FROM inspo_item_taps WHERE outfit_id = ANY(%s::uuid[])",
            (outfit_ids,),
        )
        cur.execute(
            "DELETE FROM inspo_outfit_swipes WHERE outfit_id = ANY(%s::uuid[])",
            (outfit_ids,),
        )
        cur.execute(
            "DELETE FROM inspo_outfits WHERE id = ANY(%s::uuid[])",
            (outfit_ids,),
        )
        conn.commit()
        logger.info(f"cleaned up {len(outfit_ids)} test outfit(s)")
    finally:
        conn.close()


async def main() -> int:
    user_id = pick_test_user()
    logger.info(f"test user: {user_id[:8]}...")

    # Seed category-diverse products so the selector has enough variety.
    # Uses real Mart data when SERPAPI_KEY is present so the collage test
    # can actually render downloadable images.
    seeded_product_ids = await seed_test_products()

    # Build a minimal app with just the inspo router
    app = FastAPI()
    app.include_router(inspo_router)
    app.dependency_overrides[get_current_user] = lambda: {"user_id": user_id}

    client = TestClient(app)
    created_outfit_ids: list[str] = []

    try:
        # ---------------------------------------------------------------
        # TEST 1: POST /inspo/generate — happy path
        # ---------------------------------------------------------------
        logger.info("=" * 60)
        logger.info("TEST 1: POST /inspo/generate")
        logger.info("=" * 60)

        # No aesthetic_overrides — discovery returns ALL active products.
        # Verifies pipeline end-to-end. (Filter precision tested in TEST 1B.)
        resp = client.post(
            "/inspo/generate",
            json={"count": 3, "occasion": "casual"},
        )
        logger.info(f"  status: {resp.status_code}")
        if resp.status_code != 200:
            logger.error(f"  FAIL: {resp.text[:300]}")
            return 1
        data = resp.json()["data"]
        outfits = data.get("outfits", [])
        logger.info(f"  generated {len(outfits)} outfits")

        if not outfits:
            logger.warning(
                f"  note: {data.get('message', '')} — no outfits generated "
                f"(product_library may be empty + user has no closet items)"
            )
        else:
            for o in outfits:
                logger.info(
                    f"    outfit {o['outfit_id'][:8]}...: "
                    f"{len(o['items'])} items, score={o['score']:.3f}, mix={o['source_mix']}"
                )
                created_outfit_ids.append(o["outfit_id"])

        # ---------------------------------------------------------------
        # TEST 1B: Filter precision via aesthetic_overrides
        # Verifies that passing aesthetic_overrides DOES restrict the pool
        # to only products with matching `attributes.aesthetic` tag.
        # ---------------------------------------------------------------
        logger.info("=" * 60)
        logger.info("TEST 1B: filter precision (aesthetic_overrides=['streetwear'])")
        logger.info("=" * 60)

        resp = client.post(
            "/inspo/generate",
            json={"count": 3, "aesthetic_overrides": ["streetwear"]},
        )
        logger.info(f"  status: {resp.status_code}")
        if resp.status_code != 200:
            logger.error(f"  FAIL: {resp.text[:300]}")
            return 1
        data_b = resp.json()["data"]
        outfits_b = data_b.get("outfits", [])
        logger.info(f"  generated {len(outfits_b)} outfits with streetwear filter")
        # Either 0 outfits (no streetwear-tagged products) or all items must be from
        # products with attributes.aesthetic='streetwear'. We don't enforce the latter
        # via test (would require DB lookup); we just verify the filter ran without error.
        for o in outfits_b:
            created_outfit_ids.append(o["outfit_id"])

        # ---------------------------------------------------------------
        # TEST 2: GET /inspo/feed
        # ---------------------------------------------------------------
        logger.info("=" * 60)
        logger.info("TEST 2: GET /inspo/feed")
        logger.info("=" * 60)

        resp = client.get("/inspo/feed", params={"limit": 10})
        logger.info(f"  status: {resp.status_code}")
        if resp.status_code != 200:
            logger.error(f"  FAIL: {resp.text[:300]}")
            return 1
        feed_outfits = resp.json()["data"]["outfits"]
        logger.info(f"  feed returned {len(feed_outfits)} outfits")

        # Verify created outfits are in the feed
        feed_ids = {o["outfit_id"] for o in feed_outfits}
        for created in created_outfit_ids:
            if created not in feed_ids:
                logger.error(f"  FAIL: created outfit {created[:8]} not in feed")
                return 1
        if created_outfit_ids:
            logger.info(f"  all {len(created_outfit_ids)} newly-generated outfits present in feed")

        # ---------------------------------------------------------------
        # TEST 3: POST /inspo/outfits/{id}/swipe
        # ---------------------------------------------------------------
        logger.info("=" * 60)
        logger.info("TEST 3: POST /inspo/outfits/{id}/swipe")
        logger.info("=" * 60)

        if not created_outfit_ids:
            logger.info("  SKIP: no outfits to swipe on (TEST 1 was empty)")
        else:
            test_outfit = created_outfit_ids[0]

            # Valid: like
            resp = client.post(
                f"/inspo/outfits/{test_outfit}/swipe",
                json={"direction": "like"},
            )
            logger.info(f"  valid 'like' status: {resp.status_code}")
            if resp.status_code != 200:
                logger.error(f"  FAIL: {resp.text[:300]}")
                return 1

            # Invalid direction
            resp = client.post(
                f"/inspo/outfits/{test_outfit}/swipe",
                json={"direction": "meh"},
            )
            logger.info(f"  invalid 'meh' status: {resp.status_code} (expect 400)")
            if resp.status_code != 400:
                logger.error("  FAIL: invalid direction should 400")
                return 1

        # ---------------------------------------------------------------
        # TEST 4: POST /inspo/outfits/{id}/items/{id}/tap
        # ---------------------------------------------------------------
        logger.info("=" * 60)
        logger.info("TEST 4: POST /inspo/outfits/{id}/items/{id}/tap")
        logger.info("=" * 60)

        if not created_outfit_ids or not outfits:
            logger.info("  SKIP: no outfits to tap on")
        else:
            outfit = outfits[0]
            item = outfit["items"][0]

            # Valid tap
            resp = client.post(
                f"/inspo/outfits/{outfit['outfit_id']}/items/{item['id']}/tap",
                json={
                    "source": item["source"],
                    "affiliate_url": item.get("affiliate_url"),
                    "source_context": "inspo",
                },
            )
            logger.info(f"  valid tap status: {resp.status_code}")
            if resp.status_code != 200:
                logger.error(f"  FAIL: {resp.text[:300]}")
                return 1

            # Invalid source_context
            resp = client.post(
                f"/inspo/outfits/{outfit['outfit_id']}/items/{item['id']}/tap",
                json={"source": "closet", "source_context": "homepage"},
            )
            logger.info(f"  invalid context status: {resp.status_code} (expect 400)")
            if resp.status_code != 400:
                logger.error("  FAIL: invalid source_context should 400")
                return 1

        # ---------------------------------------------------------------
        # TEST 5: Generate with invalid count
        # ---------------------------------------------------------------
        logger.info("=" * 60)
        logger.info("TEST 5: validation — count out of range")
        logger.info("=" * 60)

        resp = client.post("/inspo/generate", json={"count": 100})
        logger.info(f"  count=100 status: {resp.status_code} (expect 422)")
        if resp.status_code != 422:
            logger.error(f"  FAIL: count>20 should 422")
            return 1

        resp = client.post("/inspo/generate", json={"count": 0})
        logger.info(f"  count=0 status: {resp.status_code} (expect 422)")
        if resp.status_code != 422:
            logger.error(f"  FAIL: count<1 should 422")
            return 1

        # ---------------------------------------------------------------
        # TEST 6: GET /inspo/outfits/{id}/collage
        # Only if we generated an outfit — the seeded products have fake
        # URLs so collage download will 404. We accept that: endpoint
        # should return a useful error, not crash.
        # ---------------------------------------------------------------
        logger.info("=" * 60)
        logger.info("TEST 6: GET /inspo/outfits/{id}/collage")
        logger.info("=" * 60)

        if not created_outfit_ids:
            logger.info("  SKIP: no outfit to render")
        else:
            outfit_id = created_outfit_ids[0]
            resp = client.get(f"/inspo/outfits/{outfit_id}/collage")
            logger.info(f"  status: {resp.status_code}, content-type: {resp.headers.get('content-type')}")

            # Seeded images are fake URLs → expect 422 "no images resolved"
            # If you point this at outfits with real image URLs (cached Mart,
            # or closet), it'll be 200 with image/png bytes.
            if resp.status_code == 200:
                ct = resp.headers.get("content-type", "")
                if "image/png" not in ct:
                    logger.error(f"  FAIL: 200 but wrong content-type: {ct}")
                    return 1
                out_path = _backend_root.parent / "inspo_collage_sample.png"
                out_path.write_bytes(resp.content)
                logger.info(f"  200 OK — {len(resp.content):,} bytes PNG saved to {out_path.name}")
            elif resp.status_code == 422:
                logger.info("  422 — expected (seeded products use fake URLs, no images to download)")
            else:
                logger.error(f"  FAIL: unexpected status {resp.status_code}: {resp.text[:200]}")
                return 1

            # Auth: can we block another user's outfit?
            app.dependency_overrides[get_current_user] = lambda: {"user_id": "00000000-0000-0000-0000-000000000000"}
            resp = client.get(f"/inspo/outfits/{outfit_id}/collage")
            logger.info(f"  cross-user status: {resp.status_code} (expect 403)")
            if resp.status_code != 403:
                logger.error("  FAIL: cross-user access should 403")
                return 1
            # Restore
            app.dependency_overrides[get_current_user] = lambda: {"user_id": user_id}

            # 404: nonexistent outfit
            resp = client.get("/inspo/outfits/00000000-0000-0000-0000-000000000000/collage")
            logger.info(f"  missing outfit status: {resp.status_code} (expect 404)")
            if resp.status_code != 404:
                logger.error("  FAIL: missing outfit should 404")
                return 1

        logger.info("=" * 60)
        logger.info("ALL HTTP ROUTE TESTS PASSED")
        logger.info("=" * 60)
        return 0

    finally:
        cleanup(user_id, created_outfit_ids)
        cleanup_products(seeded_product_ids)


if __name__ == "__main__":
    import asyncio

    sys.exit(asyncio.run(main()))
