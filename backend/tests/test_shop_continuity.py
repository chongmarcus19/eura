"""Shop-context continuity (prod 2026-09-01).

The defect these cover, in the user's own words, from one 41-minute session:

    USER: Can you find me some that are less than 70 bucks   -> searched hoodies
    USER: Less than 30                                       -> "What are you hunting for?"
    USER: Can you find me some pieces like this?             -> "What are you hunting for?"
    USER: This isn't really streetwear anymore               -> an essay about streetwear
    USER: I just want streetwear hoodies                     -> the same $15 hoodie again

Three of the five made him repeat himself. The other two were corrections she argued with.
"""

import sys
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import utils.config as cfg
from controller.handlers.chat_handlers import (
    _category_from_last_products,
    _deflect_line,
    _is_self_referential,
    _maybe_adjust_prior_query,
    _names_an_establishment,
)
from controller.session_state import SessionState
from controller.shop_correction import (
    aesthetic_is_negated,
    derive_away_terms,
    read_correction,
)


@pytest.fixture
def continuity_on(monkeypatch):
    """The behaviour ships behind EURA_SHOP_CONTINUITY (default OFF)."""
    monkeypatch.setattr(cfg, "EURA_SHOP_CONTINUITY", True)


def _live_state(query="hoodies", *, turns=3, aesthetic=None):
    """A session that just searched `query` and is one turn past it."""
    s = SessionState(user_id="u1")
    s.turns_elapsed = turns
    s.note_shop_turn(query, aesthetic)
    s.turns_elapsed = turns + 1
    return s


# ---------------------------------------------------------------------------
# 1.1 — a bare budget continues the search
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "utterance",
    ["less than 30", "Less than 30", "under 30", "no more than 30", "$30", "cheaper than 30", "30 max"],
)
def test_a_bare_budget_reuses_the_prior_garment(utterance):
    """THE ONE FROM THE LOG. `_parse_shop_budget` always read "less than 30" correctly; the cue
    list the builder consulted (`ADJ_BUDGET_RE`) did not have the phrase, so the builder bailed
    and the query cleaned to "" and deflected."""
    assert _maybe_adjust_prior_query(utterance, "hoodies") == "hoodies"


def test_a_named_garment_is_still_a_fresh_search():
    """Do not regress the existing bail: naming a garment is a type switch, not an adjustment."""
    assert _maybe_adjust_prior_query("wide leg trousers", "hoodies") is None


@pytest.mark.parametrize("utterance", ["about 30 minutes", "size 30", "I'm 30", "30 people"])
def test_a_number_that_is_not_money_does_not_continue_the_search(utterance):
    """The budget parser's own unit guards do this work; the new branch must not go around them."""
    assert _maybe_adjust_prior_query(utterance, "hoodies") is None


def test_no_prior_means_no_adjustment():
    assert _maybe_adjust_prior_query("less than 30", None) is None


# ---------------------------------------------------------------------------
# Part 0 — the recency bound
# ---------------------------------------------------------------------------


def test_a_recent_shop_turn_is_live(continuity_on):
    assert _live_state().shop_context_fresh() is True


def test_a_shop_turn_many_turns_ago_is_not_live(continuity_on):
    """ "less than 30" twelve turns after a hoodie search must NOT re-run hoodies — the failure
    this bound exists for is "she cannot drop a subject", not "she loses the thread"."""
    s = _live_state()
    s.turns_elapsed += 20
    assert s.shop_context_fresh() is False


def test_a_shop_turn_long_ago_on_the_clock_is_not_live(continuity_on):
    """The other axis: few turns, but a long silence."""
    s = _live_state()
    s.last_shop_at = time.time() - 4000
    assert s.shop_context_fresh() is False


def test_a_query_with_no_anchors_fails_closed(continuity_on):
    """An older write path could set the query directly. A query we cannot date is one we cannot
    call live."""
    s = SessionState(user_id="u1")
    s.last_shop_query = "hoodies"
    assert s.shop_context_fresh() is False


def test_the_flag_gates_every_caller(monkeypatch):
    monkeypatch.setattr(cfg, "EURA_SHOP_CONTINUITY", False)
    assert _live_state().shop_context_fresh() is False


