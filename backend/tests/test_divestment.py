"""Durable divestment — approved by Marcus, board #9, with three amendments.

The session fix flips a divested item to `not_owned` for the rest of the
conversation and nothing else. The next session starts from the closet and the
trousers come back.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.item_state import NOT_OWNED, OWNED, ItemState, _phrase_key
from services.memory.divestment import (
    REACQUIRED_CONFIDENCE,
    _load_rows,
    divestments_to_archive,
    reacquisitions,
)


def _index(cursor):
    """The row index `_rows_matching` now takes. The SELECT was hoisted out of the
    per-garment loop (it does not depend on the garment), so the matcher works on an
    already-loaded index rather than issuing its own query."""
    return _load_rows(cursor, "u", "ACTIVE")


def _row(name, ownership, raised_by="user"):
    return ItemState(name=name, key=_phrase_key(name), ownership=ownership, raised_by=raised_by)


def _states(*rows):
    return {r.key: r for r in rows}


class TestArchiveSelection:
    def test_a_divested_item_is_archived(self):
        states = _states(_row("grey wool trousers", NOT_OWNED))
        assert divestments_to_archive(states) == ["grey wool trousers"]

    def test_an_owned_item_is_left_alone(self):
        states = _states(_row("grey wool trousers", OWNED))
        assert divestments_to_archive(states) == []

    def test_a_garment_she_proposed_is_not_archived(self):
        """He never owned it, so there is no durable row to remove. "I don't own
        derbies" is an absence, not a divestment."""
        states = _states(_row("brown derbies", NOT_OWNED, raised_by="eura"))
        assert divestments_to_archive(states) == []


class TestUnambiguityGate:
    """MARCUS AMENDMENT 1, and it REPLACES the spec's confidence threshold.

    The bar is not how sure we are that he said it — it is whether the reference
    resolves to ONE garment. "If he owns two blazers and says he gave away a blazer,
    do not guess which one."
    """

    def test_a_same_family_sibling_blocks_the_archive(self):
        states = _states(
            _row("navy wool blazer", NOT_OWNED),
            _row("grey blazer", OWNED),
        )
        assert divestments_to_archive(states) == []

    def test_a_different_family_does_not_block_it(self):
        states = _states(
            _row("grey wool trousers", NOT_OWNED),
            _row("navy wool blazer", OWNED),
        )
        assert divestments_to_archive(states) == ["grey wool trousers"]

    def test_there_is_no_confidence_bar(self):
        """Marcus dropped it. A wrong remove is silent but low-cost and reversal is
        the real safety net; a wrong keep is self-correcting in one turn."""
        row = _row("grey wool trousers", NOT_OWNED)
        row.confidence = 0.1
        assert divestments_to_archive({row.key: row}) == ["grey wool trousers"]


class TestReversal:
    """MARCUS AMENDMENT 2. Mandatory, and restored at REDUCED confidence because one
    of the two claims was wrong and we do not know which."""

    def test_an_explicit_ownership_statement_restores(self):
        states = _states(_row("grey wool trousers", OWNED, raised_by="user"))
        assert reacquisitions(states) == ["grey wool trousers"]

    def test_SILENCE_IS_NOT_REACQUISITION(self):
        """THE LOAD-BEARING HALF. Eura proposing the item and the user not objecting
        does not count. Without this clause every archived garment she happened to
        mention would quietly restore itself and the feature would do nothing."""
        states = _states(_row("grey wool trousers", OWNED, raised_by="eura"))
        assert reacquisitions(states) == []

    def test_the_closet_seed_alone_does_not_restore(self):
        """A seeded row is the closet asserting itself, not him saying he has it —
        and an ARCHIVED row is not loaded into the seed anyway."""
        states = _states(_row("grey wool trousers", OWNED, raised_by="closet"))
        assert reacquisitions(states) == []

    def test_it_comes_back_reduced(self):
        assert 0.0 < REACQUIRED_CONFIDENCE < 0.85


