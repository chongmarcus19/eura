"""The `find_complementary` handler answers from the coaching path, not from a CV pipeline.

Prod 2026-09-02: a photo turn asking "what goes with this?" spent 117 seconds segmenting the
frame, embedding it with FashionCLIP, and vector-searching a closet that is no longer a product
surface — then answered `Found 0 complementary items`. It could not be contained by a timeout,
because the embedding calls block the event loop and an asyncio timer cannot fire while it is
blocked. The handler body was deleted; the intent was kept.

What these pin, in the order the turn runs them:
  1. the CV pipeline is UNREACHABLE from this intent, not merely unused
  2. the cheap read is cached per photo, and a missing photo fingerprint is never a cache hit
  3. both card gates admit a ruled turn — and still decline one that has not been ruled
  4. the ruling is per-task, so two concurrent turns cannot inherit each other's
  5. a read that fails, or merely runs long, still produces a coaching answer
  6. the flag turns the read off without turning the turn off
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.handlers.chat_handlers import ChatHandlersMixin
from controller.handlers.selection_handlers import SelectionHandlersMixin
from controller.image_processing import ImageProcessingMixin
from controller.session_state import SessionState
from services.mart.reference_card import cards_outrank_shop, cards_outrank_shop_offer

JERSEY = b"\xff\xd8jersey-bytes"
BLAZER = b"\xff\xd8blazer-bytes"


def _batched(display_name: str, color: str = "") -> dict:
    return {
        "image_type": "handheld",
        "item_count": 1,
        "items_detected": [{"display_name": display_name, "color": color}],
    }


# ---------------------------------------------------------------------------
# 1 — the pipeline is unreachable, not just unused
# ---------------------------------------------------------------------------


class _Selection(SelectionHandlersMixin):
    """The complementary handler's real seams; every CV entry point is a tripwire."""

    def __init__(self, frame: bytes | None = JERSEY, subject: str | None = "USA basketball jersey"):
        self.state = SessionState(user_id="u")
        if frame:
            self.state.update_frame(frame, provenance="attachment")
        self._subject = subject
        self.subject_calls = 0
        self.delegated: list[dict] = []
        self.cards_won: list[bool] = []

    async def frame_subject(self):
        self.subject_calls += 1
        return self._subject

    async def _handle_fashion_question(self, params, user_input, context):
        self.delegated.append({"params": params, "user_input": user_input})
        # Read the ruling HERE, inside the delegate, because that is where the card resolver
        # reads it — asserting it after the context manager has exited would prove nothing.
        self.cards_won.append(cards_outrank_shop())
        return {"response": "Olive wide-leg trousers.", "data": {"question": user_input}}

    def _boom(self, *a, **k):
        raise AssertionError("the CV pipeline must not be reachable from find_complementary")

    _analyze_frame_batched = _boom
    _process_handheld_item_batched = _boom
    _process_worn_items_batched = _boom
    _process_nonworn_item_bg_removal = _boom


def _run(handler: _Selection, said: str = "what goes with this?"):
    return asyncio.run(handler._handle_complementary_search({"seed_item": ""}, said, {}))


def test_photo_turn_delegates_to_coaching_and_never_segments():
    h = _Selection()
    out = _run(h)
    assert out["response"] == "Olive wide-leg trousers."
    assert h.delegated, "the turn must reach the coaching path"


def test_the_subject_rides_params_and_never_the_transcript():
    """THE point of the params seam. The transcript is scored by the knowledge selector and is
    what `needs_closet` is lexically tested on; a garment noun injected there moves both."""
    h = _Selection(subject="white and navy USA basketball jersey")
    _run(h, "what goes with this?")
    call = h.delegated[0]
    assert call["params"]["_shown_subject"] == "white and navy USA basketball jersey"
    assert call["user_input"] == "what goes with this?"


def test_params_is_copied_not_mutated():
    """`params` is the classifier's record of what it said, and it is read again after the
    handler returns. A handler that edits it in place edits that record."""
    h = _Selection()
    original = {"seed_item": ""}
    asyncio.run(h._handle_complementary_search(original, "what goes with this?", {}))
    assert original == {"seed_item": ""}


