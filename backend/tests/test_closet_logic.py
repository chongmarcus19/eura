"""Unit tests for services/closet pure logic — mapping, confidence, decay, dedup, extract.

Fully offline: the segmenter and embedder are injected fakes, so no GPU / DB / network.
These prove the LOGIC (band arithmetic, mapping, confidence math, extract orchestration +
failure counting). They do NOT validate real segmentation quality or the honest 0.94/0.85
cut-points — that needs real D6 fixtures through the live router (see the harness grader's
provisional marking).

Run:  cd backend && pytest tests/test_closet_logic.py -q
"""

from __future__ import annotations

import math
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.closet.confidence import DECAY_FLOOR, assign_confidence, decay
from services.closet.dedup import Ambiguous, Merge, New, dedup
from services.closet.extract import extract_seen_items
from services.closet.mapping import seg_class_to_role
from services.closet.seen_item import SeenItem

# --- Fakes ----------------------------------------------------------------------


class _FakeExt:
    """Minimal ExtractedItem stand-in: carries category, a cutout sentinel, semantics."""

    def __init__(self, category, cutout_png, semantics=None, is_jewelry=False):
        self.category = category
        self.cutout_png = cutout_png
        self.semantics = semantics or {}
        self.is_jewelry = is_jewelry


class _FakeSegmenter:
    def __init__(self, items, meta=None):
        self._items = items
        self._meta = meta or {}

    def segment(self, frame):
        return list(self._items), dict(self._meta)


def _embed_from_sentinel(cutout):
    """Deterministic fake embedder: the cutout sentinel is a 3-vector list."""
    return list(cutout)


# --- mapping --------------------------------------------------------------------


def test_seg_class_to_role_normalizes_and_maps():
    assert seg_class_to_role("upper_clothes", "hoodie") == ("top", "mid", "mid")
    assert seg_class_to_role("shoes") == ("shoes", "feet", "feet")
    assert seg_class_to_role("pants") == ("pants", "bottom", "bottom")


def test_seg_class_to_role_base_type_classifies_up_to_category():
    # A base type (what GPT-4V returns: 'sneakers'/'watch') is NOT a canonical category, so it is
    # classified UP via the taxonomy to (category, layer) — never passed through as a bogus
    # category. This is the footwear/accessory reconciliation.
    assert seg_class_to_role("sneakers") == ("shoes", "feet", "feet")
    assert seg_class_to_role("watch") == ("accessories", "accent", "accent")
    assert seg_class_to_role("chelsea_boots") == ("shoes", "feet", "feet")


def test_seg_class_to_role_footwear_accessory_vocab_gaps():
    # Base types GPT-4V returns that were absent from CLOTHING_TAXONOMY and so defaulted to
    # ('top','base') before this fix. Footwear -> shoes/feet, jewelry/accessories -> accent.
    for base_type in ("slippers", "mules", "clogs"):
        assert seg_class_to_role(base_type) == ("shoes", "feet", "feet"), base_type
    for base_type in ("chain", "pendant", "cufflinks"):
        assert seg_class_to_role(base_type) == ("accessories", "accent", "accent"), base_type


def test_seg_class_to_role_vocab_gaps_fuzzy_with_modifiers():
    # GPT-4V often prefixes a material/color ('gold chain', 'leather slippers'); the taxonomy's
    # fuzzy match must still resolve these to the right category+layer.
    assert seg_class_to_role("leather slippers") == ("shoes", "feet", "feet")
    assert seg_class_to_role("gold chain") == ("accessories", "accent", "accent")
    assert seg_class_to_role("silver cufflinks") == ("accessories", "accent", "accent")


def test_seg_class_to_role_is_never_none_category():
    # closet_items.category is NOT NULL. An unrecognized token / None / '' must yield the taxonomy
    # default ('top'), not None and not a passthrough of the bogus string.
    assert seg_class_to_role("mystery_garment")[0] == "top"
    assert seg_class_to_role(None)[0] == "top"
    assert seg_class_to_role("")[0] == "top"


# --- confidence + decay ---------------------------------------------------------


def test_assign_confidence_tiers():
    assert assign_confidence(source="seen") == 0.85
    assert assign_confidence(source="bought") == 0.95
    assert assign_confidence(source="heard") == 0.6
    assert assign_confidence(source="seen", clarity=0.5) == 0.9
    assert assign_confidence(source="seen", clarity=1.0) == 0.95


