#!/usr/bin/env python3
"""Report whether Eura's local product index can illustrate complete outfits.

This is a read-only operational report. Run it after migration 075 and the
Shopify sync, then use the category/color gaps to choose catalog additions.

Examples:
    cd backend
    .venv311/bin/python scripts/report_outfit_visual_coverage.py
    .venv311/bin/python scripts/report_outfit_visual_coverage.py --output reports/outfit-coverage.json
    .venv311/bin/python scripts/report_outfit_visual_coverage.py --misses reports/outfit-visual-misses.jsonl
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from services.shopify.normalize import _title_base
from services.storage.closet_db import ClosetDatabase

_PUBLIC_SLOT = {
    "jacket": "outerwear",
    "coat": "outerwear",
    "blazer": "outerwear",
    "parka": "outerwear",
    "trench": "outerwear",
    "bomber": "outerwear",
    "overshirt": "outerwear",
    "vest": "outerwear",
    "windbreaker": "outerwear",
    "anorak": "outerwear",
    "puffer": "outerwear",
    "raincoat": "outerwear",
    "peacoat": "outerwear",
    "overcoat": "outerwear",
    "gilet": "outerwear",
    "shirt": "top",
    "tee": "top",
    "polo": "top",
    "henley": "top",
    "blouse": "top",
    "sweater": "top",
    "sweatshirt": "top",
    "hoodie": "top",
    "cardigan": "top",
    "knit": "top",
    "turtleneck": "top",
    "mockneck": "top",
    "crewneck": "top",
    "jumper": "top",
    "rollneck": "top",
    "fleece": "top",
    "flannel": "top",
    "tank": "top",
    "undershirt": "top",
    "pant": "bottom",
    "pants": "bottom",
    "trousers": "bottom",
    "chino": "bottom",
    "chinos": "bottom",
    "jeans": "bottom",
    "shorts": "bottom",
    "jogger": "bottom",
    "joggers": "bottom",
    "sweatpant": "bottom",
    "cargo": "bottom",
    "sweatpants": "bottom",
    "dress": "full",
    "jumpsuit": "full",
    "romper": "full",
    "suit": "full",
    "skirt": "bottom",
    "shoe": "feet",
    "boot": "feet",
    "sneaker": "feet",
    "loafer": "feet",
    "sandal": "feet",
    "chelsea": "feet",
    "derby": "feet",
    "oxford": "feet",
    "belt": "accessory",
    "watch": "accessory",
    "bag": "accessory",
    "hat": "accessory",
    "cap": "accessory",
    "beanie": "accessory",
    "scarf": "accessory",
    "sunglasses": "accessory",
    "tie": "accessory",
    "glove": "accessory",
    "sock": "accessory",
    "chain": "accessory",
    "necklace": "accessory",
    "bracelet": "accessory",
    "ring": "accessory",
}
_METADATA_FIELDS = ("materials", "silhouette_tags", "formality_tags", "aesthetic_tags")
_REQUIRED_075_COLUMNS = frozenset((*_METADATA_FIELDS, "color_image_urls", "image_quality", "metadata_version"))


def _clean_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return sorted({str(item).strip().lower() for item in value if str(item).strip()})


def _identity(row: dict[str, Any]) -> tuple[str, str]:
    """Deduplicate product colorways while retaining distinct products."""
    return (str(row.get("brand") or "").lower(), _title_base(str(row.get("title") or "")))


def build_report(
    rows: list[dict[str, Any]], *, schema_columns: set[str], misses: Counter[str] | None = None
) -> dict[str, Any]:
    """Build a JSON-safe coverage report from local-product rows.

    Kept pure so the report can be tested with fixtures and the DB query remains
    a thin read-only adapter.
    """
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        scope = str(row.get("gender") or "unknown").lower()
        category = str(row.get("canonical_category") or "unknown").lower()
        grouped[(scope, _PUBLIC_SLOT.get(category, "other"), category)].append(row)

    coverage = []
    for (scope, public_slot, category), group in sorted(grouped.items()):
        total = len(group)
        valid_images = [row for row in group if str(row.get("image_url") or "").strip()]
        distinct = {_identity(row) for row in valid_images if _identity(row)[1]}
        colors = Counter(color for row in valid_images for color in _clean_list(row.get("colors")))
        quality = Counter(str(min(6, max(0, int(row.get("image_quality") or 0)))) for row in valid_images)
        metadata = {
            field: round(100 * sum(bool(_clean_list(row.get(field))) for row in valid_images) / len(valid_images), 1)
            if valid_images
            else 0.0
            for field in _METADATA_FIELDS
        }
        coverage.append(
            {
                "presentation_scope": scope,
                "public_slot": public_slot,
                "canonical_category": category,
                "rows": total,
                "valid_image_rows": len(valid_images),
                "valid_image_rate_pct": round(100 * len(valid_images) / total, 1) if total else 0.0,
                "productive_distinct_products": len(distinct),
                "color_coverage": dict(sorted(colors.items())),
                "metadata_coverage_pct": metadata,
                "image_quality_distribution": dict(sorted(quality.items())),
            }
        )

    return {
        "schema_ready": _REQUIRED_075_COLUMNS.issubset(schema_columns),
        "missing_075_columns": sorted(_REQUIRED_075_COLUMNS - schema_columns),
        "available_product_rows": len(rows),
        "coverage": coverage,
        "observed_miss_reasons": dict(sorted((misses or Counter()).items())),
    }


def _schema_columns(cursor) -> set[str]:
    cursor.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
        ("local_products",),
    )
    return {str(row["column_name"]) for row in cursor.fetchall()}


def _fetch_rows() -> tuple[list[dict[str, Any]], set[str]]:
    db = ClosetDatabase()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        columns = _schema_columns(cursor)
        metadata_select = ", ".join(
            f"p.{field}" if field in columns else f"ARRAY[]::TEXT[] AS {field}" for field in _METADATA_FIELDS
        )
        image_quality_select = "p.image_quality" if "image_quality" in columns else "0::SMALLINT AS image_quality"
        cursor.execute(
            f"""
            SELECT p.brand, p.title, p.canonical_category, p.gender, p.colors, p.image_url,
                   {metadata_select}, {image_quality_select}
            FROM local_products p
            WHERE p.available = TRUE
            """
        )
        return [dict(row) for row in cursor.fetchall()], columns


def load_miss_reasons(path: Path | None) -> Counter[str]:
    """Read optional one-record-per-line visual telemetry without user data."""
    reasons: Counter[str] = Counter()
    if path is None:
        return reasons
    for line in path.read_text().splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        reason = str(record.get("reason") or record.get("outcome") or "").strip()
        if reason:
            reasons[reason] += 1
    return reasons


def console_summary(report: dict[str, Any], output: Path | None = None) -> dict[str, Any]:
    """Return the small, operationally useful version of a complete report."""
    summary: dict[str, Any] = {
        "schema_ready": report["schema_ready"],
        "missing_075_columns": report["missing_075_columns"],
        "available_product_rows": report["available_product_rows"],
        "coverage_groups": len(report["coverage"]),
        "observed_miss_reasons": report["observed_miss_reasons"],
    }
    if output:
        summary["complete_report"] = str(output)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only outfit visual coverage report")
    parser.add_argument("--output", type=Path, help="Write complete JSON report to this path")
    parser.add_argument("--misses", type=Path, help="Optional JSONL of safe visual miss/outcome telemetry")
    args = parser.parse_args()

    rows, columns = _fetch_rows()
    report = build_report(rows, schema_columns=columns, misses=load_miss_reasons(args.misses))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        print(json.dumps(console_summary(report, args.output), indent=2, sort_keys=True))
    else:
        print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
