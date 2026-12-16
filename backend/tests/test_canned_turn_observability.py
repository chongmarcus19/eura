"""R1 — a canned apology leaves a trace, at every site that can ship one.

THE DEFECT. All eight `format_error_response("api_error")` sites return
`{"response": str, "data": None}` -- byte-identical in shape to a real coaching turn -- and
`turn_record.note(controller_error=...)` was written ONLY in `hume.py`, on the two arms where the
exception escapes to the CLM. The six controller-side sites return NORMALLY, so a turn the user
experienced as an apology was indistinguishable from one she answered, in the logs and in the turn
record alike. The wave measured 13% of runs shipping one and no instrument in the backend could
see a single one.

TWO SITES WERE WORSE THAN THE REST and both are in `process_user_request`:

  `eura_controller.py` handler-except   logged the message and the intent and NO TRACEBACK, so the
                                        one string a user actually hears could not be traced from
                                        prod logs. It is the site that produces the documented
                                        F-021 class, and every OTHER emission site in the handlers
                                        already logged with `exc_info=True`.
  `eura_controller.py` empty-responses  shipped a canned apology with NO LOG LINE OF ANY KIND.
                                        Invisible in prod, invisible in the turn record, shaped
                                        like an answer at the API boundary.
"""

from __future__ import annotations

import pytest

from services.observability import turn_record


class _Ctrl:
    """`_note_canned_turn` on a bare object. Constructing a real EuraController reaches the DB
    pool, and the method touches nothing but the turn_record module."""

    def __init__(self):
        from controller.eura_controller import EuraController

        self._note_canned_turn = EuraController._note_canned_turn.__get__(self)


@pytest.fixture
def open_turn():
    rec = turn_record.TurnRecord(session_id="s1", user_id="u1", turn_number=1)
    token = turn_record._CURRENT.set(rec)
    try:
        yield rec
    finally:
        turn_record._CURRENT.reset(token)


def test_a_handler_failure_names_the_site_and_the_exception(open_turn):
    _Ctrl()._note_canned_turn("handler:rate_outfit", ValueError("boom"))
    assert open_turn.payload["controller_error"] == "handler:rate_outfit: ValueError: boom"


def test_the_silent_branch_notes_without_an_exception(open_turn):
    """The empty-`responses` branch has no exception to report -- nothing raised, nothing was
    appended. It still has to say it shipped an apology."""
    _Ctrl()._note_canned_turn("empty_responses", None)
    assert open_turn.payload["controller_error"] == "empty_responses"


def test_the_site_is_named_not_just_the_exception_class(open_turn):
    """Two sites can raise the same class for unrelated reasons. The question a log has to answer
    is WHICH PATH shipped the apology."""
    _Ctrl()._note_canned_turn("handler:find_complementary", KeyError("x"))
    assert "handler:find_complementary" in open_turn.payload["controller_error"]


def test_a_very_long_exception_is_truncated(open_turn):
    _Ctrl()._note_canned_turn("handler:x", ValueError("y" * 4000))
    assert len(open_turn.payload["controller_error"]) <= 500


def test_it_never_raises_with_no_open_turn():
    """Telemetry does not get to cost a turn that has already failed once. A background or probe
    path with no turn record open must be a silent no-op."""
    _Ctrl()._note_canned_turn("handler:x", ValueError("boom"))


def test_the_two_live_handler_sites_call_it():
    """The handlers catch their own exception and return NORMALLY, so the controller's except arm
    never sees them and nothing marks the turn as canned. A traceback in the log is not a turn a
    rate can count."""
    from pathlib import Path

    base = Path(__file__).resolve().parents[1] / "controller" / "handlers"
    sel = (base / "selection_handlers.py").read_text()
    rat = (base / "rating_handlers.py").read_text()
    assert '"handler:find_complementary", e' in sel
    assert 'f"handler:{label}", e' in rat
    # GUARDED ON THE ATTRIBUTE, not called bare. `_note_canned_turn` lives on EuraController and
    # these are MIXINS, so an uncomposed use would raise AttributeError out of the except arm
    # whose whole job is to return a handled error -- telemetry turning a handled failure into an
    # unhandled one. Asserted so the guard cannot be tidied away.
    for src in (sel, rat):
        assert 'getattr(self, "_note_canned_turn"' in src


def test_the_four_dormant_sites_are_a_known_and_stated_gap():
    """DELIBERATELY NOT INSTRUMENTED. `generation_handlers` and `closet_handlers` are
    ROUTING-SEVERED Phase 0 and `controller/CLAUDE.md` says do not extend them, so their four
    api_error sites still return normally with no note.

    THE RESIDUAL RISK, STATED RATHER THAN SILENTLY CARRIED: if one of them ever fires, the turn
    ships an apology that no rate counts -- exactly the defect R1 exists to close, surviving in
    the corner nobody routes to. It is not hypothetical either; the root CLAUDE.md records
    `suggest_complementary_items` running on a live prod turn on 2026-09-02 for 117 seconds
    before that call site was deleted.

    This test fails if one of those files becomes live enough to gain a note, which is the moment
    to revisit the decision."""
    from pathlib import Path

    base = Path(__file__).resolve().parents[1] / "controller" / "handlers"
    for name in ("generation_handlers.py", "closet_handlers.py"):
        text = (base / name).read_text()
        assert 'format_error_response("api_error")' in text, f"{name} lost its api_error site"
        assert "_note_canned_turn" not in text, (
            f"{name} gained a canned-turn note. It is routing-severed Phase 0 and instrumenting "
            "it was deliberately declined -- if it is live now, update this test and the R1 exit."
        )


def test_both_dark_sites_call_it():
    """A CALL-SITE ASSERTION, because the behaviour above is only reachable if the two sites
    actually invoke it -- and the empty-`responses` branch in particular is hard to drive from a
    unit test without standing up a full controller and an intent list."""
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "controller" / "eura_controller.py"
    text = src.read_text()
    assert "self._note_canned_turn(f\"handler:{intent_data['intent']}\", e)" in text
    assert 'self._note_canned_turn("empty_responses", None)' in text
    # The traceback that was missing on the F-021 site.
    assert "f\"Handler failed for {intent_data['intent']}: {type(e).__name__}: {e}\"," in text
    assert "No handler produced a response" in text
