"""The audit state manifest — `audit_state.json` in Drive folder `Eura Coaching Audit`.

Schema and field semantics: references/state-schema.md.

State goes through `eura-board`'s Drive tools rather than the harness's own
Drive client, so this port writes to exactly the same place the CD skill does
and the two share one history. Marcus and Wahab run from different machines; a
local file would fork immediately (state-schema.md).

Concurrency is last-write-wins by design — see the schema's "Concurrency" note.
Nothing here adds locking.
"""
from __future__ import annotations

import json
from datetime import date
from typing import Any

AUDIT_FOLDER = "Eura Coaching Audit"
STATE_FILENAME = "audit_state.json"
SCHEMA_VERSION = 1


def initial_state(today: str | None = None) -> dict:
    """First-run manifest, verbatim from references/state-schema.md.

    `photos` starts empty on purpose: every Drive photo is then unused and the
    first selection is purely stratified. Pre-populating it from the listing
    would make "never tested" meaningless.
    """
    return {
        "version": SCHEMA_VERSION,
        "created": today or date.today().isoformat(),
        "last_run": None,
        "run_count": 0,
        "persona_rotation_index": 0,
        "photos": {},
        "runs": [],
    }


async def load_state(board) -> tuple[dict, bool]:
    """Read the manifest from Drive.

    Returns (state, found). `found: false` is the expected first-run answer, not
    an error (SKILL.md Step 0). A manifest that exists but does not parse is
    also treated as first-run: state-schema.md says initialize fresh rather than
    attempt repair.
    """
    res = await board.read_from_drive(STATE_FILENAME, AUDIT_FOLDER)

    if not res or res.get("found") is False:
        return initial_state(), False

    content = res.get("content")
    if content is None:
        return initial_state(), False

    if isinstance(content, dict):
        state = content
    else:
        try:
            state = json.loads(content)
        except (json.JSONDecodeError, TypeError):
            return initial_state(), False

    if not isinstance(state, dict) or "photos" not in state:
        return initial_state(), False

    state.setdefault("version", SCHEMA_VERSION)
    state.setdefault("photos", {})
    state.setdefault("runs", [])
    state.setdefault("run_count", len(state.get("runs", [])))
    state.setdefault("persona_rotation_index", 0)
    return state, True


async def save_state(board, state: dict) -> dict:
    """Overwrite the manifest in Drive.

    SKILL.md Step 4: "Do not skip the manifest write. A run that produced a
    report but did not update usage counts will cause the next run to re-select
    the same photos, and the coverage tracking silently becomes fiction."
    """
    return await board.save_to_drive(
        filename=STATE_FILENAME,
        content=json.dumps(state, indent=2),
        folder=AUDIT_FOLDER,
    )


def validate(state: dict) -> list[str]:
    """Structural check against references/state-schema.md. Returns problems."""
    problems: list[str] = []
    for field, typ in (
        ("version", int), ("run_count", int), ("persona_rotation_index", int),
        ("photos", dict), ("runs", list),
    ):
        if field not in state:
            problems.append(f"missing field {field!r}")
        elif not isinstance(state[field], typ):
            problems.append(f"{field!r} should be {typ.__name__}, got {type(state[field]).__name__}")
    for fn, entry in (state.get("photos") or {}).items():
        if not isinstance(entry, dict):
            problems.append(f"photos[{fn!r}] is not an object")
            continue
        for field in ("category", "usage_count", "history"):
            if field not in entry:
                problems.append(f"photos[{fn!r}] missing {field!r}")
    return problems


def summarize(state: dict) -> dict[str, Any]:
    photos = state.get("photos") or {}
    used = [p for p in photos.values() if (p.get("usage_count") or 0) > 0]
    return {
        "run_count": state.get("run_count", 0),
        "last_run": state.get("last_run"),
        "rotation_index": state.get("persona_rotation_index", 0),
        "photos_tracked": len(photos),
        "photos_used": len(used),
        "total_usages": sum((p.get("usage_count") or 0) for p in photos.values()),
    }
