"""`verdict_photo` resolves a Drive filename, and the artifact comes back.

Both halves exist for the review harness, and both close a gap that failed quietly rather than
loudly.

RESOLUTION. Photos were local paths only, which silently made a run machine-specific:
`harness/phase2/seeds.py` points at `data/audit_photos/...`, that folder is EMPTY in a fresh
checkout, and the seam raises FileNotFoundError deep in the reasoner rather than saying the photo
is missing. A Drive filename works from any machine.

THE ARTIFACT. It was computed on the turn and discarded — only `verdict_active` /
`verdict_disposition` / `verdict_frame_hash` came back, which say WHICH ARM RAN and nothing about
what she read or concluded. Anything wanting her reasoning had to re-run the inspect_* stages,
paying for the same pixels twice.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from eura_mcp.server import _PHOTO_CACHE, _resolve_photo  # noqa: E402


@pytest.fixture
def drive_bytes(monkeypatch):
    """Stand in for board_mcp.pipeline_inspect.load_image, recording what it was asked for."""
    calls: list[tuple[str, str | None]] = []

    def fake_load_image(name, folder=None):
        calls.append((name, folder))
        return b"drive-photo-bytes"

    import board_mcp.pipeline_inspect as pi

    monkeypatch.setattr(pi, "load_image", fake_load_image)
    return calls


# --------------------------------------------------------------------------
# local-first: every existing caller must be untouched
# --------------------------------------------------------------------------


def test_an_absolute_path_is_returned_as_is_and_drive_is_never_called(tmp_path, drive_bytes):
    photo = tmp_path / "fit.jpg"
    photo.write_bytes(b"local")

    assert _resolve_photo(str(photo)) == str(photo)
    assert drive_bytes == [], "a resolvable local path must not pay a Drive round-trip"


def test_a_path_relative_to_backend_still_resolves(drive_bytes):
    # The historical form: callers pass "data/clothing_images/pexels_oversized_styled.jpg" and rely on the
    # server running from backend/. Breaking this would break every existing caller.
    rel = "data/clothing_images/pexels_oversized_styled.jpg"
    if not (BACKEND / rel).is_file():
        pytest.skip("the local calibration set is not present in this checkout")

    # Compare the FILE, not the string: run from backend/ the cwd candidate matches first and
    # the path comes back relative; run from elsewhere the _BACKEND candidate matches and it
    # comes back absolute. Both are correct, and both must avoid Drive.
    assert Path(_resolve_photo(rel)).resolve() == (BACKEND / rel).resolve()
    assert drive_bytes == []


# --------------------------------------------------------------------------
# the Drive fallback
# --------------------------------------------------------------------------


def test_an_unresolvable_ref_is_fetched_from_drive_by_name(drive_bytes):
    dest = Path(_resolve_photo("mens_casual_nothing_local_99.jpg", "Eura Visual QA (pipeline)"))
    try:
        assert dest.read_bytes() == b"drive-photo-bytes"
        assert drive_bytes == [("mens_casual_nothing_local_99.jpg", "Eura Visual QA (pipeline)")]
    finally:
        dest.unlink(missing_ok=True)


def test_the_folder_is_passed_through_rather_than_defaulted(drive_bytes):
    # Sending the audit pool's name and having it silently read the calibration set instead would
    # produce a run against the wrong 26 photos and look like a working run.
    dest = Path(_resolve_photo("some_photo_1.jpg", "Eura Test Images"))
    try:
        assert drive_bytes[0][1] == "Eura Test Images"
    finally:
        dest.unlink(missing_ok=True)


def test_a_second_resolution_reuses_the_cached_bytes(drive_bytes):
    """One logical photo must be ONE byte string.

    The reasoner reads the photo and the frame-hash is stamped from it. If the two reads could
    return different bytes, `is_read_delivery` would compare mismatched hashes and the verdict
    would report inactive — a failure that looks like the reasoner declining rather than like a
    download race.
    """
    first = Path(_resolve_photo("cache_me_1.jpg", "Eura Visual QA (pipeline)"))
    try:
        second = Path(_resolve_photo("cache_me_1.jpg", "Eura Visual QA (pipeline)"))
        assert first == second
        assert len(drive_bytes) == 1, "the photo was downloaded twice"
    finally:
        first.unlink(missing_ok=True)


def test_the_cache_lives_under_backend_data_not_a_temp_dir():
    # A temp dir would be swept between the reasoner read and the frame read on some platforms.
    assert _PHOTO_CACHE.parent == BACKEND / "data"


# --------------------------------------------------------------------------
# the artifact is exposed at all
# --------------------------------------------------------------------------


def test_send_message_declares_the_photo_folder_parameter():
    """A Drive filename is useless without somewhere to look it up."""
    import inspect

    from eura_mcp import server

    fn = getattr(server.send_message, "fn", server.send_message)
    params = inspect.signature(fn).parameters
    assert "photo_folder" in params
    assert params["photo_folder"].default is None


def test_the_return_documents_the_artifact_not_only_the_flags():
    """Pins the contract the harness reads.

    `verdict_active` and friends say which arm ran. They do not say what she read, weighed or
    concluded — and that distinction is the whole reason the review harness exists.
    """
    from eura_mcp import server

    fn = getattr(server.send_message, "fn", server.send_message)
    doc = fn.__doc__ or ""
    assert "FULL verdict artifact" in doc
    assert "ABSENT" in doc, "the absent-vs-null distinction must be documented, not folklore"
