"""D4 — the chain may not delete the ask, and it must be able to say which stage tried.

THREE AMPUTATIONS, THREE SENTENCE SHAPES, THREE ROUNDS:

    run 5    "Can't rate what I can't see. Show me. [LOOK]"              -> the ask gone
    CD       "Show me how they're sitting if you want a proper call."    -> the clause gone
    board 8  "Can't see it yet - show me again. [LOOK]"                  -> "Can't see it yet."

RULED (board #53): fix the INVARIANT, not the stage. A per-stage patch fixes one of three if
they are different stages, and still leaves the class unprotected the next time a stage is added
if they are the same one. So the constraint sits at chain level and is shape-independent.

NOT A DETECTOR REPAIRING. Detectors detect and never repair, and that rule is untouched — this
constrains an EDITOR, which is a different object, exactly as `_guard` already forbids it from
emitting a malformed string.

AND THE INSTRUMENT BEHIND IT. Nine stages run; two called `_guard`. Seven could edit and leave
no trace, so `stages` covered two ninths of a chain that alters 94% of lines. Five findings
bottom out there: D1's staleness, F5's gate-reads-shipped-text, and all three amputations above.
"""

from __future__ import annotations

import sys
import types
import re
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller import response_rewriter as _rw  # noqa: E402
from controller.response_rewriter import note_stage, protect_the_ask  # noqa: E402


class TestTheThreeAmputations:
    """Each is a fixture, verbatim, so a per-shape regression cannot pass by fixing one."""

    def test_run_5_the_marker_and_the_ask(self):
        before = "Can't rate what I can't see. Show me. [LOOK]"
        assert protect_the_ask(before, "Can't rate what I can't see.", "s") == before

    def test_cds_scoping_clause_on_an_ordinary_turn(self):
        """Not a repair line and not a marker — a scoping clause on a normal coaching turn.
        The invariant is shape-independent or it misses this one."""
        before = "Brown suede chukkas would work well. Show me how they're sitting if you want a proper call."
        assert protect_the_ask(before, "Brown suede chukkas would work well.", "s") == before

    def test_marcuss_board_8_repair_line(self):
        before = "Can't see it yet — show me again. [LOOK]"
        assert protect_the_ask(before, "Can't see it yet.", "s") == before


class TestItDoesNotBlockLegitimateEdits:
    """The half that matters more. An invariant that refused every edit near an ask would freeze
    the chain, and the chain exists because her raw output needs work."""

    def test_a_line_with_no_ask_passes_through(self):
        after = "The chinos are wide. Straight leg."
        assert protect_the_ask("The chinos are wide — straight leg.", after, "s") == after

    def test_an_edit_that_keeps_the_ask_passes_through(self):
        """`reduce_em_dash_density` legitimately rewrites the punctuation of the board #8 line.
        That edit is fine; only deleting the clause is not."""
        after = "Can't see it yet. Show me again. [LOOK]"
        assert protect_the_ask("Can't see it yet — show me again. [LOOK]", after, "s") == after

    def test_an_edit_elsewhere_in_the_sentence_passes_through(self):
        after = "Show me again. [LOOK]"
        assert protect_the_ask("Okay so, show me again. [LOOK]", after, "s") == after

    def test_the_marker_alone_counts_as_the_ask(self):
        """`_take_camera_marker` strips [LOOK] downstream by design — that is the marker doing
        its job, not a stage deleting it. Inside the chain the marker is protected."""
        before = "Here's the read. [LOOK]"
        assert protect_the_ask(before, "Here's the read.", "s") == before


