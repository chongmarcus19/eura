"""One persona, one brief, whichever surface is being driven.

Qwen already plays the user in scenario runs and in onboarding. The mart, the
build loop and the sandbox each still have CC supplying the user's words. That is
expensive per turn, but the reason to change it is not cost — it is that CC is not
the same user twice. Across a long session the character drifts, and drift in the
thing you are measuring *with* is indistinguishable from drift in the thing you
are measuring. Qwen is pinned: same weights, same brief, same behaviour next week,
which is the same argument the persona fixtures make.

WHY THIS MODULE EXISTS AT ALL. Each surface takes the user's turn through exactly
one parameter — `send_message(text=...)`, `sandbox_coach(text=...)`,
`mart_surface(feedback=...)`. Porting them separately would work, and would leave
three prompts describing the same person slightly differently. Then a mart finding
and a persona-brief artifact become impossible to tell apart. One driver, one
brief, three callers.

WHAT IT DOES NOT DO: judge anything. It plays the user and stops there. The mart
already has a taste judge, and a model that both produces and grades behaviour is
marking its own homework.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .persona_prompt import (
    build_persona_prompt,
    build_reaction_instruction,
    build_turn_instruction,
)
from .scenario import Persona
from .vllm_client import VLLMClient

__all__ = ["PersonaDriver", "Reaction", "parse_reaction"]

# Qwen is told to answer with one of these, alone on the last line. Anything else
# is treated as typed feedback, which is the honest fallback: a model that ignored
# the format still said something a person could have said.
_SIGNALS = ("more", "less", "save", "skip")

_SIGNAL_LINE = re.compile(
    r"^\s*(?P<sig>more|less|save|skip)\s*[:\-]\s*(?P<card>.+?)\s*$",
    re.I | re.M,
)

# ---------------------------------------------------------------------------
# THE WIRE MAP (A4, 2026-08-21). The four words above are PERSONA-FACING: they are
# what Qwen is told to answer with, and they read like a person reacting to a feed.
# They were never the protocol. The product's card gestures are
# ("positive", "negative", "interest", "undo") -- one definition in
# services/mart/harness/mart.py, and exactly four values the frontend emits
# (mart.service.ts: MartSignal is positive|negative|interest, plus a dedicated
# undoSignal). Nothing translated between the two vocabularies, anywhere.
#
# So every tap the harness has ever sent was rejected at the MCP door, recorded as
# a turn error, and the run continued. The consequence is bigger than the reported
# "even turns return zero cards": THE CARD-GESTURE PATH HAS NEVER ONCE EXECUTED
# END TO END in any harness run, and 100% of mart signal testing to date went
# through the typed-`feedback` channel. mart_scorecard then scored the results
# against these same four words, closing the loop with itself.
#
# WHY skip SENDS NOTHING. Mapping it to `negative` was the obvious move and it is
# wrong. There is no skip gesture in the product -- the frontend cannot emit one --
# so a run that sent it would generate rejections at a rate prod never produces,
# and under ratified decision E1 a negative writes a real score against a brand.
# Feed-evolution and mart_sim work would then be measuring a user who dislikes
# everything they scroll past. A skip is an ABSENCE of engagement, not an explicit
# rejection, and "explicit signals only" is the line the ledger is built on.
# Sending nothing also exercises the no-signal path, which is the most common real
# user behaviour and was untested.
#
# `less` and `more`/`save` do map, because they ARE gestures a person makes on a
# card. Soft de-emphasis as a distinct MAGNITUDE already exists on the spoken
# channel (E1: spoken soft preference 3 vs card gesture 1), reachable from here
# via `feedback=`; adding a fifth card signal for it would contradict E1 and E12.
_WIRE_SIGNALS: dict[str, str] = {
    "more": "positive",
    "save": "positive",
    "less": "negative",
    "skip": "",  # deliberately no wire signal — see above
}


@dataclass
class Reaction:
    """One mart turn: either a tap on a card, or something typed.

    The mart surface takes these as different parameters (`signal`+`card` vs
    `feedback`), and they are not interchangeable — a typed dislike is an
    immediate avoid, while a signal is one soft nudge. Keeping them distinct here
    means the loop never quietly converts a tap into a sentence.
    """

    signal: str = ""
    card: str = ""
    feedback: str = ""

    @property
    def is_signal(self) -> bool:
        return bool(self.signal and self.card)

    @property
    def wire_signal(self) -> str:
        """The product's name for this reaction, or "" when it sends nothing."""
        return _WIRE_SIGNALS.get((self.signal or "").lower(), "")

    @property
    def sends_nothing(self) -> bool:
        """True for a reaction that is real but carries no wire signal (a skip).

        Distinct from "no reaction at all": the card WAS shown and the persona DID
        respond to it. The turn is a no-signal turn, not a missing one, and the
        scorecard has to be able to tell those apart.
        """
        return self.is_signal and not self.wire_signal

    def as_kwargs(self) -> dict[str, str]:
        if self.is_signal:
            wire = self.wire_signal
            if not wire:
                # A skip: advance the feed without writing a preference.
                return {"feedback": ""}
            return {"signal": wire, "card": self.card}
        return {"feedback": self.feedback}


