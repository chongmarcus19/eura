"""
Tests for services/fashion/knowledge_store.py.

Covers load happy path, malformed entries, missing file, reload, and the
load-time keyword pre-computation (slug + first-sentence-of-guidance for
directives; surfaces_when for context entries; explicit surfaces_when
override on directives).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

import services.fashion.knowledge_store as ks


@pytest.fixture(autouse=True)
def _reset_cache():
    """Reset the module-level cache between tests so state doesn't leak."""
    ks._cached_entries = None
    yield
    ks._cached_entries = None


def _write_jsonl(path: Path, entries: list[dict]) -> None:
    import json

    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Load happy path / malformed / missing file
# ---------------------------------------------------------------------------


def test_load_returns_valid_entries(tmp_path, monkeypatch):
    f = tmp_path / "entries.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "directive", "domain": "proportion", "rule": "x", "guidance": "Tuck the shirt."},
            {
                "type": "context",
                "domain": "cultural_pattern",
                "rule": "y",
                "insight": "Status is illegible.",
                "surfaces_when": ["quiet luxury"],
            },
        ],
    )
    monkeypatch.setattr(ks, "_data_path", lambda: f)
    entries = ks.get_entries()
    assert len(entries) == 2


def test_empty_file_returns_empty_list(tmp_path, monkeypatch):
    f = tmp_path / "entries.jsonl"
    f.write_text("", encoding="utf-8")
    monkeypatch.setattr(ks, "_data_path", lambda: f)
    assert ks.get_entries() == []


def test_missing_file_returns_empty_list_with_warning(tmp_path, monkeypatch, caplog):
    f = tmp_path / "does-not-exist.jsonl"
    monkeypatch.setattr(ks, "_data_path", lambda: f)
    with caplog.at_level("WARNING"):
        assert ks.get_entries() == []
    assert any("does not exist" in r.message for r in caplog.records)


def test_malformed_json_lines_are_skipped(tmp_path, monkeypatch, caplog):
    f = tmp_path / "entries.jsonl"
    f.write_text(
        '{"type": "directive", "rule": "a", "guidance": "Valid."}\n'
        "not valid json\n"
        '{"type": "context", "rule": "b", "insight": "Also valid.", "surfaces_when": ["x"]}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(ks, "_data_path", lambda: f)
    with caplog.at_level("WARNING"):
        entries = ks.get_entries()
    assert len(entries) == 2
    assert any("malformed JSON" in r.message for r in caplog.records)


def test_entry_with_invalid_type_skipped(tmp_path, monkeypatch):
    f = tmp_path / "entries.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "directive", "rule": "a", "guidance": "Valid."},
            {"type": "weird_unknown_type", "rule": "b", "guidance": "Invalid type."},
        ],
    )
    monkeypatch.setattr(ks, "_data_path", lambda: f)
    entries = ks.get_entries()
    assert len(entries) == 1
    assert entries[0]["rule"] == "a"


def test_directive_missing_guidance_skipped(tmp_path, monkeypatch):
    f = tmp_path / "entries.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "directive", "rule": "a"},  # no guidance
            {"type": "directive", "rule": "b", "guidance": ""},  # empty guidance
            {"type": "directive", "rule": "c", "guidance": "ok"},
        ],
    )
    monkeypatch.setattr(ks, "_data_path", lambda: f)
    entries = ks.get_entries()
    assert [e["rule"] for e in entries] == ["c"]


def test_context_missing_insight_skipped(tmp_path, monkeypatch):
    f = tmp_path / "entries.jsonl"
    _write_jsonl(
        f,
        [
            {"type": "context", "rule": "a", "surfaces_when": ["x"]},  # no insight
            {"type": "context", "rule": "b", "insight": "ok", "surfaces_when": ["y"]},
        ],
    )
    monkeypatch.setattr(ks, "_data_path", lambda: f)
    entries = ks.get_entries()
    assert [e["rule"] for e in entries] == ["b"]


def test_extra_unknown_fields_preserved(tmp_path, monkeypatch):
    """Forward compat: future schema additions are kept as-is, not stripped."""
    f = tmp_path / "entries.jsonl"
    _write_jsonl(
        f,
        [{"type": "directive", "rule": "a", "guidance": "ok", "future_field": "kept"}],
    )
    monkeypatch.setattr(ks, "_data_path", lambda: f)
    [entry] = ks.get_entries()
    assert entry["future_field"] == "kept"