def test_decay_is_monotonic_and_floored():
    conf = 0.85
    base = datetime(2026, 1, 1)
    assert decay(conf, None, base) == conf  # never referenced -> unchanged
    assert decay(conf, base, base + timedelta(days=10)) == 0.75  # 0.01/day * 10
    assert decay(conf, base, base + timedelta(days=10_000)) == DECAY_FLOOR  # floored
    assert decay(conf, base + timedelta(days=5), base) == conf  # future ref (clock skew) clamps to 0


# --- dedup ----------------------------------------------------------------------


def _unit(angle_deg):
    """A unit vector at `angle_deg` from the x-axis (so cosine with [1,0] == cos(angle))."""
    a = math.radians(angle_deg)
    return [math.cos(a), math.sin(a)]


def _item(vec):
    return SeenItem(image_embedding=vec)


def test_dedup_merge_band():
    ref = _item([1.0, 0.0])
    near = _item(_unit(10))  # cos10 ~= 0.985 >= 0.94
    result = dedup(_item([1.0, 0.0]), [ref, near])
    assert isinstance(result, Merge)
    assert result.similarity >= 0.94


def test_dedup_ambiguous_band():
    other = _item(_unit(25.84))  # cos ~= 0.90, in [0.85, 0.94)
    result = dedup(_item([1.0, 0.0]), [other])
    assert isinstance(result, Ambiguous)
    assert result.candidates and 0.85 <= result.candidates[0][1] < 0.94


def test_dedup_new_band():
    far = _item(_unit(60))  # cos60 = 0.5 < 0.85
    assert isinstance(dedup(_item([1.0, 0.0]), [far]), New)


def test_dedup_new_when_no_existing():
    assert isinstance(dedup(_item([1.0, 0.0]), []), New)


def test_dedup_heard_new_has_no_image_vector():
    # A heard promotion (image_embedding None) is always New — nothing to match on.
    assert isinstance(dedup(SeenItem(image_embedding=None), [_item([1.0, 0.0])]), New)


def test_dedup_skips_heard_existing_rows():
    # Existing heard rows (image_embedding None) are invisible to image dedup.
    heard = SeenItem(image_embedding=None)
    assert isinstance(dedup(_item([1.0, 0.0]), [heard]), New)


def test_dedup_ambiguous_candidates_sorted_desc():
    near = _item(_unit(20))  # cos ~= 0.940 -> just under merge, ambiguous
    far = _item(_unit(30))  # cos ~= 0.866 -> ambiguous
    result = dedup(_item([1.0, 0.0]), [far, near])  # deliberately unsorted input
    assert isinstance(result, Ambiguous)
    sims = [s for _, s in result.candidates]
    assert sims == sorted(sims, reverse=True)  # most-similar first (the sim reads candidates[0])


def test_dedup_custom_bands():
    other = _item(_unit(25.84))  # ~0.90
    # Tighten the merge band below the pair -> it becomes a Merge.
    assert isinstance(dedup(_item([1.0, 0.0]), [other], merge_at=0.88), Merge)


# --- extract --------------------------------------------------------------------


def test_extract_basic_shape_and_provenance():
    ext = _FakeExt(
        "upper_clothes",
        [1.0, 0.0, 0.0],
        semantics={"description": "navy hoodie", "color": "navy", "subcategory": "hoodie"},
    )
    seg = _FakeSegmenter([ext], meta={"image_type": "worn"})
    items, meta = extract_seen_items("frame", segmenter=seg, embed_fn=_embed_from_sentinel, user_id="u1")

    assert len(items) == 1
    it = items[0]
    assert isinstance(it, SeenItem)
    assert it.user_id == "u1"
    assert it.source == "seen"
    assert it.confidence == 0.85
    assert it.category == "top" and it.layer_position == "mid"
    assert it.name == "navy hoodie" and it.color == "navy"
    assert it.image_embedding == [1.0, 0.0, 0.0]
    assert it.semantic_data["image_type"] == "worn"
    assert it.semantic_data["is_jewelry"] is False
    assert meta["extract_items_out"] == 1
    assert meta["extract_item_failures"] == 0


def test_extract_counts_missing_cutout_as_failure():
    good = _FakeExt("shoes", [1.0, 0.0])
    bad = _FakeExt("top", None)  # cutout never produced -> Stage-2 failure
    seg = _FakeSegmenter([good, bad])
    items, meta = extract_seen_items("frame", segmenter=seg, embed_fn=_embed_from_sentinel)
    assert len(items) == 1
    assert meta["extract_item_failures"] == 1
    assert meta["extract_items_out"] == 1


