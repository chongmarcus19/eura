"""Scenario bank — 20 templates (15 standard L/M/H + 4 B-type + the P1 probe).

This module deliberately **re-exports** the dicts that already live in the
shared skill's `scripts/select_photos.py` rather than transcribing
`references/scenarios.md` into a second Python copy.

Why: the selector carries its own machine copy with the comment "Kept in sync by
hand; the reference file is the human-readable source of truth and this is the
machine copy." A third hand-maintained copy is a third thing to drift, and the
selector's copy is the one that actually decides what runs. Re-exporting makes
`scenarios.py == select_photos.py` true by construction instead of by
discipline, so the audit can never score a scenario the selector didn't assign.

It now re-exports from the SHARED selector rather than a local copy. The local
copy is exactly how the EC2 runner ended up a whole enhancement round behind.
"""
from __future__ import annotations

import re
from pathlib import Path

from .personas import SHARED_SKILL, _load_selector_roster  # noqa: F401  (path setup)

_load_selector_roster()  # puts the shared scripts/ dir on sys.path
from select_photos import B_SCENARIOS, PROBE, SCENARIOS  # noqa: E402

__all__ = ["SCENARIOS", "B_SCENARIOS", "PROBE", "ALL_SCENARIOS", "get", "tests_roundtrip"]

#: Every template, keyed by id. Standard templates carry band 1/2/3; B-type and
#: the probe carry band 0 (outside the formality ordering).
ALL_SCENARIOS: dict[str, dict] = {
    **{k: dict(v, id=k) for k, v in SCENARIOS.items()},
    **{k: dict(v, id=k) for k, v in B_SCENARIOS.items()},
    "P1": dict(PROBE, id="P1"),
}

# The scenario bank lives in the shared skill, same as the persona roster —
# a local copy is what let the EC2 runner drift a whole enhancement round.
_REFERENCE = (Path(__file__).resolve().parents[2] / "skills" / "eura-pipeline-audit"
              / "references" / "scenarios.md")


def get(scenario_id: str) -> dict:
    """Look up a template by id, e.g. 'M1' or 'B4'."""
    try:
        return ALL_SCENARIOS[scenario_id]
    except KeyError as e:
        raise KeyError(
            f"unknown scenario {scenario_id!r}; known ids: {sorted(ALL_SCENARIOS)}"
        ) from e


def tests_roundtrip() -> dict:
    """Re-verify the Python bank against references/scenarios.md.

    Returns {"ok": bool, "missing_in_py": [...], "missing_in_md": [...],
             "field_mismatches": [...]}. Called by the audit's --verify path so a
    drifted bank is caught before a 30-minute run, not after.
    """
    md = _REFERENCE.read_text(encoding="utf-8")
    md_ids = set(re.findall(r"\*\*([LMHPB]\d)\s*—", md))
    py_ids = set(ALL_SCENARIOS)

    mismatches: list[str] = []
    for block in re.split(r"\n\*\*(?=[LMHPB]\d\s*—)", md):
        m = re.match(r"([LMHPB]\d)\s*—", block)
        if not m or m.group(1) not in ALL_SCENARIOS:
            continue
        sid = m.group(1)
        for field in ("occasion", "weather", "said"):
            hit = re.search(rf"{field}:\s*(?:`([^`]*)`|\*\(omit entirely\)\*)", block)
            want = hit.group(1) if hit else None
            got = ALL_SCENARIOS[sid].get(field)
            if (want or None) != (got or None):
                mismatches.append(f"{sid}.{field}: md={want!r} py={got!r}")

    return {
        "ok": not (md_ids - py_ids) and not (py_ids - md_ids) and not mismatches,
        "count": len(py_ids),
        "missing_in_py": sorted(md_ids - py_ids),
        "missing_in_md": sorted(py_ids - md_ids),
        "field_mismatches": mismatches,
    }
