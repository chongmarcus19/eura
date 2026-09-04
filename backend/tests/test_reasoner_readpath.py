"""Read-path + retriever coverage: the confidence->phrasing_tier wire, the §7 label mapping (the
primary v1 deliverable), the multi-profile A/B slice, and Visual QA row parsing. All exercise real
code with no network or DB (retriever tested at the pure-matching seam; DB fetch is a remaining risk).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from scripts.reasoner_harness import ab_slice, label_view
from services.reasoner.data_sources.visual_qa_read import _cell, _stable_session_id
from services.reasoner.retriever import _best_match, retrieve_closet_matches
from services.reasoner.schema import GarmentRef

_NOW = datetime(2026, 7, 29, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# retriever — the confidence-through-to-phrasing wire (kickoff task 8)
# ---------------------------------------------------------------------------
def _item(**kw):
    base = {
        "item_id": "i1",
        "name": None,
        "category": None,
        "subcategory": None,
        "item_type": None,
        "color": None,
        "style": None,
        "semantic_data": {},
        "confidence": 0.6,
        "last_referenced_at": None,
    }
    base.update(kw)
    return base


def test_best_match_returns_heard_match_above_signal_floor():
    g = GarmentRef(role="top", description="navy oxford shirt", colors=["navy"])
    items = [_item(name="oxford shirt", category="top", item_type="oxford", color="navy", confidence=0.6)]
    m = _best_match(g, items, _NOW)
    assert m is not None
    assert m.match_basis == "heard"
    assert m.item_id == "i1"
    assert m.confidence == 0.6  # no last_referenced_at -> undecayed


def test_best_match_below_signal_floor_returns_none():
    g = GarmentRef(role="footwear", description="red running sneakers", colors=["red"])
    items = [_item(name="oxford shirt", category="top", item_type="oxford", color="white")]
    assert _best_match(g, items, _NOW) is None  # ~0 overlap, below _MIN_MATCH_SIGNAL


def test_best_match_decay_off_for_offline_runs(monkeypatch):
    """#350 item 3: decay is pinned OFF offline, so a stale item keeps its stored confidence
    (phrasing_tier can't flip on the clock between two Step-5 comparison runs)."""
    import services.reasoner.retriever as retr

    monkeypatch.setattr(retr, "OFFLINE_DISABLE_DECAY", True)
    g = GarmentRef(role="top", description="navy oxford shirt", colors=["navy"])
    stale = _NOW - timedelta(days=20)
    items = [_item(name="oxford shirt", category="top", item_type="oxford", confidence=0.8, last_referenced_at=stale)]
    m = _best_match(g, items, _NOW)
    assert m is not None
    assert m.confidence == 0.8  # undecayed despite 20 days


def test_best_match_decay_applies_when_enabled(monkeypatch):
    """The decay logic itself is still correct when the toggle is on."""
    import services.reasoner.retriever as retr

    monkeypatch.setattr(retr, "OFFLINE_DISABLE_DECAY", False)
    g = GarmentRef(role="top", description="navy oxford shirt", colors=["navy"])
    stale = _NOW - timedelta(days=20)  # 20 * 0.01 = 0.20 decay
    items = [_item(name="oxford shirt", category="top", item_type="oxford", confidence=0.8, last_referenced_at=stale)]
    m = _best_match(g, items, _NOW)
    assert m is not None
    assert m.confidence == 0.6  # 0.8 - 0.20


def test_retrieve_closet_matches_no_user_short_circuits_without_db():
    garments = [GarmentRef(role="top", description="tee"), GarmentRef(role="bottom", description="jeans")]
    assert retrieve_closet_matches(None, garments) == [None, None]


def test_retrieve_closet_matches_empty_garments():
    assert retrieve_closet_matches("user-1", []) == []


# ---------------------------------------------------------------------------
# harness — §7 label mapping (the primary v1 deliverable) + A/B slice
# ---------------------------------------------------------------------------
def _artifact(*, session_id="s1", disposition="yes", score=9, breaks=None, fixes=None, aesthetic=None):
    return {
        "session_id": session_id,
        "turn_index": 0,
        "artifact_id": f"{session_id}-a",
        "endpoint": "outfit_photo",
        "derived": {"disposition": disposition},
        "perception": {"framing": {"read_confidence": "high"}},
        "verdict_block": {
            "direction_read": "clean smart-casual",
            "aesthetic": aesthetic if aesthetic is not None else ["classic"],
            "aesthetic_note": None,
            "whats_carrying_it": "the oxford",
            "occasion_read": "office",
            "mechanics": {"proportion": {"assessment": "balanced"}},
            "breaks": breaks or [],
            "verdict": {"judgment": "solid"},
            "knowledge_fired": [{"slug": "x", "score": 1.0, "phase_scope": "mechanics"}],
            "knowledge_considered": 40,
            "min_score_applied": 0.4,
        },
        "fit_block": {"fixes": fixes or [], "enhancement": "add a watch", "knowledge_fired": []},
        "diet_audit": {"taste_in_verdict_room": False},
    }


def test_label_view_maps_the_ten_columns():
    art = _artifact()
    v = label_view(art)
    assert v["verdict"] == "yes"  # <- derived.disposition
    assert v["what_breaks"] == "nothing significant"  # empty breaks render
    assert v["whats_carrying_it"] == "the oxford"
    assert v["direction_read"] == "clean smart-casual"
    assert v["read_confidence"] == "high"
    assert v["occasion_read"] == "office"
    assert v["proportion_note"] == "balanced"
    assert v["taste_directions"] == "classic"  # <- verdict_block.aesthetic joined
    assert v["fix"] == ""  # no fixes
    assert v["diet_clean"] is True
    assert v["b_knowledge_considered"] == 40


def test_label_view_renders_breaks_and_fixes():
    art = _artifact(
        disposition="almost",
        breaks=[{"severity": "major", "mechanic": "fit", "what": "jacket too long"}],
        fixes=[{"rank": 1, "fix": "shorten the jacket"}, {"rank": 2, "fix": "swap the shoes"}],
    )
    v = label_view(art)
    assert "jacket too long" in v["what_breaks"] and "major" in v["what_breaks"]
    assert v["fix"] == "1. shorten the jacket | 2. swap the shoes"


def test_ab_slice_groups_runs_per_outfit_as_separate_columns():
    a1 = _artifact(session_id="sX", disposition="yes", score=9)
    a2 = _artifact(session_id="sX", disposition="almost", score=7)  # a second run/profile
    rows = ab_slice([a1, a2])
    assert len(rows) == 1
    row = rows[0]
    assert row["session_id"] == "sX"
    assert row["runs"] == 2
    assert {row["disposition_1"], row["disposition_2"]} == {"yes", "almost"}


# ---------------------------------------------------------------------------
# visual_qa_read — row parsing (stable session id from the Drive link, cell bounds)
# ---------------------------------------------------------------------------
def test_stable_session_id_from_drive_link():
    row = ["2026-07-29", "+15551234567", "https://drive.google.com/file/d/ABC123xyz/view?usp=drivesdk", "note"]
    assert _stable_session_id(row, 2) == "vqa-ABC123xyz"


def test_stable_session_id_falls_back_without_link():
    row = ["2026-07-29", "+15551234567", "", "note"]
    assert _stable_session_id(row, 7) == "vqa-row7-+15551234567"


def test_cell_is_bounds_safe():
    row = ["a", "b"]
    assert _cell(row, 0) == "a"
    assert _cell(row, 5) == ""  # past the end -> empty, not IndexError


# ---------------------------------------------------------------------------
# The closet-forcing defect (2026-09-03). `_best_match` was bare token overlap with no role
# check, so a SHIRT matched a pair of SNEAKERS on {'top', 'white'} -- 'top' being the role word
# the caller supplied, colliding with "high top" -- and the fit stage was told
# `matches_garment=top` for a pair of shoes, under an instruction to prefer the closet.
# ---------------------------------------------------------------------------


def _closet_item(item_id, name, category=None, subcategory=None, item_type=None, color=None):
    return {
        "item_id": item_id,
        "name": name,
        "category": category,
        "subcategory": subcategory,
        "item_type": item_type,
        "color": color,
        "style": "casual",
        "semantic_data": {},
        "confidence": 0.7,
        "last_referenced_at": None,
    }


_SNEAKERS = _closet_item("i3", "white canvas high top sneakers", "shoes", "athletic", "sneaker", "white")
_SWEATER = _closet_item("i4", "burgundy alpaca sweater", "top", "knitwear", "sweater", "burgundy")
_CHINOS = _closet_item("i5", "navy cotton chinos", "pants", "casual", "chinos", "navy")
_JACKET = _closet_item("i1", "olive utility jacket", "outerwear", "jacket", "jacket", "olive")


def _ref(role, description, colors=()):
    return GarmentRef(role=role, description=description, colors=list(colors))


def test_a_top_does_not_match_footwear():
    """The reported defect, verbatim. Both shared tokens are artefacts: `top` is the role word,
    and two things being white says nothing about whether one is the other."""
    m = _best_match(_ref("top", "white linen camp collar shirt", ["white"]), [_SNEAKERS], _NOW)
    assert m is None


def test_colour_alone_cannot_clear_the_bar():
    """A stated colour that DISAGREES is a veto, not a missing point — the card path's rule
    (`garment_vocab.constraint_modifiers`) applied here."""
    assert _best_match(_ref("outerwear", "navy wool tailored blazer", ["navy"]), [_JACKET], _NOW) is None


def test_synonyms_still_match_so_the_gate_does_not_trade_recall_for_precision():
    """`canonical_garment` keeps knit/sweater/jumper as three separate categories, so without a
    synonym fold the tightened gate rejects "burgundy knit" against an owned burgundy SWEATER —
    the exact recall a stylist needs most."""
    for desc, colors in (("burgundy knit", ["burgundy"]), ("wool jumper", []), ("knit", [])):
        m = _best_match(_ref("top", desc, colors), [_SWEATER], _NOW)
        assert m is not None and m.item_id == "i4", desc
    m = _best_match(_ref("bottom", "navy chino trousers", ["navy"]), [_CHINOS], _NOW)
    assert m is not None and m.item_id == "i5"


def test_an_underivable_role_passes_and_keeps_its_confidence():
    """Heard items are text-only records with no segmentor class, and they are precisely the ones
    a stylist should surface. Rejecting on an underivable role would quietly turn the closet into
    a seen-items-only structure, which is a product decision nobody made.

    CONFIDENCE IS NOT DOCKED FOR IT. A first cut multiplied by 0.8 here so an unverified match
    would "hedge" — but the phrasing tiers are thresholds, so 0.60 became 0.48 and crossed from
    `hedge` to `suggest`, i.e. she stops treating it as owned at all. Every heard item takes this
    branch, so that would have sent the whole heard population dark. Confidence answers how well
    we know he OWNS it; match quality is the role gate's job.
    """
    from services.reasoner.config import phrasing_tier_for

    heard = _closet_item("i7", "camel wool overcoat")  # no category/subcategory/item_type at all
    m = _best_match(_ref("outerwear", "camel overcoat", ["camel"]), [heard], _NOW)
    assert m is not None and m.item_id == "i7"
    assert m.confidence == 0.7
    assert phrasing_tier_for(m.confidence) == phrasing_tier_for(0.7)


def test_a_family_key_never_spans_two_different_garments():
    """Synonym families mean "another word for the SAME garment", not "adjacent garment".

    `{jacket, blazer}` was in the set and re-opened the defect the role gate exists to close: a
    bare "blazer" (no colour stated, so the colour veto cannot fire) matched an OLIVE UTILITY
    JACKET on the family key alone.
    """
    jacket = _closet_item("i1", "olive utility jacket", "outerwear", "jacket", "jacket", "olive")
    assert _best_match(_ref("outerwear", "blazer"), [jacket], _NOW) is None
    assert _best_match(_ref("outerwear", "navy blazer", ["navy"]), [jacket], _NOW) is None


def test_the_match_carries_the_item_name():
    """Without it the fit stage gets an opaque id and an assertion about it, and has no way to
    notice the assertion is wrong."""
    m = _best_match(_ref("top", "burgundy knit", ["burgundy"]), [_SWEATER], _NOW)
    assert m is not None and m.name == "burgundy alpaca sweater"


def test_the_fit_prompt_renders_the_matched_item_name():
    """The name has to reach the PROMPT, not just the dataclass. Without it the fit stage is told
    "matches_garment=top" beside an opaque id and has nothing to check the claim against — which
    is how a pair of sneakers got styled as a shirt. Defence in depth behind the role gate."""
    from services.reasoner.prompts import _closet_matches_text

    line = _closet_matches_text(
        [
            {
                "item_id": "abc",
                "confidence": 0.7,
                "phrasing_tier": "hedge",
                "garment_role": "top",
                "name": "burgundy alpaca sweater",
            }
        ]
    )
    assert "burgundy alpaca sweater" in line
    assert "abc" in line and "matches_garment=top" in line
    # A match with no name must still render rather than raise — older rows carry none.
    fallback = _closet_matches_text(
        [{"item_id": "abc", "confidence": 0.7, "phrasing_tier": "hedge", "garment_role": "top"}]
    )
    assert "unknown" in fallback
    assert "no closet matches" in _closet_matches_text([])
