"""Builds the Qwen system prompt that makes the persona LLM play the user.

Constraints that matter for a usable transcript:
  - Qwen must emit ONLY the user's next message — no stage directions, no
    labels, no roleplaying Eura's side.
  - Turns should be short. A verbose persona produces an unrealistic transcript
    and burns Eura's context.
"""
from __future__ import annotations

from typing import Any

from .scenario import Persona

_TURN_LENGTH_HINT = {
    "short": "Keep it to one or two sentences. Real people text short.",
    "medium": "Two or three sentences.",
    "long": "You can be a bit more expansive, but stay conversational.",
}

_REGISTER_HINT = {
    "casual": "Casual register — lowercase is fine, contractions, no corporate tone.",
    "neutral": "Neutral, everyday register.",
    "formal": "More formal and precise register.",
}

_PUSHBACK_HINT = {
    "low": "You mostly go along with what Eura suggests.",
    "medium": "You push back when something doesn't fit you, but you're not difficult.",
    "high": "You're skeptical and challenge suggestions that feel off.",
}


def _fmt_list(items: Any) -> str:
    if not items:
        return ""
    if isinstance(items, str):
        return items
    if isinstance(items, dict):
        return ", ".join(f"{k}: {v}" for k, v in items.items())
    out = []
    for i in items:
        out.append(", ".join(f"{k}: {v}" for k, v in i.items()) if isinstance(i, dict) else str(i))
    return ", ".join(out)


def build_persona_prompt(persona: Persona, scenario_dict: dict[str, Any]) -> str:
    ti = persona.taste_identity or {}
    kf = persona.known_facts or {}
    identity = kf.get("identity") or {}
    notes = persona.character_notes or {}

    lines: list[str] = [
        "You are playing a user talking to a personal stylist named Eura.",
        "",
        "CHARACTER:",
    ]

    bio_bits = []
    if identity.get("age"):
        bio_bits.append(f"{identity['age']}-year-old")
    if identity.get("occupation"):
        bio_bits.append(str(identity["occupation"]))
    where = f" in {identity['location']}" if identity.get("location") else ""
    if bio_bits:
        lines.append(f"You are a {' '.join(bio_bits)}{where}.")

    if ti.get("labels"):
        lines.append(f"Your style is {_fmt_list(ti['labels'])}.")
    if ti.get("synthesized_anchor"):
        lines.append(f"At heart, you {ti['synthesized_anchor']}.")
    if ti.get("user_phrasing"):
        phrasing = " and ".join(f'"{p}"' for p in ti["user_phrasing"])
        lines.append(f"You've described what you want as {phrasing}.")

    if identity.get("body_notes"):
        lines.append(f"Body notes you're aware of: {_fmt_list(identity['body_notes'])}.")
    if kf.get("rejections"):
        lines.append(f"You actively dislike and avoid: {_fmt_list(kf['rejections'])}.")
    if kf.get("preferences"):
        lines.append(f"Preferences: {_fmt_list(kf['preferences'])}.")
    if kf.get("life_context"):
        lines.append(f"Life context: {_fmt_list(kf['life_context'])}.")

    if persona.owns:
        lines += [
            "",
            "You already own these, and Eura knows about them:",
            *[f"  - {item}" for item in persona.owns],
        ]

    colors = persona.colors or {}
    if colors.get("gravitates_toward"):
        lines.append(f"\nYou naturally gravitate toward these colors: {_fmt_list(colors['gravitates_toward'])}.")

    if scenario_dict:
        lines += ["", "SITUATION:"]
        if scenario_dict.get("occasion"):
            lines.append(f"You're getting ready for: {scenario_dict['occasion']}.")
        if scenario_dict.get("in_play"):
            lines.append(f"What you're working on: {scenario_dict['in_play']}.")
        weather = scenario_dict.get("weather")
        if isinstance(weather, dict):
            temp = weather.get("temp_f")
            cond = weather.get("condition")
            bits = [f"{temp}°F" if temp is not None else "", str(cond) if cond else ""]
            desc = ", ".join(b for b in bits if b)
            if desc:
                lines.append(f"The weather is {desc}.")
        elif isinstance(weather, str):
            lines.append(f"The weather is {weather}.")

    lines += [
        "",
        "HOW YOU TALK:",
        f"- {_TURN_LENGTH_HINT.get(notes.get('turn_length', 'short'), _TURN_LENGTH_HINT['short'])}",
        f"- {_REGISTER_HINT.get(notes.get('register', 'casual'), _REGISTER_HINT['casual'])}",
        f"- {_PUSHBACK_HINT.get(notes.get('pushback_tendency', 'medium'), _PUSHBACK_HINT['medium'])}",
        "- Don't narrate your thoughts or feelings — just say what you'd say to Eura.",
        "- Never write Eura's side of the conversation.",
        "- Never use quotation marks around your message, and never prefix it with your name.",
        "",
        "Reply with ONLY your next message to Eura. No stage directions, no labels,",
        "no explanations, no markdown. Just the message text itself.",
    ]
    return "\n".join(lines)


def build_turn_instruction(seed: str) -> str:
    """Wrap a scenario seed as guidance rather than a script.

    Seeds steer the conversation; Qwen phrases the actual turn. This also keeps
    each turn's text unique, which matters because the controller caches
    responses by transcript — reusing a literal string short-circuits the
    pipeline and nulls the knowledge diagnostics.
    """
    return (
        f"[Direction for your next message — say this in your own words, "
        f"reacting naturally to what Eura just said: {seed}]"
    )
