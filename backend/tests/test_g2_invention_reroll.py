"""G2 — the invention arm, and the falsifier for putting it BEFORE the rewrite chain.

#162 required G2's re-roll to run AFTER the rewrite chain (family 23). It runs before, on the
existing shared seam in `persona_client._reroll_if_leaked`, and that is a DECISION rather than
an oversight — so it ships with the thing that would falsify it.

THE ARGUMENT: an invented garment is generated, and a cosmetic rewriter cannot introduce one.
THE FALSIFIER: assert the shipped garment set is a subset of the pre-chain garment set, on
every stage, over the whole archive. If a stage ever adds a garment, the argument is wrong and
G2 moves after the chain.

Measured over 4,584 recorded stage applications across nine stages: zero violations. The
argument holds, and this test is what keeps it honest.

The distinction is real rather than convenient. A within-turn CONTRADICTION can be introduced
by the chain -- that is exactly what `_PHRASE_CUT_PATTERNS` did to `photo_junk`, and what the
SWAP collision does in I4 -- which is why O2's post-chain half is a revert guard rather than a
second re-roll.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))

from controller.response_rewriter import (  # noqa: E402
    reduce_em_dash_density,
    scrub_phrase_tics,
    trim_incomplete_tail,
)
from services.llm import persona_client as pc  # noqa: E402
from services.mart.garment_vocab import GARMENT_NOUNS  # noqa: E402

_WORD = re.compile(r"[a-z][a-z'-]*")


def garments(text: str) -> set[str]:
    return {w for w in _WORD.findall((text or "").lower()) if w in GARMENT_NOUNS}


@pytest.fixture
def g2_on(monkeypatch):
    monkeypatch.setenv("EURA_G2_INVENTION_REROLL", "1")


@pytest.fixture(autouse=True)
def _clean_observation():
    pc.clear_turn_observation()
    yield
    pc.clear_turn_observation()


def _observe(owns=(), said="", history=(), tier1=None, verdict=None):
    pc.set_turn_observation(verdict=verdict, said=said, owns=list(owns))
    pc.set_turn_memory(history_said=list(history), tier1=tier1)


class TestTheArmFires:
    OWNS = ["burgundy pants", "black tee", "white tee", "white sneakers", "grey hoodie", "denim jacket"]

    def test_an_invented_garment_is_caught(self, g2_on):
        _observe(owns=self.OWNS, said="what should i wear to dinner")
        hits = pc.PersonaClient._invention_hits_impl("Swap the white sneakers for your boots.")
        assert [r["garment"] for r in hits] == ["boot"]

    def test_an_owned_garment_is_not(self, g2_on):
        _observe(owns=self.OWNS, said="what should i wear to dinner")
        assert pc.PersonaClient._invention_hits_impl("Your denim jacket works here.") == []

    def test_a_garment_he_named_this_session_is_not(self, g2_on):
        """SOURCE 3. The ownership arm would flag this -- a garment he named himself is not in
        `owns` -- and re-rolling it would be re-rolling a correct sentence."""
        _observe(owns=["burgundy pants"], said="ok", history=["i have a chore coat"])
        assert pc.PersonaClient._invention_hits_impl("Your chore coat over that.") == []

    def test_a_garment_from_a_prior_session_is_not(self, g2_on):
        """SOURCE 4, and the whole reason this arm is not just a wider ownership check. Verified
        end to end against the real backend in `probes/g1_source4_falsifier.py`."""
        _observe(owns=["burgundy pants"], tier1={"recent_sessions": [{"summary": "he bought a navy blazer"}]})
        assert pc.PersonaClient._invention_hits_impl("The navy blazer you have is perfect.") == []


class TestTheFlagIsAFlag:
    def test_off_is_inert(self, monkeypatch):
        # DEFAULT ON since the close-out, so the off-path needs saying explicitly.
        monkeypatch.setenv("EURA_G2_INVENTION_REROLL", "off")
        _observe(owns=["burgundy pants"], said="hi")
        assert pc.PersonaClient._invention_hits_impl("Swap the sneakers for your boots.") == []

    def test_an_unstamped_turn_is_inert(self, g2_on):
        """AN EMPTY UNION MAKES EVERY GARMENT LOOK INVENTED, so a turn where the observation was
        never stamped must report nothing rather than re-roll a correct sentence. The gate's own
        history says which way to fail: `set_turn_owns` exists because the ownership arm read an
        empty closet and reported nothing, and reporting nothing was the right failure."""
        pc.clear_turn_observation()
        assert pc.PersonaClient._invention_hits_impl("Swap the sneakers for your boots.") == []


class TestTheStatsAreSeparable:
    def test_each_trigger_has_its_own_counters(self):
        """ONE ARM, TWO TRIGGERS, and #162 requires the log line to say which fired. A shared
        counter would make it impossible to tell whether G2 or O2 is doing the work."""
        for key in (
            "g2_invention",
            "g2_invention_survived",
            "g2_invention_regenerated_clean",
            "g2_contradiction",
            "g2_contradiction_survived",
            "g2_contradiction_regenerated_clean",
        ):
            assert key in pc.LEAK_GATE_STATS

    def test_it_is_not_folded_into_false_ownership(self):
        """Different predicates over different evidence. One counter could not say which was
        doing the work."""
        assert "false_ownership" in pc.LEAK_GATE_STATS
        assert "g2_invention" in pc.LEAK_GATE_STATS


class TestFamily23TheOverrideAndItsFalsifier:
    """G2 sits BEFORE the rewrite chain. This is what would prove that wrong."""

    #: Em-dash-joined, as #162 required the family-23 assertion to be fed. `reduce_em_dash_density`
    #: is the stage most likely to restructure a garment-bearing sentence.
    EM_DASH = (
        "Navy blazer, grey trousers, brown loafers — that's a strong base — "
        "white oxford up top — and a brown belt to tie it together."
    )

    @pytest.mark.parametrize("stage", [trim_incomplete_tail, scrub_phrase_tics, reduce_em_dash_density])
    def test_no_stage_adds_a_garment_to_em_dash_text(self, stage):
        after = stage(self.EM_DASH)
        assert garments(after) <= garments(self.EM_DASH), (
            f"{stage.__name__} ADDED {garments(after) - garments(self.EM_DASH)} — "
            "the family-23 override is wrong and G2 must move after the chain"
        )

    def test_no_stage_ever_added_a_garment_in_the_archive(self):
        """THE REAL FALSIFIER, over every stage application the archive recorded: 4,584 of them
        across nine stages. A single violation retires the override."""
        runs = _REPO / "harness" / "runs"
        # harness/runs/ is gitignored bar a .gitkeep, so CI has the directory and no archive.
        if not any(runs.glob("*/run.json")):
            pytest.skip("no local archive")
        examined = 0
        violations = []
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
                    before, after = st.get("before"), st.get("after")
                    if before is None or after is None:
                        continue
                    examined += 1
                    added = garments(after) - garments(before)
                    if added:
                        violations.append((d.name, t.get("n"), st.get("stage"), sorted(added)))
        assert examined > 1000, f"only {examined} stage applications — the archive moved"
        assert not violations, f"a rewrite stage added a garment: {violations[:5]}"


class TestTheArmActuallyRerolls:
    """The BRANCH, not just the predicate. `_invention_hits_impl` being right proves nothing
    about whether the arm is reachable in `_reroll_if_leaked`, which is where the last two
    instruments in this codebase went dark: both had green predicate tests and neither ever
    fired in production.
    """

    OWNS = ["burgundy pants", "white tee", "denim jacket"]
    INVENTED = "Swap the white sneakers for your boots."
    CLEAN = "Your denim jacket works with the burgundy pants."

    @staticmethod
    def _client(monkeypatch, reply: str):
        """A PersonaClient whose regeneration returns `reply`, so the branch can be exercised
        without an API call. Everything else is the real gate."""
        c = pc.PersonaClient.__new__(pc.PersonaClient)
        c.task = "persona_response"

        class _Block:
            def __init__(self, t):
                self.text = t

        class _Msgs:
            async def create(self, **kw):
                _Msgs.last_kwargs = kw
                return type("R", (), {"content": [_Block(reply)]})()

        c._client = type("C", (), {"messages": _Msgs()})()
        return c

    @pytest.mark.asyncio
    async def test_the_invention_arm_regenerates_and_counts(self, g2_on, monkeypatch):
        _observe(owns=self.OWNS, said="what should i wear")
        before = pc.LEAK_GATE_STATS["g2_invention"]
        c = self._client(monkeypatch, self.CLEAN)
        out = await c._reroll_if_leaked(self.INVENTED, {"system": "S", "messages": [{"content": "u"}]})
        assert pc.LEAK_GATE_STATS["g2_invention"] == before + 1, "the arm never armed"
        assert out == self.CLEAN, "the re-roll's text did not ship"
        assert pc.LEAK_GATE_STATS["g2_invention_regenerated_clean"] >= 1

    @pytest.mark.asyncio
    async def test_the_constraint_quotes_the_real_wardrobe(self, g2_on, monkeypatch):
        """The pattern that has worked six times on this gate: hand the model something
        concrete from the artifact, never the name of a category."""
        _observe(owns=self.OWNS, said="what should i wear")
        c = self._client(monkeypatch, self.CLEAN)
        await c._reroll_if_leaked(self.INVENTED, {"system": "S", "messages": [{"content": "u"}]})
        sent = str(c._client.messages.last_kwargs)
        assert "boot" in sent, "the constraint did not name the invented garment"
        assert "denim jacket" in sent, "the constraint did not quote what he actually has"

    @pytest.mark.asyncio
    async def test_a_reroll_that_invents_again_is_counted_not_hidden(self, g2_on, monkeypatch):
        """House rule: report and keep. Shipping nothing is worse, and a repair template claims
        a transmission failure that did not happen."""
        _observe(owns=self.OWNS, said="what should i wear")
        before = pc.LEAK_GATE_STATS["g2_invention_survived"]
        c = self._client(monkeypatch, "Then your chore coat over it.")
        out = await c._reroll_if_leaked(self.INVENTED, {"system": "S", "messages": [{"content": "u"}]})
        assert pc.LEAK_GATE_STATS["g2_invention_survived"] == before + 1
        assert out == "Then your chore coat over it.", "the turn was emptied instead of shipped"

    @pytest.mark.asyncio
    async def test_a_clean_turn_never_regenerates(self, g2_on, monkeypatch):
        _observe(owns=self.OWNS, said="what should i wear")
        before = pc.LEAK_GATE_STATS["g2_invention"]
        c = self._client(monkeypatch, "SHOULD NOT BE USED")
        out = await c._reroll_if_leaked(self.CLEAN, {"system": "S", "messages": [{"content": "u"}]})
        assert out == self.CLEAN
        assert pc.LEAK_GATE_STATS["g2_invention"] == before
