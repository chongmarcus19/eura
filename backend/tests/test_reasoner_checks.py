"""Unit tests for the Tier-1/Tier-2 checker logic (board #352) — pure, no LLM/DB."""

from __future__ import annotations

from services.reasoner.checks import (
    break_reasoning_taste_free,
    check_body_rule,
    check_density,
    check_diet,
    check_disposition,
    check_phase_runs,
    check_schema_validity,
    flicker_rate,
    run_tier1,
    stability,
    tier2_invariant,
)


def _mech(assessment, status="working"):
    return {"assessment": assessment, "status": status, "evidence": "e"}


def _artifact(
    *,
    score=8,
    breaks=None,
    aesthetic=("classic",),
    disposition="yes",
    occasion_fit="on",
    mech_words=20,
    body=False,
    fixes=None,
    aligned="on_lane",
):
    long = " ".join(["word"] * mech_words)
    prop = "the trouser break elongates his frame and makes him read tall" if body else long
    return {
        "artifact_id": "a",
        "session_id": "s",
        "endpoint": "outfit_photo",
        "derived": {"disposition": disposition},
        "diet_audit": {
            "taste_in_verdict_room": False,
            "verdict_inputs": ["subject", "perception", "image", "mechanics_knowledge"],
        },
        "perception": {"framing": {"read_confidence": "high"}},
        "situation_block": {"occasion_fit": occasion_fit, "what_clashes": "", "bridge": ""},
        "verdict_block": {
            "aesthetic": list(aesthetic),
            "occasion_floor": {"resolved": None, "conditional": {"casual": "pass"}},
            "mechanics": {"proportion": _mech(prop), "color": _mech(long), "fit": _mech(long), "layering": _mech(long)},
            "breaks": breaks or [],
            "verdict": {"judgment": "j"},
        },
        "fit_block": {"direction_alignment": {"aligned": aligned, "note": "n"}, "fixes": fixes or []},
        "phase_runs": [
            {
                "phase": "perception",
                "model": "gpt-4o",
                "prompt_version": "perc-1",
                "tokens_in": 0,
                "tokens_out": 0,
                "latency_ms": 700,
            },
            {
                "phase": "verdict",
                "model": "claude-sonnet-4-6",
                "prompt_version": "verdict-1",
                "tokens_in": 800,
                "tokens_out": 300,
                "latency_ms": 1200,
            },
            {
                # THE ROOM's row, written by the pipeline since #435 and missing from this fixture
                # until the merge-1 review noticed check_phase_runs still expected three rows — the
                # fixture agreed with the bug, which is why the test never caught it. Order matters:
                # the pipeline writes [perception, verdict, situation, fit].
                # Zero cost is the shipping state post-merge — the pair's latency and tokens sit on
                # `perception` and merged_into names where this row's time went.
                "phase": "situation",
                "model": "gpt-4o",
                "prompt_version": "obsroom-1",
                "tokens_in": 0,
                "tokens_out": 0,
                "latency_ms": 0,
                "merged_into": "observation+room",
            },
            {
                "phase": "fit",
                "model": "claude-sonnet-4-6",
                "prompt_version": "fit-1",
                "tokens_in": 1000,
                "tokens_out": 250,
                "latency_ms": 900,
            },
        ],
    }


def test_clean_artifact_passes_all_tier1():
    assert run_tier1(_artifact()) == {}


def test_phase_runs_flags_a_missing_situation_row():
    """The other half of correcting the expected list. Changing a constant proves nothing on its
    own — this is the assertion that the check can still CATCH something, and specifically that it
    catches the shape it was silently accepting-and-rejecting for everyone before (three rows where
    the pipeline writes four). An artifact missing THE ROOM's row means the occasion signal that
    feeds the disposition never ran, which is exactly what a Tier-1 check is for."""
    art = _artifact()
    art["phase_runs"] = [r for r in art["phase_runs"] if r["phase"] != "situation"]
    probs = check_phase_runs(art)
    assert probs and "situation" in probs[0]


def test_schema_flags_null_breaks_and_bad_disposition():
    art = _artifact()
    art["verdict_block"]["breaks"] = None
    art["derived"]["disposition"] = "maybe"
    probs = check_schema_validity(art)
    assert any("breaks is null" in x for x in probs)
    assert any("disposition invalid" in x for x in probs)


def test_diet_catches_leak():
    art = _artifact()
    art["diet_audit"]["verdict_inputs"].append("taste_identity")
    art["diet_audit"]["taste_in_verdict_room"] = True
    probs = check_diet(art)
    assert any("taste_in_verdict_room" in x for x in probs)
    assert any("forbidden" in x for x in probs)


def test_disposition_recompute_mismatch():
    # occasion_fit 'off' -> recomputes "no"; store "yes" to force a mismatch (board #435 §5).
    art = _artifact(occasion_fit="off", disposition="yes")
    probs = check_disposition(art)
    assert probs and "mismatch" in probs[0]


def test_disposition_recompute_match():
    art = _artifact(occasion_fit="off", disposition="no")
    assert check_disposition(art) == []


def test_phase_runs_flags_zero_tokens_on_verdict():
    art = _artifact()
    art["phase_runs"][1]["tokens_in"] = 0
    probs = check_phase_runs(art)
    assert any("non-positive tokens" in x for x in probs)


def test_density_leak_detected():
    short = _artifact(mech_words=4)  # coaching-short
    probs = check_density(short)
    assert probs and "density leak" in probs[0]
    assert check_density(_artifact(mech_words=25)) == []


