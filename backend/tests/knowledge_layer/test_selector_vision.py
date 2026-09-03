"""S1 — the selector can see the photo now.

THE DEFECT, IN ONE MEASUREMENT. On a photo turn whose transcript is "how does this look",
against the real 277-entry corpus:

    flag off -> []
    flag on  -> pant_break_stacking_as_casual_signal, mens_chinos_default_straight_not_slim,
                rule_of_thirds_visual_break_placement

Zero entries. Not "the wrong entries" -- none. The knowledge layer, which is the product's
declared centre of gravity, was silent on exactly the turn it exists for, because the only
signal on that turn lives in an artifact the selector never opened. `camera_active` was the
only thing it read about the camera, and a boolean cannot tell it there is a heavy break in
the trousers.

The entries were always there. `pant_break_stacking_as_casual_signal` is a good entry about
the exact thing in the frame, and no amount of prompt work would have made her notice what she
was never handed. Salience is a wiring problem before it is a taste problem.
"""

from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_REPO / "backend"))

from services.fashion.knowledge_selector import (  # noqa: E402
    _allowed_actionability_levels,
    _corpus_idf,
    _extract_keywords,
    _score_entry,
    _vision_terms,
    select_knowledge,
)
from services.fashion.knowledge_store import get_entries  # noqa: E402

#: A frame whose read names a heavy break. The shape `_build_coaching_context` puts in the
#: context under `verdict` -- the whole reasoner artifact, `perception` and all.
READ = {
    "perception": {
        "garments": [
            {
                "role": "bottom",
                "description": "khaki chinos",
                "fit_descriptors": ["heavy break", "stacking at the ankle"],
                "colors": ["khaki"],
            }
        ],
        "palette": ["khaki", "blue"],
    }
}

#: "How does this look" carries NO fashion keywords. That is the point: on a real photo turn
#: the transcript is often this thin, and the read is the only signal there is.
PHOTO_TURN = {
    "transcript": "how does this look",
    "_primary_intent": "analyze_outfit",
    "current_state": "coaching_clothing",
    "camera_active": True,
    "verdict": READ,
}


@pytest.fixture
def s1_on(monkeypatch):
    monkeypatch.setenv("EURA_S1_VISION_SELECTOR", "1")


@pytest.fixture
def s1_off(monkeypatch):
    # DEFAULT ON since the close-out, so the off-path needs saying explicitly. Deleting the var
    # now selects the ON path and this fixture would silently stop meaning "off".
    monkeypatch.setenv("EURA_S1_VISION_SELECTOR", "off")


@pytest.fixture(scope="module")
def corpus():
    return get_entries()


class TestTheFlagIsAFlag:
    def test_off_selects_identically(self, corpus, s1_off):
        """A flag whose off path is not byte-identical is not a flag. Compared on the
        SELECTED RULES rather than on a scalar, because that is what reaches the prompt."""
        a = [e.get("rule") for e in select_knowledge(dict(PHOTO_TURN), corpus)]
        b = [e.get("rule") for e in select_knowledge(dict(PHOTO_TURN), corpus)]
        assert a == b

    def test_off_scores_bit_for_bit(self, corpus, s1_off):
        """The arithmetic, not just the outcome: an empty `vision_terms` must leave
        `_score_entry` returning the same float it returned before S1 existed."""
        n, idf = _corpus_idf(corpus)
        kw = _extract_keywords(PHOTO_TURN["transcript"])
        for entry in corpus[:60]:
            base = _score_entry(
                entry=entry,
                transcript_keywords=kw,
                allowed_act=_allowed_actionability_levels("outfit_check"),
                allowed_surfaces=None,
                coaching_moment="outfit_check",
                occasion=None,
                user_taste_directions=set(),
                idf_map=idf,
            )
            withv = _score_entry(
                entry=entry,
                transcript_keywords=kw,
                allowed_act=_allowed_actionability_levels("outfit_check"),
                allowed_surfaces=None,
                coaching_moment="outfit_check",
                occasion=None,
                user_taste_directions=set(),
                idf_map=idf,
                vision_terms=set(),
            )
            assert base == withv, f"{entry.get('rule')}: {base} != {withv}"


