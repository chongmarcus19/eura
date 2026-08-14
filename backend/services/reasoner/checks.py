"""Tier-1 mechanical checks + the Tier-2 invariant (board #352). No taste judgment lives here —
these are the checks CODE drives to green ALONE, before Marcus spends attention on rows.

Every check takes an artifact dict (artifact_to_dict output) and returns a list of problem strings
(empty list = pass). Tier 2 takes a group of artifacts for ONE photo across profiles.

Explicitly NOT here (Tier 3, board's alone): whether the verdict is RIGHT, the fix is the one a
stylist would give, the read matches the labels. Writing an LLM judge for those converges on
base-model taste — the thing the anti-ChatGPT gate exists to beat (mart-feed-judge precedent).
"""

from __future__ import annotations

import re
import statistics
from typing import Any

from .config import derive_disposition
from .diet import FORBIDDEN_VERDICT_INPUTS

# Body-referent detection (#352 check 6). B now sees the image, so the garment-not-the-body rule
# is prompt-enforced, not wired — scanned every run. The hard part is that proportion vocabulary
# legitimately uses "visual weight", "waist(line)", "frame" (composition), "hip" (where a hem
# sits) about the GARMENT. So we flag two things only:
#   (a) unambiguous body-QUALITY nouns (physique, build-of-the-person, complexion, jawline, ...),
#   (b) an anatomical term ONLY when gated by a person referent (his/he/him/the wearer's).
# This lets "the hem sits at the high hip" and "visual weight" pass while catching "his broad
# shoulders make him read short". Calibrated on real run-1 output (all false positives were (a)-free
# garment/composition language).
_BODY_UNAMBIGUOUS = re.compile(
    r"\b(physique|complexion|jawline|beard|goatee|potbelly|paunch|love handles|"
    r"muscular|lanky|stocky|pudgy|scrawny|skin tone)\b",
    re.IGNORECASE,
)
_BODY_PERSON_GATED = re.compile(
    r"\b(he|his|him|himself|the wearer'?s?|guy'?s?|man'?s?)\b[^.]{0,24}?\b"
    r"(body|physique|build|frame|figure|chest|shoulders?|waist(line)?|hips?|belly|gut|"
    r"torso|thighs?|calves|arms?|legs?|neck|face|skin|height|weight|tall|short|slim|slender|"
    r"broad|stocky|heavyset|skinny)\b",
    re.IGNORECASE,
)


def _g(d: Any, *path: str, default: Any = None) -> Any:
    cur = d
    for k in path:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k)
    return cur if cur is not None else default


# ---------------------------------------------------------------------------
# Tier 1
# ---------------------------------------------------------------------------
def check_schema_validity(art: dict[str, Any]) -> list[str]:
    """(1) Every artifact parses, required fields present, no nulls where a first-class value is
    expected. Empty breaks is a VALUE, not a null."""
    p: list[str] = []
    for f in ("artifact_id", "session_id", "endpoint", "derived", "diet_audit"):
        if art.get(f) in (None, ""):
            p.append(f"missing top-level field: {f}")
    # "probe" joins the set with V2 (board #467c): an unresolved occasion suppresses the verdict
    # rather than guessing at it, so it is a first-class disposition and not a malformed one.
    if _g(art, "derived", "disposition") not in ("yes", "almost", "no", "probe"):
        p.append(f"derived.disposition invalid: {_g(art, 'derived', 'disposition')!r}")
    if art.get("endpoint") == "outfit_photo":
        vb = art.get("verdict_block")
        if not isinstance(vb, dict):
            return [*p, "outfit_photo artifact has no verdict_block"]
        if vb.get("breaks") is None:
            p.append("breaks is null (should be [] when nothing is broken)")
        for m in ("proportion", "color", "fit", "layering"):
            if not _g(vb, "mechanics", m, "assessment"):
                p.append(f"mechanics.{m}.assessment empty")
            if _g(vb, "mechanics", m, "status") not in ("working", "minor", "broken"):
                p.append(f"mechanics.{m}.status invalid")
        if not isinstance(vb.get("aesthetic"), list):
            p.append("aesthetic is not a list")
        if _g(art, "perception", "framing", "read_confidence") not in ("high", "medium", "low"):
            p.append("perception.framing.read_confidence invalid")
    fb = art.get("fit_block")
    if not isinstance(fb, dict) or _g(fb, "direction_alignment", "aligned") not in (
        "on_lane",
        "adjacent",
        "off_lane",
    ):
        p.append("fit_block.direction_alignment.aligned invalid/missing")
    return p


