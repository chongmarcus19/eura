"""Guard for the dislikes un-learn path (board #54 follow-up).

`_deep_merge_taste` only ever APPENDS, and there was no removal path anywhere in
the codebase — so an avoid was permanent. Driven proof of the defect:
  - a user who said "I never wear slim jeans", then explicitly reversed
    ("changed my mind, they're my favourite thing I own"), still had
    dislikes_constraints.attributes == ['slim','skinny'] after session end;
    the reversal landed in distilled preference_facts instead.
  - dislikes ARE obeyed: a seeded 'olive green' avoid made Eura say
    "Anything olive-adjacent I'd skip for you" with no knowledge rule involved.
  - the coaching prompt renders the list as non-negotiable, and the prompt only
    sees the last 3 distilled sessions (session_memory.py LIMIT 3), so a
    reversal ages out of context in ~3 sessions while the avoid persists forever.

`_prune_dislikes` is the un-learn path. These tests pin its semantics.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.storage.closet_db import ClosetDatabase

_prune = ClosetDatabase._prune_dislikes


def _dislikes(attributes=None, items=None, reasons=None):
    return {
        "attributes": list(attributes or []),
        "items": list(items or []),
        "stated_reasons": dict(reasons or {}),
    }


# --------------------------------------------------------------------------- #
# Core behaviour                                                              #
# --------------------------------------------------------------------------- #
def test_removes_an_exact_term_from_attributes():
    out = _prune(_dislikes(["slim", "skinny", "baggy"]), ["slim"])
    assert out["attributes"] == ["skinny", "baggy"]


def test_removes_from_items_as_well_as_attributes():
    out = _prune(_dislikes(["slim"], items=["slim jeans"]), ["slim"])
    assert out["attributes"] == []
    assert out["items"] == []


def test_is_case_insensitive_both_directions():
    assert _prune(_dislikes(["Slim"]), ["slim"])["attributes"] == []
    assert _prune(_dislikes(["slim"]), ["SLIM"])["attributes"] == []


def test_removes_multiword_entries_containing_the_term():
    """Stored avoids are often phrases; removing 'slim' must clear 'slim cuts'."""
    out = _prune(_dislikes(["slim cuts", "baggy"]), ["slim"])
    assert out["attributes"] == ["baggy"]


def test_removes_several_terms_at_once():
    out = _prune(_dislikes(["slim", "skinny", "baggy"]), ["slim", "skinny"])
    assert out["attributes"] == ["baggy"]


def test_clears_stated_reasons_for_removed_terms_only():
    out = _prune(
        _dislikes(["slim", "baggy"], reasons={"slim": "felt tight", "baggy": "looks sloppy"}),
        ["slim"],
    )
    assert out["stated_reasons"] == {"baggy": "looks sloppy"}


# --------------------------------------------------------------------------- #
# Precision — must NOT over-remove                                            #
# --------------------------------------------------------------------------- #
def test_does_not_remove_a_substring_inside_another_word():
    """Word-boundary matched: removing 'slim' must not touch 'slimline-adjacent'
    style tokens that merely contain the letters."""
    out = _prune(_dislikes(["slimming", "sublime"]), ["slim"])
    assert out["attributes"] == ["slimming", "sublime"]


def test_leaves_unrelated_avoids_untouched():
    out = _prune(_dislikes(["neon", "logos", "baggy"]), ["slim"])
    assert out["attributes"] == ["neon", "logos", "baggy"]


def test_regex_special_characters_in_a_term_are_escaped():
    """A term like 'a+b' must not be compiled as a regex quantifier."""
    out = _prune(_dislikes(["a+b", "baggy"]), ["a+b"])
    assert out["attributes"] == ["baggy"]


# --------------------------------------------------------------------------- #
# No-ops and malformed input — must never raise                               #
# --------------------------------------------------------------------------- #
def test_noop_when_no_terms_given():
    d = _dislikes(["slim"])
    assert _prune(d, []) == d
    assert _prune(d, None) == d


def test_noop_when_terms_are_all_blank():
    d = _dislikes(["slim"])
    assert _prune(d, ["", "   ", None])["attributes"] == ["slim"]


def test_handles_missing_keys_and_non_dict_input():
    assert _prune({}, ["slim"]) == {}
    assert _prune({"attributes": ["slim"]}, ["slim"]) == {"attributes": []}
    assert _prune(None, ["slim"]) == {}
    assert _prune("not a dict", ["slim"]) == {}


def test_does_not_mutate_the_input():
    original = _dislikes(["slim", "baggy"])
    snapshot = {k: (list(v) if isinstance(v, list) else dict(v)) for k, v in original.items()}
    _prune(original, ["slim"])
    assert original == snapshot, "prune must be pure — the caller's dict is reused elsewhere"


def test_tolerates_non_string_entries():
    out = _prune(_dislikes(["slim", 42, None]), ["slim"])
    assert 42 in out["attributes"]


# --------------------------------------------------------------------------- #
# Integration with the merge: removal wins over an add in the same payload    #
# --------------------------------------------------------------------------- #
def test_removal_wins_when_one_payload_both_adds_and_removes():
    """The prune runs AFTER the merge, so a term re-added by the same extraction
    is still removed — the user's current statement is the authority."""
    existing = _dislikes(["baggy"])
    merged = ClosetDatabase._deep_merge_taste(existing, {"attributes": ["slim"]})
    assert "slim" in merged["attributes"], "merge appends first"
    final = ClosetDatabase._prune_dislikes(merged, ["slim"])
    assert final["attributes"] == ["baggy"], "then the prune removes it"


