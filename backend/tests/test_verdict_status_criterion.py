"""THE STATUS CRITERION — the definition that decides a user-visible verdict (board #639 -> #644).

Pure, no LLM/DB/network. These are prompt-shape assertions.

WHY THIS FILE EXISTS. `working|minor|broken` shipped for months as a bare enum with no definition
anywhere in either prompt half, and the label rode on a verb: across 20 captured breaks, "softening"
came back minor 10 of 10 and "weakening" major 1 of 1. Break severity is the ONLY lever that can
demote a `yes` on an occasion-appropriate outfit, so an undefined word was deciding what the user
hears — the same photo, occasion and profile returned yes twice and almost once.

The three things pinned here are the three that would each silently undo that fix:

  1. BOTH ARMS MUST GET IT. negative_control.py WRAPS the shipping user prompt but SWAPS the system
     prompt. Move the criterion into VERDICT_SYSTEM — which is the better cache citizen, so someone
     eventually will — and the null-taste control keeps the undefined enum. Every taste-vs-no-taste
     comparison on breaks then becomes a comparison of two different instruments, and nothing about
     the output looks wrong.
  2. IT MUST NOT SIT INSIDE THE JSON TEMPLATE. Prose spliced between two field lines invites the
     model to emit the prose as a field.
  3. THE ABSENT-MECHANIC CLAUSE MUST SURVIVE. #644 folded pattern 8b in here: layering was grading
     `working` on outfits with no layers, which conflates present-and-correct with absent and
     inflates every "19 of 20 mechanics are working" statistic drawn from this schema.
"""

from __future__ import annotations

import re

from services.reasoner.negative_control import _inject_taste_into_verdict_prompt
from services.reasoner.prompts import VERDICT_SYSTEM, build_verdict_prompt
from services.reasoner.schema import RawRef, SubjectBlock


def _subject(occasion: str = "a gallery opening", utterance: str = "how does this look"):
    return SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion=occasion,
        utterance=utterance,
        raw_ref=RawRef(),
    )


def _user() -> str:
    _system, user = build_verdict_prompt(_subject(), None, "")
    return user


def test_all_three_status_values_are_defined():
    """The defect was that none of them were. A partial definition is the same defect."""
    user = _user()
    assert "HOW TO SET `status`" in user
    for word in ('"working"', '"minor"', '"broken"'):
        assert f"  {word}" in user, f"{word} has no definition line"


def test_broken_is_physical_and_intent_plays_no_part():
    """#647 killed the intent-anchored version: over 40 runs it graded the defect-carrying mechanic
    `working` 75% of the time because direction_read ("deliberately dramatic proportions") ABSORBED
    the defect. Severity is now a fact about fabric, and the closing guard bans the reasoning that
    produced that failure."""
    user = _user()
    assert "A PHYSICAL GARMENT FAILURE" in user
    assert "not a question of whether it was deliberate" in user
    assert "IF YOU FIND YOURSELF WEIGHING WHETHER IT WAS DELIBERATE, IT IS NOT BROKEN" in user
    # The anchor that failed must be GONE from the severity path, not merely de-emphasised.
    assert "direction_read you just wrote" not in user
    assert "STOP READING as that direction" not in user


def test_broken_descriptors_are_observable_in_a_still_frame():
    """#654: "dragging as he moves" asks the model to infer motion from a photograph, and inference
    is exactly where the last criterion went wrong. Every descriptor must be visible in the frame."""
    user = _user()
    assert "folded under the heel" in user
    assert "bunched behind the foot" in user
    assert "dragging as he moves" not in user


def test_deliberate_volume_is_named_as_a_non_failure():
    """THE OVER-CALL GUARD, and it is Marcus's own ruling on kango_fit rather than a concept invented
    to fill the gap: hems at ground level on a deliberate wide leg are drape. The first draft said
    "fabric reaching the ground" and would have graded that photo broken."""
    user = _user()
    assert "FABRIC THAT MERELY REACHES THE FLOOR IS DRAPE, NOT DAMAGE" in user
    for phrase in ("Wide is not broken", "Oversized is not broken", "A dropped shoulder is not broken"):
        assert phrase in user, f"missing non-failure: {phrase}"


def test_dropped_shoulder_is_not_reworded_into_a_narrow_failure():
    """#654 ruled it stays out ENTIRELY. The narrow version — a seam below the shoulder on a garment
    otherwise cut close — requires judging whether the cut was intended, which the closing guard bans."""
    user = _user()
    assert "shoulder seam" not in user.lower() or "A dropped shoulder is not broken" in user
    assert "inches down the arm" not in user


def test_the_closed_list_is_closed():
    """ "ONLY these count" rather than "such as". An open list is a concept wearing a list's clothing
    and gets reasoned around the way #644's did."""
    user = _user()
    assert "ONLY these count" in user


def test_absent_mechanic_is_not_graded_working():
    """Pattern 8b, folded in at #644: absent and correct are not the same answer."""
    user = _user()
    assert "not present in the outfit at all" in user
    assert "absent and correct are not the same answer" in user


def test_severity_follows_status_rather_than_being_chosen():
    """#642 ruled the derivation is cleanup, not the fix — but it still has to be stated, or the two
    scales can drift apart. They agreed 41 of 42 times BY COINCIDENCE, not by instruction."""
    user = _user()
    assert "severity is NOT a free choice" in user
    assert "FOLLOWS the status of the mechanic" in user


def test_criterion_reaches_the_null_taste_control_arm_too():
    """THE ONE THAT MATTERS MOST. The control wraps the user prompt and swaps the system prompt, so a
    criterion in VERDICT_SYSTEM would reach the shipping arm only and leave the control on the
    undefined enum — silently making the two arms incomparable on exactly the field under study."""
    _sys, injected_user = _inject_taste_into_verdict_prompt(_subject(), {}, "some taste identity", "")
    assert "HOW TO SET `status`" in injected_user, "the null-taste control lost the status criterion"
    assert "A PHYSICAL GARMENT FAILURE" in injected_user


def test_criterion_is_not_spliced_into_the_json_template():
    """It must sit AFTER the closing brace. Prose between two field lines reads as a field."""
    user = _user()
    assert user.index("HOW TO SET `status`") > user.rindex('"verdict": {"judgment": str}')
    # The mechanics block itself stays four contiguous field lines.
    block = user[user.index('"mechanics": {') : user.index('"occasion_read"')]
    assert "HOW TO SET" not in block
    assert block.count('"status": "working|minor|broken"') == 4


def test_system_prompt_still_carries_no_severity_vocabulary():
    """Guards the placement decision from the other direction: if a future change starts defining
    these words in the system half as well, the two definitions can drift and the control arm gets
    one of them. One definition, one place.

    WHOLE WORDS ONLY. The substring form of this test passed on the branch and failed the moment it
    met main: hard rule 10 says trouser length "was the MAJORITY of every fix emitted", and
    "majority" contains "major". A vocabulary guard that fires on a word it is not guarding is a
    guard nobody keeps."""
    for word in ("minor", "major", "severity"):
        assert not re.search(rf"\b{word}\b", VERDICT_SYSTEM, re.IGNORECASE), f"{word!r} leaked into VERDICT_SYSTEM"