class TestOneSourceOfTruth:
    def test_closet_items_has_no_status_column(self):
        """CD's open question, answered against the real schema rather than from
        memory. `lifecycle_state` is the only ownership field; CLAUDE.md's "status
        active/no_longer_owned" is the ratified DESIGN vocabulary, not a column.
        Shipping two ownership fields in a round about ownership truth would be its
        own defect."""
        schema = (Path(__file__).parent.parent / "services/storage/schema.sql").read_text()
        block = schema.split("CREATE TABLE IF NOT EXISTS closet_items")[1].split(");")[0]
        assert "lifecycle_state" in block
        assert "status" not in block

    def test_it_writes_the_state_the_loader_filters_on(self):
        """`session_memory` loads `lifecycle_state='ACTIVE'`, so ARCHIVED is what
        makes an item stop coming back. If these two ever disagree the feature is
        silently a no-op."""
        import inspect

        from services.memory import session_memory

        assert "lifecycle_state" in inspect.getsource(session_memory)
        assert "ACTIVE" in inspect.getsource(session_memory)


class TestNeverBreaksSessionEnd:
    @pytest.mark.parametrize("bad", [None, {}, {"k": None}, {"k": "not a row"}, 3])
    def test_it_never_raises(self, bad):
        assert isinstance(divestments_to_archive(bad), list)
        assert isinstance(reacquisitions(bad), list)


class TestDivestmentCueFromCDsProbe:
    """CD's divestment probe. The near-miss he asked me to worry about was clean;
    two other things were not."""

    @pytest.mark.parametrize(
        "text",
        [
            # FINDING 1. Verbatim from the probe. Definitive, past tense, with a
            # recipient and a date — the clearest divestment phrasing in the session.
            "actually scratch that, i donated the chore coat to goodwill two weeks ago",
            "i took it to the thrift store",
            "i dropped them off at the shelter",
            "i gave it to my brother",
            "i sold it on grailed",
            "i listed it on poshmark",
        ],
    )
    def test_a_divestment_with_a_destination_fires(self, text):
        from controller.item_state import is_divestment

        assert is_divestment(text), text

    @pytest.mark.parametrize(
        "text",
        [
            # THE NEAR MISS. CD's probe turn 1 passed, but only by luck — the regex
            # matched and nothing checked for "nearly". "i nearly donated it" DID
            # fire before this guard. The original false-positive set tested
            # unrelated idioms and never tested a near-miss of the real thing.
            #
            # This matters more now than it would have: durable archiving is wired to
            # this cue, so a false positive is no longer confined to one session.
            "i nearly gave that chore coat away last month but i kept it",
            "i nearly donated it",
            "i almost sold the loafers",
            "i was going to donate it",
            "i thought about getting rid of it",
            "i considered giving it away",
            "i meant to drop it at goodwill",
        ],
    )
    def test_a_near_miss_is_not_a_divestment(self, text):
        from controller.item_state import is_divestment

        assert not is_divestment(text), text

    def test_the_near_miss_check_is_clause_scoped(self):
        """ "i donated the coat. i nearly kept it" is still a divestment — a "nearly"
        in a LATER clause must not rescue the garment."""
        from controller.item_state import is_divestment

        assert is_divestment("i donated the coat. i nearly kept it")


class TestDivestmentReadsTheUtterance:
    """FINDING 1's actual mechanism, and it was my own guard.

    `row.evidence` carries the model's `referent` field — "what a pronoun resolved
    to" — which is EMPTY when the garment is named directly. So "i donated the chore
    coat to goodwill" reached `merge` with nothing to match, and the T1 provenance
    guard (which also reads `evidence`) then BLOCKED the model's own `not_owned`.
    The protection I added for the seeded closet is what stopped a legitimate
    divestment landing.
    """

    def test_the_utterance_divests_a_closet_seeded_row(self):
        from controller.item_extractor import merge, validate
        from controller.item_state import NOT_OWNED, OWNED, ItemState, _phrase_key

        key = _phrase_key("denim chore coat")
        states = {key: ItemState(name="denim chore coat", key=key, ownership=OWNED, raised_by="closet", confidence=0.9)}
        rows = validate(
            [{"name": "chore coat", "ownership": "not_owned", "stance": "unconsidered", "referent": ""}],
            turn=2,
            occasion="dinner out",
        )
        merge(states, rows, turn=2, utterance="i donated the chore coat to goodwill two weeks ago")
        assert next(iter(states.values())).ownership == NOT_OWNED

    def test_a_near_miss_utterance_does_not_divest_it(self):
        from controller.item_extractor import merge, validate
        from controller.item_state import OWNED, ItemState, _phrase_key

        key = _phrase_key("denim chore coat")
        states = {key: ItemState(name="denim chore coat", key=key, ownership=OWNED, raised_by="closet", confidence=0.9)}
        rows = validate(
            [{"name": "chore coat", "ownership": "unknown", "stance": "unconsidered", "referent": ""}],
            turn=1,
            occasion="dinner out",
        )
        merge(states, rows, turn=1, utterance="i nearly gave that chore coat away but i kept it")
        assert next(iter(states.values())).ownership == OWNED


