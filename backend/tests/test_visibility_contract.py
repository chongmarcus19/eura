"""P1 — the visibility contract, at the prompt layer. Pure: no LLM, no DB.

WHAT THIS PINS AND WHY IT IS NOT TRIVIAL. The rule itself is prose in a system prompt, so no test
can prove the model obeys it — that is what the fixture run measures. What a test CAN prove is that
the prose is actually in the prompt that ships, that the flag genuinely removes it, and that the
prompt version moves with it.

That last one is the part worth guarding. A flag-gated prompt whose VERSION does not move is worse
than an ungated one: every persisted artifact and R2's drift guard would stamp `obsroom-3` on two
materially different prompts, and the next person comparing runs would be comparing two things
called the same name. This repo has been bitten by exactly that shape before — see the
_prompt_version docstring in persistence.py, where a version string composed from config rather than
read off the run "stamped perc-1 on every row while obsroom-1 was what actually ran".
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

_ROOM_MARKER = "YOU MAY NOT PRESCRIBE FOR WHAT YOU CANNOT SEE"
_READ_MARKER = "IF THE FRAME DOES NOT SHOW IT, IT IS NOT A BREAK"


def _reload(monkeypatch, enabled: bool):
    """Re-import config and prompts with the flag set. Both are module-level constants, so the
    env var only takes effect on a fresh import."""
    monkeypatch.setenv("EURA_VISIBILITY_CONTRACT", "1" if enabled else "0")
    import services.reasoner.config as config

    config = importlib.reload(config)
    import services.reasoner.prompts as prompts

    return config, importlib.reload(prompts)


def test_the_rule_ships_in_both_prompts_when_enabled(monkeypatch):
    config, prompts = _reload(monkeypatch, True)
    assert config.EURA_VISIBILITY_CONTRACT
    assert _ROOM_MARKER in prompts.OBSERVATION_ROOM_SYSTEM
    assert _READ_MARKER in prompts.VERDICT_SYSTEM


def test_the_flag_actually_removes_it(monkeypatch):
    """A flag that does not revert is documentation, not a flag."""
    config, prompts = _reload(monkeypatch, False)
    assert not config.EURA_VISIBILITY_CONTRACT
    assert _ROOM_MARKER not in prompts.OBSERVATION_ROOM_SYSTEM
    assert _READ_MARKER not in prompts.VERDICT_SYSTEM


def test_the_prompt_version_moves_with_the_flag(monkeypatch):
    """Two materially different prompts must never both stamp `obsroom-3`. R2's drift guard and
    every persisted artifact key on this string."""
    # VALUES, not the module. importlib.reload mutates in place and hands back the SAME object, so
    # holding a reference to it and comparing "before" to "after" compares the module to itself.
    cfg, _ = _reload(monkeypatch, True)
    on = (cfg.OBSERVATION_ROOM_PROMPT_VERSION, cfg.VERDICT_PROMPT_VERSION)
    cfg, _ = _reload(monkeypatch, False)
    off = (cfg.OBSERVATION_ROOM_PROMPT_VERSION, cfg.VERDICT_PROMPT_VERSION)

    # CONTAINS, not endswith: version strings COMPOSE as items land ("verdict-7+vis+blind"), so an
    # endswith assertion silently becomes an assertion about which item shipped last.
    assert all("+vis" in v for v in on)
    assert not any("+vis" in v for v in off)
    assert on != off


def test_the_room_rule_forbids_a_bridge_rather_than_forbidding_the_read(monkeypatch):
    """The rule must narrow what may be ASSERTED about an unseen region without making the stage go
    quiet about everything else — the failure mode the codebase's own rule 11 warns about for the
    over-call rules ("a test to apply, not a reason to go quiet")."""
    _, prompts = _reload(monkeypatch, True)
    rule = prompts.OBSERVATION_ROOM_SYSTEM
    assert "leave bridge EMPTY" in rule
    assert "NOT A REASON TO GO QUIET" in rule


def test_an_unseen_region_must_not_claim_the_occasion_is_ambiguous(monkeypatch):
    """THE INTERACTION THAT COST THREE GROUND-TRUTH ROWS. P1's first draft told THE ROOM to set
    needs_clarification when it could not see a region. Then V2 shipped and made that flag suppress
    the verdict entirely — so every cropped photo became a probe. Measured: 18 of 40 cells returned
    `probe`, and 8 of those had hinges_on "footwear choice" or "top visibility" rather than a room.

    Photo 4 H4 is the case the founders actually ruled on, and their call was `yes` PLUS a question
    about the shoes — not "I cannot tell you anything yet". needs_clarification means the OCCASION
    is ambiguous; an unseen region is a different fact and must not borrow the flag."""
    _, prompts = _reload(monkeypatch, True)
    rule = prompts.OBSERVATION_ROOM_SYSTEM
    assert "DO NOT SET needs_clarification FOR THIS" in rule
    assert "the OCCASION is ambiguous" in rule


def test_standalone_perception_prompt_is_untouched(monkeypatch):
    """OBSERVATION's own rules are shared between the merged and standalone prompts and are asserted
    byte-identical by test_observation_room_merge. P1 adds a rule to the ROOM half only, so the
    perception rule list must not move."""
    _, prompts = _reload(monkeypatch, True)
    assert _ROOM_MARKER not in prompts.PERCEPTION_SYSTEM
    assert _ROOM_MARKER not in prompts.PERCEPTION_RULES


# --------------------------------------------------------------------------- #
# The join filter — P1's second half, enforced in code rather than asked for    #
# --------------------------------------------------------------------------- #


def _blocks(occluded, full_body, break_ids):
    """Minimal but REAL blocks. VerdictBlock has eight required fields; constructing it properly
    rather than with a stub means the filter is tested against the shape the pipeline actually
    hands it."""
    from services.reasoner.schema import (
        Break,
        Framing,
        MechanicNote,
        Mechanics,
        OccasionFloor,
        PerceptionBlock,
        VerdictBlock,
        VerdictInner,
    )

    note = MechanicNote(assessment="a", status="working")
    perception = PerceptionBlock(garments=[], palette=[], framing=Framing("high", list(occluded), full_body))
    verdict = VerdictBlock(
        direction_read="d",
        aesthetic=[],
        intent="i",
        whats_carrying_it="w",
        mechanics=Mechanics(note, note, note, note),
        occasion_read="o",
        occasion_floor=OccasionFloor(),
        verdict=VerdictInner(judgment="j"),
        breaks=[Break(id=b, mechanic="fit", what=f"the {b.replace('-', ' ')}", severity="minor") for b in break_ids],
    )
    return perception, verdict


def test_a_break_about_an_occluded_region_is_dropped():
    """Photo 4: OBSERVATION marks footwear occluded. A break about the shoes asserts something
    nobody could see, and every stage below treats it as fact."""
    from services.reasoner.pipeline import drop_unseen_breaks

    perception, verdict = _blocks(["footwear"], True, ["scuffed-shoe-finish", "shirt-excess-volume"])
    kept = [b.id for b in drop_unseen_breaks(verdict, perception).breaks]
    assert kept == ["shirt-excess-volume"]


def test_a_hem_break_below_a_cropped_frame_is_dropped():
    """The measured failure. THE READ emitted trouser-hem-pooling on a frame that stops at mid-calf
    in roughly half of four uncached repetitions — it is guessing at its own field of view, and no
    prompt rule fixes that. The trousers ARE visible; the place they end is not."""
    from services.reasoner.pipeline import drop_unseen_breaks

    perception, verdict = _blocks([], False, ["trouser-hem-pooling", "jacket-sleeves-long"])
    kept = [b.id for b in drop_unseen_breaks(verdict, perception).breaks]
    assert kept == ["jacket-sleeves-long"]


def test_a_full_frame_keeps_everything():
    """The filter must not become a general break suppressor — that is the failure mode rule 11
    warns about for the over-call rules."""
    from services.reasoner.pipeline import drop_unseen_breaks

    perception, verdict = _blocks([], True, ["trouser-hem-pooling", "scuffed-shoe-finish"])
    kept = [b.id for b in drop_unseen_breaks(verdict, perception).breaks]
    assert kept == ["trouser-hem-pooling", "scuffed-shoe-finish"]


def test_garment_reads_are_untouched_only_breaks_are_dropped():
    """A break ASSERTS something is wrong. The descriptive read is not an assertion about a defect
    and must survive, or the contract quietly costs the stage its whole output."""
    from services.reasoner.pipeline import drop_unseen_breaks

    perception, verdict = _blocks(["footwear"], False, ["scuffed-shoe-finish"])
    out = drop_unseen_breaks(verdict, perception)
    assert out.breaks == []
    assert out.verdict.judgment == "j"


def test_missing_framing_is_a_no_op_not_a_crash():
    """A cell whose OBSERVATION lost its framing block must not lose its breaks as a side effect."""
    from services.reasoner.pipeline import drop_unseen_breaks

    perception, verdict = _blocks(["footwear"], False, ["scuffed-shoe-finish"])
    perception.framing = None
    assert len(drop_unseen_breaks(verdict, perception).breaks) == 1


# --------------------------------------------------------------------------- #
# T3 / T4 — two fields whose GATES were the defect, not their wording           #
# --------------------------------------------------------------------------- #


def _fit(monkeypatch, rec: bool, elev: bool):
    monkeypatch.setenv("EURA_RECOGNITION_ALWAYS", "1" if rec else "0")
    monkeypatch.setenv("EURA_ELEVATION_ALWAYS", "1" if elev else "0")
    import services.reasoner.config as config

    config = importlib.reload(config)
    import services.reasoner.prompts as prompts

    return config, importlib.reload(prompts)


def test_t3_recognition_is_non_nullable_when_enabled(monkeypatch):
    """`recognition` was null on exactly the on_lane cells — schema-correct, and wrong by product.
    At the moment she could say "this is completely you", she said nothing."""
    _, prompts = _fit(monkeypatch, True, True)
    assert "ALWAYS WRITE THIS" in prompts._RECOGNITION_FIELD
    assert '"recognition": str,' in prompts._RECOGNITION_FIELD


def test_t4_elevation_may_ride_alongside_a_fix_when_enabled(monkeypatch):
    """`enhancement` fired ONLY when breaks was empty, and breaks are almost never empty — so the
    field was structurally dead and elevation measured 0.0 across all 40 audit cells."""
    _, prompts = _fit(monkeypatch, True, True)
    assert "MAY accompany a fix" in prompts._ENHANCEMENT_FIELD
    assert "ONLY when breaks == []" not in prompts._ENHANCEMENT_FIELD


def test_both_flags_revert_independently(monkeypatch):
    """Two items, two flags. If one has to come out, the other must not come with it."""
    _, prompts = _fit(monkeypatch, False, True)
    assert "ALWAYS WRITE THIS" not in prompts._RECOGNITION_FIELD
    assert "MAY accompany a fix" in prompts._ENHANCEMENT_FIELD

    _, prompts = _fit(monkeypatch, True, False)
    assert "ALWAYS WRITE THIS" in prompts._RECOGNITION_FIELD
    assert "ONLY when breaks == []" in prompts._ENHANCEMENT_FIELD


def test_the_fit_version_records_which_gates_are_open(monkeypatch):
    """A run scored against fit-6 and a run scored against fit-6+rec+elev are different experiments
    and must not share a version string."""
    seen = set()
    for rec in (True, False):
        for elev in (True, False):
            cfg, _ = _fit(monkeypatch, rec, elev)
            seen.add(cfg.FIT_PROMPT_VERSION)
    assert len(seen) == 4, seen


# --------------------------------------------------------------------------- #
# P4 / V3 — they ship together because P4 removes the signal V3 supplies        #
# --------------------------------------------------------------------------- #


def _read_prompt(monkeypatch, blind: bool):
    monkeypatch.setenv("EURA_READ_OCCASION_BLIND", "1" if blind else "0")
    import services.reasoner.config as config

    importlib.reload(config)
    import services.reasoner.prompts as prompts

    prompts = importlib.reload(prompts)
    from services.reasoner.schema import RawRef, SubjectBlock

    subject = SubjectBlock(
        subject_type="worn_outfit", provenance="camera", occasion="a funeral service", raw_ref=RawRef()
    )
    return prompts, prompts.build_verdict_prompt(subject, None, "")[1]


def test_p4_the_read_never_learns_the_occasion(monkeypatch):
    """Break sets moved with the scenario on 7 of 10 photos — the stage that is supposed to be the
    objective garment read was grading against the room. The occasion reached it through exactly one
    door: _occasion_floor_instruction."""
    _, user = _read_prompt(monkeypatch, True)
    assert "funeral" not in user
    assert "occasion_floor" not in user


def test_p4_reverts(monkeypatch):
    _, user = _read_prompt(monkeypatch, False)
    assert "funeral" in user
    assert "occasion_floor" in user


def test_v3_the_room_floor_overrides_the_reads_own(monkeypatch):
    """THE READ's occasion_floor was the ONLY floor THE TASTE could see, and it drives the `direct`
    register. Deleting it without feeding the ROOM's floor in its place would take `direct` with it —
    which is why these two ship in one commit."""
    prompts, _ = _read_prompt(monkeypatch, True)
    vb = {
        "direction_read": "d",
        "aesthetic": [],
        "intent": "i",
        "whats_carrying_it": "w",
        "occasion_read": "o",
        "occasion_floor": {"resolved": "pass"},
        "breaks": [],
    }
    assert "pass" in prompts._fit_verdict_digest(vb)
    assert "fail" in prompts._fit_verdict_digest(vb, "fail")


def test_v3_falls_back_to_the_reads_floor_when_p4_is_off(monkeypatch):
    """Both halves must revert together, or turning the flag off leaves TASTE with no floor at all."""
    prompts, _ = _read_prompt(monkeypatch, False)
    vb = {
        "direction_read": "d",
        "aesthetic": [],
        "intent": "i",
        "whats_carrying_it": "w",
        "occasion_read": "o",
        "occasion_floor": {"resolved": "fail"},
        "breaks": [],
    }
    assert "fail" in prompts._fit_verdict_digest(vb)


def test_p4_the_read_prompt_is_identical_across_scenarios(monkeypatch):
    """THE MEASURED FAILURE OF ATTEMPT 1. Removing the floor instruction moved read_occasion_leak
    from 7/10 to 8/10 — on a metric M3 put at sd 0, so that was real, not a draw. The occasion had a
    second door: the utterance. "four rounds, meeting the hiring manager" and "I do not want to
    change at the airport" are the same photo and two different rooms, and the two prompts differed
    by exactly that line.

    THE READ has no legitimate use for it once it is both taste-blind and occasion-blind:
    preferences belong to THE TASTE, the room to THE ROOM, and which body to read on a two-person
    frame arrives separately as subject_constraint."""
    monkeypatch.setenv("EURA_READ_OCCASION_BLIND", "1")
    import services.reasoner.config as config

    importlib.reload(config)
    import services.reasoner.prompts as prompts

    prompts = importlib.reload(prompts)
    from services.reasoner.schema import RawRef, SubjectBlock

    def mk(occasion, said):
        return SubjectBlock(
            subject_type="worn_outfit", provenance="camera", occasion=occasion, utterance=said, raw_ref=RawRef()
        )

    a = prompts.build_verdict_prompt(mk("an interview", "four rounds with the hiring manager"), None, "")[1]
    b = prompts.build_verdict_prompt(mk("a flight", "I do not want to change at the airport"), None, "")[1]
    assert a == b, "the READ prompt still varies with the scenario — the leak has another door"


def test_the_filter_reaches_the_dict_the_taste_actually_reads():
    """run_c hands phases.run_fit(ab.verdict_d, ...) — the RAW dict, never the mapped block. So
    filtering only the mapped copy dropped the break from the verdict and left THE TASTE writing a
    fix for a break that no longer existed: the same defect one stage further down, and harder to
    see because the break it came from is gone."""
    from services.reasoner import pipeline

    perception, verdict = _blocks(["footwear"], False, ["scuffed-shoe-finish", "shirt-excess-volume"])
    verdict_d = {"breaks": [{"id": "scuffed-shoe-finish"}, {"id": "shirt-excess-volume"}]}

    kept = pipeline.drop_unseen_breaks(verdict, perception)
    surviving = {b.id for b in kept.breaks}
    verdict_d["breaks"] = [b for b in verdict_d["breaks"] if b.get("id") in surviving]

    assert surviving == {"shirt-excess-volume"}
    assert [b["id"] for b in verdict_d["breaks"]] == ["shirt-excess-volume"]


# --------------------------------------------------------------------------- #
# The ROOM half, enforced at the join — because the prompt rule did not hold     #
# --------------------------------------------------------------------------- #


def _situation(**over):
    from services.reasoner.schema import SituationBlock

    base = dict(
        occasion_fit="borderline",
        what_clashes="Missing dress shoes.",
        bridge="ensure dress shoes are worn",
        needs_clarification=True,
        hinges_on="footwear choice",
        clarifying_question="what shoes?",
        context_used="",
    )
    base.update(over)
    return SituationBlock(**base)


def _perception(occluded=("footwear",), full_body=False):
    from services.reasoner.schema import Framing, PerceptionBlock

    return PerceptionBlock(garments=[], palette=[], framing=Framing("high", list(occluded), full_body))


def test_a_bridge_about_an_unseen_region_is_cleared():
    """The prompt rule said leave bridge EMPTY. The fixture came back with "ensure dress shoes are
    worn" on the very photo whose footwear is occluded — the original defect, verbatim, twice."""
    from services.reasoner.pipeline import sanitise_unseen_situation

    out = sanitise_unseen_situation(_situation(), _perception())
    assert out.bridge == ""
    assert "cannot see" in out.what_clashes


