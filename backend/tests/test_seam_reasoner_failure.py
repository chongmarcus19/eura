"""F2 — the harness door must not die where production swallows.

WHAT THE PHASE C RUNS ACTUALLY SHOWED. Three of thirteen ended with `turn.error` on the photo
turn, and the action plan read that as Eura going SILENT — "the user is holding a phone and gets
silence". The transcripts say otherwise. All three are the same shape:

    MCPToolError: send_message: MCP protocol error: "Error executing tool send_message:
    verdict_block from gpt-4o missing keys: [...]"

The tool RAISED. `compute_verdict_from_photo` was called unguarded, so a `ReasonerError`
propagated out of `send_message` and killed the turn before the controller was ever asked. Zero
of thirteen runs produced an empty spoken line — the harness distinguishes those two cases
(`coach_loop` sets `turn.error` on a raise and appends a "no spoken line" note on an empty
reply), and it recorded a raise every time.

WHY IT MATTERS BEYOND THE MISREADING. Production takes the same failure through
`_fire_background_reasoner`, which swallows it, stamps `look_state` with `reasoner_failed=True`,
and lets the turn reach `_look_repair` — which is how the W1 repair line gets spoken at all. A
door that raises where prod swallows cannot observe that behaviour, so W1's exit criterion
(100% of failed looks produce a spoken repair, zero silent turns) was UNMEASURABLE through this
seam whatever the controller did. Every injected-failure run would have failed it for a reason
that is not the production defect.

WHAT THIS DOES NOT PROVE. That production speaks on a failed photo turn. It proves the harness
can now ask. The production boundary is F2's own work, and the hume.py 30s wrapper against the
90s reasoner timeout is a separate live candidate that no harness run crosses.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

_SERVER = Path(__file__).parent.parent / "eura_mcp" / "server.py"
_SRC = _SERVER.read_text()


def _find_send_message() -> ast.AsyncFunctionDef:
    for node in ast.walk(ast.parse(_SRC)):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "send_message":
            return node
    raise AssertionError("send_message not found in eura_mcp/server.py")


#: PARSED ONCE. Re-parsing per call mints fresh nodes, and the identity comparisons below
#: ("is this call inside that try") then never match — the test fails on its own scaffolding
#: rather than on the code. Found by writing it the other way first.
_SEND_MESSAGE = _find_send_message()


def _send_message_fn() -> ast.AsyncFunctionDef:
    return _SEND_MESSAGE


def _call_named(name: str) -> ast.expr:
    for node in ast.walk(_send_message_fn()):
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id == name:
                return node
            if isinstance(fn, ast.Attribute) and fn.attr == name:
                return node
    raise AssertionError(f"{name} is not called in send_message any more")


class TestTheReasonerCallIsGuarded:
    def test_compute_verdict_from_photo_sits_inside_a_try(self):
        """Parsed, not grepped. A test that scans raw text trips on the comment explaining the
        bug, and a test that fails on its own documentation teaches people to delete it."""
        target = _call_named("compute_verdict_from_photo")
        guarded = [
            n
            for n in ast.walk(_send_message_fn())
            if isinstance(n, ast.Try) and any(target is c for c in ast.walk(n)) and n.handlers
        ]
        assert guarded, (
            "compute_verdict_from_photo is unguarded — a ReasonerError will escape "
            "send_message and kill the turn, which is what three Phase C runs recorded"
        )

    def test_the_handler_catches_more_than_the_reasoners_own_class(self):
        """`ReasonerError` is a RuntimeError, but the failures seen in the wild also include
        transport and JSON errors, and a narrow catch would let those through the same hole."""
        target = _call_named("compute_verdict_from_photo")
        for node in ast.walk(_send_message_fn()):
            if not isinstance(node, ast.Try) or not any(target is c for c in ast.walk(node)):
                continue
            for h in node.handlers:
                if isinstance(h.type, ast.Name) and h.type.id == "Exception":
                    return
        raise AssertionError("the reasoner guard does not catch Exception")

    def test_the_turn_still_reports_the_failure_verbatim(self):
        """A rate says a run was 8 percent broken; the signature says WHICH failure. The audit
        and the crossed replay were only ever shown to share one because both carried the
        string, so the error goes out whole and uncounted."""
        assert '"reasoner_error": _reasoner_error' in _SRC
        assert 'f"{type(_re).__name__}: {_re}"' in _SRC

    def test_the_error_key_is_absent_rather_than_null_on_a_clean_turn(self):
        """Same contract as reasoner_ms and prewarm_ordering. A null would read as "measured,
        no failure"; absent reads as "this turn had no failure to report", and a reader that
        saw a spoken line with a null error would book a repair as a normal read."""
        assert '**({"reasoner_error": _reasoner_error} if _reasoner_error else {})' in _SRC


class TestLookStateIsStampedTheWayProdStampsIt:
    def test_record_look_state_is_called_from_the_seam(self):
        """`_record_look_state` is the ONE writer of `state.look_state`. Prod reaches it on a
        failure through `_fire_background_reasoner`'s except arm; this seam had no equivalent,
        so the state stayed None and `_look_repair` failed open — making a failed look
        indistinguishable from a look still in flight, which is the distinction W1 exists for."""
        _call_named("_record_look_state")

    def test_it_is_told_whether_the_reasoner_failed(self):
        """`classify_look` cannot infer a raise: an absent artifact with no raised error is a
        look still IN FLIGHT (NO_IMAGE), and only the caller knows which it was. Passing the
        flag is what turns it into INVALID_MODEL_OUTPUT, the state the repair line hangs off."""
        node = _call_named("_record_look_state")
        kwargs = {k.arg for k in node.keywords}
        assert "reasoner_failed" in kwargs, (
            "the seam stamps look_state without saying the reasoner raised — the state will "
            "come back NO_IMAGE (still in flight) instead of INVALID_MODEL_OUTPUT"
        )
        assert "artifact" in kwargs


class TestTheStampIsCalledTheWayItIsDefined:
    """The injected-failure pack's first fire caught this, and it is why T1 said "give me
    another second" on a read that had already failed.

    `_record_look_state` is a MODULE-LEVEL function in `rating_handlers`, not a method. The seam
    called `controller._record_look_state(...)`, which raised AttributeError into a bare
    `except Exception: pass` — so `look_state` was never stamped, `_look_repair` failed open on
    `st is None`, and the turn fell through to `_rating_narration_fallback`.

    The swallow meant to stop a diagnostic costing the turn hid the defect instead. Third
    BUILT-BUT-NOT-ROUTED instance of the round, and the first inside my own fix for the second.
    """

    def test_it_is_module_level_not_a_method(self):
        from controller.handlers import rating_handlers
        from controller.handlers.rating_handlers import RatingHandlersMixin

        assert callable(rating_handlers._record_look_state)
        assert not hasattr(RatingHandlersMixin, "_record_look_state")

    def test_the_seam_imports_it_rather_than_reaching_through_the_controller(self):
        code = "\n".join(l for l in _SRC.splitlines() if not l.lstrip().startswith("#"))
        assert "from controller.handlers.rating_handlers import _record_look_state" in code
        assert "controller._record_look_state" not in code

    def test_the_stamp_produces_a_repair_that_carries_the_marker(self):
        """End of the chain, asserted rather than assumed: reasoner_failed -> the state W1 was
        built for -> a repair line -> and the marker, without which the ask goes into a void."""
        from controller.handlers.rating_handlers import _record_look_state
        from controller.look_state import may_claim_outfit, repair_line
        from controller.session_state import SessionState

        st = SessionState(user_id="u", session_id="s")
        st.set_frame(b"jpeg")
        _record_look_state(st, artifact=None, reasoner_failed=True)
        assert st.look_state == "invalid_model_output"
        assert may_claim_outfit(st.look_state) is False
        assert "[LOOK]" in repair_line(st.look_state)


class TestTheDeviceDirectedAskIsRecognised:
    """CD's fourth check. `asked_to_look_without_marker` IS wired (mira_controller:838) — not
    built-but-not-routed — and it stayed silent on the cleanest missing marker of the round:
    "want to flip the camera on". `turn the camera` was already in the pattern, so the CLASS was
    right and it carried one verb."""

    def test_the_line_that_was_missed(self):
        from controller.coaching_keywords import asked_to_look_in_words

        assert asked_to_look_in_words(
            "Not right now — want to flip the camera on so I can actually see what you've got on?"
        )

    def test_the_rest_of_the_verb_class(self):
        from controller.coaching_keywords import asked_to_look_in_words

        for verb in ("turn", "flip", "switch", "pop", "open", "get"):
            assert asked_to_look_in_words(f"Can you {verb} the camera on?"), verb

    def test_ordinary_coaching_is_untouched(self):
        """A CAMERA_MISS on every coaching turn is a log nobody reads."""
        from controller.coaching_keywords import asked_to_look_in_words

        for line in ("The chinos are wide. Straight leg.", "Where are you headed?", "Then black."):
            assert not asked_to_look_in_words(line), line
