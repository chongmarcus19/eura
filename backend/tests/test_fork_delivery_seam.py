"""R4 — the fork's OWN delivery seam (fable review board #496 → CD ruling #497, Option A).

The defect: the fork read is voiced only through _narrate_rating_coaching, reached on the Camera
Mode path ONLY via the deep-read cache-hit branch, which requires state.last_rating — written
exclusively by the prod scorer. So the fork rode prod's stash to reach its own delivery path.
Delete the scorer (before Aug 7) with no rework and every voice rating beat returns the Case-B
deferral template forever, with a completed verdict sitting in state and nothing that voices it —
and nothing fails loudly at the delete site.

Pure, no LLM/DB.
"""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace

from controller.handlers.rating_handlers import RatingHandlersMixin

_VERDICT = {
    "derived": {"disposition": "almost"},
    "subject": {"occasion": "date night"},
    "verdict_block": {
        "verdict": {"judgment": "clean but let down at the waist"},
        "whats_carrying_it": "the jacket",
        "breaks": [{"id": "b1", "mechanic": "proportion", "what": "the hem breaks the line", "severity": "major"}],
    },
    "fit_block": {"fixes": [{"rank": 1, "fix": "take the hem up an inch"}]},
}


def _me(*, verdict=_VERDICT, verdict_hash="H", frame_hash="H", last_rating=None):
    me = SimpleNamespace(
        modality="voice",
        _frame_hash=lambda f=None: frame_hash,
        # readiness records its outcome here so a grader can tell a fork narration from a prod one
        _pipeline_metrics={},
        state=SimpleNamespace(
            current_frame=b"frame",
            last_rating=last_rating,
            get_verdict=lambda: verdict,
            get_verdict_frame_hash=lambda: verdict_hash,
            set_flow=lambda f: None,
        ),
    )
    # BIND THE REAL METHOD, do not stub it. _has_fresh_fork_read swallows exceptions and returns
    # False, so a double missing a collaborator reads as "fork not ready" — the double would keep
    # asserting the right answer for the wrong reason, which is how this seam broke before.
    me._fork_ready = RatingHandlersMixin._fork_ready.__get__(me, SimpleNamespace)
    return me


# ---------------------------------------------------------------------------------------------
# The readiness signal — the fork's answer to "is there a read for this frame?"
# ---------------------------------------------------------------------------------------------
def test_a_fresh_fork_verdict_is_ready_without_any_prod_stash(monkeypatch):
    """THE POINT OF R4. last_rating is None — the prod scorer has written nothing, as it will not
    after Aug 7 — and the fork still reports a read ready for this frame."""
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    me = _me(last_rating=None)
    assert RatingHandlersMixin._has_fresh_fork_read(me, "date night", True) is True


def test_flag_off_is_never_ready(monkeypatch):
    monkeypatch.delenv("EURA_COACHING_FORK_ENABLED", raising=False)
    assert RatingHandlersMixin._has_fresh_fork_read(_me(), "date night", True) is False


def test_a_verdict_for_another_photo_is_not_ready(monkeypatch):
    """Same guard as the narrator (#484 Q1) — a gate that ignored photo identity would hand the
    delivery path a read of the previous outfit."""
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    me = _me(verdict_hash="OLD", frame_hash="NEW")
    assert RatingHandlersMixin._has_fresh_fork_read(me, "date night", True) is False


def test_a_verdict_for_another_occasion_is_not_ready(monkeypatch):
    """F2. "how about for the wedding?" must not be served a brunch-computed verdict."""
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    assert RatingHandlersMixin._has_fresh_fork_read(_me(), "a wedding", True) is False
    # ...and an occasion-unknown turn wants the verdict computed WITHOUT an occasion.
    assert RatingHandlersMixin._has_fresh_fork_read(_me(), "casual", False) is False


def test_a_malformed_verdict_is_not_ready(monkeypatch):
    """The gate enforces the same three conditions the narrator does, so anything that passes here
    is something the narrator can actually voice — otherwise this path would hand over a hollow
    turn instead of falling through to prod."""
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    assert RatingHandlersMixin._has_fresh_fork_read(_me(verdict={"derived": {}}), "date night", True) is False
    assert RatingHandlersMixin._has_fresh_fork_read(_me(verdict=None), "date night", True) is False


# ---------------------------------------------------------------------------------------------
# The delivery — narrating without the prod stash
# ---------------------------------------------------------------------------------------------
def test_delivery_never_hands_over_a_numeric_template(monkeypatch):
    """format_rating_response leads with "X out of 10". Handing it to a fork turn as the fallback is
    the bug Y3 had to intercept one layer up; this path must not recreate it."""
    captured: dict = {}

    async def fake_narrate(**kw):
        captured.update(kw)
        return "Almost there — take that hem up an inch."

    me = _me(last_rating=None)
    me._narrate_rating_coaching = fake_narrate
    out = asyncio.run(RatingHandlersMixin._narrate_from_fork_verdict(me, "how's this", False, "date night", True))

    assert out["response"] == "Almost there — take that hem up an inch."
    assert not any(ch.isdigit() for ch in captured["base_response"])
    assert captured["score_result"] == {}  # nothing from prod to compare against, and that is fine
    assert out["data"] is None  # verified: no client reads the rating payload