def test_no_frame_still_reaches_coaching_without_a_read():
    h = _Selection(frame=None)
    out = _run(h)
    assert h.subject_calls == 0, "no photo, no vision call"
    assert h.delegated[0]["params"].get("_shown_subject") is None
    assert out["response"]


def test_the_turn_rules_that_cards_win():
    h = _Selection()
    _run(h)
    assert h.cards_won == [True]


def test_the_ruling_does_not_outlive_the_turn():
    h = _Selection()
    _run(h)
    assert cards_outrank_shop() is False


# ---------------------------------------------------------------------------
# 6 — the flag turns the read off, not the turn off
# ---------------------------------------------------------------------------


def test_flag_off_skips_the_read_and_still_answers():
    import utils.config as cfg

    h = _Selection()
    with patch.object(cfg, "EURA_COMPLEMENTARY_COACHING", False):
        out = _run(h)
    assert h.subject_calls == 0, "flag off must not pay for a vision call"
    assert h.delegated[0]["params"].get("_shown_subject") is None
    assert out["response"], "flag off is a frame-blind answer, not a dead turn"


# ---------------------------------------------------------------------------
# 2 & 5 — the cheap read: cached, keyed, bounded
# ---------------------------------------------------------------------------


class _Vision(ImageProcessingMixin):
    def __init__(self, frame: bytes | None = JERSEY, frame_hash: str | None = "hash-jersey"):
        self.state = SessionState(user_id="u")
        if frame:
            self.state.update_frame(frame, provenance="attachment")
        self._hash = frame_hash
        self.calls = 0
        self.responses: list = []

    def _frame_hash(self, frame_data=None):
        return self._hash

    async def _analyze_frame_batched(self, frame_bytes):
        self.calls += 1
        nxt = self.responses.pop(0) if self.responses else _batched("USA basketball jersey")
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def test_one_photo_pays_for_one_read():
    v = _Vision()
    first = asyncio.run(v.frame_subject())
    second = asyncio.run(v.frame_subject())
    assert first == second == "USA basketball jersey"
    assert v.calls == 1


def test_a_new_photo_pays_again_and_gets_its_own_answer():
    v = _Vision()
    v.responses = [_batched("USA basketball jersey"), _batched("navy blazer")]
    assert asyncio.run(v.frame_subject()) == "USA basketball jersey"
    v.state.update_frame(BLAZER, provenance="attachment")
    v._hash = "hash-blazer"
    assert asyncio.run(v.frame_subject()) == "navy blazer"
    assert v.calls == 2


def test_an_unfingerprinted_photo_is_never_served_another_photos_answer():
    """`None == None` would be a cache HIT. Two different photos, no hashes, and the second must
    not inherit the first's description — the exact failure the hash exists to prevent."""
    v = _Vision(frame_hash=None)
    v.responses = [_batched("USA basketball jersey"), _batched("navy blazer")]
    assert asyncio.run(v.frame_subject()) == "USA basketball jersey"
    v.state.update_frame(BLAZER, provenance="attachment")
    assert asyncio.run(v.frame_subject()) == "navy blazer"
    assert v.calls == 2
    assert v.state.frame_subject is None, "an unkeyed read must not be stored"


def test_colour_is_prepended_only_when_the_name_lacks_it():
    v = _Vision()
    v.responses = [_batched("basketball jersey", color="navy")]
    assert asyncio.run(v.frame_subject()) == "navy basketball jersey"

    v2 = _Vision(frame_hash="h2")
    v2.responses = [_batched("navy blazer", color="navy")]
    assert asyncio.run(v2.frame_subject()) == "navy blazer"


def test_no_frame_is_no_read():
    v = _Vision(frame=None)
    assert asyncio.run(v.frame_subject()) is None
    assert v.calls == 0


def test_a_failed_read_is_none_not_an_exception():
    v = _Vision()
    v.responses = [RuntimeError("vision is down")]
    assert asyncio.run(v.frame_subject()) is None


