"""Does the scorecard answer the question the mart actually poses?

The mart's contract is that a soft signal REPEATED becomes a hard avoid. So the
measurable claim is not "the feed changed" — feeds change on their own — it is
"the feed changed in the direction asked". These pin that distinction, and the
control that keeps it honest.

Not run by CI — CI's pytest job is `working-directory: backend`. From the repo
root:  python -m pytest harness/tests/ -v
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from harness.mart_scorecard import score_mart_run  # noqa: E402

JACKET = {"id": "a", "title": "Wool Chore Jacket", "brand": "Stussy"}
DENIM = {"id": "b", "title": "Selvedge Denim Jeans", "brand": "Noah"}
TEE = {"id": "c", "title": "Pima Cotton Tee", "brand": "Buck Mason"}


def _run(*turns) -> dict:
    return {"turns": [dict(n=i + 1, **t) for i, t in enumerate(turns)]}


def _react(signal="", card="", feedback=""):
    return {"signal": signal, "card": card, "feedback": feedback}


# --- the four signals ----------------------------------------------------

def test_less_is_honoured_when_the_kind_disappears():
    card = score_mart_run(_run(
        {"cards": [JACKET, DENIM], "reaction": _react("less", "Wool Chore Jacket")},
        {"cards": [DENIM, TEE], "reaction": {}},
    ))
    assert card.asks[0].honoured is True
    assert card.rate == 1.0


def test_less_is_a_miss_when_it_comes_back():
    card = score_mart_run(_run(
        {"cards": [JACKET, DENIM], "reaction": _react("less", "Wool Chore Jacket")},
        {"cards": [JACKET, TEE], "reaction": {}},
    ))
    assert card.asks[0].honoured is False
    assert "still present" in card.asks[0].why


def test_save_is_honoured_when_it_persists():
    card = score_mart_run(_run(
        {"cards": [JACKET, DENIM], "reaction": _react("save", "Wool Chore Jacket")},
        {"cards": [JACKET], "reaction": {}},
    ))
    assert card.asks[0].honoured is True


def test_save_is_a_miss_when_it_vanishes():
    card = score_mart_run(_run(
        {"cards": [JACKET], "reaction": _react("save", "Wool Chore Jacket")},
        {"cards": [TEE], "reaction": {}},
    ))
    assert card.asks[0].honoured is False
    assert "despite save" in card.asks[0].why


def test_more_wants_the_kind_to_return():
    honoured = score_mart_run(_run(
        {"cards": [DENIM], "reaction": _react("more", "Selvedge Denim Jeans")},
        {"cards": [DENIM, TEE], "reaction": {}},
    ))
    missed = score_mart_run(_run(
        {"cards": [DENIM], "reaction": _react("more", "Selvedge Denim Jeans")},
        {"cards": [TEE], "reaction": {}},
    ))
    assert honoured.asks[0].honoured is True
    assert missed.asks[0].honoured is False


# --- matching is by KIND, not by SKU -------------------------------------

def test_a_different_sku_of_the_same_GARMENT_still_counts_as_present():
    """The mart is not asked to drop one SKU, it is asked to stop showing that
    KIND — so a different wool jacket is the signal being ignored."""
    other_jacket = {"id": "z", "title": "Wool Field Jacket", "brand": "Noah"}
    card = score_mart_run(_run(
        {"cards": [JACKET], "reaction": _react("less", "Wool Chore Jacket")},
        {"cards": [other_jacket], "reaction": {}},
    ))
    assert card.asks[0].honoured is False, "same garment kind should read as present"


def test_the_same_brand_in_a_different_garment_does_NOT_count():
    """`less: Wool Chore Jacket` asks for less of that GARMENT, not less of that
    brand. Scoring a Stussy trouser as a miss would punish the mart for
    correctly narrowing the kind while keeping a brand he likes."""
    same_brand_other_kind = {"id": "z", "title": "Canvas Work Pant", "brand": "Stussy"}
    card = score_mart_run(_run(
        {"cards": [JACKET], "reaction": _react("less", "Wool Chore Jacket")},
        {"cards": [same_brand_other_kind], "reaction": {}},
    ))
    assert card.asks[0].honoured is True


# --- refusals to score ---------------------------------------------------

def test_the_last_ask_is_unjudgeable_not_a_miss():
    """Nothing followed it, so there is no evidence either way."""
    card = score_mart_run(_run(
        {"cards": [JACKET], "reaction": _react("less", "Wool Chore Jacket")},
    ))
    assert card.asks[0].honoured is None
    assert card.rate is None
    assert "no drop followed" in card.asks[0].why


def test_an_empty_next_drop_is_not_scored_as_success():
    """A drop that returned nothing removes everything — counting that as
    honouring `less` would score a broken mart as a working one."""
    card = score_mart_run(_run(
        {"cards": [JACKET], "reaction": _react("less", "Wool Chore Jacket")},
        {"cards": [], "reaction": {}},
    ))
    assert card.asks[0].honoured is None
    assert "no cards" in card.asks[0].why


def test_vague_typed_feedback_is_not_scored():
    card = score_mart_run(_run(
        {"cards": [JACKET], "reaction": _react(feedback="nah")},
        {"cards": [JACKET], "reaction": {}},
    ))
    assert card.asks[0].honoured is None
    assert "too vague" in card.asks[0].why


def test_specific_typed_feedback_is_scored():
    card = score_mart_run(_run(
        {"cards": [JACKET], "reaction": _react(feedback="less wool chore jackets please")},
        {"cards": [TEE], "reaction": {}},
    ))
    assert card.asks[0].honoured is True


# --- the control ---------------------------------------------------------

def test_churn_is_measured_so_a_score_can_be_read_against_it():
    card = score_mart_run(_run(
        {"cards": [JACKET, DENIM], "reaction": _react("less", "Wool Chore Jacket")},
        {"cards": [TEE], "reaction": {}},
    ))
    assert card.mean_churn == 1.0  # both previous cards gone


def test_high_churn_is_flagged_in_the_render():
    """An honoured signal against a feed that reshuffles wholesale is not
    evidence, and the report should not let a reader miss that."""
    card = score_mart_run(_run(
        {"cards": [JACKET, DENIM], "reaction": _react("less", "Wool Chore Jacket")},
        {"cards": [TEE], "reaction": {}},
    ))
    assert "CAUTION" in card.render()


def test_low_churn_is_not_flagged():
    card = score_mart_run(_run(
        {"cards": [JACKET, DENIM, TEE], "reaction": _react("save", "Pima Cotton Tee")},
        {"cards": [JACKET, DENIM, TEE], "reaction": {}},
    ))
    assert "CAUTION" not in card.render()


# --- shape ---------------------------------------------------------------

def test_a_run_with_no_asks_says_so():
    card = score_mart_run(_run({"cards": [JACKET], "reaction": {}}))
    assert card.rate is None
    assert any("never asked" in n for n in card.notes)


def test_scorecard_serialises():
    card = score_mart_run(_run(
        {"cards": [JACKET], "reaction": _react("less", "Wool Chore Jacket")},
        {"cards": [TEE], "reaction": {}},
    ))
    d = card.to_dict()
    assert set(d) == {"asks", "judged", "honoured", "rate", "mean_churn", "notes"}
    assert d["rate"] == 1.0


def test_it_accepts_a_martrun_object_not_just_a_dict():
    from harness.mart_loop import MartRun, MartTurn

    run = MartRun(persona_id="p")
    run.turns = [
        MartTurn(n=1, cards=[JACKET], reaction=_react("less", "Wool Chore Jacket")),
        MartTurn(n=2, cards=[TEE]),
    ]
    assert score_mart_run(run).asks[0].honoured is True


# --- the profile seam ----------------------------------------------------
#
# The first live run failed three turns with "'dict' object has no attribute
# 'lower'". Persona.to_mcp_dict() is eura_mcp's shape, where taste_identity is a
# DICT; the mart declares it as a STRING because its need generator reads prose.
# Assuming one struct served both surfaces is what broke it.

def test_mart_profile_flattens_taste_identity_to_a_string():
    from harness.mart_loop import mart_profile
    from harness.scenario import Persona

    p = Persona(
        id="test_cal",
        taste_identity={"practical": "workwear", "aspirational": "rugged",
                        "emotional": "grounded"},
        known_facts={"preferences": ["earth tones"], "rejections": ["logos"],
                     "identity": {"gender": "men"}},
        owns=["olive chore coat"],
    )
    prof = mart_profile(p)
    assert isinstance(prof["taste_identity"], str), "the mart calls .lower() on this"
    assert "workwear" in prof["taste_identity"]
    assert prof["preferences"] == ["earth tones"]
    assert prof["rejections"] == ["logos"]
    assert prof["owns"] == ["olive chore coat"]
    assert prof["gender"] == "men"


def test_mart_profile_never_emits_the_eura_mcp_keys():
    """Sending known_facts/colors to the mart is what a copied struct would do."""
    from harness.mart_loop import mart_profile
    from harness.scenario import Persona

    prof = mart_profile(Persona(id="p", taste_identity={"practical": "x"},
                                known_facts={"identity": {}}, colors={"analysis": {}}))
    assert "known_facts" not in prof and "colors" not in prof


def test_mart_profile_falls_back_to_the_anchor_when_parts_are_absent():
    from harness.mart_loop import mart_profile
    from harness.scenario import Persona

    prof = mart_profile(Persona(id="p", taste_identity={"synthesized_anchor": "quiet and durable"}))
    assert prof["taste_identity"] == "quiet and durable"


def test_mart_profile_is_strings_all_the_way_down():
    """The version of this test that only checked the CONTAINER passed while
    preferences was a list of dicts, and the live run failed on .strip().
    Check the ELEMENTS."""
    from harness.mart_loop import mart_profile
    from harness.scenario import load_persona

    prof = mart_profile(load_persona("smoke_jordan"))
    for k, v in prof.items():
        assert isinstance(v, (str, list)), f"{k} is {type(v).__name__}"
        if isinstance(v, list):
            for i, item in enumerate(v):
                assert isinstance(item, str), f"{k}[{i}] is {type(item).__name__}"
                item.strip().lower()  # exactly what the mart does to it


def test_yaml_single_key_dicts_are_flattened_not_dropped():
    """`- budget_tier: mid` parses to a dict. Keeping only the value loses that
    it was a budget; the need generator reads these as prose."""
    from harness.mart_loop import mart_profile
    from harness.scenario import Persona

    prof = mart_profile(Persona(
        id="p", taste_identity={"practical": "x"},
        known_facts={"preferences": [{"budget_tier": "mid"}, "earthy tones"]}))
    assert "budget_tier mid" in prof["preferences"]
    assert "earthy tones" in prof["preferences"]


def test_shopping_gender_is_normalised():
    """A persona file writes "male"; the mart wants the shopping gender. Passing
    "male" through would sit unmatched in the need generator rather than fail."""
    from harness.mart_loop import mart_profile
    from harness.scenario import Persona

    def g(value):
        return mart_profile(Persona(id="p", taste_identity={"practical": "x"},
                                    known_facts={"identity": {"gender": value}}))["gender"]

    assert g("male") == "men"
    assert g("female") == "women"
    assert g("women") == "women"
    assert g("something odd") == "men"
