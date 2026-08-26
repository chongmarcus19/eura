"""`run_coach(dry_run=True)` — the validate half, without the spend half.

WHY THIS EXISTS. `run_coach` checks its arguments and then boots an EC2 instance, and until this
flag there was no way to reach the first without paying for the second. On 2026-08-26 a unit test
written to confirm nine new packs were reachable called it expecting a validation error, did not
get one — a registered pack passes the check, and none of those packs bound a persona — and fired
NINE detached runs at the box. They died in argparse on `main`, which did not have the packs, so
nothing was spent. Against a branch that HAD them it would have been nine full coaching runs, one
of them with commerce on.

An AST gate in test_wave2_packs.py stops that one file calling the door. This makes the door
answerable instead, which is the general fix: anything that wants to know whether a call is
well-formed asks with dry_run=True.
"""

from __future__ import annotations

import pytest

from harness.coach_drive import PACKS
from harness.remote_mcp.server import run_coach

WAVE_2 = (
    "finding_your_style",
    "trend_literacy",
    "find_me_pieces",
    "post_purchase_doubt",
    "rejects_taste",
    "rushed_user",
    "monosyllabic",
    "interrupts",
    "life_transition_solo",
)


def test_a_dry_run_reports_what_would_fire_and_says_nothing_ran():
    out = run_coach(pack="shop_live", persona="smoke_jordan", shop="on", dry_run=True)
    assert out["dry_run"] is True
    w = out["would_run"]
    assert w["pack"] == "shop_live" and w["shop"] == "on"
    assert w["turns"] == len(PACKS["shop_live"]["replies"])  # a pack owns its length
    assert "nothing spent" in out["note"]


def test_a_dry_run_never_touches_the_instance():
    """The guard that matters. Asserted by making every EC2 entry point explode: if the flag ever
    stops short-circuiting before them, this fails loudly instead of quietly costing money."""
    import harness.remote_mcp.server as srv

    def _boom(*a, **k):  # noqa: ANN002, ANN003
        raise AssertionError("dry_run reached the EC2 layer")

    orig_start, orig_cfg = srv.ec2_lifecycle.start, srv._cfg
    srv.ec2_lifecycle.start = _boom
    srv._cfg = _boom
    try:
        for name in WAVE_2:
            persona = PACKS[name].get("persona") or "smoke_jordan"
            assert run_coach(pack=name, persona=persona, dry_run=True)["dry_run"] is True
    finally:
        srv.ec2_lifecycle.start, srv._cfg = orig_start, orig_cfg


@pytest.mark.parametrize(
    "kwargs,fragment",
    [
        ({"shop": "maybe"}, "shop must be"),
        ({"shop_async": "later"}, "shop_async must be"),
        ({"server": "nope"}, "server must be"),
        ({"pack": "__no_such_pack__"}, "unknown pack"),
        ({"server": "sandbox", "shop_async": "deferred"}, "sandbox_coach has no such argument"),
    ],
)
def test_every_validation_error_is_reachable_without_booting_the_box(kwargs, fragment):
    """The point of the flag: these checks are the cheap half and were unreachable on their own."""
    out = run_coach(dry_run=True, **kwargs)
    assert fragment in out["error"]


def test_a_bound_pack_reports_its_persona_requirement_in_a_dry_run():
    """The exact collision CD hit by firing at it: what_do_you_know refused smoke_jordan. A dry run
    now answers that question for free instead of by starting a machine."""
    out = run_coach(pack="what_do_you_know", persona="smoke_jordan", dry_run=True)
    assert "requires --persona old_money" in out["error"]


def test_every_bound_pack_passes_a_dry_run_against_its_own_persona():
    """The binding map is only useful if it is self-consistent — a pack bound to a persona that
    its own validator then rejects would be unrunnable and nobody would find out until a wave."""
    for name, spec in PACKS.items():
        bound = spec.get("persona")
        if not bound:
            continue
        out = run_coach(pack=name, persona=bound, dry_run=True)
        assert out.get("dry_run") is True, f"{name} cannot run against its own binding: {out}"


def test_finding_your_style_is_bound_and_life_transition_solo_is_not():
    """CD's question, answered in a gate rather than in prose. finding_your_style puts his CURRENT
    DEFAULT in his mouth — an owned-wardrobe claim the seeded closet has to agree with, which is
    the what_do_you_know shape. life_transition_solo introduces a garment she has NEVER seen, which
    is the heard-item path and is coherent against any closet. A pack needs a binding only when the
    seeded state must already agree with the user's words."""
    assert PACKS["finding_your_style"]["persona"] == "rugged_casual"
    assert not PACKS["life_transition_solo"].get("persona")
    assert "never worn" in " ".join(PACKS["life_transition_solo"]["replies"]).lower()
