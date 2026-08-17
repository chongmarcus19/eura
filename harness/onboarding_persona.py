"""Qwen plays a person being asked about their clothes for the first time.

The coaching harness gives its persona to `set_profile` and then talks to Eura
about what she already knows. Onboarding INVERTS that: nothing is seeded, and the
persona file becomes the private truth Qwen answers FROM while Eura tries to
discover it through seven questions.

That inversion is the whole reason this is worth running. The persona YAML is
ground truth — it says the man is a product designer in Brooklyn who won't wear
streetwear — so after the run you can ask a sharper question than "does the
transcript look plausible": did Eura's `known_facts` end up with the occupation?
Did his rejections reach the avoid lanes? What did she miss? A transcript needs a
human to read it. A diff against the persona file does not.

The other half of the inversion: the persona MUST NOT be seeded into the database
first. `set_profile` writes a `(seeded background)` row into `distilled_sessions`,
and that row consumes one of the three coaching formation slots — a seeded
persona's taste identity is effectively unwritable, so onboarding would look like
it did nothing. An onboarding run needs a bare `users` row and nothing else.

Runs on the harness box next to the vLLM server; imports nothing from backend.
"""

from __future__ import annotations

from typing import Any

from .persona_prompt import _fmt_list
from .scenario import Persona

# One spoken answer, not an essay. People answering a question out loud give you
# two or three sentences and trail off; a persona that returns a tidy paragraph
# makes the extractors look better than they are, which is the opposite of what
# this harness is for.
_MAX_ANSWER_TOKENS = 160

# High on purpose. At low temperature Qwen converges on the same tidy, list-shaped
# answer every run — which is exactly the register we're trying not to test
# against. The unevenness IS the fixture.
_ANSWER_TEMPERATURE = 0.9


def build_answer_system_prompt(persona: Persona) -> str:
    """The private brief Qwen answers from — everything true about this person.

    Deliberately NOT scoped per question. A brief that only contained the facts
    relevant to the current prompt would make every answer suspiciously on-topic,
    and half of what onboarding has to cope with is people volunteering the wrong
    thing at the wrong moment.
    """
    ti = persona.taste_identity or {}
    kf = persona.known_facts or {}
    identity = kf.get("identity") or {}

    lines = [
        "You are playing a real person who has just started using a personal styling app.",
        "A stylist named Eura is asking you a few questions about yourself and your clothes.",
        "",
        "WHO YOU ARE (this is private — she does not know any of it yet):",
    ]

    bio = []
    if identity.get("age"):
        bio.append(f"{identity['age']} years old")
    if identity.get("occupation"):
        bio.append(str(identity["occupation"]))
    if bio:
        where = f", in {identity['location']}" if identity.get("location") else ""
        lines.append(f"- {', '.join(bio)}{where}.")
    if identity.get("body_notes"):
        lines.append(f"- How clothes fit you: {_fmt_list(identity['body_notes'])}.")
    if ti.get("labels"):
        lines.append(f"- Your style, if you had to name it: {_fmt_list(ti['labels'])}.")
    if ti.get("synthesized_anchor"):
        lines.append(f"- What you're really after: {ti['synthesized_anchor']}.")
    if ti.get("user_phrasing"):
        lines.append(f"- Phrases you'd actually use: {' / '.join(str(p) for p in ti['user_phrasing'])}.")
    if kf.get("rejections"):
        lines.append(f"- You will not wear: {_fmt_list(kf['rejections'])}.")
    if kf.get("life_context"):
        lines.append(f"- Going on in your life: {_fmt_list(kf['life_context'])}.")
    if kf.get("preferences"):
        lines.append(f"- Other preferences: {_fmt_list(kf['preferences'])}.")
    if persona.colors and persona.colors.get("gravitates_toward"):
        lines.append(f"- Colours you reach for: {_fmt_list(persona.colors['gravitates_toward'])}.")
    if persona.owns:
        lines.append(f"- Things in your wardrobe: {_fmt_list(persona.owns)}.")

    notes = persona.character_notes or {}
    lines += [
        "",
        "YOU ARE TALKING, NOT WRITING.",
        "This is the single thing that matters most. Every sentence you produce is",
        "going to be treated as speech someone said out loud into a phone. Written",
        "answers make the app look better than it is, which defeats the point of you",
        "being here.",
        "",
        "So: full sentences, but the kind people actually say.",
        "- Start in the middle sometimes. 'Yeah so I guess I'd say...'",
        "- Hedge. 'kind of', 'I mean', 'if that makes sense', 'honestly'.",
        "- Correct yourself once in a while. 'I wear a lot of navy — well, navy and grey mostly.'",
        "- Trail off rather than landing every sentence cleanly.",
        "- Let one answer run long because you got into it, and another be two words",
        "  because you didn't. Real people are uneven.",
        "",
        "NEVER write a list. If you wear navy, black and olive, you say something",
        "like 'mostly navy, bit of olive, and I wear way too much black' — you do NOT",
        "say 'navy, black, olive'. A comma-separated list is the single clearest tell",
        "that a machine wrote the answer, and it is the failure mode to avoid.",
        "",
        "Other things real people do, which you should too:",
        "- Answer a slightly different question than the one asked, occasionally.",
        "- Not have an answer. 'Not really, no' is a real answer — give it when it's true",
        "  for you, and don't invent something to fill the silence.",
        "- Mention a specific thing rather than a category: the actual jacket, the",
        "  actual wedding, the shirt that never fits right.",
        "",
        "RULES:",
        "- Answer ONLY the question she just asked. Don't pre-empt the next one.",
        "- Everything you say must be true to the person described above. Don't invent",
        "  a different life — but DO say it in your own words rather than repeating the",
        "  phrasing above verbatim.",
        "- Never mention that you are playing a character. Never write her side.",
        "- Output only the words you'd say: no labels, no quotes, no stage directions,",
        "  no asterisks, no narration of your own tone.",
    ]
    if notes.get("register") == "casual":
        lines.append("- Casual register throughout. Contractions, lowercase, the odd 'um'.")
    if notes.get("turn_length") == "short":
        lines.append("- You're not especially chatty — most answers land in two or three sentences.")
    elif notes.get("turn_length") == "long":
        lines.append("- You're a talker; you tend to give more than you were asked for.")

    return "\n".join(lines)


def make_answer_source(persona: Persona, client: Any):
    """Return `answer_for(prompt_id, question_text) -> str`, backed by Qwen.

    The signature is the seam the onboarding walker takes, so the scripted
    persona and this one are interchangeable and the walk itself never learns
    where its answers came from.
    """
    system_prompt = build_answer_system_prompt(persona)

    async def answer_for(prompt_id: str, question_text: str) -> str:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Eura asks: {question_text}"},
        ]
        text = await client.generate(messages, max_tokens=_MAX_ANSWER_TOKENS, temperature=_ANSWER_TEMPERATURE)
        # Qwen occasionally wraps a spoken line in quotes despite being told not
        # to. Stripping them here rather than re-prompting: it costs nothing, and
        # a stray quote mark would otherwise reach Whisper's replacement — the
        # transcript — and then the extractor.
        return (text or "").strip().strip('"').strip()

    return answer_for