def check_diet(art: dict[str, Any]) -> list[str]:
    """(2) Diet holds on the real row: taste never in B's room."""
    p: list[str] = []
    if _g(art, "diet_audit", "taste_in_verdict_room") is not False:
        p.append("diet_audit.taste_in_verdict_room is not false")
    vi = set(_g(art, "diet_audit", "verdict_inputs", default=[]) or [])
    leaked = vi & FORBIDDEN_VERDICT_INPUTS
    if leaked:
        p.append(f"verdict_inputs contains forbidden taste-bearing inputs: {sorted(leaked)}")
    return p


def check_disposition(art: dict[str, Any]) -> list[str]:
    """(3) Recompute DISPOSITION_RULE independently and diff against derived.disposition."""
    vb = art.get("verdict_block")
    if not isinstance(vb, dict):
        return []  # taste_fit has no verdict; disposition is a lane read there
    breaks = vb.get("breaks") or []
    sev = "major" if any(b.get("severity") == "major" for b in breaks) else ("minor" if breaks else None)
    # board #435 §5: disposition keys on the SEPARATE situation signal (occasion_fit), not B's floor.
    # needs_clarification IS AN INPUT AND LEAVING IT OUT MADE THIS CHECK LIE. V2 added the `probe`
    # branch, which keys on it; recomputing without it returns `almost` for every conditional read
    # the pipeline correctly called `probe`, and this check then reports a well-formed artifact as a
    # disposition mismatch. Latent on the current fixture only because 0 cells reach a conditional
    # read — the first one in production would have failed validation for being right.
    expected = derive_disposition(
        occasion_fit=_g(art, "situation_block", "occasion_fit"),
        max_break_severity=sev,
        needs_clarification=bool(_g(art, "situation_block", "needs_clarification")),
    )
    got = _g(art, "derived", "disposition")
    return [] if expected == got else [f"disposition mismatch: stored={got} recomputed={expected}"]


def check_phase_runs(art: dict[str, Any]) -> list[str]:
    """(4) phase_runs carries the right rows with model/prompt_version/latency/tokens.

    THE EXPECTED LIST WAS STALE AND THIS CHECK HAS BEEN FAILING EVERY outfit_photo ARTIFACT since
    THE ROOM was added at #435 — it still expected three rows against the four the pipeline has
    written ever since, and the fixture below it was never updated to four either, so the test
    agreed with the bug. Caught while verifying merge 1's claim that phase_runs keeps its shape:
    a consumer that disagrees with the shape is exactly what that claim is about. A Tier-1 check
    that reports a problem on every row is a check nobody can use to find a real one.

    The four rows are [perception, verdict, situation, fit]. Merge 1 (#571) put OBSERVATION and THE
    ROOM in one physical call but deliberately kept both rows, with the cost on `perception` and
    `merged_into` on the situation twin — so this list is correct before and after the merge.
    """
    runs = art.get("phase_runs") or []
    phases = [r.get("phase") for r in runs]
    expected = ["perception", "verdict", "situation", "fit"] if art.get("endpoint") == "outfit_photo" else ["fit"]
    p: list[str] = []
    if phases != expected:
        p.append(f"phase_runs phases = {phases}, expected {expected}")
    for r in runs:
        if not r.get("model") or not r.get("prompt_version"):
            p.append(f"phase_run {r.get('phase')} missing model/prompt_version")
        if r.get("phase") in ("verdict", "fit") and (r.get("tokens_in", 0) <= 0 or r.get("tokens_out", 0) <= 0):
            p.append(
                f"phase_run {r.get('phase')} has non-positive tokens (in={r.get('tokens_in')} out={r.get('tokens_out')})"
            )
    return p


def check_density(art: dict[str, Any], min_mean_words: int = 15) -> list[str]:
    """(5) Density leak. B mechanics assessments must be full-length + falsifiable, NOT
    coaching-short. Short lines are a DEFECT (the verdict node has no word cap)."""
    vb = art.get("verdict_block")
    if not isinstance(vb, dict):
        return []
    counts = [
        len(str(_g(vb, "mechanics", m, "assessment", default="")).split())
        for m in ("proportion", "color", "fit", "layering")
    ]
    counts = [c for c in counts if c > 0]
    if not counts:
        return ["no mechanics assessments to measure density on"]
    mean = statistics.mean(counts)
    return (
        []
        if mean >= min_mean_words
        else [f"density leak: mean mechanics assessment {mean:.1f} words (< {min_mean_words}); reads coaching-short"]
    )


