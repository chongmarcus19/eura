"""
Fashion knowledge section template + per-modality formatters.

Lives outside eura_coaching_system.py so that high-risk file gets a one-import,
one-f-string-interpolation surgical edit (per Phase 2 plan §3.5 + §3.6).

Voice mode prefers entry["eura_voice"] (author-curated for spoken delivery).
Text mode uses guidance/insight + up to two exceptions.
"""

from __future__ import annotations

from typing import Any

# Section template — single `{fashion_knowledge_entries}` placeholder, substituted
# via str.replace() in build_coaching_prompt (matches existing token-substitution
# pattern used for {synthesized_anchor} / {user_phrasing}).
FASHION_KNOWLEDGE_SECTION_TEMPLATE: str = """RELEVANT STYLING KNOWLEDGE (apply silently unless asked to explain)

{fashion_knowledge_entries}

Use these as grounding for your advice. Don't recite them — apply them naturally. If the user asks "why?", you can reference the reasoning. Otherwise, just act on it."""


def format_for_voice(entry: dict[str, Any]) -> str:
    """One-line, terse rendering for voice mode.

    Uses `eura_voice` field if present (authored specifically for TTS).
    Falls back to the first sentence of `guidance` / `insight`. Appends one
    exception in parentheses if available.
    """
    body = entry.get("eura_voice")
    if not isinstance(body, str) or not body.strip():
        body = _first_sentence(entry.get("guidance") or entry.get("insight") or "")
    body = body.strip()
    if not body:
        return ""

    exceptions = entry.get("exceptions") or []
    if isinstance(exceptions, list) and exceptions:
        first_exc = exceptions[0]
        if isinstance(first_exc, str) and first_exc.strip():
            body = f"{body} (Exception: {first_exc.strip()})"

    return f"- {body}"


def format_for_text(entry: dict[str, Any]) -> str:
    """Richer rendering for text mode.

    Uses full `guidance` / `insight`. Includes up to two exceptions
    semicolon-separated under an "Exceptions:" prefix.
    """
    body = entry.get("guidance") or entry.get("insight") or ""
    body = body.strip()
    if not body:
        return ""

    exceptions = entry.get("exceptions") or []
    if isinstance(exceptions, list) and exceptions:
        clean_exc = [exc.strip() for exc in exceptions[:2] if isinstance(exc, str) and exc.strip()]
        if clean_exc:
            body = f"{body} Exceptions: {'; '.join(clean_exc)}"

    return f"- {body}"


def render_section_body(entries: list[dict[str, Any]], modality: str) -> str:
    """Pick the right formatter, render each entry, join with newlines.

    Returns the string to substitute into FASHION_KNOWLEDGE_SECTION_TEMPLATE.
    Empty list -> empty string (caller should check before injecting the
    section; the conditional gate in build_coaching_prompt does exactly this).
    """
    if not entries:
        return ""

    formatter = format_for_text if modality == "text" else format_for_voice
    rendered = [formatter(e) for e in entries]
    return "\n".join(line for line in rendered if line)


def estimate_rendered_tokens(entry: dict[str, Any], modality: str) -> int:
    """Rough char_count / 4 estimate of the rendered output. Used by the
    selector's `max_tokens` cap. Approximation, not strict equality with
    `tiktoken`."""
    if modality == "text":
        rendered = format_for_text(entry)
    else:
        rendered = format_for_voice(entry)
    return max(1, len(rendered) // 4)


def _first_sentence(text: str) -> str:
    """Return the first sentence of `text`. Sentence boundary = first
    `. ` / `? ` / `! ` or end-of-string."""
    if not text:
        return ""
    for delim in (". ", "? ", "! "):
        idx = text.find(delim)
        if idx >= 0:
            return text[: idx + 1].strip()
    # No internal sentence break — return as-is
    return text.strip()
