"""What Eura asks next. Pure functions over the turns already recorded.

No database, no clock, no network — the whole "what happens next" policy is here
so it can be tested exhaustively without either. `store.list_turns()` supplies the
input; the endpoint applies the output.

THE SERVER DECIDES, ALWAYS. The client sends what it recorded and is told what to
play. It never picks the next prompt, because the moment the client owns the
sequence, changing the sequence needs an app release and a half-updated install
base can walk a user through a prompt set that no longer exists.

DEGRADE, DON'T TRAP. Every rule here is written so a bad answer costs at most one
field. Someone in a loud bar gets asked once more, then moved past — never asked
the same question a third time, and never blocked from finishing. A run always
converges on complete, even if every single answer failed.
"""

from __future__ import annotations

from dataclasses import dataclass

from services.onboarding.voice.prompts import (
    MAX_ANSWER_MS,
    PROMPT_SEQUENCE,
    REASK_AUDIO_ID,
    REASK_PROMPT_TEXT,
    OnboardingPrompt,
)
from services.onboarding.voice.store import (
    TRANSCRIPT_OK,
    TRANSCRIPT_SKIPPED,
    OnboardingTurn,
)

# One re-ask per prompt. A second one is a person being asked a third time, which
# reads as an argument rather than a conversation.
MAX_ATTEMPTS_PER_PROMPT = 2

# ...and at most two across the whole run. Per-prompt alone isn't enough: seven
# prompts with one retry each is fourteen attempts, which is what a user in a noisy
# room would actually experience. Past this we stop asking anyone to repeat
# themselves and just take what we have.
MAX_REASKS_PER_RUN = 2


@dataclass(frozen=True)
class NextStep:
    """The one thing the client should do next."""

    prompt: OnboardingPrompt
    sequence_num: int
    is_reask: bool
    # Which clip to play. A re-ask plays the apology, not the question again —
    # hearing the identical sentence twice sounds like a machine that didn't hear
    # you; the apology sounds like a person who didn't.
    audio_id: str
    text: str
    max_answer_ms: int = MAX_ANSWER_MS


def attempts_for(prompt_id: str, turns: list[OnboardingTurn]) -> int:
    """How many times this prompt has been answered-at, successfully or not."""
    return sum(1 for t in turns if t.prompt_id == prompt_id)


def is_settled(prompt: OnboardingPrompt, turns: list[OnboardingTurn]) -> bool:
    """Will this prompt ever be asked again in this run?

    Settled EITHER by a terminal answer (`ok` / `skipped`) OR by running out of
    attempts. The second half is what guarantees convergence: without it, a prompt
    whose turns were all stored as `failed` — a client bug, a status written before
    the budget was consulted — would be re-served forever and the run would never
    reach finalize. The two callers below share this definition on purpose, so
    "what do I ask next" and "are we done" can never disagree.
    """
    prompt_turns = [t for t in turns if t.prompt_id == prompt.prompt_id]
    if any(t.is_terminal for t in prompt_turns):
        return True
    return len(prompt_turns) >= MAX_ATTEMPTS_PER_PROMPT


def should_reask(prompt_id: str, turns: list[OnboardingTurn], reask_count: int) -> bool:
    """Do we ask this one again, or take the loss and move on?

    Both budgets must allow it. Called at WRITE time, before the turn is stored,
    so the row records what actually happened: a failure we're going to retry is
    stored `empty`/`failed`, one we're giving up on is stored `skipped`. The
    database then reads as the conversation went, rather than needing this
    function re-run to interpret it.
    """
    if reask_count >= MAX_REASKS_PER_RUN:
        return False
    # +1 counts the attempt currently being written, which hasn't been stored yet.
    return attempts_for(prompt_id, turns) + 1 < MAX_ATTEMPTS_PER_PROMPT


def resolve_transcript_status(
    raw_status: str,
    prompt_id: str,
    turns: list[OnboardingTurn],
    reask_count: int,
) -> str:
    """The status to STORE for a turn, given what transcription produced.

    `ok` passes through. A failure becomes `skipped` — terminal — once we've
    decided not to ask again, so nothing downstream has to re-derive the budget to
    know whether that prompt is done with.
    """
    if raw_status == TRANSCRIPT_OK:
        return TRANSCRIPT_OK
    if should_reask(prompt_id, turns, reask_count):
        return raw_status
    return TRANSCRIPT_SKIPPED


def next_step(turns: list[OnboardingTurn], reask_count: int = 0) -> NextStep | None:
    """The next prompt to play, or None when every required prompt is settled.

    `sequence_num` is the count of turns recorded so far, so it advances on
    re-asks too and every attempt gets its own row. That's also the value the
    endpoint's sequence guard compares against: a client that sends anything else
    is out of step and gets told what to play instead of being guessed at.
    """
    for prompt in PROMPT_SEQUENCE:
        if is_settled(prompt, turns):
            continue
        attempts = attempts_for(prompt.prompt_id, turns)
        is_reask = attempts > 0
        return NextStep(
            prompt=prompt,
            sequence_num=len(turns),
            is_reask=is_reask,
            audio_id=REASK_AUDIO_ID if is_reask else prompt.audio_key,
            text=REASK_PROMPT_TEXT if is_reask else prompt.text,
        )
    return None


def is_complete(turns: list[OnboardingTurn]) -> bool:
    """Has every required prompt been settled? (Then the run can finalize.)"""
    return all(is_settled(p, turns) for p in PROMPT_SEQUENCE if p.required)


def expected_sequence_num(turns: list[OnboardingTurn]) -> int:
    """What the next turn's `sequence_num` must be."""
    return len(turns)


def progress(turns: list[OnboardingTurn]) -> tuple[int, int]:
    """(settled required prompts, total required) — for the client's progress bar.

    Counts PROMPTS SETTLED, not turns recorded. A re-ask must not look like
    forward movement: a progress bar that advances when you're asked to repeat
    yourself is lying about how much is left.
    """
    required = [p for p in PROMPT_SEQUENCE if p.required]
    return sum(1 for p in required if is_settled(p, turns)), len(required)