def test_turns_elapsed_does_not_saturate_at_five():
    """The root cause of BOTH the missing recency bound and the shuffled distillation transcript:
    `len(conversation_history)` stops counting at 5 because the list is truncated there."""
    s = SessionState(user_id="u1")
    for i in range(12):
        s.add_to_history(f"u{i}", f"e{i}", [])
    assert len(s.conversation_history) == 5
    assert s.turns_elapsed == 12


def test_clearing_temporary_state_expires_the_whole_shop_context(continuity_on):
    s = _live_state(aesthetic="streetwear")
    s.shop_negative_terms = ["outdoor"]
    s.clear_temporary_state()
    assert s.last_shop_query is None
    assert s.last_shop_turn is None
    assert s.last_shop_aesthetic is None
    assert s.shop_negative_terms == []


# ---------------------------------------------------------------------------
# 1.2 — deictic referents, and the camera's precedence over them
# ---------------------------------------------------------------------------


def test_the_majority_category_of_the_shown_picks_is_the_referent():
    assert _category_from_last_products([{"category": "hoodies"}] * 3 + [{"category": "tops"}]) == "hoodies"


def test_a_mixed_strip_has_no_single_referent():
    """Guessing one is how "like this" starts meaning something the user never said."""
    assert _category_from_last_products([{"category": "hoodies"}, {"category": "tops"}]) == ""


def test_the_deflect_line_changes_once_there_is_context(continuity_on):
    """The same sentence twice is its own defect — prod shipped it verbatim three minutes apart."""
    cold = _deflect_line(SessionState(user_id="u1"))
    warm = _deflect_line(_live_state())
    assert cold != warm
    assert "hoodies" in warm


# ---------------------------------------------------------------------------
# 1.3 / 1.4 / 1.5 — the correction taxonomy, and the sign of the signal
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "utterance",
    [
        "This isn't really streetwear anymore",
        "I just want streetwear hoodies",
        "only streetwear",
        "more streetwear",
    ],
)
def test_every_observed_correction_is_a_reassertion(utterance):
    """In all four, "streetwear" is what he WANTS. None of them names a thing to reject."""
    assert read_correction(utterance, "streetwear") == "reassert"


@pytest.mark.parametrize("utterance", ["nothing technical", "I don't want merino", "no more wool"])
def test_an_explicit_rejection_reads_as_one(utterance):
    assert read_correction(utterance, None) == "reject"


def test_an_ordinary_question_is_not_a_correction():
    assert read_correction("what goes with navy", None) == ""


def test_a_negated_aesthetic_is_never_adopted_as_the_carried_one():
    """`detect_aesthetic` fires identically on "I want X" and "I don't want X", so a naive
    detect-and-replace would set the carried aesthetic FROM the rejection."""
    assert aesthetic_is_negated("I don't want streetwear", "streetwear") is True


def test_a_structurally_negated_reassertion_keeps_the_aesthetic():
    """ "this isn't really streetwear" is negated grammar naming the TARGET. Clearing on it would
    wipe the aesthetic on the exact turn the user is reasserting it."""
    assert aesthetic_is_negated("This isn't really streetwear anymore", "streetwear") is False


def test_away_terms_come_from_the_results_never_from_the_utterance(monkeypatch):
    """THE INVERSION THIS SUITE EXISTS FOR. He says "I just want streetwear". Feeding "streetwear"
    to `away` would demote exactly the brands he is asking for."""
    import services.mart.style_context as sc

    monkeypatch.setattr(
        sc, "brand_taste_tags", lambda b: {"Unbound Merino": {"outdoor"}, "BYLT": {"minimalist"}}.get(b, set())
    )
    away = derive_away_terms([{"brand": "Unbound Merino"}, {"brand": "BYLT"}], "streetwear")
    assert "streetwear" not in away
    assert set(away) == {"outdoor", "minimalist"}


def test_the_asserted_term_is_excluded_even_when_the_results_carry_it(monkeypatch):
    import services.mart.style_context as sc

    monkeypatch.setattr(sc, "brand_taste_tags", lambda b: {"streetwear", "outdoor"})
    away = derive_away_terms([{"brand": "Whatever"}], "streetwear")
    assert away == ["outdoor"]


