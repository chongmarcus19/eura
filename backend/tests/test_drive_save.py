"""Unit tests for the board MCP's Drive write path (board #696).

Offline: a fake Drive service stands in for `drive_images._client`, so nothing here touches Google
and no credentials are needed. What is worth testing is not "does googleapiclient work" — it is the
three decisions this module makes on top of it: which folder, overwrite-or-create, and what MIME.

Run:  cd backend && pytest tests/test_drive_save.py -q
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from board_mcp import drive_images


class _Call:
    """googleapiclient's builder shape: .files().create(...).execute()."""

    def __init__(self, result):
        self._result = result

    def execute(self):
        return self._result


class _Files:
    def __init__(self, drive):
        self._d = drive

    def list(self, **kw):
        self._d.calls.append(("list", kw))
        return _Call({"files": self._d.list_result})

    def create(self, **kw):
        self._d.calls.append(("create", kw))
        self._d.created.append(kw)
        if "media_body" in kw:
            self._d.contents["new-id"] = _body_bytes(kw["media_body"])
        return _Call({"id": "new-id", "name": kw.get("body", {}).get("name", ""), "webViewLink": "https://link/new"})

    def update(self, **kw):
        self._d.calls.append(("update", kw))
        self._d.updated.append(kw)
        self._d.contents[kw["fileId"]] = _body_bytes(kw["media_body"])
        return _Call({"id": kw["fileId"], "name": "existing", "webViewLink": "https://link/existing"})

    def get_media(self, fileId):  # googleapiclient's own parameter name, kept verbatim
        self._d.calls.append(("get_media", {"fileId": fileId}))
        return {"data": self._d.contents[fileId]}


class _FakeDownloader:
    """Stands in for MediaIoBaseDownload, which needs a real HttpRequest to chunk over."""

    def __init__(self, fh, request):
        self._fh, self._req = fh, request

    def next_chunk(self):
        self._fh.write(self._req["data"])
        return None, True


class _Permissions:
    def __init__(self, drive):
        self._d = drive

    def create(self, **kw):
        self._d.calls.append(("permissions.create", kw))
        return _Call({"id": "perm"})


class _FakeDrive:
    def __init__(self, list_result=None):
        self.list_result = list_result or []
        self.calls: list[tuple[str, dict]] = []
        self.created: list[dict] = []
        self.updated: list[dict] = []
        self.contents: dict[str, bytes] = {}
        self.client_builds = 0

    def files(self):
        return _Files(self)

    def permissions(self):
        return _Permissions(self)


@pytest.fixture
def drive(monkeypatch):
    d = _FakeDrive()

    def _build():
        d.client_builds += 1
        return d

    monkeypatch.setattr(drive_images, "_client", _build)
    monkeypatch.setattr("googleapiclient.http.MediaIoBaseDownload", _FakeDownloader)
    return d


def _body_bytes(media) -> bytes:
    """MediaIoBaseUpload keeps the stream; read the whole thing back out."""
    return media.getbytes(0, media.size())


def test_creates_file_in_an_existing_folder(drive, monkeypatch):
    monkeypatch.setattr(
        drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Eura Coaching Audit"}]
    )

    out = drive_images.save_file("audit_2026-08-12.html", "<h1>report</h1>", "Eura Coaching Audit")

    assert out["action"] == "created"
    assert out["folder_id"] == "fold-1" and out["folder_created"] is False
    assert out["mime"] == "text/html"
    assert out["id"] == "new-id" and out["link"] == "https://link/new"
    body = drive.created[0]["body"]
    assert body["name"] == "audit_2026-08-12.html" and body["parents"] == ["fold-1"]
    assert _body_bytes(drive.created[0]["media_body"]) == b"<h1>report</h1>"


def test_overwrites_the_same_name_instead_of_duplicating(drive, monkeypatch):
    """The manifest case. Drive allows ten files called audit_state.json in one folder; a forked
    manifest is worse than none, so an existing name must be UPDATED, keeping its id."""
    monkeypatch.setattr(
        drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Eura Coaching Audit"}]
    )
    drive.list_result = [{"id": "file-9", "name": "audit_state.json"}]

    out = drive_images.save_file("audit_state.json", '{"tested": 4}', "Eura Coaching Audit")

    assert out["action"] == "overwrote" and out["id"] == "file-9"
    assert out["mime"] == "application/json" and out["duplicates"] == 0
    assert drive.created == []  # nothing new was made
    assert _body_bytes(drive.updated[0]["media_body"]) == b'{"tested": 4}'


