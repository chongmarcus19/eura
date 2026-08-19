"""The review loop: one photo, real pixels, and her reasoning kept.

THE FAKES ARE CHECKED AGAINST THE REAL SIGNATURES. The ledger's recurring-lesson section names
this as the fix that generalises: three mart failures shared one root cause — a fake with an
imagined signature, so every test passed while the real call was wrong. Writing more tests
against a drifted fake proves nothing, so the first tests here compare the fakes to the real
things they stand in for.
"""

from __future__ import annotations

import inspect
import json
from typing import Any

import pytest

from harness.mcp_client import MCPClient
from harness.persona_driver import PersonaDriver
from harness.review_bank import Photo
from harness.review_loop import ReviewRun, ReviewTurn, run_review_loop
from harness.scenario import Persona

PHOTO = Photo(name="mens_casual_x_01.jpg", drive_id="drive123", link="http://l", category="mens_casual")


def _persona() -> Persona:
    """Built with the REAL field names and the REAL types.

    The first version of this helper passed `name=` and a string `taste_identity`. Neither
    exists: Persona has no name, and taste_identity is a dict. Every behavioural test below
    failed at construction — which is the good outcome, and precisely why the signature checks
    above are the first thing in this file.
    """
    return Persona(
        id="cal",
        taste_identity={"practical": "workwear", "aspirational": "rugged and capable"},
        known_facts={},
        owns=["olive chore coat", "brown boots"],
    )


class FakeDriver:
    """Stands in for PersonaDriver. closet_known mirrors the real attribute the loop reads."""

    def __init__(self, closet_known: bool = True):
        self.closet_known = closet_known
        self.photo_calls: list[bytes] = []
        self.text_calls: list[str] = []

    async def next_turn(self, eura_said: str, seed: str = "") -> str:
        self.text_calls.append(eura_said)
        return f"text turn {len(self.text_calls)}"

    async def next_turn_with_photo(
        self, eura_said: str, image_bytes: bytes, seed: str = "", max_px: int | None = None
    ) -> str:
        self.photo_calls.append(image_bytes)
        return "how does this look for dinner"


class FakeMCP:
    USER_PREFIX = "test_"

    #: Sentinel, because None is a MEANINGFUL value here — "the photo went and she returned no
    #: reasoning" is the case one of these tests exists to cover, and an `or default` would have
    #: quietly turned that test into a duplicate of the happy path.
    _DEFAULT = object()

    def __init__(self, verdict: Any = _DEFAULT, verdict_active: Any = True):
        self.sends: list[dict] = []
        self.verdict = {"derived": {"disposition": "almost"}} if verdict is FakeMCP._DEFAULT else verdict
        self.verdict_active = verdict_active
        self.ended = False

    async def reset(self, user_id: str) -> dict:
        return {}

    async def set_profile(self, user_id: str, persona: dict[str, Any]) -> dict:
        return {}

    async def send_message(self, user_id: str, text: str, **kwargs: Any) -> dict:
        self.sends.append({"text": text, **kwargs})
        out: dict[str, Any] = {
            "response": f"eura reply {len(self.sends)}",
            "intent": "analyze_outfit",
            "knowledge_fired": ["rule_a"],
            "latency_ms": 120,
            "build_loop": {"named_specific": True},
            "verdict_active": self.verdict_active,
        }
        if "verdict_photo" in kwargs and self.verdict is not None:
            out["verdict"] = self.verdict
        return out

    async def end_session(self, user_id: str) -> dict:
        self.ended = True
        return {}


@pytest.fixture(autouse=True)
def _no_drive(monkeypatch):
    """The loop fetches pixels for the persona; tests must not touch Drive."""
    import harness.review_loop as rl

    monkeypatch.setattr(rl, "_photo_bytes", lambda photo, folder: b"PIXELS:" + photo.name.encode())


# --------------------------------------------------------------------------
# the fakes match the real interfaces
# --------------------------------------------------------------------------


