"""The per-turn item extractor and its three guards (board #18).

NO NETWORK. `extract_items` is exercised through `validate` and `merge` plus a
stubbed client — the model's own accuracy was measured separately
(`backend/probes/item_extraction_cost.py`) and is not something a unit test can
assert. What IS testable, and is what these cover: that a bad answer cannot hurt
anybody.

The three guards, and the failure each one exists to stop:
  1. SCHEMA    — a malformed answer must not empty a recap.
  2. GROUNDING — the model must not be able to invent a garment into his recap.
  3. FALLBACK  — an API failure must leave the deterministic path running, which is
                 not hypothetical after this branch watched credits run out.
"""

import asyncio

import pytest

from controller.item_extractor import (
    ACCEPTED,
    NOT_OWNED,
    OWNED,
    REJECTED,
    UNCONSIDERED,
    UNKNOWN,
    extract_items,
    extraction_snapshot,
    merge,
    validate,
)
from controller.item_state import SCOPE_DURABLE, SCOPE_OCCASION, ItemState, _phrase_key, render_recap


def _row(**kw):
    base = {"name": "navy blazer", "ownership": "owned", "stance": "accepted", "scope": "none", "referent": ""}
    base.update(kw)
    return base


class TestSchemaGuard:
    """Guard 1. A malformed answer is EMPTY, never a rejection of everything."""

    @pytest.mark.parametrize(
        "rows",
        [None, "not a list", {}, 42, [None, "x", 7], [{}], [{"name": ""}], [{"name": "   "}]],
    )
    def test_junk_yields_nothing_rather_than_raising(self, rows):
        assert validate(rows, turn=1, occasion=None) == []

    def test_an_unknown_enum_falls_back_to_the_safe_value(self):
        """A drifted enum must not become a rejection. `unconsidered` and `unknown`
        are the values that change nothing downstream."""
        out = validate([_row(stance="banana", ownership="banana")], turn=1, occasion=None)
        assert out[0].stance == UNCONSIDERED and out[0].ownership == UNKNOWN

    def test_scope_is_only_read_on_a_rejection(self):
        """A durable scope on an ACCEPTANCE is meaningless and would leak into the
        session-end sweep as a preference."""
        out = validate([_row(stance="accepted", scope="durable")], turn=1, occasion=None)
        assert out[0].rejection_scope is None

    @pytest.mark.parametrize(
        "scope,expected", [("occasion", SCOPE_OCCASION), ("durable", SCOPE_DURABLE), ("none", None)]
    )
    def test_a_rejection_carries_its_scope(self, scope, expected):
        out = validate([_row(stance="rejected", scope=scope)], turn=1, occasion=None)
        assert out[0].rejection_scope == expected


class TestGroundingGuard:
    """Guard 2, and the one with a falsification condition attached: if it drops a
    meaningful share of CORRECT extractions, the guard is wrong."""

    @pytest.mark.parametrize(
        "name",
        ["confidence", "your best self", "something sharp", "the vibe", "a look", "presence"],
    )
    def test_a_row_that_names_no_garment_is_dropped(self, name):
        out = validate([_row(name=name)], turn=1, occasion=None)
        assert out == []
        assert extraction_snapshot()["dropped_ungrounded"] >= 1

    @pytest.mark.parametrize(
        "name",
        [
            "black chelsea boots",
            "carpenter pants",
            "flannel",
            "navy crewneck",
            "a gold chain",
            "clean dark indigo denim jeans",
            "knit polo",
            # ADDED AFTER THE GUARD DROPPED IT. A live rejection run extracted
            # `jewellery` correctly from "no watch, no jewellery, i don't wear any of
            # that" and the guard ate it — one correct extraction lost out of twelve
            # rows. That is the falsification condition firing, and the fix is the
            # guard's vocabulary, not the model's.
            "jewellery",
            "jewelry",
        ],
    )
    def test_real_garments_survive(self, name):
        """THE FALSIFICATION SET. Every one of these is a garment a user has said or
        Eura has proposed in a live run on this branch. If the guard starts eating
        these, it is the guard that is wrong, not the model."""
        assert len(validate([_row(name=name)], turn=1, occasion=None)) == 1

    def test_the_drop_is_counted_and_named(self):
        """A silently discarded row is the same defect as a silently missed one."""
        validate([_row(name="confidence"), _row(name="navy blazer")], turn=1, occasion=None)
        snap = extraction_snapshot()
        assert snap["dropped_ungrounded"] == 1 and snap["kept"] == 1
        assert "confidence" in snap["dropped_names"]


