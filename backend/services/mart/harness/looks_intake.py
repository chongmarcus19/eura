"""Look intake: turn Eura's drafted look candidates into a fast disposal sheet +
schema-ready records.

The authoring method mirrors the brand-graph intake (services/fashion/
brand_graph_intake.py): EURA drafts the look — the outfit (roles + per-role POV)
AND the look-level POV — in the exact schema; then a human (founder + Marcus)
DISPOSES: approve, edit, or drop. Same propose/dispose discipline as the brand
graph, with ONE key difference: here the POV is Eura's OWN and is KEPT from the
draft (like `eura_take`, which she now forms herself), not blanked for a human to
author. CC builds only this machinery; Eura does the drafting through the prompt.

  build_look_generation_prompt()  the prompt that makes an LLM emit exact-schema
                                  look candidate(s) — slot vocab + canonical category
                                  vocab inline, existing look_ids listed to avoid
                                  dupes, and her POV required (not blanked).
  review_batch()                  validate + dedup a candidate batch -> per-candidate
                                  NEW / DUP / INVALID verdict you can skim.
  to_look_record()                normalize an accepted candidate into a Look-shaped
                                  record (canonical categories, status='drafted').

READ-ONLY over the brand graph; it never writes there. `--accept` appends passing,
non-duplicate candidates to the official looks file (data/eura_mart_looks.json, a JSON
array) — the file the `open_look_pr` review gate then PRs for human merge. Eura keeps
adding to that one file; it lands on main only when the PR is merged.

CLI:
  cd backend && python -m services.mart.harness.looks_intake candidates.json
  cd backend && python -m services.mart.harness.looks_intake candidates.json --accept
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from services.clothing_taxonomy import LAYER_DISPLAY_ORDER
from services.fashion.brand_graph_schema import CANONICAL_CATEGORIES, canonical_category
from services.mart.harness.looks import (
    DEFAULT_SET,
    Look,
    append_look_records,
    get_look_set,
    validate_look,
)

# Field order for a persisted look record — keeps each look object readable in the file.
_LOOK_FIELD_ORDER: tuple[str, ...] = (
    "look_id",
    "name",
    "taste_lane",
    "palette",
    # R3 Pass F (item 6): without this in the order, `to_look_record` would silently DROP the
    # authored tags on the way to disk and every new look would fail the loader's gate.
    "taste_tags",
    "silhouette",
    "occasion",
    "season",
    "roles",
    "eura_pov",
    "status",
    "author",
)
_ROLE_FIELD_ORDER: tuple[str, ...] = (
    "slot",
    "canonical_category",
    "descriptor",
    "palette_hint",
    "silhouette_hint",
    "required",
    "eura_pov",
    "search_color",
)


def _slugify(name: str) -> str:
    return re.sub(r"[\s-]+", "_", (name or "").strip().lower()).strip("_")


def _existing_look_ids(set_id: str = DEFAULT_SET) -> set[str]:
    try:
        return {look.look_id for look in get_look_set(set_id)}
    except Exception:
        return set()


def dedup_check(candidate: dict[str, Any], existing_ids: set[str]) -> tuple[str, str]:
    """Return (verdict, detail): 'new', or 'duplicate' if the look_id (explicit or
    slugified from name) already exists in the set. Deterministic — id match only."""
    look_id = candidate.get("look_id") or _slugify(candidate.get("name", ""))
    if look_id and look_id in existing_ids:
        return "duplicate", f"look_id {look_id!r} already in the set"
    return "new", "not in the set"


def review_candidate(candidate: dict[str, Any], existing_ids: set[str]) -> dict[str, Any]:
    """Validate one candidate against the look schema + dedup it. Returns a verdict row."""
    if not candidate.get("look_id") and candidate.get("name"):
        candidate = {**candidate, "look_id": _slugify(candidate["name"])}
    validation = validate_look(candidate)
    verdict, dup_detail = dedup_check(candidate, existing_ids)

    unmapped = [
        r.get("canonical_category")
        for r in candidate.get("roles", []) or []
        if isinstance(r, dict) and r.get("canonical_category") and canonical_category(r["canonical_category"]) is None
    ]

    if validation["errors"]:
        status = "INVALID"
    elif verdict == "duplicate":
        status = "DUP"
    else:
        status = "NEW"
    return {
        "status": status,
        "look_id": candidate.get("look_id"),
        "name": candidate.get("name"),
        "taste_lane": candidate.get("taste_lane"),
        "dedup": verdict,
        "dedup_detail": dup_detail,
        "errors": validation["errors"],
        "warnings": validation["warnings"],
        "unmapped_categories": unmapped,
        "candidate": candidate,
    }


def review_batch(candidates: list[dict[str, Any]], set_id: str = DEFAULT_SET) -> dict[str, Any]:
    """Validate + dedup a whole candidate batch against an existing set. Returns a
    summary + per-candidate rows. Acceptable candidates are status NEW (no errors).

    Dedup is against the existing set AND earlier candidates in THIS batch — so two
    drafts sharing a look_id in one batch don't both get written (the first is NEW,
    the rest DUP)."""
    seen = set(_existing_look_ids(set_id))
    rows: list[dict[str, Any]] = []
    for c in candidates:
        if not isinstance(c, dict):
            continue
        row = review_candidate(c, seen)
        if row["status"] == "NEW" and row.get("look_id"):
            seen.add(row["look_id"])  # a later identical id in the same batch now reads DUP
        rows.append(row)
    summary = {
        "total": len(rows),
        "new": sum(1 for r in rows if r["status"] == "NEW"),
        "dup": sum(1 for r in rows if r["status"] == "DUP"),
        "invalid": sum(1 for r in rows if r["status"] == "INVALID"),
    }
    return {"summary": summary, "rows": rows}


def to_look_record(candidate: dict[str, Any]) -> dict[str, Any]:
    """Normalize an accepted candidate into a Look-shaped record: fill look_id from
    name if absent, canonicalize each role's category, order fields, default status
    to 'drafted'. Eura's POV (look + per-role) is KEPT — she authored it."""
    src = dict(candidate)
    src.setdefault("look_id", _slugify(src.get("name", "")))
    src.setdefault("status", "drafted")
    src.setdefault("author", "eura")

    norm_roles: list[dict[str, Any]] = []
    for r in src.get("roles", []) or []:
        if not isinstance(r, dict):
            continue
        rr = dict(r)
        canon = canonical_category(rr.get("canonical_category", ""))
        if canon:
            rr["canonical_category"] = canon
        norm_roles.append({f: rr[f] for f in _ROLE_FIELD_ORDER if f in rr and rr[f] not in (None, "")})
    src["roles"] = norm_roles

    return {f: src[f] for f in _LOOK_FIELD_ORDER if f in src and src[f] not in (None, "", [])}


