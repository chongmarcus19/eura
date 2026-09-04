"""CD5 / board #197 item 5 — the wedding branch must not inherit the dinner's blazer.

#197: "The dinner and wedding branches are not kept separate. The user says the navy blazer works
for that in the dinner context and Eura binds it to the wedding."

MOST OF THIS ALREADY EXISTED, which is why the fix is three lines and not a subsystem.
`ItemState.occasion` has been stamped on every acceptance since A6. `recap_items(states,
occasion)` has been the scoped reader since A7, and its own docstring says why it takes the
argument: "so a two-occasion session doesn't read the wedding blazer back as part of the dinner".
The `occasions` registry tracks UNRESOLVED / PROPOSED / LOCKED per occasion.

THE GAP WAS ONE ARGUMENT. The summary the PROMPT reads called `state_summary(states)` with no
occasion, so every branch saw one flat list of accepted garments.

AND THE SECOND GUARD, found by the Step 0 diagnosis. `suppress_repeat_question` DID cut the
repeated dress-code ask on `closing_i_multi_occasion` T4 and T5 — the stage fired, `patterns_fired`
recorded it — and `preserve_meaning` put it straight back, first for `brand` ("What") and then for
`closing_question`. The precedent for the second is already in the file:
`suppress_redundant_scoped_question` passes `allow_loss=("closing_question", "brand")` for exactly
this, and `preserve_meaning`'s docstring names it as the reason `allow_loss` exists.
"""

from __future__ import annotations

from controller import item_state as I
from prompts.eura_coaching_system import _format_item_state_for_prompt

DINNER = "a client dinner on thursday"
WEDDING = "a wedding next month"


def _session():
    """The real utterances from the `multi_occasion` pack, T3 and T4."""
    states: dict = {}
    I.observe_user_turn(states, "yeah the navy blazer works for that", turn=3, occasion=DINNER)
    I.observe_user_turn(states, "ok that's the dinner sorted", turn=4, occasion=DINNER)
    return states


def test_the_blazer_is_stamped_with_the_dinner():
    states = _session()
    assert any(st.occasion == DINNER and st.stance == I.ACCEPTED for st in states.values())


def test_unscoped_is_todays_projection():
    """CD5 off passes no occasion, and the summary must be exactly what shipped."""
    assert I.state_summary(_session())["accepted"] == ["navy blazer"]
    assert I.state_summary(_session()).get("accepted_elsewhere") in (None, {}, {})


def test_the_dinner_branch_still_owns_its_blazer():
    """The falsifier: scoping must not lose the branch its own confirmed garment."""
    assert I.state_summary(_session(), DINNER)["accepted"] == ["navy blazer"]


def test_the_wedding_branch_does_not_inherit_it():
    summary = I.state_summary(_session(), WEDDING)
    assert summary["accepted"] == []
    assert summary["accepted_elsewhere"] == {DINNER: ["navy blazer"]}


def test_the_prompt_names_which_occasion_it_belongs_to():
    """The failure is a SENTENCE, so the block has to carry the caveat, not just omit the row."""
    rendered = _format_item_state_for_prompt(I.state_summary(_session(), WEDDING))
    assert "SETTLED FOR A CLIENT DINNER ON THURSDAY, NOT FOR THIS ONE" in rendered
    assert "navy blazer" in rendered


def test_the_prompt_block_is_unchanged_when_unscoped():
    rendered = _format_item_state_for_prompt(I.state_summary(_session()))
    assert "SETTLED FOR" not in rendered


def test_a_single_occasion_session_renders_no_caveat():
    """Scoping a session that only ever had one occasion must be a no-op."""
    rendered = _format_item_state_for_prompt(I.state_summary(_session(), DINNER))
    assert "SETTLED FOR" not in rendered


# ---------------------------------------------------------------------------------------
# the repeated ask
# ---------------------------------------------------------------------------------------

REPEAT_BEFORE = "Wedding then. What's the dress code on the invite?"
REPEAT_AFTER = "Wedding then."


def test_the_stage_itself_always_cut_it():
    """The cut was never the problem — `closing_i_multi_occasion` T4 recorded patterns_fired."""
    from controller.response_rewriter import suppress_repeat_question

    prior = ["For the wedding, what's the dress code on the invite?"]
    assert suppress_repeat_question(REPEAT_BEFORE, prior) == REPEAT_AFTER


def test_without_the_waiver_the_guard_reverts_it(monkeypatch):
    from controller.response_rewriter import preserve_meaning

    monkeypatch.setenv("EURA_CD5_BRAND_TOKEN_GUARD", "1")  # brand half already fixed
    assert preserve_meaning(REPEAT_BEFORE, REPEAT_AFTER, "suppress_repeat_question", "voice") == REPEAT_BEFORE


def test_with_the_waiver_the_cut_ships(monkeypatch):
    from controller.response_rewriter import preserve_meaning

    monkeypatch.setenv("EURA_CD5_BRAND_TOKEN_GUARD", "1")
    kept = preserve_meaning(
        REPEAT_BEFORE, REPEAT_AFTER, "suppress_repeat_question", "voice", allow_loss=("closing_question",)
    )
    assert kept == REPEAT_AFTER


def test_the_waiver_does_not_licence_losing_a_brand(monkeypatch):
    """`allow_loss` names ONE field. Everything else still binds on this stage."""
    from controller.response_rewriter import preserve_meaning

    monkeypatch.setenv("EURA_CD5_BRAND_TOKEN_GUARD", "1")
    before, after = "Try the Coach bag with it.", "Try it."
    assert (
        preserve_meaning(before, after, "suppress_repeat_question", "voice", allow_loss=("closing_question",)) == before
    )
