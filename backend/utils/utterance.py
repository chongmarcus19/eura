"""Is this the same thing said again, or a new thing said?

WHY THIS EXISTS. Hume does not always send one POST per utterance. It sends a GROWING transcript:
the same spoken sentence arrives two or three times, each time longer or repunctuated, as ASR
finalises. Prod, 2026-08-31, one session:

    17:33:58  messages=43   "It's right now summer in Texas, so it's going to be like."
    17:34:05  messages=43   "It's right now summer in Texas, so it's gonna be like 80 degrees. It's pretty hot."

    17:36:25  messages=117  "What are the latest trends going on in fashion right now."
    17:36:30  messages=117  "What are the latest trends going on in fashion right now?"

Both pairs were answered TWICE. The first pair had her answer a sentence that stopped mid-clause
("...going to be like.") with a weather reading, and then answer it again after he finished it —
the second answer still built on the first one's assumption. The second pair had her answer, then
answer again with "Already gave you the rundown last turn" — scolding the user for a transport
artifact.

THE DISCRIMINATOR IS THE MESSAGE COUNT, not the text. Look at the numbers above: `messages` is
IDENTICAL across each pair. Hume's conversation array did not grow — the second POST REPLACED the
last user message rather than appending a new one. A genuinely new turn always grows the array
(the same session went 2 -> 5 -> 8 -> 21 across real turns). So:

    same message count + a different last-user-message  ==  a revision, by construction

That is a structural fact about the payload, not a guess about the words, which is why it is the
primary gate here and the text comparison below is only the corroborating leg. A similarity
threshold alone would be a tuned number on a path where a false positive silently eats real speech.

`is_duplicate_request` (controller/session_state.py) is the older, coarser version of this: an
exact MD5 of `lower().strip()` inside 5 seconds. It catches a verbatim retransmit and nothing else
— "...right now." and "...right now?" hash differently. It stays where it is; this module is the
resolution it was missing.

NO FUZZY-MATCH DEPENDENCY. `rapidfuzz` is not a production dep of this backend and one comparison
per turn does not justify adding it. `difflib.SequenceMatcher` is stdlib and fast enough on
utterance-length strings.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

__all__ = ["normalize", "classify_revision", "SIMILARITY_FLOOR"]

# Word tokens for the PREFIX test only. Punctuation is dropped here and nowhere else: a revision
# adds words, and interior punctuation moves freely as ASR finalises. Prod, messages=114 both
# times: "No." -> "No, I want to talk to you a little." The comma lands ON the shared word, so
# comparing whitespace-split tokens reads "no," != "no" and misses a real revision pair.
_WORD_RE = re.compile(r"[a-z0-9&']+")

# Typographic apostrophes reach us from STT and from the iOS keyboard alike. Folded rather than
# stripped so "it's" and "it’s" collapse to one token instead of two different ones. Same set
# services/mart/reference_card.py folds, for the same reason.
_APOSTROPHES = {"’": "'", "‘": "'", "ʼ": "'", "´": "'"}

# Spoken-form variants that ASR alternates between within a single revised utterance. Deliberately
# TINY: this is not a general contraction expander, it is the specific set observed flipping across
# a revision pair, where the flip is the only reason the strings differ. "gonna"/"going to" is the
# one that broke the Texas turn.
_SPOKEN_VARIANTS = (
    (r"\bgonna\b", "going to"),
    (r"\bwanna\b", "want to"),
    (r"\bgotta\b", "got to"),
    (r"\bkinda\b", "kind of"),
    (r"\bcuz\b", "because"),
    (r"\b'?cause\b", "because"),
)

_WS_RE = re.compile(r"\s+")
# Terminal punctuation only. Interior punctuation is left alone — "H&M" and "5\"" carry meaning,
# and this normalizer is also the thing that has to NOT decide two different sentences are one.
_TERMINAL_PUNCT_RE = re.compile(r"[\s.,!?;:…]+$")

# How close two utterances must read, once normalized, before the text leg agrees they are the
# same utterance revised. Only consulted when neither the exact nor the prefix test fired, and
# only ever as the SECOND of two conditions (see the module docstring — message-count parity is
# the first). Set from the observed pairs, not tuned in the abstract: the Texas pair scores ~0.72
# on raw text and ~0.79 normalized, which is why the prefix test carries that case and this floor
# sits above it rather than being lowered to swallow it.
SIMILARITY_FLOOR = 0.85


def normalize(text: str) -> str:
    """Fold the differences that are never meaningful between two renderings of one utterance.

    Case, typographic apostrophes, whitespace runs, trailing punctuation, and the handful of
    spoken-form variants ASR flips between. Everything else is left intact.
    """
    out = (text or "").strip().lower()
    for raw, plain in _APOSTROPHES.items():
        out = out.replace(raw, plain)
    for pattern, replacement in _SPOKEN_VARIANTS:
        out = re.sub(pattern, replacement, out)
    out = _WS_RE.sub(" ", out)
    return _TERMINAL_PUNCT_RE.sub("", out).strip()


def classify_revision(previous: str, current: str) -> tuple[str, float]:
    """How does `current` relate to `previous`? Returns (kind, similarity).

    kind is one of:
      ``"exact"``   — identical once normalized. A verbatim retransmit.
      ``"prefix"``  — `current` starts with `previous` (or vice versa) and adds words. The
                      completed-thought case: "...so it's going to be like." -> "...like 80 degrees."
      ``"similar"`` — neither, but they read as the same sentence (>= SIMILARITY_FLOOR).
      ``""``        — unrelated. A genuinely new turn.

    The similarity float is returned on every branch so the detect-only log can record what the
    threshold WOULD have decided, which is the whole point of shipping the detector before the
    behaviour.

    Text only. This function does not know about message counts, sessions or time — the caller
    owns those, and the caller is what must not act on this verdict alone.
    """
    prev_n, curr_n = normalize(previous), normalize(current)
    if not prev_n or not curr_n:
        return "", 0.0

    similarity = SequenceMatcher(None, prev_n, curr_n).ratio()

    if prev_n == curr_n:
        return "exact", 1.0
    # Word-boundary-aware, so "the shirt" is not read as a prefix of "the shirts". A revision
    # extends an utterance with WORDS; a different word is a different utterance.
    prev_words, curr_words = _WORD_RE.findall(prev_n), _WORD_RE.findall(curr_n)
    shorter, longer = sorted((prev_words, curr_words), key=len)
    if shorter and longer[: len(shorter)] == shorter:
        return "prefix", similarity
    if similarity >= SIMILARITY_FLOOR:
        return "similar", similarity
    return "", similarity