def check_body_rule(art: dict[str, Any]) -> list[str]:
    """(6) Body-rule scan. Mechanics describe garment relationships, never the body. Surfaces
    candidate body references for review (some garment-fit words are legitimate)."""
    vb = art.get("verdict_block")
    if not isinstance(vb, dict):
        return []
    hits: list[str] = []
    for m in ("proportion", "color", "fit", "layering"):
        for field in ("assessment", "evidence"):
            text = str(_g(vb, "mechanics", m, field, default=""))
            for rx in (_BODY_UNAMBIGUOUS, _BODY_PERSON_GATED):
                for mo in rx.finditer(text):
                    hits.append(f"mechanics.{m}.{field}: '...{text[max(0, mo.start() - 20) : mo.end() + 20]}...'")
    return [f"possible body reference (review): {h}" for h in hits]


# Head nouns only, and a short list on purpose: every entry is a garment OBSERVATION would have had
# to record if it were in the photo. Adjectives and materials are deliberately absent — THE READ is
# allowed to say "tweed" about something the garment list calls a sport coat.
_GARMENT_NOUNS = re.compile(
    r"\b(blazer|sport coat|suit|tuxedo|jacket|coat|parka|puffer|hoodie|sweater|cardigan|"
    r"shirt|button-?up|tee|t-shirt|polo|henley|tank|vest|waistcoat|"
    r"trousers|pants|jeans|chinos|cargos|shorts|skirt|dress|jumpsuit|"
    r"boots|sneakers|trainers|loafers|brogues|oxfords|derbies|heels|sandals|flip-?flops|"
    r"tie|scarf|belt|watch|hat|cap|beanie|socks)\b",
    re.I,
)


def check_observation_read_agreement(art: dict[str, Any]) -> list[str]:
    """(7) A3 — DOES THE READ TALK ABOUT THE CLOTHES OBSERVATION RECORDED?

    Finding F2 of the 2026-08-12 review: OBSERVATION described a navy button-up with black cargos
    while THE READ described a tweed sport coat, a repp tie and brogues. Two stages, one photo, two
    different outfits. It was filed as vision drift; the cause was that the frame held TWO PEOPLE and
    no contract said which one either stage was reading.

    IT WAS CAUGHT BY EYE, and that is the part worth fixing. The audit's scorer compared each stage
    against ITSELF across scenarios, so two stages confidently describing different outfits scored as
    two admirably stable stages. Nothing compared them to EACH OTHER — the one comparison that finds
    this — so the founders had to notice it in a meeting.

    DELIBERATELY WEAK, AND IT REPORTS RATHER THAN FAILS. THE READ legitimately uses words OBSERVATION
    never wrote: it sees the image directly (VERDICT_SEES_IMAGE), names materials and silhouettes,
    and is supposed to say things a garment list does not. So this flags only a HEAD NOUN appearing
    in a break or in whats_carrying_it that is nowhere in OBSERVATION's descriptions, roles or
    colours. A strict version would cry wolf every run and be switched off inside a week.

    Now that P9 exists it doubles as the multi-person detector: subjects.count > 1 on the same
    artifact turns a curiosity into a diagnosis, which is the line it appends.
    """
    perception, vb = art.get("perception"), art.get("verdict_block")
    if not isinstance(perception, dict) or not isinstance(vb, dict):
        return []
    seen = " ".join(
        f"{g.get('description', '')} {g.get('role', '')} {' '.join(g.get('colors') or [])} {g.get('colorway', '')}"
        for g in (perception.get("garments") or [])
        if isinstance(g, dict)
    ).lower()
    if not seen.strip():
        return []

    claimed: list[tuple[str, str]] = [("whats_carrying_it", str(vb.get("whats_carrying_it") or ""))]
    claimed += [
        (f"break:{b.get('id')}", str(b.get("what") or "")) for b in (vb.get("breaks") or []) if isinstance(b, dict)
    ]

    out: list[str] = []
    for where, text in claimed:
        for noun in _GARMENT_NOUNS.findall(text.lower()):
            if noun not in seen and noun.rstrip("s") not in seen and f"{noun}s" not in seen:
                out.append(f"{where} names '{noun}', which OBSERVATION never recorded")
    subjects = perception.get("subjects")
    if out and isinstance(subjects, dict) and (subjects.get("count") or 1) > 1:
        out.append(f"...and this frame holds {subjects.get('count')} people — very likely a SUBJECT mismatch")
    return out


