"""Mapping + schema invariants: controlled aesthetic vocab, within-intent score, empty-breaks as
first-class, fixes gated on breaks, phrasing tiers, and JSON round-trip."""

from __future__ import annotations

import json

from services.fashion.brand_graph_schema import TASTE_DIRECTIONS
from services.reasoner.config import (
    AESTHETIC_VOCAB,
    FLOOR_BUCKETS,
    phrasing_tier_for,
)
from services.reasoner.pipeline import (
    _map_fit_block,
    _map_occasion_floor,
    _map_verdict_block,
    _split_aesthetic,
)
from services.reasoner.schema import (
    ClosetMatch,
    ForcedChange,
    VerdictArtifact,
    artifact_to_dict,
)


def test_aesthetic_vocab_is_the_brand_graph_lanes():
    """The controlled vocab is the brand-graph lane names — a derived constant, not a parallel list."""
    assert set(AESTHETIC_VOCAB) == set(TASTE_DIRECTIONS)
    assert tuple(sorted(TASTE_DIRECTIONS)) == AESTHETIC_VOCAB


def test_floor_buckets_are_the_three_frozen():
    assert FLOOR_BUCKETS == ("formal", "business_casual", "casual")


def test_split_aesthetic_keeps_only_vocab_and_spills_rest_to_note():
    vocab_val = next(iter(AESTHETIC_VOCAB))
    aesthetic, note = _split_aesthetic([vocab_val, "old money", "americana"], None)
    assert aesthetic == [vocab_val]  # off-vocab dropped from the scorable column
    assert note is not None and "old money" in note and "americana" in note


def test_split_aesthetic_preserves_existing_note():
    aesthetic, note = _split_aesthetic(["rugged casual"], "hand-written note")
    assert aesthetic == []
    assert "hand-written note" in note and "rugged casual" in note


def test_occasion_floor_known_drops_conditional():
    """§8: a known occasion resolves to pass/fail and MUST carry conditional=null."""
    of = _map_occasion_floor({"resolved": "fail", "for_occasion": "interview", "conditional": {"formal": "fail"}})
    assert of.resolved == "fail"
    assert of.for_occasion == "interview"
    assert of.conditional is None  # dropped even though the model emitted one


def test_occasion_floor_unknown_keeps_conditional_map():
    of = _map_occasion_floor(
        {"resolved": None, "for_occasion": None, "conditional": {"formal": "fail", "casual": "pass"}}
    )
    assert of.resolved is None
    assert of.conditional == {"formal": "fail", "casual": "pass"}


def test_occasion_floor_garbage_resolves_to_unknown_no_conditional():
    of = _map_occasion_floor({"resolved": "maybe"})
    assert of.resolved is None
    assert of.conditional is None


def test_phrasing_tiers():
    assert phrasing_tier_for(0.95) == "reference"
    assert phrasing_tier_for(0.85) == "reference"
    assert phrasing_tier_for(0.7) == "hedge"
    assert phrasing_tier_for(0.6) == "hedge"
    assert phrasing_tier_for(0.4) == "suggest"


def test_empty_breaks_is_first_class():
    vb = _map_verdict_block(
        {
            "direction_read": "relaxed workwear",
            "aesthetic": ["workwear"],
            "intent": "weekend errands",
            "whats_carrying_it": "the jacket",
            "mechanics": {},
            "occasion_read": "casual",
            "occasion_floor": {"resolved": None, "conditional": {"casual": "pass"}},
            "breaks": [],
            "verdict": {"judgment": "clean"},
        },
        knowledge_fired=[],
        knowledge_considered=20,
        min_score_applied=0.4,
    )
    assert vb.breaks == []
    assert vb.verdict.judgment == "clean"


