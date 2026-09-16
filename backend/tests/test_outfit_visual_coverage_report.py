from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from scripts.report_outfit_visual_coverage import (
    _REQUIRED_075_COLUMNS,
    build_report,
    console_summary,
    load_miss_reasons,
)


def _row(**overrides):
    row = {
        "brand": "Test",
        "title": "Oxford Shirt - White",
        "canonical_category": "shirt",
        "gender": "men",
        "colors": ["white"],
        "image_url": "https://img/white.jpg",
        "materials": ["cotton"],
        "silhouette_tags": ["relaxed"],
        "formality_tags": ["business-casual"],
        "aesthetic_tags": ["classic"],
        "image_quality": 6,
    }
    row.update(overrides)
    return row


def test_report_groups_slot_scope_and_deduplicates_colorways():
    rows = [
        _row(),
        _row(title="Oxford Shirt - Blue", colors=["blue"], image_url="https://img/blue.jpg"),
        _row(title="Oxford Shirt - Navy", colors=["navy"], image_url=""),
    ]
    report = build_report(rows, schema_columns=set(_REQUIRED_075_COLUMNS))
    item = report["coverage"][0]
    assert report["schema_ready"] is True
    assert item["presentation_scope"] == "men"
    assert item["public_slot"] == "top"
    assert item["valid_image_rate_pct"] == 66.7
    assert item["productive_distinct_products"] == 1
    assert item["color_coverage"] == {"blue": 1, "white": 1}
    assert item["metadata_coverage_pct"]["materials"] == 100.0


def test_report_names_missing_schema_and_miss_reasons(tmp_path):
    telemetry = tmp_path / "misses.jsonl"
    telemetry.write_text('{"outcome":"local_miss"}\nnot json\n{"reason":"catalog_timeout"}\n')
    report = build_report([_row()], schema_columns=set(), misses=load_miss_reasons(telemetry))
    assert report["schema_ready"] is False
    assert set(report["missing_075_columns"]) == set(_REQUIRED_075_COLUMNS)
    assert report["observed_miss_reasons"] == {"catalog_timeout": 1, "local_miss": 1}


def test_console_summary_omits_large_coverage_payload(tmp_path):
    report = build_report([_row()], schema_columns=set(_REQUIRED_075_COLUMNS))
    summary = console_summary(report, tmp_path / "coverage.json")
    assert summary["schema_ready"] is True
    assert summary["coverage_groups"] == 1
    assert summary["complete_report"].endswith("coverage.json")
    assert "coverage" not in summary


def test_report_maps_ambiguous_oxford_category_as_footwear_and_skirt_as_bottom():
    rows = [
        _row(title="Cap Toe Oxford", canonical_category="oxford"),
        _row(title="Pleated Skirt", canonical_category="skirt"),
    ]
    report = build_report(rows, schema_columns=set(_REQUIRED_075_COLUMNS))
    slots = {item["canonical_category"]: item["public_slot"] for item in report["coverage"]}
    assert slots == {"oxford": "feet", "skirt": "bottom"}