def test_a_slow_read_is_bounded_and_degrades_to_none():
    """SLOWNESS, NOT FAILURE, is the likely event. Unbounded, a slow vision call runs the turn
    into its handler timeout and answers "Sorry, I'm having trouble" — worse than coaching blind."""

    class _Slow(_Vision):
        async def _analyze_frame_batched(self, frame_bytes):
            self.calls += 1
            await asyncio.sleep(5)
            return _batched("USA basketball jersey")

    v = _Slow()
    v.FRAME_SUBJECT_TIMEOUT_S = 0.05
    assert asyncio.run(v.frame_subject()) is None
    assert v.state.frame_subject is None, "a timed-out read must not be cached"


def test_an_empty_detection_is_not_cached_as_a_subject():
    v = _Vision()
    v.responses = [{"items_detected": []}]
    assert asyncio.run(v.frame_subject()) is None
    assert v.state.frame_subject is None


# ---------------------------------------------------------------------------
# 3 & 4 — the card gates, both directions, and no leak between turns
# ---------------------------------------------------------------------------


class _Cards(ChatHandlersMixin):
    def __init__(self, *, shop_offered=False, verdict_for_frame=False):
        self.state = SessionState(user_id="u")
        self.state.update_frame(JERSEY, provenance="attachment")
        self.state.shop_pending_offered = shop_offered
        if verdict_for_frame:
            self.state.set_verdict({"derived": {}}, frame_hash="hash-jersey")
        self._tier1_memory: dict = {}

    def _frame_hash(self, frame_data=None):
        return "hash-jersey"


CARD = [{"item_name": "olive wide-leg trousers", "image_url": "https://cdn.example.com/t.jpg"}]


def _cards_for(handler: _Cards, *, ruled: bool) -> list[dict]:
    async def _fake(*a, **k):
        return list(CARD)

    async def _run_one():
        with patch("services.mart.reference_card.resolve_reference_cards", side_effect=_fake):
            if ruled:
                with cards_outrank_shop_offer():
                    return await handler._maybe_reference_cards("Olive wide-leg trousers.", "what goes with this?")
            return await handler._maybe_reference_cards("Olive wide-leg trousers.", "what goes with this?")

    return asyncio.run(_run_one())


def test_a_ruled_turn_keeps_its_cards_over_an_armed_shop_offer():
    """What the ruling buys, and the ONLY thing it buys.

    Deliberately not parametrized with the photo case any more. The ruling used to skip condition
    9 as well, which would have carded a catalogue copy of the piece in his own photo; C9 is now
    narrowed per garment instead and is not exempted by anything. See
    `test_a_ruled_turn_still_declines_the_photographed_piece`."""
    assert _cards_for(_Cards(shop_offered=True), ruled=True) == CARD


def test_a_ruled_turn_does_not_lift_the_unknown_photo_blackout():
    """The conservative fallback outranks the ruling: an unknown photo means we cannot tell
    whether a card competes with it, on a ruled turn as much as any other."""
    assert _cards_for(_Cards(verdict_for_frame=True), ruled=True) == []


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({"shop_offered": True}, id="armed_shop_offer"),
        pytest.param({"verdict_for_frame": True}, id="his_photo_is_the_primary_visual"),
    ],
)
def test_an_unruled_turn_still_loses_them(kwargs):
    """A gate that cannot decline to fire has retired the rule beside it."""
    assert _cards_for(_Cards(**kwargs), ruled=False) == []


# ---------------------------------------------------------------------------
# The subject has to reach the prompt, not just the params dict
# ---------------------------------------------------------------------------


class _Prompted(ChatHandlersMixin):
    """Captures the user message `_handle_fashion_question` actually sends."""

    def __init__(self):
        self.state = SessionState(user_id="u")
        self._tier1_memory: dict = {}
        self.modality = "text"
        self.prompt: str = ""

        class _LLM:
            async def analyze_with_text_async(_self, prompt, **kw):
                self.prompt = prompt
                return {"response": "Olive chinos would work."}

        self.persona_llm = _LLM()

    async def _build_coaching_context(self, user_input):
        return {}

    def _get_taste_context_block(self):
        return ""

    def _fork_followup_context(self, ctx):
        return ""

    def _maybe_arm_shop_offer(self, text):
        return None

    async def _maybe_reference_cards(self, text, user_input):
        return []

    def _reference_card_outcomes(self):
        return []


