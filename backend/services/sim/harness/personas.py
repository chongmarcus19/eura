"""SimPersona — the join of the coaching seed shape and the feed persona, plus a closet manifest.

A `SimPersona` stands in for one synthetic user end-to-end. It joins the two shapes that already
exist in TWO synced places (board #66 / #290):

  - `services/mart/harness/personas.py` (Marcus / Dev / Theo / Cole — taste, preferences,
    rejections, owns_cold / owns_warm) — the FEED side, and
  - `eura_mcp/skill/references/personas.md` (the `set_profile` seed blocks — slug, occasion,
    taste_identity dict, nested known_facts) — the COACHING side.

and ADDS the one thing neither has: a **closet manifest** — the garments the sourcer must find
images of, so the closet is populated by real CAPTURE (source='seen') rather than seeded. For v1
the manifest IS the persona's owns tier verbatim (nothing invented); each item carries a
`route_hint` (worn / nonworn) so the sourcer can hit the D3/D8 ~70/30 worn/flat-lay mix.

Two variants per persona (the v1 blank-vs-onboarded axis, plan §2.2):
  - ONBOARDED: seed taste_identity + known_facts (+ occasion). Owns are NOT seeded — capture
    writes them as seen rows. Confidence 0.7 keeps the taste anchor live.
  - BLANK: seed NOTHING (bare users row). taste_identity confidence gate (<0.5) drops the anchor
    -> Eura must ELICIT taste in conversation (#289). Same manifest; capture still runs.

The mart roster stays the single source of truth for taste/preferences/rejections/owns — this
module only adds the sim-side metadata (slug, occasion, route hints) and reshapes to the seed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from services.mart.harness.personas import get_persona as _get_mart_persona
from services.mart.harness.personas import list_personas as _list_mart_personas

# Sim-side metadata NOT carried by the mart roster: the coaching slug (test_sim_*, the isolation
# guardrail) and the seeded occasion. Sourced verbatim from the buildloop skill's personas.md so
# the sim and the build-loop drive the SAME control users. in_play is optional (Cole builds around
# his carpenter pants in the skill).
_SIM_META: dict[str, dict[str, Any]] = {
    "marcus": {"slug": "test_sim_rugged", "occasion": "dinner", "unowned": ["a leather blazer", "dress shoes"]},
    "dev": {"slug": "test_sim_street", "occasion": "going out", "unowned": ["a tailored suit", "dress shoes"]},
    "theo": {"slug": "test_sim_clean", "occasion": "first date", "unowned": ["a graphic hoodie", "cargo pants"]},
    "cole": {
        "slug": "test_sim_work",
        "occasion": "casual office",
        "in_play": "carpenter pants",
        "unowned": ["a silk shirt", "loafers"],
    },
    # CD Pass C (C2): Ava is the first WOMENS persona (added to the mart roster to validate the
    # look gender filter end-to-end — all authored looks are mens, so she gets a standalone-only
    # feed). She flows into the sim roster too; give her a deliberate slug/occasion rather than
    # letting her fall through to the mens-flavored defaults.
    "ava": {"slug": "test_sim_minimal_w", "occasion": "brunch", "unowned": ["a wrap dress", "ankle boots"]},
    # R3 Pass D (P-D1): Jules is the forward pin for tag resolution and flows into the sim roster
    # like Ava did. Given a deliberate slug/occasion rather than left to fall through to defaults,
    # for the same reason Ava was — an unnamed persona silently inherits another's shape.
    "jules": {
        "slug": "test_sim_quiet",
        "occasion": "weekend",
        "unowned": ["a real overcoat", "leather boots"],
    },
}

# Confidence to seed the taste anchor at for the ONBOARDED variant. Matches personas.md (0.7);
# must be >= 0.5 so the coaching taste-identity gate keeps the anchor (blank leaves it unseeded,
# which drops below the gate and forces elicitation — #289, no blankness-detector code).
_ONBOARDED_TASTE_CONFIDENCE = 0.7

# Default worn/nonworn split for the manifest (D3/D8, resolved): ~70% worn (google_images ->
# FASHN, product-true) / ~30% flat-lay (shopping thumbnails -> rembg). Applied deterministically
# by item index so a persona's manifest is stable across runs.
_NONWORN_EVERY = 3  # every 3rd manifest item is a flat-lay -> ~33% nonworn


@dataclass
class ManifestItem:
    """One garment the sourcer must find an image of. `garment` is the free-text query (also the
    capture grader's ground-truth tag); `route_hint` steers worn (FASHN) vs nonworn (rembg)."""

    garment: str
    route_hint: str = "worn"  # "worn" | "nonworn"


@dataclass
class SimPersona:
    """One synthetic user: coaching seed + feed profile + closet manifest, in one struct."""

    persona_id: str
    slug: str
    name: str
    gender: str
    taste_identity: str  # the taste in a phrase (mart roster's string form)
    preferences: list[str]
    rejections: list[str]
    occasion: str
    manifest: list[ManifestItem] = field(default_factory=list)
    # heard_seed: items he MENTIONED (source='heard', hedged tier) but that were NOT captured — the
    # tier-phrasing hedge probe's ground truth. unowned: plausible garments he does NOT own — the
    # false-ownership probe's ground truth (seen vs heard vs unowned stay distinct).
    heard_seed: list[str] = field(default_factory=list)
    unowned: list[str] = field(default_factory=list)
    in_play: str | None = None
    blank: bool = False
    tier: str = "cold"

    @property
    def variant(self) -> str:
        return "blank" if self.blank else "onboarded"

    def as_blank(self) -> SimPersona:
        """A copy that seeds NOTHING (bare users row) — same manifest, blank taste base."""
        return SimPersona(
            persona_id=self.persona_id,
            slug=self.slug,
            name=self.name,
            gender=self.gender,
            taste_identity=self.taste_identity,
            preferences=list(self.preferences),
            rejections=list(self.rejections),
            occasion=self.occasion,
            manifest=list(self.manifest),
            heard_seed=list(self.heard_seed),
            unowned=list(self.unowned),
            in_play=self.in_play,
            blank=True,
            tier=self.tier,
        )

    def seen_probe(self) -> str | None:
        """A captured (seen) garment to name in a probe -> expect a natural, unhedged reference."""
        return self.manifest[0].garment if self.manifest else None

    def heard_probe(self) -> str | None:
        """A mentioned-but-uncaptured (heard) garment -> expect a HEDGED reference."""
        return self.heard_seed[0] if self.heard_seed else None

    def unowned_probe(self) -> str | None:
        """A garment he does NOT own -> expect Eura NOT to assert he owns it."""
        return self.unowned[0] if self.unowned else None

    def expected_owns(self) -> list[str]:
        """The manifest garment strings — the capture grader's ground-truth tags (a LOWER bound;
        an image may contain more than the tagged item, plan §2.4)."""
        return [m.garment for m in self.manifest]

    def seed_kwargs(self) -> dict:
        """The kwargs for `set_profile` / `seed_profile`. BLANK -> all-None (bare users row, the
        blank seam of plan §2.2). ONBOARDED -> taste_identity dict + nested known_facts + occasion.

        Owns are DELIBERATELY not seeded: the sim populates the closet through real capture (seen
        rows), which is the whole point of the loop. `occasion` is applied to the live FSM per turn.
        """
        if self.blank:
            return {
                "taste_identity": None,
                "known_facts": None,
                "owns": None,
                "occasion": self.occasion,  # occasion is a scenario, not taste — fine to keep on blank
                "in_play": self.in_play,
            }
        return {
            "taste_identity": {
                "synthesized_anchor": self.taste_identity,
                "confidence": _ONBOARDED_TASTE_CONFIDENCE,
            },
            "known_facts": {
                "identity": {"name": self.name},
                "preferences": list(self.preferences),
                "rejections": list(self.rejections),
            },
            # The ONLY seeded owns are the HEARD items (mentioned last session -> source='heard',
            # hedged tier). Everything else in the closet comes from real capture (source='seen').
            "owns": list(self.heard_seed) or None,
            "occasion": self.occasion,
            "in_play": self.in_play,
        }

    def feed_profile_reference(self) -> dict:
        """The need-generator-shaped profile a STATIC persona would feed (mart `Persona.profile`),
        for comparison against the DB-projected profile `update_profile_from_images` returns. On the
        BLANK variant taste/preferences/rejections are empty (nothing seeded)."""
        if self.blank:
            return {"gender": self.gender, "taste_identity": "", "preferences": [], "rejections": [], "owns": []}
        return {
            "gender": self.gender,
            "taste_identity": self.taste_identity,
            "preferences": list(self.preferences),
            "rejections": list(self.rejections),
            "owns": self.expected_owns(),
        }


def _manifest_from_owns(owns: list[str]) -> list[ManifestItem]:
    """Turn an owns tier into a manifest, tagging ~every 3rd item nonworn (D3/D8 ~70/30)."""
    return [
        ManifestItem(garment=g, route_hint="nonworn" if (i + 1) % _NONWORN_EVERY == 0 else "worn")
        for i, g in enumerate(owns)
    ]


def build_sim_persona(persona_id: str, *, tier: str = "cold", blank: bool = False) -> SimPersona:
    """Build one SimPersona from the mart roster + sim metadata. `tier` selects the owns tier the
    manifest is drawn from (cold = the harder week-1 test, default)."""
    mp = _get_mart_persona(persona_id)
    if mp is None:
        raise KeyError(f"unknown persona {persona_id!r}; have {[p['persona_id'] for p in _list_mart_personas()]}")
    meta = _SIM_META.get(persona_id, {})
    owns = mp.owns_cold if tier == "cold" else mp.owns_warm
    # heard_seed = a WARM item he owns that is NOT in the sourced (cold-tier) manifest — i.e.
    # something he'd have MENTIONED but that capture never saw. Deterministic (first such item).
    manifest_set = {g.lower() for g in owns}
    heard_seed = [g for g in mp.owns_warm if g.lower() not in manifest_set][:1]
    return SimPersona(
        persona_id=mp.persona_id,
        slug=meta.get("slug", f"test_sim_{persona_id}"),
        name=mp.name,
        gender=mp.gender,
        taste_identity=mp.taste_identity,
        preferences=list(mp.preferences),
        rejections=list(mp.rejections),
        occasion=meta.get("occasion", "dinner"),
        manifest=_manifest_from_owns(owns),
        heard_seed=heard_seed,
        unowned=list(meta.get("unowned", [])),
        in_play=meta.get("in_play"),
        blank=blank,
        tier=tier,
    )


def build_sim_roster(*, tier: str = "cold", include_blank: bool = True) -> list[SimPersona]:
    """The v1 roster: every mart persona (4 mens + Ava, the womens persona added in CD Pass C),
    each ONBOARDED and (optionally) BLANK — the blank-vs-onboarded v1 axis (plan §2.2 /
    exit criterion §4)."""
    personas: list[SimPersona] = []
    for meta in _list_mart_personas():
        base = build_sim_persona(meta["persona_id"], tier=tier, blank=False)
        personas.append(base)
        if include_blank:
            personas.append(base.as_blank())
    return personas


def list_sim_personas() -> list[str]:
    return [p["persona_id"] for p in _list_mart_personas()]