class TestNoSplitEntitiesOnTheSeedPath:
    """FINDING 2. T1's own acceptance criterion — zero split entities — failing on
    the SEED path.

    The seeded closet held ONE garment, "denim chore coat", and produced TWO rows:
    `denim` and `denim chore coat`, both owned, both 0.9, both spoken as owned. A
    bare `denim` at natural tier is a garment she can claim he owns. It is not a
    garment.

    Pass 1 missed it because none of that fixture's six garments had a material word
    ahead of a two-word head noun.
    """

    def test_cds_six_item_closet_yields_six_rows(self):
        from controller.item_state import seed_from_wardrobe

        states = {}
        seed_from_wardrobe(
            states,
            [
                {"text": t}
                for t in (
                    "waxed canvas jacket",
                    "black jeans",
                    "grey flannel shirt",
                    "brown work boots",
                    "navy henley",
                    "denim chore coat",
                )
            ],
        )
        assert len(states) == 6, sorted(states)
        assert not any(v.name == "denim" for v in states.values())

    def test_a_standalone_material_is_still_a_garment(self):
        """The behaviour this must NOT regress: English drops the head noun
        constantly, and "the flannel" is a shirt."""
        from controller.item_state import extract_item_phrases

        assert [p for p, _ in extract_item_phrases("i wore the flannel")] == ["flannel"]
        assert [p for p, _ in extract_item_phrases("the flannel and carpenter pants")] == [
            "flannel",
            "carpenter pants",
        ]

    @pytest.mark.parametrize(
        "a,b",
        [
            # The weak-key half. "waxed canvas jacket" keyed `::jacket`, so any
            # second uncoloured jacket collided with it.
            ("waxed canvas jacket", "denim jacket"),
            ("grey flannel shirt", "grey oxford shirt"),
        ],
    )
    def test_material_keeps_two_garments_apart(self, a, b):
        from controller.item_state import _phrase_key

        assert _phrase_key(a) != _phrase_key(b)


class TestDurableArchiveMatchesByKey:
    """CD's two-session probe. The durable half looked broken and was HALF working.

    The seeded closet held "olive utility vest". When the user said "i sold the olive
    vest on grailed", the HEARD-ITEM WRITER minted a SECOND `closet_items` row named
    "olive vest" — a new owned garment created by the sentence saying he no longer
    owns it. The exact-name UPDATE archived the seeded row and left the new one
    ACTIVE, so the vest came back next session at 0.9, natural tier, speakable as
    owned.

    Verified against the live row set for that probe user: two rows, same canonical
    key `olive::vest`, one ARCHIVED and one ACTIVE.

    This is also the "name drift across the session boundary" in the report. Nothing
    re-normalised anything. There were two rows, and session 2 loaded both.
    """

    def test_two_names_for_one_garment_share_a_canonical_key(self):
        from controller.item_state import _phrase_key

        assert _phrase_key("olive utility vest") == _phrase_key("olive vest")

    def test_the_matcher_finds_every_row_for_the_garment(self):
        """`item_state` canonicalises keys and `closet_items` does not, so two rows
        for one garment is a shape the durable layer can hold and the session layer
        cannot. Until that is reconciled upstream, the archive has to tolerate it."""
        from services.memory.divestment import _rows_matching

        class _Cursor:
            def __init__(self, rows):
                self._rows = rows

            def execute(self, *_a, **_k):
                pass

            def fetchall(self):
                return self._rows

        cursor = _Cursor(
            [
                {"item_id": "a", "name": "olive utility vest"},
                {"item_id": "b", "name": "olive vest"},
                {"item_id": "c", "name": "black bomber jacket"},
            ]
        )
        assert sorted(_rows_matching(_index(cursor), "olive utility vest")) == ["a", "b"]

    def test_it_does_not_over_reach_onto_other_garments(self):
        from services.memory.divestment import _rows_matching

        class _Cursor:
            def execute(self, *_a, **_k):
                pass

            def fetchall(self):
                return [
                    {"item_id": "a", "name": "olive vest"},
                    {"item_id": "b", "name": "grey hoodie"},
                    {"item_id": "c", "name": "black bomber jacket"},
                ]

        assert _rows_matching(_index(_Cursor()), "grey hoodie") == ["b"]


