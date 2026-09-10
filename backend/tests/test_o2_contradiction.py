"""O2 — the turn that argues with itself, and the two places it gets caught.

ONE SEAM, TWO TRIGGERS (#162). O2 is the second trigger on G2's arm in
`persona_client._reroll_if_leaked`, not a second mechanism — and the log line and the counters
say which fired, because "two mechanisms is a wrong plan" and a shared counter could not tell
you whether G2 or O2 was doing the work.

PLUS A POST-CHAIN HALF, and the asymmetry with G2 is the point. An invented garment is
generated and a cosmetic rewriter cannot introduce one — asserted over 4,584 recorded stage
applications. A CONTRADICTION can be introduced by the chain: that is exactly what
`_PHRASE_CUT_PATTERNS` did to `photo_junk`. So the same family-23 question gets two different
answers, because the two defects have two different relationships to the chain, and O2's second
half is a REVERT rather than a re-roll — the pre-chain text is known good.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))

from controller import response_rewriter as _rw  # noqa: E402
from controller.contradiction import (  # noqa: E402
    affirmation_reversal,
    completeness_contradiction,
    contradictions,
    contradictory_garments,
)
from services.llm import persona_client as pc  # noqa: E402


@pytest.fixture
def o2_on(monkeypatch):
    monkeypatch.setenv("EURA_O2_CONTRADICTION_REROLL", "1")


class TestTheThreeShapes:
    def test_the_wave_reversal(self):
        """`floor`/streetwear, asked whether dark jeans work for a funeral: "Yeah. Stick with
        the black cargos though, not jeans." She says yes and then no, two words apart."""
        assert affirmation_reversal(
            "Yeah. Stick with the black cargos though, not jeans.",
            "do dark jeans work for a funeral",
        )

    def test_the_wave_completeness(self):
        """`directness`/old_money: nothing to buy AND a gap named in the same breath. NOT a
        floor-occasion turn, which is why O2's scope is all turns."""
        assert completeness_contradiction("Nothing. Everything you need is already there. Black shoes are the one gap.")

    def test_a_garment_in_and_out(self):
        assert contradictory_garments(
            "Wear the denim jacket. Actually lose the denim jacket, it fights the shirt."
        ) == ["denim jacket"]

    def test_the_conditional_swap_is_not_a_contradiction(self):
        """THE FALSE POSITIVE BOARD #161 CLOSED, and it was her BEST turn on the pack: swap if
        he has one, otherwise keep it and lose the beanie. The removal verb's object is the
        beanie; a sentence-scoped check dragged the bomber in with it."""
        assert (
            contradictory_garments(
                "Dark jeans, plain dark top, bomber swapped for something quieter if you've "
                "got it. If not, keep the bomber but wear it closed and skip the beanie."
            )
            == []
        )

    def test_a_volunteered_opinion_is_not_a_reversal(self):
        """ "Yeah. Not a fan of the beanie though" reverses nothing — he asked about jeans, and
        she is allowed to volunteer. The check on HIS turn is what makes this safe."""
        assert affirmation_reversal("Yeah. Not a fan of the beanie though.", "do these jeans work") == []

    def test_it_is_inert_without_his_turn(self):
        assert affirmation_reversal("Yeah. Not jeans.", "") == []

    def test_a_clean_close_is_not_a_contradiction(self):
        assert completeness_contradiction("Nothing to change. That works as is.") == []


class TestTheSharedArm:
    def test_the_flag_is_separate_from_g2s(self, monkeypatch):
        """They share one arm and one re-roll — that is a MECHANISM decision. #162 still
        requires each flag to gate its trigger independently, so either can ship alone."""
        # DEFAULT ON since the close-out, so the off-path needs saying explicitly.
        monkeypatch.setenv("EURA_O2_CONTRADICTION_REROLL", "off")
        monkeypatch.setenv("EURA_G2_INVENTION_REROLL", "1")
        pc.set_turn_observation(said="do dark jeans work for a funeral", owns=["black cargos"])
        pc.set_turn_memory()
        assert pc.PersonaClient._garment_truth_hits_impl("Yeah. Stick with the black cargos though, not jeans.") == []

    def test_o2_fires_on_the_same_arm(self, o2_on, monkeypatch):
        monkeypatch.setenv("EURA_G2_INVENTION_REROLL", "1")
        pc.set_turn_observation(said="do dark jeans work for a funeral", owns=["black cargos"])
        pc.set_turn_memory()
        trigger, rows = pc.PersonaClient._garment_truth_hits_impl(
            "Yeah. Stick with the black cargos though, not jeans."
        )
        assert trigger == "contradiction" and rows

    def test_invention_outranks_contradiction(self, o2_on, monkeypatch):
        """A turn that names a garment he does not have is wrong about the WORLD; a turn that
        contradicts itself is wrong about its own position. On a turn where both fire the
        invention constraint also quotes the real wardrobe back, so ordering costs O2 nothing."""
        monkeypatch.setenv("EURA_G2_INVENTION_REROLL", "1")
        pc.set_turn_observation(said="do dark jeans work", owns=["black cargos"])
        pc.set_turn_memory()
        trigger, _ = pc.PersonaClient._garment_truth_hits_impl("Yeah. Wear your boots though, not jeans.")
        assert trigger == "invention"


