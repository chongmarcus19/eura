"""Round 2 (P8) — a spoken shop narration is bounded by picks first, words second.

Prod 2026-09-10: a tester's first-ever voice turn, a request for wedding shoes, was answered in
89 spoken words — two picks, a heat caveat, a closing question — and the tester interrupted at
18.8s. The text door is untouched: a written list can be longer than a spoken one.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.handlers.chat_handlers import ChatHandlersMixin  # noqa: E402
from controller.shop_transport import clip_voice_narration  # noqa: E402

# Paraphrased from the prod turn — same shape, not the tester's words.
LONG = (
    "For a classic, elegant look at your son's wedding, the Paradox London Charla at $130 is your "
    "strongest pick, the kind of formal shoe that holds up all day without looking like you tried "
    "too hard. The ALDO Anastasiaa at $75 is worth a look too if you want something a little more "
    "delicate and budget-friendly. One thing though, it's outdoors at 85 degrees, so I'd steer away "
    "from a stiletto on grass and think about a block heel instead. Do either of those feel like "
    "your direction, or are you looking for something with more of a heel?"
)
BRANDS = ["Paradox London", "ALDO", "Converse", "Steve Madden"]


def _words(s: str) -> int:
    return len(s.split())


FLUFF = (
    "Great question, and there are some good options here. The Paradox London Charla at $130 is the "
    "strongest pick for a classic look. The ALDO Anastasiaa at $75 is the budget pick. Honestly "
    "both of these would work really nicely for you and you can't go wrong. I also like that the "
    "range here is pretty wide overall. Which way are you leaning?"
)


class TestTheClip:
    def test_filler_goes_and_two_picks_and_the_question_stay(self):
        out, info = clip_voice_narration(FLUFF, brands=BRANDS, n_picks=2, max_words=40)
        assert "Paradox London" in out and "ALDO" in out and out.endswith("?")
        assert "can't go wrong" not in out and "range here" not in out
        assert _words(out) <= 40
        assert info["picks_named"] == 2 and info["clipped"] is True

    def test_an_occasion_caveat_is_judgment_not_filler(self):
        """The heat-and-grass warning is protected behaviour (handoff §2): the clip keeps it."""
        out, _ = clip_voice_narration(LONG, brands=BRANDS, n_picks=2, max_words=60)
        assert "stiletto on grass" in out
        assert "Paradox London" in out and "ALDO" in out and out.endswith("?")

    def test_a_named_pick_is_never_dropped_to_hit_the_word_count(self):
        """The cards are on screen; hearing about one of two is a voice/visual desync."""
        out, _ = clip_voice_narration(LONG, brands=BRANDS, n_picks=2, max_words=10)
        assert "Paradox London" in out and "ALDO" in out

    def test_a_short_narration_is_untouched(self):
        short = "The Paradox London Charla is the one. The ALDO is the budget pick. Which way?"
        out, info = clip_voice_narration(short, brands=BRANDS, n_picks=2, max_words=40)
        assert out == short and info["clipped"] is False

    def test_an_initial_does_not_split_a_brand(self):
        """Real-backend probe: "M. Dumas and Sons" split at "M." and she said "The M. Which way…"."""
        said = (
            "The M. Dumas and Sons Dry Wax Short Field Jacket at $299 is the one I'd start with. "
            "The Texas Standard Lowlands at $238 is the easier wear. Honestly you can't go wrong "
            "with either of these and both will age well. Which way are you leaning?"
        )
        out, info = clip_voice_narration(said, brands=["M. Dumas and Sons", "Texas Standard"], n_picks=2, max_words=40)
        assert out.startswith("The M. Dumas and Sons Dry Wax")
        assert "Texas Standard" in out and "can't go wrong" not in out and out.endswith("?")
        assert info["picks_named"] == 2

    def test_long_pick_sentences_are_cut_back_to_a_clause(self):
        """Real-backend probe: three one-sentence picks at ~30 words each ran to 103 words."""
        said = (
            "The Faherty Sunwashed Linen in navy, $148, relaxed and slightly lived-in, the kind of shirt "
            "that pairs with chinos or linen trousers all summer long. The Onia Jack Air Linen in white, "
            "$125, lighter and a touch sharper, the one to wear untucked over swim shorts or tucked into "
            "trousers. The J.Crew Baird McNutt Irish linen, $98, heavier cloth, a proper everyday shirt "
            "that softens beautifully the more you wash it. Which way are you leaning?"
        )
        out, info = clip_voice_narration(said, brands=["Faherty Brand", "Onia", "J.Crew"], n_picks=3, max_words=57)
        assert _words(out) <= 57, out
        assert "Faherty" in out and "Onia" in out and "J.Crew" in out and out.endswith("?")
        assert ", ." not in out and "$148" in out

    def test_a_caveat_inside_a_pick_sentence_is_not_cut(self):
        said = (
            "The Paradox London Charla at $130 is the pick, but it's outdoors at 85 degrees so skip "
            "anything with a stiletto on the grass. The ALDO Anastasiaa at $75 is the budget pick, "
            "delicate and easy, fine for a long day on your feet. Which one?"
        )
        out, _ = clip_voice_narration(said, brands=BRANDS, n_picks=2, max_words=20)
        assert "stiletto on the grass" in out and "ALDO" in out

    def test_it_never_raises(self):
        for bad in ("", None, "no sentence end", "?"):
            out, _ = clip_voice_narration(bad, brands=[], n_picks=2, max_words=40)  # type: ignore[arg-type]
            assert isinstance(out, str)


def _self(modality: str, *, prior: int = 0, reply: str = LONG):
    s = types.SimpleNamespace()
    s.modality = modality
    s.state = types.SimpleNamespace(
        shop_pending_item=None,
        shop_pending_offered=False,
        last_shop_products=[],
        conversation_history=[],
        voice_shop_narrations=prior,
    )
    s._get_taste_context_block = lambda: ""

    async def _ctx(user_input):
        return {}

    s._build_coaching_context = _ctx
    s.seen = {}

    async def _llm(prompt, max_tokens, temperature, system_message, bypass_response_ceiling=False):
        s.seen["prompt"] = prompt
        return {"response": reply}

    s.persona_llm = types.SimpleNamespace(analyze_with_text_async=_llm)
    return s


PRODUCTS = [{"title": f"{b} shoe", "brand": b, "price": "$99"} for b in BRANDS]


@pytest.mark.asyncio
async def test_a_first_voice_narration_gets_the_full_sixty_words():
    s = _self("voice", reply=FLUFF)
    out = await ChatHandlersMixin._narrate_shop_products(s, "wedding shoes", None, PRODUCTS, "find me wedding shoes")
    text = out["response"]
    # The pick count is the shape: talk after the second pick that is not an occasion caveat
    # goes; the first answer then has up to 60 words for what is left.
    assert "can't go wrong" not in text and "range here" not in text
    assert "Paradox London" in text and "ALDO" in text and text.endswith("?")
    assert len(text.split()) <= 60
    assert "THIS IS SPOKEN ALOUD. Name 2 picks, ONE sentence each" in s.seen["prompt"]
    assert s.state.voice_shop_narrations == 1


@pytest.mark.asyncio
async def test_a_later_voice_narration_is_bounded_to_forty():
    s = _self("voice", prior=1, reply=FLUFF)
    out = await ChatHandlersMixin._narrate_shop_products(s, "wedding shoes", None, PRODUCTS, "find me wedding shoes")
    text = out["response"]
    assert _words(text) <= 40
    assert "Paradox London" in text and "ALDO" in text and text.endswith("?")


@pytest.mark.asyncio
async def test_the_text_door_is_untouched():
    s = _self("text", prior=1, reply=FLUFF)
    out = await ChatHandlersMixin._narrate_shop_products(s, "wedding shoes", None, PRODUCTS, "find me wedding shoes")
    assert out["response"] == FLUFF
    assert "THIS IS SPOKEN ALOUD" not in s.seen["prompt"]


@pytest.mark.asyncio
async def test_an_explicit_count_sets_the_pick_count_and_wins_the_ceiling():
    s = _self("voice", prior=3)
    await ChatHandlersMixin._narrate_shop_products(s, "shoes", None, PRODUCTS, "find me four shoes", count=4)
    assert "Name 4 picks" in s.seen["prompt"]