class TestOuterwearSubtypeFold:
    """CD's probe, third instance of the split-entity class — this time on the
    PROPOSAL path. She said "Black bomber" and minted a second row beside the seeded
    "black bomber jacket"."""

    @pytest.mark.parametrize(
        "long_name,short_name",
        [
            ("black bomber jacket", "black bomber"),
            ("navy trench coat", "navy trench"),
        ],
    )
    def test_the_short_and_compound_forms_merge(self, long_name, short_name):
        from controller.item_state import _phrase_key

        assert _phrase_key(long_name) == _phrase_key(short_name)

    @pytest.mark.parametrize(
        "a,b",
        [
            ("black bomber jacket", "black puffer jacket"),
            ("olive parka", "olive bomber jacket"),
            ("waxed canvas jacket", "denim jacket"),
        ],
    )
    def test_two_different_outer_layers_stay_apart(self, a, b):
        from controller.item_state import _phrase_key

        assert _phrase_key(a) != _phrase_key(b)

    def test_single_name_families_are_deliberately_not_folded(self):
        """`parka`, `anorak` and `overshirt` are absent from the fold table on
        purpose: nobody says "parka jacket", so they are already stable single-name
        families and folding them would be over-merge with no defect behind it."""
        from controller.item_state import _SUBTYPE_OF

        for word in ("parka", "anorak", "overshirt"):
            assert word not in _SUBTYPE_OF


class TestArchiveUsesTheSameFoldAsTheSessionLayer:
    """CD's THIRD durable probe. The previous fix was correct and one level too
    shallow.

    Session 1 seeded "navy quilted vest" (key navy::vest). The user said "the
    quilted vest" — no colour, which is the ordinary way people speak about their own
    clothes — and the heard writer minted a row keyed ::vest. Matching canonical keys
    for EQUALITY archived the seeded row and left the colourless sibling.

    The session layer already solves this: `_merge_target` folds a colourless key
    into a coloured row of the same family, which is why session state held exactly
    one vest row and got the divestment right. The archive was comparing keys instead
    of folding them. Same rule, one layer down — now literally the same function.
    """

    class _Cursor:
        def __init__(self, rows):
            self._rows = rows

        def execute(self, *_a, **_k):
            pass

        def fetchall(self):
            return self._rows

    def test_probe_3_the_colourless_sibling_is_archived_too(self):
        from services.memory.divestment import _rows_matching

        cursor = self._Cursor(
            [
                {"item_id": "a", "name": "navy quilted vest"},
                {"item_id": "b", "name": "quilted vest"},
                {"item_id": "c", "name": "grey hoodie"},
            ]
        )
        assert sorted(_rows_matching(_index(cursor), "navy quilted vest")) == ["a", "b"]

    def test_probe_2_the_shorter_name_is_still_archived(self):
        """The previous probe's shape must not regress."""
        from services.memory.divestment import _rows_matching

        cursor = self._Cursor(
            [
                {"item_id": "a", "name": "olive utility vest"},
                {"item_id": "b", "name": "olive vest"},
            ]
        )
        assert sorted(_rows_matching(_index(cursor), "olive utility vest")) == ["a", "b"]

    def test_an_ambiguous_reference_archives_NOTHING(self):
        """Marcus's match-unambiguity ruling, enforced at the durable layer too. Two
        vests and a bare "vest" does not pick one, so it archives neither."""
        from services.memory.divestment import _rows_matching

        cursor = self._Cursor([{"item_id": "a", "name": "navy vest"}, {"item_id": "b", "name": "olive vest"}])
        assert _rows_matching(_index(cursor), "vest") == []

    def test_it_does_not_reach_onto_a_different_garment(self):
        from services.memory.divestment import _rows_matching

        cursor = self._Cursor([{"item_id": "a", "name": "navy vest"}, {"item_id": "b", "name": "grey hoodie"}])
        assert _rows_matching(_index(cursor), "grey hoodie") == ["b"]