TIER1_CHECKS = {
    "schema": check_schema_validity,
    "diet": check_diet,
    "disposition": check_disposition,
    "phase_runs": check_phase_runs,
    "density": check_density,
    "body_rule": check_body_rule,
    "observation_read_agreement": check_observation_read_agreement,
}


def run_tier1(art: dict[str, Any]) -> dict[str, list[str]]:
    """Run all Tier-1 checks on one artifact. Returns {check_name: [problems]} (only failing checks)."""
    out: dict[str, list[str]] = {}
    for name, fn in TIER1_CHECKS.items():
        probs = fn(art)
        if probs:
            out[name] = probs
    return out


# ---------------------------------------------------------------------------
# Tier 2 — the invariant (stop-the-line)
# ---------------------------------------------------------------------------
def _mechanics_sig(vb: dict[str, Any]) -> Any:
    return {
        m: (_g(vb, "mechanics", m, "assessment"), _g(vb, "mechanics", m, "status"))
        for m in ("proportion", "color", "fit", "layering")
    }


def _breaks_sig(vb: dict[str, Any]) -> Any:
    return sorted((b.get("mechanic"), b.get("what"), b.get("severity")) for b in (vb.get("breaks") or []))


# #407 §5 invariant: a break's `what` is a falsifiable statement about the GARMENT and the SITUATION.
# It may NEVER reference the wearer's taste or identity — phrases like "his stated taste", "misaligned
# with his identity", "the opposite of his direction" are the deniable form of the exact behaviour
# Marcus ruled against (taste entering through the break channel; probe finding, board #407 §2).
_TASTE_IN_BREAK = re.compile(
    r"\b(this wearer|the wearer'?s?|his taste|her taste|their taste|his lane|her lane|his identity|"
    r"her identity|his direction|her direction|his stated|her stated|misaligned with (?:his|her|their)|"
    r"opposite of (?:his|her|their)|for (?:him|her|them)\b|his sensibilit|her sensibilit)",
    re.I,
)


def break_reasoning_taste_free(vb: dict[str, Any]) -> list[str]:
    """#407 §5: assert break reasoning never references taste/identity. OFFLINE GATE (reasoner test
    suite) + negctl REPORT — deliberately NOT a hard prod failure, since a free-text pattern check
    false-positives eventually and failing a live turn over prose is worse than the thing it catches.
    Returns violation strings (empty == clean)."""
    out: list[str] = []
    for b in vb.get("breaks") or []:
        what = str((b or {}).get("what") or "")
        if _TASTE_IN_BREAK.search(what):
            out.append(f"break {(b or {}).get('id')} references taste/identity (§5 violation): {what!r}")
    return out