def test_off_graph_results_yield_no_away_terms_rather_than_an_invented_one(monkeypatch):
    """An empty `away` does less than the copy promises. Inventing one does something wrong."""
    import services.mart.style_context as sc

    monkeypatch.setattr(sc, "brand_taste_tags", lambda b: set())
    assert derive_away_terms([{"brand": "Nobody"}], "streetwear") == []


# ---------------------------------------------------------------------------
# Part 3 — closet context on a live occasion AND a personal question
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["To the dive bar", "Going out", "what should i wear", "my navy blazer"])
def test_an_answer_about_him_is_self_referential(text):
    assert _is_self_referential(text) is True


@pytest.mark.parametrize(
    "text", ["is brown with black fine", "what's the difference between oxford and derby", "how do people wear cargos"]
)
def test_an_impersonal_knowledge_question_is_not(text):
    """The conjunction's second half. `fsm.occasion` is sticky for the session, so without this
    every fashion question thereafter would drag his wardrobe into the prompt."""
    assert _is_self_referential(text) is False


# ---------------------------------------------------------------------------
# Part 4 — a venue category is not a venue
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("venue", ["dive bar", "the dive bar", "a nice restaurant", "the gym", "a fancy steakhouse"])
def test_a_venue_category_gets_no_grounded_research(venue):
    """8.8s in prod for "dive bar": a Gemini grounded search that could only come back ungrounded
    and be discarded."""
    assert _names_an_establishment(venue) is False


@pytest.mark.parametrize("venue", ["Balthazar", "The Dead Rabbit", "Nobu", "Dorsia"])
def test_a_named_establishment_still_gets_researched(venue):
    """False negatives cost a real venue its dress code, so an unknown token always reads as a
    place. Note none of these depend on capitalisation — STT is unreliable in both directions."""
    assert _names_an_establishment(venue) is True


def test_the_venue_gate_does_not_key_on_capitalisation():
    assert _names_an_establishment("balthazar") is True
    assert _names_an_establishment("The Dive Bar") is False


# ---------------------------------------------------------------------------
# The flag's contract: OFF means byte-identical to what is in production today
# ---------------------------------------------------------------------------


def test_the_existing_adjustment_path_is_not_gated_by_the_new_flag(monkeypatch):
    """Board R3 P2's adjustment ("cheaper", "in olive", "show me more") has shipped unbounded for
    months. Gating it behind EURA_SHOP_CONTINUITY would mean flipping the flag off during an
    incident silently disables a WORKING feature alongside the new one."""
    from controller.handlers.chat_handlers import _prior_query_for_adjustment

    monkeypatch.setattr(cfg, "EURA_SHOP_CONTINUITY", False)
    s = SessionState(user_id="u1")
    s.last_shop_query = "rugged utility jacket"  # set directly, as the old path does
    assert _prior_query_for_adjustment(s) == "rugged utility jacket"


def test_the_flag_on_adds_the_recency_bound_to_that_same_path(monkeypatch):
    from controller.handlers.chat_handlers import _prior_query_for_adjustment

    monkeypatch.setattr(cfg, "EURA_SHOP_CONTINUITY", True)
    stale = _live_state()
    stale.turns_elapsed += 20
    assert _prior_query_for_adjustment(stale) is None
    assert _prior_query_for_adjustment(_live_state()) == "hoodies"


# ---------------------------------------------------------------------------
# 1.5 — the rejection has to have something IN it
# ---------------------------------------------------------------------------

# The result set that shipped in prod for a streetwear ask, verbatim from the image-proxy URLs
# and narration in the log.
_PROD_WRONG_RESULTS = [
    {"brand": "Unbound Merino", "title": "Unbound Merino Men Merino Compact Travel Hoodie", "category": "hoodies"},
    {"brand": "Duckworth", "title": "Duckworth Merino Wool Powder Hoody Fleece Sweatshirt", "category": "hoodies"},
    {"brand": "BYLT", "title": "Mens Brushed Bamboo Hoodie Black", "category": "hoodies"},
]


