"""The prompt sequence and the rules for asking it (board #137 §4, #138 Q3).

Pure — no database, no network. Every rule in `sequencing.py` exists to keep a bad
answer from costing more than one field, so most of these tests are about failure:
what happens when someone coughs, when the room is loud, when every single answer
comes back empty. The run has to converge on complete in all of them.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.onboarding.voice.prompts import (
    MAX_ANSWER_MS,
    PROMPT_SEQUENCE,
    PROMPT_SET_VERSION,
    REASK_AUDIO_ID,
    REQUIRED_PROMPT_IDS,
    get_prompt,
    prompt_position,
)
from services.onboarding.voice.sequencing import (
    MAX_ATTEMPTS_PER_PROMPT,
    MAX_REASKS_PER_RUN,
    is_complete,
    next_step,
    progress,
    resolve_transcript_status,
    should_reask,
)
from services.onboarding.voice.store import OnboardingTurn


def _turn(prompt_id: str, status: str = "ok", seq: int = 0) -> OnboardingTurn:
    return OnboardingTurn(
        id=f"turn-{seq}",
        run_id="run",
        user_id="user",
        sequence_num=seq,
        prompt_id=prompt_id,
        prompt_version=1,
        transcript="…" if status == "ok" else None,
        transcript_status=status,
    )


def _answer_all(statuses: str = "ok") -> list[OnboardingTurn]:
    return [_turn(p.prompt_id, statuses, seq) for seq, p in enumerate(PROMPT_SEQUENCE)]


# --------------------------------------------------------------------------- #
# The prompt set itself
# --------------------------------------------------------------------------- #


def test_there_are_seven_prompts_and_wardrobe_anchor_is_not_one_of_them():
    """#138 Q3 cut `wardrobe_anchor` CLEANLY rather than shipping it dark — the
    heard-items store it would write to doesn't exist yet, and asking someone a
    question whose answer we throw away is worse than not asking."""
    assert len(PROMPT_SEQUENCE) == 7
    assert "wardrobe_anchor" not in {p.prompt_id for p in PROMPT_SEQUENCE}


def test_the_two_load_bearing_prompts_are_present():
    """`best_outfit` produces the verbatim phrasing that survives permanently;
    `never_wear` produces the avoids. Everything else is superseded by coaching
    eventually — these two aren't."""
    ids = [p.prompt_id for p in PROMPT_SEQUENCE]
    assert "best_outfit" in ids
    assert "never_wear" in ids


def test_prompt_ids_are_unique_and_every_prompt_says_what_it_feeds():
    ids = [p.prompt_id for p in PROMPT_SEQUENCE]
    assert len(ids) == len(set(ids))
    for prompt in PROMPT_SEQUENCE:
        assert prompt.feeds.strip(), f"{prompt.prompt_id} must declare its destination store"
        # Several prompts put a clarifier AFTER the question ("...what's in
        # rotation."), so the mark can be mid-line — it just has to be there.
        assert "?" in prompt.text, f"{prompt.prompt_id} should actually ask something"


def test_the_body_question_asks_about_garments_not_about_the_body():
    """The persona rule — she comments on the clothes, never on the person — has
    to hold in onboarding too, or the first thing she ever does is the thing she
    is not allowed to do."""
    text = get_prompt("fit_body").text.lower()
    assert "adjusting" in text or "tailored" in text
    for body_word in ("weight", "skinny", "fat", "build", "figure", "body type"):
        assert body_word not in text


def test_the_audio_filename_is_content_addressed():
    """Same text + same voice -> same clip name; a re-word -> a new one. That's
    what lets a re-record ship without invalidating a cache or stranding a client
    mid-run on a URL that changed under it."""
    from dataclasses import replace

    prompt = PROMPT_SEQUENCE[0]
    assert prompt.audio_key == prompt.audio_key
    assert prompt.audio_key.startswith(f"{prompt.prompt_id}.")
    assert prompt.audio_key.endswith(".mp3")
    assert replace(prompt, text=prompt.text + " Really?").audio_key != prompt.audio_key


def test_prompt_positions_are_stable_and_the_required_set_is_the_whole_sequence():
    assert prompt_position("intro_who") == 0
    assert prompt_position("not_a_prompt") is None
    assert tuple(p.prompt_id for p in PROMPT_SEQUENCE) == REQUIRED_PROMPT_IDS
    assert PROMPT_SET_VERSION >= 1


# --------------------------------------------------------------------------- #
# Sequencing — the happy path
# --------------------------------------------------------------------------- #


def test_a_fresh_run_opens_on_the_first_prompt():
    step = next_step([], reask_count=0)
    assert step.prompt.prompt_id == "intro_who"
    assert step.sequence_num == 0
    assert step.is_reask is False
    assert step.audio_id == PROMPT_SEQUENCE[0].audio_key
    assert step.max_answer_ms == MAX_ANSWER_MS


def test_answering_advances_one_prompt_at_a_time():
    turns: list[OnboardingTurn] = []
    for expected in PROMPT_SEQUENCE:
        step = next_step(turns)
        assert step.prompt.prompt_id == expected.prompt_id
        assert step.sequence_num == len(turns), "sequence_num must be the count of turns recorded"
        turns.append(_turn(expected.prompt_id, "ok", step.sequence_num))
    assert next_step(turns) is None


