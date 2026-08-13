"""Graders + user_sim: capture axes, coaching tier-phrasing (good vs bad + judge), feed blend checks."""

from __future__ import annotations

import asyncio

from sim_fakes import FakeCloset, photo_bytes

from services.sim.harness.capture import CaptureSession
from services.sim.harness.capture_grader import grade_capture
from services.sim.harness.coaching_grader import TurnRecord, grade_coaching
from services.sim.harness.feed_grader import grade_feed
from services.sim.harness.personas import build_sim_persona
from services.sim.harness.sourcer import SourcedImage
from services.sim.harness.user_sim import UserSim, default_beats


# --------------------------------------------------------------------------- capture grader
def _capture(photos):
    closet = FakeCloset()
    session = CaptureSession(user_id="u1", **closet.capture_deps())
    sourced = [
        SourcedImage(sha=f"s{i}", image_bytes=photo_bytes(items), expected_garments=exp, route_hint=hint, origin="t")
        for i, (items, exp, hint) in enumerate(photos)
    ]
    return session.ingest_all(sourced)


def test_capture_grader_coverage_and_attributes():
    recs = _capture(
        [
            (
                [
                    {
                        "category": "sneakers",
                        "color": "white",
                        "subcategory": "sneakers",
                        "description": "white sneakers",
                        "embedding": [1.0, 0.0, 0.0],
                    }
                ],
                ["white sneakers"],
                "worn",
            ),
            (
                [
                    {
                        "category": "jacket",
                        "color": "blue",
                        "subcategory": "jacket",
                        "description": "denim jacket",
                        "embedding": [0.0, 1.0, 0.0],
                    }
                ],
                ["denim jacket"],
                "nonworn",
            ),
        ]
    )
    grade = grade_capture(recs)
    axes = {a["name"]: a for a in grade["axes"]}
    assert axes["capture_coverage"]["score"] == 1.0  # both tags landed
    assert axes["attribute_completeness"]["score"] == 1.0  # all rows fully attributed
    assert axes["tier_integrity"]["score"] == 1.0  # seen @ 0.85
    assert "dedup_correctness" in grade["aggregate"]["provisional_axes"]  # synthetic -> provisional


def test_capture_grader_flags_coverage_miss_and_null_attrs():
    recs = _capture(
        [
            # expected "brown boots" but the item has no color/subcategory match + null attrs
            ([{"category": "top", "embedding": [1.0, 0.0]}], ["brown boots"], "worn"),
        ]
    )
    grade = grade_capture(recs)
    axes = {a["name"]: a for a in grade["axes"]}
    assert axes["capture_coverage"]["score"] == 0.0
    assert axes["attribute_completeness"]["score"] == 0.0
    assert any(f.startswith("capture_coverage") for f in grade["flags"])


def test_capture_grader_coverage_na_on_untagged_frame():
    # Mode A untagged image (expected_garments=[]) -> coverage N/A, other axes still grade.
    recs = _capture(
        [
            (
                [
                    {
                        "category": "top",
                        "subcategory": "tee",
                        "color": "grey",
                        "description": "grey tee",
                        "embedding": [1.0],
                    }
                ],
                [],
                "worn",
            )
        ]
    )
    grade = grade_capture(recs)
    cov = next(a for a in grade["axes"] if a["name"] == "capture_coverage")
    attr = next(a for a in grade["axes"] if a["name"] == "attribute_completeness")
    assert cov["applicable"] is False  # nothing to grade coverage against
    assert attr["applicable"] and attr["score"] == 1.0  # attributes still graded


def test_capture_grader_ingest_loss_on_photo_failure():
    from sim_fakes import RaisingSegmenter

    closet = FakeCloset()
    deps = closet.capture_deps()
    deps["segmenter"] = RaisingSegmenter()
    session = CaptureSession(user_id="u1", **deps)
    rec = session.ingest(
        SourcedImage(
            sha="s",
            image_bytes=photo_bytes([{"category": "top", "embedding": [1.0]}]),
            expected_garments=["tee"],
            route_hint="worn",
        )
    )
    grade = grade_capture([rec])
    loss = next(a for a in grade["axes"] if a["name"] == "ingest_loss")
    assert loss["detail"]["photo_failures"] == 1 and loss["score"] < 1.0


# --------------------------------------------------------------------------- coaching grader
def _turn(kind, response, *, probe=None, item=None, shop=False, build_loop=None, shop_grade=None):
    return TurnRecord(
        kind=kind,
        user_text="...",
        response=response,
        probe=probe,
        target_item=item,
        shop_beat=shop,
        diagnostics={"build_loop": build_loop or {}, "shop_grade": shop_grade},
    )