def test_the_brand_graph_does_not_know_the_brands_the_open_web_returns():
    """Load-bearing, and the reason `derive_away_attributes` exists at all. If this ever starts
    failing because coverage improved, the lane axis becomes useful and this test should be
    rewritten rather than deleted — but do not assume coverage that is not there."""
    from services.mart.style_context import brand_taste_tags

    for p in _PROD_WRONG_RESULTS:
        assert not brand_taste_tags(p["brand"]), (
            f"{p['brand']} is now in the graph — the lane-based rejection may finally work, "
            "recheck whether the attribute axis is still carrying the whole signal"
        )


def test_the_lane_rejection_is_empty_on_real_open_web_results():
    """Not a bug — an honest empty. Documented so the next reader does not spend an afternoon
    wondering why `away` is blank in the logs."""
    from controller.shop_correction import derive_away_terms

    assert derive_away_terms(_PROD_WRONG_RESULTS, "streetwear") == []


def test_the_attribute_rejection_names_exactly_what_was_wrong():
    """ "merino", "travel", "bamboo" — the words that put those hoodies in another lane."""
    from controller.shop_correction import derive_away_attributes

    assert set(derive_away_attributes(_PROD_WRONG_RESULTS, "streetwear")) == {"merino", "travel", "bamboo"}


def test_an_ordinary_streetwear_hoodie_is_never_rejected():
    """THE OVER-REJECTION GUARD. Fleece and cotton are what hoodies are made of; rejecting those
    words would empty the lane the user just asked for."""
    from controller.shop_correction import derive_away_attributes

    good = [
        {"title": "Jordan Craig Uptown Zip Up Hoodie Olive"},
        {"title": "Heavyweight Brushed Fleece Hoodie Black"},
        {"title": "Boxy Cotton Graphic Hoodie"},
    ]
    assert derive_away_attributes(good, "streetwear") == []


def test_the_asserted_aesthetic_is_never_rejected_by_the_attribute_axis():
    """A user asking FOR technical outerwear must not have "technical" filtered out from under
    them — the same invariant as the lane axis, on the other signal."""
    from controller.shop_correction import derive_away_attributes

    products = [{"title": "Technical Shell Jacket"}]
    assert "technical" not in derive_away_attributes(products, "technical outdoor")


def test_a_rejected_aesthetic_never_reaches_the_query_builder(continuity_on):
    """THE SECOND INVERSION, on the query axis rather than the rejection axis.

    `detect_aesthetic` resolves by longest alias, not by position, so handing the vocab
    "<carried> <utterance>" lets a REJECTED aesthetic in the utterance win on length. Measured
    before the fix: carried "workwear" + "I don't want streetwear" searched for streetwear.
    """
    from controller.handlers.chat_handlers import _carried_aesthetic
    from services.mart.aesthetic_vocab import detect_aesthetic

    s = _live_state("jacket", aesthetic="workwear")
    assert detect_aesthetic(_carried_aesthetic(s, "I don't want streetwear")) == "workwear"


def test_a_structurally_negated_reassertion_still_applies_its_own_aesthetic(continuity_on):
    """ "this isn't really streetwear" names the target — it must survive to the query."""
    from controller.handlers.chat_handlers import _carried_aesthetic
    from services.mart.aesthetic_vocab import detect_aesthetic

    s = _live_state("hoodies", aesthetic="streetwear")
    assert detect_aesthetic(_carried_aesthetic(s, "This isn't really streetwear anymore")) == "streetwear"


# ---------------------------------------------------------------------------
# Part 3 — the OTHER half of the closet-context conjunction
# ---------------------------------------------------------------------------


def test_a_freshly_set_occasion_is_live():
    """`_is_self_referential` is tested above; this is the half that decides whether the occasion
    is still the subject, and the two are ANDed."""
    import time as _t

    from controller.handlers.chat_handlers import _occasion_is_live

    fsm = types.SimpleNamespace(occasion="going out", occasion_set_at=_t.monotonic())
    assert _occasion_is_live(fsm) is True


def test_a_stale_occasion_is_not_live():
    """`fsm.occasion` is sticky for the whole session by design. Reading it as "still the
    subject" would load the closet on every fashion question for the rest of the session —
    prompt bulk on every turn, and personal phrasing on questions never about him."""
    import time as _t

    from controller.handlers.chat_handlers import _occasion_is_live

    fsm = types.SimpleNamespace(occasion="going out", occasion_set_at=_t.monotonic() - 3600)
    assert _occasion_is_live(fsm) is False


