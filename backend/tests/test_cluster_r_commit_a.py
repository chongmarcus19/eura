"""Cluster R commit A — the causal WHY is EMITTED, and nothing consumes it yet (board #377 §3).

#377 bisected reason-for-decline into two commits specifically so the confabulation failure becomes
impossible BY CONSTRUCTION rather than prevented by remembering to do things in order:

  A (this one) — THE READ emits the mechanical why, THE TASTE emits the taste why and the branch.
                 NO coaching prompt site changes. ZERO behaviour delta.
  B (next)     — strip the three sites that improvise a reason, now that the real one exists.

So the two most important tests here assert that NOTHING HAPPENED: the rendered coaching prompt is
unchanged and no coaching path reads the new fields. #377 is explicit that a behaviour change on
this commit is itself the finding — "something is reading the new fields that should not be, and we
find that on a commit with no other content in it."
"""

import dataclasses
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.reasoner import schema as S
from services.reasoner.pipeline import _apply_floor_override, _map_fit_block


def _floor(resolved):
    return S.OccasionFloor(resolved=resolved, for_occasion="a wedding", conditional=None)


def _situation(occasion_fit="on", **kw):
    return S.SituationBlock(occasion_fit=occasion_fit, what_clashes="", bridge="", **kw)


def _verdict(floor_resolved="pass", mechanical_why="the tuck gives a clean break"):
    note = S.MechanicNote(assessment="fine", status="working")
    return S.VerdictBlock(
        direction_read="smart casual",
        aesthetic=["classic"],
        intent="drinks",
        whats_carrying_it="the palette",
        mechanics=S.Mechanics(proportion=note, color=note, fit=note, layering=note),
        occasion_read="reads business-adjacent",
        occasion_floor=_floor(floor_resolved),
        verdict=S.VerdictInner(judgment="clean"),
        mechanical_why=mechanical_why,
    )


# --- the emission itself ----------------------------------------------------


def test_the_read_carries_the_mechanical_why():
    assert _verdict().mechanical_why == "the tuck gives a clean break"


def test_the_taste_carries_the_taste_why_and_the_branch():
    fit = _map_fit_block(
        {
            "direction_alignment": {"aligned": "on_lane"},
            "fixes": [],
            "taste_why": "the softer shoulder is closer to how he actually dresses",
            "register": "steer",
        },
        match_by_id={},
        has_breaks=False,
        knowledge_fired=[],
        knowledge_considered=0,
        min_score_applied=0.0,
    )
    assert fit.taste_why == "the softer shoulder is closer to how he actually dresses"
    assert fit.register == "steer"


@pytest.mark.parametrize("bad", [None, "", "push", "maybe", 3, {"register": "steer"}])
def test_an_unusable_register_falls_back_to_agree_not_steer(bad):
    """The default direction is the whole point. A model that omitted the field has told us nothing,
    and manufacturing an objection out of a missing value is exactly the nitpicking failure #377 §2
    named. Defaulting to "steer" would make the safest-looking bug the loudest one."""
    fit = _map_fit_block(
        {"direction_alignment": {"aligned": "on_lane"}, "fixes": [], "register": bad},
        match_by_id={},
        has_breaks=False,
        knowledge_fired=[],
        knowledge_considered=0,
        min_score_applied=0.0,
    )
    assert fit.register == "agree"


@pytest.mark.parametrize("shouty", ["STEER", "Direct", " agree "])
def test_a_recognisable_register_is_normalised_rather_than_discarded(shouty):
    """ "STEER" plainly means steer. Discarding it would silently downgrade a real judgement to
    "agree" — the same enum-normalising every other field in this module already does."""
    fit = _map_fit_block(
        {"direction_alignment": {"aligned": "on_lane"}, "fixes": [], "register": shouty},
        match_by_id={},
        has_breaks=False,
        knowledge_fired=[],
        knowledge_considered=0,
        min_score_applied=0.0,
    )
    assert fit.register == shouty.strip().lower()


