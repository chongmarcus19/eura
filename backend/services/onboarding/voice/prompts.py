"""What Eura asks, in what order, and which extractor reads the answer.

THE SINGLE SOURCE OF TRUTH for the prompt text. The pre-render script
(`scripts/pre_render_onboarding_audio.py`) and the endpoint both read this module,
so a re-worded question changes the audio and the server together. That is
deliberately unlike the bridge, where the same lines live in
`usePostOnboardingBridge.ts` AND `pre_render_bridge_audio.py` and are kept in sync
by remembering to.

WHY THESE SEVEN. Every prompt exists to feed a named store — a question with no
destination is a question we shouldn't be asking someone for two minutes of their
life. Board #137 §3 proposed eight; #138 cut `wardrobe_anchor` ("the three things
you wear most") cleanly rather than shipping it dark, because the heard-items
store it would write to doesn't exist yet.

The highest-value prompt is `best_outfit`. `upsert_taste_identity` accumulates
`user_phrasing` unconditionally — independent of the confidence branch — so the
user's own words from that answer survive permanently, even after a stronger
coaching extraction replaces the anchor sentence. Everything else can be
superseded; their phrasing can't. If this list is ever cut again, cut from the
bottom, never `best_outfit` or `never_wear`.

VERSIONING. Two independent axes (board #137 §5 Q6):
  - PROMPT_SET_VERSION covers the SEQUENCE and the TEXT. A run pins it at start
    and finishes on it, so re-wording mid-flight can't strand anyone.
  - each prompt's `version` selects the extractor, so a re-worded question is
    never parsed by an extractor written for the old wording.
  - the audio filename is derived from sha256(text + voice_id), so a re-record on
    a new voice model produces a new URL and the old one keeps resolving.
Bump `version` on a prompt whenever its TEXT changes, and PROMPT_SET_VERSION
whenever any prompt changes or the order does.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

# Bump when any prompt's text changes, when one is added or removed, or when the
# order changes. In-flight runs keep the version they started on.
PROMPT_SET_VERSION = 1

# How long we'll let someone talk for one answer. Not a quality bar — a bound on
# what we'll upload and pay to transcribe. The client stops recording at this too.
MAX_ANSWER_MS = 60_000

# Below this there is no answer in the file, only room noise. Checked before the
# Whisper call, because transcribing 0.4 seconds of silence costs money and
# returns a hallucination (see `transcribe.py`).
MIN_ANSWER_MS = 1_200


@dataclass(frozen=True)
class OnboardingPrompt:
    """One question, its clip, and the extractor that reads the answer."""

    prompt_id: str
    version: int
    text: str
    # What this question exists to produce. Not used by code — it's here so the
    # next person to edit the text can tell whether they've broken the point of it.
    feeds: str
    # A required prompt must reach a terminal state (answered or skipped) before
    # the run can finalize. All seven are required today; the field exists so a
    # future optional prompt doesn't need a schema change.
    required: bool = True

    @property
    def audio_key(self) -> str:
        """Content-addressed clip name: `<prompt_id>.<sha8>.mp3`.

        The hash covers the text AND the voice id, so re-recording on a new voice
        model yields a different filename. Objects are immutable and never
        deleted, which is what lets a client mid-run keep resolving the clip its
        run was pinned to while everyone else gets the new one.
        """
        from services.hume.octave import EURA_VOICE_ID

        digest = hashlib.sha256(f"{self.text}|{EURA_VOICE_ID}".encode()).hexdigest()[:8]
        return f"{self.prompt_id}.{digest}.mp3"


# The re-ask clip. Played instead of repeating the question verbatim, because
# hearing the identical sentence twice reads as a machine that didn't hear you;
# this reads as a person who didn't.
REASK_PROMPT_TEXT = "Sorry — I didn't catch that. Say it once more?"
REASK_AUDIO_ID = "reask"


PROMPT_SEQUENCE: tuple[OnboardingPrompt, ...] = (
    OnboardingPrompt(
        prompt_id="intro_who",
        version=1,
        # Opens on the person, not the clothes, and says so — it earns the next six
        # questions. Three concrete handles (work, place, week) rather than "tell me
        # about yourself", which reliably produces "uh… what do you want to know?"
        text=(
            "Before we get into clothes — tell me about you. "
            "What do you do, where are you, and what does a normal week look like?"
        ),
        feeds="users.known_facts — occupation, location, life context",
    ),
    OnboardingPrompt(
        prompt_id="style_now",
        version=1,
        text="How would you describe what you actually wear right now? Not what you wish you wore — what's in rotation.",
        feeds="user_style_dna.style_preferences.aesthetic_references",
    ),
    OnboardingPrompt(
        prompt_id="best_outfit",
        version=1,
        # THE one. Asking for a specific remembered outfit gets specific language
        # ("the navy suit at my brother's wedding"); asking what they like gets
        # catalogue words. The second half — "what made it work" — is what produces
        # a sentence worth quoting back.
        text=("Tell me about something you wore that you felt genuinely good in. What was it, and what made it work?"),
        feeds="taste positives + user_phrasing (permanent — the highest-value answer)",
    ),
    OnboardingPrompt(
        prompt_id="never_wear",
        version=1,
        text="Now the opposite. What do you never wear? The stuff that just feels wrong on you.",
        feeds="color_preferences.avoids / dislikes_constraints.attributes",
    ),
    OnboardingPrompt(
        prompt_id="fit_body",
        version=1,
        # Asked as a question about GARMENTS ("anything you're always adjusting"),
        # never about the body. That's the persona rule — she comments on the
        # clothes, never on the person — and it has to hold in onboarding too, or
        # the first thing she ever does is the thing she's not supposed to do.
        text="How do clothes usually fit you? Anything you're always adjusting, tugging at, or getting tailored?",
        feeds="users.known_facts.body_notes (garment language only)",
    ),
    OnboardingPrompt(
        prompt_id="occasions",
        version=1,
        text="Where do you actually need to look good? Work, dates, going out, none of the above?",
        feeds="users.known_facts — occasion profile, life context",
    ),
    OnboardingPrompt(
        prompt_id="aspiration",
        version=1,
        text="Last one. Anyone whose style you'd steal outright? Could be a person, a brand, a whole era.",
        feeds="aspirational register + brand/reference terms",
    ),
)

PROMPTS_BY_ID: dict[str, OnboardingPrompt] = {p.prompt_id: p for p in PROMPT_SEQUENCE}

REQUIRED_PROMPT_IDS: tuple[str, ...] = tuple(p.prompt_id for p in PROMPT_SEQUENCE if p.required)


def get_prompt(prompt_id: str) -> OnboardingPrompt | None:
    return PROMPTS_BY_ID.get(prompt_id)


def prompt_position(prompt_id: str) -> int | None:
    """Index of a prompt in the sequence, for progress display. None if unknown."""
    for index, prompt in enumerate(PROMPT_SEQUENCE):
        if prompt.prompt_id == prompt_id:
            return index
    return None