class TestTheFoldRuleDiffersByLayerOnPurpose:
    """`inclusive` makes the difference explicit rather than smuggling it in.
    Factoring the two layers together WITHOUT it silently broke a session-layer
    test, and that test was right."""

    def test_the_session_layer_treats_a_qualified_mention_as_new_information(self):
        from controller.item_state import _phrase_key, folding_keys

        assert folding_keys([_phrase_key("blazer")], _phrase_key("navy blazer"), inclusive=False) == []

    def test_the_durable_layer_treats_it_as_the_same_garment(self):
        from controller.item_state import _phrase_key, folding_keys

        assert folding_keys([_phrase_key("quilted vest")], _phrase_key("navy quilted vest"), inclusive=True)

    @pytest.mark.parametrize(
        "stored,target",
        [("olive vest", "navy vest"), ("navy linen blazer", "navy wool blazer")],
    )
    def test_neither_layer_ever_merges_two_real_garments(self, stored, target):
        from controller.item_state import _phrase_key, folding_keys

        for inclusive in (True, False):
            assert folding_keys([_phrase_key(stored)], _phrase_key(target), inclusive=inclusive) == []


class _FakeCursor:
    """Records executed SQL. `fetchall` serves whatever the last SELECT asked for."""

    def __init__(self, rows_by_state):
        self._rows_by_state = rows_by_state
        self._pending = []
        self.executed = []
        self.selects = 0

    def execute(self, sql, params=()):
        self.executed.append((sql, params))
        if sql.strip().upper().startswith("SELECT"):
            self.selects += 1
            self._pending = self._rows_by_state.get(params[1], [])

    def fetchall(self):
        return self._pending


class _FakeDB:
    def __init__(self, cursor, raise_on_update=False):
        self._cursor = cursor
        self._raise = raise_on_update

    def get_connection(self):
        outer = self

        class _Ctx:
            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, *_a):
                return False

            def cursor(self_inner):
                if outer._raise:
                    return _ExplodingCursor(outer._cursor)
                return outer._cursor

        return _Ctx()


class _ExplodingCursor:
    """Succeeds on the SELECT, throws on the first UPDATE — the shape a rollback
    actually takes, rather than failing before anything was attempted."""

    def __init__(self, inner):
        self._inner = inner

    def execute(self, sql, params=()):
        if sql.strip().upper().startswith("UPDATE"):
            raise RuntimeError("connection lost mid-write")
        return self._inner.execute(sql, params)

    def fetchall(self):
        return self._inner.fetchall()