def test_reports_pre_existing_duplicates_rather_than_hiding_them(drive, monkeypatch):
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])
    drive.list_result = [{"id": "newest", "name": "s.json"}, {"id": "older", "name": "s.json"}]

    out = drive_images.save_file("s.json", "{}", "Audit")

    assert out["id"] == "newest"  # orderBy modifiedTime desc — the live one, not an abandoned copy
    assert out["duplicates"] == 1


def test_creates_the_folder_when_the_name_is_not_visible(drive, monkeypatch):
    monkeypatch.setattr(
        drive_images, "list_folders", lambda svc=None, name=None: [{"id": "other", "name": "Eura Test Images"}]
    )

    out = drive_images.save_file("state.json", "{}", "Eura Coaching Audit")

    assert out["folder_created"] is True and out["folder_id"] == "new-id"
    folder_call = drive.created[0]["body"]
    assert folder_call["mimeType"] == "application/vnd.google-apps.folder"
    assert folder_call["name"] == "Eura Coaching Audit"
    # link-readable, or a founder signed in as themselves cannot open what we told them to read
    assert any(c[0] == "permissions.create" for c in drive.calls)


def test_an_explicit_folder_id_is_used_as_is(drive, monkeypatch):
    def _boom(svc=None, name=None):
        raise AssertionError("an id must not trigger a folder listing")

    monkeypatch.setattr(drive_images, "list_folders", _boom)
    fid = "1AbCdEfGhIjKlMnOpQrStUvWxYz012345"

    out = drive_images.save_file("state.json", "{}", fid)

    assert out["folder_id"] == fid and out["folder_created"] is False


def test_filename_with_an_apostrophe_is_escaped_in_the_lookup(drive, monkeypatch):
    """An unescaped quote closes the q literal early, the lookup matches nothing, and the overwrite
    silently becomes a duplicate — the exact failure this tool exists to prevent."""
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])

    drive_images.save_file("marcus's report.html", "x", "Audit")

    q = next(kw["q"] for name, kw in drive.calls if name == "list")
    assert "marcus\\'s report.html" in q


def test_one_authenticated_client_per_call(drive, monkeypatch):
    """_client() REFRESHES THE TOKEN over the network every time it is called. Resolving the folder
    the naive way (save -> ensure_folder -> list_folders, each building its own) paid three round
    trips to Google before sending a byte, so the built client is threaded through instead."""
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])

    drive_images.save_file("s.json", "{}", "Audit")
    assert drive.client_builds == 1

    drive.list_result = [{"id": "f1", "name": "s.json", "mimeType": "application/json", "size": "2"}]
    drive.contents["f1"] = b"{}"
    drive_images.read_file("s.json", "Audit")
    assert drive.client_builds == 2  # one more for the read, not three


def test_creating_the_folder_still_uses_one_client(drive, monkeypatch):
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [])
    drive_images.save_file("s.json", "{}", "Brand New Folder")
    assert drive.client_builds == 1


def test_unknown_extension_falls_back_to_plain_text(drive, monkeypatch):
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])
    assert drive_images.save_file("notes.log", "x", "Audit")["mime"] == "text/plain"


@pytest.mark.parametrize("bad", ["", "   ", "reports/audit.html", "reports\\audit.html"])
def test_rejects_an_empty_name_or_a_path(drive, monkeypatch, bad):
    """A path is a silent failure in Drive — it has no directories, so "reports/audit.html" would
    become a file with a slash in its NAME, sitting in the folder you passed."""
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])
    with pytest.raises(ValueError):
        drive_images.save_file(bad, "x", "Audit")


# --------------------------------------------------------------------------- #
# uploading from disk — the bytes never touch the agent (board #698)           #
# --------------------------------------------------------------------------- #
def test_local_file_uploads_with_its_own_basename(drive, monkeypatch, tmp_path):
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])
    src = tmp_path / "audit_2026-08-12.html"
    src.write_text("<h1>ten photos</h1>", encoding="utf-8")

    out = drive_images.save_local_file(str(src), "Audit")

    assert out["action"] == "created" and out["mime"] == "text/html"
    assert out["name"] == "audit_2026-08-12.html" and out["path"] == str(src)
    assert out["bytes"] == src.stat().st_size
    assert drive.created[0]["body"]["parents"] == ["fold-1"]