def parse_reaction(text: str, known_cards: list[str] | None = None) -> Reaction:
    """Read Qwen's answer as either a tap or typed feedback.

    Strict about the card: a signal naming something that is not on screen is
    worse than no signal, because the mart would either error or silently apply
    it to nothing. When the named card cannot be matched the whole answer is
    demoted to feedback, where a stray word is harmless.
    """
    text = (text or "").strip()
    if not text:
        return Reaction(feedback="")

    m = None
    for m_ in _SIGNAL_LINE.finditer(text):
        m = m_  # last match wins; models often reason first and answer last
    if m:
        card = m.group("card").strip().strip("\"'`")
        if known_cards:
            match = _closest_card(card, known_cards)
            if match is None:
                return Reaction(feedback=text)
            card = match
        return Reaction(signal=m.group("sig").lower(), card=card)
    return Reaction(feedback=text)


def _closest_card(named: str, cards: list[str]) -> str | None:
    """Match on containment either way — a model rarely repeats a title exactly."""
    n = named.casefold().strip()
    for c in cards:
        if c.casefold() == n:
            return c
    for c in cards:
        cf = c.casefold()
        if n and (n in cf or cf in n):
            return c
    return None


class PersonaDriver:
    """Generates the user's next turn for whichever surface is asking."""

    def __init__(
        self,
        persona: Persona,
        client: VLLMClient | None = None,
        scenario: dict[str, Any] | None = None,
        closet_known: bool = True,
        messy: bool = False,
    ):
        self.persona = persona
        self.client = client or VLLMClient()
        self.scenario = scenario or {}
        # COLD/WARM: whether Eura was seeded with `owns`. It has to reach the brief
        # because the persona plays the two conditions differently — a cold user
        # answers wardrobe questions, a warm one refers back to shared knowledge.
        # The caller that seeds and the caller that briefs must agree, or the run
        # measures nothing: a persona told to withhold a closet Eura already has
        # produces a transcript where she looks like she forgot.
        self.closet_known = closet_known
        # T1 — the messy/articulate axis, orthogonal to cold/warm. Articulate is the
        # state-retention stress test and stays the default; messy is the input
        # distribution real users produce.
        self.messy = messy
        self._system = build_persona_prompt(
            persona, self.scenario, closet_known=closet_known, messy=messy
        )
        # Running history, in the shape orchestrator.py established: the persona's
        # own turns are `assistant`, and Eura's replies are `user` — from the
        # persona model's point of view Eura is the one talking TO it. Without
        # this the persona re-meets Eura every turn and cannot refer back to what
        # it just said, which is most of what makes a multi-turn run worth having.
        self._history: list[dict[str, str]] = []

    def _messages(self, user_content: str) -> list[dict[str, str]]:
        return [
            {"role": "system", "content": self._system},
            *self._history,
            {"role": "user", "content": user_content},
        ]

    async def next_turn(self, eura_said: str, seed: str = "") -> str:
        """The user's reply in a coaching conversation."""
        said = eura_said.strip()
        user = said or "(Eura has not said anything yet — open the conversation.)"
        if seed:
            user = f"{user}\n\n{build_turn_instruction(seed)}"
        reply = _clean(
            await self.client.generate(
                messages=self._messages(user), max_tokens=200, temperature=0.8
            )
        )
        if said:
            self._history.append({"role": "user", "content": said})
        self._history.append({"role": "assistant", "content": reply})
        return reply

    async def next_turn_with_photo(
        self,
        eura_said: str,
        image_bytes: bytes,
        seed: str = "",
        max_px: int | None = None,
    ) -> str:
        """The user's reply on a turn where they SHOW her something.

        The persona LOOKS at the photo before writing. That is the whole point of the vision
        swap: a driver told in prose what it is holding writes about a description, and the
        thing it sends Eura then has no necessary relation to the pixels she receives.

        THE IMAGE IS NOT KEPT IN HISTORY — only the text the persona produced. Two reasons, and
        the second is the one that bites. Cost: every later turn would re-send the photo and
        re-pay its ~625 prompt tokens. Behaviour: a persona still staring at the photo five
        turns later keeps re-describing it instead of answering Eura, because the image stays
        the most salient thing in its context. A person who showed you something once does not
        keep holding it up.
        """
        from .image_turn import MAX_IMAGE_PX, image_user_turn

        said = eura_said.strip()
        parts = [said] if said else []
        parts.append(
            "This is the photo you are about to send her. Write ONLY the message you send with "
            "it — what you want to know about what you are wearing."
        )
        if seed:
            parts.append(build_turn_instruction(seed))
        instruction = "\n\n".join(parts)

        turn = image_user_turn(instruction, image_bytes, max_px or MAX_IMAGE_PX)
        reply = _clean(
            await self.client.generate(
                messages=[
                    {"role": "system", "content": self._system},
                    *self._history,
                    turn,
                ],
                max_tokens=200,
                temperature=0.8,
            )
        )
        if said:
            self._history.append({"role": "user", "content": said})
        # Text only. See the docstring: the pixels are deliberately not carried forward.
        self._history.append({"role": "assistant", "content": reply})
        return reply

    async def next_reaction(
        self, cards: list[dict[str, Any]], seed: str = ""
    ) -> Reaction:
        """The user's reaction to a mart drop.

        The mart is the one surface where the user reacts to PRODUCTS rather than
        to a sentence, so the instruction has to render the cards. Everything
        about who he is still comes from the same brief.

        Deliberately NOT added to the conversation history: the mart is a
        stateful surface of its own, and replaying five rendered card lists into
        the context would crowd out the persona and drift the character — the
        exact failure this module exists to avoid.
        """
        titles = [_card_title(c) for c in cards]
        raw = await self.client.generate(
            messages=self._messages(build_reaction_instruction(cards, seed=seed)),
            max_tokens=120,
            temperature=0.8,
        )
        return parse_reaction(_clean(raw), titles)


def _clean(text: str) -> str:
    """Strip the wrappers Qwen adds despite being told not to.

    Observed in the onboarding harness: a spoken line returned inside quotes, and
    a leading "Sure!" before the actual turn. Both would be sent verbatim to Eura
    as if the user had said them.
    """
    t = (text or "").strip()
    if len(t) >= 2 and t[0] in "\"'" and t[-1] == t[0]:
        t = t[1:-1].strip()
    return t


def _card_title(card: dict[str, Any]) -> str:
    for key in ("title", "name", "display_title", "product_title"):
        v = card.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return str(card.get("id") or "").strip()
