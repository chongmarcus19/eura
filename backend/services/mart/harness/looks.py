"""Look schema — a structured outfit (roles + palette + silhouette), the SET-level
layer the single-item harness lacks.

A LOOK is a stored, vetted opinion: Eura's fashion judgment crystallized at the
OUTFIT level ("these roles, in this palette, with this silhouette, work together").
The resolver (piece 2) personalizes it to a user's tier/taste; the grader (piece 3)
QCs the resolved set. This module is just the schema + its registry — the official
data file (`data/eura_mart_looks.json`, a JSON array) is propose/dispose authored via
`looks_intake.py` and reaches main only through the open, unmerged review PR.

A ROLE is the shared dependency across mart / internal-closet / (later) coaching
decomposition. It is keyed on **(slot, canonical_category)** — the SAME two
vocabularies a closet item carries (`layer_position` + category) — so a Look can
resolve OUTWARD to brands AND (later) be decomposed FROM an observed outfit
("you're 80% to this Look, swap the sneakers for chelseas") without a schema change.
We don't build decomposition here; the key just doesn't block it (CD #151).

Vocabularies are BORROWED, never invented:
  slot               the live 8-layer taxonomy
                     (clothing_taxonomy.LAYER_DISPLAY_ORDER):
                     under / base / mid / outer / bottom / full / feet / accent
  canonical_category the 23-token brand-graph vocab
                     (brand_graph_schema.CANONICAL_CATEGORIES) — brand_gate's key,
                     resolved through canonical_category() so aliases ("jeans" ->
                     "denim") flow in.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from services.clothing_taxonomy import LAYER_DISPLAY_ORDER
from services.fashion.brand_graph_schema import canonical_category
from services.mart.garment_vocab import normalize_gender

# The shared role vocab — locked, not invented (CD #149 decision 1).
VALID_SLOTS: frozenset[str] = frozenset(LAYER_DISPLAY_ORDER)

# Where authored looks live. The OFFICIAL looks file is a single JSON array
# (pretty-printed, one look object per element) so a review PR diffs cleanly and a
# newly-drafted look is a clean additive change.
_LOOKS_DIR = Path(__file__).parent / "data"

# set_id -> filename. Mirrors specs._SPEC_SETS (a fixed registry, not a glob), so a
# named set is an explicit, reviewable thing rather than whatever happens to be on disk.
# DEFAULT_SET is the one official file Eura accumulates looks into (board #149); it
# stays committed as an empty array on main — its looks only ever live on the open,
# UNMERGED review PR until founder + Marcus merge it.
DEFAULT_SET = "eura_mart_looks"
_LOOK_SETS: dict[str, str] = {DEFAULT_SET: "eura_mart_looks.json"}

_VALID_STATUS = ("drafted", "approved")


def taste_vocabulary() -> frozenset[str]:
    """The brand graph's taste-direction vocabulary — the ONLY legal values for `Look.taste_tags`.

    Sourced from `brand_graph.taste_direction_vocabulary()`, which derives the vocabulary from the
    graph data (with a ten-value fallback if the graph is unreachable). NOT from
    `brand_gate._GRAPH_TAGS`: that is a hardcoded literal COPY, kept alive only because the frozen
    A/B path depends on it and held to the real vocabulary by a pin test. Reading the copy here
    would make looks a third consumer of a duplicate and turn a latent drift into a live one.

    Called lazily (never at import) so loading a look set does not pull the brand graph in as a
    module-import dependency."""
    from services.fashion.brand_graph import taste_direction_vocabulary

    return frozenset(taste_direction_vocabulary())


@dataclass
class Role:
    """One slot in a Look. slot + canonical_category are the brand-resolution and
    closet-mapping keys; descriptor is the human-readable piece; the hints feed the
    grader (palette co-constrains in v1, silhouette is graded-only); eura_pov is
    Eura's own opinion on this piece (which flannel weight, why these boots) —
    drafted by her, disposed by a human, same discipline as `eura_take`."""

    slot: str
    canonical_category: str
    descriptor: str
    palette_hint: str = ""
    silhouette_hint: str = ""
    required: bool = True  # core role vs optional accent — drives role-coverage grading
    eura_pov: str = ""
    # Engine-facing color OVERRIDE (board #160, Fix 1). Blank = the resolver derives a
    # title-friendly color from palette_hint and normalizes it (rust->brown, ecru->cream).
    # Set this only to override that for a specific role; palette_hint stays the aesthetic
    # name for display/grading.
    search_color: str = ""

    def __post_init__(self) -> None:
        slot = (self.slot or "").strip().lower()
        if slot not in VALID_SLOTS:
            raise ValueError(f"role slot {self.slot!r} not in the 8-layer taxonomy {sorted(VALID_SLOTS)}")
        self.slot = slot
        resolved = canonical_category(self.canonical_category)
        if resolved is None:
            raise ValueError(
                f"role canonical_category {self.canonical_category!r} does not resolve to the "
                "brand-graph vocab (brand_graph_schema.CANONICAL_CATEGORIES / CATEGORY_ALIASES)"
            )
        self.canonical_category = resolved
        if not (self.descriptor or "").strip():
            raise ValueError("role descriptor must be non-empty (the human-readable piece)")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Look:
    """A complete outfit-level opinion. palette is the v1 cross-role co-constraint
    (all roles share the band); silhouette is graded-only in v1. status/author carry
    propose/dispose provenance (drafted by Eura -> approved by a human)."""

    look_id: str
    name: str
    taste_lane: str  # e.g. "rugged-casual fall" — the adaptable template key
    palette: str  # shared palette band (earthy / muted / warm) — the co-constraint param
    roles: list[Role] = field(default_factory=list)
    # R3 Pass F (item 6) — THE LANE, IN THE BRAND GRAPH'S VOCABULARY.
    #
    # `taste_lane` above is free text and always has been, while the brand side speaks a locked
    # 10-tag vocabulary. Measured in Pass F: those two vocabularies crossed in exactly TWO places
    # (`streetwear`, `minimalist`). Eight of ten graph tags reached no look at all — a user saying
    # "less rugged workwear" writes {outdoor: -5, workwear: -5} and moved nothing — while the terms
    # that DID move looks (`casual`, `clean`, `navy`, `grey`) resolve to no tag and so carry no
    # signal. This field is the bridge, and it is what look SELECTION and look ORDERING both read.
    #
    # Authored per look, not derived: a lane->tag function would be another hardcoded alias table,
    # which is exactly the shape (`brand_gate._parse_taste`) that Pass E found wanting one layer
    # down. Validated against the graph vocabulary in `__post_init__` so an unresolvable lane
    # cannot enter silently.
    taste_tags: list[str] = field(default_factory=list)
    gender: str = "men"  # "men" | "women" — the shopping gender this look is authored for (CD Pass C).
    #                      Defaults to "men" so pre-Pass-C data (which had no gender) reads as the
    #                      men-first launch set; the blend gender-filters the look pool against it.
    silhouette: str = ""  # graded-only signal in v1 (co-constrain in v2 if the grader says so)
    occasion: str = ""
    season: str = ""
    eura_pov: str = ""  # look-level POV: why this set coheres
    status: str = "drafted"  # "drafted" | "approved"
    author: str = "eura"

    def __post_init__(self) -> None:
        # Coerce role dicts from JSON/MCP callers into Role (mirrors ProductSpec/Expected).
        self.roles = [Role(**r) if isinstance(r, dict) else r for r in self.roles]
        if not self.look_id or not str(self.look_id).strip():
            raise ValueError("Look requires a non-empty look_id")
        if self.status not in _VALID_STATUS:
            raise ValueError(f"look {self.look_id}: status must be one of {_VALID_STATUS}, got {self.status!r}")
        self.taste_tags = [str(t).strip().lower() for t in (self.taste_tags or []) if str(t).strip()]
        if bad := [t for t in self.taste_tags if t not in taste_vocabulary()]:
            raise ValueError(
                f"look {self.look_id}: taste_tags {bad} are not brand-graph taste directions "
                f"{sorted(taste_vocabulary())} — an unresolvable lane reaches no brand and moves no score"
            )

    # --- convenience accessors -------------------------------------------------
    def slots(self) -> list[str]:
        return [r.slot for r in self.roles]

    def required_roles(self) -> list[Role]:
        return [r for r in self.roles if r.required]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Look:
        return cls(**d)


# ---------------------------------------------------------------------------
# Validation — a dict linter (mirrors brand_graph_schema.validate_entry) so the
# intake / MCP layer can grade a raw candidate without constructing the dataclass
# and get back clean per-record error/warning rows.
# ---------------------------------------------------------------------------

_LOOK_REQUIRED = ("look_id", "name", "taste_lane", "palette", "roles")
_ROLE_REQUIRED = ("slot", "canonical_category", "descriptor")


def validate_look(record: dict[str, Any]) -> dict[str, list[str]]:
    """Lint one look record. Returns {'errors': [...], 'warnings': [...]}.

    Errors block acceptance (missing field, bad slot, unresolved category, no roles).
    Warnings are quality nudges (a role or the look missing its Eura POV, no
    silhouette) — they DON'T block, since disposal is the human's call."""
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(record, dict):
        return {"errors": ["record is not a JSON object"], "warnings": []}

    for f in _LOOK_REQUIRED:
        if not record.get(f):
            errors.append(f"missing required field {f!r}")

    status = record.get("status", "drafted")
    if status not in _VALID_STATUS:
        errors.append(f"status {status!r} not in {_VALID_STATUS}")

    # R3 Pass F (item 6): mirror the dataclass gate in the linter, the same way slot and
    # canonical_category are checked in both places — so the intake layer can grade a candidate
    # without constructing the dataclass and still see the same error.
    tags = record.get("taste_tags")
    if not tags:
        errors.append("missing required field 'taste_tags' (the lane in brand-graph tag vocabulary)")
    elif not isinstance(tags, list):
        errors.append("taste_tags must be a list of brand-graph taste directions")
    elif bad := [t for t in tags if str(t).strip().lower() not in taste_vocabulary()]:
        errors.append(f"taste_tags {bad} are not brand-graph taste directions {sorted(taste_vocabulary())}")

    roles = record.get("roles")
    if roles is not None:
        if not isinstance(roles, list) or not roles:
            errors.append("roles must be a non-empty list")
        else:
            seen_keys: set[tuple[str, str]] = set()
            for idx, r in enumerate(roles):
                if not isinstance(r, dict):
                    errors.append(f"role[{idx}] is not an object")
                    continue
                for rf in _ROLE_REQUIRED:
                    if not (r.get(rf) or "") or not str(r.get(rf)).strip():
                        errors.append(f"role[{idx}] missing required field {rf!r}")
                slot = str(r.get("slot", "")).strip().lower()
                if slot and slot not in VALID_SLOTS:
                    errors.append(f"role[{idx}] slot {r.get('slot')!r} not in {sorted(VALID_SLOTS)}")
                cat = r.get("canonical_category")
                if cat and canonical_category(cat) is None:
                    errors.append(f"role[{idx}] canonical_category {cat!r} does not resolve to the brand-graph vocab")
                elif cat:
                    key = (slot, canonical_category(cat) or "")
                    if key in seen_keys:
                        warnings.append(
                            f"role[{idx}] duplicate (slot, category) {key} — intentional? (e.g. two accents)"
                        )
                    seen_keys.add(key)
                if not (r.get("eura_pov") or "").strip():
                    warnings.append(
                        f"role[{idx}] ({slot or '?'}) has no eura_pov — Eura's per-piece opinion is the point"
                    )

    if not (record.get("eura_pov") or "").strip():
        warnings.append("look has no look-level eura_pov (why the set coheres)")
    if not (record.get("silhouette") or "").strip():
        warnings.append("no silhouette (graded-only in v1, but worth stating)")
    # Gender is optional (defaults to "men" for pre-Pass-C data), but an unrecognized value is
    # worse than an absent one — it would silently fail the blend's gender filter.
    gender_raw = record.get("gender")
    if gender_raw is None or not str(gender_raw).strip():
        warnings.append("no gender — defaults to 'men' (the launch set); state it explicitly")
    elif normalize_gender(str(gender_raw)) == "":
        errors.append(f"gender {gender_raw!r} does not canonicalize to 'men'/'women'")

    return {"errors": errors, "warnings": warnings}


def filter_looks_by_gender(looks: list[Look], gender: str) -> list[Look]:
    """Keep only the looks whose shopping gender matches `gender` (CD Pass C, C2).

    Unlike `select_looks_for_taste`, there is NO fall-back to all: a wrong-gender look is worse
    than no look, so zero matches -> [] -> the blend runs standalone-only (looks_count effectively
    0). `gender` and each look's gender are canonicalized through `normalize_gender`; a persona
    with an unrecognized/absent gender defaults to the men-first launch convention so mens looks
    still show rather than the feed silently going look-less."""
    want = normalize_gender(gender) or "men"
    return [lk for lk in looks if (normalize_gender(getattr(lk, "gender", "")) or "men") == want]


# ---------------------------------------------------------------------------
# Registry — mirrors specs.list_spec_sets / get_spec_set, but looks are data-file
# driven (authored via propose/dispose), so a set loads from its .jsonl.
# ---------------------------------------------------------------------------


def list_look_sets() -> list[str]:
    return sorted(_LOOK_SETS)


def _set_path(set_id: str) -> Path:
    if set_id not in _LOOK_SETS:
        raise ValueError(f"Unknown look set {set_id!r}. Available: {list_look_sets()}")
    return _LOOKS_DIR / _LOOK_SETS[set_id]


def load_looks_file(path: str | Path) -> list[Look]:
    """Parse a looks JSON-array file into Look objects. Missing or empty file -> [].
    Malformed JSON, a non-array top level, or a schema-invalid element raises (with the
    element index) — better a loud failure than a silently dropped look."""
    p = Path(path)
    if not p.exists():
        return []
    text = p.read_text(encoding="utf-8").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"{p.name}: invalid JSON: {e}") from e
    if not isinstance(data, list):
        raise ValueError(f"{p.name}: expected a JSON array of looks, got {type(data).__name__}")
    looks: list[Look] = []
    for i, rec in enumerate(data):
        try:
            lk = Look.from_dict(rec)
            # R3 Pass F (item 6): the AUTHORING gate. `Look.__post_init__` rejects an unresolvable
            # tag; this additionally requires the field to be present at all — but only for looks
            # loaded from an official set file, which is where authoring happens. Ad-hoc `Look(...)`
            # construction (fixtures, MCP callers building a one-off) stays legal without tags, and
            # simply carries no lane signal.
            if not lk.taste_tags:
                raise ValueError(
                    f"look {lk.look_id}: taste_tags is required — a look whose lane does not "
                    "resolve to brand-graph tags is invisible to taste selection and ordering"
                )
            looks.append(lk)
        except (ValueError, TypeError) as e:
            raise ValueError(f"{p.name}[{i}]: {e}") from e
    return looks


def _write_looks_file(path: Path, looks: list[Look]) -> None:
    """Write the whole looks array, pretty-printed (so a PR diff reads cleanly)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [lk.to_dict() for lk in looks]
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def get_look_set(set_id: str = DEFAULT_SET) -> list[Look]:
    """All looks in a named set (empty list if the file doesn't exist yet — looks
    land only after disposal)."""
    return load_looks_file(_set_path(set_id))


def get_look(look_id: str, set_id: str = DEFAULT_SET) -> Look | None:
    for look in get_look_set(set_id):
        if look.look_id == look_id:
            return look
    return None


def append_look_records(records: list[dict[str, Any]], set_id: str = DEFAULT_SET) -> int:
    """Append look records to a set's JSON-array file (creating it if needed) and
    return the count added. The whole array is rewritten pretty-printed.

    ALL new records are round-tripped through Look() FIRST — so a single bad record
    raises (a uniform ValueError) before anything is written, never leaving a partial
    write on disk."""
    validated: list[Look] = []
    for rec in records:
        try:
            validated.append(Look.from_dict(rec))
        except (ValueError, TypeError) as e:
            raise ValueError(f"invalid look record (nothing written): {e}") from e
    path = _set_path(set_id)
    existing = load_looks_file(path)
    _write_looks_file(path, existing + validated)
    return len(validated)