class TestTheWireCarriesTheRead:
    def test_the_break_entry_is_retrieved_only_with_the_flag(self, corpus, s1_off, monkeypatch):
        """THE MOTIVATING CASE, against the real corpus rather than a synthetic one."""
        off = [e.get("rule") for e in select_knowledge(dict(PHOTO_TURN), corpus)]
        monkeypatch.setenv("EURA_S1_VISION_SELECTOR", "1")
        on = [e.get("rule") for e in select_knowledge(dict(PHOTO_TURN), corpus)]
        assert off == [], f"expected the layer to be silent today, got {off}"
        assert "pant_break_stacking_as_casual_signal" in on

    def test_a_turn_with_no_read_is_unchanged(self, corpus, s1_on):
        """The degenerate path, and the common one. No read -> no vision terms -> today."""
        ctx = {k: v for k, v in PHOTO_TURN.items() if k != "verdict"}
        with_flag = [e.get("rule") for e in select_knowledge(dict(ctx), corpus)]
        os.environ["EURA_S1_VISION_SELECTOR"] = "off"
        without = [e.get("rule") for e in select_knowledge(dict(ctx), corpus)]
        assert with_flag == without

    def test_the_dimension_cannot_suppress(self, corpus, s1_on):
        """Positive-only by construction: it can admit an entry, never drop one. This is why
        the round does not touch `min_relevance` (0.4 since Step 4b) or `max_entries`."""
        n, idf = _corpus_idf(corpus)
        kw = _extract_keywords("what should i wear with chinos to a wedding")
        vt = _vision_terms({"verdict": READ})
        for entry in corpus[:80]:
            base = _score_entry(
                entry=entry,
                transcript_keywords=kw,
                allowed_act=_allowed_actionability_levels("outfit_check"),
                allowed_surfaces=None,
                coaching_moment="outfit_check",
                occasion=None,
                user_taste_directions=set(),
                idf_map=idf,
            )
            withv = _score_entry(
                entry=entry,
                transcript_keywords=kw,
                allowed_act=_allowed_actionability_levels("outfit_check"),
                allowed_surfaces=None,
                coaching_moment="outfit_check",
                occasion=None,
                user_taste_directions=set(),
                idf_map=idf,
                vision_terms=vt,
            )
            assert withv >= base, f"{entry.get('rule')} was suppressed by the read"

    def test_the_breakdown_names_the_read(self, corpus, s1_on):
        """`explain=True` must attribute the vision contribution separately, or nobody can
        tell whether this wire is carrying anything."""
        n, idf = _corpus_idf(corpus)
        target = next(e for e in corpus if e.get("rule") == "pant_break_stacking_as_casual_signal")
        _score, bd = _score_entry(
            entry=target,
            transcript_keywords=set(),
            allowed_act=_allowed_actionability_levels("outfit_check"),
            allowed_surfaces=None,
            coaching_moment="outfit_check",
            occasion=None,
            user_taste_directions=set(),
            idf_map=idf,
            vision_terms=_vision_terms({"verdict": READ}),
            explain=True,
        )
        assert bd["vision_score"] > 0
        assert {"break", "stacking"} & bd["vision_overlap"]


class TestNoSecondSourceOfTruth:
    def test_vision_terms_mirror_groundings_perception_keys(self):
        """THE ANTI-DRIFT CHECK, the same `ast` machine `test_grounding` uses on the garment
        vocabulary and for the same reason: the harness scores the artifact this scores, and
        two answers to "what did the read say" is how three defects shipped last round.

        Parses both functions and compares the string literals they read off `perception`.
        """

        def literals(path: Path, func: str) -> set[str]:
            tree = ast.parse(path.read_text())
            fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == func)
            return {n.value for n in ast.walk(fn) if isinstance(n, ast.Constant) and isinstance(n.value, str)}

        mine = literals(_REPO / "backend/services/fashion/knowledge_selector.py", "_vision_terms")
        theirs = literals(_REPO / "harness/grounding.py", "_perception_terms")
        # The artifact keys both must read. `cv_output` is ours alone (the harness has no
        # `_sight_context`), and `verdict`/`perception` differ in nesting, so compare the
        # GARMENT-LEVEL keys, which are the ones that decide what counts as the read.
        garment_keys = {
            "role",
            "description",
            "colorway",
            "pattern",
            "material",
            "colors",
            "fit_descriptors",
            "palette",
            "garments",
        }
        assert garment_keys <= mine, f"selector is missing {garment_keys - mine}"
        assert garment_keys <= theirs, f"grounding is missing {garment_keys - theirs}"


class TestVisionTerms:
    def test_it_reads_the_artifact(self):
        assert {"break", "stacking", "khaki", "chinos"} <= _vision_terms({"verdict": READ})

    def test_it_reads_cv_output_too(self):
        """The same sight in the shape `_sight_context` hands the prompt. Read alongside the
        artifact, not instead of it -- different stages populate them and a turn can have
        either."""
        assert "flannel" in _vision_terms({"cv_output": [{"description": "red flannel"}]})

    def test_it_ignores_her_own_judgments(self):
        """`verdict_block` and `situation_block` are conclusions ABOUT the frame, not records
        of it. Scoring retrieval on them would feed her opinion back as evidence."""
        terms = _vision_terms({"verdict": {"verdict_block": {"breaks": [{"what": "proportion is off"}]}}})
        assert "proportion" not in terms

    @pytest.mark.parametrize("bad", [None, {}, {"verdict": None}, {"verdict": "x"}, {"cv_output": "x"}])
    def test_it_never_raises(self, bad):
        assert _vision_terms(bad or {}) == set()
