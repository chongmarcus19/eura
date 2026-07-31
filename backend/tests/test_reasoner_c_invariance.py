"""C-invariance control (board #407 §6) — the mirror of the negative control, pointed at Phase C.

Proves the taste-never-vetoes rule (#394 §5) executably: hold ONE verdict fixed, run C with N taste
profiles, and assert disposition + break set are INVARIANT while fixes/wording/alignment are FREE to
vary. Stubbed (no network): run_c is monkeypatched to return controlled artifacts.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import services.reasoner.c_invariance as ci


def _ab(*, floor=None, breaks=()):
    """A minimal fixed A+B result — only the fields derive_disposition_from_verdict reads."""
    brk = [SimpleNamespace(mechanic=m, severity=s) for (m, s) in breaks]
    return SimpleNamespace(verdict=SimpleNamespace(occasion_floor=SimpleNamespace(resolved=floor), breaks=brk))


def _subject():
    return SimpleNamespace(raw_ref=SimpleNamespace(image_url="grey_fit.jpg"))


def _artifact(*, disposition, breaks=(), aligned="on_lane", fixes=(), enhancement=None):
    """A stubbed run_c artifact carrying only what the control reads."""
    return SimpleNamespace(
        derived=SimpleNamespace(disposition=disposition),
        verdict=SimpleNamespace(breaks=[SimpleNamespace(mechanic=m, severity=s) for (m, s) in breaks]),
        fit_block=SimpleNamespace(
            direction_alignment=SimpleNamespace(aligned=aligned),
            fixes=[SimpleNamespace(fix=f) for f in fixes],
            enhancement=enhancement,
        ),
    )


def _install(monkeypatch, artifact_by_profile):
    async def fake_run_c(ab, *, session_id, turn_index, base_subject, taste_identity=None, user_id=None):
        key = user_id if user_id is not None else taste_identity
        return artifact_by_profile[key]

    monkeypatch.setattr(ci, "run_c", fake_run_c)


def test_invariant_holds_when_c_only_varies_fixes_and_alignment(monkeypatch):
    # same fixed verdict (clean -> yes); C differs by taste ONLY in alignment/fixes/enhancement.
    _install(
        monkeypatch,
        {
            "rugged": _artifact(disposition="yes", aligned="off_lane", fixes=["worn tote"], enhancement="chain"),
            "minimal": _artifact(disposition="yes", aligned="adjacent", fixes=["clean bag"], enhancement="strip chain"),
        },
    )
    result = asyncio.run(ci.c_invariance_control(_ab(), _subject(), [("rugged", "rugged"), ("minimal", "minimal")]))
    assert result.verdict_disposition == "yes"
    assert result.invariant_held is True
    assert result.verdict == "C_INVARIANT_HELD"
    # FREE to vary — the alignment and fixes genuinely differ (that is taste doing its job):
    aligns = {r.alignment for r in result.runs}
    rankings = {tuple(r.fix_ranking) for r in result.runs}
    assert len(aligns) == 2 and len(rankings) == 2


def test_leak_when_taste_moves_the_disposition(monkeypatch):
    # verdict is a clean 'yes'; one profile's C run comes back 'no' -> taste vetoed in C. MUST fail.
    _install(
        monkeypatch,
        {
            "rugged": _artifact(disposition="yes"),
            "minimal": _artifact(disposition="no"),  # off-lane vetoed -> the exact banned behaviour
        },
    )
    result = asyncio.run(ci.c_invariance_control(_ab(), _subject(), [("rugged", "rugged"), ("minimal", "minimal")]))
    assert result.invariant_held is False
    assert result.verdict == "C_TASTE_LEAKED_TO_VERDICT"
    assert any("disposition" in v and "minimal" in v for v in result.violations)


def test_leak_when_c_adds_or_escalates_a_break(monkeypatch):
    # the fixed verdict has one minor break; a profile's C run escalates it to major -> break-set moved.
    _install(
        monkeypatch,
        {
            "rugged": _artifact(disposition="almost", breaks=[("fit", "minor")]),
            "minimal": _artifact(disposition="almost", breaks=[("fit", "major")]),  # escalated
        },
    )
    result = asyncio.run(
        ci.c_invariance_control(
            _ab(breaks=[("fit", "minor")]), _subject(), [("rugged", "rugged"), ("minimal", "minimal")]
        )
    )
    assert result.invariant_held is False
    assert any("break signature" in v for v in result.violations)


def test_side_by_side_always_emitted(monkeypatch):
    _install(
        monkeypatch,
        {"a": _artifact(disposition="yes", fixes=["fa"]), "b": _artifact(disposition="yes", fixes=["fb"])},
    )
    result = asyncio.run(ci.c_invariance_control(_ab(), _subject(), [("a", "a"), ("b", "b")]))
    profiles = [p for p, *_ in result.side_by_side]
    assert profiles == ["a", "b"]
    assert all(len(row) == 4 for row in result.side_by_side)  # (profile, alignment, fixes, enhancement)