def test_the_shown_subject_reaches_the_coaching_prompt():
    """`params` was inert in this handler before the collapse, so nothing proves the key is read
    except a test that looks at the prompt. Asserting it in the caller's params dict only proves
    the caller set it."""
    h = _Prompted()
    asyncio.run(h._handle_fashion_question({"_shown_subject": "blue football jersey"}, "what goes with this?", {}))
    assert "blue football jersey" in h.prompt, f"subject never reached the prompt: {h.prompt!r}"


def test_no_subject_leaves_the_prompt_untouched():
    """The overwhelming majority of fashion questions carry no photo. They must not gain a
    dangling label."""
    h = _Prompted()
    asyncio.run(h._handle_fashion_question({}, "what colours go with navy?", {}))
    assert "showing you" not in h.prompt.lower()


# ---------------------------------------------------------------------------
# Condition 9, narrowed: the piece in the photo, not the whole strip
# ---------------------------------------------------------------------------


class _PhotoTurn(ChatHandlersMixin):
    """His photo is on screen and a verdict exists for it — the voice case, every time."""

    def __init__(self, subject: str | None):
        self.state = SessionState(user_id="u")
        self.state.update_frame(JERSEY, provenance="camera")
        self.state.set_verdict({"derived": {}}, frame_hash="hash-jersey")
        self.state.set_frame_subject("hash-jersey", subject)
        self._tier1_memory: dict = {}

    def _frame_hash(self, frame_data=None):
        return "hash-jersey"


@pytest.fixture
def cards_on(monkeypatch):
    """Flag on, and one usable product row per lookup — the same fixture shape test_reference_card
    uses. Without it every outcome is `flag_off` and a gate assertion passes vacuously (which it
    did, on the first draft of these tests)."""
    import services.mart.reference_card as rc
    import utils.config as cfg

    monkeypatch.setattr(cfg, "EURA_VISUAL_CARDS_ENABLED", True, raising=False)
    monkeypatch.setattr(rc, "_spec_for", lambda phrase: object())
    monkeypatch.setattr(
        "services.shopify.query.query_local_products",
        lambda spec, **kw: [{"title": "a product", "image_url": "https://cdn.example.com/p.jpg"}],
    )


def _outcomes(handler, reply: str) -> list[dict]:
    """The GATE's decisions for one turn, not the finished strip.

    Asserted here rather than on `cards` because whether a survivor becomes a card depends on
    the local product cache, which is empty in a unit test — a strip can be empty because every
    garment was declined (the defect) or because nothing was in stock (not our business). Only
    the outcomes tell those apart, which is exactly why they are recorded.
    """
    from services.mart.reference_card import card_outcomes

    async def _run():
        await handler._maybe_reference_cards(reply, "what goes with this?")
        return card_outcomes()

    return asyncio.run(_run())


def _declined_photo_primary(outcomes: list[dict]) -> set[str]:
    return {o["phrase"] for o in outcomes if o["outcome"] == "user_photo_primary"}


def test_the_complements_survive_a_photo_turn(cards_on):
    """The defect, verbatim from a real voice run (2026-09-02): she recommended a clean tee, dark
    jeans and white sneakers over a photo of a jersey, and ALL THREE were declined
    `user_photo_primary` — because a photo was on screen, not because any of them was in it."""
    out = _outcomes(_PhotoTurn("blue football jersey"), "Clean tee, dark jeans, white sneakers.")
    assert _declined_photo_primary(out) == set(), (
        f"complements declined as the photographed piece: {sorted(_declined_photo_primary(out))}"
    )
    assert out and out[0]["outcome"] != "flag_off", f"the gate never ran: {out}"