def test_local_file_honours_a_rename(drive, monkeypatch, tmp_path):
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])
    src = tmp_path / "tmp_report.html"
    src.write_text("x", encoding="utf-8")

    out = drive_images.save_local_file(str(src), "Audit", filename="audit_2026-08-12.html")

    assert out["name"] == "audit_2026-08-12.html"
    assert drive.created[0]["body"]["name"] == "audit_2026-08-12.html"


def test_local_file_overwrites_by_name_like_the_inline_writer(drive, monkeypatch, tmp_path):
    """#698 asked for behaviour identical to save_to_drive. Both go through _put, so this is really
    asserting they still share it."""
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])
    drive.list_result = [{"id": "file-9", "name": "audit.html"}]
    src = tmp_path / "audit.html"
    src.write_text("second run", encoding="utf-8")

    out = drive_images.save_local_file(str(src), "Audit")

    assert out["action"] == "overwrote" and out["id"] == "file-9"
    assert drive.created == []


def test_local_file_creates_the_folder_and_shares_it_like_the_inline_writer(drive, monkeypatch, tmp_path):
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [])
    src = tmp_path / "r.html"
    src.write_text("x", encoding="utf-8")

    out = drive_images.save_local_file(str(src), "Eura Coaching Audit")

    assert out["folder_created"] is True
    assert any(c[0] == "permissions.create" for c in drive.calls)
    assert drive.client_builds == 1


def test_a_binary_extension_is_not_called_text(drive, monkeypatch, tmp_path):
    """text/plain on a PNG is what stops Drive previewing it. save_to_drive can default to text
    because its content is a str by construction; a path on disk carries no such promise."""
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])
    src = tmp_path / "chart.png"
    src.write_bytes(b"\x89PNG\r\n\x1a\n")

    assert drive_images.save_local_file(str(src), "Audit")["mime"] == "image/png"


def test_an_unknown_extension_falls_to_octet_stream(drive, monkeypatch, tmp_path):
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])
    src = tmp_path / "state.eura"
    src.write_bytes(b"\x00\x01")

    assert drive_images.save_local_file(str(src), "Audit")["mime"] == "application/octet-stream"


def test_a_missing_path_says_so_before_touching_drive(drive, monkeypatch, tmp_path):
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])
    with pytest.raises(FileNotFoundError):
        drive_images.save_local_file(str(tmp_path / "never_written.html"), "Audit")
    assert drive.calls == []  # nothing was created, no folder was made


def test_a_directory_is_rejected(drive, monkeypatch, tmp_path):
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])
    with pytest.raises(ValueError):
        drive_images.save_local_file(str(tmp_path), "Audit")


def test_the_local_upload_tool_is_registered_and_returns_errors_as_data(drive, monkeypatch):
    import asyncio

    from board_mcp import server as s

    assert "save_local_file_to_drive" in {t.name for t in asyncio.run(s.mcp.list_tools())}
    out = s.save_local_file_to_drive("C:/nope/missing.html", "Audit")
    assert "FileNotFoundError" in out["error"]


# --------------------------------------------------------------------------- #
# reading it back — the other half of the pair                                 #
# --------------------------------------------------------------------------- #
def test_write_then_read_round_trips_the_manifest(drive, monkeypatch):
    """The case the audit skill actually runs: machine A saves state, machine B reads it."""
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])
    state = json.dumps({"tested": ["photo_a"], "runs": 3})

    saved = drive_images.save_file("audit_state.json", state, "Audit")
    drive.list_result = [{"id": saved["id"], "name": "audit_state.json", "mimeType": "application/json", "size": "40"}]
    got = drive_images.read_file("audit_state.json", "Audit")

    assert got["found"] is True and got["id"] == saved["id"]
    assert json.loads(got["content"]) == {"tested": ["photo_a"], "runs": 3}