# ---------------------------------------------------------------------------
# reload_entries
# ---------------------------------------------------------------------------


def test_reload_picks_up_file_mutations(tmp_path, monkeypatch):
    f = tmp_path / "entries.jsonl"
    _write_jsonl(f, [{"type": "directive", "rule": "a", "guidance": "First."}])
    monkeypatch.setattr(ks, "_data_path", lambda: f)
    assert len(ks.get_entries()) == 1

    # Append a new entry — cache should not see it until reload
    with f.open("a", encoding="utf-8") as fh:
        fh.write('{"type": "directive", "rule": "b", "guidance": "Second."}\n')

    assert len(ks.get_entries()) == 1, "cache should still hold old count"
    assert ks.reload_entries() == 2
    assert len(ks.get_entries()) == 2


# ---------------------------------------------------------------------------
# _precompute_keywords
# ---------------------------------------------------------------------------


def test_context_entry_keywords_from_surfaces_when(tmp_path, monkeypatch):
    f = tmp_path / "entries.jsonl"
    _write_jsonl(
        f,
        [
            {
                "type": "context",
                "rule": "x",
                "insight": "ignored",
                "surfaces_when": ["quiet luxury", "stealth wealth", "The Row"],
            }
        ],
    )
    monkeypatch.setattr(ks, "_data_path", lambda: f)
    [entry] = ks.get_entries()
    kw = entry["_precomputed_keywords"]
    assert "quiet" in kw
    assert "luxury" in kw
    assert "stealth" in kw
    assert "wealth" in kw
    assert "row" in kw


def test_directive_keywords_include_slug_and_first_sentence_of_guidance(tmp_path, monkeypatch):
    """The reviewer-flagged gap: rule slug alone misses natural-language keywords
    in guidance. Pre-computation MUST include first-sentence tokens too."""
    f = tmp_path / "entries.jsonl"
    _write_jsonl(
        f,
        [
            {
                "type": "directive",
                "rule": "rise_at_hip_bone",
                "guidance": "High-rise pants elongate short legs by raising the visual waistline. Second sentence not used.",
            }
        ],
    )
    monkeypatch.setattr(ks, "_data_path", lambda: f)
    [entry] = ks.get_entries()
    kw = entry["_precomputed_keywords"]
    # From slug
    assert "rise" in kw
    assert "hip" in kw
    assert "bone" in kw
    # From first sentence of guidance
    assert "pants" in kw or "high-rise" in kw  # tokenizer keeps hyphens
    assert "legs" in kw
    assert "short" in kw
    assert "waistline" in kw
    # Second sentence MUST NOT contribute (over-match prevention)
    assert "second" not in kw
    assert "sentence" not in kw


def test_directive_with_explicit_surfaces_when_uses_only_that(tmp_path, monkeypatch):
    """Phase 3 backfill path: explicit surfaces_when on a directive entry overrides
    the slug+guidance derivation."""
    f = tmp_path / "entries.jsonl"
    _write_jsonl(
        f,
        [
            {
                "type": "directive",
                "rule": "rise_at_hip_bone",
                "guidance": "High-rise pants elongate short legs.",
                "surfaces_when": ["short legs", "leg length"],
            }
        ],
    )
    monkeypatch.setattr(ks, "_data_path", lambda: f)
    [entry] = ks.get_entries()
    kw = entry["_precomputed_keywords"]
    # surfaces_when tokens present
    assert "short" in kw
    assert "legs" in kw or "leg" in kw
    # Slug tokens absent — proves the override
    assert "rise" not in kw
    assert "hip" not in kw
    assert "bone" not in kw


def test_stopwords_excluded_from_keyword_sets(tmp_path, monkeypatch):
    f = tmp_path / "entries.jsonl"
    _write_jsonl(
        f,
        [
            {
                "type": "directive",
                "rule": "the_a_and",
                "guidance": "The shirt is at the top of the outfit.",
            }
        ],
    )
    monkeypatch.setattr(ks, "_data_path", lambda: f)
    [entry] = ks.get_entries()
    kw = entry["_precomputed_keywords"]
    assert "the" not in kw
    assert "a" not in kw
    assert "and" not in kw
    assert "is" not in kw
    assert "at" not in kw
    # Real content still present
    assert "shirt" in kw
