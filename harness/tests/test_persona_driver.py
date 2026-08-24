"""Qwen playing the user on the mart, the build loop and the sandbox.

No vLLM and no MCP — both are faked. What is under test is the seam: does the
persona's answer get turned into the right call, and does a surface that returns
something unexpected produce an honest record rather than an invented one.

Not run by CI — CI's pytest job is `working-directory: backend`. From the repo
root:  python -m pytest harness/tests/ -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from harness.coach_loop import CoachRun, eura_text, run_coach_loop  # noqa: E402
from harness.mart_loop import extract_cards, run_mart_loop  # noqa: E402
from harness.persona_driver import PersonaDriver, Reaction, parse_reaction  # noqa: E402
from harness.scenario import Persona  # noqa: E402

CARDS = [
    {"title": "Wool Chore Jacket", "brand": "Stussy", "price_cents": 24500},
    {"title": "Selvedge Denim", "brand": "Noah", "price": "$180"},
]


def _persona() -> Persona:
    return Persona(
        id="test_cal",
        taste_identity={
            "practical": "workwear",
            "aspirational": "rugged",
            "confidence": 0.85,
        },
        known_facts={"identity": {"build": "6'0", "occupation": "carpenter"}},
        owns=["olive chore coat"],
    )


class _FakeVLLM:
    """Scripted answers, with the REAL VLLMClient.generate signature.

    The first cut of this fake took (system, user) positionally. The real client
    takes `messages: list[dict]`, so every test here passed against an interface
    that does not exist, and the driver failed on its first live call with an
    HTTP 400. `test_fake_matches_the_real_client_signature` pins them together.
    """

    def __init__(self, *replies: str):
        self._replies = list(replies)
        self.calls: list[list[dict]] = []

    async def generate(
        self, messages: list[dict], max_tokens: int = 200, temperature: float = 0.8
    ) -> str:
        self.calls.append(messages)
        return self._replies.pop(0) if self._replies else ""

    @property
    def prompts(self) -> list[tuple[str, str]]:
        """(system, last user content) per call — readability for assertions."""
        out = []
        for msgs in self.calls:
            system = next((m["content"] for m in msgs if m["role"] == "system"), "")
            user = next(
                (m["content"] for m in reversed(msgs) if m["role"] == "user"), ""
            )
            out.append((system, user))
        return out


def test_fake_matches_the_real_client_signature():
    """The bug this file shipped: a fake with an interface the real client does
    not have. Compare them rather than trusting the fake."""
    import inspect

    from harness.vllm_client import VLLMClient

    real = inspect.signature(VLLMClient.generate).parameters
    fake = inspect.signature(_FakeVLLM.generate).parameters
    assert list(real) == list(fake), f"real={list(real)} fake={list(fake)}"


def _driver(*replies: str) -> tuple[PersonaDriver, _FakeVLLM]:
    fake = _FakeVLLM(*replies)
    return PersonaDriver(_persona(), client=fake), fake


# --- parsing the persona's answer ---------------------------------------


def test_a_tap_becomes_a_signal_not_feedback():
    r = parse_reaction("less: Wool Chore Jacket", [c["title"] for c in CARDS])
    assert r.is_signal
    # CHANGED 2026-08-21 (A4): as_kwargs() emits the WIRE value. It used to emit the
    # persona-facing word, which mart_surface rejects — every tap the harness sent was
    # refused at the door and recorded as a turn error.
    assert r.as_kwargs() == {"signal": "negative", "card": "Wool Chore Jacket"}


def test_typed_words_become_feedback():
    r = parse_reaction("Too much outerwear, I already own three of these.")
    assert not r.is_signal
    assert "outerwear" in r.as_kwargs()["feedback"]


def test_a_signal_for_a_card_that_is_not_on_screen_is_demoted():
    """A tap naming a product the mart never showed is worse than no tap — it
    would either error or silently apply to nothing."""
    r = parse_reaction("skip: Cashmere Overcoat", [c["title"] for c in CARDS])
    assert not r.is_signal
    assert "Cashmere Overcoat" in r.feedback


def test_the_last_signal_wins_when_the_model_reasons_first():
    r = parse_reaction(
        "I could go either way here.\nmore: Selvedge Denim", [c["title"] for c in CARDS]
    )
    assert r.is_signal and r.card == "Selvedge Denim"


def test_a_near_miss_title_still_matches():
    r = parse_reaction("save: wool chore jacket", [c["title"] for c in CARDS])
    assert r.is_signal and r.card == "Wool Chore Jacket"


def test_quotes_are_stripped_from_a_spoken_turn():
    """Qwen wraps lines in quotes despite being told not to; sending them
    verbatim would put the punctuation in the user's mouth."""
    driver, _ = _driver('"I need something for a wedding."')

    import asyncio

    said = asyncio.run(driver.next_turn("What are you after?"))
    assert said == "I need something for a wedding."


