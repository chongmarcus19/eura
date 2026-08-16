"""The three pinned audit personas, transcribed verbatim from references/personas.md.

**PINNED FIXTURES — do not edit.** The manifest tracks results per persona across
weeks, so changing a taste string retroactively invalidates every prior
comparison. If a persona needs to change, add a fourth and retire the old one
rather than rewriting in place (references/personas.md, "Adding a persona").

Rotation, per references/personas.md: index 0 -> Jordan+Miles, 1 -> Miles+Cal,
2 -> Jordan+Cal, then repeats. Jordan x Miles is the widest taste gap and the
strongest test of the taste-differentiation flag.
"""
from __future__ import annotations

__all__ = ["PERSONAS", "ROTATION", "pair_for_index", "seed_kwargs"]

PERSONAS: dict[str, dict] = {
    # --- Jordan — minimalist / quiet luxury ---------------------------------
    "test_audit_jordan": {
        "user_id": "test_audit_jordan",
        "taste_identity": {
            "practical": "minimalist",
            "aspirational": "quiet luxury",
            "emotional": "composed",
            "user_phrasing": [
                "I want to look like I didn't try that hard but everything fits right",
                "no logos, nothing loud",
                "I'd rather own five things I love than twenty I like",
            ],
            "synthesized_anchor": (
                "Clean lines, muted palette, quality that shows in the fit rather than the label."
            ),
            "confidence": 0.85,
        },
        "known_facts": {
            "identity": {
                "build": "5'10, lean, slightly long torso",
                "occupation": "product designer",
                "age_range": "late 20s",
            },
            "preferences": [
                "prefers tonal and monochrome over contrast",
                "cares a lot about how trousers break over the shoe",
                "gravitates to natural fibers - wool, cotton, linen",
            ],
            "life_context": [
                "works in a studio with a relaxed dress code",
                "walks or takes transit everywhere",
            ],
            "rejections": [
                "visible logos",
                "graphic prints",
                "anything oversized or baggy",
            ],
        },
        "colors": {
            "analysis": {
                "season": "cool summer",
                "undertone": "cool",
                "best_colors": ["navy", "charcoal", "stone", "off-white"],
            },
            "gravitates_toward": ["charcoal", "navy", "cream", "grey"],
        },
        "owns": [
            "navy wool trousers", "charcoal crewneck", "white oxford shirt",
            "black leather derbies", "grey overcoat", "off-white tee",
            "dark indigo jeans", "tan suede chelsea boots",
        ],
    },
    # --- Miles — streetwear-forward ------------------------------------------
    "test_audit_miles": {
        "user_id": "test_audit_miles",
        "taste_identity": {
            "practical": "streetwear",
            "aspirational": "culturally current",
            "emotional": "expressive",
            "user_phrasing": [
                "I want people to actually notice the fit",
                "I'd rather be a little too much than boring",
                "the silhouette is the whole thing",
            ],
            "synthesized_anchor": (
                "Considered volume and a piece worth looking at, with enough restraint "
                "that it reads intentional rather than costume."
            ),
            "confidence": 0.85,
        },
        "known_facts": {
            "identity": {
                "build": "6'0, average build, broad shoulders",
                "occupation": "works in music production",
                "age_range": "early 20s",
            },
            "preferences": [
                "plays with proportion - wide bottoms, cropped tops",
                "layers even when the weather does not require it",
                "footwear is where the money goes",
            ],
            "life_context": [
                "nights out several times a week",
                "follows drops and release calendars",
            ],
            "rejections": [
                "anything that reads corporate or safe",
                "slim tapered trousers",
                "plain dad sneakers",
            ],
        },
        "colors": {
            "analysis": {
                "season": "deep winter",
                "undertone": "neutral",
                "best_colors": ["black", "true white", "deep red"],
            },
            "gravitates_toward": ["black", "washed olive", "faded orange", "ecru"],
        },
        "owns": [
            "black wide-leg cargos", "boxy graphic tee", "washed olive work jacket",
            "chunky black sneakers", "cropped hoodie", "faded band tee",
            "nylon shell jacket", "beanie",
        ],
    },
    # --- Cal — workwear / rugged casual --------------------------------------
    "test_audit_cal": {
        "user_id": "test_audit_cal",
        "taste_identity": {
            "practical": "workwear",
            "aspirational": "rugged and capable",
            "emotional": "unfussy",
            "user_phrasing": [
                "I want stuff that holds up",
                "I do not want to think about whether I can sit on the ground in it",
                "if it looks better beat up, that is a good sign",
            ],
            "synthesized_anchor": (
                "Durable fabrics and earth tones, put together enough to be respectable "
                "but built to actually be used."
            ),
            "confidence": 0.85,
        },
        "known_facts": {
            "identity": {
                "build": "5'11, solid build, thick through the chest",
                "occupation": "field engineer",
                "age_range": "mid 20s",
            },
            "preferences": [
                "heavyweight fabrics - duck canvas, selvedge denim, waxed cotton",
                "earth tones and faded neutrals",
                "boots over sneakers almost always",
            ],
            "life_context": [
                "splits time between site visits and the office",
                "outdoors on weekends",
            ],
            "rejections": [
                "delicate or dry-clean-only fabrics",
                "anything that looks fashion-forward for its own sake",
                "bright or saturated color",
            ],
        },
        "colors": {
            "analysis": {
                "season": "warm autumn",
                "undertone": "warm",
                "best_colors": ["olive", "rust", "tobacco", "cream"],
            },
            "gravitates_toward": ["olive", "brown", "faded indigo", "oatmeal"],
        },
        "owns": [
            "duck canvas chore coat", "selvedge denim jeans", "oatmeal waffle henley",
            "brown leather work boots", "olive flannel shirt", "waxed cotton jacket",
            "heavyweight grey tee", "wool watch cap",
        ],
    },
}