class TestFallbackGuard:
    """Guard 3. `None` and `[]` are different and the distinction is the contract."""

    def test_an_api_failure_returns_none_so_the_caller_falls_back(self, monkeypatch):
        class _Boom:
            async def analyze_with_text_async(self, **kw):
                raise RuntimeError("credit balance is too low")

        monkeypatch.setattr("services.llm.openai_client.OpenAIClient", lambda *a, **k: _Boom())
        assert asyncio.run(extract_items("i've got a navy blazer", turn=1)) is None
        snap = extraction_snapshot()
        assert snap["fell_back"] is True and "credit balance" in (snap["error"] or "")

    def test_an_empty_message_is_an_answer_not_a_failure(self):
        assert asyncio.run(extract_items("", turn=1)) == []
        assert extraction_snapshot()["attempted"] is False


class TestConversationalGate:
    """Guard 4. The measured cost of this call is ~760ms, and on a chat-fast-path turn
    it is the WHOLE turn — 847ms of "hey" for an answer the model always gives as
    `{"items":[]}`. The gate skips those. The veto is what keeps it honest."""

    @pytest.fixture
    def never_called(self, monkeypatch):
        """Any model call inside the gate's scope is the bug this fixture catches."""
        calls = []

        class _Tripwire:
            async def analyze_with_text_async(self, **kw):
                calls.append(kw)
                return {"items": []}

        monkeypatch.setattr("services.llm.openai_client.OpenAIClient", lambda *a, **k: _Tripwire())
        return calls

    @pytest.mark.parametrize("utterance", ["hey", "hi there", "thanks", "thank you", "bye", "yeah", "ok", "sure"])
    def test_the_closed_conversational_set_never_reaches_the_model(self, utterance, never_called):
        assert asyncio.run(extract_items(utterance, turn=1)) == []
        assert never_called == [], f"{utterance!r} spent a model call"
        snap = extraction_snapshot()
        # `skipped` is what separates a gated turn from an empty one — both report
        # attempted=False, and a reader that cannot tell them apart is why it exists.
        assert snap["attempted"] is False and snap["skipped"] == "chat_type"

    @pytest.mark.parametrize(
        "utterance",
        [
            # THE REGRESSION SET. `classify_chat_type`'s greeting arm is a <=15-char
            # PREFIX match, so every one of these classifies as a greeting while naming
            # a garment. Without the `extract_item_phrases` veto the gate eats them and
            # the item is lost silently — the worst failure available in this module.
            "hey the tee",
            "hi my chelseas",
            "sup the boots",
            "hello the blazer",
        ],
    )
    def test_a_greeting_that_names_a_garment_is_vetoed_through_to_the_model(self, utterance, never_called):
        asyncio.run(extract_items(utterance, turn=1))
        assert len(never_called) == 1, f"{utterance!r} was gated and its garment was lost"
        assert extraction_snapshot()["skipped"] is None

    @pytest.mark.parametrize("utterance", ["yeah the tee", "ok cool the tee", "yes my chelseas", "yeah that works"])
    def test_utterances_outside_the_closed_set_are_untouched(self, utterance, never_called):
        """These read as conversational but `classify_chat_type` returns "unknown" for
        all of them — confirmations are EXACT-match. They were never in the gate's
        scope, and this pins that so a future widening has to break a test to happen."""
        asyncio.run(extract_items(utterance, turn=1))
        assert len(never_called) == 1
        assert extraction_snapshot()["skipped"] is None

    def test_a_missing_items_key_falls_back(self, monkeypatch):
        """A drifted schema must not read as "no garments". That failure mode is not
        theoretical: reading the wrong key returned zero items with no error on every
        utterance while this module was being built."""

        class _Wrong:
            async def analyze_with_text_async(self, **kw):
                return {"garments": [], "_finish_reason": "stop"}

        monkeypatch.setattr("services.llm.openai_client.OpenAIClient", lambda *a, **k: _Wrong())
        assert asyncio.run(extract_items("i've got a navy blazer", turn=1)) is None

    def test_a_well_formed_answer_is_used(self, monkeypatch):
        class _Ok:
            async def analyze_with_text_async(self, **kw):
                return {"items": [_row(name="black chelsea boots", stance="rejected", scope="occasion")]}

        monkeypatch.setattr("services.llm.openai_client.OpenAIClient", lambda *a, **k: _Ok())
        out = asyncio.run(extract_items("i've got black chelseas but not tonight", turn=1))
        assert len(out) == 1
        assert out[0].stance == REJECTED and out[0].ownership == OWNED
        assert out[0].rejection_scope == SCOPE_OCCASION
        assert extraction_snapshot()["fell_back"] is False