def test_all_three_branches_survive_the_mapping():
    """#377 §2: a two-branch rule teaches her to always have an objection. If any branch cannot get
    through the mapping, the three-branch design is dead on arrival regardless of the prompt."""
    seen = set()
    for want in ("direct", "steer", "agree"):
        fit = _map_fit_block(
            {"direction_alignment": {"aligned": "on_lane"}, "fixes": [], "register": want},
            match_by_id={},
            has_breaks=False,
            knowledge_fired=[],
            knowledge_considered=0,
            min_score_applied=0.0,
        )
        seen.add(fit.register)
    assert seen == {"direct", "steer", "agree"}


# --- P6: branch 1 belongs to THE READ ---------------------------------------


# WHICH FLOOR CHANGED (P1, 2026-08-12), AND THESE TESTS MOVED WITH IT.
#
# They used to drive the override from THE READ's `occasion_floor` — a three-bucket read emitted
# WHILE LOOKING AT THE PHOTO, which is the defect #580 diagnosed: it defines the occasion down until
# the outfit clears it, then judges the outfit against that. #581-#593 replaced it with
# services/reasoner/floors.py, computed from the occasion string alone and image-free by invariant.
#
# The DISPOSITION moved to the new floor at #522. The REGISTER did not — so the two were answering
# the same question from two models that never see each other, and could disagree on a single turn:
# "be direct, he is under the floor" over a verdict of `yes`. Photo 1 / H1 did exactly that.
#
# THE RULE IS UNCHANGED and is still #377 §2 — a formality violation is taste-blind and THE TASTE
# must not soften it into a steer. Only the source of truth moved.


def _check(passes: bool, bucket: str = "business_formal"):
    """One FloorCheck, the shape apply_floor already consumes."""
    from services.reasoner.floors import FloorCheck

    return FloorCheck(
        bucket=bucket,
        satisfied=["a shirt"] if passes else [],
        missing=[] if passes else ["a suit", "a tie"],
        disqualifiers_present=[],
    )


@pytest.mark.parametrize("emitted", ["agree", "steer", "direct"])
def test_a_failed_floor_forces_direct_whatever_the_taste_said(emitted):
    """A formality violation is taste-blind (#377 §2). THE TASTE must not be able to soften it into
    a steer because the outfit happens to suit him — a great outfit below the floor is still below
    the floor."""
    fit = S.FitBlock(direction_alignment=S.DirectionAlignment(aligned="on_lane"), register=emitted)
    _apply_floor_override(fit, _verdict(), [_check(passes=False)])
    assert fit.register == "direct"


@pytest.mark.parametrize("emitted", ["agree", "steer"])
def test_a_passing_floor_leaves_the_taste_branch_alone(emitted):
    """The override is a floor guard, not a general rewrite. If it also fired on a passing floor it
    would erase the taste layer's judgement entirely."""
    fit = S.FitBlock(direction_alignment=S.DirectionAlignment(aligned="on_lane"), register=emitted)
    _apply_floor_override(fit, _verdict(), [_check(passes=True)])
    assert fit.register == emitted


@pytest.mark.parametrize("emitted", ["agree", "steer"])
def test_a_floor_that_never_fired_leaves_the_register_to_the_taste_layer(emitted):
    """MOST ROOMS HAVE NO CODE (#593), so no floor resolves and checks is empty on most turns. An
    absent floor is not a passed one and certainly not a failed one — treating empty as a violation
    would make her blunt on every casual turn, which is #441 wearing a different hat."""
    fit = S.FitBlock(direction_alignment=S.DirectionAlignment(aligned="on_lane"), register=emitted)
    _apply_floor_override(fit, _verdict(), [])
    _apply_floor_override(fit, _verdict(), None)
    assert fit.register == emitted


def test_the_reads_own_occasion_floor_no_longer_drives_the_register():
    """THE POINT OF P1, pinned so it cannot quietly revert. THE READ still EMITS `occasion_floor` —
    #591 §7 puts that layer out of scope, and pulling a field from a validated prompt to delete dead
    plumbing is a bad trade — but nothing here reads it. A `fail` from THE READ with no room floor
    behind it must not force the register, or the two floors are back to disagreeing."""
    fit = S.FitBlock(direction_alignment=S.DirectionAlignment(aligned="on_lane"), register="agree")
    _apply_floor_override(fit, _verdict(floor_resolved="fail"), [])
    assert fit.register == "agree"