class TestApplyDivestments:
    """The only function here that WRITES, and it had no test of its own — every
    other test in this file covers a pure helper. It runs inside the session-end
    sweep against durable state, which makes it the least-observable code in the
    round."""

    _ACTIVE = [
        {"item_id": "vest-a", "name": "olive utility vest"},
        {"item_id": "vest-b", "name": "olive vest"},
        {"item_id": "hood", "name": "grey hoodie"},
    ]

    def _states(self, **kw):
        from controller.item_state import NOT_OWNED, OWNED, ItemState, _phrase_key

        rows = {}
        for name, ownership, raised_by in kw.get("rows", []):
            key = _phrase_key(name)
            rows[key] = ItemState(
                name=name,
                key=key,
                ownership=NOT_OWNED if ownership == "gone" else OWNED,
                raised_by=raised_by,
            )
        return rows

    def test_it_archives_every_row_for_the_divested_garment(self):
        from services.memory.divestment import apply_divestments

        cursor = _FakeCursor({"ACTIVE": self._ACTIVE})
        result = apply_divestments(_FakeDB(cursor), "u", self._states(rows=[("olive utility vest", "gone", "user")]))
        updates = [p for s, p in cursor.executed if s.strip().upper().startswith("UPDATE")]
        assert result["archived"] == 2
        assert sorted(p[0] for p in updates) == ["vest-a", "vest-b"]

    def test_it_does_not_touch_an_unrelated_garment(self):
        from services.memory.divestment import apply_divestments

        cursor = _FakeCursor({"ACTIVE": self._ACTIVE})
        apply_divestments(_FakeDB(cursor), "u", self._states(rows=[("olive utility vest", "gone", "user")]))
        updates = [p for s, p in cursor.executed if s.strip().upper().startswith("UPDATE")]
        assert "hood" not in [p[0] for p in updates]

    def test_it_issues_ONE_select_per_state_not_one_per_garment(self):
        """The Stage-1 fix. This SELECT used to sit inside the per-garment loop, so a
        session divesting three garments scanned the whole closet three times — and
        the dev DB is ~325ms RTT with a pool that serialises."""
        from services.memory.divestment import apply_divestments

        cursor = _FakeCursor({"ACTIVE": self._ACTIVE + [{"item_id": "tee", "name": "black merino tee"}]})
        apply_divestments(
            _FakeDB(cursor),
            "u",
            self._states(
                rows=[
                    ("olive utility vest", "gone", "user"),
                    ("grey hoodie", "gone", "user"),
                    ("black merino tee", "gone", "user"),
                ]
            ),
        )
        assert cursor.selects == 1

    def test_it_queries_nothing_when_there_is_nothing_to_do(self):
        from services.memory.divestment import apply_divestments

        cursor = _FakeCursor({"ACTIVE": self._ACTIVE})
        result = apply_divestments(_FakeDB(cursor), "u", {})
        assert result == {"archived": 0, "restored": 0}
        assert cursor.executed == []

    def test_a_rollback_is_NOT_reported_as_a_successful_write(self):
        """The other Stage-1 fix, and it had no coverage. The counters are appended
        to inside the `with`, so an exception rolls the transaction back while the
        function still held non-zero counts — a log that lies in the one channel
        anyone would use to audit a durable change."""
        from services.memory.divestment import apply_divestments

        cursor = _FakeCursor({"ACTIVE": self._ACTIVE})
        result = apply_divestments(
            _FakeDB(cursor, raise_on_update=True),
            "u",
            self._states(rows=[("olive utility vest", "gone", "user")]),
        )
        assert result["archived"] == 0
        assert result["restored"] == 0
        assert result.get("rolled_back") is True

    def test_a_reacquisition_restores_at_reduced_confidence(self):
        from services.memory.divestment import REACQUIRED_CONFIDENCE, apply_divestments

        cursor = _FakeCursor({"ARCHIVED": [{"item_id": "vest-a", "name": "olive utility vest"}]})
        result = apply_divestments(_FakeDB(cursor), "u", self._states(rows=[("olive utility vest", "owned", "user")]))
        assert result["restored"] == 1
        update = next(p for s, p in cursor.executed if s.strip().upper().startswith("UPDATE"))
        assert update[0] == REACQUIRED_CONFIDENCE

    def test_it_never_raises_into_the_session_end_sweep(self):
        """A memory write must never be why a session fails to close."""
        from services.memory.divestment import apply_divestments

        class _Broken:
            def get_connection(self):
                raise RuntimeError("pool exhausted")

        assert apply_divestments(_Broken(), "u", self._states(rows=[("grey hoodie", "gone", "user")]))


class TestAShopRequestIsNotADivestment:
    """Round 2 (L10). A stated NEED is `not_owned` + `shopping_interest` (the extractor prompt
    says so), and the row is `raised_by="user"` because he named it. `divestments_to_archive`
    read neither signal, so "find me a white oxford" qualified as "he no longer owns his white
    oxford" — and the durable fold matches that onto an ACTIVE "white oxford shirt". The session
    end then archived a garment he owns because he asked to buy another. Prod saw the gate fire
    ("[DIVEST] ambiguous reference, not archiving: wedding shirts"); only ambiguity saved it."""

    @staticmethod
    def _extracted(name, *, shopping_interest):
        return ItemState(
            name=name,
            key=_phrase_key(name),
            ownership=NOT_OWNED,
            raised_by="user",
            shopping_interest=shopping_interest,
        )

    def _merge(self, utterance, name="white oxford", shopping_interest=True):
        from controller.item_extractor import merge

        states: dict = {}
        merge(states, [self._extracted(name, shopping_interest=shopping_interest)], turn=1, utterance=utterance)
        return states

    def test_a_shop_request_does_not_archive_what_he_owns(self):
        states = self._merge("find me a white oxford")
        assert divestments_to_archive(states) == []

    def test_a_divestment_still_archives(self):
        states = self._merge("i gave away my white oxford", shopping_interest=False)
        assert divestments_to_archive(states) == ["white oxford"]

    def test_gone_and_wanted_in_one_breath_still_archives(self):
        """Both signals on one row: he gave it away AND wants a new one. The old one is gone —
        keeping it ACTIVE would have her reference a garment he no longer owns."""
        states = self._merge("i gave away my white oxford, find me a new one")
        assert divestments_to_archive(states) == ["white oxford"]

    def test_the_regex_shopping_frame_is_not_a_divestment_either(self):
        from controller.item_state import observe_user_turn

        states: dict = {}
        observe_user_turn(states, "i'd need to buy a white oxford for that", turn=1)
        assert divestments_to_archive(states) == []
