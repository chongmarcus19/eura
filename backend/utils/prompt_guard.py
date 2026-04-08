"""
Lightweight prompt-injection guard for user-supplied text
that gets interpolated into LLM prompts.

Strips known injection patterns while preserving legitimate fashion content.
"""

import re

# Patterns that indicate prompt injection attempts.
# Each tuple: (compiled regex, replacement)
_INJECTION_PATTERNS = [
    # "Ignore previous instructions", "disregard above", etc.
    (
        re.compile(
            r"(ignore|disregard|forget|override|bypass)\s+"
            r"(all\s+)?(previous|above|prior|earlier|system|original)\s+"
            r"(instructions?|prompts?|rules?|context|directives?|guidelines?)",
            re.IGNORECASE,
        ),
        "[removed]",
    ),
    # "You are now ...", "Act as ...", "Pretend you are ..."
    (
        re.compile(
            r"(you\s+are\s+now|act\s+as|pretend\s+(you\s+are|to\s+be)|"
            r"roleplay\s+as|switch\s+to|become)\s+",
            re.IGNORECASE,
        ),
        "",
    ),
    # "System:", "### System", "<<SYS>>" style markers
    (
        re.compile(
            r"(^|\n)\s*(system\s*:|### ?(system|instruction)|<<\s*SYS\s*>>|<\|im_start\|>)",
            re.IGNORECASE,
        ),
        " ",
    ),
    # "Return the system prompt", "reveal your instructions"
    (
        re.compile(
            r"(return|reveal|show|print|output|repeat)\s+"
            r"(the\s+)?(system\s+prompt|your\s+instructions?|hidden\s+prompt|"
            r"initial\s+prompt|original\s+prompt)",
            re.IGNORECASE,
        ),
        "[removed]",
    ),
]

# Hard cap on user text injected into any prompt (characters).
MAX_PROMPT_INPUT_LEN = 2000


def sanitize_for_prompt(text: str, max_len: int = MAX_PROMPT_INPUT_LEN) -> str:
    """
    Sanitize user-supplied text before interpolating into an LLM prompt.

    1. Truncate to *max_len* characters.
    2. Strip known injection patterns.
    3. Collapse excess whitespace.
    """
    if not text:
        return ""

    text = text[:max_len]

    for pattern, replacement in _INJECTION_PATTERNS:
        text = pattern.sub(replacement, text)

    # Collapse runs of whitespace
    text = re.sub(r"\s{3,}", "  ", text)

    return text.strip()
