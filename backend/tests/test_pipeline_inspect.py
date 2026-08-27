"""Tests for the stage-by-stage reasoner debugger (board #517).

The renderers are tested against a REAL VerdictArtifact built from the real schema, not a mock. A
debugger asserted against a hand-written stub passes forever while the schema drifts underneath it —
which is the exact failure the debugger exists to catch.

The cache tests matter more than they look: the whole tool rests on "all five stages came from ONE
run". If the key is too loose a stage answers a question it was never asked, and the person reading
the output has no way to tell.
"""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from board_mcp import pipeline_inspect as P
from eura_mcp.profiles import resolve_user_id
from services.reasoner import schema as S


def _mechanics():
    note = S.MechanicNote(assessment="fine", status="working")
    return S.Mechanics(proportion=note, color=note, fit=note, layering=note)


def _situation(occasion_fit="on", **kw):
    return S.SituationBlock(occasion_fit=occasion_fit, what_clashes="", bridge="", **kw)


def _artifact(*, breaks=(), occasion_fit="on", disposition="yes"):
    """A real artifact, assembled through the real dataclasses."""
    return S.VerdictArtifact(
        artifact_id="a1",
        session_id="s",
        turn_index=0,
        created_ts="2026-08-02T00:00:00Z",
        endpoint="inspect",
        subject=S.SubjectBlock(subject_type="worn_outfit", provenance="camera", raw_ref=S.RawRef()),
        diet_audit=S.DietAudit(),
        derived=S.DerivedBlock(disposition=disposition),
        verdict_block=S.VerdictBlock(
            direction_read="smart casual",
            aesthetic=["classic"],
            intent="drinks",
            whats_carrying_it="the palette",
            mechanics=_mechanics(),
            occasion_read="reads business-adjacent",
            occasion_floor="business_casual",
            verdict=S.VerdictInner(judgment="clean build"),
            breaks=list(breaks),
        ),
        situation_block=_situation(occasion_fit),
        fit_block=S.FitBlock(
            direction_alignment=S.DirectionAlignment(aligned="on_lane"),
            fixes=[
                S.Fix(
                    rank=1,
                    addresses_break_id=None,
                    fix="swap to a straight trouser",
                    taste_direction="neutral",
                    source="general",
                )
            ],
        ),
        phase_runs=[
            S.PhaseRun(
                phase="verdict",
                model="m",
                prompt_version="v",
                latency_ms=20609,
                tokens_in=0,
                tokens_out=0,
            )
        ],
    )


def test_the_call_shows_the_inputs_that_produced_it():
    """The whole point of THE CALL's rendering: a surprising verdict must be traceable to the layer
    that caused it. A bare disposition string would leave that unanswerable."""
    out = P.render_call(_artifact(occasion_fit="off", disposition="no"))
    assert out["call"] == "no"
    assert out["derived_from"]["occasion_fit (THE ROOM)"] == "off"
    assert out["derived_from"]["worst_break_severity (THE READ)"] == "none"
    assert out["timings"]["THE READ"] == "20609ms"


def test_break_severity_reports_the_worst_not_the_first():
    """A minor break listed ahead of a major one must not mask it — THE CALL floors on the worst."""
    breaks = [
        S.Break(id="b1", mechanic="color", what="x", severity="minor"),
        S.Break(id="b2", mechanic="fit", what="y", severity="major"),
    ]
    out = P.render_call(_artifact(breaks=breaks))
    assert out["derived_from"]["worst_break_severity (THE READ)"] == "major"
    assert out["derived_from"]["break_count"] == 2


def test_zero_breaks_reads_as_none_not_as_missing():
    """#517: zero breaks is a real state, not an absent one. It must render as "none" so the reader
    can tell "she found nothing wrong" apart from "the layer failed to emit"."""
    out = P.render_call(_artifact(breaks=()))
    assert out["derived_from"]["worst_break_severity (THE READ)"] == "none"
    assert out["derived_from"]["break_count"] == 0


def test_taste_renders_fixes_with_their_provenance():
    """A fix without its source cannot be audited — closet-sourced and general advice look identical
    on the page, and that distinction is the whole taste claim."""
    out = P.render_taste(_artifact())
    assert out["fixes"][0]["fix"] == "swap to a straight trouser"
    assert out["fixes"][0]["source"] == "general"


def test_taste_reports_a_missing_fit_block_instead_of_raising():
    art = _artifact()
    art.fit_block = None
    assert "error" in P.render_taste(art)


def _fake_ab():
    class _AB:
        perception_d = {"garments": [{"role": "top"}], "palette": ["navy"], "framing": {}}
        verdict_d = {"verdict": {"judgment": "j"}, "breaks": [], "mechanics": {}}
        situation = _situation(context_used="dinner")

    return _AB()


def test_observation_carries_no_judgment_fields():
    """OBSERVATION is taste-blind by contract. If a judgement field ever appears in its rendering,
    the layer boundary has leaked and the debugger would be hiding it."""
    out = P.render_observation(_fake_ab())
    assert set(out) == {"stage", "owns", "garments", "palette", "framing"}