def test_a_body_part_is_not_an_ambiguous_occasion():
    """needs_clarification suppresses the verdict under V2. Telling the prompt not to set it for a
    region moved probe_calls from 18 to 14 and stopped there."""
    from services.reasoner.pipeline import sanitise_unseen_situation

    assert sanitise_unseen_situation(_situation(), _perception()).needs_clarification is False


def test_a_genuinely_ambiguous_ROOM_still_defers():
    """The repair must not cost V2 the case it exists for — "where he's going" and "venue
    formality" were 10 of the 14 remaining probes and every one of them is correct."""
    from services.reasoner.pipeline import sanitise_unseen_situation

    room = _situation(hinges_on="venue formality", bridge="", what_clashes="")
    assert sanitise_unseen_situation(room, _perception()).needs_clarification is True


def test_a_full_frame_is_untouched():
    from services.reasoner.pipeline import sanitise_unseen_situation

    room = _situation()
    out = sanitise_unseen_situation(room, _perception(occluded=(), full_body=True))
    assert out.bridge == "ensure dress shoes are worn"
    assert out.needs_clarification is True


def test_a_bridge_about_a_VISIBLE_region_survives():
    """Clearing every bridge on a cropped photo would make the contract a mute button."""
    from services.reasoner.pipeline import sanitise_unseen_situation

    room = _situation(bridge="swap the tee for a collared shirt", what_clashes="too casual")
    out = sanitise_unseen_situation(room, _perception())
    assert out.bridge == "swap the tee for a collared shirt"
