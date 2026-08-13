"""Voice-first onboarding: the spoken taste conversation that runs before session 1.

Eura plays a pre-rendered Octave clip, the user answers, Whisper transcribes, a
per-prompt extractor pulls the one thing that prompt was designed to elicit, and
at the end the accumulated answers are written into the real stores through their
existing writers. Board #137 holds the plan; #138 the rulings.

`store` is the only module here that touches the database.
"""

from services.onboarding.voice.store import (
    RESUME_WINDOW_HOURS,
    OnboardingRun,
    OnboardingTurn,
)

__all__ = [
    "RESUME_WINDOW_HOURS",
    "OnboardingRun",
    "OnboardingTurn",
]