def test_the_override_tolerates_a_missing_block():
    _apply_floor_override(None, _verdict(), [_check(passes=False)])  # must not raise
    fit = S.FitBlock(direction_alignment=S.DirectionAlignment(aligned="on_lane"), register="agree")
    _apply_floor_override(fit, None, None)
    assert fit.register == "agree"


# --- P1 / P2: the commit must change NOTHING downstream ----------------------


def test_the_reason_reaches_coaching_through_the_advisor_and_nowhere_else():
    """COMMIT B UPDATED THIS. It asserted the opposite — that NOTHING read the new fields — which was
    the correct contract while commit A stood alone and the strip had not happened. Commit B is the
    strip, so the fields are now consumed, and inverting the assertion is the intended lifecycle of
    this test rather than a weakened one.

    What it still guarantees is the part that matters: consumption happens in ONE place. The advisor
    block is the single seam between reasoner and coaching (#477 SHAPE), so a second reader appearing
    in a handler or in the prod prompt means the projection has grown a second home — the exact drift
    (d) was built to end.
    """
    root = Path(__file__).parent.parent
    keys = ("mechanical_why", "taste_why")
    advisor = (root / "prompts" / "reasoner_advisor.py").read_text(encoding="utf-8")
    assert all(k in advisor for k in keys), "the advisor must carry the reason — that is commit B"

    must_not_read = [
        root / "prompts" / "eura_coaching_system.py",  # PROD prompt: untouched by the fork, always
        *(root / "controller" / "handlers").glob("*.py"),
    ]
    offenders = [f.name for f in must_not_read if f.exists() and any(k in f.read_text(encoding="utf-8") for k in keys)]
    assert offenders == [], f"the reason must reach coaching only via the advisor block; found in {offenders}"


def test_the_three_strip_sites_are_still_intact():
    """Commit B strips these. If one has already gone, the commits have been interleaved and the
    ordering guarantee — that a strip can never precede its emission — is gone."""
    root = Path(__file__).parent.parent
    coaching = (root / "prompts" / "eura_coaching_system.py").read_text(encoding="utf-8")
    persona = (root / "controller" / "eura_persona.py").read_text(encoding="utf-8")
    assert '"reasoning_moments"' in coaching
    assert '"disagreement_register"' in coaching
    assert "_OPINION_HOLD_22" in persona


def test_the_new_fields_round_trip_through_json():
    """The artifact persists to JSONB and the offline harness reads fields off the dict directly. A
    field that does not survive to_dict() is invisible to every downstream reader of this work."""
    from services.reasoner import artifact_to_dict

    art = S.VerdictArtifact(
        artifact_id="a",
        session_id="s",
        turn_index=0,
        created_ts="2026-08-02T00:00:00Z",
        endpoint="outfit_photo",
        subject=S.SubjectBlock(subject_type="worn_outfit", provenance="camera", raw_ref=S.RawRef()),
        diet_audit=S.DietAudit(),
        derived=S.DerivedBlock(disposition="yes"),
        verdict_block=_verdict(mechanical_why="the twill weight holds the line"),
        fit_block=S.FitBlock(
            direction_alignment=S.DirectionAlignment(aligned="on_lane"),
            taste_why="closer to his lane",
            register="agree",
        ),
    )
    d = artifact_to_dict(art)
    assert d["verdict_block"]["mechanical_why"] == "the twill weight holds the line"
    assert d["fit_block"]["taste_why"] == "closer to his lane"
    assert d["fit_block"]["register"] == "agree"


def test_the_fields_are_optional_so_old_artifacts_still_construct():
    """verdict_artifacts holds rows written before this commit. Making either field required would
    break every read of the existing table."""
    v = S.VerdictBlock(
        direction_read="d",
        aesthetic=[],
        intent="i",
        whats_carrying_it="w",
        mechanics=S.Mechanics(
            proportion=S.MechanicNote(assessment="", status="working"),
            color=S.MechanicNote(assessment="", status="working"),
            fit=S.MechanicNote(assessment="", status="working"),
            layering=S.MechanicNote(assessment="", status="working"),
        ),
        occasion_read="o",
        occasion_floor=_floor("pass"),
        verdict=S.VerdictInner(judgment="j"),
    )
    assert v.mechanical_why == ""
    f = S.FitBlock(direction_alignment=S.DirectionAlignment(aligned="on_lane"))
    assert f.taste_why == "" and f.register == "agree"
    assert {fl.name for fl in dataclasses.fields(S.FitBlock)} >= {"taste_why", "register"}


