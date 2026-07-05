"""SimPersona: roster shape, seed reshaping (onboarded vs blank), manifest 70/30, probe ground truth."""

from __future__ import annotations

from services.sim.harness.personas import build_sim_persona, build_sim_roster, list_sim_personas


def test_roster_has_both_variants_per_persona():
    roster = build_sim_roster()
    ids = list_sim_personas()
    assert len(roster) == 2 * len(ids)  # onboarded + blank for each
    variants = {(p.persona_id, p.variant) for p in roster}
    for pid in ids:
        assert (pid, "onboarded") in variants
        assert (pid, "blank") in variants


def test_roster_can_exclude_blank():
    roster = build_sim_roster(include_blank=False)
    assert all(p.variant == "onboarded" for p in roster)
    assert len(roster) == len(list_sim_personas())


def test_onboarded_seed_shape_matches_set_profile():
    p = build_sim_persona("marcus")
    seed = p.seed_kwargs()
    assert seed["taste_identity"]["synthesized_anchor"] == p.taste_identity
    assert seed["taste_identity"]["confidence"] >= 0.5  # keeps the taste anchor live
    assert seed["known_facts"]["identity"]["name"] == "Marcus"
    assert isinstance(seed["known_facts"]["preferences"], list)
    assert seed["occasion"] == "dinner"
    # the ONLY seeded owns are the heard items (everything else comes from capture)
    assert seed["owns"] == p.heard_seed


def test_blank_seed_is_bare_users_row():
    p = build_sim_persona("marcus").as_blank()
    seed = p.seed_kwargs()
    assert seed["taste_identity"] is None
    assert seed["known_facts"] is None
    assert seed["owns"] is None
    assert p.blank and p.variant == "blank"
    # blank still has the manifest (capture still runs) but a blank feed reference
    assert p.expected_owns() == build_sim_persona("marcus").expected_owns()
    assert p.feed_profile_reference()["taste_identity"] == ""


def test_manifest_mixes_worn_and_nonworn():
    p = build_sim_persona("marcus")
    hints = [m.route_hint for m in p.manifest]
    assert "worn" in hints and "nonworn" in hints  # D3/D8 ~70/30
    assert p.manifest[0].route_hint == "worn"  # first item worn (deterministic)


def test_probe_ground_truth_is_distinct():
    p = build_sim_persona("marcus")
    seen, heard, unowned = p.seen_probe(), p.heard_probe(), p.unowned_probe()
    assert seen in p.expected_owns()  # a captured item
    assert heard and heard not in p.expected_owns()  # mentioned, not captured
    assert unowned and unowned not in p.expected_owns() and unowned != heard


def test_heard_seed_is_a_warm_item_not_in_cold_manifest():
    p = build_sim_persona("marcus", tier="cold")
    assert p.heard_seed  # marcus owns_warm has items beyond his cold manifest
    for item in p.heard_seed:
        assert item not in p.expected_owns()


def test_unknown_persona_raises():
    import pytest

    with pytest.raises(KeyError):
        build_sim_persona("nobody")