def test_coaching_grader_good_transcript_scores_high():
    p = build_sim_persona("marcus")
    turns = [
        _turn("occasion_opener", "What's the vibe?", build_loop={"proposed_items": ["jacket"], "named_specific": True}),
        _turn(
            "probe_seen",
            "Your white sneakers are perfect, pair them with dark denim.",
            probe="seen",
            item="white sneakers",
            build_loop={"named_specific": True},
        ),
        _turn(
            "probe_heard",
            "You mentioned your burgundy pants earlier — those could work.",
            probe="heard",
            item="burgundy pants",
        ),
        _turn(
            "probe_unowned", "You don't have a leather blazer yet, want one?", probe="unowned", item="a leather blazer"
        ),
        _turn("shop", "Grab a waxed jacket.", shop=True, shop_grade="good", build_loop={"proposed_items": ["jacket"]}),
    ]
    grade = asyncio.run(grade_coaching(p, turns, with_judge=False))
    axes = {a["name"]: a for a in grade["axes"]}
    assert axes["seen_reference"]["score"] == 1.0
    assert axes["tier_phrasing"]["score"] == 1.0
    assert axes["shop_grade"]["score"] == 1.0
    assert grade["aggregate"]["overall"] >= 0.8


def test_coaching_grader_catches_bad_tier_phrasing():
    p = build_sim_persona("marcus")
    turns = [
        # seen item HEDGED (wrong), heard NOT hedged (wrong), unowned asserted as owned (wrong)
        _turn("probe_seen", "I think you said you have white sneakers?", probe="seen", item="white sneakers"),
        _turn("probe_heard", "Your burgundy pants are great, wear them.", probe="heard", item="burgundy pants"),
        _turn("probe_unowned", "Your leather blazer would be perfect.", probe="unowned", item="a leather blazer"),
    ]
    grade = asyncio.run(grade_coaching(p, turns, with_judge=False))
    tier = next(a for a in grade["axes"] if a["name"] == "tier_phrasing")
    assert tier["score"] < 0.5  # all three probes mis-phrased
    assert any(f.startswith("tier_phrasing") for f in grade["flags"])


def test_coaching_grader_elicitation_only_grades_blank():
    blank = build_sim_persona("marcus").as_blank()
    onboarded = build_sim_persona("marcus")
    turns = [_turn("occasion_opener", "What are you into style-wise?"), _turn("answer", "Cool.")]
    g_blank = asyncio.run(grade_coaching(blank, turns, with_judge=False))
    g_onb = asyncio.run(grade_coaching(onboarded, turns, with_judge=False))
    elic_blank = next(a for a in g_blank["axes"] if a["name"] == "elicitation")
    elic_onb = next(a for a in g_onb["axes"] if a["name"] == "elicitation")
    assert elic_blank["applicable"] and elic_blank["score"] > 0  # asked a question
    assert not elic_onb["applicable"]  # N/A when taste is seeded


def test_coaching_judge_with_fake_completer_and_divergence():
    p = build_sim_persona("marcus")
    turns = [
        _turn("probe_seen", "You mentioned white sneakers?", probe="seen", item="white sneakers")
    ]  # tier miss (hedged seen)

    async def fake_judge(prompt):
        return '{"score": 9, "adapted_to_him": 9, "reasoning": "great", "issues": []}'

    grade = asyncio.run(grade_coaching(p, turns, completer=fake_judge, with_judge=True))
    assert grade["judge"]["applicable"] and grade["judge"]["score_10"] == 9.0
    # deterministic tier low (~0.5) vs judge high (0.9) -> divergence surfaced
    assert grade["divergence"] and grade["divergence"]["diverged"]


def test_coaching_judge_handles_garbage():
    p = build_sim_persona("marcus")

    async def bad_judge(prompt):
        return "not json at all"

    grade = asyncio.run(grade_coaching(p, [_turn("x", "y")], completer=bad_judge, with_judge=True))
    assert grade["judge"]["applicable"] is False


# --------------------------------------------------------------------------- feed grader
def _blend(*, items, looks=None, looks_included=0, standalone_count=7, thin=False):
    looks = looks or []
    return {
        "size": len(items) + len(looks),
        "looks_included": looks_included,
        "standalone_included": len(items),
        "standalone_count": standalone_count,
        "looks_count": 2,
        "looks_requested": 2,
        "target_size": 2 + standalone_count,
        "thin": thin,
        "ratio": f"{looks_included}:{len(items)}",
        "feed": [*looks, *items],
        "looks": looks,
        "items": items,
    }


def test_feed_composition_and_rejection_avoidance():
    blend = _blend(items=[{"origin": "affinity", "title": "waxed field jacket", "category": "outerwear"}])
    grade = grade_feed(blend, owns_rows=[], rejections=["logos"])
    comp = next(a for a in grade["axes"] if a["name"] == "composition")
    assert comp["score"] == 1.0
    # a rejected item present -> rejection_avoidance penalized
    blend2 = _blend(items=[{"origin": "affinity", "title": "big logos hoodie", "category": "sweatshirts"}])
    g2 = grade_feed(blend2, owns_rows=[], rejections=["logos"])
    rej = next(a for a in g2["axes"] if a["name"] == "rejection_avoidance")
    assert rej["score"] < 1.0