# --- the driver asks the right thing -------------------------------------


def test_the_reaction_prompt_actually_lists_the_products():
    import asyncio

    driver, fake = _driver("less: Wool Chore Jacket")
    asyncio.run(driver.next_reaction(CARDS))
    _, user = fake.prompts[-1]
    assert "Wool Chore Jacket" in user and "Stussy" in user and "$245" in user


def test_every_surface_shares_one_persona_brief():
    """Three loops, one description of the person — otherwise a mart finding and
    a brief artifact are indistinguishable."""
    import asyncio

    driver, fake = _driver("hello", "more: Selvedge Denim")
    asyncio.run(driver.next_turn("hi"))
    asyncio.run(driver.next_reaction(CARDS))
    assert fake.prompts[0][0] == fake.prompts[1][0], "system prompt must be identical"
    assert "carpenter" in fake.prompts[0][0]


# --- reading what the surfaces return ------------------------------------


def test_cards_are_found_wherever_the_mart_puts_them():
    assert extract_cards({"cards": CARDS}) == CARDS
    assert extract_cards({"feed": {"items": CARDS}}) == CARDS
    assert extract_cards(CARDS) == CARDS


def test_a_row_without_commerce_fields_is_not_a_card():
    assert extract_cards({"cards": [{"title": "Some heading"}]}) == []


def test_eura_text_is_found_or_honestly_absent():
    assert eura_text({"spoken": "That works."}) == "That works."
    assert eura_text({"data": {"reply": "Try the boots."}}) == "Try the boots."
    assert eura_text({"unexpected": 1}) == ""


# --- the loops -----------------------------------------------------------


class _FakeMart:
    def __init__(self, *results):
        self._results = list(results)
        self.calls: list[dict] = []

    async def surface(self, **kwargs):
        self.calls.append(kwargs)
        return self._results.pop(0) if self._results else {"cards": []}


def test_mart_loop_feeds_the_reaction_into_the_next_drop():
    import asyncio

    mart = _FakeMart({"cards": CARDS}, {"cards": CARDS, "delta": {"dropped": 1}})
    driver, _ = _driver("less: Wool Chore Jacket", "Too much outerwear.")
    run = asyncio.run(run_mart_loop(_persona(), driver, mart, turns=2))

    assert mart.calls[0]["reset"] is True, "a run must start from a clean mart"
    assert mart.calls[1]["signal"] == "negative"  # A4: wire value, not the persona word
    assert mart.calls[1]["card"] == "Wool Chore Jacket"
    assert run.turns[1].delta == {"dropped": 1}


def test_an_empty_drop_is_recorded_not_improvised():
    """Reacting to a drop with no cards would put words in the persona's mouth
    about products that were never shown."""
    import asyncio

    mart = _FakeMart({"cards": []})
    driver, fake = _driver("more: Something")
    run = asyncio.run(run_mart_loop(_persona(), driver, mart, turns=1))

    assert "no readable cards" in run.turns[0].error
    assert fake.prompts == [], "the persona must not be asked to react to nothing"


