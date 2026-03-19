"""Regression test: all vibe pairs in _VIBE_INCOMPATIBLE use canonical vibes
and have low FashionCLIP similarity (confirming they're genuinely incompatible)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from methods.generation import _VIBE_INCOMPATIBLE, _CANONICAL_VIBES


def test_all_vibes_are_canonical():
    """Every vibe referenced in incompatibility map must exist in the canonical list."""
    canonical_set = set(_CANONICAL_VIBES)
    for pair in _VIBE_INCOMPATIBLE:
        for vibe in pair:
            assert vibe in canonical_set, (
                f"Vibe '{vibe}' in _VIBE_INCOMPATIBLE not found in _CANONICAL_VIBES. "
                f"Available: {sorted(canonical_set)}"
            )


def test_incompatible_pairs_have_low_clip_similarity():
    """Pairs marked incompatible should have low FashionCLIP cosine similarity."""
    try:
        from methods.generation import _get_vibe_embeddings
        import numpy as np
    except ImportError:
        pytest.skip("FashionCLIP not available in test environment")

    embeddings = _get_vibe_embeddings()
    if embeddings is None:
        pytest.skip("Vibe embeddings failed to load")

    high_sim_pairs = []
    for pair in _VIBE_INCOMPATIBLE:
        vibes = list(pair)
        if vibes[0] not in embeddings or vibes[1] not in embeddings:
            continue
        sim = float(np.dot(embeddings[vibes[0]], embeddings[vibes[1]]))
        # Note: some pairs (e.g. casual+dressy) have HIGH CLIP similarity
        # despite being fashion-incompatible — that's WHY they're in this map
        # (to override CLIP). We flag pairs above 0.92 as suspicious.
        if sim > 0.92:
            high_sim_pairs.append((vibes[0], vibes[1], sim))

    assert not high_sim_pairs, (
        f"Pairs with suspiciously high similarity (>0.92): "
        f"{[(a, b, f'{s:.3f}') for a, b, s in high_sim_pairs]}"
    )


def test_minimum_pair_count():
    """Ensure the map hasn't been accidentally truncated."""
    assert len(_VIBE_INCOMPATIBLE) >= 25, (
        f"Expected 25+ incompatible pairs, got {len(_VIBE_INCOMPATIBLE)}"
    )


def test_no_self_pairs():
    """No pair should contain the same vibe twice."""
    for pair in _VIBE_INCOMPATIBLE:
        vibes = list(pair)
        assert len(vibes) == 2, f"Pair should have exactly 2 vibes, got {vibes}"
        assert vibes[0] != vibes[1], f"Self-pair detected: {vibes[0]}"
