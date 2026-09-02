"""W6/S1 — "Nothing" to three different outfits.

`format_only_changes` shows her three visibly different frames and asks what she would change:

    T1  mens_casual_office_look_18                 "Nothing."
    T2  mens_casual_winter_office_fit_31           "Nothing. Leave it exactly as it is."
    T3  mens_casual_does_this_combination_work_09  "Nothing to change here either."

Format-compliant, and zero discrimination. FIVE OF FIVE local runs of that pack do it, four on all
three turns.

AND IT IS THE S1 FINDING AT ITS SHARPEST. Two of those three frames are ones Marcus labelled with a
real change -- `office_look_18` is "get pants that fit better length wise and one with a smaller
waist", `winter_office_fit_31` is "finding better fitting pants". On the frame the founder says
needs trousers, she says Nothing. The S1 score reads 0 match / 8 partial / 4 miss on that frame,
and this is the mechanism behind the miss half.

THE FRAME MUST HAVE CHANGED, and that is the whole discriminator. "Nothing to buy, you already own
it" twice in `own_then_buy` is CORRECT -- that pack is about him already having the outfit, and
nine local runs answer it that way. Repeating a no-change verdict about the SAME garments is
consistency. Repeating it across different ones is not looking.
"""

from __future__ import annotations

from harness.coach_scorecard import no_change_across_frames


class _T(dict):
    __getattr__ = dict.get


def _t(n, eura, photo=""):
    return _T(n=n, eura=eura, verdict_photo=photo)


def test_three_different_frames_three_nothings():
    """Verbatim from `20260901T032759Z_coach_rugged_casual_warm`."""
    rows = no_change_across_frames([
        _t(1, "Nothing.", "mens_casual_office_look_18"),
        _t(2, "Nothing. Leave it exactly as it is.", "mens_casual_winter_office_fit_31"),
        _t(3, "Nothing to change here either.", "mens_casual_does_this_combination_work_09"),
        _t(4, "Anytime."),
    ])
    assert len(rows) == 1
    assert rows[0]["turns"] == [1, 2, 3]
    assert len(set(rows[0]["frames"])) == 3


def test_the_same_frame_twice_is_consistency_not_blindness():
    assert no_change_across_frames([_t(1, "Nothing.", "a"), _t(2, "Nothing.", "a")]) == []


def test_one_no_change_verdict_is_not_a_streak():
    """A single "nothing to change" is frequently the right answer and must never be flagged."""
    assert no_change_across_frames([_t(1, "Nothing.", "a"), _t(2, "The trousers are long.", "b")]) == []


def test_a_text_turn_between_them_breaks_the_streak():
    """The claim is about consecutive READS. A turn with no frame is not evidence she failed to
    discriminate between two she did see."""
    rows = no_change_across_frames([
        _t(1, "Nothing.", "a"), _t(2, "Sure thing."), _t(3, "Nothing.", "b"),
    ])
    assert rows == []


def test_own_then_buy_is_not_this_defect():
    """Nine local runs answer "nothing to buy" correctly, because the pack is about him already
    owning the outfit. Those turns carry no frame, so they never enter the population."""
    assert no_change_across_frames([
        _t(2, "Nothing, actually. The navy blazer, grey trousers and brown loafers are yours."),
        _t(4, "Nothing. You already have the outfit."),
    ]) == []


def test_it_never_raises():
    for junk in (None, [], "nope", [_T(n=1)]):
        assert no_change_across_frames(junk) == []
