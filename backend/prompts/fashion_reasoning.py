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


# ---------------------------------------------------------------------------
# Brand graph section — parallel to FASHION_KNOWLEDGE_SECTION_TEMPLATE.
# Surfaces only when the user's transcript actually names a known brand.
# ---------------------------------------------------------------------------

BRAND_GRAPH_SECTION_TEMPLATE: str = """RELEVANT BRAND CONTEXT (apply silently unless asked to explain)

{brand_graph_entries}

Use these when discussing or recommending the brands the user just named. Don't recite — apply naturally. The "Skip for" list is non-negotiable: never recommend a brand for a category it's bad at, even if the user pushes for it."""


def format_brand_for_voice(record: dict[str, Any]) -> str:
    """Compact voice-mode rendering. Leads with `eura_take` (already authored
    for spoken delivery), then `Skip for` because that's the only line that
    overrides Eura's defaults. Best/audience/quality omitted to keep the
    token cost bounded at ~3 brands × ~60 tokens each."""
    name = record.get("full_name") or record.get("brand") or ""
    name = str(name).strip()
    if not name:
        return ""
    tier = str(record.get("tier") or "").strip()
    price = str(record.get("price_range") or "").strip()
    header_meta = ", ".join(s for s in (tier, price) if s)
    header = f"{name} ({header_meta})" if header_meta else name

    take = str(record.get("eura_take") or "").strip()
    if not take:
        # Fall back to vibe_sentence so we still surface SOMETHING useful for
        # the brand when eura_take is missing.
        take = str(record.get("vibe_sentence") or "").strip()
    if not take:
        return ""
    body_lines = [f"- {header}: {take}"]

    skip = record.get("skip_categories") or []
    if isinstance(skip, list):
        clean_skip = [str(c).strip() for c in skip if isinstance(c, str) and c.strip()]
        if clean_skip:
            body_lines.append(f"  Skip for: {', '.join(clean_skip)}")

    return "\n".join(body_lines)


def format_brand_for_text(record: dict[str, Any]) -> str:
    """Richer text-mode rendering. Adds best_categories, audience, quality_note,
    and adjacencies. Used when modality == 'text' — more room in the prompt."""
    name = record.get("full_name") or record.get("brand") or ""
    name = str(name).strip()
    if not name:
        return ""
    tier = str(record.get("tier") or "").strip()
    price = str(record.get("price_range") or "").strip()
    header_meta = ", ".join(s for s in (tier, price) if s)
    header = f"{name} ({header_meta})" if header_meta else name
    lines = [f"- {header}"]

    audience = str(record.get("audience") or "").strip()
    if audience:
        lines.append(f"  Audience: {audience}")

    take = str(record.get("eura_take") or "").strip()
    if not take:
        take = str(record.get("vibe_sentence") or "").strip()
    if take:
        lines.append(f"  Take: {take}")

    best = record.get("best_categories") or []
    if isinstance(best, list):
        clean_best = [str(c).strip() for c in best if isinstance(c, str) and c.strip()]
        if clean_best:
            lines.append(f"  Best for: {', '.join(clean_best)}")

    skip = record.get("skip_categories") or []
    if isinstance(skip, list):
        clean_skip = [str(c).strip() for c in skip if isinstance(c, str) and c.strip()]
        if clean_skip:
            lines.append(f"  Skip for: {', '.join(clean_skip)}")

    quality = str(record.get("quality_note") or "").strip()
    if quality:
        lines.append(f"  Quality: {quality}")

    adjacencies = record.get("adjacencies") or []
    if isinstance(adjacencies, list):
        clean_adj = [str(a).strip() for a in adjacencies if isinstance(a, str) and a.strip()]
        if clean_adj:
            lines.append(f"  Adjacent: {', '.join(clean_adj)}")

    return "\n".join(lines)


def render_brand_graph_section_body(records: list[dict[str, Any]], modality: str) -> str:
    """Pick the right brand formatter, render each record, join with blank
    lines so each brand stands as its own visual block in the prompt.

    Empty list -> empty string. Caller drops the section.
    """
    if not records:
        return ""
    formatter = format_brand_for_text if modality == "text" else format_brand_for_voice
    rendered = [formatter(r) for r in records]
    # Blank line separator (rather than \n) gives each brand its own visual
    # block — keeps Gemini from running them together as a single bullet list.
    return "\n\n".join(line for line in rendered if line)
