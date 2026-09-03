"""Board R4 Pass 1 — Query Intelligence (Problems 1, 2, 3).

Pure-function coverage for the three deterministic mechanisms:
  P1  noun-less shop-query deflect + expanded garment vocabulary
  P2  attribute-swap intent promotion (_is_shop_adjustment) + material adjustment branch
  P3  aesthetic -> product vocabulary rewrite + brand-gate taste-tag steering

No DB / network / LLM — all targets are pure functions, so these are fast and hermetic.
"""

import pytest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.handlers.chat_handlers import (
    _clean_shop_query,
    _is_explicit_deictic_shop_request,
    _maybe_adjust_prior_query,
)
from controller.mira_controller import (
    _SHOP_PROMOTE_ELIGIBLE,
    _is_shop_adjustment,
    _should_promote_photo_shop,
)
from services.mart.aesthetic_vocab import apply_aesthetic_vocab, detect_aesthetic
from services.mart.garment_vocab import has_garment_noun
from services.mart.harness.brand_gate import _GRAPH_TAGS, _parse_taste


# ------------------------------------------------------------------ P1


def _would_deflect(utterance: str) -> bool:
    """Mirror the handler's guard: deflect on empty OR noun-less final query."""
    q = _clean_shop_query(utterance)
    return not q or not has_garment_noun(q)


def test_p1_nounless_truncated_query_deflects():
    # The exact observed bug: a VAD-truncated ask leaves noun-less text that must NOT search.
    assert _would_deflect("I need a whole outfit. Can you find me")


def test_p1_common_single_word_garments_now_search():
    # Regression guard for the expanded GARMENT_NOUNS — the board's own P2 example is "leather bomber".
    for u in [
        "find me a bomber",
        "I want a windbreaker",
        "look for a turtleneck",
        "find me some joggers",
        "get me a peacoat",
    ]:
        assert not _would_deflect(u), u


def test_p1_normal_requests_unchanged():
    for u in ["find me a bomber jacket", "find me a navy sweater", "find me chelsea boots"]:
        assert not _would_deflect(u), u


# ------------------------------------------------------------------ P2


def test_p2_adjustment_promotes_on_material_and_color_swaps():
    for u in [
        "do they have that in leather?",
        "do they have anything like that in leather? I kinda want a leather bomber",  # board's exact example
        "any of those in navy?",
        "what about suede?",
        "same thing but leather",
        "got any leather ones?",
        "something more streetwear",
    ]:
        assert _is_shop_adjustment(u), u


def test_p2_does_not_promote_opinion_or_facts():
    for u in [
        "is leather worth it?",
        "do they have good reviews?",
        "is leather any good",
        "show me more",
        "I kinda want a leather jacket",  # bare desire, no swap frame -> stays coaching
        "what should I wear tonight",
    ]:
        assert not _is_shop_adjustment(u), u


def test_p2_eligible_set_excludes_nonroutable_coaching_read():
    assert _SHOP_PROMOTE_ELIGIBLE == frozenset({"suggest_improvements", "fashion_question", "check_compatibility"})
    assert "coaching_read" not in _SHOP_PROMOTE_ELIGIBLE  # not in the handler dispatch map
    assert "shop_for_item" not in _SHOP_PROMOTE_ELIGIBLE  # already a shop turn, nothing to promote


def test_explicit_photo_vibe_search_promotes_the_coaching_classification():
    utterance = "I don't know, can you find me things that are this vibe, I guess?"
    assert _is_explicit_deictic_shop_request(utterance)
    assert _should_promote_photo_shop("suggest_improvements", utterance, "white ribbed dress")


def test_photo_vibe_promotion_requires_both_search_language_and_a_grounded_read():
    assert not _should_promote_photo_shop(
        "suggest_improvements", "what do you think of this vibe?", "white ribbed dress"
    )
    assert not _should_promote_photo_shop(
        "suggest_improvements", "find me things that are this vibe", ""
    )


def test_p2_material_branch_swaps_onto_prior():
    assert _maybe_adjust_prior_query("do they have that in leather?", "bomber jacket") == "leather bomber jacket"
    assert _maybe_adjust_prior_query("same but suede", "chelsea boots") == "suede chelsea boots"
    # color branch still works alongside the new material branch
    assert _maybe_adjust_prior_query("any of those in navy?", "sweater") == "navy sweater"
    # a named garment is a fresh request, not an adjustment
    assert _maybe_adjust_prior_query("what about a leather jacket", "bomber jacket") is None


