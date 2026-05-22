"""
Part 4.1 — brand-graph integration tests.

Validates that a brand mention in a transcript surfaces a graph record AND
that the record carries the new schema fields (eura_take, best_categories,
skip_categories) accessible to the prompt-injection layer.

Run:
    cd backend && pytest tests/knowledge_layer/test_brand_graph_integration.py -v

This file is separate from backend/tests/test_brand_graph.py (which is the
older unit-test file for the BrandGraph class itself) — kept as a sibling
inside tests/knowledge_layer/ so the eval suite is self-contained.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from services.fashion.brand_graph import get_brand_graph  # noqa: E402


REQUIRED_FIELDS_NONEMPTY = (
    "vibe_sentence",
    "eura_take",
    "taste_directions",
    "adjacencies",
    "best_categories",
    "skip_categories",
)


@pytest.fixture(scope="module")
def graph():
    return get_brand_graph()


@pytest.fixture(scope="module")
def all_brands(graph) -> list[dict]:
    return list(graph.brands.values())


# ---------------------------------------------------------------------------
# 4.1.A Schema completeness — every brand has the new fields populated
# ---------------------------------------------------------------------------


def test_every_brand_has_required_fields(all_brands):
    """Schema-completeness scan. Reports per-brand which required fields are
    missing or empty — the founder review pass uses this to decide which
    brands need backfill before the next eval run."""
    gaps: list[str] = []
    for record in all_brands:
        slug = record.get("brand", "?")
        for field in REQUIRED_FIELDS_NONEMPTY:
            value = record.get(field)
            if value is None or (isinstance(value, (list, str)) and not value):
                gaps.append(f"  {slug}: missing or empty {field!r}")
    assert not gaps, "Brand-graph completeness gaps:\n" + "\n".join(gaps)


# ---------------------------------------------------------------------------
# 4.1.B Mention -> detection -> record-with-fields
# ---------------------------------------------------------------------------


def test_every_brand_detects_from_its_own_full_name(graph, all_brands):
    """For every brand record, its own full_name (or slug, as a fallback)
    must be detectable via detect_brands_in_text. Catches the case where a
    brand was added without aliases that match the canonical surface form."""
    misses: list[str] = []
    for record in all_brands:
        canonical = (record.get("full_name") or record.get("brand") or "").strip()
        if not canonical:
            continue
        transcript = f"I've been looking at {canonical}"
        detected = graph.detect_brands_in_text(transcript)
        detected_slugs = {str(d.get("brand", "")).lower() for d in detected}
        expected_slug = str(record.get("brand", "")).lower()
        if expected_slug not in detected_slugs:
            misses.append(
                f"  '{canonical}' (slug={expected_slug}) was not detected. Detected instead: {sorted(detected_slugs)}"
            )
    assert not misses, "Brand-detection misses on canonical full_name:\n" + "\n".join(misses)


# ---------------------------------------------------------------------------
# 4.1.C Adjacency referential integrity
# ---------------------------------------------------------------------------


def test_report_missing_adjacency_targets(all_brands, graph):
    """Adjacency targets that aren't present in the graph aren't an error
    (the loader silently drops them by design), but they identify the most
    impactful next brands to source. This test is an xfail-marked report
    rather than a hard pass/fail — it documents the gap surface."""
    missing: dict[str, list[str]] = {}
    for record in all_brands:
        slug = str(record.get("brand", "")).lower()
        for adj in record.get("adjacencies", []) or []:
            if not isinstance(adj, str):
                continue
            if graph.get_brand(adj) is None:
                missing.setdefault(adj, []).append(slug)

    if not missing:
        return  # all references resolve; nothing to flag

    # Don't fail — this is a coverage report.
    lines = [f"  {target!r} referenced by: {refs}" for target, refs in sorted(missing.items())]
    pytest.xfail(f"{len(missing)} adjacency targets are referenced but not in the graph:\n" + "\n".join(lines))


# ---------------------------------------------------------------------------
# 4.1.D Brand record exposes the fields the prompt layer reads
# ---------------------------------------------------------------------------


def test_prompt_layer_consumes_eura_take_and_skip_categories(graph):
    """Drives the same data path the coaching prompt uses: detect brand from
    transcript, hand the record to the brand formatter. Confirms the wiring
    surfaces eura_take and skip_categories into the rendered block."""
    from prompts.fashion_reasoning import format_brand_for_voice

    detected = graph.detect_brands_in_text("Is Uniqlo worth it for outerwear?")
    assert detected, "Uniqlo mention should detect at least one brand."
    rendered = format_brand_for_voice(detected[0])
    record = detected[0]

    eura_take = str(record.get("eura_take") or "")
    if eura_take:
        # Render contains the first ~30 chars of eura_take.
        assert eura_take[:30] in rendered, "format_brand_for_voice dropped eura_take. Rendered:\n" + rendered

    skip = record.get("skip_categories") or []
    if skip:
        assert "Skip for:" in rendered, (
            "format_brand_for_voice should surface 'Skip for:' line when skip_categories present"
        )


# ---------------------------------------------------------------------------
# 4.1.D-int  END-TO-END: build_coaching_prompt actually emits the brand block
#
# The formatter test above proves the data path works in isolation; this proves
# the production wiring in build_coaching_prompt is connected. Without it, the
# brand graph can render perfectly and still never reach the prompt (the exact
# gap that shipped before — detection was wired into the eval harness but not
# into build_coaching_prompt).
# ---------------------------------------------------------------------------


def test_build_coaching_prompt_emits_brand_context_for_brand_query(graph):
    """A transcript naming a known brand must put RELEVANT BRAND CONTEXT + that
    brand's eura_take into the assembled coaching prompt."""
    from prompts.eura_coaching_system import build_coaching_prompt

    detected = graph.detect_brands_in_text("Is Uniqlo worth it for outerwear?")
    assert detected, "precondition: Uniqlo should be a known brand"

    prompt = build_coaching_prompt(
        {"transcript": "Is Uniqlo worth it for outerwear?", "current_state": "IDLE", "modality": "voice"}
    )
    assert "RELEVANT BRAND CONTEXT" in prompt, (
        "build_coaching_prompt did not emit the brand-graph block for a brand query — "
        "detection is not wired into prompt assembly."
    )
    eura_take = str(detected[0].get("eura_take") or "")
    if eura_take:
        assert eura_take[:30] in prompt, "brand eura_take did not reach the assembled prompt"
    # Cache safety: the brand block must live in the volatile region, below the
    # SESSION CONTEXT marker, so the cached system-prompt prefix stays stable.
    assert prompt.index("RELEVANT BRAND CONTEXT") > prompt.index("SESSION CONTEXT"), (
        "brand block must sit below the SESSION CONTEXT cache marker"
    )