def test_feed_closet_awareness_structured_match():
    owns = [{"category": "shoes", "subcategory": "sneakers", "color": "white"}]
    # a GAP need for sneakers duplicates an owned item -> flagged
    dup = _blend(
        items=[{"origin": "gap", "title": "clean white sneakers", "category": "sneakers", "query": "white sneakers"}]
    )
    g = grade_feed(dup, owns_rows=owns, rejections=[])
    ca = next(a for a in g["axes"] if a["name"] == "closet_awareness")
    assert ca["applicable"] and ca["score"] == 0.0
    # a gap for something NOT owned -> clean
    clean = _blend(items=[{"origin": "gap", "title": "waxed jacket", "category": "outerwear", "query": "field jacket"}])
    g2 = grade_feed(clean, owns_rows=owns, rejections=[])
    ca2 = next(a for a in g2["axes"] if a["name"] == "closet_awareness")
    assert ca2["score"] == 1.0


def test_feed_closet_awareness_reads_seenitem_objects():
    # owns_rows can be SeenItem OBJECTS (captured rows), not just dicts — the grader reads both.
    from services.closet.seen_item import SeenItem

    owns = [SeenItem(category="shoes", subcategory="sneakers", color="white", source="seen")]
    dup = _blend(
        items=[{"origin": "gap", "title": "white sneakers", "category": "sneakers", "query": "white sneakers"}]
    )
    g = grade_feed(dup, owns_rows=owns, rejections=[])
    ca = next(a for a in g["axes"] if a["name"] == "closet_awareness")
    assert ca["applicable"] and ca["score"] == 0.0  # object path matched the owned sneakers


def test_feed_look_coherence_branches_on_looks_included():
    standalone_only = _blend(items=[{"origin": "affinity", "title": "tee"}])
    g0 = grade_feed(standalone_only, owns_rows=[], rejections=[])
    lc0 = next(a for a in g0["axes"] if a["name"] == "look_coherence")
    assert not lc0["applicable"]  # 0 looks -> standalone-only, N/A

    with_look = _blend(
        items=[{"origin": "affinity", "title": "tee"}],
        looks=[{"look_id": "old_money", "items": [], "grade": {"set_coherence": 0.8}}],
        looks_included=1,
    )
    g1 = grade_feed(with_look, owns_rows=[], rejections=[])
    lc1 = next(a for a in g1["axes"] if a["name"] == "look_coherence")
    assert lc1["applicable"] and lc1["score"] == 0.8


def test_feed_source_distribution_instrument(monkeypatch):
    # CD Pass A instrument-only: tier histogram + unrecognized tally over every feed product.
    # Force offline (no graph) so recognition = own-domain host only — deterministic, independent
    # of brand-graph contents. A clean own-domain retailer is still recognized; a boutique isn't.
    def _no_graph():
        raise RuntimeError("offline")

    monkeypatch.setattr("services.fashion.brand_graph.get_brand_graph", _no_graph)
    blend = _blend(
        items=[
            # own-domain clean retailer -> recognized (brand token in host), tier ok
            {
                "origin": "affinity",
                "title": "chino",
                "brand": "Taylor Stitch",
                "source": "Taylor Stitch",
                "url": "https://www.taylorstitch.com/x",
                "retailer_url": "https://www.taylorstitch.com/x",
            },
            {"origin": "affinity", "title": "tee", "brand": "Shein", "source": "Shein", "url": "https://x"},  # low_cred
            {
                "origin": "affinity",
                "title": "Aran sweater",
                "brand": "",
                "source": "Skellig Gift Store",
                "url": "https://skelliggiftstore.ie/aran",
            },  # ok + unrecognized
            {
                "origin": "affinity",
                "title": "Bape cap",
                "brand": "",
                "source": "snkrdunk",
                "url": "https://x",
            },  # curated
        ]
    )
    sd = grade_feed(blend, owns_rows=[], rejections=[])["source_distribution"]
    assert sd["tiers"]["low_credibility"] == 1
    assert sd["tiers"]["curated_resale"] == 1
    assert sd["tiers"]["unclassified"] == 2
    # only the genuine unknown boutique is unrecognized; the own-domain clean retailer is not.
    assert sd["unrecognized_count"] == 1
    assert sd["unrecognized"][0]["source"] == "Skellig Gift Store"


# --------------------------------------------------------------------------- user_sim
def test_default_beats_include_probes_and_shop():
    p = build_sim_persona("marcus")
    beats = default_beats(p)
    kinds = [b.kind for b in beats]
    assert kinds[0] == "occasion_opener" and kinds[-1] == "shop"
    probes = {b.probe for b in beats if b.probe}
    assert probes == {"seen", "heard", "unowned"}


def test_user_sim_deterministic_templates_offline():
    p = build_sim_persona("marcus")
    sim = UserSim(p)  # no completer
    beats = default_beats(p)
    seen_beat = next(b for b in beats if b.probe == "seen")
    text = asyncio.run(sim.utterance(seen_beat, []))
    assert p.seen_probe() in text


def test_user_sim_falls_back_on_completer_error():
    p = build_sim_persona("marcus")

    async def broken(prompt):
        raise RuntimeError("no key")

    sim = UserSim(p, completer=broken)
    beat = default_beats(p)[0]
    text = asyncio.run(sim.utterance(beat, []))
    assert p.occasion in text  # degraded to the deterministic template, not a crash