def test_a_ruled_turn_still_declines_the_photographed_piece(cards_on):
    """`cards_outrank_shop_offer()` buys the SHOP-offer gate, not condition 9.

    A first cut let the ruling skip C9 wholesale, which would have carded a catalogue copy of the
    jersey he is holding up — re-opening the case C9 was ruled for in order to fix a case it was
    never about. The per-garment check declines that one piece on every path."""
    h = _PhotoTurn("navy wool blazer")

    async def _run():
        from services.mart.reference_card import card_outcomes

        with cards_outrank_shop_offer():
            await h._maybe_reference_cards("A navy blazer with dark jeans.", "what goes with this?")
        return card_outcomes()

    declined = _declined_photo_primary(asyncio.run(_run()))
    assert any("blazer" in p for p in declined), "the ruling must not license carding his own piece"


def test_the_photographed_piece_itself_is_still_declined(cards_on):
    """The half of condition 9 that survives: a catalogue photo of the blazer he is holding up is
    a worse picture of it than the one already on his screen."""
    out = _outcomes(_PhotoTurn("navy wool blazer"), "A navy blazer with dark jeans.")
    declined = _declined_photo_primary(out)
    assert any("blazer" in p for p in declined), f"his own blazer was carded; outcomes={out}"
    assert not [p for p in declined if "blazer" not in p], f"a complement was declined alongside it: {sorted(declined)}"


def test_an_unknown_photo_still_blacks_the_strip_out(cards_on):
    """The conservative fallback. If we cannot tell what he is holding, we cannot tell whether a
    card competes with it — so keep the behaviour every turn had before the narrowing."""
    out = _outcomes(_PhotoTurn(None), "Clean tee, dark jeans, white sneakers.")
    assert [o["outcome"] for o in out] == ["user_photo_primary"], (
        "an unknown photo must decline the whole turn, once, at the gate"
    )


def test_the_match_is_the_head_noun_not_a_substring():
    """ "tee" is inside "steel-toe". A looser match would silently reinstate the blackout."""
    from services.mart.reference_card import _is_the_photographed_garment

    assert _is_the_photographed_garment("the football jersey", "blue football jersey") is True
    assert _is_the_photographed_garment("dark jeans", "blue football jersey") is False
    assert _is_the_photographed_garment("clean tee", "steel-toe boots") is False


def test_a_gate_decline_does_not_report_the_previous_turns_reasons(cards_on):
    """`resolve_reference_cards` resets the outcome record when it starts — but a turn declined at
    the GATE returns before the resolver, so the declines used to pile onto the previous turn's
    list. The strip was always right; the recorded REASONS were another turn's, which is worse
    than no record when the record is what you read to find out why a strip was empty."""
    from services.mart.reference_card import card_outcomes

    async def _run():
        h = _PhotoTurn(None)  # unknown photo -> declines at the gate, before the resolver
        await h._maybe_reference_cards("Clean tee, dark jeans.", "what goes with this?")
        first = card_outcomes()
        await h._maybe_reference_cards("Olive chinos and a bomber jacket.", "and now?")
        return first, card_outcomes()

    first, second = asyncio.run(_run())
    assert len(first) == 1 and len(second) == 1, (
        f"the second turn inherited the first's outcomes: {first} then {second}"
    )


def test_two_concurrent_turns_do_not_inherit_each_others_ruling():
    """The controller is a TTLCache-shared object serving overlapping turns, so this ruling cannot
    live on `self`: turn A's cleanup would clear turn B's flag mid-flight. Per-task by construction."""
    seen: dict[str, bool] = {}

    async def _ruled():
        with cards_outrank_shop_offer():
            await asyncio.sleep(0.02)  # yield, so the other turn interleaves inside the scope
            seen["ruled"] = cards_outrank_shop()

    async def _plain():
        await asyncio.sleep(0.01)
        seen["plain"] = cards_outrank_shop()
        await asyncio.sleep(0.02)
        seen["plain_after"] = cards_outrank_shop()

    async def _both():
        await asyncio.gather(_ruled(), _plain())

    asyncio.run(_both())
    assert seen == {"ruled": True, "plain": False, "plain_after": False}