def test_a_finished_run_is_complete_and_a_partial_one_is_not():
    assert is_complete(_answer_all()) is True
    assert is_complete(_answer_all()[:3]) is False
    assert is_complete([]) is False


def test_skipped_counts_as_settled():
    """A skipped prompt is done with — it must not block finalize, or a user who
    stayed silent once can never finish onboarding."""
    turns = [_turn(p.prompt_id, "skipped", i) for i, p in enumerate(PROMPT_SEQUENCE)]
    assert is_complete(turns) is True
    assert next_step(turns) is None


# --------------------------------------------------------------------------- #
# Sequencing — failure, which is most of the job
# --------------------------------------------------------------------------- #


def test_a_failed_answer_re_asks_the_same_prompt_with_the_apology_clip():
    turns = [_turn("intro_who", "empty", 0)]
    step = next_step(turns, reask_count=0)

    assert step.prompt.prompt_id == "intro_who", "a failed answer must not advance the sequence"
    assert step.is_reask is True
    assert step.audio_id == REASK_AUDIO_ID, "re-asks play the apology, not the question verbatim"
    assert step.sequence_num == 1, "the re-ask is its own turn"


def test_nobody_is_asked_the_same_thing_three_times():
    turns = [_turn("intro_who", "empty", 0), _turn("intro_who", "empty", 1)]
    step = next_step(turns, reask_count=1)
    assert step.prompt.prompt_id == "style_now", "past the per-prompt attempt cap we move on"


def test_the_run_wide_budget_stops_re_asking_even_on_a_prompts_first_failure():
    """Per-prompt alone isn't enough: seven prompts x one retry each is fourteen
    attempts, which is what someone in a loud room would actually sit through."""
    assert should_reask("style_now", [], reask_count=MAX_REASKS_PER_RUN) is False
    assert should_reask("style_now", [], reask_count=MAX_REASKS_PER_RUN - 1) is True


def test_a_failure_we_will_not_retry_is_stored_as_skipped():
    """So the row reads as the conversation went, and nothing downstream has to
    re-derive the budget to know whether that prompt is finished with."""
    assert resolve_transcript_status("empty", "intro_who", [], reask_count=0) == "empty"
    assert resolve_transcript_status("empty", "intro_who", [], reask_count=MAX_REASKS_PER_RUN) == "skipped"
    assert resolve_transcript_status("failed", "intro_who", [_turn("intro_who", "failed", 0)], 1) == "skipped"


def test_a_successful_answer_is_never_rewritten():
    assert resolve_transcript_status("ok", "intro_who", [], reask_count=MAX_REASKS_PER_RUN) == "ok"


def test_a_run_where_every_answer_fails_still_converges():
    """THE convergence guarantee. Somebody with a broken microphone must still
    reach the end of onboarding — degraded, but finished. If this test can loop
    forever, so can a real user."""
    turns: list[OnboardingTurn] = []
    reasks = 0
    for _ in range(100):  # bounded so a regression fails the test instead of hanging
        step = next_step(turns, reasks)
        if step is None:
            break
        stored = resolve_transcript_status("empty", step.prompt.prompt_id, turns, reasks)
        if step.is_reask:
            reasks += 1
        turns.append(_turn(step.prompt.prompt_id, stored, step.sequence_num))
    else:
        pytest.fail("sequencing never converged — a user could be trapped in onboarding")

    assert is_complete(turns) is True
    assert reasks <= MAX_REASKS_PER_RUN


def test_a_prompt_stuck_at_its_attempt_cap_is_settled_regardless_of_stored_status():
    """Belt and braces for the shape that would trap someone: attempts exhausted
    but every row stored non-terminal (a client bug, or a status written before
    the budget was consulted). `is_settled` counts attempts too, so both
    `next_step` and `is_complete` move past it rather than disagreeing."""
    turns = [_turn(p.prompt_id, "failed", i * 2) for i, p in enumerate(PROMPT_SEQUENCE)]
    turns += [_turn(p.prompt_id, "failed", i * 2 + 1) for i, p in enumerate(PROMPT_SEQUENCE)]
    assert all(
        len([t for t in turns if t.prompt_id == p.prompt_id]) == MAX_ATTEMPTS_PER_PROMPT for p in PROMPT_SEQUENCE
    )
    assert next_step(turns, MAX_REASKS_PER_RUN) is None
    assert is_complete(turns) is True


# --------------------------------------------------------------------------- #
# Progress
# --------------------------------------------------------------------------- #


def test_progress_counts_prompts_settled_not_turns_taken():
    """A progress bar that advances when you're asked to repeat yourself is lying
    about how much is left."""
    assert progress([]) == (0, 7)
    assert progress([_turn("intro_who", "ok", 0)]) == (1, 7)

    stalled = [_turn("intro_who", "ok", 0), _turn("style_now", "empty", 1)]
    assert progress(stalled) == (1, 7), "a re-ask is not forward movement"

    assert progress(_answer_all()) == (7, 7)