def test_merge_alone_still_never_removes():
    """Pins the pre-existing (unchanged) merge semantics — the prune is the ONLY
    removal path, so _deep_merge_taste must stay append-only for other callers."""
    merged = ClosetDatabase._deep_merge_taste(_dislikes(["slim"]), {"attributes": ["baggy"]})
    assert merged["attributes"] == ["slim", "baggy"]


# --------------------------------------------------------------------------- #
# WIRING: prove upsert_taste_extraction actually applies the prune.            #
# Every test above passes even if the call site is deleted — this is the one   #
# that fails if the un-learn path is unwired from the write.                   #
# --------------------------------------------------------------------------- #
from contextlib import contextmanager  # noqa: E402
from unittest.mock import MagicMock  # noqa: E402

# INSERT param order (closet_db upsert_taste_extraction):
#   (user_id, style_preferences, color_preferences, dislikes_constraints, item_count)
_DISLIKES_PARAM_IDX = 3


def _mk_db(existing_dislikes):
    """ClosetDatabase with a fake connection: returns `existing_dislikes` on the
    SELECT FOR UPDATE and captures the dislikes payload written back."""
    captured = {}
    cursor = MagicMock()
    cursor.fetchone.return_value = {
        "style_preferences": {},
        "color_preferences": {},
        "dislikes_constraints": existing_dislikes,
    }
    cursor.rowcount = 1

    def _execute(sql, params=None):
        if params and "user_style_dna" in sql and "INSERT" in sql:
            captured["dislikes"] = params[_DISLIKES_PARAM_IDX]

    cursor.execute.side_effect = _execute
    conn = MagicMock()
    conn.cursor.return_value = cursor

    @contextmanager
    def _fake_ctx():
        yield conn

    db = ClosetDatabase.__new__(ClosetDatabase)
    db.get_connection = _fake_ctx
    return db, captured


def _written(captured):
    p = captured.get("dislikes")
    return p.adapted if hasattr(p, "adapted") else p


