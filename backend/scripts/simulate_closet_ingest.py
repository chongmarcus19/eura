#!/usr/bin/env python3
"""Simulate the internal-closet ingest end-to-end from a single photo — no phone required.

Drives the SAME pipeline as the camera hook (PR #304) directly, bypassing hume/WebSocket:

    photo -> LocalSegmenter (GPT-4V classify + FASHN segment) -> FashionCLIP embed
          -> extract_seen_items -> persist_seen_item (dedup) -> closet_db.add_seen_item

It prints the user's closet BEFORE and AFTER, then re-runs the SAME photo to show dedup
(the second pass should MERGE, not insert a duplicate).

Photo source (choose one):
    --url URL     any image URL
    --path FILE   a local image file
    --mart        pull a product image_url from a cached mart feed fixture
                  (services/mart/harness/fixtures/*.json) — i.e. a leftover feed photo

FOUNDER-RUN. Needs, on your machine:
    - live CV weights (FASHN/SegFormer + Marqo-FashionCLIP) and OPENAI_API_KEY,
    - a Postgres reachable via DATABASE_URL / DB_* with migration 042 applied.
This wires the exact seams closet_ingest._build_ingest_deps needs — once it validates here,
port classify_fn / embed_fn / existing_fetch straight into _build_ingest_deps.

SCOPE: all three routes are wired — worn/handheld (FASHN), non-worn (rembg u2net, gated on
CV_NONWORN_MODEL), and jewelry_only (CLIPSeg). rembg is validated end-to-end via the dry-run;
CLIPSeg still wants a real jewelry frame to confirm against live weights. Writes to the DB
under a throwaway user id (default: "sim-test-user") — point DATABASE_URL at a dev DB, or
use --user to isolate.

Usage:
    cd backend
    python -m scripts.simulate_closet_ingest --mart
    python -m scripts.simulate_closet_ingest --url https://example.com/oxford-shirt.jpg
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
from PIL import Image

from controller.closet_ingest import ingest_frame
from controller.local_segmenter import LocalSegmenter
from services.closet.extract import extract_seen_items
from services.closet.persist import to_add_seen_item_kwargs
from services.closet.seen_item import SeenItem

BACKEND = Path(__file__).resolve().parent.parent
FIXTURES = BACKEND / "services" / "mart" / "harness" / "fixtures"


# --------------------------------------------------------------------------- #
# Photo sources
# --------------------------------------------------------------------------- #
def _fetch_url(url: str) -> bytes:
    # A browser UA reduces (does not eliminate) hotlink 403s on gstatic thumbnails.
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (EuraClosetSim)"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read()


def _iter_image_urls(obj):
    """Recursively yield every "image_url" string in a decoded JSON blob."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "image_url" and isinstance(v, str) and v.startswith("http"):
                yield v
            else:
                yield from _iter_image_urls(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _iter_image_urls(v)


def _mart_photo() -> tuple[bytes, str]:
    """Pull a product image from a cached mart feed fixture. Prefer serpapi-hosted images
    (reliably fetchable) over gstatic thumbnails (hotlink-protected, often 403)."""
    fixtures = sorted(FIXTURES.glob("*.json"))
    urls: list[str] = []
    for fx in fixtures:
        try:
            urls.extend(_iter_image_urls(json.loads(fx.read_text(encoding="utf-8"))))
        except Exception:
            continue
    # De-dup, keep order; serpapi.com first, gstatic last.
    seen: set[str] = set()
    ordered = [u for u in urls if not (u in seen or seen.add(u))]
    ordered.sort(key=lambda u: ("gstatic" in u, "encrypted-tbn" in u))
    if not ordered:
        raise SystemExit(f"No product image_url found in {FIXTURES}")
    for url in ordered:
        try:
            return _fetch_url(url), url
        except Exception as e:  # try the next candidate
            print(f"  (skipping unfetchable {url[:60]}... - {e})")
    raise SystemExit("Could not fetch any mart product image (all candidates failed).")


def load_photo(args) -> tuple[bytes, str]:
    if args.url:
        return _fetch_url(args.url), args.url
    if args.path:
        return Path(args.path).read_bytes(), args.path
    return _mart_photo()


# --------------------------------------------------------------------------- #
# Real dependency seams (this is the founder wiring, in one inspectable place)
# --------------------------------------------------------------------------- #
class SimLocalSegmenter(LocalSegmenter):
    """LocalSegmenter that decodes raw bytes -> RGB before segmenting. The base LocalSegmenter
    now decodes bytes itself via _ensure_rgb (idempotent — an array passes straight through), so
    this override is redundant belt-and-suspenders kept only to make the decode explicit in the
    one place the founder inspects the seams."""

    def _run_segmentation(self, frame, route, analysis):
        rgb = np.array(Image.open(io.BytesIO(frame)).convert("RGB"))
        return super()._run_segmentation(rgb, route, analysis)


def build_classify_fn():
    from services.llm.openai_client import OpenAIClient

    client = OpenAIClient()

    def classify_fn(frame_bytes: bytes) -> dict:
        # Reuses the LIVE classify (same call image_processing._analyze_frame_batched makes).
        return asyncio.run(
            client.analyze_frame_comprehensive_async(image_data=frame_bytes, include_clipseg_prompt=True)
        )

    return classify_fn


def build_embed_fn():
    from services.computer_vision.fashion_clip import generate_image_embedding, load_fashionclip_model

    model, processor = load_fashionclip_model()

    def embed_fn(cutout):
        # cutout is an RGBA numpy crop (ExtractedItem.cutout_png). Flatten onto white -> RGB,
        # mirroring image_processing.py:654-674, then FashionCLIP-embed.
        rgba = Image.fromarray(cutout, mode="RGBA")
        rgb = Image.new("RGB", rgba.size, (255, 255, 255))
        rgb.paste(rgba, mask=rgba.split()[3])
        return generate_image_embedding(model, processor, rgb)

    return embed_fn


def _row_to_seen_item(row: dict) -> SeenItem:
    emb = row.get("image_embedding")
    if isinstance(emb, str):  # pgvector may hand back a "[..]" string depending on registration
        emb = [float(x) for x in emb.strip("[]").split(",") if x.strip()]
    return SeenItem(
        item_id=str(row.get("item_id")) if row.get("item_id") else None,
        user_id=str(row.get("user_id")) if row.get("user_id") else None,
        name=row.get("name"),
        category=row.get("category"),
        subcategory=row.get("subcategory"),
        color=row.get("color"),
        brand=row.get("brand"),
        layer_position=row.get("layer_position"),
        source=row.get("source"),
        confidence=row.get("confidence"),
        image_embedding=emb,
        lifecycle_state=row.get("lifecycle_state") or "ACTIVE",
    )


# --------------------------------------------------------------------------- #
def _print_closet(db, user_id: str, label: str) -> list[dict]:
    rows = db.get_user_items(user_id, lifecycle_states=["ACTIVE"], include_embeddings=True)
    print(f"\n{label}: {len(rows)} item(s) for user={user_id!r}")
    for r in rows:
        has_emb = bool(r.get("image_embedding"))
        conf = r.get("confidence")
        print(
            f"  - {str(r.get('item_id'))[:8]}  {r.get('category')!r:<14} "
            f"color={r.get('color')!r:<12} source={r.get('source')!r:<8} "
            f"confidence={conf}  embedding={'yes' if has_emb else 'NO'}"
        )
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--url", help="image URL")
    src.add_argument("--path", help="local image file")
    src.add_argument("--mart", action="store_true", help="use a cached mart feed product image")
    ap.add_argument("--user", default="sim-test-user", help="throwaway user id to write under")
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="extract + PRINT the SeenItem(s) only — no DB read/write, no dedup (safe against prod)",
    )
    args = ap.parse_args()
    if not (args.url or args.path or args.mart):
        args.mart = True  # default source

    print("Loading photo...")
    frame, origin = load_photo(args)
    print(f"  got {len(frame)} bytes from {origin[:80]}")

    if args.dry_run:
        print("Wiring vision pipeline (GPT-4V classify + FASHN segment + FashionCLIP embed) [DRY-RUN, no DB]...")
        segmenter = SimLocalSegmenter(classify_fn=build_classify_fn())
        embed_fn = build_embed_fn()
        items, meta = extract_seen_items(frame, segmenter=segmenter, embed_fn=embed_fn, user_id=args.user)
        print(
            f"\n  route={meta.get('route')} image_type={meta.get('image_type')} "
            f"is_jewelry_only={meta.get('is_jewelry_only')}"
        )
        print(f"  extracted {len(items)} SeenItem(s):")
        for it in items:
            emb = it.image_embedding or []
            print(
                f"    - category={it.category!r} subcategory={it.subcategory!r} color={it.color!r} "
                f"layer={it.layer_position!r} source={it.source!r} confidence={it.confidence} "
                f"name={(it.name or '')[:40]!r} embedding_dim={len(emb)}"
            )
        if not items:
            print("  (no items extracted — check the route above; the segmentor found nothing)")
        return

    from services.storage.closet_db import ClosetDatabase

    print("Wiring live pipeline (GPT-4V classify + FASHN segment + FashionCLIP embed + DB)...")
    db = ClosetDatabase()
    segmenter = SimLocalSegmenter(classify_fn=build_classify_fn())
    embed_fn = build_embed_fn()

    def existing_fetch(uid):
        return [_row_to_seen_item(r) for r in db.get_user_items(uid, include_embeddings=True)]

    def insert_fn(item):
        return db.add_seen_item(**to_add_seen_item_kwargs(item))

    deps = dict(segmenter=segmenter, embed_fn=embed_fn, existing_fetch=existing_fetch, insert_fn=insert_fn)

    _print_closet(db, args.user, "CLOSET BEFORE")

    print("\n=== PASS 1: ingest the photo ===")
    summary = ingest_frame(frame, user_id=args.user, **deps)
    print(f"  route={summary['meta'].get('route')} image_type={summary['meta'].get('image_type')}")
    print(f"  extracted={summary['extracted']} inserted={summary['inserted']} merged={summary['merged']}")
    _print_closet(db, args.user, "CLOSET AFTER PASS 1")

    print("\n=== PASS 2: same photo again (expect dedup -> merged, 0 inserted) ===")
    summary2 = ingest_frame(frame, user_id=args.user, **deps)
    print(f"  extracted={summary2['extracted']} inserted={summary2['inserted']} merged={summary2['merged']}")
    if summary2["inserted"] == 0 and summary2["merged"] >= 1:
        print("  [OK] dedup works — the same garment did not create a duplicate row.")
    else:
        print("  [WARN] expected a merge on the second pass — check the dedup bands / embedding round-trip.")


if __name__ == "__main__":
    main()
