"""URL-return mode on the board MCP's image tools.

These tools embedded every image as base64 on every call. That is right when we
are looking at photos together turn by turn, and pure waste when the caller is
going to open them in a browser anyway — which is the common case.

The asymmetry between the two tools is deliberate and worth stating, because it
surprised the spec: `view_drive_images` reads Drive and has a real webViewLink
per file, while `view_test_images` reads LOCAL DISK and has no URL at all. So
one gets format="url" and the other gets format="paths".
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from board_mcp import server as bs  # noqa: E402


def _fn(tool):
    """FastMCP wraps tools; reach the underlying function."""
    return getattr(tool, "fn", tool)


view_test_images = _fn(bs.view_test_images)
view_drive_images = _fn(bs.view_drive_images)


# --- validation ----------------------------------------------------------


def test_bad_format_is_rejected_rather_than_silently_defaulted():
    out = view_test_images(format="url")
    assert out and "format must be" in str(out[0])

    out = view_drive_images(format="paths")
    assert out and "format must be" in str(out[0])


def test_view_test_images_offers_paths_not_url():
    """Local files have no Drive link; naming that mode 'url' would be a lie."""
    import inspect

    doc = inspect.getdoc(view_test_images) or ""
    assert '"paths"' in doc
    assert "no Drive link" in doc or 'no "url"' in doc


# --- view_test_images: paths mode ---------------------------------------


def test_paths_mode_returns_names_and_paths_without_bytes(tmp_path, monkeypatch):
    folder = tmp_path / "imgs"
    folder.mkdir()
    (folder / "a.jpg").write_bytes(b"\xff\xd8ffake")
    (folder / "b.png").write_bytes(b"\x89PNGfake")
    monkeypatch.setattr(bs, "_BACKEND", tmp_path)

    out = view_test_images(folder="imgs", format="paths")
    rows = [o for o in out if isinstance(o, dict)]
    assert {r["name"] for r in rows} == {"a.jpg", "b.png"}
    assert all(Path(r["path"]).exists() for r in rows)
    # No image payloads at all.
    assert not any(type(o).__name__ == "Image" for o in out)


def test_inline_remains_the_default(tmp_path, monkeypatch):
    folder = tmp_path / "imgs"
    folder.mkdir()
    (folder / "a.jpg").write_bytes(b"\xff\xd8fake")
    monkeypatch.setattr(bs, "_BACKEND", tmp_path)

    out = view_test_images(folder="imgs")
    assert any(type(o).__name__ == "Image" for o in out), "default must still embed"


# --- view_drive_images: url mode ----------------------------------------

_IMGS = [
    {
        "id": "ID1",
        "name": "womens_formal_a.jpg",
        "mime": "image/jpeg",
        "link": "https://drive.google.com/file/d/ID1/view?usp=drivesdk",
    },
    {
        "id": "ID2",
        "name": "mens_casual_b.jpg",
        "mime": "image/jpeg",
        "link": "https://drive.google.com/file/d/ID2/view?usp=drivesdk",
    },
]


@pytest.fixture
def drive(monkeypatch):
    calls = {"fetched": 0}

    def _fetch(_id):
        calls["fetched"] += 1
        return b"\xff\xd8bytes"

    mod = type(sys)("board_mcp.drive_images")
    mod.list_images = lambda folder=None: list(_IMGS)
    mod.fetch_image = _fetch
    monkeypatch.setitem(sys.modules, "board_mcp.drive_images", mod)
    return calls


def test_url_mode_returns_links_and_downloads_nothing(drive):
    out = view_drive_images(format="url")
    rows = [o for o in out if isinstance(o, dict)]
    assert len(rows) == 2
    assert rows[0] == {
        "name": "womens_formal_a.jpg",
        "url": "https://drive.google.com/file/d/ID1/view?usp=drivesdk",
        "drive_file_id": "ID1",
    }
    assert drive["fetched"] == 0, "url mode must not move image bytes"


def test_url_mode_uses_drives_own_link_not_a_hand_built_one(drive):
    rows = [o for o in view_drive_images(format="url") if isinstance(o, dict)]
    for r in rows:
        assert "usp=drivesdk" in r["url"], "must be the webViewLink Drive returned"


def test_url_mode_still_honours_the_names_filter(drive):
    rows = [o for o in view_drive_images(names="mens_casual_b", format="url") if isinstance(o, dict)]
    assert [r["name"] for r in rows] == ["mens_casual_b.jpg"]


def test_drive_inline_remains_the_default(drive):
    view_drive_images()
    assert drive["fetched"] == 2, "default must still fetch and embed"