class TestTheChainCanAttributeItsOwnEdits:
    def test_all_twelve_stages_are_instrumented(self):
        """Two of nine called `_guard`. Counted at the CALL SITES, so a stage added later is
        instrumented by the line that calls it rather than by remembering to instrument itself
        — which is the failure that produced the two-of-nine.

        TEN SINCE RULING A (board #133): `suppress_redundant_scoped_question` joined the chain
        as the last of the question stages. The count is the point — it is what makes adding a
        stage a decision rather than a side effect.

        ELEVEN SINCE PHASE J: `suppress_repeat_sendoff` joined after `suppress_repeat_farewell`.
        It rotates a send-off this session has already said as the WHOLE of a later turn, which
        the farewell stage cannot reach -- that one needs `user_closed`, false on every archived
        instance, and caps rotation at 24 characters, which "Take care of yourself Saturday."
        (31, ten instances, all bereavement) exceeds. This test is the decision the docstring
        above says it should be: the stage was added, so the count moved, deliberately.

        TWELVE SINCE BOARD #197: `suppress_repeat_sendoff_cd3` joined after J5's stage, and this
        assertion is what made adding it a decision rather than a side effect -- it failed on the
        pre-PR pass and sent me back to check the new stage carried the full guard chain. J5 is
        WHOLE-RESPONSE and byte-identical; CD3 is sentence-level and variant-tolerant, which is
        what the two measured shapes needed ("That\'s it. Have fun tonight." three times, and
        "Take care of yourself Saturday." -> "Take care Saturday."). Both keep their own flag so
        they stay independently bisectable.

        THIRTEEN SINCE W5: `scrub_self_interruption` joined between the tic scrub and the
        em-dash pass. It strips spoken self-corrections ("..., wait, no.", "Wait, those are
        yours") that pass every gate in text and read as a malfunction on TTS. This assertion
        failed on the first run and sent me back to confirm the new stage carries the full
        guard chain, which is the decision the docstring above says the count exists to force.

        ITS POSITION IS LOAD-BEARING: it must run BEFORE `reduce_em_dash_density`, because that
        stage turns a dash into a sentence boundary and "Hang on, no -- the denim" would then
        be two sentences with the marker stranded as its own clause.
        """
        src = (Path(__file__).parent.parent / "controller" / "mira_controller.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        # FOURTEEN SINCE ROUND 2 (W10): `repair_floor_superlative` joined after the closure
        # defuse — the one mutating stage for a floor room with an arguable garment in play.
        assert code.count("_rw.note_stage(") == 14, code.count("_rw.note_stage(")

    def test_every_instrumented_stage_also_enforces_the_invariant(self):
        """Twelve chain stages (nine, plus Phase J's `suppress_repeat_sendoff`, plus board
        #197's `suppress_repeat_sendoff_cd3`), and the named sites outside the chain.

        The tenth is J7's `cut_camera_invite` in `_take_camera_marker`, and it is where the
        board #8 repair line actually lost its second half — downstream of the chain, so the
        nine-stage guard could never have caught it. Counted as `9 + the named exception`
        rather than as a bare 10: a new call site has to be added to `_OUTSIDE_THE_CHAIN`
        deliberately, so a guard appearing somewhere nobody reasoned about still fails here.
        """
        src = (Path(__file__).parent.parent / "controller" / "mira_controller.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        _OUTSIDE_THE_CHAIN = (
            '_rw.protect_the_ask(cleaned, _cut, "cut_camera_invite")',
            # D2's deterministic sentence trim, after the chain because the chain is what turns
            # her em dashes into full stops and therefore what decides the count. Registered here
            # deliberately, which is what this list is for -- and it is guarded by
            # `protect_the_ask` ALONE, not by `preserve_meaning`: the trim removes meaning ON
            # PURPOSE (he asked for one sentence), so pairing it with the meaning guard would
            # revert it every time and give us a stage that cannot do anything.
            '_rw.protect_the_ask(final_response, _trimmed, "sentence_budget")',
        )
        outside = sum(code.count(site) for site in _OUTSIDE_THE_CHAIN)
        assert outside == len(_OUTSIDE_THE_CHAIN), outside
        # W5 added scrub_self_interruption; Round 2 W10 added repair_floor_superlative.
        assert code.count("_rw.protect_the_ask(") == 14 + outside

    def test_the_guard_runs_before_the_stage_is_recorded(self):
        """I1 — `stages` must describe what SHIPPED, not what a reverted stage tried.

        Every site ran `note_stage` FIRST and `protect_the_ask` second, so when the guard
        reverted an amputating edit the trail still carried the amputated string as that
        stage's `after`, and the reverted text appeared only in `ask_protected`.

        That is not only a tidiness problem. `eura_mcp/diagnostics.py:431` takes `final` from
        the LAST stage's `after` and computes `malformed_out` from it -- one of the two fields
        the A1/A2 hard gates read straight off the artifact. With the old order, a turn whose
        last chain stage was reverted had `malformed_out` computed against text that was never
        spoken. Every A2 and A3 diagnosis this round is read off this trail; if the trail can
        disagree with the shipped string the diagnoses are unfalsifiable.

        Order is asserted per stage rather than by a global count, because a count passes
        happily while one site is backwards.

        TWO GUARDS NOW, NOT ONE (Phase F, W2.1). `preserve_meaning` joined `protect_the_ask` at
        every site -- the ask is one field of the meaning invariant and the other six arrived
        later. So the requirement is unchanged in substance and looser in shape: `note_stage`
        must come after ALL guards for its stage, and no guard may follow it. Asserting literal
        adjacency to one named guard would have failed the moment a second was added, which is
        what happened.
        """
        src = (Path(__file__).parent.parent / "controller" / "mira_controller.py").read_text()
        code = "\n".join(line for line in src.splitlines() if not line.lstrip().startswith("#"))
        # WHITESPACE-INSENSITIVE, not line-adjacent. Ruling A's stage takes a fourth argument
        # (`allow_loss`) and its guard calls wrap across lines, which a line-window matcher reads
        # as a missing guard. The requirement is an ORDER, so it is asserted as one: positions in
        # the source, not lines in a window.
        flat = re.sub(r"\s+", "", code)
        guards = ("_rw.protect_the_ask(", "_rw.preserve_meaning(")
        backwards = []
        # MATCHED UP TO THE STAGE NAME, not to the whole call including its closing paren.
        # `preserve_meaning` has now grown TWO trailing arguments on two branches -- `modality`
        # (the brand/price costs are stated as "he cannot SEE it", true only on the voice door)
        # and `allow_loss` -- and a literal full-call match fails every site the moment either
        # lands. The invariant here is about ORDER, not arity; asserting arity as a side effect is
        # what made this test fail on changes it has no opinion about, twice.
        for match in re.finditer(r'_rw\.note_stage\("([a-z0-9_]+)"', flat):
            stage, note_at = match.group(1), match.start()
            for guard in guards:
                sites = [m.start() for m in re.finditer(re.escape(f'{guard}_before,final_response,"{stage}"'), flat)]
                if not sites:
                    backwards.append(f"{stage} ({guard} is missing before it)")
                elif any(site > note_at for site in sites):
                    backwards.append(f"{stage} ({guard} runs after note_stage)")
        assert not backwards, (
            f"these stages record before the guard runs, so `stages` can carry a string that "
            f"was never shipped: {backwards}"
        )

    def test_a_reverted_stage_leaves_the_trail_agreeing_with_the_shipped_text(self):
        """The behavioural half. Run the two calls in the shipped order over an amputation."""
        _rw.LAST_REWRITE_CAPTURE = _rw._blank_capture()
        before = "Can't see it yet - show me again. [LOOK]"
        amputated = "Can't see it yet."
        kept = protect_the_ask(before, amputated, "guilty")
        note_stage("guilty", before, kept)
        assert kept == before
        assert _rw.rewrite_capture()["stages"] == [], (
            "a stage whose edit was discarded changed nothing, so it must not appear in the trail as though it had"
        )
        assert len(_rw.rewrite_capture()["ask_protected"]) == 1, (
            "the refusal itself must still be recorded -- detection is preserved, only the misattributed edit is gone"
        )

    def test_a_changed_stage_is_recorded(self):
        _rw.LAST_REWRITE_CAPTURE = _rw._blank_capture()
        note_stage("scrub_phrase_tics", "before text", "after text")
        stages = _rw.rewrite_capture()["stages"]
        assert len(stages) == 1 and stages[0]["stage"] == "scrub_phrase_tics"

    def test_an_unchanged_stage_is_not_recorded(self):
        """A record of every no-op would bury the one edit that matters in nine lines of noise."""
        _rw.LAST_REWRITE_CAPTURE = _rw._blank_capture()
        note_stage("scrub_phrase_tics", "same", "same")
        assert _rw.rewrite_capture()["stages"] == []

    def test_a_refusal_is_recorded_as_measured_and_zero(self):
        """`ask_protected` is declared blank, so a turn where nothing was refused reads as
        measured rather than as an absent key."""
        _rw.LAST_REWRITE_CAPTURE = _rw._blank_capture()
        assert _rw.rewrite_capture()["ask_protected"] == []
        protect_the_ask("Can't see it yet — show me again. [LOOK]", "Can't see it yet.", "guilty")
        refused = _rw.rewrite_capture()["ask_protected"]
        assert len(refused) == 1 and refused[0]["stage"] == "guilty"


class TestTheJ7CollisionIsResolvedBothWays:
    """WHERE THE BOARD #8 LINE ACTUALLY LOST ITS SECOND HALF, and it is not a stage — it is the
    seam between two correct mechanisms.

    J7 cuts an imperative camera invite because an invite that ships has to be one he can
    decline. `reduce_em_dash_density` normalises punctuation. Neither is wrong. But the em dash
    was what protected the clause — J7 only matches a STANDALONE sentence, and the punctuation
    pass turns "yet — show me again" into "yet. Show me again.", handing J7 a target it could
    not otherwise reach.

    A BLANKET GUARD HERE KILLS J7, and I shipped that version first before catching it: every
    invite J7 targets is an ask by construction, so protecting all of them retires the rule. The
    distinction is what the remainder is left SAYING — on a repair turn the ask is the only way
    forward; on an ordinary turn she has already given a read and the invite is an order
    appended to it.
    """

    def _shipped(self, line: str, is_repair: bool) -> str:
        from controller.coaching_keywords import cut_camera_invite, strip_camera_invocation

        cleaned, _ = strip_camera_invocation(line)
        cut = cut_camera_invite(cleaned)
        return protect_the_ask(cleaned, cut, "cut_camera_invite") if is_repair else cut

    def test_the_repair_keeps_its_ask(self):
        out = self._shipped("Can't see it yet. Show me again. [LOOK]", is_repair=True)
        assert "show me again" in out.lower(), out

    def test_j7_still_cuts_an_appended_order(self):
        """The half that would have been retired. She gave a read; the invite is an extra
        imperative on the end, which is exactly what J7 exists to remove."""
        out = self._shipped(
            "The bomber is cropped. Switch to straight leg. Show me how it's sitting. [LOOK]",
            is_repair=False,
        )
        assert "show me how" not in out.lower(), out
        assert "Switch to straight leg." in out

    def test_the_em_dash_form_was_never_reachable_by_j7(self):
        """Why this survived every previous look: with the em dash intact J7 does not match at
        all, so the defect only appears downstream of the punctuation pass."""
        from controller.coaching_keywords import cut_camera_invite, strip_camera_invocation

        cleaned, _ = strip_camera_invocation("Can't see it yet — show me again. [LOOK]")
        assert cut_camera_invite(cleaned) == cleaned

    def test_the_gate_is_keyed_on_w1s_state_not_a_second_reading(self):
        """A second private notion of "is this a repair" is how two spellings of one answer
        drift apart. It reads `may_claim_outfit`, which is already the answer."""
        src = (Path(__file__).parent.parent / "controller" / "mira_controller.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert "may_claim_outfit as _may_claim" in code
        assert "_is_repair" in code


class TestTheGuardCanActuallyReport:
    """THE ELEVENTH FIELD-NEVER-ARRIVES OF THIS ROUND, and it was inside the guard I shipped to
    close the tenth.

    `protect_the_ask` recorded every refusal into `ask_protected` and NOTHING READ IT. No
    reader in diagnostics, none in the harness. The detector worked, the fixtures were green,
    and a wave could not have told a turn where the guard held from a turn where it was never
    reached. Same shape as the note this round already booked - a guard that cannot fail is a
    guard that cannot report - one layer out, walked into while writing that entry.

    Asserted at the SNAPSHOT, not at the capture. A test that the value is COMPUTED is exactly
    the test that would have passed here.
    """

    def _snapshot(self, *, live: bool):
        """`live` opens the capture the way a real turn does. Writing the test without it is
        how the first version of this passed against the dark branch."""
        from eura_mcp.diagnostics import rewrite_snapshot

        _rw.LAST_REWRITE_CAPTURE = _rw._blank_capture()
        if live:
            _rw.begin_rewrite_capture("")
        return rewrite_snapshot

    def test_a_refusal_reaches_the_reader(self):
        snap = self._snapshot(live=True)
        protect_the_ask("Can't see it yet. Show me again.", "Can't see it yet.", "some_stage")
        assert snap()["ask_protected"], "the guard fired and the reader saw nothing"

    def test_the_record_names_the_stage(self):
        """A count with no stage attached cannot say WHERE the chain tried to cut, and each of
        the last three amputations needed exactly that to find."""
        snap = self._snapshot(live=True)
        protect_the_ask("Can't see it yet. Show me again.", "Can't see it yet.", "the_culprit")
        assert "the_culprit" in str(snap()["ask_protected"])

    def test_a_live_turn_where_it_never_fired_is_a_measured_zero(self):
        snap = self._snapshot(live=True)
        assert snap()["ask_protected"] == []

    def test_the_dark_channel_and_the_held_guard_are_told_apart(self):
        """Both read [], which is why the field alone cannot carry the answer. `captured` is
        what separates them, and a reader that ignores it turns a channel that never ran into
        a guard that held. That confusion is what voided the 2026-08-24 clean sheet."""
        dark = self._snapshot(live=False)()
        assert dark["ask_protected"] == [] and dark["captured"] is False
        live = self._snapshot(live=True)()
        assert live["ask_protected"] == [] and live["captured"] is True


class TestTheGuardIsLitOnTheLeastEvidencedTurn:
    """A2 — `_is_repair` was `_ls is not None and not _may_claim(_ls)`, so an ABSENT look state
    took the else branch and J7 cut unguarded.

    `photo_junk` shipped the same raw string two ways in one run because of it: T1 had a look
    state and T2 did not. The honest sentence Phase D closed on was that the governing defect is
    fixed for turns that HAVE a look state and not for turns that do not. This is the second
    half.

    THE OBVIOUS FIX RETIRES J7 AND IS NOT WHAT SHIPPED. Treating None as a repair protects the
    ask on every turn with no look state -- which is every turn that never reaches the reasoner,
    which is every text turn. J7 would never cut again, with the suite green. Named before
    shipping, per the standing rule. What ships asks a narrower question: is a photo in hand
    whose read has not come back.
    """

    def _probe(self, *, frame=None, verdict_hash=None, frame_hash=None, look_state=None):
        from controller.mira_controller import MiraController

        probe = types.SimpleNamespace(
            state=types.SimpleNamespace(
                current_frame=frame,
                look_state=look_state,
                get_verdict_frame_hash=lambda: verdict_hash,
            ),
            _frame_hash=lambda: frame_hash,
        )
        return MiraController._evidence_is_pending(probe)

    def test_a_text_turn_has_no_evidence_pending(self):
        """No frame ever landed. J7 must stay live here -- this is the case the naive fix
        would have retired, and it is the overwhelming majority of turns."""
        assert self._probe() is False

    def test_a_landed_frame_with_no_read_is_pending(self):
        """The photo arrived and the reasoner has not answered. She cannot claim anything
        about the look, so the ask is the only way forward."""
        assert self._probe(frame=b"jpegbytes", frame_hash="abc") is True

    def test_a_read_that_matches_the_frame_is_not_pending(self):
        """The read landed. Nothing is outstanding, so J7's ordinary behaviour applies."""
        assert self._probe(frame=b"jpegbytes", frame_hash="abc", verdict_hash="abc") is False

    def test_a_read_held_from_a_different_photo_is_still_pending(self):
        """A verdict for the PREVIOUS frame is not a read of this one. Requiring the hashes to
        agree rather than merely to exist is what separates those."""
        assert self._probe(frame=b"jpegbytes", frame_hash="def", verdict_hash="abc") is True

    def test_a_broken_predicate_does_not_silently_cut_the_ask(self):
        """The except arm returns False, which restores the OLD behaviour rather than inventing
        a new one -- but the old behaviour is the defect, so this is worth seeing. It is the
        conservative direction: an unknown answer must not newly protect every invite in the
        product, which is the failure mode of the fix that was not shipped."""
        from controller.mira_controller import MiraController

        exploding = types.SimpleNamespace(
            state=types.SimpleNamespace(current_frame=b"x"),
            _frame_hash=lambda: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        assert MiraController._evidence_is_pending(exploding) is False

    def test_the_guard_expression_consults_both_arms(self):
        """Source-level, same idiom as `test_the_gate_is_keyed_on_w1s_state_not_a_second_reading`
        above, because the bug was the SHAPE of the boolean and a behavioural test on the
        downstream helper cannot see it."""
        src = (Path(__file__).parent.parent / "controller" / "mira_controller.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert "_evidence_is_pending()" in code, (
            "the pending-evidence arm is gone, so an absent look state takes the else branch "
            "again and J7 cuts the ask on exactly the turns with the least evidence"
        )
        assert "_ls is None and self._evidence_is_pending()" in code, (
            "the second arm must be reached ONLY when look_state is absent; without that "
            "condition it also fires on turns that have a state, which is a different rule"
        )


class TestTheGuardRecognisesTheCopyItProtects:
    """THE ASK REGEX AND THE REPAIR COPY WERE WRITTEN IN THE SAME ROUND AND NEVER CHECKED AGAINST
    EACH OTHER. Two of the five A4 templates were invisible to `_THE_ASK_RE`.

    Caught on the wave-3 box run `photo_junk` T2, 2026-08-30:

        RAW      I got that, but I couldn't read it. One more? [LOOK]
        SHIPPED  I got that, but I couldn't read it.
        [~ REPEAT ASK CUT: One more?]

    The ask was amputated by `suppress_repeat_question` -- a stage that IS wrapped in
    `protect_the_ask` (mira_controller:1839) -- and `ask_protections` reported ZERO across all
    178 spoken turns of the wave. The guard ran, consulted its pattern, and saw nothing to
    protect, because `[LOOK]` is stripped before the chain and "One more?" matched none of the
    alternatives. A guard that cannot recognise its subject cannot report, which is family 4
    arriving through the copy rather than through an `except`.

    `FORK_READ_FAILED_LINE` was the other invisible one, and it is BOARD-APPROVED COPY (#70,
    relayed #85). A ruling on wording silently disabled an invariant.

    So this class does not test the regex against three hand-typed strings. It enumerates the
    ACTUAL templates and asserts every one is recognised -- the next copy ruling fails here
    rather than shipping a repair the user has no way out of.
    """

    def _templates(self):
        from controller.handlers.rating_handlers import FORK_READ_FAILED_LINE
        from controller.look_state import _REPAIRS

        rows = [(str(k).split(".")[-1], v[0]) for k, v in _REPAIRS.items() if v]
        rows.append(("FORK_READ_FAILED_LINE", FORK_READ_FAILED_LINE))
        return rows

    def test_every_repair_template_is_visible_to_the_ask_guard(self):
        """WITHOUT the marker, which is the state the chain actually sees. Asserting with `[LOOK]`
        present would pass on all five and prove nothing -- the marker alone matches."""
        from controller.response_rewriter import _THE_ASK_RE

        invisible = [
            (name, line)
            for name, line in self._templates()
            if not _THE_ASK_RE.search(line.replace("[LOOK]", "").strip())
        ]
        assert not invisible, "these repair templates carry an ask the chain is allowed to delete: " + "; ".join(
            f"{n}: {l!r}" for n, l in invisible
        )

    def test_the_marker_alone_is_not_what_makes_them_pass(self):
        """The test above is only meaningful if stripping `[LOOK]` is a real weakening. Pin that,
        so a future rewrite that stops stripping the marker cannot make the check vacuous."""
        from controller.response_rewriter import _THE_ASK_RE

        assert _THE_ASK_RE.search("[LOOK]"), "the marker no longer matches; the test above changed meaning"

    def test_the_guard_actually_reverts_an_amputation_of_each_template(self):
        """End to end through `protect_the_ask`, not just the pattern -- this is the shape
        `photo_junk` T2 shipped, run once per template."""
        from controller.response_rewriter import protect_the_ask

        for name, line in self._templates():
            before = line.replace("[LOOK]", "").strip()
            after = before.split(".")[0].strip() + "."  # the chain keeps the first sentence
            assert protect_the_ask(before, after, "suppress_repeat_question") == before, (
                f"{name}: the chain was permitted to ship a repair with no ask in it"
            )

    def test_one_more_does_not_protect_an_ordinary_suggestion(self):
        """The pattern is anchored on the question mark on purpose. Buying recall by matching any
        sentence containing "one more" would make the guard revert legitimate rewrites -- a guard
        that cannot decline has retired the stage beside it, which is family 5."""
        from controller.response_rewriter import _THE_ASK_RE

        for benign in (
            "One more layer would help.",
            "Add one more piece and it's done.",
            "That's one more thing to fix.",
        ):
            assert not _THE_ASK_RE.search(benign), benign
