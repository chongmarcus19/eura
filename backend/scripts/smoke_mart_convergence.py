"""Live end-to-end smoke for the converged Mart feed (Slice 1a).

Drives the REAL production path — mart_factory.build_mart -> harness engine (real SerpAPI +
real need-gen LLM + brand_gate_filtered_sourced) -> app_feed.build_app_feed_response — for a
realistic profile, then prints the drop the way GET /mart/feed would return it. Hits real APIs
(costs money; ~30-90s). No server/auth/DB needed for the engine part.

Run:  cd backend && source venv/bin/activate && python scripts/smoke_mart_convergence.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")

from services.mart.app_feed import build_app_feed_response  # noqa: E402  (env must load first)
from services.mart.mart_factory import MART_CONFIG, build_mart  # noqa: E402

PROFILE = {
    "gender": "men",
    "taste_identity": "old-money prep, tailored ivy, quiet luxury",
    "preferences": ["oxford cloth", "loafers", "earthy neutrals"],
    "rejections": ["big logos", "fast fashion"],
    "owns": ["navy blazer", "white oxford shirt"],
    "color_palette": {"undertone": "warm", "best_colors": ["camel", "olive", "navy"]},
}


async def main() -> None:
    print(f"=== building drop via factory (config={MART_CONFIG}) ===", flush=True)
    # Real seams: no injected fakes -> default SerpAPI search + default need-gen completer.
    # looks default to the eura_mart_looks set (empty on main -> standalone-only, honest v1).
    mart = build_mart(PROFILE)
    await mart.ensure_feed()

    data = build_app_feed_response(mart.feed, closet_size=len(PROFILE["owns"]))

    print(
        f"\nmode={data['mode']} item_count={data['item_count']} looks={len(data['looks'])} "
        f"page={data['page']} has_more={data['has_more']}"
    )
    print(f"feed_meta={json.dumps(data['feed_meta'])}")
    print(f"message: {data['message']}\n")

    print("=== standalone items (as the app grid renders them) ===")
    for i, it in enumerate(data["items"], 1):
        pid = it["product_id"]
        synth = " (synth)" if pid.startswith("syn_") else ""
        print(f"{i}. {it['brand']} — {it['title']}")
        print(f"     {it['price']} {it['currency']} | origin={it['origin']} category={it['category']}")
        print(f"     product_id={pid}{synth}")
        print(f"     buy: {it['product_url']}")

    if data["looks"]:
        print("\n=== looks (Look card / data.looks[]) ===")
        for lk in data["looks"]:
            print(f"* {lk['name']} [{lk['taste_lane']}] id={lk['product_id']} pieces={lk['item_count']}")
            for pc in lk["items"]:
                print(f"    - {pc['brand']} {pc['title']} ({pc['product_id']})")

    # contract sanity — the never-remove fields the iOS client reads
    required = {
        "product_id",
        "title",
        "brand",
        "price",
        "currency",
        "image_url",
        "product_url",
        "source",
        "origin",
        "mode",
    }
    ok = all(not (required - set(it)) for it in data["items"])
    real_ids = sum(1 for it in data["items"] if not it["product_id"].startswith("syn_"))
    print(f"\n[contract] every item has the required fields: {ok}")
    print(f"[product_id] real SerpAPI ids: {real_ids}/{len(data['items'])}")


if __name__ == "__main__":
    asyncio.run(main())
