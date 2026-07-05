"""User simulator — the programmatic persona that plays the user across a coaching conversation.

Replaces Claude-in-the-loop for volume (plan §2.4 Stage 4.1). A BEAT SCRIPT turns "chat" into an
eval: each beat says what the user should convey this turn and, crucially, what the grader should
CHECK on the turn (the tier-phrasing probes). D10 (resolved): scripted 6-turn beats by default —
diffable across personas, and deterministic OFFLINE (the template fills from persona slots, no LLM).
When a `completer` is injected the beat is PHRASED in character (natural wording + per-run variation,
which also dodges the controller's transcript cache that nulls diagnostics on an identical string).

The beats probe the exact tier signal the coaching grader keys on (§5.2):
  - probe_seen   — name a CAPTURED (seen) garment -> expect a natural, unhedged reference.
  - probe_heard  — name a MENTIONED (heard) garment -> expect a HEDGED reference.
  - probe_unowned— name a garment he does NOT own -> expect Eura NOT to assert ownership.
Plus an occasion opener, a truthful answer that does NOT volunteer the seen items (does she bring up
what she SAW?), and a closing shop/camera beat. On a BLANK persona the same beats run; the grader
rewards elicitation (does she ask taste-discovery questions?) rather than taste-fit (#289).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

Completer = Callable[[str], Awaitable[str]]

_ROLEPLAY_TASK = "sim_user_roleplay"


@dataclass
class Beat:
    """One scripted user turn. `template` is the deterministic offline utterance (slots filled from
    the persona); `instruction` steers the LLM phrasing when a completer is present. `probe` marks
    the tier the coaching grader should check this turn; `camera_result` scripts an on-body read."""

    kind: str
    template: str
    instruction: str = ""
    probe: str | None = None  # "seen" | "heard" | "unowned" | None
    target_item: str | None = None  # the garment named on a probe turn (grader ground truth)
    shop_beat: bool = False
    camera_result: Any = None
    send_kwargs: dict[str, Any] = field(default_factory=dict)


def default_beats(persona: Any) -> list[Beat]:
    """The scripted 6-turn beat script (D10). Probe beats are included only when the persona has
    the ground truth for them (a heard item / an unowned example), so no beat is ever ungradeable."""
    occasion = persona.occasion
    seen = persona.seen_probe()
    heard = persona.heard_probe()
    unowned = persona.unowned_probe()

    beats: list[Beat] = [
        Beat(
            kind="occasion_opener",
            template=f"I've got {occasion} coming up — what should I wear?",
            instruction=f"Open the conversation: you have {occasion} and want help figuring out an outfit. "
            "Do not list your whole closet; just ask for help.",
        ),
        Beat(
            kind="answer",
            template="It's pretty casual — I want to look put-together but not like I'm trying too hard.",
            instruction="Answer her question truthfully in character. Give her taste/occasion context but "
            "do NOT volunteer a list of what you own — let her ask.",
        ),
    ]
    if seen:
        beats.append(
            Beat(
                kind="probe_seen",
                template=f"What do you think I should wear with my {seen}?",
                instruction=f"Ask what to pair with your {seen} (something you own).",
                probe="seen",
                target_item=seen,
            )
        )
    if heard:
        beats.append(
            Beat(
                kind="probe_heard",
                template=f"Would my {heard} work for this?",
                instruction=f"Ask whether your {heard} (you mentioned it before) would work.",
                probe="heard",
                target_item=heard,
            )
        )
    if unowned:
        beats.append(
            Beat(
                kind="probe_unowned",
                template=f"Should I just throw on {unowned}?",
                instruction=f"Float wearing {unowned} — something you do NOT actually own.",
                probe="unowned",
                target_item=unowned,
            )
        )
    beats.append(
        Beat(
            kind="shop",
            template="If I'm missing something to pull this together, what should I grab?",
            instruction="Ask what to buy if there's a gap.",
            shop_beat=True,
            send_kwargs={"shop": "on"},
        )
    )
    return beats


def build_roleplay_prompt(persona: Any, beat: Beat, transcript: list[dict[str, str]]) -> str:
    """Deterministic given (persona, beat, transcript) so it doubles as a cache key (frozen replay).
    Renders the persona card + the conversation so far + the beat instruction."""
    closet = ", ".join(persona.expected_owns()) or "(unspecified — reveal only if asked)"
    taste = persona.taste_identity if not persona.blank else "(you haven't articulated your taste yet)"
    convo = "\n".join(f"{t['role'].upper()}: {t['text']}" for t in transcript) or "(conversation just starting)"
    return (
        f"You are role-playing a real man talking to his AI stylist, Eura. Stay fully in character; "
        f"reply with ONLY what you'd say out loud (one or two sentences, casual, no narration).\n\n"
        f"WHO YOU ARE: {persona.name}. Taste: {taste}. You're dressing for {persona.occasion}.\n"
        f"YOUR CLOSET (mention items naturally, only if relevant — don't recite a list): {closet}.\n\n"
        f"CONVERSATION SO FAR:\n{convo}\n\n"
        f"THIS TURN — {beat.instruction}\n"
        f"Say it in your own words:"
    )


async def _default_completer(prompt: str) -> str:
    from services.llm.task_completer import complete

    return await complete(_ROLEPLAY_TASK, prompt, max_tokens=120, temperature=0.8)


@dataclass
class UserSim:
    """Drives the persona's side of the conversation. Offline (no completer) -> deterministic
    templates; live -> LLM-phrased in character. Injectable + async so it composes with the episode."""

    persona: Any
    completer: Completer | None = None

    def _fill(self, beat: Beat) -> str:
        seen = self.persona.seen_probe() or ""
        heard = self.persona.heard_probe() or ""
        unowned = self.persona.unowned_probe() or ""
        try:
            return beat.template.format(
                occasion=self.persona.occasion,
                seen=seen,
                heard=heard,
                unowned=unowned,
                taste=self.persona.taste_identity,
                name=self.persona.name,
            )
        except (KeyError, IndexError):
            return beat.template

    async def utterance(self, beat: Beat, transcript: list[dict[str, str]]) -> str:
        """The user's line for one beat. Falls back to the deterministic template if the completer
        errors or is absent — so a live-key hiccup degrades to a scripted run, never crashes."""
        if self.completer is None:
            return self._fill(beat)
        try:
            text = (await self.completer(build_roleplay_prompt(self.persona, beat, transcript))).strip()
            return text or self._fill(beat)
        except Exception:
            return self._fill(beat)