# --- the prompts actually ask for it ----------------------------------------


def test_the_verdict_prompt_asks_for_the_mechanism_not_the_conclusion():
    from services.reasoner.prompts import build_verdict_prompt

    _, user = build_verdict_prompt(
        S.SubjectBlock(subject_type="worn_outfit", provenance="camera", occasion="a wedding"),
        {"garments": [], "palette": [], "framing": {}},
        "",
    )
    assert "mechanical_why" in user
    assert "Taste-blind" in user  # THE READ never sees the wearer, and the field must not smuggle him in


def test_the_fit_prompt_names_all_three_registers_and_warns_off_the_default():
    from services.reasoner.prompts import build_fit_prompt

    _, user = build_fit_prompt(
        {"direction_read": "d", "breaks": [], "mechanics": {}, "whats_carrying_it": "w"},
        closet_matches=[],
        taste_identity_text="old money",
    )
    assert "taste_why" in user
    for branch in ('"direct"', '"steer"', '"agree"'):
        assert branch in user
    assert 'Do NOT default to "steer"' in user


# --- regressions found by the pre-PR gate ------------------------------------


@pytest.mark.parametrize("floor", ["pass", None, {"resolved": "fail"}, [], 0, {"resolved": None}])
def test_the_fit_digest_survives_a_malformed_floor(floor):
    """run_fit is handed ab.verdict_d — the RAW model JSON, not the validated dataclass. Every other
    read in the digest is a flat .get() that survives any type; the floor is the only NESTED read.
    A model emitting a bare "occasion_floor": "pass" raised AttributeError and took the entire C
    phase down with it — a crash introduced by this commit and caught before it shipped."""
    from services.reasoner.prompts import build_fit_prompt

    _, user = build_fit_prompt(
        {"direction_read": "d", "breaks": [], "mechanics": {}, "occasion_floor": floor},
        closet_matches=[],
        taste_identity_text="old money",
    )
    assert "occasion_floor (FORMALITY gate" in user


def test_the_digest_reports_the_floor_when_it_is_well_formed():
    """The guard must not swallow the real value — C needs the floor to reach "direct" itself."""
    from services.reasoner.prompts import build_fit_prompt

    _, user = build_fit_prompt(
        {"direction_read": "d", "breaks": [], "mechanics": {}, "occasion_floor": {"resolved": "fail"}},
        closet_matches=[],
        taste_identity_text="old money",
    )
    assert "occasion_floor (FORMALITY gate, pass/fail): fail" in user


def test_taste_fit_leaves_register_at_its_documented_default():
    """The taste_fit endpoint has no verdict block and its prompt asks for neither field, so register
    is a CONSTANT "agree" there rather than a judgement. Pinned so the constant is known rather than
    discovered by a commit-B consumer reading it as "she has no objection"."""
    from services.reasoner.prompts import build_taste_fit_prompt

    subject = S.SubjectBlock(subject_type="product_record", provenance="product_library")
    _, user = build_taste_fit_prompt(subject, taste_identity_text="old money")
    assert "register" not in user and "taste_why" not in user


# --- the wiring, not just the function ---------------------------------------


def _ab_result(floor="fail"):
    """P1: the override now reads the ROOM's floor checks, so that is what this seeds. THE READ's
    `occasion_floor` is left on the fixture exactly as it was — it is still emitted in production
    and leaving it here keeps the fixture honest about what an ABResult actually carries, while the
    checks are what the assertion turns on."""
    from services.reasoner.pipeline import ABResult

    v = _verdict(floor_resolved=floor)
    return ABResult(
        perception_d={"garments": [], "palette": [], "framing": {}},
        perception=S.PerceptionBlock(garments=[], palette=[], framing=S.Framing(read_confidence="high")),
        verdict_d={"occasion_floor": {"resolved": floor}, "breaks": []},
        verdict=v,
        situation=_situation("on"),
        perception_run=S.PhaseRun(
            phase="perception", model="m", prompt_version="v", latency_ms=1, tokens_in=0, tokens_out=0
        ),
        verdict_run=S.PhaseRun(phase="verdict", model="m", prompt_version="v", latency_ms=1, tokens_in=0, tokens_out=0),
        situation_run=S.PhaseRun(
            phase="situation", model="m", prompt_version="v", latency_ms=1, tokens_in=0, tokens_out=0
        ),
        floor_checks=[_check(passes=(floor == "pass"))],
    )


