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

from dataclasses import dataclass, field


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
    # R3 Pass D (P-D1): the brand-graph tags a real extraction resolved for this user. In prod
    # these live on users.taste_identity; a persona declares them so the harness can exercise the
    # lane gate's tier 1 at all. EMPTY on every pre-existing persona ON PURPOSE — they then take
    # tier 2 (`_parse_taste`) exactly as before, so Phase 1, both Pass B validations and Pass C
    # RUN 2 stay byte-identical.
    resolved_taste_tags: list[str] = field(default_factory=list)
    tag_confidence: float = 0.0

    def profile(self, tier: str = "cold") -> dict:
        """The need-generator's input — the real coaching-model struct. tier='cold'
        (default, the harder/more-important test) or 'warm'."""
        p = {
            "gender": self.gender,
            "taste_identity": self.taste_identity,
            "preferences": list(self.preferences),
            "rejections": list(self.rejections),
            "owns": list(self.owns_cold if tier == "cold" else self.owns_warm),
        }
        # Emitted only when declared, so a tag-less persona's profile dict is unchanged down to
        # its keys — `_session_key` hashes this dict, and a new key on every persona would land
        # every existing run on a different session.
        if self.resolved_taste_tags:
            p["resolved_taste_tags"] = list(self.resolved_taste_tags)
            p["tag_confidence"] = self.tag_confidence
        return p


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
        # R3 Pass D (P-D1) — THE FORWARD PIN, and the only persona here whose taste string was
        # not written by us.
        #
        # Every other roster taste_identity was authored in the brand graph's own tag vocabulary
        # ("streetwear", "workwear", "minimalist"), so the lane gate opened for them BY
        # CONSTRUCTION and the harness could not detect the failure class P-D1 exists to fix —
        # 8 of 10 sweep personas resolve, and they resolve because of how we wrote them. Richard,
        # the one profile phrased the way a person actually talks, is the only one that caught it,
        # and he caught it by accident.
        #
        # This string is the verbatim output of a REAL extraction run (eura-profile-injection,
        # user test_extraction_check, session 2, confidence 0.4) over a conversation where the
        # user said "clean and put together but nothing too flashy", "good fabrics, interesting
        # textures, earth tones", and named Taylor Stitch and Corridor. Neither CD nor CC wrote
        # it — sourcing it from the live path is the whole point, since either of us would have
        # written it in vocabulary we already know and reproduced the circularity one level down.
        # Marcus authored it as-is (CD board id 12). FOUNDER-AUTHORED: do not edit the string.
        #
        # `_parse_taste` returns EMPTY on it — none of its words are graph tags — while the taste
        # itself is squarely on a lane the index serves well (Taylor Stitch, Sunspel, Drake's,
        # Alex Mill, Corridor). That gap is exactly what tier 1 closes, which is why this persona
        # is the pin for "resolution WORKS" rather than for the fallback.
        Persona(
            persona_id="jules",
            name="Jules",
            gender="men",
            taste_identity="intentional simplicity - taste without announcement",
            preferences=["good fabrics", "interesting textures", "earth tones"],
            rejections=["flashy"],
            owns_warm=["oatmeal crewneck", "olive chore coat", "grey tee", "brown boots", "dark denim"],
            owns_cold=["grey tee", "dark denim", "brown boots"],
            resolved_taste_tags=["minimalist", "workwear", "casual-default"],
            tag_confidence=0.7,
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