# ------------------------------------------------------------------ P3


def test_p3_gorpcore_jacket_uses_technical_vocab_not_workwear():
    # Acceptance: query contains technical/shell, never "rugged utility".
    out = apply_aesthetic_vocab("rugged utility jacket", "find me a gorpcore jacket")
    assert "technical" in out and "shell" in out
    assert "rugged utility" not in out


def test_p3_gorpcore_sneakers_lean_trail():
    out = apply_aesthetic_vocab("sneakers", "gorpcore sneakers")
    assert out == "trail running shoe"


def test_p3_single_term_never_stacks_the_list():
    # Review #2: the general fallback uses product_terms[0] only, never the whole list.
    out = apply_aesthetic_vocab("jacket", "something more gorpcore")
    assert out.count("gore-tex") == 0 and "waterproof performance" not in out


def test_p3_preserves_user_color():
    out = apply_aesthetic_vocab("navy jacket", "a navy gorpcore jacket")
    assert out.startswith("navy ") and "technical shell jacket" in out


def test_p3_no_aesthetic_is_noop():
    assert apply_aesthetic_vocab("navy sweater", "find me a navy sweater") == "navy sweater"
    assert detect_aesthetic("do they have that in leather?") == ""


def test_p3_brand_gate_steers_aesthetics_within_controlled_vocab():
    # gorpcore now resolves (was the empty set) and every tag is a valid graph direction.
    #
    # BGX (45e034a7): `gorpcore` became a FIRST-CLASS token when the vocabulary went 10 -> 22, so it
    # no longer only aliases to `outdoor` — it resolves to itself AND to `outdoor`, which is the
    # distinction the token was added to make (outdoor AS FASHION vs outdoor as function; see the
    # comment on the token). Asserting `{"outdoor"}` was pinning the pre-expansion behaviour.
    assert _parse_taste("loves gorpcore fits") == {"gorpcore", "outdoor"}
    assert _parse_taste("quiet luxury guy") == {"minimalist", "classic"}
    for tags in (_parse_taste("gorpcore"), _parse_taste("dark academia"), _parse_taste("old money")):
        assert tags <= _GRAPH_TAGS


class TestBudgetOnlyFollowUpsKeepTheGarment:
    """FOUND IN A PRODUCTION SESSION, 2026-09-01. Three consecutive turns from a real user:

        Hoodies less than 30        -> searched
        Less than 30                -> extracted='' -> deflected, "What are you hunting for?"

    The turn before was a hoodie search. He narrowed a budget, she lost the noun, and he had to
    say "hoodies" again to get an answer.

    `under 80` and `cheaper` matched `ADJ_BUDGET_RE`; `less than 30` did not. `less expensive` was
    in the list and the far more common `less than N` was never added — the pattern grew one
    phrase at a time and nobody said this one until a user did.

    A BARE NUMBER IS NOT A CUE, and that half matters as much: "30" alone is a size, a waist or a
    price, and the adjuster returns the prior query VERBATIM, so a wrong guess silently re-runs a
    search he did not ask for. The comparative has to be present.
    """

    _PRIOR = "hoodies"

    @pytest.mark.parametrize(
        "utterance",
        [
            "Less than 30",  # verbatim from the production session
            "less than $30",
            "no more than 40",
            "up to 50 bucks",
            "30 bucks or less",
            "under 80",  # the shapes that already worked, kept as a guard
            "cheaper",
        ],
    )
    def test_a_budget_narrowing_reuses_the_prior_query(self, utterance):
        assert _maybe_adjust_prior_query(utterance, self._PRIOR) == self._PRIOR

    @pytest.mark.parametrize(
        "utterance",
        [
            "30",  # a size, a waist or a price — unknowable
            "size 30",
            "what do you think of this",
        ],
    )
    def test_a_bare_number_is_not_a_budget_cue(self, utterance):
        assert _maybe_adjust_prior_query(utterance, self._PRIOR) is None

    def test_a_named_garment_is_still_a_fresh_search(self):
        """ "hoodies less than 30" names the noun, so it is a request in its own right and must NOT
        take the adjustment path — that is the branch that makes a type switch work."""
        assert _maybe_adjust_prior_query("hoodies less than 30", self._PRIOR) is None

    def test_no_prior_means_no_adjustment(self):
        assert _maybe_adjust_prior_query("Less than 30", None) is None