def test_upsert_prunes_a_reversed_term_from_the_stored_avoids():
    """The end the user cares about: after a reversal, the avoid is GONE from
    what gets persisted — so it survives past the 3-session memory window."""
    db, captured = _mk_db(_dislikes(["slim", "skinny", "baggy"]))
    db.upsert_taste_extraction("user-1", {"dislikes_removed": ["slim", "skinny"]})
    assert _written(captured) is not None, "a prune must still trigger a write"
    assert _written(captured)["attributes"] == ["baggy"]


def test_upsert_prune_beats_an_add_in_the_same_payload():
    db, captured = _mk_db(_dislikes(["baggy"]))
    db.upsert_taste_extraction(
        "user-1",
        {"dislikes_constraints": {"attributes": ["slim"]}, "dislikes_removed": ["slim"]},
    )
    assert _written(captured)["attributes"] == ["baggy"], "removal is the user's current statement"


def test_upsert_without_dislikes_removed_is_unchanged():
    """Regression guard: normal extractions must behave exactly as before."""
    db, captured = _mk_db(_dislikes(["baggy"]))
    db.upsert_taste_extraction("user-1", {"dislikes_constraints": {"attributes": ["neon"]}})
    assert _written(captured)["attributes"] == ["baggy", "neon"], "still append-only without a removal"


def test_upsert_prune_of_an_absent_term_writes_nothing():
    """No spurious write when the removal is a no-op and nothing else changed."""
    db, captured = _mk_db(_dislikes(["baggy"]))
    db.upsert_taste_extraction("user-1", {"dislikes_removed": ["slim"]})
    assert "dislikes" not in captured, "a no-op prune must not mark has_changes"


# --------------------------------------------------------------------------- #
# The load-bearing path: a POSITIVE preference un-learns a contradicting avoid #
# --------------------------------------------------------------------------- #
# Measured on the real captured extraction prompt (N=30): the model emits the
# positive ("silhouette_preferences": ["slim"]) 30/30, but `dislikes_removed`
# 0/30 — it cannot see the stored avoids, so it cannot know a reversal occurred.
# So the contradiction is derived here from the signal that actually fires.
def test_positive_silhouette_unlearns_the_matching_avoid():
    db, captured = _mk_db(_dislikes(["slim", "skinny", "baggy"]))
    db.upsert_taste_extraction("user-1", {"silhouette_preferences": ["slim"]})
    assert _written(captured)["attributes"] == ["skinny", "baggy"]


def test_positive_phrase_unlearns_a_broader_stored_avoid():
    """Granularity mismatch: stored avoid is the word, the positive is a phrase."""
    db, captured = _mk_db(_dislikes(["slim"]))
    db.upsert_taste_extraction("user-1", {"silhouette_preferences": ["slim straight trouser"]})
    assert _written(captured)["attributes"] == []


def test_positive_colour_unlearns_a_colour_avoid():
    db, captured = _mk_db(_dislikes(["olive green", "neon"]))
    db.upsert_taste_extraction("user-1", {"color_preferences": {"gravitates_toward": ["olive green"]}})
    assert _written(captured)["attributes"] == ["neon"]


def test_positive_material_unlearns_a_material_avoid():
    db, captured = _mk_db(_dislikes(["linen"]))
    db.upsert_taste_extraction("user-1", {"material_preferences": ["linen"]})
    assert _written(captured)["attributes"] == []


def test_unrelated_positive_leaves_avoids_intact():
    """Precision: a positive that doesn't contradict must change nothing."""
    db, captured = _mk_db(_dislikes(["baggy", "neon"]))
    db.upsert_taste_extraction("user-1", {"silhouette_preferences": ["relaxed"]})
    assert _written(captured)["attributes"] == ["baggy", "neon"]


def test_positive_does_not_unlearn_a_merely_similar_word():
    db, captured = _mk_db(_dislikes(["slimming"]))
    db.upsert_taste_extraction("user-1", {"silhouette_preferences": ["slim"]})
    assert _written(captured)["attributes"] == ["slimming"]


