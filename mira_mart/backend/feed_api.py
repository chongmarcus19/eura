"""Feed API — two-mode feed (starter / gap)."""

import logging
from typing import Dict, List, Any

from flask import jsonify, request

try:
    from .gap_mapper import (
        map_gap_to_query,
        gap_to_hypothetical,
        get_starter_essentials,
    )
    from .mira_client import MiraClient
    from .search_service import SearchService
except ImportError:
    from gap_mapper import map_gap_to_query, gap_to_hypothetical, get_starter_essentials
    from mira_client import MiraClient
    from search_service import SearchService

logger = logging.getLogger(__name__)
search = SearchService()

MODE_THRESHOLD = 20


def get_auth_token() -> str | None:
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:]
    return None


def determine_mode(client: MiraClient) -> tuple:
    count = client.get_closet_count()
    mode = "gap" if count >= MODE_THRESHOLD else "starter"
    return mode, count


def build_starter_feed(
    client: MiraClient, max_per_essential: int = 3
) -> Dict[str, Any]:
    gap_report = client.get_gaps()
    next_purchases = gap_report.get("nextPurchases", [])
    gender = gap_report.get("stats", {}).get("gender", "male")

    essentials = get_starter_essentials(next_purchases, gender=gender)
    items: List[Dict[str, Any]] = []

    for essential in essentials:
        products = search.search_products(
            query=essential["query"], max_results=max_per_essential
        )
        for product in products:
            product["gap_id"] = essential["label"].lower().replace(" ", "-")
            product["gap_title"] = essential["label"]
            product["mode"] = "starter"
            product["integration_score"] = None
            product["outfit_unlock_count"] = None
            product["best_pairings"] = []
        items.extend(products)

    return {
        "mode": "starter",
        "item_count": len(items),
        "closet_size": gap_report.get("stats", {}).get("totalItems", 0),
        "items": items,
        "message": "Build your foundation — these essentials go with everything",
    }


def build_gap_feed(
    client: MiraClient, max_per_gap: int = 3, score_top_n: int = 2
) -> Dict[str, Any]:
    enriched = client.get_enriched_gaps()
    gaps = enriched.get("gaps", [])
    stats = enriched.get("stats", {})
    items: List[Dict[str, Any]] = []

    for gap in gaps[:8]:
        query = map_gap_to_query(gap)
        products = search.search_products(query=query, max_results=max_per_gap)

        hypothetical = gap_to_hypothetical(gap)

        for i, product in enumerate(products):
            product["gap_id"] = gap.get("type", "unknown")
            product["gap_title"] = gap.get("description", "")[:60]
            product["gap_severity"] = gap.get("severity", "medium")
            product["outfit_unlock_count"] = gap.get("outfitUnlockCount", 0)
            product["mode"] = "gap"

            if i < score_top_n:
                try:
                    score_result = client.score_integration(hypothetical)
                    product["integration_score"] = score_result.get("integrationScore")
                    product["viable_outfits"] = score_result.get("viableOutfitCount")
                    product["verdict"] = score_result.get("verdict")
                    product["best_pairings"] = score_result.get("previewOutfits", [])[
                        :3
                    ]
                except Exception as e:
                    logger.warning(
                        f"Integration scoring failed for gap {gap.get('type')}: {e}"
                    )
                    product["integration_score"] = None
                    product["best_pairings"] = []
            else:
                product["integration_score"] = None
                product["best_pairings"] = []

        items.extend(products)

    return {
        "mode": "gap",
        "item_count": len(items),
        "closet_size": stats.get("totalItems", 0),
        "gap_count": len(gaps),
        "overall_score": enriched.get("overallScore", 0),
        "items": items,
        "message": f"Found {len(gaps)} gaps to strengthen your wardrobe",
    }


def get_item_detail(client: MiraClient, product: dict, gap: dict) -> Dict[str, Any]:
    hypothetical = gap_to_hypothetical(gap)
    try:
        score_result = client.score_integration(hypothetical)
        product["integration_score"] = score_result.get("integrationScore")
        product["viable_outfits"] = score_result.get("viableOutfitCount")
        product["verdict"] = score_result.get("verdict")
        product["best_pairings"] = score_result.get("previewOutfits", [])
        product["confidence"] = score_result.get("confidence", "medium")
    except Exception as e:
        logger.warning(f"Detail scoring failed: {e}")
    return product


def register_feed_routes(app):
    """Register feed-related routes with Flask app."""

    @app.route("/api/feed", methods=["GET"])
    def api_get_feed():
        try:
            token = get_auth_token()
            if not token:
                return jsonify({"error": "Authentication required"}), 401

            client = MiraClient(token)
            max_per_gap = request.args.get("max_per_gap", 3, type=int)
            mode, _ = determine_mode(client)

            if mode == "starter":
                result = build_starter_feed(client, max_per_essential=max_per_gap)
            else:
                result = build_gap_feed(client, max_per_gap=max_per_gap)

            return jsonify({"success": True, "data": result})
        except Exception as e:
            logger.error(f"Error getting feed: {e}")
            return jsonify({"success": False, "error": str(e)}), 500

    @app.route("/api/feed/item/<product_id>", methods=["GET"])
    def api_get_feed_item(product_id):
        try:
            token = get_auth_token()
            if not token:
                return jsonify({"error": "Authentication required"}), 401

            client = MiraClient(token)
            mode, _ = determine_mode(client)

            if mode == "starter":
                feed = build_starter_feed(client)
                items = feed.get("items", [])
                item = next(
                    (i for i in items if i.get("product_id") == product_id), None
                )
                if not item:
                    return jsonify({"success": False, "error": "Item not found"}), 404
                return jsonify({"success": True, "data": item})

            enriched = client.get_enriched_gaps()
            gaps = enriched.get("gaps", [])

            for gap in gaps[:8]:
                query = map_gap_to_query(gap)
                products = search.search_products(query=query, max_results=5)
                item = next(
                    (i for i in products if i.get("product_id") == product_id), None
                )
                if item:
                    item["gap_id"] = gap.get("type", "unknown")
                    item["gap_title"] = gap.get("description", "")[:60]
                    item["gap_severity"] = gap.get("severity", "medium")
                    item["outfit_unlock_count"] = gap.get("outfitUnlockCount", 0)
                    item["mode"] = "gap"
                    item = get_item_detail(client, item, gap)
                    return jsonify({"success": True, "data": item})

            return jsonify({"success": False, "error": "Item not found"}), 404
        except Exception as e:
            logger.error(f"Error getting item {product_id}: {e}")
            return jsonify({"success": False, "error": str(e)}), 500