class TestMerge:
    """The session remembers every turn; the model sees one."""

    #: Derived, never hardcoded. T1 changed the key format from `colour:family` to
    #: `colour:subtype:family`; a literal "navy:blazer" here silently stopped
    #: matching what `merge` computes, so three merge tests failed for a fixture
    #: reason rather than a behaviour one. Deriving it means the fixture cannot rot
    #: the next time the key shape moves.
    KEY = _phrase_key("navy blazer")

    def _states(self, **kw):
        st = ItemState(name="navy blazer", key=self.KEY, **kw)
        return {st.key: st}

    def test_a_new_item_is_added(self):
        states = {}
        merge(states, validate([_row(name="grey tee")], turn=1, occasion=None), turn=1)
        assert [s.name for s in states.values()] == ["grey tee"]

    def test_an_extraction_never_downgrades_a_stance(self):
        """A turn that merely MENTIONS a piece he rejected three turns ago must not
        un-reject it. The model has no way to know that; the session does."""
        states = self._states(stance=REJECTED)
        merge(states, validate([_row(stance="unconsidered")], turn=5, occasion=None), turn=5)
        assert states[self.KEY].stance == REJECTED

    def test_a_real_stance_does_overwrite(self):
        """A later statement about the same garment is a CORRECTION — the whole point
        of the `correction` pack."""
        states = self._states(stance=REJECTED)
        merge(states, validate([_row(stance="accepted")], turn=5, occasion=None), turn=5)
        assert states[self.KEY].stance == ACCEPTED

    def test_unknown_ownership_never_erases_a_known_one(self):
        states = self._states(ownership=OWNED)
        merge(states, validate([_row(ownership="unknown")], turn=5, occasion=None), turn=5)
        assert states[self.KEY].ownership == OWNED

    def test_not_owned_does_overwrite_owned(self):
        """ "I got rid of it" is a correction and has to land."""
        states = self._states(ownership=OWNED)
        merge(states, validate([_row(ownership="not_owned")], turn=5, occasion=None), turn=5)
        assert states[self.KEY].ownership == NOT_OWNED

    def test_the_longer_name_wins(self):
        states = self._states()
        merge(states, validate([_row(name="navy wool blazer")], turn=2, occasion=None), turn=2)
        assert len(states) == 1
        assert next(iter(states.values())).name == "navy wool blazer"

    def test_gaining_a_subtype_repuns_the_key_and_does_not_duplicate(self):
        """T1. "navy blazer" then "navy wool blazer" is ONE garment gaining detail.

        The row must also be RE-KEYED to the specific key, because that is what stops
        a later "navy linen blazer" from folding into it as well — the same-colour
        different-subtype conflation is silent, so the key has to carry the subtype
        forward the moment it is known."""
        states = self._states()
        merge(states, validate([_row(name="navy wool blazer")], turn=2, occasion=None), turn=2)
        assert list(states) == [_phrase_key("navy wool blazer")]

        merge(states, validate([_row(name="navy linen blazer")], turn=3, occasion=None), turn=3)
        assert sorted(states) == sorted([_phrase_key("navy wool blazer"), _phrase_key("navy linen blazer")])
        assert sorted(s.name for s in states.values()) == ["navy linen blazer", "navy wool blazer"]

    def test_the_recap_reads_off_merged_state_unchanged(self):
        """Everything downstream of extraction is still the deterministic code."""
        states = {}
        merge(
            states,
            validate([_row(name="navy blazer"), _row(name="grey tee")], turn=1, occasion=None),
            turn=1,
        )
        line = render_recap(states)
        assert "navy blazer" in line and "grey tee" in line