class _FakeEura:
    """The real client's surface, not a convenient subset.

    `reset` and `end_session` are here because run_coach_loop calls them and the
    real MCPClient has them. A fake missing a method the loop calls still passes
    (the loop treats both as advisory), which is precisely how a fixture drifts
    away from the object it stands in for.
    """

    USER_PREFIX = "test_"

    def __init__(self, *replies):
        self._replies = list(replies)
        self.sent: list[str] = []
        self.profiled = False
        self.was_reset = False
        self.session_ended = False

    async def reset(self, user_id):
        self.was_reset = True
        return {"ok": True}

    async def end_session(self, user_id):
        self.session_ended = True
        return {"ok": True}

    async def set_profile(self, user_id, persona):
        self.profiled = True
        return {"ok": True}

    async def send_message(self, user_id, text, **kw):
        self.sent.append(text)
        return {"spoken": self._replies.pop(0) if self._replies else ""}


def test_coach_loop_alternates_and_records_a_transcript():
    import asyncio

    eura = _FakeEura("Where are you headed?", "Then lose the sneakers.")
    driver, _ = _driver("Got a wedding Saturday.", "Just these boots.")
    run = asyncio.run(run_coach_loop(_persona(), driver, eura, "test_u1", turns=2))

    assert eura.profiled
    assert eura.sent == ["Got a wedding Saturday.", "Just these boots."]
    assert "USER: Got a wedding Saturday." in run.transcript()
    assert "EURA: Then lose the sneakers." in run.transcript()


def test_an_opener_skips_the_model_on_turn_one():
    import asyncio

    eura = _FakeEura("Sure.")
    driver, fake = _driver()
    asyncio.run(
        run_coach_loop(
            _persona(), driver, eura, "test_u1", turns=1, opener="How does this look?"
        )
    )
    assert eura.sent == ["How does this look?"]
    assert fake.prompts == []


def test_a_dead_persona_stops_the_run_rather_than_faking_a_turn():
    import asyncio

    class _Dead:
        async def generate(self, *a, **k):
            raise RuntimeError("vLLM down")

    eura = _FakeEura("hi")
    run = asyncio.run(
        run_coach_loop(
            _persona(),
            PersonaDriver(_persona(), client=_Dead()),
            eura,
            "test_u1",
            turns=3,
        )
    )
    assert eura.sent == [], "nothing may be sent when the user's turn does not exist"
    assert any("vLLM down" in e for e in run.errors)
    assert len(run.turns) == 1


def test_a_failed_eura_turn_does_not_end_the_run():
    import asyncio

    class _Flaky(_FakeEura):
        async def send_message(self, user_id, text, **kw):
            self.sent.append(text)
            if len(self.sent) == 1:
                raise RuntimeError("500 from controller")
            return {"spoken": "recovered"}

    eura = _Flaky()
    driver, _ = _driver("one", "two")
    run = asyncio.run(run_coach_loop(_persona(), driver, eura, "test_u1", turns=2))
    assert len(run.turns) == 2
    assert run.turns[1].eura == "recovered"


def test_run_serialises_for_a_scorecard():
    r = CoachRun(persona_id="p", user_id="u")
    assert set(r.to_dict()) == {
        "persona_id",
        "user_id",
        "closet",
        "scenario",
        "turn_count",
        "turns",
        "errors",
        "notes",
    }


@pytest.mark.parametrize("sig", ["more", "less", "save", "skip"])
def test_all_four_mart_signals_parse(sig):
    r = parse_reaction(f"{sig}: Selvedge Denim", [c["title"] for c in CARDS])
    assert r.is_signal and r.signal == sig


