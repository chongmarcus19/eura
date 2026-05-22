"""
Knowledge store — load coaching entries from entries.jsonl, cache them in
memory, attach pre-computed keyword sets so the selector hot loop doesn't
re-tokenize per call.

Per Phase 2 plan §3.2:
- Lazy module-level cache. First get_entries() triggers load; subsequent
  calls return the cached list.
- Permissive validation. Malformed lines logged + skipped, never raised.
- Pre-computation populates `_precomputed_keywords: set[str]` on every entry.
  Selector reads that field; never tokenizes per call.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# Single source of truth for stopwords. Selector imports this same constant
# so transcript extraction and entry pre-computation use identical token sets.
_STOPWORDS: frozenset[str] = frozenset(
    {
        # Articles, conjunctions, prepositions
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "with",
        "without",
        "of",
        "in",
        "on",
        "at",
        "to",
        "from",
        "for",
        "by",
        "as",
        # Auxiliary / linking verbs
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        # Pronouns (subject + object + possessive)
        "i",
        "you",
        "we",
        "they",
        "it",
        "this",
        "that",
        "these",
        "those",
        "me",
        "us",
        "him",
        "her",
        "them",
        "my",
        "your",
        "our",
        "their",
        "its",
        # Question words
        "what",
        "how",
        "when",
        "where",
        "why",
        "who",
        # Conversational/intent verbs that survive natural-language queries
        # but don't disambiguate fashion content. Each was producing a
        # specific false-positive: "up" matched "button up" / "leveled up";
        # "like" matched "looks like"; "want/need" matched "I want to dress
        # like"; "tell/told" matched "how to tell quality"; "look/looking"
        # matched "look mature" / "looking bulky" too generally.
        "like",
        "want",
        "need",
        "tell",
        "told",
        "look",
        "looks",
        "looking",
        # "dress" lands here despite being fashion-adjacent: it's used as a
        # generic verb ("how to dress", "dress for date", "dress like X") in
        # roughly every other directive's surfaces_when, so any transcript
        # with the word "dress" was scoring on it across ~20 entries — drowning
        # out specific proper-noun matches (brand names, celebrities). The
        # real signal in "dress shirt" / "dress code" lives in the other token
        # (shirt, code), so we lose nothing by dropping "dress" itself.
        "dress",
        # Directional prepositions / particles that double as everyday
        # English ("up", "down", "out", "off") AND as parts of fashion
        # vocabulary ("button up", "dress down", "stand out"). Keeping
        # them as stopwords loses the second meaning but eliminates noise
        # on the first. Stronger fashion tokens (button, dress, stand)
        # carry the signal on their own.
        "up",
        "down",
        "out",
        "off",
    }
)

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_SENTENCE_END_RE = re.compile(r"[.?!]\s+|[.?!]$")

# Module-level cache. None = not yet loaded. List = loaded (may be empty).
_cached_entries: list[dict[str, Any]] | None = None


def _data_path() -> Path:
    """Resolved path to entries.jsonl. Exposed for tests to monkeypatch."""
    return Path(__file__).parent / "data" / "entries.jsonl"


def get_entries() -> list[dict[str, Any]]:
    """Return all valid loaded entries. Cached after first call.

    Safe from sync or async context. Returns an empty list when the data
    file is missing or unreadable — never raises. The conditional gate
    downstream then drops the fashion_knowledge section so Eura falls
    back to her general fashion knowledge.
    """
    global _cached_entries
    if _cached_entries is None:
        _cached_entries = _load(_data_path())
    return _cached_entries


def reload_entries() -> int:
    """Force a re-read of entries.jsonl. Returns the count of valid entries.

    Used by the dev loop when entries are added without restarting the server,
    and by tests that monkeypatch `_data_path`.
    """
    global _cached_entries
    _cached_entries = _load(_data_path())
    return len(_cached_entries)


def _load(path: Path) -> list[dict[str, Any]]:
    """Stream-parse JSONL, validate, attach pre-computed keywords."""
    if not path.exists():
        logger.warning(f"knowledge_store: {path} does not exist; returning empty entry list")
        return []

    valid: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as f:
            for line_num, raw_line in enumerate(f, start=1):
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    raw = json.loads(line)
                except json.JSONDecodeError as e:
                    logger.warning(f"knowledge_store: skipping malformed JSON at line {line_num}: {e}")
                    continue
                entry = _validate_entry(raw, line_num)
                if entry is None:
                    continue
                _precompute_keywords(entry)
                valid.append(entry)
    except OSError as e:
        logger.warning(f"knowledge_store: read failed for {path}: {e}; returning empty entry list")
        return []

    logger.info(f"knowledge_store: loaded {len(valid)} entries from {path.name}")
    return valid


def _validate_entry(raw: Any, line_num: int) -> dict[str, Any] | None:
    """Return entry dict if valid, None if it should be skipped (with log).

    Permissive validation: only `type` and the primary content field
    (`guidance` for directives, `insight` for context entries) are required.
    Selector field handling is graceful — missing fields don't block load.
    """
    if not isinstance(raw, dict):
        logger.warning(f"knowledge_store: line {line_num} is not a JSON object; skipped")
        return None

    entry_type = raw.get("type")
    if entry_type not in ("directive", "context"):
        logger.warning(f"knowledge_store: line {line_num} has invalid type={entry_type!r}; skipped")
        return None

    if entry_type == "directive":
        content = raw.get("guidance")
    else:  # context
        content = raw.get("insight")
    if not isinstance(content, str) or not content.strip():
        field = "guidance" if entry_type == "directive" else "insight"
        logger.warning(f"knowledge_store: line {line_num} missing non-empty {field!r}; skipped")
        return None

    return raw


def _precompute_keywords(entry: dict[str, Any]) -> None:
    """Build the keyword set the selector will match against.

    Mutates `entry` in place by attaching `_precomputed_keywords: set[str]`.

    Extraction rules (first applicable wins):
      1. Explicit `surfaces_when: list[str]` — use those tokens. Phase 3 may
         backfill `surfaces_when` on high-priority directive entries; the
         selector path supports it without any code change.
      2. Context entry with no `surfaces_when` — empty set (context entries
         must declare `surfaces_when` per schema; if it's missing they won't
         match keywords but can still surface via direct API calls).
      3. Directive entry — union of tokens from `rule` slug and the first
         sentence of `guidance`. First sentence only; full paragraph
         over-matches and inflates false-positive scores.
    """
    surfaces_when = entry.get("surfaces_when")
    if isinstance(surfaces_when, list) and surfaces_when:
        entry["_precomputed_keywords"] = _tokenize_strings(surfaces_when)
        return

    if entry.get("type") == "context":
        entry["_precomputed_keywords"] = set()
        return

    # Directive entry without explicit surfaces_when — derive from slug + first sentence
    rule = entry.get("rule", "")
    rule_tokens = _tokenize(rule.replace("_", " "))

    guidance = entry.get("guidance", "")
    first_sentence = _first_sentence(guidance)
    guidance_tokens = _tokenize(first_sentence)

    entry["_precomputed_keywords"] = rule_tokens | guidance_tokens


def _first_sentence(text: str) -> str:
    """Return the first sentence of `text`. Sentence boundary = first
    `. ` / `? ` / `! ` or end-of-string.
    """
    if not text:
        return ""
    match = _SENTENCE_END_RE.search(text)
    return text[: match.start()] if match else text


def _tokenize(text: str) -> set[str]:
    """Lowercase, find token-like substrings, drop stopwords + length-1 tokens.

    Single-character tokens are dropped because they're almost always
    tokenization artifacts — "what's" splits into "what" + "s", and the bare
    "s" then incidentally matches the trailing "s" left over from other
    apostrophe-split words in entries' keyword sets, producing spurious
    overlap. Length-2 tokens (e.g. "lv", "nb") survive — those are real
    brand initialisms.
    """
    if not text:
        return set()
    return {tok for tok in _TOKEN_RE.findall(text.lower()) if tok not in _STOPWORDS and len(tok) > 1}


def _tokenize_strings(strings: list[str]) -> set[str]:
    """Tokenize each string in `strings` and union the results."""
    result: set[str] = set()
    for s in strings:
        if isinstance(s, str):
            result |= _tokenize(s)
    return result