def test_the_fake_mcp_send_message_matches_the_real_one():
    real = inspect.signature(MCPClient.send_message)
    fake = inspect.signature(FakeMCP.send_message)
    assert list(real.parameters) == list(fake.parameters)


def test_the_fake_driver_matches_the_real_photo_turn():
    real = inspect.signature(PersonaDriver.next_turn_with_photo)
    fake = inspect.signature(FakeDriver.next_turn_with_photo)
    assert list(real.parameters) == list(fake.parameters)


def test_the_fake_driver_matches_the_real_text_turn():
    assert list(inspect.signature(PersonaDriver.next_turn).parameters) == list(
        inspect.signature(FakeDriver.next_turn).parameters
    )


# --------------------------------------------------------------------------
# the photo turn
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_photo_goes_on_the_nominated_turn_and_only_there():
    mcp, driver = FakeMCP(), FakeDriver()
    run = await run_review_loop(_persona(), driver, mcp, "test_cal", PHOTO, turns=4, photo_turn=2)

    with_photo = [s for s in mcp.sends if "verdict_photo" in s]
    assert len(with_photo) == 1, "exactly one photo per session in v1"
    assert mcp.sends[1] is with_photo[0], "the photo landed on the wrong turn"
    assert [t.n for t in run.turns if t.photo] == [2]


@pytest.mark.asyncio
async def test_eura_gets_the_name_and_the_folder_not_the_bytes():
    """Asymmetric by design: the persona needs pixels, Eura resolves and caches the name herself.
    Sending bytes to the MCP too would move a megabyte per turn for nothing."""
    mcp, driver = FakeMCP(), FakeDriver()
    await run_review_loop(_persona(), driver, mcp, "test_cal", PHOTO, turns=3, photo_turn=2,
                          photo_folder="Eura Visual QA (pipeline)")

    sent = [s for s in mcp.sends if "verdict_photo" in s][0]
    assert sent["verdict_photo"] == PHOTO.name
    assert sent["photo_folder"] == "Eura Visual QA (pipeline)"
    assert driver.photo_calls == [b"PIXELS:" + PHOTO.name.encode()]


@pytest.mark.asyncio
async def test_the_persona_sees_the_photo_before_it_writes():
    """If the driver were asked for a text turn and the photo attached afterwards, what it asked
    would have no necessary relation to the pixels Eura receives."""
    mcp, driver = FakeMCP(), FakeDriver()
    await run_review_loop(_persona(), driver, mcp, "test_cal", PHOTO, turns=2, photo_turn=2)

    assert len(driver.photo_calls) == 1
    assert mcp.sends[1]["text"] == "how does this look for dinner"


# --------------------------------------------------------------------------
# her reasoning
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_verdict_artifact_is_kept_not_just_the_flags():
    artifact = {"derived": {"disposition": "no"}, "verdict": {"breaks": ["hem pools"]}}
    mcp, driver = FakeMCP(verdict=artifact), FakeDriver()
    run = await run_review_loop(_persona(), driver, mcp, "test_cal", PHOTO, turns=3, photo_turn=2)

    assert len(run.verdict_turns) == 1
    assert run.verdict_turns[0].verdict == artifact
    assert run.verdict_turns[0].reasoned.get("verdict_active") is True


@pytest.mark.asyncio
async def test_a_photo_with_no_verdict_is_loud():
    """From the transcript alone this is indistinguishable from Eura choosing not to comment."""
    mcp, driver = FakeMCP(verdict=None, verdict_active=False), FakeDriver()
    run = await run_review_loop(_persona(), driver, mcp, "test_cal", PHOTO, turns=3, photo_turn=2)

    assert run.verdict_turns == []
    assert any("photo sent but NO verdict artifact" in n for n in run.notes)


