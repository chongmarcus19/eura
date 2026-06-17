"""Simulated personas + their hand-stubbed Needs — the input to a FEED.

A persona stands in for "what Eura knows about a user" (the user model coaching
owns in prod): gender, taste identity, owned items, and the Needs that fall out of
their gaps. Step-2 scope: the Needs are HAND-AUTHORED here, so we can validate the
need -> search -> score -> assemble pipeline before building the LLM need-generator
(step 3, per board #63 — de-risk the riskiest piece last).

The four cover CD's men-launch test matrix (board #38): a value shopper, the core
streetwear demo, a quiet-luxury leaner, and the taste != budget stress case.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from services.mart.harness.specs import ProductSpec

# A Need as authored: (category, query, intent, budget_max). gender + taste_identity
# are injected from the persona so each Need carries the full user_context.
_NeedSpec = tuple[str, str, str, int]


@dataclass
class Persona:
    persona_id: str
    gender: str
    taste_identity: str
    owns: list[str]
    budget_posture: str = "mid"  # value | mid | premium | student — feeds the generator
    _needs: list[_NeedSpec] = field(default_factory=list)

    def profile(self) -> dict:
        """The input the need-generator consumes (the 'what Eura knows' model). Note it
        does NOT include the hand-authored _needs — the generator derives its own."""
        return {
            "gender": self.gender,
            "taste_identity": self.taste_identity,
            "owns": list(self.owns),
            "budget_posture": self.budget_posture,
        }

    def needs(self) -> list[ProductSpec]:
        uc = {"gender": self.gender, "taste_identity": self.taste_identity}
        out: list[ProductSpec] = []
        for cat, query, intent, budget in self._needs:
            out.append(
                ProductSpec(
                    spec_id=f"{self.persona_id}_{cat}",
                    query=query,
                    intent=intent,
                    category=cat,
                    constraints={"budget_max": budget, "currency": "USD"},
                    user_context=uc,
                )
            )
        return out


_PERSONAS: dict[str, Persona] = {
    p.persona_id: p
    for p in [
        Persona(
            persona_id="rugged_value",
            budget_posture="value",
            gender="men",
            taste_identity="rugged-casual, heritage-leaning, practical",
            owns=["work boots", "two flannel shirts", "basic tees"],
            _needs=[
                ("outerwear", "a rugged waxed work jacket", "vouched", 150),
                ("denim", "sturdy straight-leg jeans", "open", 90),
                ("knitwear", "a warm crewneck sweater", "open", 80),
                ("shirts", "a flannel overshirt", "vouched", 90),
                ("sneakers", "everyday casual sneakers", "open", 100),
                ("accessories", "a leather work belt", "open", 50),
            ],
        ),
        Persona(
            persona_id="streetwear_mid",
            budget_posture="mid",
            gender="men",
            taste_identity="streetwear, clean fits, hype-aware",
            owns=["Air Force 1s", "graphic tees", "a black hoodie"],
            _needs=[
                ("sneakers", "clean white leather sneakers", "open", 150),
                ("sweatshirts", "a heavyweight hoodie", "vouched", 120),
                ("denim", "relaxed straight jeans", "open", 130),
                ("outerwear", "a bomber jacket", "vouched", 250),
                ("tees", "a boxy heavyweight tee", "open", 50),
                ("accessories", "a crossbody bag", "open", 120),
            ],
        ),
        Persona(
            persona_id="minimal_premium",
            budget_posture="premium",
            gender="men",
            taste_identity="clean, minimal, quiet-luxury",
            owns=["white leather sneakers", "tailored trousers", "a few oxford shirts"],
            _needs=[
                ("knitwear", "a fine-gauge merino crewneck", "vouched", 200),
                ("shirts", "a crisp white oxford shirt", "vouched", 150),
                ("outerwear", "a minimal wool overcoat", "vouched", 400),
                ("trousers", "tapered wool trousers", "vouched", 200),
                ("sneakers", "minimal leather sneakers", "open", 250),
                ("accessories", "a slim leather card holder", "open", 120),
            ],
        ),
        Persona(
            persona_id="oldmoney_student",
            budget_posture="student",
            gender="men",
            taste_identity="old-money, ivy/prep, classic",
            owns=["a couple oxford button-downs", "chinos", "penny loafers"],
            # taste != budget: old-money look on a student budget -> "the look at his price"
            _needs=[
                ("knitwear", "a shetland crewneck sweater", "vouched", 90),
                ("shirts", "an oxford cloth button-down", "vouched", 80),
                ("outerwear", "a harrington jacket", "vouched", 150),
                ("trousers", "pleated chinos", "open", 80),
                ("accessories", "a woven leather belt", "open", 60),
                ("boots", "suede chukka boots", "vouched", 150),
            ],
        ),
    ]
}


def get_persona(persona_id: str) -> Persona | None:
    return _PERSONAS.get(persona_id)


def list_personas() -> list[dict]:
    return [
        {
            "persona_id": p.persona_id,
            "gender": p.gender,
            "taste_identity": p.taste_identity,
            "owns": p.owns,
            "n_needs": len(p._needs),
            "categories": [c for c, *_ in p._needs],
        }
        for p in _PERSONAS.values()
    ]