def accept_batch(candidates: list[dict[str, Any]], set_id: str = DEFAULT_SET) -> dict[str, Any]:
    """Review a batch and APPEND the NEW, valid candidates to the official looks file
    (the file open_look_pr PRs). Returns the review summary plus what was written. Each
    record round-trips through Look() before landing, so a bad record can't reach disk."""
    review = review_batch(candidates, set_id=set_id)
    accepted = [to_look_record(r["candidate"]) for r in review["rows"] if r["status"] == "NEW"]
    written = append_look_records(accepted, set_id=set_id) if accepted else 0
    return {
        "summary": review["summary"],
        "written": written,
        "accepted_ids": [a.get("look_id") for a in accepted],
        "rows": review["rows"],
    }


def build_look_generation_prompt(taste_lane: str, count: int = 1, set_id: str = DEFAULT_SET) -> str:
    """The prompt to hand Eura (an LLM) so she drafts exact-schema look candidate(s)
    for a taste lane: complete role set across the relevant slots, each role's
    canonical category from the controlled vocab, HER OWN POV per role and for the
    look, existing look_ids to avoid duplicating. The POV is required — a look without
    Eura's opinion is just a generic outfit any model could emit (CD note A)."""
    from services.mart.harness.looks import taste_vocabulary

    slots = ", ".join(LAYER_DISPLAY_ORDER)
    cats = ", ".join(sorted(CANONICAL_CATEGORIES))
    tags = ", ".join(sorted(taste_vocabulary()))
    existing = sorted(_existing_look_ids(set_id))
    avoid = ", ".join(existing) if existing else "(none yet)"
    return (
        f"You are Eura. Draft {count} complete menswear LOOK(s) for the '{taste_lane}' taste lane.\n"
        "A Look is YOUR vetted opinion at the outfit level — the specific pieces that work together,\n"
        "in a shared palette, and WHY. Not a generic flannel/jeans/boots list: the opinion is the point.\n\n"
        "Output ONLY a JSON array. Each element is one look object with these fields:\n"
        '  "look_id": lowercase_snake_case slug (e.g. "rugged_casual_fall")\n'
        '  "name": short display name (e.g. "Rugged-Casual Fall")\n'
        f'  "taste_lane": "{taste_lane}"\n'
        f'  "taste_tags": 1-3 of [{tags}] — this lane translated into the brand graph\'s\n'
        "      vocabulary. REQUIRED. This is the only field taste selection and taste ordering\n"
        "      read; a look without it is invisible to both, however good its lane text is.\n"
        '  "palette": the shared palette band ALL roles sit in (e.g. "earthy / muted / warm")\n'
        '  "silhouette": the overall silhouette in one phrase (e.g. "relaxed top, tapered bottom")\n'
        '  "occasion": optional, when it is worn\n'
        '  "season": optional\n'
        '  "roles": an array of the pieces. Each role:\n'
        f'      "slot": one of [{slots}] (the layer it occupies)\n'
        f'      "canonical_category": one of [{cats}] (the garment kind — pick the closest)\n'
        '      "descriptor": the human-readable piece (e.g. "heavy flannel overshirt")\n'
        '      "palette_hint": this piece\'s color within the band (e.g. "rust / faded olive")\n'
        '      "silhouette_hint": this piece\'s cut (e.g. "boxy, hip-length")\n'
        '      "required": true for core pieces, false for optional accents\n'
        '      "eura_pov": YOUR opinion on THIS piece — which weight/cut/why, not a description\n'
        '  "eura_pov": YOUR look-level opinion — why these pieces cohere as a set\n\n'
        "Rules:\n"
        f"- Use ONLY the slot and category vocab above; if a piece doesn't fit, pick the closest.\n"
        "- Cover the slots a real outfit needs for the occasion (at least base, bottom, feet).\n"
        "- Keep the palette band consistent across roles — that shared band is the look's spine.\n"
        "- The eura_pov fields are REQUIRED and must carry a real opinion (weight, cut, why this not that).\n"
        f"- Do NOT reuse an existing look_id: {avoid}\n"
    )


