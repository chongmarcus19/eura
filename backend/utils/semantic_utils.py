"""Shared utilities for semantic_data manipulation."""

from typing import Set


def merge_semantic_data(enriched: dict, existing: dict) -> dict:
    """Merge enriched fields into existing semantic_data, preserving non-empty user values.

    Enriched (GPT-4V) data is the base; any non-empty field already in existing
    takes precedence.  This lets vision enrichment fill gaps without nuking
    data the user explicitly provided (occasions, seasons, tags, etc.).
    """
    merged = {**enriched}
    for key, val in existing.items():
        if val is not None and val != "" and val != []:
            merged[key] = val
    return merged


def tags_from_semantic_data(semantic_data: dict) -> Set[str]:
    """Derive tag set from semantic_data fields (vibes, occasions, seasons, style).

    Mirrors the extraction logic in ClosetDatabase.populate_tags_from_semantic_data
    but returns a set instead of writing to DB, so callers can union with existing tags.
    """
    tags: Set[str] = set()
    for field in ('vibes', 'occasions', 'seasons'):
        vals = semantic_data.get(field, [])
        if isinstance(vals, list):
            tags.update(v.lower().strip() for v in vals if isinstance(v, str) and v.strip())
    for field in ('style', 'occasion', 'season'):
        val = semantic_data.get(field)
        if isinstance(val, str) and val.strip():
            tags.add(val.lower().strip())
    return tags
