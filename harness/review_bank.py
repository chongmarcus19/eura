"""Which photo does this persona show her?

v1 pairs on GENDER and FORMALITY and nothing else, because nothing else exists: Drive returns
`{name, modified, id, link}` with no captions and no taste tags (ledger F-008). The filenames
do carry real signal — they are Reddit post titles, so `mens_casual_40m_is_it_time_to_retire_15`
says more than its category does — but that signal is for a human reading the report, not for
matching.

CLASSIFICATION IS BORROWED, NOT REWRITTEN. `categorize()` lives in the shared selector that the
pipeline audit already runs on. A second copy here would be a second thing to drift, and this
project has paid for that twice (the persona roster, the scenario bank). If a prefix is added
there, this file gets it for free.

ONE PHOTO PER SESSION IN v1, and this is a correctness constraint rather than a simplification.
The 83-photo pool is 83 different strangers. Send two and the second is a different body in a
different wardrobe, so any continuity failure downstream is unattributable — Eura mishandling
the thread and the bank handing her a new person look identical in the transcript. Sessions with
several photos become meaningful when the founder folders land, because those are one real
person photographed repeatedly.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = ["Photo", "PhotoBank", "AUDIT_POOL", "ensure_backend_env"]

#: The on-body pool. NOT "Eura Test Images" (26, the local taste-calibration set) and NOT
#: "Eura Visuals QA" (the MMS folder) — three folders whose names invite exactly this mistake,
#: which is ledger F-016. Pinned here so a caller never has to remember which is which.
AUDIT_POOL = "Eura Visual QA (pipeline)"


@dataclass(frozen=True)
class Photo:
    """One candidate, carrying what the replay log needs to find it again."""

    name: str
    drive_id: str
    link: str
    category: str

    @property
    def gender(self) -> str:
        """men / women / unknown, from the filename prefix.

        `unknown` is returned rather than guessed. A neutral filename handed to a men's run is a
        judgement call that belongs to the caller, and quietly assuming would put a women's
        outfit in front of a male persona — a run where every stage fights its inputs and reads
        as a pipeline failure that is not one.
        """
        if self.category.startswith("mens_"):
            return "men"
        if self.category.startswith("womens_"):
            return "women"
        return "unknown"

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "drive_id": self.drive_id, "link": self.link,
                "category": self.category, "gender": self.gender}


class PhotoBank:
    """The pool, filtered per persona, picked deterministically."""

    def __init__(self, images: list[dict[str, Any]], folder: str = AUDIT_POOL):
        self.folder = folder
        self.photos = [
            Photo(name=i["name"], drive_id=i.get("id", ""), link=i.get("link", ""),
                  category=_categorize(i["name"]))
            for i in images
            if i.get("name")
        ]

    @classmethod
    def from_drive(cls, folder: str = AUDIT_POOL) -> PhotoBank:
        """Read the live folder. Kept separate from __init__ so the selection logic stays
        testable with no credentials and no network."""
        ensure_backend_env()
        from board_mcp.drive_images import list_images

        return cls(list_images(folder), folder=folder)

    def for_gender(self, gender: str) -> list[Photo]:
        """Candidates for a persona of this gender.

        `unknown` is EXCLUDED rather than shared. See Photo.gender: an unclassifiable filename
        is a caller's decision, and the cost of guessing wrong is a whole run of stages fighting
        their inputs.
        """
        want = {"male": "men", "female": "women", "men": "men", "women": "women"}.get(
            gender.lower(), gender.lower())
        return [p for p in self.photos if p.gender == want]

    def pick(self, gender: str, key: str, category: str | None = None) -> Photo | None:
        """One photo for this persona, stable for a given `key`.

        DETERMINISTIC BY HASH, not by random choice. A run has to be replayable from its log, and
        `random` would need a seed threaded through every caller to get there. Hashing the key
        means the same persona in the same pool draws the same photo next week — and a DIFFERENT
        persona draws a different one, so a two-persona run does not accidentally show both of
        them the same outfit and call it coverage.

        Returns None rather than falling back to another gender when the pool has nothing. An
        empty women's arm is a fact the report should state (ledger F-009), not something the
        bank papers over.
        """
        candidates = self.for_gender(gender)
        if category:
            narrowed = [p for p in candidates if p.category == category]
            candidates = narrowed or candidates
        if not candidates:
            return None
        ordered = sorted(candidates, key=lambda p: p.name)
        digest = hashlib.sha256(key.encode("utf-8")).digest()
        return ordered[int.from_bytes(digest[:8], "big") % len(ordered)]

    def coverage(self) -> dict[str, int]:
        """Counts by gender, for the report's own honesty about a thin arm."""
        out: dict[str, int] = {}
        for p in self.photos:
            out[p.gender] = out.get(p.gender, 0) + 1
        return out


def _categorize(filename: str) -> str:
    """The shared selector's classifier, or a safe stand-in when it is unreachable.

    The import is lazy and guarded because the selector lives in skills/ and needs a sys.path
    entry the audit's persona loader installs. A hard failure here would take the whole loop down
    over a filename prefix, which is a bad trade — but the fallback returns "uncategorized"
    rather than a guess, so a broken import shows up as an empty gender filter (loud) instead of
    a subtly wrong pairing (silent).
    """
    try:
        from .pipeline_audit.personas import _load_selector_roster

        _load_selector_roster()
        from select_photos import categorize

        return categorize(filename)
    except Exception:
        return "uncategorized"


def ensure_backend_env() -> None:
    """Put backend/ on the path AND load backend/.env.

    THE .env HALF IS THE ONE THAT BITES. Every other Drive caller in this repo reaches Drive
    through an MCP server, and those servers load backend/.env themselves at startup — so the
    credentials appear to "just be there" right up until something imports board_mcp.drive_images
    directly, which is what this module does. The first live run died here with
    `missing Drive credentials: GOOGLE_OAUTH_*` after every offline test passed, because a test
    that stubs Drive can never exercise the thing that loads its credentials.

    Idempotent, and never overrides a variable already set: a run on a box that exports these in
    the real environment must not have them replaced by whatever is in a checked-out .env.
    """
    import sys

    backend = Path(__file__).resolve().parents[1] / "backend"
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    try:
        from dotenv import load_dotenv

        load_dotenv(backend / ".env", override=False)
    except Exception:  # noqa: BLE001 — a missing dotenv is not a reason to fail the run
        pass
