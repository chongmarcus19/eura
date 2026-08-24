"""Board #350 coverage: taste resolution precedence (item 2), the AESTHETIC_LANES alias (item 5),
the three-call split + B-multimodal wiring (item 1), and the image media-type sniff.
"""

from __future__ import annotations

import pytest

from services.reasoner.config import (
    AESTHETIC_LANES,
    COLLAPSE_AB,
    FIT_MODEL,
    PERCEPTION_MODEL,
    VERDICT_MODEL,
    VERDICT_SEES_IMAGE,
)
from services.reasoner.phases import _media_type
from services.reasoner.taste import TasteResolutionError, resolve_taste_identity


# ---------------------------------------------------------------------------
# item 2 — taste resolution precedence
# ---------------------------------------------------------------------------
def test_inline_taste_wins(monkeypatch):
    monkeypatch.setenv("VISUAL_QA_TASTE_JSON", '{"lane": "env"}')
    assert resolve_taste_identity({"lane": "inline"}, "test_user") == {"lane": "inline"}


def _patch_db(monkeypatch, get_taste):
    class _FakeDB:
        def get_taste_identity(self, user_id):
            return get_taste(user_id)

    import services.storage.closet_db as cdb

    monkeypatch.setattr(cdb, "ClosetDatabase", _FakeDB)


def test_user_id_reads_users_taste_identity(monkeypatch):
    monkeypatch.delenv("VISUAL_QA_TASTE_JSON", raising=False)
    _patch_db(monkeypatch, lambda uid: {"lane": "from_db"} if uid == "test_marcus" else None)
    assert resolve_taste_identity(None, "test_marcus") == {"lane": "from_db"}


def test_given_user_id_that_does_not_resolve_fails_loud(monkeypatch):
    """#356 fail-loud: a SPECIFIED profile that resolves to nothing is a hard error, not NULL — and
    it must NOT fall back to the env var (that would mask the name-vs-uuid bug class)."""
    monkeypatch.setenv("VISUAL_QA_TASTE_JSON", '{"lane": "env"}')  # present, must be ignored
    _patch_db(monkeypatch, lambda uid: None)
    with pytest.raises(TasteResolutionError):
        resolve_taste_identity(None, "test_ghost")


def test_db_error_on_given_user_id_fails_loud(monkeypatch):
    def _boom(uid):
        raise RuntimeError("connection refused")

    _patch_db(monkeypatch, _boom)
    with pytest.raises(TasteResolutionError):
        resolve_taste_identity(None, "test_marcus")


def test_env_var_is_last_resort_only_when_no_source_given(monkeypatch):
    monkeypatch.setenv("VISUAL_QA_TASTE_JSON", '{"lane": "env"}')
    assert resolve_taste_identity(None, None) == {"lane": "env"}


def test_null_when_nothing_resolves(monkeypatch):
    monkeypatch.delenv("VISUAL_QA_TASTE_JSON", raising=False)
    assert resolve_taste_identity(None, None) is None  # no placeholder ever


def test_bad_env_json_degrades_to_null(monkeypatch):
    monkeypatch.setenv("VISUAL_QA_TASTE_JSON", "{not json")
    assert resolve_taste_identity(None, None) is None


# ---------------------------------------------------------------------------
# item 1 — three-call split, B multimodal
# ---------------------------------------------------------------------------
def test_the_phases_are_separate_calls_on_separate_models():
    """#350's actual property, restated so it survives a model change.

    This used to pin the literal strings, and #553 moved THE READ and THE TASTE to gpt-5.6-terra —
    at which point the test failed for a change it was never meant to guard. What #350 established
    is STRUCTURAL: B is its own physical call on a model of its own, NOT collapsed into A's gpt-4o
    vision pass, and it sees the image. Those hold whoever serves B.

    The concrete model identities are pinned in test_verdict_model_override.py, where changing them
    is a deliberate edit against the bake-off that justified it rather than a surprise here.
    """
    assert PERCEPTION_MODEL == "gpt-4o"
    # B ON THE SAME MODEL AS A IS NOW ALLOWED (board #153, retiring D18 for THE READ).
    #
    # This used to assert VERDICT_MODEL != PERCEPTION_MODEL, because #350 ruled that putting
    # gpt-4o on the verdict node breaks D18, "spend on the node that owns the verdict". D18's
    # implicit premise was that gpt-4o lacks the judgement for verdict work. #143-#152 measured
    # that premise and it did not hold: terra's apparent discrimination was temperature variance
    # (it is FORCED to 1.0 and cannot be lowered), and the one exhibit that justified terra — the
    # kango_fit hem — is a correct NON-call per Marcus's own ruling in prompts.py:384.
    #
    # WHAT #350 ACTUALLY ESTABLISHED SURVIVES AND IS STILL ASSERTED BELOW: B is its own physical
    # call that SEES THE IMAGE, not a text-only judge collapsed into A's vision pass. Sharing a
    # model name does not collapse the calls — COLLAPSE_AB is what would, and it is still False.
    assert COLLAPSE_AB is False, "A and B are separate physical calls — THIS is #350's invariant"
    assert FIT_MODEL, "C must have a model of its own, not fall through to a shared route"
    assert COLLAPSE_AB is False  # A and B are separate physical calls
    assert VERDICT_SEES_IMAGE is True  # B is multimodal, not a text-only judge


def test_media_type_sniff():
    assert _media_type(b"\xff\xd8\xff\xe0anything") == "image/jpeg"
    assert _media_type(b"\x89PNG\r\n\x1a\n") == "image/png"
    assert _media_type(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"
    assert _media_type(b"\xff\xd8") == "image/jpeg"  # default


# ---------------------------------------------------------------------------
# item 5 — AESTHETIC_LANES alias
# ---------------------------------------------------------------------------
def test_aesthetic_lanes_alias_is_the_source_vocab():
    from services.fashion.brand_graph_schema import TASTE_DIRECTIONS

    assert AESTHETIC_LANES is TASTE_DIRECTIONS  # aliased, source untouched
