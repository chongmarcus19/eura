"""Machine-readable view of the audit persona roster.

**This file no longer holds a roster.** It LOADS one from the shared skill at
`skills/eura-pipeline-audit/references/personas.md`, which is the single source
of truth for both execution surfaces — an EC2 batch run and a claude.ai session
now read the same six personas from the same file.

Why a loader and not a copy: the previous version transcribed three personas by
hand and carried a `tests_roundtrip()` to catch the drift that transcription
invites. It did not catch this one — the shared skill grew to six personas with
a `gender` field while this copy stayed at three men, and every EC2 audit since
PR #571 silently ran the old roster. A copy that needs a test to stay honest is
a copy that will eventually be wrong; parsing removes the second artifact
instead of policing it.

The seed blocks in that markdown are literal `set_profile(...)` calls, so they
parse with `ast` — no bespoke format, and a malformed block fails loudly at
import rather than seeding a subtly wrong persona.

Gender and the per-gender rotation tables come from the shared selector
(`scripts/select_photos.py`), for the same reason: one definition, not two.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path
from typing import Any

__all__ = [
    "GENDERS", "PERSONAS", "ROTATIONS", "SHARED_SKILL",
    "gender_of", "pair_for_index", "seed_kwargs", "tests_roundtrip",
]

# harness/pipeline_audit/ -> harness/ -> repo root -> skills/eura-pipeline-audit
SHARED_SKILL = Path(__file__).resolve().parents[2] / "skills" / "eura-pipeline-audit"
_REFERENCE = SHARED_SKILL / "references" / "personas.md"
_SCRIPTS = SHARED_SKILL / "scripts"


class PersonaError(RuntimeError):
    pass


def _load_seed_blocks() -> dict[str, dict]:
    """Parse every `set_profile(...)` block out of the shared personas.md."""
    if not _REFERENCE.is_file():
        raise PersonaError(
            f"shared persona roster not found at {_REFERENCE}. The harness reads the "
            "skill directly rather than keeping a copy; check the repo layout."
        )
    md = _REFERENCE.read_text(encoding="utf-8")
    blocks = re.findall(r"(set_profile\(.*?\n\))", md, re.S)
    if not blocks:
        raise PersonaError(f"no set_profile blocks found in {_REFERENCE}")

    out: dict[str, dict] = {}
    for b in blocks:
        call = ast.parse(b, mode="eval").body
        kw = {k.arg: ast.literal_eval(k.value) for k in call.keywords}
        uid = kw.get("user_id")
        if not uid:
            raise PersonaError("a set_profile block has no user_id")
        out[uid] = kw
    return out


def _load_selector_roster() -> tuple[dict[str, dict], dict[str, list], tuple[str, ...]]:
    """Borrow gender + rotation tables from the shared selector.

    Imported by path rather than copied so adding a persona stays a one-file
    change in the skill.
    """
    if str(_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS))
    try:
        import select_photos  # type: ignore
    except ImportError as e:  # pragma: no cover - layout error, not a run error
        raise PersonaError(f"cannot import shared selector from {_SCRIPTS}: {e}") from e
    rotations = {g: list(pairs) for g, pairs in select_photos.PERSONA_ROTATIONS.items()}
    return dict(select_photos.PERSONAS), rotations, tuple(select_photos.GENDERS)


_SEEDS = _load_seed_blocks()
_META, ROTATIONS, GENDERS = _load_selector_roster()

# Merge: seed data from the markdown, gender/name/summary from the selector.
PERSONAS: dict[str, dict[str, Any]] = {}
for _uid, _seed in _SEEDS.items():
    _m = _META.get(_uid, {})
    PERSONAS[_uid] = {**_seed, "gender": _m.get("gender"), "name": _m.get("name")}


def gender_of(user_id: str) -> str:
    g = PERSONAS[user_id].get("gender")
    if not g:
        raise PersonaError(f"{user_id} has no gender in the shared selector roster")
    return g


def pair_for_index(index: int, gender: str = "male") -> tuple[str, str]:
    """Which persona pair runs at this rotation index, for this gender.

    One run is one gender — there are no cross-gender pairings, so the caller
    must say which table it is drawing from.
    """
    if gender not in ROTATIONS:
        raise PersonaError(f"unknown gender {gender!r}; expected one of {tuple(ROTATIONS)}")
    table = ROTATIONS[gender]
    return tuple(table[index % len(table)])  # type: ignore[return-value]


def seed_kwargs(user_id: str) -> dict:
    """kwargs for eura-profile-injection's set_profile, exactly as pinned.

    `gender` and `name` are roster metadata the selector reads — they are NOT
    seed data and the MCP does not accept them, so they are stripped here.
    """
    p = PERSONAS[user_id]
    return {
        "user_id": p["user_id"],
        "taste_identity": p["taste_identity"],
        "known_facts": p["known_facts"],
        "colors": p["colors"],
        "owns": p["owns"],
    }


def tests_roundtrip() -> dict:
    """Preflight: is the shared roster loadable and internally consistent?

    There is no longer a local copy to diff against — that was the bug. What is
    worth checking now is that the two halves of the shared skill agree with
    each other: every persona with seed data has selector metadata, and every
    persona named in a rotation table actually exists.
    """
    problems: list[str] = []

    for uid, p in PERSONAS.items():
        if not p.get("gender"):
            problems.append(f"{uid} has seed data but no selector entry (gender missing)")
        for field in ("taste_identity", "known_facts", "colors", "owns"):
            if field not in p:
                problems.append(f"{uid} seed block is missing {field}")

    for uid in _META:
        if uid not in PERSONAS:
            problems.append(f"{uid} is in the selector roster but has no set_profile block")

    for g, table in ROTATIONS.items():
        for pair in table:
            for uid in pair:
                if uid not in PERSONAS:
                    problems.append(f"rotation[{g}] names unknown persona {uid}")
                elif PERSONAS[uid].get("gender") != g:
                    problems.append(f"rotation[{g}] contains {uid}, whose gender is "
                                    f"{PERSONAS[uid].get('gender')}")

    by_gender = {g: sorted(u for u, p in PERSONAS.items() if p.get("gender") == g)
                 for g in GENDERS}
    return {
        "ok": not problems,
        "count": len(PERSONAS),
        "source": str(_REFERENCE),
        "by_gender": by_gender,
        "problems": problems,
    }