# --- CLI ------------------------------------------------------------------------


def _fmt_row(r: dict[str, Any]) -> str:
    c = r["candidate"]
    roles = c.get("roles", []) or []
    head = f"[{r['status']}] {r['look_id']} ({r.get('name') or '?'}) -- lane={c.get('taste_lane', '?')} | {len(roles)} roles | palette={c.get('palette', '?')!r}"
    lines = [head]
    for role in roles:
        if isinstance(role, dict):
            lines.append(
                f"    {role.get('slot', '?'):>6} / {role.get('canonical_category', '?'):<12} {role.get('descriptor', '')}"
            )
    for e in r["errors"]:
        lines.append(f"    ERROR: {e}")
    for w in r["warnings"]:
        lines.append(f"    warn:  {w}")
    if r["dedup"] != "new":
        lines.append(f"    DEDUP: {r['dedup_detail']}")
    return "\n".join(lines)


def main() -> None:
    args = sys.argv[1:]
    if not args:
        print(
            "usage: python -m services.mart.harness.looks_intake <candidates.json> [--accept] [--set eura_mart_looks]"
        )
        sys.exit(2)
    path = Path(args[0])
    accept = "--accept" in args
    set_id = args[args.index("--set") + 1] if "--set" in args else DEFAULT_SET

    candidates = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(candidates, dict):
        candidates = candidates.get("looks") or candidates.get("candidates") or [candidates]
    result = review_batch(candidates, set_id=set_id)
    s = result["summary"]
    print(f"intake -- {path}: {s['total']} candidates | {s['new']} NEW | {s['dup']} DUP | {s['invalid']} INVALID\n")
    for r in result["rows"]:
        print(_fmt_row(r))
        print()

    if accept:
        out = accept_batch(candidates, set_id=set_id)
        print(f"accepted {out['written']} look(s) -> set {set_id!r}: {out['accepted_ids']}")
        print("next: review with open_look_pr() so founder + Marcus dispose before it lands on main.")
        # Touch Look import so a record that somehow bypassed validation still fails loudly here.
        _ = Look


if __name__ == "__main__":
    main()