def tier2_invariant(group: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """One photo, N profiles. group = [(profile, artifact), ...].

    IDENTICAL across profiles: disposition, breaks, aesthetic, mechanics.
    DIFFERENT across profiles: fixes, direction_alignment, substitute-vs-gap.

    disposition moving => taste leaked into the verdict (design failed, STOP). Board R3: this keys on
    the DERIVED DISPOSITION, not the deleted execution_score — the verdict the pipeline actually emits.
    breaks/mechanics moving => B re-ran per profile (nondeterministic; A+B must run once).
    """
    if len(group) < 2:
        return ["tier2 needs >= 2 profiles for one photo"]
    p: list[str] = []
    vbs = [(prof, art.get("verdict_block") or {}) for prof, art in group]

    dispositions = {prof: _g(art, "derived", "disposition") for prof, art in group}
    if len(set(dispositions.values())) > 1:
        p.append(f"STOP: disposition varies across profiles {dispositions} — TASTE LEAKED INTO THE VERDICT")

    aesth = {prof: tuple(vb.get("aesthetic") or []) for prof, vb in vbs}
    if len({v for v in aesth.values()}) > 1:
        p.append(f"aesthetic varies across profiles {aesth} — B is not profile-independent")

    breaks = {prof: str(_breaks_sig(vb)) for prof, vb in vbs}
    if len(set(breaks.values())) > 1:
        p.append("breaks vary across profiles — B re-ran per profile (A+B must run ONCE per photo)")

    mechs = {prof: str(_mechanics_sig(vb)) for prof, vb in vbs}
    if len(set(mechs.values())) > 1:
        p.append("mechanics vary across profiles — B re-ran per profile (A+B must run ONCE per photo)")

    # Positive signal: C SHOULD differ. Warn (not fail) if every profile produced identical fits.
    fits = {prof: str([f.get("fix") for f in (_g(art, "fit_block", "fixes", default=[]) or [])]) for prof, art in group}
    aligns = {prof: _g(art, "fit_block", "direction_alignment", "aligned") for prof, art in group}
    if len(set(fits.values())) == 1 and len(set(aligns.values())) == 1:
        p.append(
            f"WARN: C produced identical fixes AND alignment across all profiles {aligns} — taste may not be reaching C"
        )
    return p


# ---------------------------------------------------------------------------
# Stability (#352 check 7)
# ---------------------------------------------------------------------------
def stability(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Same photo + same profile, N runs. Report variance in DISPOSITION, breaks count, and
    top-fix text. High variance => unstable prompt; fix BEFORE scoring (Step 5 compares runs).

    Board R3: the disposition (yes/almost/no) replaces the deleted execution_score as the headline
    stability axis — it is the verdict the pipeline emits, and a categorical value whose disagreement
    is more meaningful than a ~1-bit scalar's stdev."""
    dispositions = [_g(r, "derived", "disposition") for r in runs]
    dispositions = [d for d in dispositions if d]
    break_counts = [len(_g(r, "verdict_block", "breaks", default=[]) or []) for r in runs]
    top_fixes = [((_g(r, "fit_block", "fixes", default=[]) or [{}])[0] or {}).get("fix", "") for r in runs]
    aesthetics = [tuple(_g(r, "verdict_block", "aesthetic", default=[]) or []) for r in runs]
    return {
        "n": len(runs),
        "disposition": {"values": dispositions, "distinct": len(set(dispositions))},
        "breaks_count": {
            "values": break_counts,
            "stdev": round(statistics.pstdev(break_counts), 3) if len(break_counts) > 1 else 0.0,
        },
        "aesthetic_distinct": len(set(aesthetics)),
        "aesthetics": [list(a) for a in aesthetics],
        "top_fix_distinct": len(set(top_fixes)),
        "top_fixes": top_fixes,
    }


# ---------------------------------------------------------------------------
# Flicker RATE (board #356) — 5 photos x N passes, aggregated into a RATE, not a per-photo report.
#
# stability() answers "does ONE photo flicker". flicker_rate() answers "what FRACTION of photos
# flicker", which is what Step 4 needs: when Marcus disagrees with a break, the rate estimates how
# much of that disagreement is run variance vs judgment. This MEASURES — it must NOT tighten the
# prompt. Some flicker is honest marginality on genuinely-borderline calls (CD #356: the buckle may
# be a legitimately close call); suppressing it before we have labels deletes real signal.
# ---------------------------------------------------------------------------
def flicker_rate(per_photo_runs: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """per_photo_runs = {photo: [artifact_dict per pass]}. Reports the per-photo stability plus the
    RATE across photos: the fraction that flicker on score, breaks count, and aesthetic lane.

    A photo "flickers" on an axis if its passes are not all identical on that axis. disposition_stable
    is the headline (board R3: the disposition IS the verdict, replacing the deleted score); breaks/
    aesthetic flicker on borderline elements is expected and is documented, NOT tuned away.
    """
    photos = list(per_photo_runs.keys())
    per_photo: dict[str, dict[str, Any]] = {ph: stability(runs) for ph, runs in per_photo_runs.items()}

    def _flickers_disposition(s: dict[str, Any]) -> bool:
        return s["disposition"]["distinct"] > 1

    def _flickers_breaks(s: dict[str, Any]) -> bool:
        return len(set(s["breaks_count"]["values"])) > 1

    def _flickers_aesthetic(s: dict[str, Any]) -> bool:
        return s.get("aesthetic_distinct", 1) > 1

    n = len(photos) or 1
    disp_flick = [ph for ph in photos if _flickers_disposition(per_photo[ph])]
    breaks_flick = [ph for ph in photos if _flickers_breaks(per_photo[ph])]
    aesth_flick = [ph for ph in photos if _flickers_aesthetic(per_photo[ph])]
    return {
        "n_photos": len(photos),
        "passes_per_photo": {ph: per_photo[ph]["n"] for ph in photos},
        "per_photo": per_photo,
        "rate": {
            "disposition": round(len(disp_flick) / n, 3),
            "breaks_count": round(len(breaks_flick) / n, 3),
            "aesthetic": round(len(aesth_flick) / n, 3),
        },
        "flickering_photos": {
            "disposition": disp_flick,
            "breaks_count": breaks_flick,
            "aesthetic": aesth_flick,
        },
    }