@pytest.mark.parametrize("floor,expected", [("fail", "direct"), ("pass", "steer")])
def test_run_c_actually_applies_the_floor_override(monkeypatch, floor, expected):
    """The unit tests above prove _apply_floor_override WORKS. This proves it is CALLED — delete the
    line in run_c and those tests all still pass while the guarantee is gone. That is the exact
    shape of bug this codebase has shipped before (a green test proving nothing)."""
    import asyncio

    from services.reasoner import pipeline as P

    async def fake_run_fit(*a, **kw):
        # C emits "steer" every time; only the join may turn it into "direct"
        return {"direction_alignment": {"aligned": "on_lane"}, "fixes": [], "register": "steer"}, S.PhaseRun(
            phase="fit", model="m", prompt_version="v", latency_ms=1, tokens_in=0, tokens_out=0
        )

    monkeypatch.setattr(P.phases, "run_fit", fake_run_fit)
    monkeypatch.setattr(P, "resolve_taste_identity", lambda t, u: None)
    monkeypatch.setattr(P, "retrieve_closet_matches", lambda u, g: [])
    monkeypatch.setattr(P, "render_taste_identity", lambda t: "")
    monkeypatch.setattr(
        P,
        "fire_knowledge",
        lambda ctx, phase: type("K", (), {"prompt_text": "", "fired": [], "considered": 0, "min_score_applied": 0.0})(),
    )

    art = asyncio.run(
        P.run_c(
            _ab_result(floor),
            session_id="s",
            turn_index=0,
            base_subject=S.SubjectBlock(subject_type="worn_outfit", provenance="camera", raw_ref=S.RawRef()),
            user_id="u",
        )
    )
    assert art.fit_block.register == expected


# --- P1, behaviourally: the coaching render is byte-identical ----------------


def _artifact_dict(with_new_fields: bool):
    from services.reasoner import artifact_to_dict

    art = S.VerdictArtifact(
        artifact_id="a",
        session_id="s",
        turn_index=0,
        created_ts="2026-08-02T00:00:00Z",
        endpoint="outfit_photo",
        subject=S.SubjectBlock(subject_type="worn_outfit", provenance="camera", raw_ref=S.RawRef()),
        diet_audit=S.DietAudit(),
        derived=S.DerivedBlock(disposition="almost"),
        verdict_block=_verdict(
            mechanical_why="the tuck gives a clean break so the trouser reads long" if with_new_fields else ""
        ),
        situation_block=_situation("on"),
        fit_block=S.FitBlock(
            direction_alignment=S.DirectionAlignment(aligned="on_lane"),
            taste_why="a straight leg reads inherited rather than bought" if with_new_fields else "",
            register="steer" if with_new_fields else "agree",
        ),
    )
    return artifact_to_dict(art)


def test_the_coaching_render_now_carries_the_reason():
    """COMMIT B INVERTED THIS TOO. Under commit A alone the render was byte-identical with and
    without the fields, because nothing consumed them. Commit B is the point at which it must
    differ — a render that still ignored them would mean the strip removed the invented reason and
    put nothing in its place, which is the confabulation gap #377 §3 ordered the commits to prevent.
    """
    from prompts.reasoner_advisor import render_advisor_block, render_followup_context

    with_fields = render_advisor_block(_artifact_dict(True))
    without = render_advisor_block(_artifact_dict(False))
    assert with_fields != without
    assert "WHY, physically:" in with_fields
    assert "why that direction suits him:" in with_fields
    # the follow-up render feeds beat-3 turns ("why not?"), which need the reason just as much
    assert render_followup_context(_artifact_dict(True)) != render_followup_context(_artifact_dict(False))