def test_body_rule_flags_physique_reference():
    probs = check_body_rule(_artifact(body=True))  # "...elongates his frame and makes him read tall"
    assert probs and "body reference" in probs[0]
    assert check_body_rule(_artifact(body=False)) == []


def _art_with_prop(text):
    a = _artifact()
    a["verdict_block"]["mechanics"]["proportion"]["assessment"] = text
    return a


def test_body_rule_ignores_garment_proportion_vocabulary():
    """Real run-1 false positives: composition/garment language must NOT flag (the overload CD named)."""
    for clean in [
        "a grounding visual weight on the left side balances the silhouette",
        "the belt buckle is a deliberate waist marker at the waist transition of the outfit",
        "within the fashion-forward frame this reads as deliberate; the white frame lifts it",
        "the cropped jacket terminating at the high hip against wide-leg trousers",
    ]:
        assert check_body_rule(_art_with_prop(clean)) == [], f"false positive on: {clean}"


def test_body_rule_flags_real_body_quality():
    for dirty in [
        "his broad shoulders make him read short",
        "the jacket hides his physique",
        "flatters his lean frame",
    ]:
        assert check_body_rule(_art_with_prop(dirty)), f"missed body ref: {dirty}"


def test_tier2_identical_verdict_different_fits_passes():
    a = _artifact(fixes=[{"fix": "swap shoes"}], aligned="on_lane")
    b = _artifact(fixes=[{"fix": "add a belt"}], aligned="adjacent")
    assert tier2_invariant([("test_a", a), ("test_b", b)]) == []


def test_tier2_disposition_variation_is_stop():
    # board R3: tier2 keys on the DERIVED DISPOSITION, not the deleted execution_score.
    a = _artifact(disposition="yes")
    b = _artifact(disposition="almost")  # taste leaked into verdict -> disposition moved
    probs = tier2_invariant([("test_a", a), ("test_b", b)])
    assert any("TASTE LEAKED INTO THE VERDICT" in x for x in probs)


def test_tier2_breaks_variation_flags_b_rerun():
    a = _artifact(breaks=[{"mechanic": "fit", "what": "loose", "severity": "minor"}])
    b = _artifact(breaks=[])
    probs = tier2_invariant([("test_a", a), ("test_b", b)])
    assert any("B re-ran per profile" in x for x in probs)


def test_tier2_identical_fits_warns():
    a = _artifact(fixes=[{"fix": "same"}], aligned="on_lane")
    b = _artifact(fixes=[{"fix": "same"}], aligned="on_lane")
    probs = tier2_invariant([("test_a", a), ("test_b", b)])
    assert any("taste may not be reaching C" in x for x in probs)


def test_stability_reports_variance():
    runs = [_artifact(disposition="yes"), _artifact(disposition="yes"), _artifact(disposition="almost")]
    s = stability(runs)
    assert s["n"] == 3
    assert s["disposition"]["distinct"] == 2


def test_break_reasoning_taste_free_flags_identity_references():
    # #407 §5: a break `what` that references the wearer's taste/identity is a violation.
    clean = {"breaks": [{"id": "b1", "mechanic": "proportion", "what": "the trouser break obscures the shoe"}]}
    assert break_reasoning_taste_free(clean) == []
    leaked = {
        "breaks": [
            {"id": "b1", "mechanic": "occasion", "what": "this is the opposite of his stated taste direction"},
        ]
    }
    probs = break_reasoning_taste_free(leaked)
    assert len(probs) == 1 and "§5 violation" in probs[0]


def test_stability_reports_aesthetic_distinct():
    runs = [_artifact(aesthetic=("classic",)), _artifact(aesthetic=("classic", "streetwear"))]
    s = stability(runs)
    assert s["aesthetic_distinct"] == 2


# --- flicker RATE (board #356): 5 photos x N passes -> fraction of photos that flicker ---
def _passes(dispositions, breaks_counts=None, aesthetics=None):
    n = len(dispositions)
    breaks_counts = breaks_counts or [0] * n
    aesthetics = aesthetics or [("classic",)] * n
    return [
        _artifact(
            disposition=dispositions[i],
            breaks=[{"mechanic": "fit", "what": "x", "severity": "minor"}] * breaks_counts[i],
            aesthetic=aesthetics[i],
        )
        for i in range(n)
    ]


def test_flicker_rate_counts_fraction_of_photos_that_flicker():
    # board R3: the headline flicker axis is the DISPOSITION, not the deleted score.
    per_photo = {
        "stable.jpg": _passes(["yes", "yes", "yes"]),  # no flicker on any axis
        "disp.jpg": _passes(["yes", "almost", "yes"]),  # disposition flickers
        "breaks.jpg": _passes(["yes", "yes", "yes"], breaks_counts=[0, 0, 1]),  # breaks flicker
        "aesth.jpg": _passes(["yes", "yes", "yes"], aesthetics=[("classic",), ("classic", "streetwear"), ("classic",)]),
    }
    r = flicker_rate(per_photo)
    assert r["n_photos"] == 4
    assert r["rate"]["disposition"] == 0.25
    assert r["rate"]["breaks_count"] == 0.25
    assert r["rate"]["aesthetic"] == 0.25
    assert r["flickering_photos"]["breaks_count"] == ["breaks.jpg"]
    assert r["flickering_photos"]["disposition"] == ["disp.jpg"]


def test_flicker_rate_all_stable_is_zero():
    per_photo = {f"p{i}.jpg": _passes(["yes", "yes", "yes"]) for i in range(5)}
    r = flicker_rate(per_photo)
    assert r["rate"] == {"disposition": 0.0, "breaks_count": 0.0, "aesthetic": 0.0}