class TestThePostChainGuard:
    """The round's one unavoidable do-not-modify touch, in the shape of the calls beside it."""

    SAID = "do dark jeans work for a funeral"

    def test_a_stage_that_introduces_one_is_reverted(self):
        before = "Dark jeans are fine here."
        after = "Yeah. Stick with the black cargos though, not jeans."
        assert _rw.preserve_consistency(before, after, "test_stage", self.SAID) == before

    def test_a_stage_that_changes_nothing_is_left_alone(self):
        before = after = "Dark trousers, white shirt, black shoes."
        assert _rw.preserve_consistency(before, after, "test_stage", self.SAID) == after

    def test_a_turn_that_arrived_contradicting_is_NOT_reverted(self):
        """ONLY INTRODUCTIONS ARE REFUSED. A turn that arrived contradicting itself is the
        gate's problem and the gate is counting it; reverting here would hide it."""
        bad = "Yeah. Stick with the black cargos though, not jeans."
        assert _rw.preserve_consistency(bad, bad, "test_stage", self.SAID) == bad

    def test_the_guard_counts_what_it_does(self):
        before = _rw.CONSISTENCY_GUARD_STATS["reverted"]
        _rw.preserve_consistency(
            "Dark jeans are fine here.",
            "Yeah. Stick with the black cargos though, not jeans.",
            "test_stage",
            self.SAID,
        )
        assert _rw.CONSISTENCY_GUARD_STATS["reverted"] == before + 1

    def test_it_never_raises(self):
        for a, b in ((None, None), ("", ""), (None, "x"), ("x", None)):
            _rw.preserve_consistency(a, b, "s", "said")

    def test_every_chain_stage_is_guarded(self):
        """The wiring, asserted: a stage added later without the guard is the hole this closes."""
        src = (_REPO / "backend" / "controller" / "mira_controller.py").read_text()
        assert src.count("_rw.preserve_consistency(") == src.count("_rw.note_stage("), (
            "a rewrite stage runs without the consistency guard"
        )


def test_contradictions_reports_which_shape_fired():
    """One trigger for the caller, three shapes underneath, and the label says which."""
    out = contradictions("Nothing. Everything you need is already there. Black shoes are the one gap.", "")
    assert out and out[0].startswith("completeness:")


class TestI4TheSelfCollisionGuard:
    """`lock_repeated` shipped "That's the base already. … and that's the base" — a SWAP pattern
    colliding with its own output. Visible to a user on the first read and invisible to every
    gate in the stack, because each gate asks whether the sentence is TRUE and this one is.
    """

    BEFORE = "That's the base already. Add a belt and you're set."
    AFTER = "That's the base already. Add a belt and that's the base."

    def test_the_wave_instance_is_reverted(self):
        assert _rw.preserve_no_self_collision(self.BEFORE, self.AFTER, "swap") == self.BEFORE

    def test_generic_rather_than_pattern_matched(self):
        """Hardcoding "that's the base" would fix the one instance the wave found and none of
        the next ones. `_PHRASE_SWAP_PATTERNS` is a list that grows, and any entry can collide
        with text that already contains its replacement."""
        before = "Swap the hoodie for the chore coat and you're done."
        after = "Swap the hoodie for the chore coat and swap the hoodie."
        assert _rw.preserve_no_self_collision(before, after, "swap") == before

    @pytest.mark.parametrize(
        "text",
        [
            "Dark trousers, a clean flannel, and your sharpest boots for the dinner tonight.",
            "One of the things I would change is one of the shoes.",
            "Navy blazer, grey trousers, brown loafers. That works for it.",
        ],
    )
    def test_ordinary_english_is_untouched(self, text):
        """A three-word floor is only safe because a span of pure function words does not
        count. "One of the" twice in one sentence must not revert a working stage."""
        assert _rw.preserve_no_self_collision(text, text, "s") == text

    def test_it_reverts_nothing_across_the_archive(self):
        """THE FALSE-POSITIVE RATE, measured rather than asserted: 0 of 4,584 recorded stage
        applications. The guard is built against a defect seen once, in a wave, whose local
        archive rate is zero — and this is what stops it costing anything meanwhile."""
        runs = _REPO / "harness" / "runs"
        # harness/runs/ is gitignored bar a .gitkeep, so CI has the directory and no archive.
        if not any(runs.glob("*/run.json")):
            pytest.skip("no local archive")
        examined = 0
        fires = []
        for d in runs.iterdir():
            rj = d / "run.json"
            if not rj.exists():
                continue
            try:
                turns = json.load(open(rj)).get("turns") or []
            except Exception:  # noqa: BLE001
                continue
            for t in turns:
                for st in (t.get("rewrite") or {}).get("stages") or []:
                    b, a = st.get("before"), st.get("after")
                    if b is None or a is None:
                        continue
                    examined += 1
                    if _rw.preserve_no_self_collision(b, a, st.get("stage") or "") != a:
                        fires.append((st.get("stage"), a[:90]))
        assert examined > 1000, f"only {examined} stage applications — the archive moved"
        assert not fires, f"the collision guard would revert working stages: {fires[:3]}"

    def test_every_chain_stage_is_guarded(self):
        src = (_REPO / "backend" / "controller" / "mira_controller.py").read_text()
        assert src.count("_rw.preserve_no_self_collision(") == src.count("_rw.note_stage("), (
            "a rewrite stage runs without the collision guard"
        )
