"""Unit tests for the local-folder inspection surface's pure helpers (board #356 item 1).

The pipeline itself is covered by test_reasoner_pipeline_smoke; here we only exercise the
image-resolution, media-typing, and HTML-render helpers (no network, no DB).
"""

from __future__ import annotations

from scripts.reasoner_inspect import _expand_images, _media_type, _render_html


def test_media_type_sniffs_png_and_jpeg():
    assert _media_type(b"\x89PNG\r\n\x1a\n") == "image/png"
    assert _media_type(b"\xff\xd8\xff\xe0jfif") == "image/jpeg"


def test_expand_images_lists_dir_and_files(tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"x")
    (tmp_path / "b.png").write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("skip me")
    # a directory expands to its image files only (sorted); .txt is skipped.
    out = _expand_images(str(tmp_path))
    assert [p.name for p in out] == ["a.jpg", "b.png"]

    # explicit files also resolve.
    out2 = _expand_images(f"{tmp_path / 'a.jpg'},{tmp_path / 'b.png'}")
    assert {p.name for p in out2} == {"a.jpg", "b.png"}


def test_expand_images_raises_on_missing(tmp_path):
    import pytest

    with pytest.raises(SystemExit):
        _expand_images(str(tmp_path / "nope.jpg"))


def test_render_html_embeds_photo_and_artifact():
    bundles = [
        {
            "photo": {"name": "grey_fit.jpg", "path": "/x/grey_fit.jpg", "data_uri": "data:image/jpeg;base64,AAAA"},
            "artifact": {
                "derived": {"disposition": "yes"},
                "verdict_block": {"verdict": {"judgment": "solid"}},
            },
        }
    ]
    html = _render_html(bundles, "test_rm_rugged")
    assert "data:image/jpeg;base64,AAAA" in html
    assert "grey_fit.jpg" in html
    assert "yes" in html  # the header now shows the disposition (execution_score deleted, board R3)
    assert "test_rm_rugged" in html
    assert "UNLABELED" in html  # the impressions-not-measurements banner (#356)


def test_render_html_no_profile_labels_no_taste():
    html = _render_html([], None)
    assert "no taste" in html.lower()