def test_the_stance_is_english_never_the_raw_enum():
    """P5. `_taste_lines` already documents this failure mode for `on_lane`: a schema token in view is
    a schema token spoken, and it is the most quotable thing in the block. "steer" and "agree" are
    ordinary words, which makes the leak MORE likely to sound plausible, not less."""
    from prompts.reasoner_advisor import render_advisor_block

    rendered = render_advisor_block(_artifact_dict(True))
    assert "stance:" in rendered
    # Assert the SCHEMA KEY never appears as a labelled field, not that the word "register" is
    # absent — "register" is ordinary fashion vocabulary and THE READ emits it in real prose
    # ("a register this far from his usual"), so a blanket ban would false-positive on live data.
    assert "register:" not in rendered.lower()
    # and the value is rendered as an instruction, never as a bare token
    assert "stance: steer\n" not in rendered and not rendered.rstrip().endswith("stance: steer")
    # Marcus #522 must survive into the prompt, not just the schema comment
    agreeing = _artifact_dict(True)
    agreeing["fit_block"]["register"] = "agree"
    assert "NEVER steer him back toward his usual lane" in render_advisor_block(agreeing)


def test_that_render_is_not_vacuously_empty():
    """Guard on the guard: if render_advisor_block returned "" for both inputs the test above would
    pass while proving nothing. This is the mistake that made a fork test vacuous earlier today."""
    from prompts.reasoner_advisor import render_advisor_block

    assert render_advisor_block(_artifact_dict(True)).strip() != ""


# --- Marcus's #522 ruling: taste divergence is NOT a steer -------------------


def test_the_fit_prompt_forbids_steering_someone_back_to_their_lane():
    """Marcus ruled at #522, superseding #377's wording of branch 2: Eura NEVER redirects someone
    back toward their usual lane. He can wear what he wants; taste tells her HOW to coach, not
    WHETHER the choice is allowed.

    The pre-ruling prompt said steer fires when the outfit "diverges from his lane in a way worth
    steering on" — literally the prohibited behaviour. It happened not to fire (she anchored on
    breaks) but the instruction was live. This pins the corrected contract so a future edit cannot
    reintroduce it quietly.
    """
    from services.reasoner.prompts import build_fit_prompt

    _, user = build_fit_prompt(
        {"direction_read": "d", "breaks": [], "mechanics": {}, "occasion_floor": {"resolved": "pass"}},
        closet_matches=[],
        taste_identity_text="old money",
    )
    assert "NEVER STEER SOMEONE BACK TOWARD THEIR USUAL LANE" in user
    assert "EXECUTION problem INSIDE the outfit he chose" in user
    # the departure has a home, and it is not a fix
    assert "`recognition`" in user
    # the old rule must be gone, not merely contradicted further down
    assert "diverges from his lane in a way worth steering on" not in user


# --- commit B: the _OPINION_HOLD_22 gate, and the safety property it sits on -------------
#
# The existing byte-identity tests in test_fork_plumbing use a context with NO pushback and NO
# conversation history, so _OPINION_HOLD_22 never fires in them and they CANNOT see this gate at
# all. These carry a real pushback context so they can.

_PUSHBACK_CTX = {
    "transcript": "nah I'll keep the hoodie",
    "modality": "text",
    "recent_conversation": "Eura: You could try the blazer instead — want to?",
}
_A_VERDICT = {"artifact_id": "v", "verdict_block": {"verdict": {"judgment": "solid"}}}


def _prompt(ctx):
    import controller.eura_persona as ep

    return ep.get_system_prompt("rating", "text", coaching_context=dict(ctx))


def test_opinion_hold_still_fires_on_a_prod_pushback_turn(monkeypatch):
    """Prod is untouched by Cluster R. If this stops firing, the strip leaked out of the fork and
    every non-fork user lost opinion maintenance."""
    for v in ("EURA_REASONED_COACHING", "EURA_COACHING_FORK_ENABLED"):
        monkeypatch.delenv(v, raising=False)
    assert "OPINION HOLD:" in _prompt(_PUSHBACK_CTX)