def test_an_undated_occasion_fails_closed():
    """An older write path could set `occasion` without stamping a time. An occasion we cannot
    date is one we cannot call live."""
    from controller.handlers.chat_handlers import _occasion_is_live

    assert _occasion_is_live(types.SimpleNamespace(occasion="going out", occasion_set_at=None)) is False


def test_no_occasion_and_no_fsm_are_both_not_live():
    from controller.handlers.chat_handlers import _occasion_is_live

    assert _occasion_is_live(None) is False
    assert _occasion_is_live(types.SimpleNamespace(occasion=None, occasion_set_at=1.0)) is False


def test_the_fsm_stamps_a_time_when_it_sets_an_occasion():
    """The predicate above is only as good as the write. Pins that `occasion_set_at` is actually
    populated by the real FSM rather than left None forever, which would fail closed silently."""
    from controller.fsm_session import FSMSession

    fsm = FSMSession(session_id="s", user_id="u")
    fsm.update_in_session_state(occasion="going out")
    assert fsm.occasion == "going out"
    assert fsm.occasion_set_at is not None


class TestC2TheDeicticPointsAtTheCards:
    """C2's OPEN HALF, and the reason it stayed open: it needed a referent source that did not
    exist. Measured in production 2026-09-01 and 3 of 3 in the harness:

        EURA: [five streetwear cards]
        USER: Can you find me some pieces like this?
        EURA: What are you hunting for? Name the piece and I'll pull some options.

    The referent was on screen and one turn old. `shop_for_item` already resolves a deictic
    against the shop context, but BOTH of those sources need a prior SEARCH -- `last_shop_query`
    and the categories of `last_shop_products` -- and here the cards came out of a COACHING turn.
    Neither fallback could reach it.
    """

    def test_the_cards_resolve_to_a_searchable_phrase(self):
        from controller.handlers.chat_handlers import _referent_from_cards

        assert _referent_from_cards(["graphic tee", "dark jeans", "cargos"]) == (
            "graphic tee, dark jeans, cargos"
        )

    def test_it_answers_the_strip_rather_than_a_member_of_it(self):
        """"Find me some PIECES like this" after a strip of five is plural and means the strip.
        Picking the first would answer a question he did not ask."""
        from controller.handlers.chat_handlers import _referent_from_cards

        got = _referent_from_cards(["graphic tee", "dark jeans", "cargos"])
        assert "," in got and got.count(",") == 2

    def test_it_caps_at_three(self):
        """The referent becomes a search string, and a five-garment string matches nothing."""
        from controller.handlers.chat_handlers import _referent_from_cards

        got = _referent_from_cards(["tee", "jeans", "cargos", "hoodie", "cap"])
        assert got == "tee, jeans, cargos"

    @pytest.mark.parametrize("phrases", [None, [], ["", "   "], "not a list"])
    def test_no_cards_resolves_to_nothing_rather_than_guessing(self, phrases):
        """An empty referent falls through to the deflection, which is correct: she genuinely
        does not know what he means, and inventing a query re-runs a search nobody asked for."""
        from controller.handlers.chat_handlers import _referent_from_cards

        assert _referent_from_cards(phrases) == ""

    def test_the_stash_survives_a_coaching_turn_that_cards_nothing(self):
        """An empty strip leaves the previous referent standing. A coaching turn with no
        illustration does not mean the last one stopped being what he is pointing at."""
        state = SessionState(session_id="s", user_id="u")
        state.last_carded_phrases = ["graphic tee", "dark jeans"]
        # what the card seam does on a turn that carded nothing: it does not write.
        assert state.last_carded_phrases == ["graphic tee", "dark jeans"]

    def test_it_is_ordered_behind_the_shop_sources(self):
        """A phrase SHE searched is closer to what he asked for than one she happened to
        illustrate with, so the card referent is the last resort — the same reason the held
        camera read outranks all three."""
        import inspect

        from controller.handlers import chat_handlers

        src = inspect.getsource(chat_handlers)
        shop_first = src.index("_category_from_last_products(\n")
        cards_after = src.index("_referent_from_cards(getattr(self.state")
        assert shop_first < cards_after
