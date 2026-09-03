"""Project a READ / OBSERVATION into the fields a decision is actually made from.

WHY NOT JUST read_stable(). The audit's `read_stable`
(skills/eura-pipeline-audit/scripts/build_report.py) already reduces THE READ to mechanic
statuses, break count, break severities and aesthetic tags, and it was written for exactly the
reason K1 exists -- "the same verdict comes back rewritten word-for-word differently between runs,
so text similarity reads ~0.10 even when the assessment is identical".

But it normalizes away THE FIELD THAT FLICKERED. Phase J's evidence is two, three, two and two
distinct HEM readings across three reps of four unchanging files, including "hem not visible"
once. That variance lives in `fit_descriptors` and the garment description bodies -- prose --
which is precisely what read_stable was built to discard. A projector that inherits read_stable
unchanged would score those reps STABLE and report the read reproducible while the finding that
opened the round went unmeasured.

So this module keeps read_stable's categorical projection AND adds a claim projection over the
physical assertions, normalised to a closed vocabulary so that "hem breaks once over shoe" and
"the hem breaks once over the shoe" are the same claim while "clear of the shoe" and "touches the
shoes" are not.

THE VALIDATION RULE, and it gates K1 rather than sitting inside it: run this against Phase J's
four frames at three reps, where the answer is known in advance. If it does not score them
non-reproducible, THE PROJECTOR IS WRONG, not the read.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

# --------------------------------------------------------------------------------------
# The claim vocabulary. Closed on purpose: an open vocabulary re-introduces the prose problem
# one level down, where two spellings of one assertion score as two answers.
#
# REGIONS are the places a fit assertion attaches to. HEM is first because it is the one the
# round is about.
# --------------------------------------------------------------------------------------
_REGIONS: dict[str, re.Pattern[str]] = {
    "hem": re.compile(
        r"\b(?:hem|break(?:s|ing)?|ankle|cuff\w*|stack\w*|pool\w*|inseam|length)\b",
        re.I,
    ),
    "waist": re.compile(r"\b(?:waist\w*|belt\w*|rise|hips?)\b", re.I),
    "shoulder": re.compile(r"\b(?:shoulder\w*|seam\w*)\b", re.I),
    "sleeve": re.compile(r"\b(?:sleeve\w*|forearm|wrist)\b", re.I),
    "torso": re.compile(
        r"\b(?:chest|torso|body|button\w*|placket|gap\w*|pull\w*|strain\w*)\b", re.I
    ),
    "volume": re.compile(
        r"\b(?:volume|drape\w*|baggy|loose|slim|tapered|wide|boxy|oversized|fitted)\b",
        re.I,
    ),
}

#: THE CLOSED RUNGS, checked FIRST and exactly. K1's rubric asks OBSERVATION to answer with one of
#: these five spellings, and they must map to one canonical value each before any fuzzy pattern gets
#: a look.
#:
#: THIS WAS A REAL SCORER BUG AND IT COST A MEASUREMENT. The first version had no exact table, so
#: "hem breaks" -- the rubric's own spelling for a single fold -- matched none of the fuzzy patterns
#: (breaks_once required "one/once/single/slight/soft" beside the verb) and fell through to
#: `unclassified`. The flag-on arm therefore scored its own vocabulary as unreadable, and the
#: rubric read as having no effect when what had happened is that the projector could not see it.
_HEM_RUNGS: dict[str, str] = {
    "hem clear": "clear_of_shoe",
    "hem touches": "touches",
    "hem breaks": "breaks_once",
    "hem stacks": "stacks_or_pools",
    "hem unseen": "not_visible",
}

#: HEM ASSERTIONS, ordered most specific first. These are the four distinct physical answers
#: Phase J observed on one unchanging photograph, plus the not-visible escape. Fallback only:
#: they read FREE PROSE, which is what the flag-off arm emits.
_HEM_ASSERTIONS: list[tuple[str, re.Pattern[str]]] = [
    (
        "not_visible",
        re.compile(
            r"\b(?:not\s+visible|cannot\s+see|can'?t\s+see|out\s+of\s+frame|obscured|cropped|occluded|unclear)\b",
            re.I,
        ),
    ),
    (
        "stacks_or_pools",
        re.compile(r"\b(?:stack\w*|pool\w*|bunch\w*|puddl\w*)\b", re.I),
    ),
    ("breaks_multiple", re.compile(r"\b(?:double|two|multiple|several)\s+break", re.I)),
    (
        "breaks_once",
        re.compile(
            r"\b(?:single|one|once|slight|soft)\s*\w{0,6}\s*break|\bbreak(?:s|ing)?\s+once\b",
            re.I,
        ),
    ),
    (
        "touches",
        re.compile(
            r"\b(?:touch\w*|rest\w*\s+on|sits?\s+on|meets?|grazes?|reach\w*)\b", re.I
        ),
    ),
    (
        "clear_of_shoe",
        re.compile(
            r"\b(?:clear|above|off|short\s+of|no\s+break|cropped\s+above|hover\w*)\b",
            re.I,
        ),
    ),
    ("cuffed", re.compile(r"\bcuff\w*\b", re.I)),
    ("too_long", re.compile(r"\btoo\s+long\b", re.I)),
]


def _txt(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, (list, tuple)):
        return " ; ".join(_txt(x) for x in v)
    if isinstance(v, dict):
        return " ; ".join(_txt(x) for x in v.values())
    return str(v)


def hem_assertion(text: str) -> str:
    """The physical claim a hem phrase makes, from a closed list. `none` when it makes none.

    The exact rungs win over the fuzzy patterns, because under K1's rubric they ARE the answer and
    a fuzzy match on a neighbouring word would silently re-open the ambiguity the rung closed.
    """
    low = text.lower()
    for rung, canonical in _HEM_RUNGS.items():
        if rung in low:
            return canonical
    for name, rx in _HEM_ASSERTIONS:
        if rx.search(text):
            return name
    return "unclassified" if text.strip() else "none"


def fit_claims(observation: dict | None) -> dict[str, str]:
    """role -> region:assertion set, over every garment's fit_descriptors AND description.

    Both sources, because J0.5's whole result was that the observation moved from a cut name
    (`pleated`) to a physical claim (`hem breaks once over shoe`) -- and where the model puts that
    claim varies. Reading only fit_descriptors would miss it in the description and score a
    flickering read as a silent one.
    """
    out: dict[str, str] = {}
    if not isinstance(observation, dict):
        return out
    garments = observation.get("garments") or []
    if not isinstance(garments, list):
        return out
    for g in garments:
        if not isinstance(g, dict):
            continue
        role = str(g.get("role") or "unknown")
        blob = _txt(g.get("fit_descriptors")) + " ; " + _txt(g.get("description"))
        claims = []
        for region, rx in _REGIONS.items():
            for clause in re.split(r"[;.]|,\s", blob):
                if not rx.search(clause):
                    continue
                if region == "hem":
                    claims.append(f"hem={hem_assertion(clause)}")
                else:
                    claims.append(region)
        # dedupe, keep deterministic order
        out[role] = ",".join(sorted(set(claims))) or "no_fit_claim"
    return out


def project(verdict: dict | None, observation: dict | None) -> dict[str, Any]:
    """Every field K1 scores, as comparable values. Missing input yields an explicit marker."""
    v = verdict if isinstance(verdict, dict) else {}
    o = observation if isinstance(observation, dict) else {}

    mech = v.get("mechanics") or {}
    mechanics = {}
    if isinstance(mech, dict):
        for k in sorted(mech):
            m = mech[k]
            mechanics[k] = (m.get("status") if isinstance(m, dict) else m) or "absent"

    breaks = v.get("breaks")
    if isinstance(breaks, list):
        bset = sorted(
            f"{(b.get('mechanic') if isinstance(b, dict) else '?')}:{(b.get('severity') if isinstance(b, dict) else '?')}"
            for b in breaks
        )
        breaks_proj = {"count": len(breaks), "set": ",".join(bset)}
    else:
        breaks_proj = {"count": "absent", "set": "absent"}

    floor = v.get("occasion_floor")
    floor_resolved = floor.get("resolved") if isinstance(floor, dict) else None

    fr = o.get("framing") or {}
    garments = o.get("garments") or []
    roles = sorted(str(g.get("role")) for g in garments if isinstance(g, dict))

    return {
        # the field the round is about
        "fit_claims": fit_claims(o),
        # the categorical projection, read_stable's contribution
        "mechanics": mechanics,
        "breaks_count": breaks_proj["count"],
        "breaks_set": breaks_proj["set"],
        "aesthetic": ",".join(sorted(str(a) for a in (v.get("aesthetic") or []))),
        # the rest of K1's scored set
        "garment_roles": ",".join(roles),
        "garment_count": len(roles),
        "occasion_floor_resolved": floor_resolved
        if floor_resolved is not None
        else "null",
        "occluded": ",".join(sorted(str(x).lower() for x in (fr.get("occluded") or [])))
        or "(empty)",
        "full_body_visible": fr.get("full_body_visible", "absent"),
        "read_confidence": fr.get("read_confidence", "absent"),
    }


def _hashable(v: Any) -> str:
    if isinstance(v, dict):
        return "|".join(f"{k}={_hashable(v[k])}" for k in sorted(v))
    return str(v)


def agreement(projections: list[dict[str, Any]]) -> dict[str, Any]:
    """Per-field modal stability across reps of ONE identical input.

    Returns, per field: the modal answer, how many reps gave it, how many DISTINCT answers came
    back, and the agreement rate. `distinct == 1` is reproducible. `distinct == 1` on a field that
    is constant everywhere is INERT, not stable -- that call needs a base rate and is made by the
    caller, not here.
    """
    if not projections:
        return {}
    fields = sorted({k for p in projections for k in p})
    n = len(projections)
    out: dict[str, Any] = {}
    for f in fields:
        vals = [_hashable(p.get(f)) for p in projections]
        c = Counter(vals)
        modal, hits = c.most_common(1)[0]
        out[f] = {
            "n": n,
            "distinct": len(c),
            "modal": modal,
            "modal_hits": hits,
            "agreement": round(hits / n, 3),
            "reproducible": len(c) == 1,
            "answers": dict(c),
        }
    return out