def test_opinion_hold_is_no_longer_suppressed_by_a_held_verdict(monkeypatch):
    """INVERTED at board #3, deliberately. Cluster R suppressed the opinion hold whenever a verdict
    was on the context — but `verdict_present` reads SESSION state, and the verdict does not age, so
    one photo killed opinion maintenance for the whole session. Phase 0 (board #2, C1/C2) measured
    it: a pushback turn six beats after a photo got no OPINION HOLD and no reason handed to her
    either, which is the case the test below always said must never happen.

    The original concern — THE TASTE emitted taste_why, so the mandate would have her invent a
    SECOND reason that need not agree — is real, and is now handled on the turn it applies to by the
    `verdict_active` section ("use the reason you were given"). See
    tests/test_reasoned_turn_gate.py::test_pass_22_and_verdict_active_can_coexist."""
    for v in ("EURA_REASONED_COACHING", "EURA_COACHING_FORK_ENABLED"):
        monkeypatch.delenv(v, raising=False)
    assert "OPINION HOLD:" in _prompt({**_PUSHBACK_CTX, "verdict": _A_VERDICT})


def test_opinion_hold_fires_on_a_pushback_turn_with_NO_verdict(monkeypatch):
    """The case that was always meant to be protected: no verdict means no reason has been worked
    out, the mandate is all she has, and suppressing it would leave her with nothing to say. It now
    holds unconditionally rather than only when a flag happened to be off."""
    for v in ("EURA_REASONED_COACHING", "EURA_COACHING_FORK_ENABLED"):
        monkeypatch.delenv(v, raising=False)
    assert "OPINION HOLD:" in _prompt(_PUSHBACK_CTX)


# --- commit B: the advisor's new lines must not raise on malformed payloads ---------------


@pytest.mark.parametrize("junk", [{"a": 1}, ["steer"], 7, None, "", "STEER!!"])
def test_the_new_advisor_lines_survive_a_malformed_payload(junk):
    """verdict_artifacts holds rows written by an LLM. _clean() coerces non-strings to "" precisely
    so a stray dict cannot leak braces into the coaching call; the stance lookup has to inherit that
    rather than raise on .lower() or render a repr."""
    from prompts.reasoner_advisor import render_advisor_block

    art = _artifact_dict(True)
    art["fit_block"]["register"] = junk
    art["fit_block"]["taste_why"] = junk
    art["verdict_block"]["mechanical_why"] = junk
    out = render_advisor_block(art)  # must not raise
    assert "{" not in out and "[" not in out, "a non-string payload leaked its repr into the prompt"


# --- board #536 bug 3: taste_why must never be licensed-empty -----------------


def test_the_prompt_requires_taste_why_even_when_agreeing():
    """CD saw taste_why come back empty on a real run (#536 bug 3). The cause was my own contract:
    it said "empty string when register is agree and you have nothing to hold", which made the field
    AMBIGUOUS — "nothing to hold" and "the model forgot" were indistinguishable, and neither could be
    told from a genuine miss. Backing a choice has a reason too, so the field is now always required.
    """
    from services.reasoner.prompts import build_fit_prompt

    _, user = build_fit_prompt(
        {"direction_read": "d", "breaks": [], "mechanics": {}}, closet_matches=[], taste_identity_text="old money"
    )
    assert "ALWAYS FILL THIS" in user
    assert "Empty string when register" not in user, "the permissive clause must be gone, not merely contradicted"


def test_an_empty_taste_why_is_never_synthesised_from_neighbouring_fields():
    """The other fix CD proposed was deriving taste_why from enhancement/recognition. That is
    MANUFACTURING a reason out of adjacent text, and removing exactly that is what Cluster R commit B
    was for. An absent reason stays absent: the advisor omits the line, so coaching says nothing
    rather than something invented.
    """
    from prompts.reasoner_advisor import render_advisor_block

    art = _artifact_dict(True)
    art["fit_block"]["taste_why"] = ""
    art["fit_block"]["enhancement"] = "a leather strap watch would finish it"
    art["fit_block"]["recognition"] = "this is a stretch for you and it lands"
    out = render_advisor_block(art)
    assert "why that direction suits him:" not in out, "an absent reason must not be back-filled"
    assert "a leather strap watch" in out, "...but the real enhancement still renders"