def test_a_missing_file_is_found_false_not_an_exception(drive, monkeypatch):
    """First run has no manifest. That must be tellable apart from Drive being down WITHOUT parsing
    an exception string, or the skill's bootstrap path is a guess."""
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])

    out = drive_images.read_file("audit_state.json", "Audit")

    assert out["found"] is False and "no such file" in out["reason"]


def test_a_missing_folder_is_found_false_and_is_not_created(drive, monkeypatch):
    """Reading is not a reason to make a folder — that would leave litter every time a name is typo'd."""
    monkeypatch.setattr(
        drive_images, "list_folders", lambda svc=None, name=None: [{"id": "other", "name": "Eura Test Images"}]
    )

    out = drive_images.read_file("audit_state.json", "Eura Coaching Audit")

    assert out["found"] is False and "no folder named" in out["reason"]
    assert drive.created == []


def test_broken_credentials_still_raise_rather_than_reading_as_empty(monkeypatch):
    """The one case that must NOT come back as found:false — a dead token would otherwise look like
    a fresh start, and the skill would happily re-test every photo it already covered."""

    def _no_creds():
        raise drive_images.DriveUnavailable("missing Drive credentials: GOOGLE_OAUTH_REFRESH_TOKEN")

    monkeypatch.setattr(drive_images, "_client", _no_creds)
    with pytest.raises(drive_images.DriveUnavailable):
        drive_images.read_file("audit_state.json", "Audit")


def test_oversize_file_reports_instead_of_truncating(drive, monkeypatch):
    """Half a JSON manifest parses as corruption and half a report reads as a finished one."""
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])
    drive.list_result = [{"id": "big", "name": "r.html", "mimeType": "text/html", "size": "300000"}]

    out = drive_images.read_file("r.html", "Audit")

    assert out["found"] is True and out["oversize"] is True and out["content"] == ""
    assert "read cap" in out["reason"] and "link" in out["reason"]
    assert not any(c[0] == "get_media" for c in drive.calls)  # never downloaded


def test_the_read_cap_stays_small_enough_for_a_tool_result(drive):
    """This content comes back through an MCP result and lands in a model's context. The cap is a
    context budget, not a Drive limit — a megabyte here evicts the conversation that asked for it."""
    assert drive_images._MAX_READ_BYTES <= 256_000


def test_a_binary_file_says_so_instead_of_mangling_it(drive, monkeypatch):
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])
    drive.list_result = [{"id": "jpg", "name": "p.jpg", "mimeType": "image/jpeg", "size": "4"}]
    drive.contents["jpg"] = b"\xff\xd8\xff\xe0"

    out = drive_images.read_file("p.jpg", "Audit")

    assert "view_drive_images" in out["error"] and out["content"] == ""


def test_read_takes_a_folder_id_without_a_listing(drive, monkeypatch):
    def _boom(svc=None, name=None):
        raise AssertionError("an id must not trigger a folder listing")

    monkeypatch.setattr(drive_images, "list_folders", _boom)
    fid = "1AbCdEfGhIjKlMnOpQrStUvWxYz012345"
    drive.list_result = [{"id": "f1", "name": "s.json", "mimeType": "application/json", "size": "2"}]
    drive.contents["f1"] = b"{}"

    assert drive_images.read_file("s.json", fid)["folder_id"] == fid


def test_the_read_tool_is_registered_and_returns_errors_as_data(drive, monkeypatch):
    import asyncio

    from board_mcp import server as s

    assert "read_from_drive" in {t.name for t in asyncio.run(s.mcp.list_tools())}

    def _boom(*a, **k):
        raise drive_images.DriveUnavailable("missing Drive credentials")

    monkeypatch.setattr(drive_images, "read_file", _boom)
    assert "DriveUnavailable" in s.read_from_drive("s.json", "Audit")["error"]


def test_the_mcp_tool_is_registered_and_wraps_save_file(drive, monkeypatch):
    """The wrapper layer, driven through the tool function the way Desktop calls it."""
    import asyncio

    from board_mcp import server as s

    assert "save_to_drive" in {t.name for t in asyncio.run(s.mcp.list_tools())}

    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])
    out = s.save_to_drive("state.json", "{}", "Audit")
    assert out["action"] == "created" and out["folder_id"] == "fold-1"


