"""C4 — a jumper named Watch carded for `watch`, three runs running.

`WATCH_ROLLNECK_JUMPER_PALE_STONE` is a JUMPER whose model name is Watch. `slot_of` resolves a
title by its first recognised garment word, so the title read `accent`, the phrase read `accent`,
and `category_matches` returned True on equality before any mismatch test ran. Identical
collision family to RoyaleKnit.

AND THE ROOT CAUSE WAS BIGGER THAN THE CARD. The only word in that title the vocabulary could
see was "watch": `jumper`, `rollneck`, `chain`, `necklace`, `bracelet`, `ring` and `sunglasses`
were absent from `garment_vocab` entirely. `has_garment_noun("a navy jumper")` returned **False**
— so a jumper was invisible to item extraction (guard 2 drops a row whose name carries no
garment noun), to the card path, to `grounding`'s attribution and to G1's invention check.

The jewellery half matters more than the jumper: Marcus's blind labels name jewellery as the
highest-leverage change on THREE OF FOUR frames — "some rings, bracelet or a chain/necklace" —
and every one of those words was invisible to the instrument measuring whether she says it.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.mart.garment_vocab import has_garment_noun  # noqa: E402
from services.mart.reference_card import category_matches, slot_of  # noqa: E402


class TestTheVocabularyWasBlind:
    @pytest.mark.parametrize(
        "word",
        ["jumper", "jumpers", "rollneck", "chain", "necklace", "bracelet", "ring", "sunglasses"],
    )
    def test_it_can_see_them_now(self, word):
        assert has_garment_noun(f"a navy {word}"), f"{word} is invisible to the vocabulary"

    @pytest.mark.parametrize("word", ["jumper", "rollneck"])
    def test_british_sweater_words_slot_to_mid(self, word):
        assert slot_of(word) == "mid"

    @pytest.mark.parametrize("word", ["chain", "necklace", "bracelet", "ring", "sunglasses"])
    def test_jewellery_slots_to_accent(self, word):
        """With the watch and the belt, which is where a stylist puts it."""
        assert slot_of(word) == "accent"


class TestTheCollision:
    def test_a_jumper_named_watch_does_not_card_for_watch(self):
        assert not category_matches("watch", "WATCH ROLLNECK JUMPER PALE STONE")

    def test_the_royaleknit_family(self):
        assert not category_matches("chain", "ROYALEKNIT Merino Crewneck")

    def test_a_real_watch_still_cards(self):
        assert category_matches("watch", "Timex Weekender 38mm Watch")

    @pytest.mark.parametrize(
        "phrase,title",
        [
            ("chain", "Silver Curb Chain"),
            ("belt", "Brown Leather Belt"),
            ("bag", "Canvas Tote Bag"),
            ("bracelet", "Beaded Bracelet"),
            ("ring", "Signet Ring"),
        ],
    )
    def test_the_accessory_she_asked_for_still_cards(self, phrase, title):
        assert category_matches(phrase, title)


class TestTheAsymmetryIsDeliberate:
    """It is why `accent` can stay out of the strict slot set."""

    def test_an_accessory_against_a_garment_is_a_mismatch(self):
        """A jumper is not a watch, and no vocabulary drift makes it one."""
        assert not category_matches("watch", "Merino Crew Jumper")

    def test_a_garment_against_an_accessory_still_fails_open(self):
        """The docstring's worry, and it is real in this direction only: a belt reads as `waist`,
        so a belt against an unrecognised title must be shown rather than suppressed."""
        assert category_matches("belt", "Woven D-Ring Something")

    def test_an_unrecognised_title_is_shown_not_suppressed(self):
        """Suppressing what we cannot classify would shrink the catalogue to the words in
        `garment_vocab`, which is the failure the brand-noun gate already taught this codebase.

        NOTE the title: my first attempt used "…Fox Head Patch" and it failed, correctly, on the
        PRE-EXISTING part-is-not-the-thing gate — `patch` is a part, like the sneaker laces that
        gate was written for. The new branch never ran. A title with no part word and no garment
        word is what tests the fail-open path."""
        assert category_matches("watch", "Maison Kitsune Tricolour Fox")


def test_the_harness_mirror_has_not_drifted():
    """`grounding._GARMENT_NOUNS` mirrors this vocabulary and `test_grounding` parses both with
    `ast`. Asserted here too so a backend-only addition fails on the side that made it."""
    repo = Path(__file__).resolve().parents[2]
    mirror = (repo / "harness" / "grounding.py").read_text()
    for word in ("jumper", "rollneck", "chain", "necklace", "bracelet", "ring", "sunglasses"):
        assert f'"{word}"' in mirror, f"{word} was added to the backend and not to the mirror"