def test_reaction_kwargs_never_mix_a_tap_with_typed_words():
    """The mart treats them differently — a tap is a nudge, typed is an avoid."""
    assert set(Reaction(signal="less", card="X", feedback="ignored").as_kwargs()) == {
        "signal",
        "card",
    }
    assert set(Reaction(feedback="hm").as_kwargs()) == {"feedback"}


def test_history_carries_across_turns():
    """Without history the persona re-meets Eura every turn and cannot refer back
    to what it just said, which is most of a multi-turn run's value."""
    import asyncio

    driver, fake = _driver("Wedding on Saturday.", "Just the boots.")
    asyncio.run(driver.next_turn("What are you dressing for?"))
    asyncio.run(driver.next_turn("What shoes do you own?"))

    second = fake.calls[1]
    assert second[0]["role"] == "system"
    # Eura is `user` and the persona is `assistant`, per orchestrator.py.
    assert {"role": "assistant", "content": "Wedding on Saturday."} in second
    assert any(
        m["role"] == "user" and "What are you dressing for?" in m["content"]
        for m in second
    )


def test_mart_reactions_stay_out_of_the_conversation_history():
    """Replaying rendered card lists into the context would crowd out the persona
    and drift the character."""
    import asyncio

    driver, fake = _driver("more: Selvedge Denim", "Something for a wedding.")
    asyncio.run(driver.next_reaction(CARDS))
    asyncio.run(driver.next_turn("What are you after?"))

    assert not any("Wool Chore Jacket" in m["content"] for m in fake.calls[1])


# ---------------------------------------------------------------------------
# A4 (2026-08-21) — the wire map. The harness's four persona-facing words
# (more/less/save/skip) were never the protocol; the product's card gestures are
# (positive, negative, interest, undo). Nothing translated between them, so every
# tap the harness ever sent was rejected at the MCP door and the card-gesture path
# has never executed end to end.
# ---------------------------------------------------------------------------

from harness.persona_driver import _WIRE_SIGNALS  # noqa: E402


class TestWireSignalMap:
    def test_more_and_save_are_positive(self):
        assert Reaction(signal="more", card="X").as_kwargs() == {
            "signal": "positive",
            "card": "X",
        }
        assert Reaction(signal="save", card="X").as_kwargs() == {
            "signal": "positive",
            "card": "X",
        }

    def test_less_is_negative(self):
        assert Reaction(signal="less", card="X").as_kwargs() == {
            "signal": "negative",
            "card": "X",
        }

    def test_skip_sends_no_signal(self):
        """A skip is an ABSENCE of engagement, not an explicit rejection. Mapping it to
        `negative` would write rejections into the Taste Ledger at a rate prod cannot
        produce — there is no skip gesture in the product for the frontend to emit."""
        r = Reaction(signal="skip", card="X")
        assert r.sends_nothing is True
        assert "signal" not in r.as_kwargs()

    def test_skip_is_still_a_reaction_not_a_missing_turn(self):
        r = Reaction(signal="skip", card="X")
        assert r.is_signal is True  # the card was shown and the persona did respond

    def test_every_persona_word_maps_to_a_real_wire_value_or_nothing(self):
        from harness.persona_driver import _SIGNALS

        allowed = {"positive", "negative", "interest", "undo", ""}
        assert set(_SIGNALS) == set(_WIRE_SIGNALS), (
            "a persona word with no wire decision"
        )
        assert set(_WIRE_SIGNALS.values()) <= allowed

    def test_wire_values_match_the_engines_enum(self):
        """The one assertion that would have caught this before the batch."""
        import sys
        from pathlib import Path

        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
        from services.mart.harness.mart import SIGNALS

        for wire in _WIRE_SIGNALS.values():
            assert wire == "" or wire in SIGNALS, (
                f"{wire!r} is not a signal the engine accepts"
            )

    def test_typed_feedback_is_untouched(self):
        assert Reaction(feedback="less flannel").as_kwargs() == {
            "feedback": "less flannel"
        }
