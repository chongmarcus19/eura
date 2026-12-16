"""The seam between `_build_coaching_context` and the knowledge selector.

Both halves of this seam were already well covered and it still broke, which is the
whole reason this file exists. `tests/test_knowledge_selector.py` tests
`_derive_coaching_moment` against hand-built dicts, and
`tests/knowledge_layer/test_selector.py` passes `coaching_moment` in explicitly — so
every test could pass while production threaded a context that the derivation could not
read. It did, for months: the controller passed `_primary_intent` and not `intent`, so
`intent` was None on every live turn, `style_exploration` was unreachable, and the domain
boost never applied.

The test below therefore asserts on the dict the controller ACTUALLY returns, and it
discovers which keys matter by watching `_derive_coaching_moment` read them rather than
by hardcoding a list — so it keeps holding if that function starts reading something new.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from controller.eura_controller import EuraController
from controller.session_state import SessionState
from services.fashion import knowledge_selector as sel


class _RecordingContext(dict):
    """A context that remembers which keys were asked for."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.read_keys: set[str] = set()

    def get(self, key, default=None):
        self.read_keys.add(key)
        return super().get(key, default)


def _keys_derivation_reads() -> set[str]:
    """Every context key `_derive_coaching_moment` consults, observed not assumed.

    Exercised across several shapes so branches that short-circuit on one input still get
    walked — the intent-first return would otherwise hide the keys read further down.
    """
    read: set[str] = set()
    for seed in (
        {},
        {"intent": "rate_outfit"},
        {"intent": "fashion_question", "transcript": "how do I layer"},
        {"intent": "general_chat", "current_state": "coaching_clothing", "camera_active": True},
    ):
        recorder = _RecordingContext(seed)
        sel._derive_coaching_moment(recorder)
        read |= recorder.read_keys
    return read


async def _real_coaching_context(intent: str | None, transcript: str) -> dict:
    """The genuine `_build_coaching_context` output, with only the I/O stubbed.

    Constructed via __new__ so no DB connection is required; every attribute the method
    touches is supplied. The method body itself is the real one — that is the point, since
    a source-level string check would not catch a key threaded under the wrong name.
    """
    controller = EuraController.__new__(EuraController)

    async def _noop():
        return None

    controller._ensure_tier1_loaded = _noop
    controller._get_cached_user_profile = lambda: {}
    controller._recent_conversation_block = lambda: ""
    controller._current_cv_context = None
    controller._enrichment_task = None
    controller._pipeline_metrics = {"intent": intent}
    controller._tier1_memory = {}
    controller.fsm = None
    controller.user_id = "seam-test-user"
    controller.state = SessionState(user_id="seam-test-user")
    return await controller._build_coaching_context(transcript)


def test_coaching_context_carries_every_key_the_moment_derivation_reads():
    """The regression that hid for months: a key the derivation reads, never threaded."""
    ctx = asyncio.run(_real_coaching_context("fashion_question", "what goes with olive pants"))
    required = _keys_derivation_reads()
    assert required, "expected to observe at least one key being read"

    missing = sorted(k for k in required if k not in ctx)
    assert not missing, (
        f"_build_coaching_context does not thread {missing}, which _derive_coaching_moment reads. "
        f"A key read but never supplied is silently None, which is how style_exploration "
        f"became unreachable in production while every selector test stayed green."
    )


@pytest.mark.parametrize(
    "intent, transcript, expected_moment",
    [
        ("rate_outfit", "how does this look", "outfit_check"),
        ("analyze_outfit", "rate my fit", "outfit_check"),
        ("fashion_question", "how do I layer for early fall", "style_exploration"),
        ("celebrity_style", "how do I dress like Jeff Goldblum", "style_exploration"),
        ("find_complementary", "what pairs with these", "shopping"),
        ("general_chat", "hi how are you", "general"),
    ],
)
def test_moment_resolves_end_to_end_through_the_real_context(intent, transcript, expected_moment):
    """End-to-end: classified intent -> controller context -> coaching_moment.

    Before `intent` was threaded, every one of these resolved to `general` or `shopping`
    regardless of what the classifier decided. This asserts the taxonomy is reachable
    through the real context object rather than through a dict written by a test.
    """
    ctx = asyncio.run(_real_coaching_context(intent, transcript))
    assert sel._derive_coaching_moment(ctx) == expected_moment


@pytest.mark.parametrize("occasion", [None, "wedding", "smart casual", "brunch", "party", "gym"])
@pytest.mark.parametrize("phase", ["verdict", "fit"])
def test_reasoner_never_reports_a_selected_entry_at_zero(occasion, phase):
    """A second seam, on the same fault line: selection and score recovery must agree.

    `fire_knowledge` selects entries with `select_knowledge`, then re-derives each one's
    scalar score with `_score`. When the two resolved the occasion differently, every
    entry fired on an out-of-vocab turn ('brunch', 'party', 'gym') came back at 0.0 — the
    selection was correct and the number attached to it was not, which is the worse of the
    two failures because those scores are what the reasoner x-ray shows a reader.
    """
    from services.reasoner.knowledge import fire_knowledge

    ctx = {
        "transcript": "navy blazer grey trousers leather shoes for the evening",
        "occasion": occasion,
    }
    result = fire_knowledge(ctx, phase=phase)
    zeroed = [f.slug for f in result.fired if f.score == 0.0]
    assert not zeroed, (
        f"occasion={occasion!r} phase={phase}: entries were selected but scored 0.0 ({zeroed}). "
        f"select_knowledge and _score disagree about which occasion this turn is gated on."
    )


def test_style_exploration_is_reachable_at_all():
    """Named separately because it is the specific branch that was dead in production.

    Kept distinct from the table above so that if this regresses, the failure says which
    capability was lost rather than just which row broke.
    """
    ctx = asyncio.run(_real_coaching_context("fashion_question", "what actually makes raw denim good"))
    assert sel._derive_coaching_moment(ctx) == "style_exploration"
