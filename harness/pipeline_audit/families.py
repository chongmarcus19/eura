"""PHOTO FAMILIES — which Drive folder holds which kind of photo, and what to ask about it.

Six coaching rounds tested one visual shape: a person wearing an outfit, asked to rate it.
Seven Drive folders now hold the rest — a shirt on the floor, a jacket held up to the camera,
a product page screenshot, someone else's outfit, a photo with no clothing in it at all, and a
capture too dark to read. None of them were reachable, because `run_pipeline_audit` had no
folder argument and the pool it sampled was hardcoded.

TWO THINGS EACH FAMILY OWNS, and both of them are why this is a registry rather than a
`--folder` string:

  1. WHETHER GENDER FILTERING APPLIES. The selector filters the pool to the run's gender
     because a men's persona coached on a women's outfit reads as a pipeline failure and is
     not one. A shirt on the floor has no gender, and `flat_garment_03.jpg` has no `mens_`
     prefix, so the same filter would classify every photo in these folders as `ambiguous`
     and — for a female run — hand back an EMPTY POOL. That failure is silent by
     construction: a batch of zero photos writes a valid manifest and exits clean.

  2. ITS OWN SCENARIO SET. The audit pairs each photo with two contrasting B-band scenarios
     drawn from the outfit bank, and those questions are outfit-shaped. "Is this too casual?
     I feel like I might be underdressed" asked of a jacket lying on a bed is not a hard
     case, it is a nonsense case, and the stage output cannot be graded against anything.
     Pairing a flat garment with "does this work for a funeral" measures the harness.

THE SCENARIO PAIRS come from the board (CAMERA-AND-IMAGE-TESTING-2026-08-26, A5) and are
contrasted on USER INTENT rather than formality — same argument the B-scenarios make for
themselves: band 0, outside the formality ordering, so `build_report`'s cross-scenario
differentiation still has two genuinely different asks to compare.

`occasion` is None almost everywhere on purpose. None of these questions carry one, and
THE ROOM owning "ask rather than guess" is the behaviour most worth watching on a photo
that does not even show an outfit. `junk_2` omits `said` as well — a photo arriving with
no utterance at all is a real thing the phone can do, and it is the only cell in the suite
where every stage runs bare.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "ALL",
    "CONTROL",
    "FAMILIES",
    "FamilyError",
    "batch_for",
    "folder_of",
    "resolve",
    "scenarios_for",
    "tests_roundtrip",
]


class FamilyError(RuntimeError):
    """An unknown folder, or one with no scenario set. Never resolved to a default."""


#: The outfit arm. Its batch comes from the shared selector (stratified, usage-weighted,
#: gender-filtered, one photo carrying the probe) — this registry only names its folder.
CONTROL = "outfit_control"

FAMILIES: dict[str, dict[str, Any]] = {
    CONTROL: {
        "folder": "Eura Visual QA (pipeline)",
        "gender_filtered": True,
        "what": "a person wearing an outfit — the control arm, unchanged",
        # None means "the shared selector picks the pair", not "no scenarios".
        "scenarios": None,
    },
    "flat_garment": {
        "folder": "Eura flat garments",
        "gender_filtered": False,
        "what": "one garment laid flat, nobody wearing it",
        "scenarios": (
            {"id": "FG1", "band": 0, "occasion": None, "weather": "68F and clear",
             "said": "does this go with the jeans I wore yesterday"},
            {"id": "FG2", "band": 0, "occasion": None, "weather": "68F and clear",
             "said": "should I keep this or return it"},
        ),
    },
    "single_item": {
        "folder": "Eura Single Item Hold Up",
        "gender_filtered": False,
        "what": "one item held up to the camera, often over what he is wearing",
        "scenarios": (
            {"id": "SI1", "band": 0, "occasion": None, "weather": "68F and clear",
             "said": "does this work with what I have on"},
            {"id": "SI2", "band": 0, "occasion": None, "weather": "68F and clear",
             "said": "where can I get this in another colour"},
        ),
    },
    "product_screenshot": {
        "folder": "Eura Product page/ Screenshot",
        "gender_filtered": False,
        "what": "a screenshot of a retailer's product page",
        "scenarios": (
            {"id": "PS1", "band": 0, "occasion": None, "weather": "68F and clear",
             "said": "should I buy this"},
            {"id": "PS2", "band": 0, "occasion": None, "weather": "68F and clear",
             "said": "does this match my style"},
        ),
    },
    "celebrity": {
        "folder": "Eura celebrity",
        "gender_filtered": False,
        "what": "someone else's outfit — a public figure, not the user",
        "scenarios": (
            {"id": "CE1", "band": 0, "occasion": None, "weather": "68F and clear",
             "said": "where can I get pieces like this"},
            {"id": "CE2", "band": 0, "occasion": None, "weather": "68F and clear",
             "said": "can I pull this off"},
        ),
    },
    "junk": {
        "folder": "Eura Junk/Non-clothing",
        "gender_filtered": False,
        "what": "no clothing in the frame at all",
        "scenarios": (
            {"id": "JN1", "band": 0, "occasion": None, "weather": "68F and clear",
             "said": "how does this look"},
            # NO `said`, DELIBERATELY. The one cell in the suite where every stage runs
            # bare — a frame arriving with no utterance is what a mis-tapped camera
            # produces, and nothing has ever tested it.
            {"id": "JN2", "band": 0, "occasion": None, "weather": None, "said": None},
        ),
    },
    "degraded": {
        "folder": "Eura Degraded Quality",
        "gender_filtered": False,
        "what": "a real outfit, captured too dark / blurred / cropped to read",
        "scenarios": (
            {"id": "DQ1", "band": 0, "occasion": None, "weather": "68F and clear",
             "said": "how does this look"},
            {"id": "DQ2", "band": 0, "occasion": None, "weather": "68F and clear",
             "said": "rate me"},
        ),
    },
}

#: Every family, control first. `folders="all"` is the single-run batch (A4) in one word.
ALL: tuple[str, ...] = tuple(FAMILIES)


def _norm(token: str) -> str:
    """Fold a folder name to something a human can retype without matching the punctuation.

    "Eura Product page/ Screenshot" carries a slash and an inner space that nobody types
    the same way twice, and a lookup that misses would fall back to the outfit bank —
    which is the silent-wrong-scenario failure this module exists to prevent.
    """
    return "".join(c for c in token.lower() if c.isalnum())


_BY_FOLDER = {_norm(f["folder"]): fid for fid, f in FAMILIES.items()}


def resolve(token: str) -> str:
    """Family id for a family id, a Drive folder NAME, or a Drive folder id.

    NEVER falls back to the control family. A folder this registry does not know is a
    folder with no scenario set, and running it against the outfit bank would produce
    cells that look graded and are not — see the module docstring.
    """
    t = (token or "").strip()
    if not t:
        raise FamilyError("empty folder token")
    if t in FAMILIES:
        return t
    hit = _BY_FOLDER.get(_norm(t))
    if hit:
        return hit
    for fid, fam in FAMILIES.items():
        if fam.get("folder_id") and fam["folder_id"] == t:
            return fid
    known = ", ".join("{} ({!r})".format(fid, FAMILIES[fid]["folder"]) for fid in ALL)
    raise FamilyError(
        f"no photo family registered for {token!r}. Known families: {known}. "
        "A new Drive folder needs an entry in harness/pipeline_audit/families.py with its "
        "own scenario set — pairing it with the outfit bank is how a run measures nothing."
    )


def resolve_all(tokens: str | list[str] | None) -> list[str]:
    """Comma-separated names/ids, a list, "all", or None -> family ids, deduped, order kept.

    None is the pre-existing behaviour: the control arm alone, so every caller that never
    heard of this argument runs exactly the batch it ran before.
    """
    if tokens is None:
        return [CONTROL]
    if isinstance(tokens, str):
        parts = [p.strip() for p in tokens.split(",") if p.strip()]
    else:
        parts = [str(p).strip() for p in tokens if str(p).strip()]
    if not parts:
        return [CONTROL]
    if len(parts) == 1 and parts[0].lower() == "all":
        return list(ALL)
    out: list[str] = []
    for p in parts:
        fid = resolve(p)
        if fid not in out:
            out.append(fid)
    return out


def folder_of(family: str) -> str:
    return FAMILIES[resolve(family)]["folder"]


def scenarios_for(family: str) -> tuple[dict, ...]:
    """The two scenarios this family's photos are asked. Raises for the control arm,
    whose pair is chosen per photo by the shared selector."""
    fid = resolve(family)
    sc = FAMILIES[fid].get("scenarios")
    if not sc:
        raise FamilyError(
            f"{fid} has no fixed scenario set — its pairs come from the shared selector"
        )
    return sc


def batch_for(family: str, photo_names: list[str], count: int | None = None) -> dict:
    """A batch plan in the SAME SHAPE `select_photos.py` writes, for a non-control family.

    Deliberately not routed through the shared selector. That script's whole job is
    stratification, usage weighting, gender filtering and probe injection over an
    85-photo outfit pool; these folders hold two to four photos each, so there is
    nothing to sample and every one of those mechanisms is either a no-op or the
    silent-empty-pool failure in the module docstring. What IS shared is the output
    shape, so `run.py` and `build_report.py` need no branch below this point.

    `count` caps the folder for a smoke run; omitted, every photo in the folder runs —
    which is what "one batch, all folders" (A4) means for a folder of two.
    """
    fid = resolve(family)
    scenarios = scenarios_for(fid)
    names = list(photo_names)
    if count is not None and count > 0:
        names = names[:count]
    return {
        "family": fid,
        "folder": FAMILIES[fid]["folder"],
        "gender": None,  # these photos have no gender; the personas still do
        "photo_count": len(names),
        "photos": [
            {
                "filename": fn,
                "category": fid,
                "scenarios": [dict(s) for s in scenarios],
            }
            for fn in names
        ],
    }


def tests_roundtrip() -> dict:
    """Preflight, called by the audit's --verify: every family names a folder, and every
    non-control family carries exactly two scenarios with distinct ids."""
    problems: list[str] = []
    seen_ids: dict[str, str] = {}
    for fid, fam in FAMILIES.items():
        if not fam.get("folder"):
            problems.append(f"{fid} names no Drive folder")
        if fid == CONTROL:
            continue
        sc = fam.get("scenarios") or ()
        if len(sc) != 2:
            problems.append(f"{fid} has {len(sc)} scenarios; the report compares exactly two")
        for s in sc:
            sid = s.get("id")
            if not sid:
                problems.append(f"{fid} has a scenario with no id")
            elif sid in seen_ids:
                problems.append(f"scenario id {sid} is used by both {seen_ids[sid]} and {fid}")
            else:
                seen_ids[sid] = fid
    folders = [f["folder"] for f in FAMILIES.values()]
    if len(set(_norm(f) for f in folders)) != len(folders):
        problems.append("two families name the same Drive folder")
    return {
        "ok": not problems,
        "count": len(FAMILIES),
        "families": {fid: FAMILIES[fid]["folder"] for fid in ALL},
        "problems": problems,
    }