def test_the_mcp_tool_returns_an_error_instead_of_raising(monkeypatch):
    """A raised exception inside a tool surfaces to Desktop as a protocol error, which reads as "the
    server is broken" rather than "your credentials are missing" — so the failure comes back as data."""
    from board_mcp import server as s

    def _boom(*a, **k):
        raise drive_images.DriveUnavailable("missing Drive credentials: GOOGLE_OAUTH_REFRESH_TOKEN")

    monkeypatch.setattr(drive_images, "save_file", _boom)
    out = s.save_to_drive("state.json", "{}", "Audit")
    assert "DriveUnavailable" in out["error"] and "GOOGLE_OAUTH_REFRESH_TOKEN" in out["error"]


def test_utf8_content_round_trips(drive, monkeypatch):
    monkeypatch.setattr(drive_images, "list_folders", lambda svc=None, name=None: [{"id": "fold-1", "name": "Audit"}])
    text = "verdict: almost — the hem is breaking, swap for a 26cm cuff ✓"

    out = drive_images.save_file("r.md", text, "Audit")

    assert _body_bytes(drive.created[0]["media_body"]).decode("utf-8") == text
    assert out["bytes"] == len(text.encode("utf-8")) and out["mime"] == "text/markdown"


# --------------------------------------------------------------------------- #
# listing carries the per-file link (board #719)                               #
# --------------------------------------------------------------------------- #
def test_listing_carries_the_id_and_a_view_link(drive, monkeypatch):
    """A report card titled with a filename cannot link to the photo without its id. Asking Drive
    for webViewLink means nobody hand-builds drive.google.com/file/d/{id}/view."""
    monkeypatch.setattr(drive_images, "resolve_folder", lambda folder=None, svc=None: "fold-1")
    drive_images._cache.clear()
    drive.list_result = [
        {
            "id": "img-1",
            "name": "a.jpg",
            "mimeType": "image/jpeg",
            "modifiedTime": "2026-08-07T10:00:00Z",
            "webViewLink": "https://drive.google.com/file/d/img-1/view",
        },
    ]

    out = drive_images.list_images("Eura Visual QA (pipeline)")

    assert out[0]["id"] == "img-1"
    assert out[0]["link"] == "https://drive.google.com/file/d/img-1/view"
    fields = next(kw["fields"] for name, kw in drive.calls if name == "list")
    assert "webViewLink" in fields
    assert "webContentLink" not in fields, "that is the DOWNLOAD url; a report click should preview"


def test_a_file_without_a_link_degrades_to_empty_rather_than_raising(drive, monkeypatch):
    monkeypatch.setattr(drive_images, "resolve_folder", lambda folder=None, svc=None: "fold-1")
    drive_images._cache.clear()
    drive.list_result = [{"id": "i", "name": "a.jpg", "mimeType": "image/jpeg", "modifiedTime": "2026-08-07T10:00:00Z"}]

    assert drive_images.list_images("f")[0]["link"] == ""


def test_the_listing_tool_returns_rows_not_strings(drive, monkeypatch):
    """SHAPE CHANGE, stated plainly: this tool used to return "name  (date)" strings. A filename with
    no id cannot become a link, which is the whole ask at #719."""
    from board_mcp import server as s

    monkeypatch.setattr(drive_images, "resolve_folder", lambda folder=None, svc=None: "fold-1")
    drive_images._cache.clear()
    drive.list_result = [
        {
            "id": "img-1",
            "name": "a.jpg",
            "mimeType": "image/jpeg",
            "modifiedTime": "2026-08-07T10:00:00Z",
            "webViewLink": "https://drive.google.com/file/d/img-1/view",
        },
    ]

    rows = s.list_drive_images("f")

    assert rows == [
        {"name": "a.jpg", "modified": "2026-08-07", "id": "img-1", "link": "https://drive.google.com/file/d/img-1/view"}
    ]


def test_the_listing_tool_reports_drive_failure_as_a_row(drive, monkeypatch):
    """The error shape has to change with the return type — a bare string in a list of dicts would
    make the caller's `row["name"]` throw on the failure path."""
    from board_mcp import server as s

    def _boom(folder=None):
        raise drive_images.DriveUnavailable("missing Drive credentials")

    monkeypatch.setattr(drive_images, "list_images", _boom)
    assert "error" in s.list_drive_images("f")[0]
