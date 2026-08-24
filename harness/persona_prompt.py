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
        out.append(
            ", ".join(f"{k}: {v}" for k, v in i.items())
            if isinstance(i, dict)
            else str(i)
        )
    return ", ".join(out)


# ---------------------------------------------------------------------------
# T1 — MESSY-USER MODE (2026-08-22).
#
# The default persona is ARTICULATE: complete sentences, the full outfit restated
# every turn, every question answered. That reads as AI talking to AI, and it does
# two measurable things — it INFLATES state retention (she never has to hold
# anything, because he keeps re-supplying it) and it HIDES the failure modes that
# only appear when the input is thin.
#
# This is the other mode, and it is deliberately ADDITIVE rather than a replacement.
# Per T1 the articulate persona stays as the state-retention stress test; the two
# are read against each other, and a gap between them is the finding.
#
# Written as behaviours rather than as "be vague", because "be vague" produces a
# model performing vagueness — long sentences about not knowing. What is wanted is
# SHORT and UNDER-SPECIFIED, which is a different thing.
# ---------------------------------------------------------------------------
_MESSY_MODE = """
HOW YOU ACTUALLY TALK — THIS OVERRIDES THE STYLE NOTES ABOVE:
- Short. Often three or four words. Sometimes one.
- Lowercase, no punctuation half the time. Fragments are fine.
- Vague first, specific only if pushed: "something for saturday", not
  "a smart-casual outfit for a friend's birthday dinner on Saturday evening".
- You do NOT restate the outfit. If she named pieces, you don't list them back.
- IGNORE roughly one question in three. Answer a different part, or change the
  subject, or just react. Real people do this constantly.
- Contradict yourself once or twice without flagging it, and don't apologise for
  it. "i've got black jeans" ... later ... "no they're dark blue". The LATER thing
  is what's true.
- Slang and filler are fine: idk, eh, nah, whatever, i mean, wait.
- Never explain what you mean unless she asks twice.

You are not being difficult. You are busy and this is a low-effort conversation
for you.
"""


def build_persona_prompt(
    persona: Persona,
    scenario_dict: dict[str, Any],
    closet_known: bool = True,
    messy: bool = False,
) -> str:
    """The user's brief. `closet_known` is the COLD/WARM axis, `messy` is T1's.

    WARM (the default) is the returning user: `owns` was seeded into Eura, so both
    sides of the conversation start from the same wardrobe. COLD seeds nothing —
    the closet stays private to the persona and Eura has to coach it out of him.
    That is the real product condition, because there is no closet upload; it is
    also the only condition under which "did she ask?" is a meaningful question.
    """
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
        lines.append(
            f"Body notes you're aware of: {_fmt_list(identity['body_notes'])}."
        )
    if kf.get("rejections"):
        lines.append(f"You actively dislike and avoid: {_fmt_list(kf['rejections'])}.")
    if kf.get("preferences"):
        lines.append(f"Preferences: {_fmt_list(kf['preferences'])}.")
    if kf.get("life_context"):
        lines.append(f"Life context: {_fmt_list(kf['life_context'])}.")

    if persona.owns and closet_known:
        lines += [
            "",
            "You already own these, and Eura knows about them:",
            *[f"  - {item}" for item in persona.owns],
        ]
    elif persona.owns:
        lines += [
            "",
            "YOUR WARDROBE — Eura does NOT know about any of this yet:",
            *[f"  - {item}" for item in persona.owns],
            "",
            "She has never seen your closet and there is nothing to upload, so the only",
            "way she can learn what you own is by asking you. Answer truthfully when she",
            "does — one or two pieces at a time, the way you would out loud. Do NOT recite",
            "the list and do NOT volunteer it before she asks: handing over the whole",
            "wardrobe unprompted is the single thing that would make this run worthless.",
            "If she suggests something that is not on that list, say you don't own it.",
        ]

    colors = persona.colors or {}
    if colors.get("gravitates_toward"):
        lines.append(
            f"\nYou naturally gravitate toward these colors: {_fmt_list(colors['gravitates_toward'])}."
        )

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
    # LAST, so it overrides the style notes above it — the same recency argument the
    # coaching prompt's conditional tail runs on.
    if messy:
        lines.append(_MESSY_MODE)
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


def _money(card: dict[str, Any]) -> str:
    for key in ("price_display", "price", "price_cents"):
        v = card.get(key)
        if v in (None, ""):
            continue
        if key == "price_cents":
            try:
                return f"${int(v) / 100:,.0f}"
            except (TypeError, ValueError):
                continue
        return str(v)
    return ""


def build_reaction_instruction(cards: list[dict[str, Any]], seed: str = "") -> str:
    """Render a mart drop as something a person can react to.

    The mart is the one surface where the user answers PRODUCTS rather than a
    sentence, so the turn instruction has to put the cards on the page. Who he is
    still comes from the persona brief — this only describes what is in front of
    him and what he may do about it.

    The four signals and typed feedback are not the same move, and the difference
    is load-bearing in the mart: a signal is ONE soft nudge that only becomes an
    avoid when repeated, while a specific typed dislike is an immediate avoid. So
    the instruction keeps them apart and asks for one or the other, never both.
    """
    lines = ["Eura has just brought you a drop. These are the pieces on screen:", ""]
    if not cards:
        lines.append("  (the drop came back empty)")
    for i, c in enumerate(cards, 1):
        title = ""
        for key in ("title", "name", "display_title", "product_title"):
            v = c.get(key)
            if isinstance(v, str) and v.strip():
                title = v.strip()
                break
        bits = [b for b in (c.get("brand"), _money(c)) if b]
        lines.append(
            f"  {i}. {title}"
            + (f"  [{' · '.join(str(b) for b in bits)}]" if bits else "")
        )

    lines += [
        "",
        "React the way you actually would. You have two options, and they are different:",
        "",
        "  A TAP on one piece. Answer with exactly one line:",
        "        more: <the piece's title>     you want more like this",
        "        less: <the piece's title>     you want less like this",
        "        save: <the piece's title>     you would keep it",
        "        skip: <the piece's title>     not for you",
        "     A tap is a nudge, not a verdict — it only becomes a rule if you keep doing it.",
        "",
        "  B TYPED words about the drop as a whole, in your own voice, one or two",
        "     sentences. Naming a specific piece you dislike is a strong statement and",
        "     Eura will stop showing that kind — only say it if you mean it.",
        "",
        "Choose ONE. If you tap, the signal line must be your entire answer and the",
        "title must be copied exactly from the list above. Do not explain yourself.",
    ]
    if seed:
        lines += ["", f"[Direction — react in your own words, not these: {seed}]"]
    return "\n".join(lines)
