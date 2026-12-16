"""Folder lookup in the board MCP's Drive layer (board #520).

The bug these cover: a name lookup asked Drive for ONE page of 100 folders and matched inside it.
The mira account holds hundreds of app-created `coach-*` run folders, so "Eura Test Images" was
never on that page — reads reported the folder as invisible and the error blamed the OAuth scope,
on a token that had held drive.readonly for weeks. The write path was worse: ensure_folder() took
the same miss as "does not exist" and would have created a DUPLICATE of a folder already there.

So the fake Drive here is paging-aware and query-aware — a fake that ignores `q` and `pageToken`
cannot fail either way, which is exactly how the original slipped through.

Run:  cd backend && pytest tests/test_drive_folder_lookup.py -q
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from board_mcp import drive_images


class _Call:
    def __init__(self, result):
        self._result = result

    def execute(self):
        return self._result


class _Files:
    """Honours the two things the real API does that the bug depended on: `q` name filtering and
    100-per-page paging."""

    def __init__(self, drive):
        self._d = drive

    def list(self, **kw):
        self._d.list_calls.append(kw)
        if "in parents" in kw.get("q", ""):  # the file listing, not the folder one
            return _Call({"files": self._d.files_in_folder})
        rows = self._d.folders
        m = re.search(r"name = '((?:[^'\\]|\\.)*)'", kw.get("q", ""))
        if m:
            wanted = m.group(1).replace("\\'", "'").replace("\\\\", "\\")
            rows = [f for f in rows if f["name"] == wanted]
        start = int(kw.get("pageToken") or 0)
        page = rows[start : start + 100]
        out = {"files": page}
        if start + 100 < len(rows):
            out["nextPageToken"] = str(start + 100)
        return _Call(out)

    def create(self, **kw):
        self._d.created.append(kw)
        return _Call({"id": "made-id"})


class _Permissions:
    def __init__(self, drive):
        self._d = drive

    def create(self, **kw):
        return _Call({"id": "perm"})


class _FakeDrive:
    def __init__(self, folders):
        self.folders = folders
        self.files_in_folder = [
            {"id": "img-1", "name": "fit.jpg", "mimeType": "image/jpeg", "webViewLink": "https://link/img-1"}
        ]
        self.list_calls: list[dict] = []
        self.created: list[dict] = []
        self.client_builds = 0

    def files(self):
        return _Files(self)

    def permissions(self):
        return _Permissions(self)


def _crowded(target_name: str = "Eura Test Images") -> list[dict[str, str]]:
    """The shape of the real account: the wanted folder buried well past page one."""
    rows = [{"id": f"coach-{i}", "name": f"coach-run-{i}"} for i in range(250)]
    rows.insert(180, {"id": "target-id", "name": target_name})
    return rows


@pytest.fixture
def drive(monkeypatch):
    d = _FakeDrive(_crowded())

    def _build():
        d.client_builds += 1
        return d

    monkeypatch.setattr(drive_images, "_client", _build)
    return d


def test_resolves_a_folder_that_is_not_on_the_first_page(drive):
    """THE #520 REGRESSION. Position 180 of 251 — the old single-page scan returned nothing here and
    raised "not visible to this credential", pointing at the scope."""
    assert drive_images.resolve_folder("Eura Test Images") == "target-id"


def test_name_lookup_filters_server_side_rather_than_paging(drive):
    """Not an optimization test — a correctness one. If the name reaches Drive as a filter, one page
    settles it no matter how large the account grows; if it does not, correctness depends on the
    account staying small, which is the assumption that broke."""
    drive_images.resolve_folder("Eura Test Images")
    assert len(drive.list_calls) == 1
    assert "name = 'Eura Test Images'" in drive.list_calls[0]["q"]


def test_unfiltered_listing_pages_through_everything(drive):
    """list_folders() is the human diagnostic — "is my folder visible?". Truncated at 100 it answers
    "no" for folders that are plainly there, which is the same lie in a different place."""
    got = drive_images.list_folders()
    assert len(got) == 251
    assert {"id": "target-id", "name": "Eura Test Images"} in got


def test_unfiltered_listing_stops_at_the_page_cap(monkeypatch):
    """A cap, not an unbounded crawl: a shared Drive could page for a very long time and this runs
    inside an MCP call somebody is waiting on."""
    d = _FakeDrive([{"id": f"f{i}", "name": f"folder-{i}"} for i in range(5000)])
    monkeypatch.setattr(drive_images, "_client", lambda: d)
    got = drive_images.list_folders()
    assert len(got) == drive_images._MAX_FOLDER_PAGES * 100
    assert len(d.list_calls) == drive_images._MAX_FOLDER_PAGES


def test_ensure_folder_reuses_a_folder_buried_past_the_first_page(drive):
    """The write-path half of #520, and the costlier half: a miss here CREATES. Two same-named
    folders, with new writes landing in the empty one while everything already saved sits in the
    other — silent, and only visible to whoever opens Drive."""
    fid, created = drive_images.ensure_folder("Eura Test Images")
    assert (fid, created) == ("target-id", False)
    assert drive.created == []


def test_ensure_folder_still_creates_when_the_name_genuinely_is_not_there(drive):
    fid, created = drive_images.ensure_folder("Eura Coaching Audit")
    assert (fid, created) == ("made-id", True)
    assert drive.created[0]["body"]["name"] == "Eura Coaching Audit"


def test_folder_names_with_quotes_do_not_break_the_query(monkeypatch):
    """A name is now interpolated into a Drive query string, so an apostrophe is a syntax error at
    best and a different folder at worst. `Marcus's picks` is not a hypothetical filename."""
    d = _FakeDrive([{"id": "q-id", "name": "Marcus's picks"}])
    monkeypatch.setattr(drive_images, "_client", lambda: d)
    assert drive_images.resolve_folder("Marcus's picks") == "q-id"


def test_case_insensitive_match_survives_the_server_side_filter(monkeypatch):
    """Drive's `name =` is not dependably case-sensitive, and callers type folder names by hand, so
    the client-side comparison has to stay as the authority on what counts as a match."""
    d = _FakeDrive([{"id": "case-id", "name": "Eura Test Images"}])
    # the filter is exact, so mimic the server being the lenient one
    monkeypatch.setattr(drive_images, "_client", lambda: d)
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: d.folders)
    assert drive_images.resolve_folder("eura test images") == "case-id"


def test_an_explicit_id_never_costs_a_lookup(drive):
    fid = drive_images.resolve_folder("1FakeDriveFolderIdForTests0000000")
    assert fid == "1FakeDriveFolderIdForTests0000000"
    assert drive.list_calls == []


def test_a_missing_folder_still_raises_and_names_the_scope_check(drive):
    """The scope IS one real cause of this failure — it just is not the only one, which is why the
    message now points at the command that settles which one you are looking at."""
    with pytest.raises(drive_images.DriveUnavailable) as e:
        drive_images.resolve_folder("Folder Nobody Made")
    assert "visual_qa_drive_auth.py --check" in str(e.value)


def test_listing_images_resolves_on_the_client_it_already_built(drive, monkeypatch):
    """Every _client() refreshes the token over the network. Resolving used to build a second one,
    so a cache-cold list_drive_images() paid two round trips to Google before requesting a photo."""
    monkeypatch.setattr(drive_images, "_cache", {})
    drive_images.list_images("Eura Test Images")
    assert drive.client_builds == 1