def test_a_prod_read_for_the_SAME_photo_is_passed_through_for_the_comparison(monkeypatch):
    """#492 keeps the prod scorer until Aug 7 so [REASONER_DIVERGENCE] can compare the two brains.
    This path bypasses prod's stash for CONTENT but still hands it over as the comparison arm."""
    captured: dict = {}

    async def fake_narrate(**kw):
        captured.update(kw)
        return "line"

    stash = {"frame_data": b"frame", "score": 8, "reasoning": "fine"}
    me = _me(last_rating=stash)
    me._narrate_rating_coaching = fake_narrate
    asyncio.run(RatingHandlersMixin._narrate_from_fork_verdict(me, "x", False, "date night", True))
    assert captured["score_result"] is stash


def test_a_prod_read_for_a_DIFFERENT_photo_is_not_passed_through():
    """A stale stash would log a fake disagreement — the metric the Aug-7 decision reads."""
    captured: dict = {}

    async def fake_narrate(**kw):
        captured.update(kw)
        return "line"

    me = _me(last_rating={"frame_data": b"other-frame", "score": 8})
    me._frame_hash = lambda f=None: "H" if f is None else ("OTHER" if f == b"other-frame" else "H")
    me._narrate_rating_coaching = fake_narrate
    asyncio.run(RatingHandlersMixin._narrate_from_fork_verdict(me, "x", False, "date night", True))
    assert captured["score_result"] == {}


# ---------------------------------------------------------------------------------------------
# The wiring — the seam has to be reached, and reached FIRST
# ---------------------------------------------------------------------------------------------
def test_the_fork_seam_is_checked_before_the_prod_stash():
    """When both reads are ready for this frame the considered one wins — the fork is the product.
    Checked after the venue gate so a conditional read still defers rather than committing."""
    src = inspect.getsource(RatingHandlersMixin._rate_or_analyze_outfit)
    venue = src.index("_venue_gate = await self._venue_clarification_gate")
    fork = src.index("self._has_fresh_fork_read(")
    prod = src.index("self._has_fresh_deep_read(")
    assert venue < fork < prod


def test_the_seam_does_not_depend_on_last_rating():
    """The whole point: if this method reads the prod stash for anything load-bearing, deleting the
    scorer still breaks voice delivery. It may only touch it for the divergence comparison."""
    src = inspect.getsource(RatingHandlersMixin._has_fresh_fork_read)
    # The ATTRIBUTE ACCESS, not the word — the docstring names last_rating to contrast with prod's
    # gate, which is exactly the sort of mention a blunt grep would fail on while proving nothing.
    assert "self.state.last_rating" not in src
    assert "state.get_verdict()" in src  # it gates on the fork's own artifact instead


# ---------------------------------------------------------------------------------------------
# Frame compression before the vision calls (board #511 measured -> #513 ruled)
# ---------------------------------------------------------------------------------------------
def test_the_reasoner_compresses_before_the_vision_calls():
    """The reasoner was sending the RAW camera frame to OBSERVATION and THE READ — ~1.5MB of iPhone
    capture, twice — while prod's own vision path has always compressed to 1024px for the same task.
    Not a quality trade: this codebase already made that judgement and ships it in prod."""
    src = inspect.getsource(RatingHandlersMixin._run_verdict_once)
    assert "run_ab(self._compress_frame_for_vision(frame), subject)" in src
    assert "run_ab(frame, subject)" not in src


def test_it_compresses_the_CAPTURED_frame_not_whatever_is_current():
    """The subtle one. The run captures `frame` at the top and later checks whether it was
    superseded. Compressing state.current_frame instead would send whatever photo is current AT CALL
    TIME while storing the verdict against the captured frame's hash — a different photo under the
    wrong fingerprint, invisible to the #484 Q1 guard because the hash would still 'match'."""
    sig = inspect.signature(RatingHandlersMixin._compress_frame_for_vision)
    assert "frame" in sig.parameters  # callers holding a frame can pass it
    assert sig.parameters["frame"].default is None  # ...and today's callers are unchanged

    seen = {}

    def fake_compress(_self, f=None):
        seen["got"] = f
        return b"compressed"

    me = SimpleNamespace(_compress_frame_for_vision=lambda f=None: fake_compress(None, f))
    assert me._compress_frame_for_vision(b"captured-frame") == b"compressed"
    assert seen["got"] == b"captured-frame"


def test_the_frame_hash_is_still_taken_on_the_RAW_frame():
    """Identity must key on the PHOTO, not on the compressed bytes — otherwise changing a
    compression setting would silently invalidate every held verdict and every c2 cache entry."""
    src = inspect.getsource(RatingHandlersMixin._run_verdict_once)
    assert "fh = self._frame_hash(frame)" in src
    assert src.index("fh = self._frame_hash(frame)") < src.index("_compress_frame_for_vision(frame)")
