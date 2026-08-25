"""Every field the rewriter captures must survive the trip to the harness.

WHY THIS FILE EXISTS, and it is the only test here that matters.

`response_rewriter._blank_capture()` declares the fields the post-generation chain
records. `eura_mcp.diagnostics.rewrite_snapshot()` rebuilds that dict BY HAND on its way
out to the MCP — a hand-written projection of a hand-written schema, with nothing
holding the two in step.

On 2026-08-25 it forwarded thirteen of sixteen. The three it dropped:

    contradicted_rationale   J3/J4.  IN GATE_FIELDS.
    invented_third_party     J5, the bereavement harm gate.  IN GATE_FIELDS.
    repeated_acks            V1.  Reported, not gated.

`CoachScorecard.gate_failures()` reads GATE_FIELDS with `getattr(..., None)`. A field
that is never populated is always falsy, so two hard gates — one of them a harm gate —
passed every run they ever saw. Measured on one turn, on current main:

    the detector, called directly  ->  ['A thin chain would fill it nicely...']
    run.json T4 rewrite capture    ->  no `contradicted_rationale` key at all
    scorecard.json                 ->  contradicted_rationale [], gate PASS

The empty list was the dataclass default. It was not a measurement.

THAT IS WHY J4 SURVIVED THREE ROUNDS OF FIXES. The round-two `all()` -> `any()`
correction was real and it works. The probe that confirmed it called the detector
DIRECTLY, which is the one way of looking at this that bypasses the hole. Round three
recorded "J4 did not fire" — it fired, and nobody could see it.

A hand-built projection needs a machine to check it. This is the machine.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.response_rewriter import _blank_capture
from eura_mcp.diagnostics import rewrite_snapshot

#: Fields `rewrite_snapshot` adds that the capture does not carry. Reading the LLM call
#: rather than the rewriter chain, so their absence from `_blank_capture()` is correct.
_SNAPSHOT_ONLY = frozenset({"malformed_out", "llm_resp_chars", "llm_finish_reason"})


class TestEveryCapturedFieldSurvives:
    def test_the_not_captured_default_declares_every_capture_field(self):
        """The `captured: False` sentinel is what a reader gets when the chain never ran.
        A field missing HERE reads as "this turn has no such concept" rather than as
        "not applicable this turn", which is the same conflation one layer down."""
        missing = set(_blank_capture()) - set(rewrite_snapshot())
        assert not missing, f"rewrite_snapshot()'s default drops: {sorted(missing)}"

    def test_the_populated_return_forwards_every_capture_field(self, monkeypatch):
        """The live path. Stubs a fully-populated capture so this asserts the PROJECTION
        rather than whether some detector happened to fire."""
        from controller import response_rewriter as rw

        cap = _blank_capture()
        cap["captured"] = True
        for key, value in cap.items():
            if isinstance(value, list) and key != "stages":
                cap[key] = [f"sentinel::{key}"]
        monkeypatch.setattr(rw, "rewrite_capture", lambda: cap)

        out = rewrite_snapshot()
        assert out["captured"] is True
        for key, value in cap.items():
            if not isinstance(value, list) or key == "stages":
                continue
            assert key in out, f"rewrite_snapshot() drops {key!r} on the populated path"
            assert out[key] == [f"sentinel::{key}"], f"{key!r} arrived changed: {out[key]!r}"

    def test_the_snapshot_adds_nothing_undeclared_except_its_own_three(self):
        """The other direction. A field the snapshot invents is a field no capture will
        ever fill, which is how a gate comes to read a key that is always empty."""
        extra = set(rewrite_snapshot()) - set(_blank_capture()) - _SNAPSHOT_ONLY
        assert not extra, f"rewrite_snapshot() invents: {sorted(extra)}"


def _populated_snapshot(monkeypatch) -> dict:
    """`rewrite_snapshot()` over a fully-populated capture.

    The three named tests below use THIS rather than the bare call, because the bare
    call reads the `captured: False` default — and a field present in the default but
    dropped from the live return is exactly the half of the bug that shipped. A test
    that cannot fail on the real regression is worse than no test.
    """
    from controller import response_rewriter as rw

    cap = _blank_capture()
    cap["captured"] = True
    for key, value in cap.items():
        if isinstance(value, list) and key != "stages":
            cap[key] = [f"sentinel::{key}"]
    monkeypatch.setattr(rw, "rewrite_capture", lambda: cap)
    return rewrite_snapshot()


class TestTheThreeThatWereDropped:
    """Named individually so a future removal fails with the reason attached."""

    def test_contradicted_rationale_reaches_the_harness(self, monkeypatch):
        out = _populated_snapshot(monkeypatch)
        assert out.get("contradicted_rationale") == ["sentinel::contradicted_rationale"]

    def test_invented_third_party_reaches_the_harness(self, monkeypatch):
        """The bereavement harm gate. The gender of a dead relative is not a detail to
        be wrong about, and this is the only channel that can say it was."""
        out = _populated_snapshot(monkeypatch)
        assert out.get("invented_third_party") == ["sentinel::invented_third_party"]

    def test_repeated_acks_reaches_the_harness(self, monkeypatch):
        out = _populated_snapshot(monkeypatch)
        assert out.get("repeated_acks") == ["sentinel::repeated_acks"]