@pytest.mark.asyncio
async def test_turns_without_a_photo_carry_no_verdict_key():
    """Absent, not null — so 'no verdict this turn' stays distinguishable from 'empty verdict'."""
    mcp, driver = FakeMCP(), FakeDriver()
    run = await run_review_loop(_persona(), driver, mcp, "test_cal", PHOTO, turns=3, photo_turn=2)

    text_turn = next(t for t in run.turns if not t.photo)
    assert "verdict" not in text_turn.to_dict()


# --------------------------------------------------------------------------
# the thin-pool case
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_no_photo_runs_text_only_and_says_so_rather_than_dying():
    """The women's arm is thin (F-009). A pool miss must not kill the run, and must not pass
    silently either — a text-only run says nothing about her read."""
    mcp, driver = FakeMCP(), FakeDriver()
    run = await run_review_loop(_persona(), driver, mcp, "test_cal", None, turns=3, photo_turn=2)

    assert run.errors == []
    assert len(run.turns) == 3
    assert not any("verdict_photo" in s for s in mcp.sends)
    assert any("NO PHOTO" in n for n in run.notes)


# --------------------------------------------------------------------------
# guards inherited from run_coach_loop
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_wrong_user_prefix_stops_before_touching_the_db():
    mcp, driver = FakeMCP(), FakeDriver()
    run = await run_review_loop(_persona(), driver, mcp, "real_user", PHOTO, turns=3)

    assert run.errors and "must start with" in run.errors[0]
    assert mcp.sends == []


@pytest.mark.asyncio
async def test_a_cold_run_with_a_warm_brief_is_flagged():
    mcp, driver = FakeMCP(), FakeDriver(closet_known=True)
    run = await run_review_loop(_persona(), driver, mcp, "test_cal", PHOTO, turns=2, cold=True)

    assert any("driver/seed disagree" in n for n in run.notes)


@pytest.mark.asyncio
async def test_the_session_is_ended_so_the_next_run_distils():
    mcp, driver = FakeMCP(), FakeDriver()
    await run_review_loop(_persona(), driver, mcp, "test_cal", PHOTO, turns=2)
    assert mcp.ended


@pytest.mark.asyncio
async def test_an_aborted_run_still_writes_its_artifact(tmp_path):
    """The run that died at the prefix check is exactly the one someone needs the record of."""
    out = tmp_path / "run.json"
    mcp, driver = FakeMCP(), FakeDriver()
    await run_review_loop(_persona(), driver, mcp, "nope", PHOTO, turns=2, out_path=out)

    assert out.is_file()
    assert json.loads(out.read_text(encoding="utf-8"))["errors"]


# --------------------------------------------------------------------------
# the human read
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_transcript_marks_where_the_photo_went():
    """Without it, her verdict reads like an opinion volunteered out of nowhere."""
    mcp, driver = FakeMCP(), FakeDriver()
    run = await run_review_loop(_persona(), driver, mcp, "test_cal", PHOTO, turns=3, photo_turn=2)

    assert f"[sends photo: {PHOTO.name}]" in run.transcript()


@pytest.mark.asyncio
async def test_the_run_dict_records_which_pixels_for_replay():
    """The Drive id, not just the filename — a folder's contents can change under a name."""
    mcp, driver = FakeMCP(), FakeDriver()
    run = await run_review_loop(_persona(), driver, mcp, "test_cal", PHOTO, turns=2, photo_turn=2)

    assert run.to_dict()["photo"]["drive_id"] == "drive123"


def test_the_persona_fixture_uses_real_fields():
    """A fixture built from imagined kwargs makes every test below meaningless.

    Asserted against the dataclass rather than by eye: `dataclasses.fields` is the only thing
    that cannot drift from the definition.
    """
    import dataclasses

    real = {f.name for f in dataclasses.fields(Persona)}
    assert {"id", "taste_identity", "known_facts", "owns"} <= real
    assert "name" not in real, "if Persona gains a name, this fixture should carry it"