# ---------------------------------------------------------------------------
# X6 — EXTRACTION GUARD REPORTING SPLIT (2026-08-24 round)
# ---------------------------------------------------------------------------


class TestDropReportingSplit:
    """Correct drops and incorrect drops are never one number.

    The 2026-08-24 report stated "all 7 drops were correct rejections of non-garment
    strings" while the same report listed `derbies` and `button-up` among them. Both
    are garments. The aggregate scored a guard that was eating real user-named items
    as clean.
    """

    def test_a_colour_is_a_correct_drop(self):
        """`dark blue`, from "they're dark blue", is a colour and not a garment."""
        from controller.item_extractor import LAST_EXTRACTION, validate

        validate([{"name": "dark blue"}], turn=1, occasion=None)
        assert LAST_EXTRACTION["dropped_descriptor"] == ["dark blue"]
        assert LAST_EXTRACTION["dropped_unknown_noun"] == []

    def test_an_unknown_noun_is_flagged_as_suspect_not_as_correct(self):
        from controller.item_extractor import LAST_EXTRACTION, validate

        validate([{"name": "flurb"}], turn=1, occasion=None)
        assert LAST_EXTRACTION["dropped_unknown_noun"] == ["flurb"]
        assert LAST_EXTRACTION["dropped_descriptor"] == []

    @pytest.mark.parametrize("name", ["derbies", "button-up"])
    def test_the_two_reported_incorrect_drops_are_no_longer_dropped(self, name):
        from controller.item_extractor import LAST_EXTRACTION, validate

        out = validate([{"name": name}], turn=1, occasion=None)
        assert [o.name for o in out] == [name]
        assert LAST_EXTRACTION["dropped_ungrounded"] == 0

    def test_schema_drops_are_counted_rather_than_silent(self):
        """A model returning blank-named rows used to report `kept 0, dropped 0` —
        indistinguishable from a turn that named no garment."""
        from controller.item_extractor import LAST_EXTRACTION, validate

        validate([None, {"name": ""}, {"name": "   "}], turn=1, occasion=None)
        assert LAST_EXTRACTION["dropped_malformed"] == 3

    def test_a_wholly_unparseable_answer_is_counted(self):
        from controller.item_extractor import LAST_EXTRACTION, validate

        validate("not a list", turn=1, occasion=None)
        assert LAST_EXTRACTION["dropped_malformed"] == 1


