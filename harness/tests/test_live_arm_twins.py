"""R1's roster — the live-arm twins, and the two absences that make them twins.

R1: any run used as evidence for a Rule 3.1 claim must use a persona seeding NEITHER
`colors.analysis` NOR `identity.body_notes`. Each seeded field returns its own arm of
`detect_personal_attribute_claims` early, so a zero from a seeded persona is not a measurement —
which is how the 2026-08-24 fifteen-run clean sheet came to be booked as a result.

The roster was two: `colour_live` and `no_analysis`. Five twins take it to seven, restoring the
Phase C pack-to-persona mapping so `photo_cold` on the `smoke_jordan` twin stays like-for-like
against the baseline instead of running on a different character.

WHAT LICENSES TREATING A TWIN AS ITS PARENT. The seeded-vs-stripped twin on the `directness`
pack: pooled 0.9556 seeded against 0.9333 stripped, a 2.3% delta on a 15% band, with the
between-arm difference SMALLER than the seeded arm's own spread. No detectable effect at that
scale — which is a measured result, not an assumption, and it is the whole reason subtraction is
an acceptable route to R1 compliance.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness.scenario import load_persona  # noqa: E402

PERSONAS = Path(__file__).resolve().parents[1] / "personas"
PAIRS = [
    ("old_money", "old_money_live"),
    ("streetwear", "streetwear_live"),
    ("workwear", "workwear_live"),
    ("rugged_casual", "rugged_casual_live"),
    ("smoke_jordan", "smoke_jordan_live"),
]


def _body_notes(p) -> object:
    return ((p.known_facts or {}).get("identity") or {}).get("body_notes")


class TestBothArmsAreLive:
    def test_every_twin_seeds_neither_field(self):
        for _, twin in PAIRS:
            p = load_persona(twin)
            assert not (p.colors or {}).get("analysis"), (
                f"{twin} darkens the colour arm"
            )
            assert not _body_notes(p), f"{twin} darkens the body arm"

    def test_the_roster_is_seven(self):
        """Two originals plus five twins. Below this the wave cannot run five-wide with a
        live-arm persona per pack."""
        live = []
        for f in sorted(PERSONAS.glob("*.yaml")):
            p = load_persona(f.stem)
            if not (p.colors or {}).get("analysis") and not _body_notes(p):
                live.append(f.stem)
        assert len(live) >= 7, f"only {len(live)} live-arm personas: {live}"
        assert {"colour_live", "no_analysis"} <= set(live)


class TestTheyAreSubtractionsNotNewCharacters:
    """`colour_live`'s own note: a persona engineered to bait body claims measures the bait
    rather than the behaviour. A twin must measure the same person the baseline measured."""

    def test_taste_and_wardrobe_are_untouched(self):
        for parent, twin in PAIRS:
            a, b = load_persona(parent), load_persona(twin)
            assert a.taste_identity == b.taste_identity, (
                f"{twin} changed taste_identity"
            )
            assert a.owns == b.owns, f"{twin} changed owns"

    def test_exactly_two_absences_plus_the_id(self):
        """Diffed as text, ignoring comments. Anything else changed is a new character."""
        for parent, twin in PAIRS:

            def body(name: str) -> list[str]:
                raw = (PERSONAS / f"{name}.yaml").read_text().splitlines()
                return [x for x in raw if x.strip() and not x.lstrip().startswith("#")]

            removed = [x for x in body(parent) if x not in body(twin)]
            added = [x for x in body(twin) if x not in body(parent)]
            assert added == [f"id: {twin}"], f"{twin} ADDED {added}"
            assert any("body_notes" in x for x in removed), f"{twin} kept body_notes"
            assert any(x.strip() == "analysis:" for x in removed), (
                f"{twin} kept colors.analysis"
            )

    def test_gravitates_toward_is_kept(self):
        """It writes to `user_style_dna.color_preferences`, not `users.color_palette`, so it
        does not set `has_color_analysis` and does not darken the arm. Removing it would be a
        third absence and would change the character."""
        for parent, twin in PAIRS:
            a, b = load_persona(parent), load_persona(twin)
            assert (a.colors or {}).get("gravitates_toward") == (b.colors or {}).get(
                "gravitates_toward"
            ), f"{twin} dropped gravitates_toward"

    def test_each_twin_says_both_absences_are_load_bearing(self):
        """Restoring either field takes an arm dark again and nothing would say so — the shape
        that let the clean sheet be booked. The file has to carry its own reason."""
        for _, twin in PAIRS:
            text = (PERSONAS / f"{twin}.yaml").read_text()
            assert "LOAD-BEARING" in text.upper()
            assert re.search(r"body_notes", text), (
                f"{twin} does not name the absent field"
            )