#: references/personas.md: "run 1 uses Jordan + Miles, run 2 Miles + Cal,
#: run 3 Jordan + Cal, then repeats."
ROTATION: list[tuple[str, str]] = [
    ("test_audit_jordan", "test_audit_miles"),
    ("test_audit_miles", "test_audit_cal"),
    ("test_audit_jordan", "test_audit_cal"),
]


def pair_for_index(index: int) -> tuple[str, str]:
    """Which persona pair runs at this rotation index."""
    return ROTATION[index % len(ROTATION)]


def seed_kwargs(user_id: str) -> dict:
    """kwargs for eura-profile-injection's set_profile, exactly as pinned."""
    p = PERSONAS[user_id]
    return {
        "user_id": p["user_id"],
        "taste_identity": p["taste_identity"],
        "known_facts": p["known_facts"],
        "colors": p["colors"],
        "owns": p["owns"],
    }


def tests_roundtrip() -> dict:
    """Re-verify this module against references/personas.md.

    Unlike the scenario bank — which re-exports the selector's copy and is
    therefore 1:1 by construction — these blocks were transcribed by hand, so
    they are exactly the kind of thing that drifts. Since the fixtures are
    pinned for cross-week comparability, a silent edit here would invalidate
    history rather than just break a run. Checked in the --verify preflight.
    """
    import ast
    import re
    from pathlib import Path

    md = (Path(__file__).parent / "references" / "personas.md").read_text()
    blocks = re.findall(r"(set_profile\(.*?\n\))", md, re.S)

    problems: list[str] = []
    seen: list[str] = []
    for b in blocks:
        call = ast.parse(b, mode="eval").body
        got = {kw.arg: ast.literal_eval(kw.value) for kw in call.keywords}
        uid = got.get("user_id")
        seen.append(uid)
        if uid not in PERSONAS:
            problems.append(f"{uid} in personas.md but not in PERSONAS")
            continue
        for field in ("taste_identity", "known_facts", "colors", "owns"):
            if got.get(field) != PERSONAS[uid].get(field):
                problems.append(f"{uid}.{field} differs from personas.md")

    for uid in PERSONAS:
        if uid not in seen:
            problems.append(f"{uid} in PERSONAS but not in personas.md")

    return {"ok": not problems, "count": len(PERSONAS), "problems": problems}