class TestEllipsisResolution:
    """R2 defect 1, which is CD's finding 6 and is not what it was billed as.

    The model reads the utterance CORRECTLY — six of six on the live call, all three
    predicates, including `owned / rejected / occasion` on the garment he elided. It
    just writes the name the way the user said it, `light blue one`, and `_grounded`
    then drops a fully correct row because `one` is not a garment noun.

    So the defect is a GUARD EATING A CORRECT ROW, not an axis-collapse, and the
    consequence CD predicted holds either way: next session she believes he owns a
    white oxford he told her he does not.
    """

    def test_CDs_utterance_lands_both_predicates(self):
        """The round's own thesis case. Before the fix this kept ONE row and the
        light blue oxford was never created."""
        from controller.item_extractor import validate
        from controller.item_state import NOT_OWNED, OWNED, REJECTED, SCOPE_OCCASION, UNCONSIDERED

        out = validate(
            [
                _row(name="white oxford", ownership="not_owned", stance="unconsidered"),
                _row(name="light blue one", ownership="owned", stance="rejected", scope="occasion"),
            ],
            turn=3,
            occasion="date night at a cocktail bar",
            utterance="i don't own a white oxford - i have a light blue one, but i'd rather not wear that",
        )

        assert len(out) == 2
        white, blue = out
        assert white.name == "white oxford"
        assert (white.ownership, white.stance) == (NOT_OWNED, UNCONSIDERED)
        assert blue.name == "light blue oxford"
        assert (blue.ownership, blue.stance) == (OWNED, REJECTED)
        assert blue.rejection_scope == SCOPE_OCCASION

    def test_the_two_oxfords_are_two_rows(self):
        """Depends on the colour-key fix as well: an unresolved ellipsis that resolved
        into a COLLIDING key would have traded one silent loss for another."""
        from controller.item_extractor import validate

        out = validate(
            [
                _row(name="white oxford", ownership="not_owned"),
                _row(name="light blue one", ownership="owned", stance="rejected"),
            ],
            turn=3,
            occasion=None,
        )
        assert len({o.key for o in out}) == 2

    def test_a_rescue_is_reported_like_every_other_guard_action(self):
        """X6. A guard that silently REWRITES a name is as hard to audit as one that
        silently discards it — and this one writes a garment the user never said."""
        from controller.item_extractor import LAST_EXTRACTION, validate

        validate(
            [_row(name="white oxford"), _row(name="light blue one", ownership="owned")],
            turn=1,
            occasion=None,
        )
        assert LAST_EXTRACTION["resolved_ellipsis"] == ["light blue one -> light blue oxford"]
        assert LAST_EXTRACTION["dropped_ungrounded"] == 0

    def test_the_plural_resolves_too(self):
        """`brown ones` came back unresolved on two of six live calls for a DIFFERENT
        utterance, so the class is wider than the three-clause shape CD found it in."""
        from controller.item_extractor import validate

        out = validate(
            [_row(name="black chelsea boots", ownership="owned"), _row(name="brown ones", stance="accepted")],
            turn=1,
            occasion=None,
        )
        assert [o.name for o in out] == ["black chelsea boots", "brown chelsea boots"]

    @pytest.mark.parametrize(
        "name",
        [
            "the other one",  # no contrast to carry
            "one",  # nothing at all
            "a slimmer pair",  # `slimmer` is not a modifier this vocabulary knows
            "the good one",  # same, and a value judgement rather than a garment
        ],
    )
    def test_it_refuses_to_guess(self, name):
        """INVENTING A GARMENT IS WORSE THAN DROPPING ONE. Each of these still drops,
        and each is still counted."""
        from controller.item_extractor import LAST_EXTRACTION, validate

        out = validate([_row(name="white oxford"), _row(name=name)], turn=1, occasion=None)
        assert [o.name for o in out] == ["white oxford"]
        assert LAST_EXTRACTION["resolved_ellipsis"] == []
        assert name in LAST_EXTRACTION["dropped_names"]

    def test_an_ellipsis_with_no_referent_is_not_resolved(self):
        """`one` resolves against the nearest preceding garment IN THIS UTTERANCE.
        With nothing before it there is no referent, and session state is not one — the
        extractor sees a single turn and must not reach past it."""
        from controller.item_extractor import LAST_EXTRACTION, validate

        out = validate([_row(name="light blue one", ownership="owned")], turn=1, occasion=None)
        assert out == []
        assert LAST_EXTRACTION["dropped_names"] == ["light blue one"]