def test_read_surfaces_what_is_working_not_only_what_is_broken():
    """#517's correction, pinned: THE READ is not a fault-finder. If a future edit reduces its
    rendering to breaks, this fails."""
    out = P.render_read(_fake_ab())
    for positive in ("whats_carrying_it", "judgment", "mechanics", "direction_read"):
        assert positive in out


def test_room_surfaces_the_defer_and_ask_fields():
    out = P.render_room(_fake_ab())
    assert "needs_clarification" in out and "clarifying_question" in out
    assert out["context_used"] == "dinner"


# --- cache keying: the guarantee that all five stages describe ONE run ---


@pytest.fixture(autouse=True)
def _clear_caches():
    P._ab_cache.clear()
    P._art_cache.clear()
    yield
    P._ab_cache.clear()
    P._art_cache.clear()


def _run_ab_with_counter(monkeypatch):
    calls = []

    async def fake_run_ab(image_bytes, subject, verdict_model=None, **_):
        calls.append(subject)
        return _fake_ab()

    monkeypatch.setattr("services.reasoner.run_ab", fake_run_ab)
    return calls


def test_same_question_reuses_one_run(monkeypatch):
    calls = _run_ab_with_counter(monkeypatch)
    for _ in range(3):
        asyncio.run(P._run_ab(b"img", "drinks", "9C", ["said"]))
    assert len(calls) == 1, "inspecting three stages must not cost three pipeline runs"


@pytest.mark.parametrize(
    "changed",
    [
        (b"other", "drinks", "9C", ["said"]),
        (b"img", "a wedding", "9C", ["said"]),
        (b"img", "drinks", "28C", ["said"]),
        (b"img", "drinks", "9C", ["something else"]),
    ],
    ids=["image", "occasion", "weather", "conversation"],
)
def test_any_changed_input_forces_a_fresh_run(monkeypatch, changed):
    """A stale answer to a changed question is the one thing a debugger must never do. Every input
    that can move a layer's output has to be in the key."""
    calls = _run_ab_with_counter(monkeypatch)
    asyncio.run(P._run_ab(b"img", "drinks", "9C", ["said"]))
    asyncio.run(P._run_ab(*changed))
    assert len(calls) == 2


def test_conversation_reaches_the_subject_block(monkeypatch):
    """(e)'s input has to actually arrive at THE ROOM — passing `said` and having it dropped in the
    subject would silently make the situational-context feature untestable from here."""
    calls = _run_ab_with_counter(monkeypatch)
    asyncio.run(P._run_ab(b"img", "drinks", "9C", ["I want to look less corporate"]))
    assert calls[0].situational_context == ["I want to look less corporate"]
    assert calls[0].occasion == "drinks" and calls[0].weather == "9C"


def test_taste_is_keyed_on_the_user(monkeypatch):
    """The same photo genuinely produces different taste output per person. If user_id were absent
    from the key, a two-user comparison — the sharpest calibration move available — would return the
    first user's answer twice and look like proof that taste does nothing."""
    _run_ab_with_counter(monkeypatch)
    seen = []

    async def fake_run_c(ab, **kw):
        seen.append(kw["user_id"])
        return _artifact()

    monkeypatch.setattr("services.reasoner.run_c", fake_run_c)
    asyncio.run(P._run_full(b"img", "user-a", "drinks", None, None))
    asyncio.run(P._run_full(b"img", "user-b", "drinks", None, None))
    asyncio.run(P._run_full(b"img", "user-a", "drinks", None, None))

    # RESOLVED ids, not the strings passed in (board #698). _run_full now runs user_id through
    # resolve_user_id above the cache key, so a slug and its UUID address ONE cached run instead of
    # paying for two identical ~35s runs. This test asserts the PROPERTY it always asserted — two
    # users are two runs, a repeat is a cache hit — rather than the spelling of the id, which is no
    # longer the thing that matters.
    assert seen == [resolve_user_id("user-a"), resolve_user_id("user-b")], "per-user keying broken"
    assert seen[0] != seen[1], "two users must not collapse onto one cache entry"


def test_missing_image_names_both_places_it_looked(monkeypatch):
    monkeypatch.setattr(P, "_BACKEND", Path("nonexistent"))
    with pytest.raises(FileNotFoundError) as e:
        P.load_image("no_such_photo")
    assert "no_such_photo" in str(e.value)


def test_the_coaching_stage_reports_how_long_the_line_took():
    """The four reasoner phases have always reported their own latency; this one — the only
    stage downstream of THE CALL, and a second LLM call rather than arithmetic — reported
    none. An audit could say how long she took to LOOK and not how long she took to TALK.

    Source-level: the live path needs OPENAI + ANTHROPIC + DB, and what is being guarded is a
    field's presence in a return dict.
    """
    import ast
    from pathlib import Path

    src = (Path(__file__).parent.parent / "board_mcp" / "pipeline_inspect.py").read_text(encoding="utf-8")
    ast.parse(src)
    assert '"coaching_ms": coaching_ms' in src
    # The timer must WRAP the narration and nothing else — a clock started before _run_full
    # would report the reasoner's time again under a name that says it is the coaching's.
    assert src.index("_t_coach = time.monotonic()") > src.index("art = await _run_full(")
    assert src.index("_t_coach = time.monotonic()") < src.index("spoken = await controller._narrate_rating_coaching(")