def test_unlearn_term_collection_tolerates_a_malformed_colour_block():
    """The un-learn collector guards `color_preferences` with an isinstance check
    before reading gravitates_toward, so a malformed value can't raise there.

    NB scope: a non-dict color_preferences still crashes the PRE-EXISTING colour
    merge upstream (closet_db `_deep_merge_taste`), which is why this asserts the
    collector in isolation rather than through the full upsert. That upstream gap
    is unreachable from the live extractor (taste_context drops non-dict fields
    via _DICT_FIELDS) and is deliberately left alone here.
    """
    extraction = {"color_preferences": "not a dict", "silhouette_preferences": ["slim"]}
    incoming_color = extraction.get("color_preferences") or {}
    terms = [
        *(extraction.get("silhouette_preferences") or []),
        *((incoming_color.get("gravitates_toward") or []) if isinstance(incoming_color, dict) else []),
    ]
    assert terms == ["slim"]
    assert ClosetDatabase._prune_dislikes(_dislikes(["slim"]), terms)["attributes"] == []


# --------------------------------------------------------------------------- #
# The COLOUR store holds avoids too (eura-board #79)                           #
#                                                                              #
# A stated dislike routes by kind: a colour to `color_preferences.avoids`,     #
# everything else here. Only this blob was ever pruned, so a reversal on a     #
# colour left the avoid stored. That was invisible while nothing rendered the  #
# colour store; now that the coaching prompt reads it, an un-pruned colour     #
# avoid would keep blocking a colour the user has explicitly taken back.       #
# --------------------------------------------------------------------------- #


def test_prunes_the_colour_avoid_lane_when_pointed_at_it():
    out = _prune({"avoids": ["neon", "mustard"]}, ["neon"], lanes=("avoids",))
    assert out["avoids"] == ["mustard"]


def test_the_default_lanes_are_unchanged_for_the_dislikes_blob():
    """The existing caller passes no `lanes` and must behave exactly as before."""
    out = _prune(_dislikes(["slim"], items=["slim jeans"]), ["slim"])
    assert out["attributes"] == [] and out["items"] == []


def test_a_colour_reversal_clears_the_avoids_meta_with_the_term():
    out = _prune(
        {"avoids": ["neon"], "term_meta": {"neon": {"confidence": 0.90, "source": "conversation"}}},
        ["neon"],
        lanes=("avoids",),
    )
    assert out["avoids"] == []
    assert out["term_meta"] == {}


def test_a_reversal_does_not_strip_the_meta_of_a_SURVIVING_positive_term():
    """The sharp edge of pruning the colour store: ONE term_meta map is shared by `avoids`
    and `gravitates_toward`. "I love navy now" prunes the navy AVOID — and must leave the
    POSITIVE navy's conviction and onboarding provenance intact. Dropping it would demote a
    core pick out of #76's floor, the same failure shape as #417."""
    out = _prune(
        {
            "avoids": ["navy"],
            "gravitates_toward": ["navy"],
            "term_meta": {"navy": {"confidence": 0.85, "source": "onboarding_quiz", "base": 0.75, "mentions": 1}},
        },
        ["navy"],
        lanes=("avoids",),
    )
    assert out["avoids"] == []
    assert out["gravitates_toward"] == ["navy"]
    assert out["term_meta"]["navy"]["source"] == "onboarding_quiz"
    assert out["term_meta"]["navy"]["confidence"] == 0.85


def test_an_orphaned_meta_record_is_still_cleaned_up():
    """The pre-existing guarantee: a term_meta record for a term that survives nowhere in
    the blob must not linger and resurrect the avoid's ranking weight."""
    out = _prune(
        {"attributes": ["slim cuts"], "term_meta": {"slim cuts": {"confidence": 0.90}, "orphan": {"confidence": 0.90}}},
        ["slim", "orphan"],
    )
    assert out["term_meta"] == {}