def test_fixes_dropped_and_enhancement_kept_when_no_breaks():
    fit = _map_fit_block(
        {
            "direction_alignment": {"aligned": "on_lane", "note": "his lane"},
            "fixes": [{"rank": 1, "fix": "swap the shoes", "source": "gap"}],  # invalid w/o breaks
            "enhancement": "add a watch",
            "recognition": None,
        },
        match_by_id={},
        has_breaks=False,
        knowledge_fired=[],
        knowledge_considered=0,
        min_score_applied=0.4,
    )
    assert fit.fixes == []  # no fixes without breaks
    assert fit.enhancement == "add a watch"


def test_enhancement_suppressed_when_breaks_present():
    fit = _map_fit_block(
        {
            "direction_alignment": {"aligned": "adjacent", "note": ""},
            "fixes": [{"rank": 1, "addresses_break_id": "b1", "fix": "shorten the hem", "source": "gap"}],
            "enhancement": "should not appear",
        },
        match_by_id={},
        has_breaks=True,
        knowledge_fired=[],
        knowledge_considered=0,
        min_score_applied=0.4,
    )
    assert fit.enhancement is None
    assert len(fit.fixes) == 1
    assert fit.fixes[0].source == "gap"


def test_substitute_reattaches_confidence_from_retriever_not_model():
    match = ClosetMatch(item_id="item-123", confidence=0.9, match_basis="heard")
    fit = _map_fit_block(
        {
            "direction_alignment": {"aligned": "on_lane", "note": ""},
            "fixes": [
                {
                    "rank": 1,
                    "addresses_break_id": "b1",
                    "fix": "use your navy blazer",
                    "source": "substitute_from_closet",
                    "closet_item": {"item_id": "item-123", "confidence": 0.1},  # model lie ignored
                }
            ],
        },
        match_by_id={"item-123": match},
        has_breaks=True,
        knowledge_fired=[],
        knowledge_considered=0,
        min_score_applied=0.4,
    )
    ci = fit.fixes[0].closet_item
    assert ci is not None
    assert ci.confidence == 0.9  # from the retriever, not the model's 0.1
    assert ci.phrasing_tier == "reference"  # 0.9 -> reference


def test_substitute_with_unknown_item_becomes_gap():
    fit = _map_fit_block(
        {
            "direction_alignment": {"aligned": "on_lane", "note": ""},
            "fixes": [
                {
                    "rank": 1,
                    "addresses_break_id": "b1",
                    "fix": "use a blazer you don't own",
                    "source": "substitute_from_closet",
                    "closet_item": {"item_id": "ghost"},
                }
            ],
        },
        match_by_id={},
        has_breaks=True,
        knowledge_fired=[],
        knowledge_considered=0,
        min_score_applied=0.4,
    )
    assert fit.fixes[0].source == "gap"
    assert fit.fixes[0].closet_item is None


def test_artifact_json_round_trip_and_forced_change_key():
    fc = ForcedChange(mechanic="proportion", from_="boots", to="sneakers", note="different break")
    d = fc.to_dict()
    assert d["from"] == "boots" and "from_" not in d

    art = VerdictArtifact(
        artifact_id="a1",
        session_id="s1",
        turn_index=0,
        created_ts="2026-07-29T00:00:00+00:00",
        endpoint="outfit_photo",
        subject=__import__("services.reasoner.schema", fromlist=["SubjectBlock"]).SubjectBlock(
            subject_type="worn_outfit", provenance="mms_photo"
        ),
        diet_audit=__import__("services.reasoner.schema", fromlist=["DietAudit"]).DietAudit(),
        derived=__import__("services.reasoner.schema", fromlist=["DerivedBlock"]).DerivedBlock(disposition="yes"),
    )
    payload = artifact_to_dict(art)
    # JSON-serializable end to end (JSONB-ready).
    text = json.dumps(payload)
    assert '"disposition": "yes"' in text
    # 1.1 since migration 059 renamed adopted -> read_narrated (board #616/#618). Renaming a
    # PERSISTED field is exactly what this stamp exists to mark: the four pre-#059 rows keep
    # their 1.0 stamp and their `adopted` key, so a reader can tell which era a row is from.
    assert payload["schema_version"] == "1.1"
    assert "read_narrated" in payload and "adopted" not in payload