def test_extract_counts_embed_error_as_failure():
    def _boom(cutout):
        raise RuntimeError("embed exploded")

    seg = _FakeSegmenter([_FakeExt("top", [1.0, 0.0])])
    items, meta = extract_seen_items("frame", segmenter=seg, embed_fn=_boom)
    assert items == []
    assert meta["extract_item_failures"] == 1


def test_extract_isolates_bad_item_as_one_failure_not_photo_loss():
    good = _FakeExt("top", [1.0, 0.0], semantics={"subcategory": "t-shirt"})
    bad = _FakeExt("top", None)  # missing cutout -> per-item failure, isolated (not whole-photo loss)
    seg = _FakeSegmenter([good, bad])
    items, meta = extract_seen_items("frame", segmenter=seg, embed_fn=_embed_from_sentinel)
    assert len(items) == 1  # the good item still survives
    assert meta["extract_item_failures"] == 1


def test_extract_respects_max_items():
    exts = [_FakeExt("top", [float(i), 0.0]) for i in range(8)]
    seg = _FakeSegmenter(exts)
    items, _meta = extract_seen_items("frame", segmenter=seg, embed_fn=_embed_from_sentinel, max_items=3)
    assert len(items) == 3


def test_extract_vision_fn_refines_and_adds_text_embedding():
    ext = _FakeExt("upper_clothes", [1.0, 0.0], semantics={"description": "shirt", "color": "white"})
    seg = _FakeSegmenter([ext])

    def _vision(cutout):
        return {"description": "cream oxford shirt", "color": "cream", "text_embedding": [0.1, 0.2]}

    items, _meta = extract_seen_items("frame", segmenter=seg, embed_fn=_embed_from_sentinel, vision_fn=_vision)
    it = items[0]
    assert it.name == "cream oxford shirt"
    assert it.color == "cream"
    assert it.text_embedding == [0.1, 0.2]
    assert it.semantic_data["vision"]["color"] == "cream"


def test_extract_empty_frame_returns_no_items():
    seg = _FakeSegmenter([], meta={"image_type": "worn"})
    items, meta = extract_seen_items("frame", segmenter=seg, embed_fn=_embed_from_sentinel)
    assert items == []
    assert meta["extract_items_out"] == 0
    assert meta["extract_item_failures"] == 0


# ---------------------------------------------------------------------------
# Brand precedence + sanitation (board #108 item 3). `_clean_brand` is the only thing
# standing between a vision placeholder and a brand Eura speaks aloud as something the
# user owns, and the vision_fn arm is the seam a future founder-wire lands on.
# ---------------------------------------------------------------------------
def test_extract_vision_fn_brand_overrides_the_classify_brand():
    # vision_fn is the closer read (it sees the crop, not the whole frame), so a brand it
    # can read wins over the frame-level classify's.
    ext = _FakeExt("upper_clothes", [1.0, 0.0], semantics={"brand": "Uniqlo"})
    seg = _FakeSegmenter([ext])

    def _vision(cutout):
        return {"brand": "Taylor Stitch"}

    items, _meta = extract_seen_items("frame", segmenter=seg, embed_fn=_embed_from_sentinel, vision_fn=_vision)
    assert items[0].brand == "Taylor Stitch"


def test_extract_vision_placeholder_does_not_clobber_a_real_classify_brand():
    # The regression the `or` guards: vision_fn returning "unknown" (its usual answer) must
    # not erase a brand the classify actually read. Losing it silently would look like the
    # feature never worked.
    ext = _FakeExt("upper_clothes", [1.0, 0.0], semantics={"brand": "Uniqlo"})
    seg = _FakeSegmenter([ext])

    def _vision(cutout):
        return {"brand": "unknown", "color": "navy"}

    items, _meta = extract_seen_items("frame", segmenter=seg, embed_fn=_embed_from_sentinel, vision_fn=_vision)
    assert items[0].brand == "Uniqlo"


def test_clean_brand_normalizes_whitespace_and_rejects_non_strings():
    from services.closet.extract import _clean_brand

    # Vision returns JSON — a number, list or dict in the brand slot must not become a brand.
    for junk in (123, ["Nike"], {"name": "Nike"}, None, True):
        assert _clean_brand(junk) is None
    # A real name survives, with padding/inner whitespace collapsed so the row and the
    # coaching render agree on one form.
    assert _clean_brand("  Taylor   Stitch \n") == "Taylor Stitch"
    # Case is preserved as read — the logo is the evidence, we don't re-case it.
    assert _clean_brand("A.P.C.") == "A.P.C."