def test_build_coaching_prompt_omits_brand_context_for_non_brand_query():
    """No brand named -> no brand block (don't pay tokens or mislead the model)."""
    from prompts.eura_coaching_system import build_coaching_prompt

    prompt = build_coaching_prompt(
        {"transcript": "how should my pants break on my shoes", "current_state": "IDLE", "modality": "voice"}
    )
    assert "RELEVANT BRAND CONTEXT" not in prompt


# ---------------------------------------------------------------------------
# 4.1.E filter_for_user category parameter applies skip_categories
# ---------------------------------------------------------------------------


def test_filter_for_user_excludes_skip_categories(graph, all_brands):
    """For at least one brand whose skip_categories includes a known
    category, filter_for_user(category=that_category) must omit it.
    Inverse: filter_for_user() without category MUST include it."""
    # Find a brand with at least one skip_category to drive the assertion.
    target = None
    target_cat = None
    for record in all_brands:
        skip = [c for c in (record.get("skip_categories") or []) if isinstance(c, str) and c.strip()]
        if skip:
            target = record
            target_cat = skip[0]
            break

    if target is None:
        pytest.skip("No brand in graph has populated skip_categories.")

    target_slug = str(target.get("brand", "")).lower()
    with_filter = {str(r.get("brand", "")).lower() for r in graph.filter_for_user(category=target_cat)}
    without_filter = {str(r.get("brand", "")).lower() for r in graph.filter_for_user()}

    assert target_slug in without_filter, (
        f"filter_for_user() without category dropped {target_slug} — sanity check failed."
    )
    assert target_slug not in with_filter, (
        f"filter_for_user(category={target_cat!r}) should exclude {target_slug} "
        f"because its skip_categories contains {target_cat!r}, but it was returned."
    )
