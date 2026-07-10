"""Simulated personas — the input to a FEED, mirroring the REAL coaching user model.

A persona stands in for "what Eura knows about a user" (the model coaching owns in
prod): gender, taste identity, declared preferences, rejections (avoids), and owned
items. The feed's need-generator consumes this; nothing here is mart-invented.

The roster is the CANONICAL build-loop roster (Marcus / Dev / Theo / Cole) — reused
verbatim from the coaching harness (eura_mcp/skill/references/personas.md) so the
feed and the coaching build-loop share the same control personas (board #66, CD:
"use the existing build-loop persona owns lists, don't author new ones").

Two `owns` tiers (CD #66): COLD = a session-1 user we barely know (2-3 items, the
week-1 reality and the more important test); WARM = a returning user (the full
closet). Budget is NOT a field — it's inferred per-category from owns (the infer-
first design). Gender = the shopping gender (men/women), the prod `gender_preference`.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Persona:
    persona_id: str
    name: str
    gender: str
    taste_identity: str
    preferences: list[str]
    rejections: list[str]
    owns_warm: list[str]  # the full closet (returning user)
    owns_cold: list[str]  # 2-3 items (session-1 user — the week-1 test)

    def profile(self, tier: str = "cold") -> dict:
        """The need-generator's input — the real coaching-model struct. tier='cold'
        (default, the harder/more-important test) or 'warm'."""
        return {
            "gender": self.gender,
            "taste_identity": self.taste_identity,
            "preferences": list(self.preferences),
            "rejections": list(self.rejections),
            "owns": list(self.owns_cold if tier == "cold" else self.owns_warm),
        }


_PERSONAS: dict[str, Persona] = {
    p.persona_id: p
    for p in [
        Persona(
            persona_id="marcus",
            name="Marcus",
            gender="men",
            taste_identity="rugged-casual menswear, muted earthy tones, considered not fussy",
            preferences=["earthy muted tones"],
            rejections=["nothing flashy"],
            owns_warm=["burgundy pants", "black tee", "white tee", "white sneakers", "grey hoodie", "denim jacket"],
            owns_cold=["white sneakers", "denim jacket", "white tee"],
        ),
        Persona(
            persona_id="dev",
            name="Dev",
            gender="men",
            taste_identity="streetwear, baggy fits, bold but intentional",
            preferences=["baggy fits"],
            rejections=["slim fits", "preppy"],
            owns_warm=["black cargos", "white tee", "graphic tee", "chunky sneakers", "bomber jacket", "beanie"],
            owns_cold=["chunky sneakers", "bomber jacket", "graphic tee"],
        ),
        Persona(
            persona_id="theo",
            name="Theo",
            gender="men",
            taste_identity="clean old-money, tailored, neutral palette",
            preferences=["neutral tones", "clean lines"],
            rejections=["logos", "streetwear"],
            owns_warm=[
                "cream chinos",
                "white oxford",
                "navy polo",
                "brown loafers",
                "white sneakers",
                "navy overshirt",
            ],
            owns_cold=["white oxford", "brown loafers", "cream chinos"],
        ),
        Persona(
            persona_id="cole",
            name="Cole",
            gender="men",
            taste_identity="workwear, utilitarian, rugged",
            preferences=["durable", "functional"],
            rejections=["fussy", "tight"],
            owns_warm=["carpenter pants", "brown flannel", "white tee", "brown boots", "chore jacket"],
            owns_cold=["brown boots", "chore jacket", "carpenter pants"],
        ),
        # CD Pass C (C2): the first WOMENS persona. All authored looks are mens, so the gender
        # filter leaves Ava zero look candidates -> a standalone-only feed (looks_count 0), which
        # is the intended v1 behavior ("no look beats a wrong-gender look"). She exists so that
        # path is validatable end-to-end and reusable for future womens-look rounds.
        Persona(
            persona_id="ava",
            name="Ava",
            gender="women",
            taste_identity="minimalist, clean, elevated basics",
            preferences=["clean lines", "neutral tones"],
            rejections=["logos", "fussy"],
            owns_warm=["black trousers", "white tee", "trench coat", "white sneakers", "silk blouse"],
            owns_cold=["white tee", "white sneakers", "black trousers"],
        ),
    ]
}


def get_persona(persona_id: str) -> Persona | None:
    return _PERSONAS.get(persona_id)


def list_personas() -> list[dict]:
    return [
        {
            "persona_id": p.persona_id,
            "name": p.name,
            "gender": p.gender,
            "taste_identity": p.taste_identity,
            "rejections": p.rejections,
            "owns_cold": p.owns_cold,
            "owns_warm": p.owns_warm,
        }
        for p in _PERSONAS.values()
    ]
